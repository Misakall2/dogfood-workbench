"""Integration tests for draft-first batch task creation, online material sourcing, and batch AI generation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from dogfood_workbench.adapters.sourcing import PublicMaterialSourcer
from dogfood_workbench.ai.base import AIProvider
from dogfood_workbench.domain.enums import RunStage
from dogfood_workbench.server.app import create_app
from dogfood_workbench.services.context import WorkbenchContext
from dogfood_workbench.services.workflow_service import WorkflowService


def _make_mock_http_get():
    def _mock_get(url: str, params: dict[str, Any] | None = None) -> httpx.Response:
        if "api.github.com/search/repositories" in url:
            body = {
                "items": [
                    {
                        "full_name": "lowRISC/opentitan-sample",
                        "description": "Real open-source UART RTL files",
                        "html_url": "https://github.com/lowRISC/opentitan-sample",
                        "default_branch": "main",
                        "pushed_at": "2026-11-20T00:00:00Z",
                        "stargazers_count": 3200,
                        "license": {"spdx_id": "Apache-2.0"},
                    }
                ]
            }
            return httpx.Response(200, json=body)
        if "api.github.com/repos/lowRISC/opentitan-sample/contents" in url:
            body = [
                {
                    "type": "file",
                    "name": "uart_core.sv",
                    "size": 120,
                    "download_url": "https://raw.githubusercontent.com/lowRISC/opentitan-sample/main/uart_core.sv",
                },
                {
                    "type": "file",
                    "name": "rx_scenarios.json",
                    "size": 80,
                    "download_url": "https://raw.githubusercontent.com/lowRISC/opentitan-sample/main/rx_scenarios.json",
                },
            ]
            return httpx.Response(200, json=body)
        if "raw.githubusercontent.com" in url and url.endswith("uart_core.sv"):
            return httpx.Response(200, content=b"module uart_core(input logic clk); endmodule\n")
        if "raw.githubusercontent.com" in url and url.endswith("rx_scenarios.json"):
            return httpx.Response(200, content=json.dumps({"scenarios": ["8x", "16x"]}).encode("utf-8"))
        if "zenodo.org/api/records" in url:
            return httpx.Response(200, json={"hits": {"hits": []}})
        return httpx.Response(404, text="not found")

    return _mock_get


class BatchMockAI(AIProvider):
    def generate_question(self, context: dict[str, Any]) -> dict[str, Any]:
        return {
            "question": (
                "先看 `base/input/README.md` 和 `base/input/source/uart_core.sv`，"
                "按真实场景 `base/input/source/rx_scenarios.json` 做接收路径优化，"
                "把结果写到 `base/output/report.json`。"
            ),
            "checklist": [
                {
                    "id": "C1",
                    "requirement": "生成 base/output/report.json 且核对全部场景",
                    "verification_method": "解析 JSON 检查字段",
                    "evidence_required": "output/report.json",
                }
            ],
            "reference_change": "基于联网拉取的 OpenTitan 真实 RTL 构建新题",
            "source_notes": ["lowRISC/opentitan-sample"],
            "warnings": [],
        }

    def review_run(self, context: dict[str, Any]) -> dict[str, Any]:
        return {
            "overall_result": "pass",
            "checklist_results": [
                {"id": "C1", "result": "pass", "observed_value": "ok", "evidence_path": "output/report.json", "reason": "ok"}
            ],
            "evidence_gaps": [],
            "retry_required": False,
            "revision_suggestions": [],
        }


def test_batch_draft_create_online_sourcing_and_batch_ai_generation(tmp_path: Path) -> None:
    ws = tmp_path / "batch_ws"
    WorkflowService.init_workspace(ws)
    sourcer = PublicMaterialSourcer(http_get=_make_mock_http_get())
    ctx = WorkbenchContext.open(ws, ai_provider_override=BatchMockAI(), material_sourcer_override=sourcer)
    svc = WorkflowService(ctx)

    # 1. Create 2 draft tasks directly from claim selections (zero manual input_dir/sources upfront!)
    s1 = svc.create_draft_run_from_claim(
        domain="工程",
        subdomain="RTL 综合与优化",
        reference_id="engineering/rtl_1",
        title="UART RTL Opt",
    )
    s2 = svc.create_draft_run_from_claim(
        domain="工程",
        subdomain="EDA 工具链",
        reference_id="engineering/eda_1",
        title="Yosys Flow",
    )
    assert s1.stage == RunStage.DRAFT
    assert s2.stage == RunStage.DRAFT
    assert (ctx.file_store.run_dir(s1.run_id) / "input").exists()

    # 2. Run batch AI pipeline: online sourcing (downloads real files + generates README + SHA-256) -> AI question gen!
    results = svc.run_batch_ai_pipeline([s1.run_id, s2.run_id], auto_source=True, auto_generate=True)
    assert len(results) == 2
    assert all(r["sourced"] and r["generated"] and r["status"] == "ok" for r in results)

    # Verify real downloaded files & verified source_manifest exist and pass deterministic checks
    for rid in (s1.run_id, s2.run_id):
        rdir = ctx.file_store.run_dir(rid)
        assert (rdir / "input" / "README.md").exists()
        assert (rdir / "input" / "source" / "uart_core.sv").exists()
        manifest = ctx.file_store.load_source_manifest(rid)
        assert manifest.provenance_verified is True
        assert manifest.sources[0].origin_url == "https://github.com/lowRISC/opentitan-sample"
        st = ctx.file_store.load_state(rid)
        assert st.question.validation_errors == []

        # Can now cleanly approve to enter Doubao!
        approved = svc.approve_question(rid, actor="tester")
        assert approved.stage == RunStage.READY_FOR_DOUBAO


def test_fastapi_batch_create_and_material_upload_endpoints(tmp_path: Path) -> None:
    ws = tmp_path / "api_batch_ws"
    WorkflowService.init_workspace(ws)
    sourcer = PublicMaterialSourcer(http_get=_make_mock_http_get())
    app = create_app(ws, ai_provider_override=BatchMockAI(), material_sourcer_override=sourcer)
    client = TestClient(app)

    # Batch create with auto_source + auto_generate runs cleanly via BackgroundTasks
    resp = client.post(
        "/api/v1/runs/batch-create",
        json={
            "items": [
                {
                    "domain": "工程",
                    "subdomain": "RTL 综合与优化",
                    "reference_id": "engineering/rtl_api_1",
                    "title": "API RTL Batch",
                }
            ],
            "auto_source": True,
            "auto_generate": True,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["pipeline_started"] is True
    rid = body["run_ids"][0]

    # Detail endpoint now has real sourced input_files + verified manifest + generated question!
    det = client.get(f"/api/v1/runs/{rid}").json()
    assert len(det["input_files"]) >= 3
    assert det["source_manifest"]["provenance_verified"] is True
    assert "uart_core.sv" in det["question_md"]

    # Search online candidates endpoint returns real candidate list
    s_resp = client.post(f"/api/v1/runs/{rid}/materials/search-online", json={"custom_query": "uart"})
    assert s_resp.status_code == 200
    assert len(s_resp.json()["candidates"]) == 1


def test_pinned_subdomain_scope_and_balanced_waterfilling_quota_batch(tmp_path: Path) -> None:
    ws = tmp_path / "quota_ws"
    WorkflowService.init_workspace(ws)
    sourcer = PublicMaterialSourcer(http_get=_make_mock_http_get())
    ctx = WorkbenchContext.open(ws, ai_provider_override=BatchMockAI(), material_sourcer_override=sourcer)
    svc = WorkflowService(ctx)

    # Seed claims across 3 subdomains + 1 paused subdomain
    ctx.repo.upsert_claims(
        [
            {"reference_id": "eng/rtl_a", "domain": "工程", "subdomain": "RTL 综合与优化", "title": "RTL A"},
            {"reference_id": "eng/rtl_b", "domain": "工程", "subdomain": "RTL 综合与优化", "title": "RTL B"},
            {"reference_id": "eng/eda_a", "domain": "工程", "subdomain": "EDA 工具链", "title": "EDA A"},
            {"reference_id": "cs/str_a", "domain": "计算机与数学", "subdomain": "字符串算法", "title": "Str A"},
            {"reference_id": "cs/crack", "domain": "计算机与数学", "subdomain": "软件保护与破解", "title": "Paused"},
        ]
    )

    # Create 2 existing runs in RTL so water-filling MUST prioritize EDA and String Algorithms first!
    svc.create_draft_run_from_claim(domain="工程", subdomain="RTL 综合与优化", reference_id="eng/rtl_a")
    svc.create_draft_run_from_claim(domain="工程", subdomain="RTL 综合与优化", reference_id="eng/rtl_b")

    # Pin 3 active + attempt to pin 1 paused (paused must be filtered out automatically!)
    scope = svc.update_pinned_subdomains(
        [
            "工程::RTL 综合与优化",
            "工程::EDA 工具链",
            "计算机与数学::字符串算法",
            "计算机与数学::软件保护与破解",
        ]
    )
    assert len(scope["pinned_keys"]) == 3
    assert "计算机与数学::软件保护与破解" not in scope["pinned_keys"]

    # Water-filling 4 new runs across (existing: RTL=2, EDA=0, STR=0) -> EDA gets +2, STR gets +2, RTL gets +0 => ALL become 2!
    bal = svc.compute_balanced_quotas(total_count=4)
    assert bal["quotas"]["工程::RTL 综合与优化"] == 0
    assert bal["quotas"]["工程::EDA 工具链"] == 2
    assert bal["quotas"]["计算机与数学::字符串算法"] == 2

    # Test API batch-create-by-quota with custom user-adjusted per-subdomain quotas (EDA=1, STR=2)
    app = create_app(ws, ai_provider_override=BatchMockAI(), material_sourcer_override=sourcer)
    client = TestClient(app)
    resp = client.post(
        "/api/v1/runs/batch-create-by-quota",
        json={
            "quotas": {"工程::EDA 工具链": 1, "计算机与数学::字符串算法": 2},
            "auto_source": True,
            "auto_generate": True,
        },
    )
    assert resp.status_code == 200
    assert len(resp.json()["run_ids"]) == 3

