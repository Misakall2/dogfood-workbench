"""MVP-3 AIDP integration tests: multi-round manifests, batch export/reconcile, immutability, final audit & Skill zip."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from dogfood_workbench.adapters.aidp.manifest import AidpReceiptItem
from dogfood_workbench.ai.base import AIProvider
from dogfood_workbench.config.loader import load_config, save_config
from dogfood_workbench.domain.enums import UserVote
from dogfood_workbench.domain.models import CandidateInput, SourceEntry
from dogfood_workbench.domain.state_machine import WorkbenchError
from dogfood_workbench.server.app import create_app
from dogfood_workbench.services.context import WorkbenchContext
from dogfood_workbench.services.workflow_service import WorkflowService
from tests.integration.test_feishu_mvp2 import FakeLarkCliServer


class TwoRoundAI(AIProvider):
    def __init__(self) -> None:
        self.fail_first = True

    def generate_question(self, context: dict[str, Any]) -> dict[str, Any]:
        rnd = context.get("round_no", 1)
        return {
            "question": f"先看 base/input/README.md，整理所有输入并输出完整校验结果到 base/output/out.json（版本V{rnd}）。",
            "checklist": [
                {
                    "id": "C1",
                    "requirement": "base/output/out.json 存在且结果准确",
                    "verification_method": "JSON 校验",
                    "evidence_required": f"rounds/round-{rnd}/output/out.json",
                }
            ],
            "reference_change": "真实项目回归测试",
            "source_notes": ["S1"],
            "warnings": [],
        }

    def review_run(self, context: dict[str, Any]) -> dict[str, Any]:
        rnd = context.get("round", 1)
        ok = rnd >= 2
        return {
            "overall_result": "pass" if ok else "failed",
            "checklist_results": [
                {
                    "id": "C1",
                    "result": "pass" if ok else "failed",
                    "observed_value": f"round {rnd} out.json",
                    "evidence_path": f"rounds/round-{rnd}/output/out.json",
                    "reason": "通过" if ok else "第一轮缺少字段",
                }
            ],
            "evidence_gaps": [],
            "retry_required": not ok,
            "revision_suggestions": [] if ok else ["补齐统计字段"],
        }


def _build_two_round_online_run(tmp_path: Path) -> tuple[Path, FakeLarkCliServer, WorkflowService, str]:
    ws = tmp_path / "aidp_ws"
    WorkflowService.init_workspace(ws)
    cfg = load_config(ws)
    cfg.feishu.enabled = True
    cfg.feishu.table_type = "bitable"
    cfg.feishu.app_token = "BASE_TOK_1"
    cfg.feishu.table_id = "tbl_1"
    save_config(ws, cfg)

    fake_cli = FakeLarkCliServer(tmp_path / "feishu_store")
    (tmp_path / "feishu_store").mkdir()
    ctx = WorkbenchContext.open(ws, ai_provider_override=TwoRoundAI(), lark_runner=fake_cli)
    svc = WorkflowService(ctx)

    raw_in = tmp_path / "raw_in"
    raw_in.mkdir()
    (raw_in / "README.md").write_text("# Real Project\n", encoding="utf-8")

    state = svc.prepare_run(
        CandidateInput(
            title_slug="aidp-multi",
            domain="计算机与数学",
            subdomain="字符串算法",
            reference_id="computing_math/cp_test_gen_1",
            input_dir=str(raw_in),
            entry_files=["input/README.md"],
            sources=[SourceEntry(id="S1", title="Debian Packages", origin_url="https://deb.debian.org", license="DFSG")],
        )
    )
    run_id = state.run_id

    # Round 1 (fails -> retry_required)
    svc.generate_question(run_id)
    svc.approve_question(run_id)
    svc.export_doubao_package(run_id, round_no=1)
    o1 = tmp_path / "o1"
    o1.mkdir()
    (o1 / "out.json").write_text('{"round": 1, "complete": false}\n', encoding="utf-8")
    svc.import_doubao_result(
        run_id,
        round_no=1,
        output_dir=o1,
        feedback_raw_text="反馈内容: https://www.doubao.com/thread/t_r1\n日志 ID: LOG_R1_AAA\n",
        doubao_result_text="r1 reply",
    )
    svc.run_review(run_id, round_no=1, use_ai=True)
    svc.confirm_review(run_id, round_no=1, user_vote=UserVote.DISLIKE, vote_reason="缺字段")
    svc.upload_feishu(run_id, round_no=1)

    # Round 2 (passes + liked -> finished)
    svc.create_next_round(run_id, reason="补齐统计字段")
    svc.generate_question(run_id)
    svc.approve_question(run_id)
    svc.export_doubao_package(run_id, round_no=2)
    o2 = tmp_path / "o2"
    o2.mkdir()
    (o2 / "out.json").write_text('{"round": 2, "complete": true, "rows": 42}\n', encoding="utf-8")
    svc.import_doubao_result(
        run_id,
        round_no=2,
        output_dir=o2,
        feedback_raw_text="反馈内容: https://www.doubao.com/thread/t_r2\n日志 ID: LOG_R2_BBB\n",
        doubao_result_text="r2 reply",
    )
    svc.run_review(run_id, round_no=2, use_ai=True)
    svc.confirm_review(run_id, round_no=2, user_vote=UserVote.LIKE, vote_reason="完整准确")
    svc.upload_feishu(run_id, round_no=2)

    return ws, fake_cli, svc, run_id


def test_aidp_multi_round_batch_export_reconcile_and_final_audit(tmp_path: Path) -> None:
    ws, fake_cli, svc, run_id = _build_two_round_online_run(tmp_path)

    # 1. Batch export scans workspace and exports BOTH Round 1 and Round 2 as independent AIDP items!
    batch_res = svc.batch_export_aidp(only_unsubmitted=True)
    assert batch_res["total_items"] == 2
    assert Path(batch_res["batch_manifest_path"]).exists()

    m1, m2 = batch_res["batch"]["items"]
    assert m1["round"] == 1
    assert m1["log_id"] == "LOG_R1_AAA"
    assert m1["first_round_log_id"] == ""  # Round 1 origin MUST be empty
    assert m1["feishu_record_id"] == "recMOCK0001"
    assert m1["immutable_guard"]["product_zip_sha256"]

    assert m2["round"] == 2
    assert m2["log_id"] == "LOG_R2_BBB"
    assert m2["first_round_log_id"] == "LOG_R1_AAA"  # Round 2 origin MUST pin to Round 1 Doubao log_id!
    assert m2["feishu_record_id"] == "recMOCK0002"

    # 2. Batch reconcile both rounds with unique platform task IDs
    receipts = [
        AidpReceiptItem(run_id=run_id, round=1, task_id="7709000000000000001"),
        AidpReceiptItem(run_id=run_id, round=2, task_id="7709000000000000002"),
    ]
    brec = svc.batch_reconcile_aidp(receipts)
    assert brec["succeeded"] == 2
    assert brec["failed"] == 0

    # Verify live Feishu records received ONLY 题目ID and 状态=平台提交
    assert fake_cli.records["recMOCK0001"]["题目ID"] == "7709000000000000001"
    assert fake_cli.records["recMOCK0001"]["状态"] == ["平台提交"]
    assert fake_cli.records["recMOCK0001"]["日志ID"] == "LOG_R1_AAA"
    assert fake_cli.records["recMOCK0002"]["题目ID"] == "7709000000000000002"
    assert fake_cli.records["recMOCK0002"]["状态"] == ["平台提交"]
    assert fake_cli.records["recMOCK0002"]["原ID"] == "LOG_R1_AAA"

    # 3. Duplicate task_id across different round must be rejected (409)
    with pytest.raises(WorkbenchError) as exc_dup:
        svc.reconcile_aidp(run_id, round_no=2, task_id="7709000000000000001")
    assert exc_dup.value.error_code == "DUPLICATE_AIDP_TASK_ID"

    # 4. Final Status Audit passes for both Round 1 and Round 2 (local + live Feishu)
    audit1 = svc.verify_aidp(run_id, round_no=1)
    assert audit1.passed is True
    assert any(c.name == "feishu_live_status_submitted" and c.passed for c in audit1.checks)
    assert any(c.name == "feishu_protected_fields_untouched" and c.passed for c in audit1.checks)

    audit2 = svc.verify_aidp(run_id, round_no=2)
    assert audit2.passed is True

    # 5. Subsequent batch-export with only_unsubmitted=True yields 0 items (all reconciled!)
    batch_after = svc.batch_export_aidp(only_unsubmitted=True)
    assert batch_after["total_items"] == 0

    # 6. FastAPI /verify-aidp & /batch-export endpoints work cleanly
    app = create_app(ws, ai_provider_override=TwoRoundAI(), feishu_adapter_override=svc.ctx.get_feishu_adapter())
    client = TestClient(app)
    v_resp = client.post(f"/api/v1/runs/{run_id}/rounds/2/actions/verify-aidp")
    assert v_resp.status_code == 200
    assert v_resp.json()["audit"]["passed"] is True


def test_aidp_immutable_guard_and_record_mismatch_protection(tmp_path: Path) -> None:
    _, fake_cli, svc, run_id = _build_two_round_online_run(tmp_path)
    svc.export_aidp_manifest(run_id, round_no=2)

    # 1. If live Feishu record's log_id doesn't match local round, reconcile MUST refuse!
    fake_cli.records["recMOCK0002"]["日志ID"] = "WRONG_LOG_ID"
    with pytest.raises(WorkbenchError) as exc_mis:
        svc.reconcile_aidp(run_id, round_no=2, task_id="7709000000000000099")
    assert exc_mis.value.error_code == "AIDP_FEISHU_RECORD_MISMATCH"
    fake_cli.records["recMOCK0002"]["日志ID"] = "LOG_R2_BBB"  # restore

    # 2. If product-round-2.zip is tampered with after export, immutable guard blocks reconcile AND audit fails!
    prod_zip = svc.ctx.file_store.exports_dir(run_id) / "product-round-2.zip"
    prod_zip.write_bytes(b"TAMPERED_BYTES")
    with pytest.raises(WorkbenchError) as exc_guard:
        svc.reconcile_aidp(run_id, round_no=2, task_id="7709000000000000099")
    assert exc_guard.value.error_code == "AIDP_IMMUTABLE_GUARD_FAILED"

    audit = svc.verify_aidp(run_id, round_no=2)
    assert audit.passed is False
    assert any(c.name == "artifact_product_sha256" and not c.passed for c in audit.checks)


def test_portable_aidp_upload_skill_zip_contents() -> None:
    workbench_root = Path(__file__).resolve().parents[2]
    skill_zip = workbench_root / "dist" / "dogfooding-aidp-upload-skill.zip"
    assert skill_zip.exists()
    with zipfile.ZipFile(skill_zip) as zf:
        names = sorted(zf.namelist())
        assert "dogfooding-aidp-upload/SKILL.md" in names
        assert "dogfooding-aidp-upload/README.md" in names
        assert "dogfooding-aidp-upload/MANIFEST.json" in names
        assert "dogfooding-aidp-upload/references/manifest-schema.md" in names
        manifest = json.loads(zf.read("dogfooding-aidp-upload/MANIFEST.json").decode("utf-8"))
        assert manifest["package"] == "dogfooding-aidp-upload"
