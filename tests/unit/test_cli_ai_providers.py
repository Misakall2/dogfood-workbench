"""Unit and API tests for local CLI AI providers (CodexCliProvider & AgyCliProvider)."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from dogfood_workbench.ai.cli_providers import (
    AgyCliProvider,
    CliExecResult,
    CodexCliProvider,
    _make_strict_json_schema,
    unwrap_cli_json_response,
)
from dogfood_workbench.ai.openai_compat import OpenAICompatibleProvider
from dogfood_workbench.config.models import AIConfig, WorkbenchConfig
from dogfood_workbench.domain.models import (
    AIGenerationResponse,
    AIReviewResponse,
    CandidateInput,
    SourceEntry,
)
from dogfood_workbench.domain.state_machine import WorkbenchError
from dogfood_workbench.server.app import create_app
from dogfood_workbench.services.context import WorkbenchContext
from dogfood_workbench.services.workflow_service import WorkflowService

SAMPLE_GEN_RESPONSE: dict[str, Any] = {
    "question": (
        "# OpenTitan UART RTL 复位与中断回归分析\n\n"
        "请基于 `input/README.md` 与真实 RTL 文件执行仿真、检查 `INTR_STATE` 寄存器复位值，并输出完整可复现报告。\n"
        "所有产出写入 `output/report.md` 与 `output/metrics.json`。\n"
    ),
    "checklist": [
        {
            "id": "C1",
            "requirement": "核对 input/README.md 入口说明并列出待测模块",
            "verification_method": "检查 output/report.md 中是否包含模块列表与输入哈希",
            "evidence_required": "output/report.md",
        },
        {
            "id": "C2",
            "requirement": "执行仿真并记录 INTR_STATE 复位与触发波形统计",
            "verification_method": "核查 output/metrics.json 字段值",
            "evidence_required": "output/metrics.json",
        },
        {
            "id": "C3",
            "requirement": "提供可复现脚本及命令日志",
            "verification_method": "检查 output/ 目录脚本可独立执行",
            "evidence_required": "output/run.sh",
        },
    ],
    "reference_change": "将通用芯片参考题替换为真实 OpenTitan UART 复位与中断验证任务。",
    "warnings": [],
}

SAMPLE_REVIEW_RESPONSE: dict[str, Any] = {
    "overall_result": "通过",
    "recommended_user_vote": "点赞",
    "checklist_results": [
        {
            "id": "C1",
            "status": "pass",
            "observed_value": "output/report.md 完整列出 uart 模块与输入摘要",
            "evidence_path": "output/report.md",
            "reason": "证据齐全且可核验",
        }
    ],
    "evidence_gaps": [],
    "revision_suggestions": [],
    "summary": "所有检查项均有真实产物证据支撑。",
}


def test_strict_json_schema_sets_additional_properties_false() -> None:
    for cls in (AIGenerationResponse, AIReviewResponse):
        schema = _make_strict_json_schema(cls)
        assert schema["additionalProperties"] is False
        assert set(schema["required"]) == set(schema["properties"].keys())
        for def_node in schema.get("$defs", {}).values():
            if def_node.get("type") == "object":
                assert def_node["additionalProperties"] is False
                assert set(def_node["required"]) == set(def_node["properties"].keys())


def test_unwrap_cli_json_response_variants() -> None:
    direct = json.dumps(SAMPLE_GEN_RESPONSE, ensure_ascii=False)
    assert unwrap_cli_json_response(direct, expected_keys=("question", "checklist"))["question"].startswith("# OpenTitan")

    wrapped_structured = json.dumps({"session_id": "s1", "structured_output": SAMPLE_GEN_RESPONSE}, ensure_ascii=False)
    assert unwrap_cli_json_response(wrapped_structured, expected_keys=("question", "checklist"))["checklist"][0]["id"] == "C1"

    wrapped_result_str = json.dumps(
        {"type": "result", "result": f"```json\n{json.dumps(SAMPLE_REVIEW_RESPONSE, ensure_ascii=False)}\n```"},
        ensure_ascii=False,
    )
    unwrapped = unwrap_cli_json_response(wrapped_result_str, expected_keys=("overall_result", "checklist_results"))
    assert unwrapped["overall_result"] == "通过"

    nested = json.dumps({"data": {"result": SAMPLE_REVIEW_RESPONSE}}, ensure_ascii=False)
    assert unwrap_cli_json_response(nested, expected_keys=("overall_result", "checklist_results"))["recommended_user_vote"] == "点赞"


def test_codex_cli_provider_invokes_exec_with_schema_and_output_file(tmp_path: Path) -> None:
    captured: dict[str, Any] = {}

    def fake_runner(
        args: Sequence[str], stdin_text: str | None, cwd: Path | None, timeout: float
    ) -> CliExecResult:
        captured["args"] = list(args)
        captured["stdin"] = stdin_text
        captured["cwd"] = cwd
        captured["timeout"] = timeout
        schema_idx = args.index("--output-schema") + 1
        out_idx = args.index("-o") + 1
        schema_data = json.loads(Path(args[schema_idx]).read_text(encoding="utf-8"))
        assert schema_data["additionalProperties"] is False
        Path(args[out_idx]).write_text(json.dumps(SAMPLE_GEN_RESPONSE, ensure_ascii=False), encoding="utf-8")
        return CliExecResult(returncode=0, stdout="", stderr="")

    cfg = AIConfig(
        provider="codex_cli",
        codex_bin="codex",
        codex_model="o3",
        codex_profile="work",
        codex_sandbox="read-only",
        cli_timeout_seconds=180.0,
    )
    provider = CodexCliProvider(cfg, run_dir=tmp_path, runner=fake_runner)
    resp = provider.generate_question({"domain": "芯片与半导体", "subdomain": "数字前端"})

    assert resp["checklist"][0]["id"] == "C1"
    assert "exec" in captured["args"]
    assert "--skip-git-repo-check" in captured["args"]
    assert "--ephemeral" in captured["args"]
    assert captured["args"][captured["args"].index("-m") + 1] == "o3"
    assert captured["args"][captured["args"].index("-p") + 1] == "work"
    assert captured["args"][-1] == "-"
    assert "芯片与半导体" in (captured["stdin"] or "")
    assert captured["timeout"] == 180.0


def test_codex_cli_provider_error_and_timeout(tmp_path: Path) -> None:
    cfg = AIConfig(provider="codex_cli", cli_timeout_seconds=15.0)

    def fail_runner(*_args: Any) -> CliExecResult:
        return CliExecResult(returncode=2, stdout="", stderr="auth expired")

    with pytest.raises(WorkbenchError) as exc_info:
        CodexCliProvider(cfg, run_dir=tmp_path, runner=fail_runner).review_run({"run_id": "r1"})
    assert exc_info.value.error_code == "CODEX_CLI_FAILED"

    def timeout_runner(*_args: Any) -> CliExecResult:
        raise subprocess.TimeoutExpired(cmd=["codex"], timeout=15.0)

    with pytest.raises(WorkbenchError) as exc_to:
        CodexCliProvider(cfg, run_dir=tmp_path, runner=timeout_runner).review_run({"run_id": "r1"})
    assert exc_to.value.error_code == "CODEX_CLI_TIMEOUT"


def test_agy_cli_provider_invokes_print_mode_and_unwraps_envelope(tmp_path: Path) -> None:
    captured: dict[str, Any] = {}

    def fake_runner(
        args: Sequence[str], stdin_text: str | None, cwd: Path | None, timeout: float
    ) -> CliExecResult:
        captured["args"] = list(args)
        captured["stdin"] = stdin_text
        captured["cwd"] = cwd
        captured["timeout"] = timeout
        schema_idx = args.index("--json-schema") + 1
        schema_data = json.loads(Path(args[schema_idx]).read_text(encoding="utf-8"))
        assert schema_data["additionalProperties"] is False
        envelope = {
            "conversation_id": "conv-1",
            "status": "SUCCESS",
            "response": json.dumps(SAMPLE_REVIEW_RESPONSE, ensure_ascii=False),
            "structured_output": SAMPLE_REVIEW_RESPONSE,
        }
        return CliExecResult(returncode=0, stdout=json.dumps(envelope, ensure_ascii=False), stderr="")

    cfg = AIConfig(
        provider="agy_cli",
        agy_bin="agy",
        agy_model="gemini-3-pro",
        agy_effort="high",
        agy_sandbox=True,
        cli_timeout_seconds=240.0,
    )
    provider = AgyCliProvider(cfg, run_dir=tmp_path, runner=fake_runner)
    resp = provider.review_run({"run_id": "demo-run"})

    assert resp["overall_result"] == "通过"
    assert "--print" not in captured["args"]  # Must use --print=<prompt>, never bare --print before flags
    assert any(a.startswith("--print=") and "demo-run" in a for a in captured["args"])
    assert captured["args"][-1].startswith("--print=")
    assert "--output-format" in captured["args"]
    assert captured["args"][captured["args"].index("--model") + 1] == "gemini-3-pro"
    assert captured["args"][captured["args"].index("--effort") + 1] == "high"
    assert "--sandbox" in captured["args"]
    assert captured["args"][captured["args"].index("--print-timeout") + 1] == "240s"


def test_agy_cli_provider_raises_clear_error_on_json_error_envelope(tmp_path: Path) -> None:
    err_envelope = {
        "conversation_id": "",
        "status": "ERROR",
        "response": "",
        "error": 'invalid model selection (--model "Gemini 4 Hydrogen" --effort "medium"): --effort is not supported for model "Gemini 4 Hydrogen"',
        "finished_reason": "error",
    }

    def err_runner(*_args: Any) -> CliExecResult:
        return CliExecResult(returncode=1, stdout=json.dumps(err_envelope), stderr="")

    cfg = AIConfig(provider="agy_cli", agy_model="Gemini 4 Hydrogen", agy_effort="medium")
    with pytest.raises(WorkbenchError) as exc_info:
        AgyCliProvider(cfg, run_dir=tmp_path, runner=err_runner).generate_question({"domain": "工程"})
    assert exc_info.value.error_code == "AGY_CLI_FAILED"
    assert exc_info.value.status_code == 502
    assert "gemini-4-hydrogen-medium" in exc_info.value.message


def test_per_stage_provider_routing_in_context(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    WorkflowService.init_workspace(tmp_path)
    ctx = WorkbenchContext.open(tmp_path)
    ctx.config = WorkbenchConfig(
        ai=AIConfig(
            provider="codex_cli",
            provider_generation="codex_cli",
            provider_review="agy_cli",
        )
    )
    gen_p = ctx.get_ai_provider(run_id="r1", round_no=1, task="generation")
    rev_p = ctx.get_ai_provider(run_id="r1", round_no=1, task="review")
    assert isinstance(gen_p, CodexCliProvider)
    assert isinstance(rev_p, AgyCliProvider)

    # Mix OpenAI API for generation and Codex CLI for review
    ctx.config.ai.provider = "openai"
    ctx.config.ai.provider_generation = ""
    ctx.config.ai.provider_review = "codex_cli"
    monkeypatch.setenv("DOGFOOD_AI_API_KEY", "sk-test-dummy-key")
    assert isinstance(ctx.get_ai_provider(run_id="r1", round_no=1, task="generation"), OpenAICompatibleProvider)
    assert isinstance(ctx.get_ai_provider(run_id="r1", round_no=1, task="review"), CodexCliProvider)


def test_settings_api_and_cli_generation_end_to_end(tmp_path: Path) -> None:
    WorkflowService.init_workspace(tmp_path)
    src_dir = tmp_path / "src_materials"
    src_dir.mkdir()
    (src_dir / "README.md").write_text("# OpenTitan UART\nReal RTL files.\n", encoding="utf-8")

    def fake_cli_runner(
        args: Sequence[str], _stdin_text: str | None, _cwd: Path | None, _timeout: float
    ) -> CliExecResult:
        if "-o" in args:
            out_path = Path(args[args.index("-o") + 1])
            out_path.write_text(json.dumps(SAMPLE_GEN_RESPONSE, ensure_ascii=False), encoding="utf-8")
            return CliExecResult(returncode=0, stdout="", stderr="")
        return CliExecResult(
            returncode=0,
            stdout=json.dumps({"structured_output": SAMPLE_GEN_RESPONSE}, ensure_ascii=False),
            stderr="",
        )

    app = create_app(tmp_path, ai_cli_runner=fake_cli_runner)
    client = TestClient(app)

    # 1. GET settings includes cli_tools detection
    s0 = client.get("/api/v1/settings")
    assert s0.status_code == 200
    body0 = s0.json()
    assert "cli_tools" in body0
    assert "codex_cli" in body0["cli_tools"]
    assert "agy_cli" in body0["cli_tools"]

    # 2. Switch to codex_cli for generation and agy_cli for review
    s1 = client.put(
        "/api/v1/settings",
        json={
            "ai": {
                "provider": "codex_cli",
                "provider_generation": "codex_cli",
                "provider_review": "agy_cli",
                "codex_sandbox": "read-only",
                "agy_effort": "high",
                "cli_timeout_seconds": 200,
            }
        },
    )
    assert s1.status_code == 200
    assert s1.json()["config"]["ai"]["provider"] == "codex_cli"
    assert s1.json()["config"]["ai"]["provider_review"] == "agy_cli"

    # Dashboard reflects per-stage providers
    dash = client.get("/api/v1/dashboard").json()
    assert dash["ai_provider_generation"] == "codex_cli"
    assert dash["ai_provider_review"] == "agy_cli"

    # 3. Prepare a run and invoke generate-question via CodexCliProvider
    prep = client.post(
        "/api/v1/runs",
        json=CandidateInput(
            run_id="cli-e2e-run",
            title_slug="uart-cli",
            domain="芯片与半导体",
            subdomain="数字前端",
            software="Verilator",
            reference_id="REF-CLI-1",
            reference_summary="UART RTL verification",
            reference_change="Switch to OpenTitan UART",
            input_dir=str(src_dir),
            entry_files=["input/README.md"],
            sources=[
                SourceEntry(
                    id="S1",
                    title="OpenTitan UART",
                    origin_url="https://github.com/lowRISC/opentitan",
                    version_or_release="v1.0",
                    license="Apache-2.0",
                    is_synthetic=False,
                )
            ],
        ).model_dump(mode="json"),
    )
    assert prep.status_code == 200

    gen = client.post("/api/v1/runs/cli-e2e-run/actions/generate-question", json={"actor": "web"})
    assert gen.status_code == 200
    assert gen.json()["status"] == "generated"
    assert gen.json()["validation_errors"] == []

    # 4. Also switch generation to agy_cli with expert difficulty + custom instructions
    client.put("/api/v1/settings", json={"ai": {"provider_generation": "agy_cli"}})
    gen2 = client.post(
        "/api/v1/runs/cli-e2e-run/actions/generate-question",
        json={
            "actor": "web",
            "difficulty_level": "expert",
            "custom_instructions": "必须用 C++17 编译并包含对抗性边界测试",
        },
    )
    assert gen2.status_code == 200
    assert gen2.json()["status"] == "generated"

    detail = client.get("/api/v1/runs/cli-e2e-run").json()
    assert detail["question_context"]["difficulty_level"] == "expert"
    assert "C++17" in detail["question_context"]["custom_instructions"]
    assert detail["run_dir"].endswith("cli-e2e-run")
    gen_req = detail["ai_artifacts"]["generation_request"]
    assert gen_req["difficulty_profile"]["level"] == "expert"
    assert gen_req["difficulty_profile"]["checklist_range"] == "8~12 条"


def test_approve_allowed_directly_when_ai_returns_non_blocking_warning(tmp_path: Path) -> None:
    WorkflowService.init_workspace(tmp_path)
    src_dir = tmp_path / "src_materials"
    src_dir.mkdir()
    (src_dir / "README.md").write_text("# OpenTitan UART\nReal RTL files.\n", encoding="utf-8")

    resp_with_warning = {
        **SAMPLE_GEN_RESPONSE,
        "warnings": ["提示：已自动采用工作区真实素材重构题面"],
    }

    def warn_cli_runner(
        args: Sequence[str], _stdin_text: str | None, _cwd: Path | None, _timeout: float
    ) -> CliExecResult:
        return CliExecResult(
            returncode=0,
            stdout=json.dumps({"structured_output": resp_with_warning}, ensure_ascii=False),
            stderr="",
        )

    app = create_app(tmp_path, ai_cli_runner=warn_cli_runner)
    client = TestClient(app)
    client.put("/api/v1/settings", json={"ai": {"provider": "agy_cli"}})
    client.post(
        "/api/v1/runs",
        json=CandidateInput(
            run_id="warn-approve-run",
            title_slug="warn-approve",
            domain="芯片与半导体",
            subdomain="数字前端",
            software="Verilator",
            reference_id="REF-WARN-1",
            reference_summary="UART RTL verification",
            reference_change="",
            input_dir=str(src_dir),
            entry_files=["input/README.md"],
            sources=[
                SourceEntry(
                    id="S1",
                    title="OpenTitan UART",
                    origin_url="https://github.com/lowRISC/opentitan",
                    version_or_release="v1.0",
                    license="Apache-2.0",
                    is_synthetic=False,
                )
            ],
        ).model_dump(mode="json"),
    )

    gen = client.post("/api/v1/runs/warn-approve-run/actions/generate-question", json={"actor": "web"})
    assert gen.status_code == 200
    assert gen.json()["validation_errors"] == []
    assert gen.json()["state"]["ai_question_status"] == "warning"

    detail = client.get("/api/v1/runs/warn-approve-run").json()
    assert "approve_question" in detail["allowed_actions"]

    approve = client.post("/api/v1/runs/warn-approve-run/actions/approve-question", json={"actor": "web"})
    assert approve.status_code == 200
    assert approve.json()["state"]["stage"] == "ready_for_doubao"


def test_ai_material_curation_validates_real_formats_and_rejects_broken_or_placeholder(tmp_path: Path) -> None:
    from dogfood_workbench.domain.models import AIMaterialFile
    from dogfood_workbench.validators.source_validator import validate_ai_material_files

    # 1. Valid CSV + JSON + Python pass deterministic integrity verification
    good_files = [
        AIMaterialFile(
            filename="nodes.csv",
            content="id,lat,lon,demand\n1,39.9042,116.4074,120\n2,31.2304,121.4737,200\n3,22.5431,114.0579,150\n4,30.5728,104.0668,95\n",
        ),
        AIMaterialFile(
            filename="constraints.json",
            content=json.dumps({"max_vehicles": 8, "capacity": 300, "metric": "haversine_km"}),
        ),
        AIMaterialFile(
            filename="evaluator.py",
            content="import math\n\ndef haversine(a: float, b: float) -> float:\n    return abs(a - b) * 111.0\n",
        ),
    ]
    errs, passed = validate_ai_material_files(good_files)
    assert errs == []
    assert len(passed) == 3

    # 2. Broken JSON, malformed CSV, and TODO placeholder are rejected
    bad_files = [
        AIMaterialFile(filename="broken.json", content="{not valid json"),
        AIMaterialFile(filename="bad.csv", content="a,b,c\n1,2\n3,4,5\n6,7,8\n"),
        AIMaterialFile(filename="stub.md", content="TODO: fill real dataset later with lorem ipsum data"),
    ]
    bad_errs, _ = validate_ai_material_files(bad_files)
    assert len(bad_errs) >= 3

    # 3. End-to-end API curation via CLI runner writes verified files & updates source_manifest
    WorkflowService.init_workspace(tmp_path)
    good_pack = {
        "title": "城市物流路径约束基准数据",
        "source_basis": "deterministic_engineering_benchmark",
        "origin_reference": "Solomon VRPTW standard formulation & WGS-84 coordinates",
        "license": "MIT",
        "description": "包含中国主要枢纽坐标与容量约束的标准路径优化基准",
        "entry_readme": "# 路径优化基准输入说明\n\n包含节点表 `base/input/source/nodes.csv` 与约束文件 `base/input/source/constraints.json`。",
        "files": [f.model_dump() for f in good_files],
        "data_integrity_notes": ["全部坐标为真实 WGS-84 经纬度", "CSV 列数与 JSON 字段完整自洽"],
    }

    def curate_runner(
        _args: Sequence[str], _stdin_text: str | None, _cwd: Path | None, _timeout: float
    ) -> CliExecResult:
        return CliExecResult(
            returncode=0,
            stdout=json.dumps({"structured_output": good_pack}, ensure_ascii=False),
            stderr="",
        )

    app = create_app(tmp_path, ai_cli_runner=curate_runner)
    client = TestClient(app)
    client.put("/api/v1/settings", json={"ai": {"provider": "agy_cli"}})
    batch = client.post(
        "/api/v1/runs/batch-create",
        json={
            "items": [
                {
                    "domain": "计算机与数学",
                    "subdomain": "算法设计与分析",
                    "reference_id": "REF-CURATE-1",
                    "title": "vrp-benchmark",
                    "reference_summary": "车辆路径约束优化",
                }
            ],
            "auto_source": False,
            "auto_generate": False,
        },
    )
    assert batch.status_code == 200
    rid = batch.json()["run_ids"][0]

    res = client.post(f"/api/v1/runs/{rid}/materials/curate-ai", json={"custom_query": "WGS-84 VRPTW"})
    assert res.status_code == 200
    body = res.json()
    assert body["mode"] == "ai_curated_verified"
    assert body["downloaded_count"] == 3
    assert body["validation_errors"] == []
    assert (tmp_path / "runs" / rid / "input" / "source" / "nodes.csv").exists()
    assert (tmp_path / "runs" / rid / "input" / "README.md").exists()


def test_delete_and_batch_delete_runs_clean_disk_and_db(tmp_path: Path) -> None:
    WorkflowService.init_workspace(tmp_path)
    app = create_app(tmp_path)
    client = TestClient(app)

    batch = client.post(
        "/api/v1/runs/batch-create",
        json={
            "items": [
                {"domain": "工程", "subdomain": "EDA 工具链", "reference_id": "DEL-1", "title": "del-one"},
                {"domain": "工程", "subdomain": "EDA 工具链", "reference_id": "DEL-2", "title": "del-two"},
                {"domain": "工程", "subdomain": "EDA 工具链", "reference_id": "DEL-3", "title": "del-three"},
            ],
            "auto_source": False,
            "auto_generate": False,
        },
    )
    assert batch.status_code == 200
    r1, r2, r3 = batch.json()["run_ids"]
    assert (tmp_path / "runs" / r1).exists()

    # Single delete removes folder + DB row
    d1 = client.delete(f"/api/v1/runs/{r1}")
    assert d1.status_code == 200
    assert d1.json()["deleted"] is True
    assert not (tmp_path / "runs" / r1).exists()
    remaining_ids = [r["run_id"] for r in client.get("/api/v1/runs").json()["runs"]]
    assert r1 not in remaining_ids

    # Batch delete removes remaining two
    d_batch = client.post("/api/v1/runs/batch-delete", json={"run_ids": [r2, r3]})
    assert d_batch.status_code == 200
    assert set(d_batch.json()["deleted"]) == {r2, r3}
    assert not (tmp_path / "runs" / r2).exists()
    assert not (tmp_path / "runs" / r3).exists()
    assert client.get("/api/v1/runs").json()["runs"] == []


def test_batch_pipeline_respects_concurrency_and_runs_in_parallel(tmp_path: Path) -> None:
    import threading
    import time

    WorkflowService.init_workspace(tmp_path)
    src_dir = tmp_path / "src_materials"
    src_dir.mkdir()
    (src_dir / "README.md").write_text("# OpenTitan UART\nReal RTL files.\n", encoding="utf-8")

    active_lock = threading.Lock()
    active_count = 0
    max_active = 0
    barrier = threading.Barrier(3, timeout=5.0)

    def concurrent_cli_runner(
        _args: Sequence[str], _stdin_text: str | None, _cwd: Path | None, _timeout: float
    ) -> CliExecResult:
        nonlocal active_count, max_active
        with active_lock:
            active_count += 1
            max_active = max(max_active, active_count)
        try:
            # All 3 concurrent workers must arrive together to prove genuine parallelism
            barrier.wait()
            time.sleep(0.05)
        finally:
            with active_lock:
                active_count -= 1
        return CliExecResult(
            returncode=0,
            stdout=json.dumps({"structured_output": SAMPLE_GEN_RESPONSE}, ensure_ascii=False),
            stderr="",
        )

    ctx = WorkbenchContext.open(tmp_path, ai_cli_runner=concurrent_cli_runner)
    ctx.config.ai.provider = "agy_cli"
    svc = WorkflowService(ctx)

    run_ids: list[str] = []
    for i in range(3):
        st = svc.prepare_run(
            CandidateInput(
                run_id=f"conc-run-{i + 1}",
                title_slug=f"conc-{i + 1}",
                domain="芯片与半导体",
                subdomain="数字前端",
                software="Verilator",
                reference_id=f"REF-CONC-{i + 1}",
                reference_summary="UART RTL verification",
                reference_change="OpenTitan UART",
                input_dir=str(src_dir),
                entry_files=["input/README.md"],
                sources=[
                    SourceEntry(
                        id="S1",
                        title="OpenTitan UART",
                        origin_url="https://github.com/lowRISC/opentitan",
                        version_or_release="v1.0",
                        license="Apache-2.0",
                        is_synthetic=False,
                    )
                ],
            )
        )
        run_ids.append(st.run_id)

    results = svc.run_batch_ai_pipeline(
        run_ids, auto_source=False, auto_generate=True, concurrency=3
    )
    assert len(results) == 3
    assert all(r["status"] == "ok" and r["generated"] for r in results)
    assert [r["run_id"] for r in results] == run_ids
    assert max_active == 3


def test_sourcing_discovers_github_subdirectories_and_rejects_pdf_only_zenodo(tmp_path: Path) -> None:
    import httpx

    from dogfood_workbench.adapters.sourcing import PublicMaterialSourcer

    def mock_http(url: str, params: dict[str, Any] | None = None) -> httpx.Response:
        if "api.github.com/search/repositories" in url:
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "full_name": "org/alu-asic",
                            "description": "8-bit ALU RTL and testbench",
                            "html_url": "https://github.com/org/alu-asic",
                            "default_branch": "main",
                            "pushed_at": "2026-11-20T00:00:00Z",
                            "stargazers_count": 50,
                            "license": {"spdx_id": "MIT"},
                        }
                    ]
                },
            )
        if "/git/trees/main" in url:
            return httpx.Response(
                200,
                json={
                    "tree": [
                        {"type": "blob", "path": "README.md", "size": 300},
                        {"type": "blob", "path": "src/alu.v", "size": 1200},
                        {"type": "blob", "path": "src/alu_tb.v", "size": 900},
                    ]
                },
            )
        if "zenodo.org/api/records" in url:
            assert (params or {}).get("type") == "dataset"
            assert (params or {}).get("sort") == "bestmatch"
            return httpx.Response(
                200,
                json={
                    "hits": {
                        "hits": [
                            {
                                "id": 1,
                                "metadata": {"title": "Irrelevant Paper Only"},
                                "files": [{"key": "07.pdf", "size": 10000, "links": {"self": "https://zenodo.org/07.pdf"}}],
                            },
                            {
                                "id": 2,
                                "metadata": {"title": "Real Spatial Expression Dataset"},
                                "files": [
                                    {"key": "counts.csv", "size": 5000, "links": {"self": "https://zenodo.org/counts.csv"}}
                                ],
                            },
                        ]
                    }
                },
            )
        if "raw.githubusercontent.com/org/alu-asic/main/src/alu.v" in url:
            return httpx.Response(200, content=b"module alu(input [7:0] a, output [7:0] y); assign y = a; endmodule\n")
        if "raw.githubusercontent.com/org/alu-asic/main/src/alu_tb.v" in url:
            return httpx.Response(200, content=b"module alu_tb; endmodule\n")
        if "raw.githubusercontent.com/org/alu-asic/main/README.md" in url:
            return httpx.Response(200, content=b"# ALU ASIC\n")
        return httpx.Response(404)

    sourcer = PublicMaterialSourcer(http_get=mock_http)
    _, cands = sourcer.search_candidates(domain="工程", subdomain="EDA 工具链")
    gh = [c for c in cands if c.provider == "github"]
    zn = [c for c in cands if c.provider == "zenodo"]
    assert len(gh) == 1
    assert any(f.name == "src/alu.v" for f in gh[0].files)
    # Paper-only Zenodo PDF record is filtered out, leaving only real CSV dataset
    assert len(zn) == 1
    assert zn[0].title == "Real Spatial Expression Dataset"

    # Download preserves src/alu.v cleanly inside input/source/
    entry, downloaded = sourcer.download_candidate(gh[0], run_dir=tmp_path)
    assert (tmp_path / "input" / "source" / "src" / "alu.v").exists()
    assert len(downloaded) >= 2
    assert entry.origin_url == "https://github.com/org/alu-asic"


def test_question_validator_blocks_local_host_paths(tmp_path: Path) -> None:
    from dogfood_workbench.domain.models import ChecklistItem, SourceManifest
    from dogfood_workbench.validators.question_validator import validate_question_and_checklist

    (tmp_path / "input").mkdir()
    (tmp_path / "input" / "README.md").write_text("# Entry\n", encoding="utf-8")
    manifest = SourceManifest(
        provenance_verified=True,
        entry_files=["input/README.md"],
        sources=[
            SourceEntry(
                id="S1",
                title="Demo",
                origin_url="https://github.com/org/demo",
                license="MIT",
            )
        ],
    )
    checklist = [
        ChecklistItem(
            id="C1",
            requirement="生成 output/report.md",
            verification_method="检查文件存在",
            evidence_required="output/report.md",
        )
    ]
    bad_q = "请打开 /Users/alice/work/live-workspace/runs/01-demo/input/README.md，把结果写到 output/report.md。"
    errors, _ = validate_question_and_checklist(
        run_dir=tmp_path,
        reference_id="REF-1",
        claim_exists=True,
        has_claim_catalog=True,
        question_md=bad_q,
        checklist=checklist,
        manifest=manifest,
    )
    assert any("本机绝对路径" in e for e in errors)

    good_q = "先看一下当前目录下的input/README.md，按说明完成分析并把最终结果保存到output/report.md，包含完整定量检验与边界覆盖。"
    errors_ok, _ = validate_question_and_checklist(
        run_dir=tmp_path,
        reference_id="REF-1",
        claim_exists=True,
        has_claim_catalog=True,
        question_md=good_q,
        checklist=checklist,
        manifest=manifest,
    )
    assert errors_ok == []


def test_fix_warnings_remediates_materials_and_injects_prior_warnings(tmp_path: Path) -> None:
    WorkflowService.init_workspace(tmp_path)
    src_dir = tmp_path / "src_materials"
    src_dir.mkdir()
    (src_dir / "README.md").write_text("# Entry\n", encoding="utf-8")

    call_log: list[str] = []

    def smart_runner(
        args: Sequence[str], _stdin_text: str | None, _cwd: Path | None, _timeout: float
    ) -> CliExecResult:
        prompt_arg = next((a for a in args if a.startswith("--print=")), "")
        if "输入素材构建专家" in prompt_arg:
            call_log.append("curate")
            pack = {
                "title": "完整 Verilog 形式验证包",
                "source_basis": "deterministic_engineering_benchmark",
                "origin_reference": "SymbiYosys standard benchmark",
                "license": "MIT",
                "description": "成对 Verilog 与 SBY 文件",
                "entry_readme": "# 入口\n\n见 `input/source/rtl.sv`。",
                "files": [
                    {
                        "filename": "rtl.sv",
                        "content": "module rtl(input logic clk, output logic y); assign y = clk; endmodule\n",
                        "verification_note": "valid sv",
                    }
                ],
                "data_integrity_notes": ["语法合法"],
            }
            return CliExecResult(returncode=0, stdout=json.dumps({"structured_output": pack}, ensure_ascii=False), stderr="")
        if not call_log:
            call_log.append("gen_initial_warn")
            first = {
                **SAMPLE_GEN_RESPONSE,
                "warnings": ["工作区 input/ 素材存在实质性缺失：仅包含 README，缺少 rtl.sv 源码。"],
            }
            return CliExecResult(returncode=0, stdout=json.dumps({"structured_output": first}, ensure_ascii=False), stderr="")
        call_log.append("gen_fixed")
        assert "针对上一版题目的警告/错误进行定向修复" in prompt_arg
        assert "实质性缺失" in prompt_arg
        return CliExecResult(
            returncode=0,
            stdout=json.dumps({"structured_output": SAMPLE_GEN_RESPONSE}, ensure_ascii=False),
            stderr="",
        )

    app = create_app(tmp_path, ai_cli_runner=smart_runner)
    client = TestClient(app)
    client.put("/api/v1/settings", json={"ai": {"provider": "agy_cli"}})
    client.post(
        "/api/v1/runs",
        json=CandidateInput(
            run_id="fix-warn-run",
            title_slug="fix-warn",
            domain="工程",
            subdomain="形式验证与语义分析",
            software="Yosys",
            reference_id="REF-FW-1",
            reference_summary="Formal verification",
            reference_change="",
            input_dir=str(src_dir),
            entry_files=["input/README.md"],
            sources=[
                SourceEntry(
                    id="S1",
                    title="Initial",
                    origin_url="https://github.com/org/init",
                    version_or_release="v1",
                    license="MIT",
                    is_synthetic=False,
                )
            ],
        ).model_dump(mode="json"),
    )

    g1 = client.post("/api/v1/runs/fix-warn-run/actions/generate-question", json={"actor": "web"})
    assert g1.status_code == 200
    assert g1.json()["state"]["ai_question_status"] == "warning"

    fixed = client.post(
        "/api/v1/runs/fix-warn-run/actions/fix-warnings",
        json={"fix_materials": "auto", "difficulty_level": "hard"},
    )
    assert fixed.status_code == 200
    body = fixed.json()
    assert body["materials_remediated"] is True
    assert body["warnings"] == []
    assert body["state"]["ai_question_status"] == "generated"
    assert call_log == ["gen_initial_warn", "curate", "gen_fixed"]
    assert (tmp_path / "runs" / "fix-warn-run" / "input" / "source" / "rtl.sv").exists()


def test_autopilot_strict_zero_warning_gate_and_batch_approve_export(tmp_path: Path) -> None:
    WorkflowService.init_workspace(tmp_path)
    src_dir = tmp_path / "src_materials"
    src_dir.mkdir()
    (src_dir / "README.md").write_text("# OpenTitan UART\nReal RTL files.\n", encoding="utf-8")

    # Run 1 starts clean (0 warnings) -> auto-approved & exported to awaiting_user_execution
    # Run 2 always keeps a warning even after 1-pass auto-fix -> MUST stay in draft (NOT auto-approved!)
    def selective_runner(
        args: Sequence[str], _stdin_text: str | None, _cwd: Path | None, _timeout: float
    ) -> CliExecResult:
        prompt_arg = next((a for a in args if a.startswith("--print=")), "")
        if "auto-warn-run" in prompt_arg:
            warned = {**SAMPLE_GEN_RESPONSE, "warnings": ["仍有一条需人工核对的告警"]}
            return CliExecResult(returncode=0, stdout=json.dumps({"structured_output": warned}, ensure_ascii=False), stderr="")
        return CliExecResult(
            returncode=0,
            stdout=json.dumps({"structured_output": SAMPLE_GEN_RESPONSE}, ensure_ascii=False),
            stderr="",
        )

    app = create_app(tmp_path, ai_cli_runner=selective_runner)
    client = TestClient(app)
    client.put("/api/v1/settings", json={"ai": {"provider": "agy_cli"}})

    for rid in ("auto-clean-run", "auto-warn-run", "manual-clean-run"):
        client.post(
            "/api/v1/runs",
            json=CandidateInput(
                run_id=rid,
                title_slug=rid,
                domain="芯片与半导体",
                subdomain="数字前端",
                software="Verilator",
                reference_id=f"REF-{rid}",
                reference_summary="UART RTL verification",
                reference_change="OpenTitan UART",
                input_dir=str(src_dir),
                entry_files=["input/README.md"],
                sources=[
                    SourceEntry(
                        id="S1",
                        title="OpenTitan UART",
                        origin_url="https://github.com/lowRISC/opentitan",
                        version_or_release="v1.0",
                        license="Apache-2.0",
                        is_synthetic=False,
                    )
                ],
            ).model_dump(mode="json"),
        )

    # 1. Autopilot pipeline on clean + warned runs
    res = client.post(
        "/api/v1/runs/batch-pipeline",
        json={
            "run_ids": ["auto-clean-run", "auto-warn-run"],
            "auto_source": False,
            "auto_generate": True,
            "auto_fix_warnings": True,
            "auto_approve_and_export": True,
            "concurrency": 2,
        },
    )
    assert res.status_code == 200

    clean_det = client.get("/api/v1/runs/auto-clean-run").json()
    assert clean_det["state"]["stage"] == "awaiting_user_execution"
    assert (tmp_path / "runs" / "auto-clean-run" / "rounds" / "round-1" / "doubao_package.md").exists()

    warn_det = client.get("/api/v1/runs/auto-warn-run").json()
    assert warn_det["state"]["stage"] == "draft"  # Strictly blocked from auto-approve because warnings != 0!
    assert len(warn_det["state"]["question"]["warnings"]) == 1

    # 2. Generate manual-clean-run in draft, then test batch-approve-export skips warned & approves clean
    client.post("/api/v1/runs/manual-clean-run/actions/generate-question", json={"actor": "web"})
    ba = client.post(
        "/api/v1/runs/batch-approve-export",
        json={"run_ids": ["manual-clean-run", "auto-warn-run"], "require_zero_warnings": True},
    )
    assert ba.status_code == 200
    ba_body = ba.json()
    assert [x["run_id"] for x in ba_body["succeeded"]] == ["manual-clean-run"]
    assert [x["run_id"] for x in ba_body["skipped"]] == ["auto-warn-run"]
    assert "0 警告" in ba_body["skipped"][0]["reason"]

    # 3. GET /api/v1/runs includes doubao_work_dir and has_question for 1-click inline copy
    runs_list = client.get("/api/v1/runs").json()["runs"]
    clean_row = next(r for r in runs_list if r["run_id"] == "auto-clean-run")
    assert clean_row["has_question"] is True
    assert clean_row["doubao_work_dir"].endswith("auto-clean-run")


def test_question_single_line_normalizer_and_newline_validator(tmp_path: Path) -> None:
    from dogfood_workbench.domain.models import ChecklistItem, SourceManifest
    from dogfood_workbench.validators.question_validator import (
        normalize_question_single_line,
        validate_question_and_checklist,
    )

    multiline = (
        "### 任务说明\n\n"
        "先看 `input/README.md` 文件，重点做 **确定性对抗边界压测** 与 *全量回归*。\n\n"
        "  - 第一步：用 `g++ -O2 -std=c++17` 编译 `sky130_fd_sc_hd__nand2` 和 `*.v`。\n"
        "  - 第二步：输出到 `output/report.md`。\n"
    )
    single = normalize_question_single_line(multiline)
    assert "\n" not in single
    assert "\r" not in single
    assert "**" not in single
    assert "`" not in single
    assert "###" not in single
    assert "确定性对抗边界压测" in single
    assert "全量回归" in single
    assert "g++ -O2 -std=c++17" in single  # Preserves essential CLI spaces
    assert "sky130_fd_sc_hd__nand2" in single  # Preserves technical double underscores
    assert "*.v" in single  # Preserves file glob asterisk
    assert "先看input/README.md文件" in single  # Strips backticks & redundant CJK-adjacent spaces

    # Validator rejects raw newlines or Markdown formatting symbols if bypassed
    (tmp_path / "input").mkdir()
    (tmp_path / "input" / "README.md").write_text("# Entry\n", encoding="utf-8")
    manifest = SourceManifest(
        provenance_verified=True,
        entry_files=["input/README.md"],
        sources=[SourceEntry(id="S1", title="Demo", origin_url="https://github.com/org/demo", license="MIT")],
    )
    checklist = [
        ChecklistItem(
            id="C1",
            requirement="生成 output/report.md",
            verification_method="检查文件存在",
            evidence_required="output/report.md",
        )
    ]
    errs, _ = validate_question_and_checklist(
        run_dir=tmp_path,
        reference_id="REF-1",
        claim_exists=True,
        has_claim_catalog=True,
        question_md="这是第二轮重试任务，先看input/README.md，做**确定性对抗边界压测**，\n把结果写到output/report.md，要求完整可复现并包含全部边界校验。",
        checklist=checklist,
        manifest=manifest,
    )
    assert any("回车或换行" in e for e in errs)
    assert any("Markdown" in e for e in errs)
    assert any("轮次或上下文" in e for e in errs)


def test_import_doubao_auto_detects_top_level_run_output_dir(tmp_path: Path) -> None:
    WorkflowService.init_workspace(tmp_path)
    src_dir = tmp_path / "src_materials"
    src_dir.mkdir()
    (src_dir / "README.md").write_text("# Entry\n", encoding="utf-8")

    def ok_runner(
        _args: Sequence[str], _stdin_text: str | None, _cwd: Path | None, _timeout: float
    ) -> CliExecResult:
        return CliExecResult(
            returncode=0,
            stdout=json.dumps({"structured_output": SAMPLE_GEN_RESPONSE}, ensure_ascii=False),
            stderr="",
        )

    app = create_app(tmp_path, ai_cli_runner=ok_runner)
    client = TestClient(app)
    client.put("/api/v1/settings", json={"ai": {"provider": "agy_cli"}})
    client.post(
        "/api/v1/runs",
        json=CandidateInput(
            run_id="auto-out-run",
            title_slug="auto-out",
            domain="芯片与半导体",
            subdomain="数字前端",
            software="Verilator",
            reference_id="REF-AUTO-OUT",
            reference_summary="UART RTL",
            reference_change="OpenTitan UART",
            input_dir=str(src_dir),
            entry_files=["input/README.md"],
            sources=[
                SourceEntry(
                    id="S1",
                    title="OpenTitan UART",
                    origin_url="https://github.com/lowRISC/opentitan",
                    version_or_release="v1.0",
                    license="Apache-2.0",
                    is_synthetic=False,
                )
            ],
        ).model_dump(mode="json"),
    )
    client.post("/api/v1/runs/auto-out-run/actions/generate-question", json={"actor": "web"})
    client.post("/api/v1/runs/auto-out-run/actions/approve-question", json={"actor": "web"})
    client.post("/api/v1/runs/auto-out-run/rounds/1/actions/export-doubao", json={"actor": "web"})

    # Simulate Doubao writing outputs into <run_dir>/output/ directly
    top_out = tmp_path / "runs" / "auto-out-run" / "output"
    top_out.mkdir(parents=True, exist_ok=True)
    (top_out / "report.md").write_text("# Done\nAll passed.\n", encoding="utf-8")

    imp = client.post(
        "/api/v1/runs/auto-out-run/rounds/1/actions/import-doubao",
        json={
            "feedback_raw_text": (
                "https://www.doubao.com/thread/test123\n"
                "日志 ID: 202611301716044FA22AEEAE13B8C86CDA\n"
            ),
            "actor": "web",
        },
    )
    assert imp.status_code == 200
    assert imp.json()["state"]["stage"] == "ready_for_review"
    assert (tmp_path / "runs" / "auto-out-run" / "rounds" / "round-1" / "output" / "report.md").exists()


def test_ai_auto_confirm_neutral_qc_screenshot_and_concurrent_batch_review(tmp_path: Path) -> None:
    import threading

    from dogfood_workbench.evidence.comparison_image import sanitize_qc_text

    # 1. Neutral QC text sanitizer strips AI / LLM / tool mentions cleanly
    dirty = "AI 复核显示模型认为输出正确，自动检查发现 output/report.md 完整，由 Dogfooding Workbench 生成。"
    cleaned = sanitize_qc_text(dirty)
    for forbidden in ("AI", "模型", "自动检查", "Dogfooding Workbench"):
        assert forbidden not in cleaned
    assert "output/report.md" in cleaned

    # 2. Prepare 3 runs ready for review, verify single auto_confirm + 10-way concurrent batch_run_review
    WorkflowService.init_workspace(tmp_path)
    src_dir = tmp_path / "src_materials"
    src_dir.mkdir()
    (src_dir / "README.md").write_text("# Entry\n", encoding="utf-8")

    barrier = threading.Barrier(3)
    lock = threading.Lock()
    active = 0
    max_active = 0
    batch_mode = {"on": False}

    def review_runner(
        args: Sequence[str], _stdin_text: str | None, _cwd: Path | None, _timeout: float
    ) -> CliExecResult:
        nonlocal active, max_active
        prompt_arg = next((a for a in args if a.startswith("--print=")), "")
        if "Checklist 复核" in prompt_arg or "复核结果" in prompt_arg or "recommended_vote" in prompt_arg or "checklist_results" in prompt_arg:
            if batch_mode["on"]:
                with lock:
                    active += 1
                    max_active = max(max_active, active)
                try:
                    barrier.wait(timeout=5.0)
                finally:
                    with lock:
                        active -= 1
            rev_payload = {
                "overall_result": "pass",
                "retry_required": False,
                "recommended_vote": "like",
                "vote_reason": "AI 复核判定：output/report.md 等全部核心交付物与指标均已达成。",
                "checklist_results": [
                    {
                        "id": "C1",
                        "result": "pass",
                        "observed_value": "AI 实测 output/report.md 覆盖全部待测模块与输入哈希",
                        "evidence_path": "rounds/round-1/output/report.md",
                        "reason": "模型认为数据与日志完全一致",
                    },
                    {
                        "id": "C2",
                        "result": "pass",
                        "observed_value": "output/metrics.json 已记录 INTR_STATE 复位与中断统计",
                        "evidence_path": "rounds/round-1/output/metrics.json",
                        "reason": "数值完整",
                    },
                    {
                        "id": "C3",
                        "result": "pass",
                        "observed_value": "output/run.sh 可独立执行",
                        "evidence_path": "rounds/round-1/output/run.sh",
                        "reason": "脚本存在且完整",
                    },
                ],
                "evidence_gaps": [],
                "revision_suggestions": [],
            }
            return CliExecResult(
                returncode=0,
                stdout=json.dumps({"structured_output": rev_payload}, ensure_ascii=False),
                stderr="",
            )
        return CliExecResult(
            returncode=0,
            stdout=json.dumps({"structured_output": SAMPLE_GEN_RESPONSE}, ensure_ascii=False),
            stderr="",
        )

    app = create_app(tmp_path, ai_cli_runner=review_runner)
    client = TestClient(app)
    client.put("/api/v1/settings", json={"ai": {"provider": "agy_cli", "batch_concurrency": 10}})

    def _setup_ready_for_review(rid: str) -> None:
        client.post(
            "/api/v1/runs",
            json=CandidateInput(
                run_id=rid,
                title_slug=rid,
                domain="芯片与半导体",
                subdomain="数字前端",
                software="Verilator",
                reference_id=f"REF-{rid}",
                reference_summary="UART RTL",
                reference_change="OpenTitan UART",
                input_dir=str(src_dir),
                entry_files=["input/README.md"],
                sources=[
                    SourceEntry(
                        id="S1",
                        title="OpenTitan UART",
                        origin_url="https://github.com/lowRISC/opentitan",
                        version_or_release="v1.0",
                        license="Apache-2.0",
                        is_synthetic=False,
                    )
                ],
            ).model_dump(mode="json"),
        )
        client.post(f"/api/v1/runs/{rid}/actions/generate-question", json={"actor": "web"})
        client.post(f"/api/v1/runs/{rid}/actions/approve-question", json={"actor": "web"})
        client.post(f"/api/v1/runs/{rid}/rounds/1/actions/export-doubao", json={"actor": "web"})
        out_dir = tmp_path / "runs" / rid / "output"
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "report.md").write_text("# Report\nAll checks passed.\n", encoding="utf-8")
        (out_dir / "metrics.json").write_text('{"intr_state_reset": 0}\n', encoding="utf-8")
        (out_dir / "run.sh").write_text("#!/usr/bin/env bash\necho ok\n", encoding="utf-8")
        imp = client.post(
            f"/api/v1/runs/{rid}/rounds/1/actions/import-doubao",
            json={
                "feedback_raw_text": f"https://www.doubao.com/thread/{rid}\n日志 ID: LOG-{rid}\n",
                "actor": "web",
            },
        )
        assert imp.status_code == 200

    # Single run API with auto_confirm=True + auto_compose_screenshot=True
    _setup_ready_for_review("single-rev")
    r_single = client.post(
        "/api/v1/runs/single-rev/rounds/1/actions/run-review",
        json={"use_ai": True, "auto_confirm": True, "auto_compose_screenshot": True, "actor": "web"},
    )
    assert r_single.status_code == 200
    body = r_single.json()
    assert body["state"]["stage"] == "reviewed"
    assert body["review"]["confirmed"] is True
    assert body["review"]["user_vote"] == "like"
    assert "AI" not in body["review"]["vote_reason"]
    assert "模型" not in body["review"]["checklist_results"][0]["reason"]
    # All checklist items passed + liked -> NO QC screenshot should be generated!
    png_path = tmp_path / "runs" / "single-rev" / "rounds" / "round-1" / "screenshots" / "checklist-comparison.png"
    assert not png_path.exists()

    # Concurrent batch_run_review with concurrency=10 across 3 runs (verified true concurrency via Barrier(3))
    batch_ids = ["conc-rev-1", "conc-rev-2", "conc-rev-3"]
    for rid in batch_ids:
        _setup_ready_for_review(rid)

    batch_mode["on"] = True
    r_batch = client.post(
        "/api/v1/runs/batch-review",
        json={"run_ids": batch_ids, "auto_confirm": True, "auto_compose_screenshot": True, "concurrency": 10},
    )
    assert r_batch.status_code == 200
    assert r_batch.json()["concurrency"] == 10
    assert max_active == 3

    for rid in batch_ids:
        det = client.get(f"/api/v1/runs/{rid}").json()
        assert det["state"]["stage"] == "reviewed"
        rd = det["rounds_detail"][0]
        assert rd["execution_review"]["confirmed"] is True
        assert rd["execution_review"]["user_vote"] == "like"
        assert not (
            tmp_path / "runs" / rid / "rounds" / "round-1" / "screenshots" / "checklist-comparison.png"
        ).exists()

    # 3. Verify import-doubao with auto_review=True automatically reviews, confirms, and generates screenshot
    batch_mode["on"] = False
    rid_auto = "auto-review-on-import"
    client.post(
        "/api/v1/runs",
        json=CandidateInput(
            run_id=rid_auto,
            title_slug=rid_auto,
            domain="芯片与半导体",
            subdomain="数字前端",
            software="Verilator",
            reference_id=f"REF-{rid_auto}",
            reference_summary="UART RTL",
            reference_change="OpenTitan UART",
            input_dir=str(src_dir),
            entry_files=["input/README.md"],
            sources=[
                SourceEntry(
                    id="S1",
                    title="OpenTitan UART",
                    origin_url="https://github.com/lowRISC/opentitan",
                    version_or_release="v1.0",
                    license="Apache-2.0",
                    is_synthetic=False,
                )
            ],
        ).model_dump(mode="json"),
    )
    client.post(f"/api/v1/runs/{rid_auto}/actions/generate-question", json={"actor": "web"})
    client.post(f"/api/v1/runs/{rid_auto}/actions/approve-question", json={"actor": "web"})
    client.post(f"/api/v1/runs/{rid_auto}/rounds/1/actions/export-doubao", json={"actor": "web"})
    out_auto = tmp_path / "runs" / rid_auto / "output"
    out_auto.mkdir(parents=True, exist_ok=True)
    (out_auto / "report.md").write_text("# Report\nAll checks passed.\n", encoding="utf-8")
    (out_auto / "metrics.json").write_text('{"intr_state_reset": 0}\n', encoding="utf-8")
    (out_auto / "run.sh").write_text("#!/usr/bin/env bash\necho ok\n", encoding="utf-8")

    imp_auto = client.post(
        f"/api/v1/runs/{rid_auto}/rounds/1/actions/import-doubao",
        json={
            "feedback_raw_text": f"https://www.doubao.com/thread/{rid_auto}\n日志 ID: LOG-{rid_auto}\n",
            "auto_review": True,
            "auto_confirm": True,
            "auto_compose_screenshot": True,
            "actor": "web",
        },
    )
    assert imp_auto.status_code == 200
    assert imp_auto.json()["auto_review_started"] is True
    det_auto = client.get(f"/api/v1/runs/{rid_auto}").json()
    assert det_auto["state"]["stage"] == "reviewed"
    assert det_auto["rounds_detail"][0]["execution_review"]["confirmed"] is True
    assert det_auto["rounds_detail"][0]["execution_review"]["user_vote"] == "like"
    assert not (
        tmp_path / "runs" / rid_auto / "rounds" / "round-1" / "screenshots" / "checklist-comparison.png"
    ).exists()

    # 4. Verify failed run DOES generate QC screenshot containing ONLY non-passing items (C2 only, NOT C1/C3)
    from dogfood_workbench.evidence.comparison_image import select_items_for_qc_screenshot

    rid_fail = "fail-retry-run"
    _setup_ready_for_review(rid_fail)
    # Manually import a failing AI review and auto-confirm -> dislike + reviewed
    r_fail_rev = client.post(
        f"/api/v1/runs/{rid_fail}/rounds/1/actions/run-review",
        json={
            "use_ai": True,
            "auto_confirm": True,
            "auto_compose_screenshot": True,
            "manual_import_data": {
                "overall_result": "failed",
                "retry_required": True,
                "recommended_vote": "dislike",
                "vote_reason": "C2 数值指标缺失，需重跑",
                "checklist_results": [
                    {"id": "C1", "result": "pass", "observed_value": "ok", "evidence_path": "rounds/round-1/output/report.md", "reason": "ok"},
                    {"id": "C2", "result": "failed", "observed_value": "missing", "evidence_path": "rounds/round-1/output/metrics.json", "reason": "缺少关键复位波形字段"},
                    {"id": "C3", "result": "pass", "observed_value": "ok", "evidence_path": "rounds/round-1/output/run.sh", "reason": "ok"},
                ],
                "evidence_gaps": [],
                "revision_suggestions": [],
            },
            "actor": "web",
        },
    )
    assert r_fail_rev.status_code == 200
    assert r_fail_rev.json()["state"]["stage"] == "reviewed"
    fail_png = tmp_path / "runs" / rid_fail / "rounds" / "round-1" / "screenshots" / "checklist-comparison.png"
    assert fail_png.exists() and fail_png.stat().st_size > 1000
    fail_rev_obj = WorkbenchContext.open(tmp_path).file_store.load_execution_review(rid_fail, 1)
    assert fail_rev_obj is not None
    assert [it.id for it in select_items_for_qc_screenshot(fail_rev_obj)] == ["C2"]

    # Batch upload both rid_auto (pass+like -> finished) and rid_fail (failed+dislike -> retry_required)
    bu = client.post(
        "/api/v1/runs/batch-upload-feishu",
        json={"run_ids": [rid_auto, rid_fail], "local_only": True, "concurrency": 2},
    )
    assert bu.status_code == 200
    assert client.get(f"/api/v1/runs/{rid_auto}").json()["state"]["stage"] == "finished"
    assert client.get(f"/api/v1/runs/{rid_fail}").json()["state"]["stage"] == "retry_required"

    # 1-click quick-next-round auto-generates revision reason from C2 failure, invokes AI to revise prompt, creates R2, approves & exports!
    qnr = client.post(
        f"/api/v1/runs/{rid_fail}/actions/quick-next-round",
        json={"auto_approve_and_export": True, "ai_revise_question": True, "actor": "web"},
    )
    assert qnr.status_code == 200
    qbody = qnr.json()
    assert qbody["round"] == 2
    assert qbody["ai_revised"] is True
    assert qbody["auto_exported"] is True
    assert "C2" in qbody["reason"]
    # Verify generation_request.json for R2 included R1's original question & C2 failure detail
    r2_gen_req = json.loads(
        (tmp_path / "runs" / rid_fail / "ai" / "generation_request.json").read_text(encoding="utf-8")
    )
    prev_rev_ctx = r2_gen_req["previous_round_revision"]
    assert "previous_question_md" in prev_rev_ctx
    assert [d["id"] for d in prev_rev_ctx["previous_failed_details"]] == ["C2"]
    assert qbody["state"]["stage"] == "awaiting_user_execution"
    assert (tmp_path / "runs" / rid_fail / "rounds" / "round-2" / "doubao_package.md").exists()
    # Verify isolated top-level sibling workspace runs/<run_id>-r2/ is created cleanly without state.json
    r2_sib = tmp_path / "runs" / f"{rid_fail}-r2"
    assert r2_sib.exists()
    assert (r2_sib / "input" / "README.md").exists()
    assert (r2_sib / "output").is_dir()
    assert not (r2_sib / "state.json").exists()
    assert qbody["doubao_work_dir"].endswith(f"{rid_fail}-r2")
    # Simulate Doubao writing Round 2 outputs into runs/<run_id>-r2/output/ and auto-importing R2
    (r2_sib / "output" / "report.md").write_text("# R2 Report\n", encoding="utf-8")
    (r2_sib / "output" / "metrics.json").write_text('{"intr_state_reset": 0}\n', encoding="utf-8")
    (r2_sib / "output" / "run.sh").write_text("#!/usr/bin/env bash\necho ok\n", encoding="utf-8")
    imp_r2 = client.post(
        f"/api/v1/runs/{rid_fail}/rounds/2/actions/import-doubao",
        json={"feedback_raw_text": "https://www.doubao.com/thread/r2\n日志 ID: LOG-R2\n", "actor": "web"},
    )
    assert imp_r2.status_code == 200
    assert (tmp_path / "runs" / rid_fail / "rounds" / "round-2" / "output" / "report.md").exists()

    # 5. Verify manual_timeout_stop (>1h) allows empty output, skips AI review, marks failed+dislike & reviewed
    rid_to = "timeout-stop-run"
    client.post(
        "/api/v1/runs",
        json=CandidateInput(
            run_id=rid_to,
            title_slug=rid_to,
            domain="芯片与半导体",
            subdomain="数字前端",
            software="Verilator",
            reference_id=f"REF-{rid_to}",
            reference_summary="UART RTL",
            reference_change="OpenTitan UART",
            input_dir=str(src_dir),
            entry_files=["input/README.md"],
            sources=[
                SourceEntry(
                    id="S1",
                    title="OpenTitan UART",
                    origin_url="https://github.com/lowRISC/opentitan",
                    version_or_release="v1.0",
                    license="Apache-2.0",
                    is_synthetic=False,
                )
            ],
        ).model_dump(mode="json"),
    )
    client.post(f"/api/v1/runs/{rid_to}/actions/generate-question", json={"actor": "web"})
    client.post(f"/api/v1/runs/{rid_to}/actions/approve-question", json={"actor": "web"})
    client.post(f"/api/v1/runs/{rid_to}/rounds/1/actions/export-doubao", json={"actor": "web"})

    # output/ is completely empty! Still succeeds with manual_timeout_stop=True
    imp_to = client.post(
        f"/api/v1/runs/{rid_to}/rounds/1/actions/import-doubao",
        json={
            "feedback_raw_text": "https://www.doubao.com/thread/timeout1\n日志 ID: LOG-TIMEOUT-1\n",
            "manual_timeout_stop": True,
            "auto_review": True,
            "actor": "web",
        },
    )
    assert imp_to.status_code == 200
    to_body = imp_to.json()
    assert to_body["timeout_stop_confirmed"] is True
    assert to_body["auto_review_started"] is False
    assert to_body["state"]["stage"] == "reviewed"
    det_to = client.get(f"/api/v1/runs/{rid_to}").json()
    rd_to = det_to["rounds_detail"][0]
    assert rd_to["execution_review"]["confirmed"] is True
    assert rd_to["execution_review"]["final_overall_result"] == "failed"
    assert rd_to["execution_review"]["user_vote"] == "dislike"
    assert "1 小时" in rd_to["execution_review"]["vote_reason"]
    assert not (tmp_path / "runs" / rid_to / "rounds" / "round-1" / "screenshots" / "checklist-comparison.png").exists()

    # Local Feishu upload transitions timeout-stopped run straight to retry_required
    up_to = client.post(
        f"/api/v1/runs/{rid_to}/rounds/1/actions/upload-feishu",
        json={"dry_run": False, "local_only": True, "actor": "web"},
    )
    assert up_to.status_code == 200
    assert up_to.json()["stage"] == "retry_required"
