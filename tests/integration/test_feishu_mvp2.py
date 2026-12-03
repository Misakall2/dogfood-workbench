"""MVP-2 Feishu closed-loop integration tests: Base + Wiki Sheet + 3-col PNG + dedup + readback."""

from __future__ import annotations

import json
import shutil
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from dogfood_workbench.adapters.feishu.base import CommandResult
from dogfood_workbench.adapters.feishu.lark_sheet import LarkCliSheetAdapter
from dogfood_workbench.ai.base import AIProvider
from dogfood_workbench.config.loader import load_config, save_config
from dogfood_workbench.domain.enums import RunStage, UserVote
from dogfood_workbench.domain.models import CandidateInput, SourceEntry
from dogfood_workbench.domain.state_machine import WorkbenchError
from dogfood_workbench.server.app import create_app
from dogfood_workbench.services.context import WorkbenchContext
from dogfood_workbench.services.workflow_service import WorkflowService

BASE_SCHEMA_FIELDS = [
    {"id": "fld01", "name": "领域", "type": "text"},
    {"id": "fld02", "name": "子领域", "type": "text"},
    {"id": "fld03", "name": "参考题面ID", "type": "text"},
    {"id": "fld04", "name": "参考变动", "type": "text"},
    {"id": "fld05", "name": "题目", "type": "text"},
    {"id": "fld06", "name": "checkList", "type": "text"},
    {"id": "fld07", "name": "分享链接", "type": "text"},
    {"id": "fld08", "name": "日志ID", "type": "text"},
    {"id": "fld09", "name": "原ID", "type": "text"},
    {"id": "fld10", "name": "反馈意见", "type": "text"},
    {"id": "fld11", "name": "题目ID", "type": "text"},
    {"id": "fld12", "name": "执行结果", "type": "select", "multiple": False, "options": [{"name": "成功"}, {"name": "失败"}]},
    {"id": "fld13", "name": "点踩/点赞", "type": "select", "multiple": False, "options": [{"name": "点赞"}, {"name": "点踩"}]},
    {
        "id": "fld14",
        "name": "状态",
        "type": "select",
        "multiple": False,
        "options": [{"name": "待质检"}, {"name": "质检通过"}, {"name": "待返修"}, {"name": "平台提交"}],
    },
    {"id": "fld15", "name": "附件", "type": "attachment"},
    {"id": "fld16", "name": "产物", "type": "attachment"},
    {"id": "fld17", "name": "人工质检截图", "type": "attachment"},
]


class FakeLarkCliServer:
    """In-memory protocol-faithful simulator of `lark-cli base` and `lark-cli sheets`."""

    def __init__(self, tmp_dir: Path) -> None:
        self.tmp_dir = tmp_dir
        self.records: dict[str, dict[str, Any]] = {}
        self.files: dict[str, Path] = {}
        self.next_rec = 1
        self.next_tok = 1
        self.corrupt_readback_field: str | None = None
        self.duplicate_log_id_mode: bool = False
        self.commands_called: list[list[str]] = []
        self.sheet_rows: dict[int, list[str]] = {
            1: ["领域", "子领域", "参考题面ID", "参考变动", "题目", "checkList", "附件", "产物", "分享链接", "日志ID", "执行结果", "点踩/点赞", "人工质检截图", "反馈意见", "原ID", "状态", "题目ID"]
        }

    def _pack_rows(self, rids: list[str]) -> dict[str, Any]:
        names = [f["name"] for f in BASE_SCHEMA_FIELDS]
        ids = [f["id"] for f in BASE_SCHEMA_FIELDS]
        types = [f["type"] for f in BASE_SCHEMA_FIELDS]
        matrix = [[self.records[rid].get(n) for n in names] for rid in rids]
        return {
            "ok": True,
            "identity": "user",
            "data": {
                "fields": names,
                "field_id_list": ids,
                "field_type_list": types,
                "record_id_list": rids,
                "data": matrix,
                "has_more": False,
            },
        }

    def __call__(
        self, args: Sequence[str], stdin_text: str | None, cwd: Path | None
    ) -> CommandResult:
        cmd = list(args)
        self.commands_called.append(cmd)

        if cmd[:3] == ["lark-cli", "auth", "status"]:
            return CommandResult(
                0,
                json.dumps({"brand": "feishu", "identities": {"user": {"status": "ready"}}}),
                "",
            )

        if cmd[1] == "base":
            action = cmd[2]
            if action == "+url-resolve":
                return CommandResult(
                    0,
                    json.dumps({"ok": True, "data": {"base_token": "BASE_TOK_1", "table_id": "tbl_1"}}),
                    "",
                )
            if action == "+field-list":
                return CommandResult(
                    0,
                    json.dumps({"ok": True, "data": {"fields": BASE_SCHEMA_FIELDS, "total": len(BASE_SCHEMA_FIELDS)}}),
                    "",
                )
            if action == "+record-list":
                flt = json.loads(cmd[cmd.index("--filter-json") + 1])
                cond = flt["conditions"][0]
                col, val = cond[0], cond[2]
                if self.duplicate_log_id_mode:
                    self.records["rec_dup_1"] = {col: val}
                    self.records["rec_dup_2"] = {col: val}
                    return CommandResult(0, json.dumps(self._pack_rows(["rec_dup_1", "rec_dup_2"])), "")
                matched = [rid for rid, row in self.records.items() if row.get(col) == val]
                return CommandResult(0, json.dumps(self._pack_rows(matched)), "")

            if action == "+record-upsert":
                raw_json = cmd[cmd.index("--json") + 1]
                if raw_json.startswith("@"):
                    jpath = Path(raw_json[1:])
                    assert not jpath.is_absolute()
                    jpath = (cwd / jpath) if cwd else jpath
                    payload = json.loads(jpath.read_text(encoding="utf-8"))
                else:
                    payload = json.loads(raw_json)
                rec_id = cmd[cmd.index("--record-id") + 1] if "--record-id" in cmd else None
                if rec_id is None:
                    rec_id = f"recMOCK{self.next_rec:04d}"
                    self.next_rec += 1
                    self.records[rec_id] = {}
                select_names = {f["name"] for f in BASE_SCHEMA_FIELDS if f["type"] == "select"}
                for k, v in payload.items():
                    self.records[rec_id][k] = [v] if (k in select_names and isinstance(v, str)) else v
                return CommandResult(
                    0,
                    json.dumps({"ok": True, "data": {"created": True, "record": {"record_id_list": [rec_id]}}}),
                    "",
                )

            if action == "+record-upload-attachment":
                rec_id = cmd[cmd.index("--record-id") + 1]
                field_name = cmd[cmd.index("--field-id") + 1]
                raw_fp = Path(cmd[cmd.index("--file") + 1])
                assert not raw_fp.is_absolute()
                file_path = (cwd / raw_fp) if cwd else raw_fp
                token = f"FT_{self.next_tok:04d}"
                self.next_tok += 1
                stored = self.tmp_dir / f"stored_{token}_{file_path.name}"
                shutil.copy2(file_path, stored)
                self.files[token] = stored
                entry = {"file_token": token, "name": file_path.name, "size": file_path.stat().st_size}
                self.records[rec_id].setdefault(field_name, []).append(entry)
                fid = next(f["id"] for f in BASE_SCHEMA_FIELDS if f["name"] == field_name)
                return CommandResult(
                    0,
                    json.dumps({"ok": True, "data": {"attachments": {rec_id: {fid: [entry]}}}}),
                    "",
                )

            if action == "+record-download-attachment":
                token = cmd[cmd.index("--file-token") + 1]
                raw_out = Path(cmd[cmd.index("--output") + 1])
                assert not raw_out.is_absolute()
                out_path = (cwd / raw_out) if cwd else raw_out
                out_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(self.files[token], out_path)
                return CommandResult(0, json.dumps({"ok": True, "data": {"saved": str(out_path)}}), "")

            if action == "+record-get":
                rec_id = cmd[cmd.index("--record-id") + 1]
                if rec_id not in self.records:
                    return CommandResult(0, json.dumps({"ok": True, "data": {"fields": [], "record_id_list": [], "data": []}}), "")
                packed = self._pack_rows([rec_id])
                if self.corrupt_readback_field:
                    idx = packed["data"]["fields"].index(self.corrupt_readback_field)
                    packed["data"]["data"][0][idx] = "CORRUPTED_VALUE"
                return CommandResult(0, json.dumps(packed), "")

        if cmd[1] == "sheets":
            action = cmd[2]
            if action == "+csv-get":
                sheet_id = cmd[cmd.index("--sheet-id") + 1]
                if sheet_id == "LrU5pH":
                    csv_txt = (
                        "[row=1] 题目ID,参考题目,参考标题,领域,子领域\n"
                        "[row=2] engineering/rtl_uart_1,UART RTL 综合优化,UART 接收路径,工程,RTL 综合与优化\n"
                    )
                    return CommandResult(0, json.dumps({"ok": True, "data": {"annotated_csv": csv_txt}}), "")
                import csv
                import io

                lines = []
                for n, vals in sorted(self.sheet_rows.items()):
                    buf = io.StringIO()
                    csv.writer(buf, lineterminator="").writerow(vals)
                    lines.append(f"[row={n}] {buf.getvalue()}")
                return CommandResult(0, json.dumps({"ok": True, "data": {"annotated_csv": "\n".join(lines)}}), "")
            if action == "+cells-set":
                rng = cmd[cmd.index("--range") + 1]
                row_num = int("".join(ch for ch in rng.split(":")[0] if ch.isdigit()))
                cells = json.loads(stdin_text or "[]")
                vals = [
                    c["rich_text"][0]["text"] if "rich_text" in c else str(c.get("value", ""))
                    for c in cells
                ]
                if len(vals) == 1 and row_num in self.sheet_rows:
                    pass
                else:
                    self.sheet_rows[row_num] = vals
                return CommandResult(0, json.dumps({"ok": True, "data": {"updated": rng}}), "")
            if action == "+cells-set-image":
                return CommandResult(0, json.dumps({"ok": True, "data": {"image_token": "IMG_TOK_1"}}), "")
            if action == "+cells-get":
                rng = cmd[cmd.index("--range") + 1]
                row_num = int("".join(ch for ch in rng.split(":")[0] if ch.isdigit()))
                vals = self.sheet_rows.get(row_num, [])
                cells = [{"value": v} for v in vals]
                return CommandResult(0, json.dumps({"ok": True, "data": {"ranges": [{"cells": [cells]}]}}), "")

        return CommandResult(1, "", f"Unsupported mock command: {cmd}")


class PassAI(AIProvider):
    def generate_question(self, context: dict[str, Any]) -> dict[str, Any]:
        return {
            "question": "先看 `base/input/README.md`，分析真实数据并输出 `base/output/result.json`。",
            "checklist": [
                {
                    "id": "C1",
                    "requirement": "base/output/result.json 存在且字段齐全",
                    "verification_method": "解析 JSON 并核对键名与计数",
                    "evidence_required": "rounds/round-1/output/result.json",
                }
            ],
            "reference_change": "真实项目回归验证",
            "source_notes": ["S1"],
            "warnings": [],
        }

    def review_run(self, context: dict[str, Any]) -> dict[str, Any]:
        return {
            "overall_result": "pass",
            "checklist_results": [
                {
                    "id": "C1",
                    "result": "pass",
                    "observed_value": "result.json 包含 2 条完整记录",
                    "evidence_path": "rounds/round-1/output/result.json",
                    "reason": "实测字段和数值一致",
                }
            ],
            "evidence_gaps": [],
            "retry_required": False,
            "revision_suggestions": [],
        }


def _prepare_reviewed_run(tmp_path: Path, fake_cli: FakeLarkCliServer) -> tuple[Path, WorkflowService, str]:
    ws = tmp_path / "ws"
    WorkflowService.init_workspace(ws)
    cfg = load_config(ws)
    cfg.feishu.enabled = True
    cfg.feishu.table_type = "bitable"
    cfg.feishu.base_url = "https://example.feishu.cn/base/BASE_TOK_1?table=tbl_1"
    cfg.feishu.default_status = "已上传待质检"  # Tests alias resolution -> 待质检!
    cfg.feishu.verify_attachment_download = True
    save_config(ws, cfg)

    raw_in = tmp_path / "raw_in"
    raw_in.mkdir()
    (raw_in / "README.md").write_text("# Real RTL Project\n", encoding="utf-8")

    ctx = WorkbenchContext.open(ws, ai_provider_override=PassAI(), lark_runner=fake_cli)
    svc = WorkflowService(ctx)

    # Sync claims online from Wiki Sheet first!
    sync_res = svc.sync_online_claims(url="https://example.feishu.cn/wiki/W1", sheet_id="LrU5pH")
    assert sync_res["claims_synced"] == 1

    state = svc.prepare_run(
        CandidateInput(
            title_slug="uart-rx",
            domain="工程",
            subdomain="RTL 综合与优化",
            reference_id="engineering/rtl_uart_1",
            input_dir=str(raw_in),
            entry_files=["input/README.md"],
            sources=[SourceEntry(id="S1", title="OpenTitan RTL", origin_url="https://github.com/lowRISC/opentitan", license="Apache-2.0")],
        )
    )
    run_id = state.run_id
    svc.generate_question(run_id)
    svc.approve_question(run_id)
    svc.export_doubao_package(run_id, round_no=1)

    out_dir = tmp_path / "out_r1"
    out_dir.mkdir()
    (out_dir / "result.json").write_text('{"ok": true, "rows": 2}\n', encoding="utf-8")
    svc.import_doubao_result(
        run_id,
        round_no=1,
        output_dir=out_dir,
        feedback_raw_text="反馈内容: https://www.doubao.com/thread/abc123\n日志 ID: LOG_LIVE_R1\n",
        doubao_result_text="完成所有交付",
    )
    svc.run_review(run_id, round_no=1, use_ai=True)
    svc.confirm_review(run_id, round_no=1, user_vote=UserVote.LIKE, vote_reason="产物准确")
    return ws, svc, run_id


def test_feishu_base_online_upload_attachments_readback_and_aidp_reconcile(tmp_path: Path) -> None:
    fake_cli = FakeLarkCliServer(tmp_path / "mock_store")
    (tmp_path / "mock_store").mkdir()
    ws, svc, run_id = _prepare_reviewed_run(tmp_path, fake_cli)

    # 1. Dry-run preview shows target table, dedup status, and skips screenshot when all pass + like!
    preview = svc.upload_feishu(run_id, round_no=1, dry_run=True)
    assert preview["dry_run"] is True
    assert preview["mode"] == "feishu_online"
    assert preview["dedup_preview"] == {"checked": True, "existing_record_id": None}
    assert preview["payload"]["attachments"]["comparison_screenshot"] is None

    # 2. Live online upload -> creates Base row, uploads 2 attachments (input + product), downloads & verifies SHA-256!
    res = svc.upload_feishu(run_id, round_no=1)
    assert res["mode"] == "feishu_online"
    assert res["record_id"] == "recMOCK0001"
    assert res["verified"] is True
    assert res["stage"] == "finished"

    # Check select alias mapped 已上传待质检 -> 待质检 and attachment columns populated (screenshot omitted on pass+like)
    live_row = fake_cli.records["recMOCK0001"]
    assert live_row["状态"] == ["待质检"]
    assert live_row["执行结果"] == ["成功"]
    assert live_row["点踩/点赞"] == ["点赞"]
    assert live_row.get("原ID") is None  # Round 1 origin_id MUST stay empty!
    assert live_row["附件"][0]["name"] == "input-round-1.zip"
    assert live_row["产物"][0]["name"] == "product-round-1.zip"
    assert live_row.get("人工质检截图") in (None, [])

    # 3. Live verify_feishu re-reads and passes
    ver = svc.verify_feishu(run_id, round_no=1, verify_download=True)
    assert ver["verified"] is True
    assert len(ver["readback"]["downloaded_hashes"]) == 2

    # 4. Idempotent attachment upload skips existing identical files (crash-recovery safe)
    adapter = svc.ctx.get_feishu_adapter()
    payload = svc.build_feishu_payload(run_id, 1)
    att_paths = svc._feishu_attachment_paths(run_id, 1, payload)
    receipts = adapter.upload_attachments("recMOCK0001", att_paths)
    assert all(r.skipped_existing for r in receipts)

    # 5. AIDP reconcile writes ONLY 题目ID and 状态=平台提交 back to live Feishu Base & verifies!
    state = svc.reconcile_aidp(run_id, task_id="770888999000")
    assert state.aidp.submitted is True
    assert fake_cli.records["recMOCK0001"]["题目ID"] == "770888999000"
    assert fake_cli.records["recMOCK0001"]["状态"] == ["平台提交"]
    assert fake_cli.records["recMOCK0001"]["日志ID"] == "LOG_LIVE_R1"  # untouched!

    # 6. FastAPI /feishu/status & /verify-feishu work cleanly
    app = create_app(ws, ai_provider_override=PassAI(), feishu_adapter_override=adapter)
    client = TestClient(app)
    st_resp = client.get("/api/v1/feishu/status")
    assert st_resp.status_code == 200
    assert st_resp.json()["auth"]["ready"] is True
    assert len(st_resp.json()["fields"]) == len(BASE_SCHEMA_FIELDS)


def test_feishu_base_dedup_conflict_and_readback_mismatch_guards(tmp_path: Path) -> None:
    fake_cli = FakeLarkCliServer(tmp_path / "mock_store2")
    (tmp_path / "mock_store2").mkdir()
    _, svc, run_id = _prepare_reviewed_run(tmp_path, fake_cli)

    # 1. Duplicate log_id in Feishu blocks upload with 409 DUPLICATE_FEISHU_LOG_ID
    fake_cli.duplicate_log_id_mode = True
    with pytest.raises(WorkbenchError) as exc_dup:
        svc.upload_feishu(run_id, round_no=1)
    assert exc_dup.value.error_code == "DUPLICATE_FEISHU_LOG_ID"
    assert svc.ctx.file_store.load_state(run_id).stage == RunStage.REVIEWED

    # 2. Readback mismatch blocks transition to feishu_uploaded!
    fake_cli.duplicate_log_id_mode = False
    fake_cli.records.clear()
    fake_cli.corrupt_readback_field = "分享链接"
    with pytest.raises(WorkbenchError) as exc_rb:
        svc.upload_feishu(run_id, round_no=1)
    assert exc_rb.value.error_code == "FEISHU_READBACK_MISMATCH"
    assert svc.ctx.file_store.load_state(run_id).stage == RunStage.REVIEWED


def test_feishu_wiki_sheet_adapter_write_image_and_verify(tmp_path: Path) -> None:
    fake_cli = FakeLarkCliServer(tmp_path / "sheet_store")
    (tmp_path / "sheet_store").mkdir()
    from dogfood_workbench.config.models import FeishuConfig

    cfg = FeishuConfig(
        enabled=True,
        table_type="sheet",
        sheet_url="https://example.feishu.cn/wiki/W1",
        sheet_id="5a8ca1",
    )
    adapter = LarkCliSheetAdapter(cfg, runner=fake_cli)
    fields = {
        "领域": "工程",
        "子领域": "交通网络建模",
        "参考题面ID": "engineering/gtfs_1",
        "题目": "测试题面\n第二行",
        "日志ID": "SHEET_LOG_1",
        "状态": "待质检",
    }
    rec_id, _ = adapter.upsert_record(fields)
    assert rec_id == "row:2"

    # Dedup find by log_id
    found = adapter.find_by_log_id("SHEET_LOG_1")
    assert found is not None and found.record_id == "row:2"

    # Insert PNG image + readback verify
    png_path = tmp_path / "cmp.png"
    Image.new("RGB", (40, 20), (255, 255, 255)).save(png_path)
    receipts = adapter.upload_attachments(rec_id, {"人工质检截图": png_path})
    assert receipts[0].file_token == "IMG_TOK_1"

    ver = adapter.verify_record(rec_id, expected_fields=fields, expected_attachments={})
    assert ver.verified is True
