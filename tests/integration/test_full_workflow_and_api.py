"""End-to-end integration tests: 3-round local closed loop, isolation, audit overrides, recovery, FastAPI & CLI."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from dogfood_workbench.ai.base import AIProvider
from dogfood_workbench.domain.enums import CheckResult, RunStage, UserVote
from dogfood_workbench.domain.models import CandidateInput, SourceEntry
from dogfood_workbench.domain.state_machine import StateTransitionError, WorkbenchError
from dogfood_workbench.server.app import create_app
from dogfood_workbench.services.context import WorkbenchContext
from dogfood_workbench.services.workflow_service import WorkflowService


class FakeAIProvider(AIProvider):
    def __init__(self, review_mode: str = "fail_c2") -> None:
        self.review_mode = review_mode

    def generate_question(self, context: dict[str, Any]) -> dict[str, Any]:
        rnd = context.get("round_no", 1)
        return {
            "question": (
                "先看 base/input/README.md 和 base/input/stops.csv，"
                + ("" if rnd == 1 else "补充校验字段口径并")
                + "把停运站点影响的换乘线路全部找出来，写一个能离线复跑的 base/output/solver.py，"
                + "把结果输出到 base/output/impact.json。"
            ),
            "checklist": [
                {
                    "id": "C1",
                    "requirement": "base/output/solver.py 存在且语法合法可独立运行",
                    "verification_method": "AST 语法校验并运行命令行参数",
                    "evidence_required": "rounds/round-N/output/solver.py",
                },
                {
                    "id": "C2",
                    "requirement": "base/output/impact.json 列出所有受影响线路且计数准确",
                    "verification_method": "解析 JSON 并对照 stops.csv 核对计数",
                    "evidence_required": "rounds/round-N/output/impact.json",
                },
            ],
            "reference_change": "将示例交通图替换为真实停站改道评估",
            "source_notes": ["S1: MBTA GTFS Static Feed"],
            "warnings": [],
        }

    def review_run(self, context: dict[str, Any]) -> dict[str, Any]:
        if self.review_mode == "pass_all":
            return {
                "overall_result": "pass",
                "checklist_results": [
                    {"id": "C1", "result": "pass", "observed_value": "solver.py OK", "evidence_path": "output/solver.py", "reason": "通过"},
                    {"id": "C2", "result": "pass", "observed_value": "impact.json 12 rows", "evidence_path": "output/impact.json", "reason": "通过"},
                ],
                "evidence_gaps": [],
                "retry_required": False,
                "revision_suggestions": [],
            }
        return {
            "overall_result": "failed",
            "checklist_results": [
                {"id": "C1", "result": "pass", "observed_value": "solver.py OK", "evidence_path": "output/solver.py", "reason": "通过"},
                {"id": "C2", "result": "failed", "observed_value": "missing transfer count", "evidence_path": "output/impact.json", "reason": "缺少换乘计数"},
            ],
            "evidence_gaps": [],
            "retry_required": True,
            "revision_suggestions": ["明确 impact.json 必须包含 transfer_count 字段"],
        }


def _make_sample_workspace(tmp_path: Path) -> tuple[Path, Path, Path]:
    ws = tmp_path / "ws"
    claim_csv = tmp_path / "claims.csv"
    claim_csv.write_text(
        "题目ID,参考题目,参考标题,领域,子领域\n"
        "engineering/gtfs_closure_1,GTFS 停站改道参考,GTFS 改道,工程,交通网络建模\n"
        "computing_math/crack_1,软件破解参考,破解,计算机与数学,软件保护与破解\n",
        encoding="utf-8",
    )
    WorkflowService.init_workspace(ws, claim_snapshot_source=claim_csv)

    raw_input = tmp_path / "raw_input"
    raw_input.mkdir()
    (raw_input / "README.md").write_text("# GTFS Task\nRead stops.csv\n", encoding="utf-8")
    (raw_input / "stops.csv").write_text("stop_id,name\nS1,Park St\nS2,Kendall\n", encoding="utf-8")
    return ws, claim_csv, raw_input


def _make_doubao_output(tmp_path: Path, tag: str) -> tuple[Path, str]:
    out = tmp_path / f"doubao_out_{tag}"
    out.mkdir(parents=True, exist_ok=True)
    (out / "solver.py").write_text(f"# solver {tag}\nprint('ok {tag}')\n", encoding="utf-8")
    (out / "impact.json").write_text(
        json.dumps({"round": tag, "affected": ["Red", "Green"], "count": 2}, ensure_ascii=False),
        encoding="utf-8",
    )
    fb = (
        f"反馈内容: https://www.doubao.com/thread/thread_{tag}\n"
        f"日志 ID: LOG_{tag}_999999\n"
        "-------\n"
        "设备ID: dev01\n"
    )
    return out, fb


def test_full_three_round_lifecycle_isolation_audit_and_recovery(tmp_path: Path) -> None:
    ws, _, raw_input = _make_sample_workspace(tmp_path)
    fake_ai = FakeAIProvider(review_mode="fail_c2")
    ctx = WorkbenchContext.open(ws, ai_provider_override=fake_ai)
    svc = WorkflowService(ctx)

    # 1. Select skips paused subdomain by default
    sel = svc.select_candidates(include_paused=False)
    paused_names = [d["subdomain"] for d in sel["domains"] if d["is_paused"]]
    assert paused_names == []
    assert all(c["subdomain"] != "软件保护与破解" for c in sel["claims"])

    # Preparing a paused subdomain must fail
    with pytest.raises(WorkbenchError) as exc_paused:
        svc.prepare_run(
            CandidateInput(
                title_slug="crack-test",
                domain="计算机与数学",
                subdomain="软件保护与破解",
                reference_id="computing_math/crack_1",
                input_dir=str(raw_input),
                sources=[SourceEntry(id="S1", title="Real", origin_url="https://example.org", license="MIT")],
            )
        )
    assert exc_paused.value.error_code == "SUBDOMAIN_PAUSED"

    # 2. Prepare valid run
    state = svc.prepare_run(
        CandidateInput(
            title_slug="gtfs-closure",
            domain="工程",
            subdomain="交通网络建模",
            reference_id="engineering/gtfs_closure_1",
            reference_change="改为真实 MBTA 停站影响分析",
            input_dir=str(raw_input),
            entry_files=["input/README.md"],
            sources=[SourceEntry(id="S1", title="MBTA GTFS", origin_url="https://cdn.mbta.com/gtfs.zip", license="MassDOT")],
        )
    )
    run_id = state.run_id
    assert state.stage == RunStage.DRAFT

    # Cannot skip directly to Feishu upload
    with pytest.raises(StateTransitionError):
        svc.upload_feishu(run_id, round_no=1, local_only=True)

    # 3. Round 1: Generate -> Approve -> Export -> Import -> Review (fails C2) -> Override audit -> Confirm -> Upload -> retry_required
    gen1 = svc.generate_question(run_id)
    assert gen1["validation_errors"] == []
    state = svc.approve_question(run_id, actor="tester")
    assert state.stage == RunStage.READY_FOR_DOUBAO

    pkg1 = svc.export_doubao_package(run_id, round_no=1)
    assert Path(pkg1["package_path"]).exists()

    out1, fb1 = _make_doubao_output(tmp_path, "r1")
    state = svc.import_doubao_result(
        run_id, round_no=1, output_dir=out1, feedback_raw_text=fb1, doubao_result_text="R1 done"
    )
    assert state.stage == RunStage.READY_FOR_REVIEW
    assert state.first_round_log_id == "LOG_r1_999999"

    rev1 = svc.run_review(run_id, round_no=1, use_ai=True)
    assert rev1["execution_review"]["final_overall_result"] == "failed"

    # Test human override audit trail (then restore to failed so R1 retries)
    ov = svc.override_checklist_item(
        run_id, round_no=1, item_id="C2", after_status=CheckResult.PENDING, reason="等待二次核查换乘数", actor="reviewer_a"
    )
    assert len(ov.overrides) == 1
    assert ov.overrides[0].before_value == "failed"
    assert ov.overrides[0].after_value == "pending"
    svc.override_checklist_item(
        run_id, round_no=1, item_id="C2", after_status=CheckResult.FAILED, reason="复算确认确实缺失换乘计数", actor="reviewer_a"
    )

    conf1 = svc.confirm_review(run_id, round_no=1, user_vote=UserVote.DISLIKE, vote_reason="缺少关键换乘统计字段", actor="reviewer_a")
    assert conf1["verdict"]["post_feishu_stage"] == "retry_required"

    up1 = svc.upload_feishu(run_id, round_no=1, local_only=True)
    assert up1["stage"] == "retry_required"
    feishu_doc1 = json.loads((ctx.file_store.exports_dir(run_id) / "feishu-upload.json").read_text(encoding="utf-8"))
    assert feishu_doc1["request"]["fields"]["原ID"] == ""  # Round 1 origin_id MUST be empty

    # 4. Round 2: Isolated round creation (must NOT contain Round 1 output files)
    state = svc.create_next_round(run_id, reason="补充换乘字段要求", summary="题面补充 transfer_count 口径")
    assert state.current_round == 2
    assert state.stage == RunStage.NEXT_ROUND
    r2_input = ctx.file_store.round_dir(run_id, 2) / "input"
    assert (r2_input / "README.md").exists()
    assert not (ctx.file_store.round_dir(run_id, 2) / "output" / "solver.py").exists()

    svc.generate_question(run_id)
    svc.approve_question(run_id, actor="tester")
    svc.export_doubao_package(run_id, round_no=2)

    # Importing contaminated Round 1 output directly into Round 2 must be rejected!
    with pytest.raises(WorkbenchError) as exc_contam:
        svc.import_doubao_result(run_id, round_no=2, output_dir=out1, feedback_raw_text="反馈内容: https://www.doubao.com/thread/t2\n日志 ID: LOG_r2_contam")
    assert exc_contam.value.error_code == "IMPORT_VALIDATION_FAILED"

    # Importing duplicate log_id from Round 1 must be rejected!
    out2, fb2 = _make_doubao_output(tmp_path, "r2")
    with pytest.raises(WorkbenchError) as exc_dup:
        svc.import_doubao_result(run_id, round_no=2, output_dir=out2, feedback_raw_text=fb1)
    assert exc_dup.value.error_code == "IMPORT_VALIDATION_FAILED"

    # Valid Round 2 import -> AI passes all, but user dislikes -> triggers Round 3!
    fake_ai.review_mode = "pass_all"
    svc.import_doubao_result(run_id, round_no=2, output_dir=out2, feedback_raw_text=fb2, doubao_result_text="R2 done")
    svc.run_review(run_id, round_no=2, use_ai=True)
    svc.confirm_review(run_id, round_no=2, user_vote=UserVote.DISLIKE, vote_reason="代码结构可读性差，再试一轮")
    up2 = svc.upload_feishu(run_id, round_no=2, local_only=True)
    assert up2["stage"] == "retry_required"
    feishu_doc2 = json.loads((ctx.file_store.exports_dir(run_id) / "feishu-upload.json").read_text(encoding="utf-8"))
    assert feishu_doc2["request"]["fields"]["原ID"] == "LOG_r1_999999"  # Must pin to first_round_log_id!

    # 5. Round 3: Fails -> STILL finishes, and creating Round 4 is strictly blocked!
    svc.create_next_round(run_id, reason="第三轮最终修订")
    svc.generate_question(run_id)
    svc.approve_question(run_id, actor="tester")
    svc.export_doubao_package(run_id, round_no=3)
    out3, fb3 = _make_doubao_output(tmp_path, "r3")
    fake_ai.review_mode = "fail_c2"
    svc.import_doubao_result(run_id, round_no=3, output_dir=out3, feedback_raw_text=fb3, doubao_result_text="R3 done")
    svc.run_review(run_id, round_no=3, use_ai=True)
    svc.confirm_review(run_id, round_no=3, user_vote=UserVote.DISLIKE, vote_reason="仍未满足")
    up3 = svc.upload_feishu(run_id, round_no=3, local_only=True)
    assert up3["stage"] == "finished"
    feishu_doc3 = json.loads((ctx.file_store.exports_dir(run_id) / "feishu-upload.json").read_text(encoding="utf-8"))
    assert feishu_doc3["request"]["fields"]["原ID"] == "LOG_r1_999999"

    with pytest.raises(StateTransitionError) as exc_max:
        svc.create_next_round(run_id, reason="尝试第四轮")
    assert exc_max.value.error_code == "MAX_ROUNDS_REACHED"

    # 6. AIDP Export & Reconcile (does not mutate confirmed question/review)
    aidp_exp = svc.export_aidp_manifest(run_id, round_no=3)
    assert aidp_exp["manifest"]["first_round_log_id"] == "LOG_r1_999999"
    assert aidp_exp["manifest"]["log_id"] == "LOG_r3_999999"
    reconciled = svc.reconcile_aidp(run_id, task_id="770999888777")
    assert reconciled.aidp.submitted is True
    assert reconciled.aidp.task_id == "770999888777"
    assert reconciled.feishu.status == "平台提交"

    # 7. Crash recovery / Reindex test
    ctx.db.db_path.unlink()
    ctx2 = WorkbenchContext.open(ws)
    svc2 = WorkflowService(ctx2)
    doc = svc2.doctor(reindex=True)
    assert doc["reindexed"]["runs"] == 1
    assert doc["reindexed"]["reviews"] == 3


def test_fastapi_endpoints_state_guards_and_spa(tmp_path: Path) -> None:
    ws, _, raw_input = _make_sample_workspace(tmp_path)
    app = create_app(ws, ai_provider_override=FakeAIProvider(review_mode="pass_all"))
    client = TestClient(app)

    # SPA root serves built HTML
    spa_resp = client.get("/")
    assert spa_resp.status_code == 200
    assert "Dogfooding Workbench" in spa_resp.text

    # Dashboard & Health
    assert client.get("/api/v1/health").json()["ok"] is True
    dash = client.get("/api/v1/dashboard").json()
    assert dash["counts"]["total"] == 0

    # Create run via API
    create_resp = client.post(
        "/api/v1/runs",
        json={
            "title_slug": "api-flow",
            "domain": "工程",
            "subdomain": "交通网络建模",
            "reference_id": "engineering/gtfs_closure_1",
            "input_dir": str(raw_input),
            "entry_files": ["input/README.md"],
            "sources": [{"id": "S1", "title": "MBTA", "origin_url": "https://cdn.mbta.com", "license": "MassDOT"}],
        },
    )
    assert create_resp.status_code == 200
    run_id = create_resp.json()["state"]["run_id"]

    # State guard rejects bypassing to feishu upload with 409 Conflict
    bypass = client.post(f"/api/v1/runs/{run_id}/rounds/1/actions/upload-feishu", json={"local_only": True})
    assert bypass.status_code == 409
    assert bypass.json()["error_code"] == "INVALID_STAGE_TRANSITION"

    # Generate -> Approve -> Export via API
    assert client.post(f"/api/v1/runs/{run_id}/actions/generate-question", json={}).status_code == 200
    assert client.post(f"/api/v1/runs/{run_id}/actions/approve-question", json={"actor": "web_user"}).status_code == 200
    assert client.post(f"/api/v1/runs/{run_id}/rounds/1/actions/export-doubao", json={}).status_code == 200

    # Path traversal blocked on file download endpoint
    trav = client.get(f"/api/v1/runs/{run_id}/files/../../config.toml")
    assert trav.status_code in (400, 404)

    # New Workbench UI APIs: settings hot-update, local input scanner, doctor reindex
    set_resp = client.get("/api/v1/settings")
    assert set_resp.status_code == 200
    assert set_resp.json()["config"]["ai"]["provider"] == "manual"

    upd_resp = client.put("/api/v1/settings", json={"ai": {"temperature": 0.3}})
    assert upd_resp.status_code == 200
    assert upd_resp.json()["config"]["ai"]["temperature"] == 0.3

    scan_resp = client.post("/api/v1/fs/scan-input", json={"input_dir": str(raw_input)})
    assert scan_resp.status_code == 200
    assert "input/README.md" in scan_resp.json()["suggested_entry_files"]

    doc_resp = client.post("/api/v1/doctor", json={"reindex": True})
    assert doc_resp.status_code == 200
    assert doc_resp.json()["reindexed"]["runs"] == 1


def test_cli_manual_offline_flow_subprocess(tmp_path: Path) -> None:
    ws = tmp_path / "cli_ws"
    raw_input = tmp_path / "cli_in"
    raw_input.mkdir()
    (raw_input / "README.md").write_text("# CLI Test\n", encoding="utf-8")

    def run_cli(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "dogfood_workbench.cli.app", *args],
            capture_output=True,
            text=True,
            check=False,
        )

    r_init = run_cli("init", "--workspace", str(ws), "--json")
    assert r_init.returncode == 0, r_init.stderr

    cand_file = tmp_path / "candidate.json"
    cand_file.write_text(
        json.dumps(
            {
                "title_slug": "cli-manual-demo",
                "domain": "计算机与数学",
                "subdomain": "字符串算法",
                "reference_id": "computing_math/cp_test_gen_1",
                "input_dir": str(raw_input),
                "entry_files": ["input/README.md"],
                "sources": [{"id": "S1", "title": "Debian Packages", "origin_url": "https://deb.debian.org", "license": "DFSG"}],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    r_prep = run_cli("prepare", "--workspace", str(ws), "--candidate", str(cand_file), "--json")
    assert r_prep.returncode == 0, r_prep.stderr
    run_id = json.loads(r_prep.stdout)["run_id"]

    # Manual prompt export (default AI provider is manual)
    r_gen = run_cli("generate-question", run_id, "--workspace", str(ws), "--json")
    assert r_gen.returncode == 0, r_gen.stderr
    gen_out = json.loads(r_gen.stdout)
    assert gen_out["status"] == "manual_prompt_exported"
    assert Path(gen_out["prompt_path"]).exists()

    # Manual JSON import
    manual_resp = tmp_path / "manual_gen.json"
    manual_resp.write_text(
        json.dumps(
            {
                "question": "先看 `base/input/README.md`，处理真实包名并输出 `base/output/summary.json`。",
                "checklist": [
                    {
                        "id": "C1",
                        "requirement": "生成 base/output/summary.json 且统计准确",
                        "verification_method": "解析 JSON 校验",
                        "evidence_required": "output/summary.json",
                    }
                ],
                "reference_change": "CLI 离线模式验证",
                "source_notes": ["S1"],
                "warnings": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    r_imp = run_cli("generate-question", run_id, "--workspace", str(ws), "--manual-import", str(manual_resp), "--json")
    assert r_imp.returncode == 0, r_imp.stderr
    assert json.loads(r_imp.stdout)["validation_errors"] == []

    r_app = run_cli("approve-question", run_id, "--workspace", str(ws), "--json")
    assert r_app.returncode == 0, r_app.stderr
    assert json.loads(r_app.stdout)["stage"] == "ready_for_doubao"
