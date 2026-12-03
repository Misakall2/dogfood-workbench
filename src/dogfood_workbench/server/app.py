"""FastAPI application factory, REST routes, SSE stream, and static SPA hosting."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, BackgroundTasks, FastAPI, File, Form, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from dogfood_workbench.adapters.aidp.manifest import AidpReceiptItem
from dogfood_workbench.adapters.feishu.base import FeishuAdapter
from dogfood_workbench.adapters.sourcing import PublicMaterialSourcer, PublicSourceCandidate
from dogfood_workbench.ai.base import AIProvider
from dogfood_workbench.ai.cli_providers import CliRunner, default_cli_runner
from dogfood_workbench.domain.models import CandidateInput, ChecklistItem
from dogfood_workbench.domain.state_machine import StateTransitionError, WorkbenchError
from dogfood_workbench.server.schemas import (
    ApproveQuestionBody,
    BalancedQuotaBody,
    BatchApproveExportBody,
    BatchCreateByQuotaBody,
    BatchCreateDraftBody,
    BatchDeleteRunsBody,
    BatchExportAidpBody,
    BatchFixWarningsBody,
    BatchPipelineBody,
    BatchQuickNextRoundBody,
    BatchReconcileAidpBody,
    BatchReviewBody,
    BatchUploadFeishuBody,
    ConfirmReviewBody,
    CreateNextRoundBody,
    DoctorBody,
    ExportDoubaoBody,
    FixWarningsBody,
    GenerateQuestionBody,
    ImportDoubaoBody,
    OverrideChecklistBody,
    QuickNextRoundBody,
    ReconcileAidpBody,
    RunReviewBody,
    ScanInputDirBody,
    SetSecretBody,
    SourceMaterialsBody,
    SyncClaimsBody,
    UpdatePinnedSubdomainsBody,
    UpdateQuestionDraftBody,
    UpdateSettingsBody,
    UploadFeishuBody,
    VerifyFeishuBody,
)
from dogfood_workbench.server.sse import event_stream_generator
from dogfood_workbench.services.context import WorkbenchContext
from dogfood_workbench.services.workflow_service import WorkflowService
from dogfood_workbench.storage.atomic_fs import safe_resolve_inside

STATIC_DIR = Path(__file__).resolve().parent.parent / "web" / "static"


def create_app(
    workspace: str | Path | None = None,
    *,
    ai_provider_override: AIProvider | None = None,
    ai_cli_runner: CliRunner = default_cli_runner,
    feishu_adapter_override: FeishuAdapter | None = None,
    material_sourcer_override: PublicMaterialSourcer | None = None,
) -> FastAPI:
    ctx = WorkbenchContext.open(
        workspace,
        ai_provider_override=ai_provider_override,
        ai_cli_runner=ai_cli_runner,
        feishu_adapter_override=feishu_adapter_override,
        material_sourcer_override=material_sourcer_override,
    )
    svc = WorkflowService(ctx)

    app = FastAPI(
        title="Dogfooding Workbench API",
        version="0.1.0",
        description="Local REST & SSE server for Dogfooding Workbench",
    )

    # Allow Vite dev server during frontend development
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://127.0.0.1:5173",
            "http://localhost:5173",
            "http://127.0.0.1:8765",
            "http://localhost:8765",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(StateTransitionError)
    async def handle_transition_error(_request: Request, exc: StateTransitionError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error_code": exc.error_code,
                "message": exc.message,
                **exc.details,
            },
        )

    @app.exception_handler(WorkbenchError)
    async def handle_workbench_error(_request: Request, exc: WorkbenchError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error_code": exc.error_code,
                "message": exc.message,
                "details": exc.details,
            },
        )

    @app.exception_handler(FileNotFoundError)
    async def handle_not_found(_request: Request, exc: FileNotFoundError) -> JSONResponse:
        return JSONResponse(
            status_code=404,
            content={"error_code": "NOT_FOUND", "message": str(exc)},
        )

    api = APIRouter(prefix="/api/v1")

    # ------------------------------------------------------------------ Health & Dashboard

    @api.get("/health")
    def get_health() -> dict[str, Any]:
        return {"ok": True, **svc.doctor()}

    @api.post("/doctor")
    def post_doctor(body: DoctorBody) -> dict[str, Any]:
        return svc.doctor(reindex=body.reindex)

    @api.get("/settings")
    def get_settings() -> dict[str, Any]:
        return svc.get_settings_summary()

    @api.put("/settings")
    def put_settings(body: UpdateSettingsBody) -> dict[str, Any]:
        return svc.update_settings(body.model_dump(exclude_none=True))

    @api.post("/settings/secrets")
    def post_secret(body: SetSecretBody) -> dict[str, Any]:
        ctx.credentials.set_secret(body.key, body.value)
        return {"ok": True, "key": body.key, "configured": True}

    @api.post("/fs/scan-input")
    def post_scan_input(body: ScanInputDirBody) -> dict[str, Any]:
        return svc.scan_local_input_dir(body.input_dir)

    @api.post("/catalog/claims/upload")
    async def upload_claim_snapshot(file: UploadFile = File(...)) -> dict[str, Any]:
        content = await file.read()
        return svc.import_claim_snapshot_bytes(file.filename or "claims.csv", content)

    @api.get("/dashboard")
    def get_dashboard() -> dict[str, Any]:
        return {
            "counts": ctx.repo.get_dashboard_counts(),
            "domains": ctx.repo.list_domains_with_coverage(include_paused=True),
            "workspace_root": str(ctx.workspace_root),
            "ai_provider": ctx.config.ai.provider,
            "ai_provider_generation": ctx.config.ai.effective_provider("generation"),
            "ai_provider_review": ctx.config.ai.effective_provider("review"),
            "feishu_enabled": ctx.config.feishu.enabled,
        }

    # ------------------------------------------------------------------ Catalog

    @api.get("/catalog/domains")
    def get_domains(include_paused: bool = True) -> dict[str, Any]:
        return {"domains": ctx.repo.list_domains_with_coverage(include_paused=include_paused)}

    @api.get("/catalog/claims")
    def get_claims(
        domain: str | None = None, subdomain: str | None = None
    ) -> dict[str, Any]:
        return {"claims": ctx.repo.list_claims(domain=domain, subdomain=subdomain)}

    @api.get("/catalog/scope")
    def get_catalog_scope() -> dict[str, Any]:
        return svc.get_subdomain_scope()

    @api.put("/catalog/scope")
    def put_catalog_scope(body: UpdatePinnedSubdomainsBody) -> dict[str, Any]:
        return svc.update_pinned_subdomains(body.pinned_keys)

    @api.post("/catalog/balanced-quotas")
    def post_balanced_quotas(body: BalancedQuotaBody) -> dict[str, Any]:
        return svc.compute_balanced_quotas(
            total_count=body.total_count, pinned_keys=body.pinned_keys
        )

    @api.post("/runs/batch-create-by-quota")
    def batch_create_by_quota(
        body: BatchCreateByQuotaBody, background_tasks: BackgroundTasks
    ) -> dict[str, Any]:
        expanded = svc.expand_quotas_to_claim_items(body.quotas)
        if not expanded:
            raise WorkbenchError("请至少为一个「领域 - 子领域」分配大于 0 的出题数。", error_code="EMPTY_QUOTA_PLAN")
        created: list[dict[str, Any]] = []
        run_ids: list[str] = []
        errors: list[dict[str, Any]] = []
        for item in expanded:
            try:
                st = svc.create_draft_run_from_claim(
                    domain=item["domain"],
                    subdomain=item["subdomain"],
                    reference_id=item["reference_id"],
                    software=item["software"],
                    title=item["title"],
                    reference_summary=item["reference_summary"],
                    title_slug=item["title_slug"],
                    actor=body.actor,
                )
                created.append(st.model_dump(mode="json"))
                run_ids.append(st.run_id)
            except Exception as exc:
                errors.append({"reference_id": item["reference_id"], "subdomain": item["subdomain"], "error": str(exc)})

        eff_concurrency = body.concurrency or ctx.config.ai.batch_concurrency
        pipeline_started = False
        if run_ids and (body.auto_source or body.auto_generate):
            pipeline_started = True
            background_tasks.add_task(
                svc.run_batch_ai_pipeline,
                run_ids,
                auto_source=body.auto_source,
                auto_generate=body.auto_generate,
                auto_fix_warnings=body.auto_fix_warnings,
                auto_approve_and_export=body.auto_approve_and_export,
                difficulty_level=body.difficulty_level,
                custom_instructions=body.custom_instructions,
                concurrency=eff_concurrency,
                actor=body.actor,
            )
        return {
            "created": created,
            "run_ids": run_ids,
            "errors": errors,
            "pipeline_started": pipeline_started,
            "concurrency": eff_concurrency,
        }

    # ------------------------------------------------------------------ Runs Query & Create

    @api.get("/runs")
    def list_runs(
        stage: str | None = None,
        domain: str | None = None,
        search: str | None = None,
    ) -> dict[str, Any]:
        rows = ctx.repo.list_runs_summary(stage=stage, domain=domain, search=search)
        for row in rows:
            rid = row["run_id"]
            rnd = int(row.get("current_round") or 1)
            rdir = ctx.file_store.run_dir(rid)
            row["doubao_work_dir"] = str(ctx.file_store.doubao_workspace_dir(rid, rnd))
            row["has_question"] = (rdir / "question.md").exists() and (rdir / "question.md").stat().st_size > 0
            try:
                st = ctx.file_store.load_state(rid)
                rounds_summary: list[dict[str, Any]] = []
                for rd in st.rounds:
                    is_cur = rd.round == st.current_round
                    rd_doubao = (
                        "imported"
                        if rd.doubao.imported_at
                        else "waiting"
                        if rd.doubao_package_path
                        else "not_started"
                    )
                    rd_review = (
                        "confirmed"
                        if rd.review.confirmed
                        else "ai_reviewed"
                        if rd.review.ai_review_path
                        else "pending"
                    )
                    rd_feishu_status = rd.feishu.status or (
                        "已上传" if rd.feishu.record_id else "未上传"
                    )
                    rd_aidp_status = (
                        f"已提交 ({rd.aidp.task_id})"
                        if rd.aidp.submitted and rd.aidp.task_id
                        else "已提交"
                        if rd.aidp.submitted
                        else "未提交"
                    )
                    rounds_summary.append(
                        {
                            "round": rd.round,
                            "is_current": is_cur,
                            "stage": rd.stage.value,
                            "ai_question_status": (
                                row.get("ai_question_status", "approved") if is_cur else "approved"
                            ),
                            "doubao_status": rd_doubao,
                            "ai_review_status": rd_review,
                            "overall_result": (
                                rd.review.overall_result.value if rd.review.overall_result else None
                            ),
                            "user_vote": rd.review.user_vote.value if rd.review.user_vote else "none",
                            "feishu_record_id": rd.feishu.record_id,
                            "feishu_status": rd_feishu_status,
                            "aidp_submitted": rd.aidp.submitted,
                            "aidp_task_id": rd.aidp.task_id,
                            "aidp_status": rd_aidp_status,
                            "log_id": rd.doubao.log_id,
                            "origin_id": rd.feishu.origin_id,
                            "doubao_work_dir": str(
                                ctx.file_store.doubao_workspace_dir(rid, rd.round)
                            ),
                            "next_action": (
                                row.get("next_action", "") if is_cur else "查看本轮归档详情"
                            ),
                        }
                    )
                row["rounds_summary"] = rounds_summary
            except Exception:
                row["rounds_summary"] = []
        return {"runs": rows}

    @api.post("/runs")
    def prepare_run(body: CandidateInput) -> dict[str, Any]:
        state = svc.prepare_run(body, actor="web")
        return {"state": state.model_dump(mode="json")}

    @api.post("/runs/batch-create")
    def batch_create_runs(
        body: BatchCreateDraftBody, background_tasks: BackgroundTasks
    ) -> dict[str, Any]:
        created: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        run_ids: list[str] = []
        for item in body.items:
            try:
                st = svc.create_draft_run_from_claim(
                    domain=item.domain,
                    subdomain=item.subdomain,
                    reference_id=item.reference_id,
                    software=item.software,
                    title=item.title,
                    reference_summary=item.reference_summary,
                    reference_change=item.reference_change,
                    title_slug=item.title_slug,
                    actor=body.actor,
                )
                created.append(st.model_dump(mode="json"))
                run_ids.append(st.run_id)
            except Exception as exc:
                errors.append({"reference_id": item.reference_id, "subdomain": item.subdomain, "error": str(exc)})

        eff_concurrency = body.concurrency or ctx.config.ai.batch_concurrency
        pipeline_started = False
        if run_ids and (body.auto_source or body.auto_generate):
            pipeline_started = True
            background_tasks.add_task(
                svc.run_batch_ai_pipeline,
                run_ids,
                auto_source=body.auto_source,
                auto_generate=body.auto_generate,
                auto_fix_warnings=body.auto_fix_warnings,
                auto_approve_and_export=body.auto_approve_and_export,
                difficulty_level=body.difficulty_level,
                custom_instructions=body.custom_instructions,
                concurrency=eff_concurrency,
                actor=body.actor,
            )
        return {
            "created": created,
            "run_ids": run_ids,
            "errors": errors,
            "pipeline_started": pipeline_started,
            "concurrency": eff_concurrency,
        }

    @api.post("/runs/batch-pipeline")
    def trigger_batch_pipeline(
        body: BatchPipelineBody, background_tasks: BackgroundTasks
    ) -> dict[str, Any]:
        eff_concurrency = body.concurrency or ctx.config.ai.batch_concurrency
        background_tasks.add_task(
            svc.run_batch_ai_pipeline,
            body.run_ids,
            auto_source=body.auto_source,
            auto_generate=body.auto_generate,
            auto_fix_warnings=body.auto_fix_warnings,
            auto_approve_and_export=body.auto_approve_and_export,
            difficulty_level=body.difficulty_level,
            custom_instructions=body.custom_instructions,
            concurrency=eff_concurrency,
            actor=body.actor,
        )
        return {
            "started": True,
            "run_ids": body.run_ids,
            "concurrency": eff_concurrency,
            "auto_approve_and_export": body.auto_approve_and_export,
        }

    @api.post("/runs/batch-approve-export")
    def action_batch_approve_export(body: BatchApproveExportBody) -> dict[str, Any]:
        return svc.batch_approve_and_export_doubao(
            body.run_ids,
            require_zero_warnings=body.require_zero_warnings,
            actor=body.actor,
        )

    @api.post("/runs/{run_id}/materials/search-online")
    def search_materials_online(run_id: str, body: SourceMaterialsBody) -> dict[str, Any]:
        return svc.search_online_materials(run_id, custom_query=body.custom_query)

    @api.post("/runs/{run_id}/materials/source-online")
    def source_materials_online(run_id: str, body: SourceMaterialsBody) -> dict[str, Any]:
        cand = PublicSourceCandidate.model_validate(body.candidate) if body.candidate else None
        return svc.source_materials_online(
            run_id, custom_query=body.custom_query, candidate=cand, actor=body.actor
        )

    @api.post("/runs/{run_id}/materials/curate-ai")
    def curate_materials_ai(run_id: str, body: SourceMaterialsBody) -> dict[str, Any]:
        return svc.curate_materials_with_ai(
            run_id, custom_guidance=body.custom_query, actor=body.actor
        )

    @api.post("/runs/{run_id}/materials/upload")
    async def upload_materials(
        run_id: str,
        files: list[UploadFile] = File(...),
        source_title: str = Form("用户上传真实素材"),
        origin_url: str = Form(""),
        version_or_release: str = Form(""),
        license_text: str = Form(""),
    ) -> dict[str, Any]:
        file_tuples: list[tuple[str, bytes]] = []
        for f in files:
            file_tuples.append((f.filename or "data.bin", await f.read()))
        return svc.upload_input_materials(
            run_id,
            files=file_tuples,
            source_title=source_title,
            origin_url=origin_url,
            version_or_release=version_or_release,
            license_text=license_text,
            actor="web",
        )

    @api.get("/runs/{run_id}")
    def get_run(run_id: str) -> dict[str, Any]:
        return svc.get_run_detail(run_id)

    @api.delete("/runs/{run_id}")
    def delete_run(run_id: str, force: bool = False) -> dict[str, Any]:
        return svc.delete_run(run_id, force=force, actor="web")

    @api.post("/runs/batch-delete")
    def batch_delete_runs(body: BatchDeleteRunsBody) -> dict[str, Any]:
        return svc.batch_delete_runs(body.run_ids, force=body.force, actor=body.actor)

    @api.get("/runs/{run_id}/events")
    def get_run_events(run_id: str, after_seq: int = 0, limit: int = 200) -> dict[str, Any]:
        events = ctx.repo.list_events(run_id=run_id, after_seq=after_seq, limit=limit)
        return {"events": [e.model_dump(mode="json") for e in events]}

    @api.get("/runs/{run_id}/files/{rel_path:path}")
    def get_run_file(run_id: str, rel_path: str) -> FileResponse:
        rdir = ctx.file_store.run_dir(run_id)
        if not rdir.exists():
            raise FileNotFoundError(f"Run '{run_id}' not found")
        try:
            target = safe_resolve_inside(rdir, rel_path)
        except ValueError as exc:
            raise WorkbenchError(str(exc), error_code="INVALID_PATH", status_code=400) from exc
        if not target.exists() or not target.is_file():
            raise FileNotFoundError(f"File not found: {rel_path}")
        return FileResponse(target, filename=target.name)

    # ------------------------------------------------------------------ State Machine Actions

    @api.post("/runs/{run_id}/actions/generate-question")
    def action_generate_question(run_id: str, body: GenerateQuestionBody) -> dict[str, Any]:
        return svc.generate_question(
            run_id,
            manual_export=body.manual_export,
            manual_import_data=body.manual_import_data,
            difficulty_level=body.difficulty_level,
            custom_instructions=body.custom_instructions,
            actor=body.actor,
        )

    @api.post("/runs/{run_id}/actions/fix-warnings")
    def action_fix_warnings(run_id: str, body: FixWarningsBody) -> dict[str, Any]:
        return svc.regenerate_from_warnings(
            run_id,
            fix_materials=body.fix_materials,
            difficulty_level=body.difficulty_level,
            custom_instructions=body.custom_instructions,
            actor=body.actor,
        )

    @api.post("/runs/batch-fix-warnings")
    def action_batch_fix_warnings(
        body: BatchFixWarningsBody, background_tasks: BackgroundTasks
    ) -> dict[str, Any]:
        eff_concurrency = body.concurrency or ctx.config.ai.batch_concurrency
        background_tasks.add_task(
            svc.batch_regenerate_from_warnings,
            body.run_ids,
            fix_materials=body.fix_materials,
            difficulty_level=body.difficulty_level,
            custom_instructions=body.custom_instructions,
            concurrency=eff_concurrency,
            actor=body.actor,
        )
        return {
            "started": True,
            "run_ids": body.run_ids,
            "fix_materials": body.fix_materials,
            "concurrency": eff_concurrency,
        }

    @api.post("/runs/{run_id}/actions/approve-question")
    def action_approve_question(run_id: str, body: ApproveQuestionBody) -> dict[str, Any]:
        state = svc.approve_question(run_id, actor=body.actor)
        return {"state": state.model_dump(mode="json")}

    @api.post("/runs/{run_id}/rounds/{round_no}/actions/export-doubao")
    def action_export_doubao(run_id: str, round_no: int, body: ExportDoubaoBody) -> dict[str, Any]:
        return svc.export_doubao_package(run_id, round_no=round_no, actor=body.actor)

    @api.post("/runs/{run_id}/rounds/{round_no}/actions/import-doubao")
    def action_import_doubao(
        run_id: str,
        round_no: int,
        body: ImportDoubaoBody,
        background_tasks: BackgroundTasks,
    ) -> dict[str, Any]:
        state = svc.import_doubao_result(
            run_id,
            round_no=round_no,
            output_dir=Path(body.output_dir) if body.output_dir else None,
            feedback_raw_text=body.feedback_raw_text,
            doubao_result_text=body.doubao_result_text,
            screenshots_dir=Path(body.screenshots_dir) if body.screenshots_dir else None,
            missing_feedback_reason=body.missing_feedback_reason,
            work_duration_seconds=body.work_duration_seconds,
            manual_timeout_stop=body.manual_timeout_stop,
            timeout_note=body.timeout_note,
            actor=body.actor,
        )
        trigger_ai_review = body.auto_review and not body.manual_timeout_stop
        if trigger_ai_review:
            background_tasks.add_task(
                svc.run_review_background,
                run_id,
                round_no=round_no,
                auto_confirm=body.auto_confirm,
                auto_compose_screenshot=body.auto_compose_screenshot,
                actor=body.actor,
            )
        return {
            "state": state.model_dump(mode="json"),
            "auto_review_started": trigger_ai_review,
            "timeout_stop_confirmed": body.manual_timeout_stop,
        }

    @api.post("/runs/batch-review")
    def action_batch_review(
        body: BatchReviewBody, background_tasks: BackgroundTasks
    ) -> dict[str, Any]:
        eff_concurrency = body.concurrency or ctx.config.ai.batch_concurrency
        background_tasks.add_task(
            svc.batch_run_review,
            body.run_ids,
            auto_confirm=body.auto_confirm,
            auto_compose_screenshot=body.auto_compose_screenshot,
            concurrency=eff_concurrency,
            actor=body.actor,
        )
        return {
            "started": True,
            "run_ids": body.run_ids,
            "auto_confirm": body.auto_confirm,
            "auto_compose_screenshot": body.auto_compose_screenshot,
            "concurrency": eff_concurrency,
        }

    @api.post("/runs/{run_id}/rounds/{round_no}/actions/run-review")
    def action_run_review(run_id: str, round_no: int, body: RunReviewBody) -> dict[str, Any]:
        return svc.run_review(
            run_id,
            round_no=round_no,
            use_ai=body.use_ai,
            manual_export=body.manual_export,
            manual_import_data=body.manual_import_data,
            user_hint_result=body.user_hint_result,
            user_hint_vote=body.user_hint_vote,
            auto_confirm=body.auto_confirm,
            auto_compose_screenshot=body.auto_compose_screenshot,
            actor=body.actor,
        )

    @api.post("/runs/{run_id}/rounds/{round_no}/actions/override-checklist")
    def action_override_checklist(
        run_id: str, round_no: int, body: OverrideChecklistBody
    ) -> dict[str, Any]:
        review = svc.override_checklist_item(
            run_id,
            round_no=round_no,
            item_id=body.item_id,
            after_status=body.after_status,
            reason=body.reason,
            actor=body.actor,
        )
        return {"execution_review": review.model_dump(mode="json")}

    @api.post("/runs/{run_id}/rounds/{round_no}/actions/confirm-review")
    def action_confirm_review(
        run_id: str, round_no: int, body: ConfirmReviewBody
    ) -> dict[str, Any]:
        return svc.confirm_review(
            run_id,
            round_no=round_no,
            user_vote=body.user_vote,
            vote_reason=body.vote_reason,
            actor=body.actor,
        )

    @api.get("/feishu/status")
    def get_feishu_status(fetch_fields: bool = True) -> dict[str, Any]:
        return svc.check_feishu_status(fetch_fields=fetch_fields)

    @api.post("/feishu/sync-claims")
    def post_sync_claims(body: SyncClaimsBody) -> dict[str, Any]:
        return svc.sync_online_claims(url=body.url, sheet_id=body.sheet_id)

    @api.post("/runs/{run_id}/rounds/{round_no}/actions/compose-screenshot")
    def action_compose_screenshot(
        run_id: str, round_no: int, overwrite: bool = True
    ) -> dict[str, Any]:
        path = svc.compose_comparison_screenshot(run_id, round_no, overwrite=overwrite)
        return {"path": str(path) if path else None}

    @api.post("/runs/{run_id}/rounds/{round_no}/actions/upload-feishu")
    def action_upload_feishu(
        run_id: str, round_no: int, body: UploadFeishuBody
    ) -> dict[str, Any]:
        return svc.upload_feishu(
            run_id,
            round_no=round_no,
            dry_run=body.dry_run,
            local_only=body.local_only,
            verify_download=body.verify_download,
            actor=body.actor,
        )

    @api.post("/runs/{run_id}/rounds/{round_no}/actions/verify-feishu")
    def action_verify_feishu(
        run_id: str, round_no: int, body: VerifyFeishuBody
    ) -> dict[str, Any]:
        return svc.verify_feishu(
            run_id,
            round_no=round_no,
            verify_download=body.verify_download,
            actor=body.actor,
        )

    @api.post("/runs/batch-upload-feishu")
    def action_batch_upload_feishu(
        body: BatchUploadFeishuBody, background_tasks: BackgroundTasks
    ) -> dict[str, Any]:
        eff_concurrency = max(1, min(5, int(body.concurrency or 2)))
        background_tasks.add_task(
            svc.batch_upload_feishu,
            body.run_ids,
            local_only=body.local_only,
            verify_download=body.verify_download,
            concurrency=eff_concurrency,
            actor=body.actor,
        )
        return {
            "started": True,
            "run_ids": body.run_ids,
            "concurrency": eff_concurrency,
        }

    @api.post("/runs/{run_id}/actions/create-next-round")
    def action_create_next_round(run_id: str, body: CreateNextRoundBody) -> dict[str, Any]:
        state = svc.create_next_round(
            run_id,
            reason=body.reason,
            summary=body.summary,
            failure_evidence=body.failure_evidence,
            actor=body.actor,
        )
        return {"state": state.model_dump(mode="json")}

    @api.post("/runs/{run_id}/actions/quick-next-round")
    def action_quick_next_round(run_id: str, body: QuickNextRoundBody) -> dict[str, Any]:
        return svc.quick_create_next_round(
            run_id,
            auto_approve_and_export=body.auto_approve_and_export,
            ai_revise_question=body.ai_revise_question,
            actor=body.actor,
        )

    @api.post("/runs/batch-quick-next-round")
    def action_batch_quick_next_round(
        body: BatchQuickNextRoundBody, background_tasks: BackgroundTasks
    ) -> dict[str, Any]:
        eff_concurrency = body.concurrency or ctx.config.ai.batch_concurrency
        background_tasks.add_task(
            svc.batch_quick_create_next_round,
            body.run_ids,
            auto_approve_and_export=body.auto_approve_and_export,
            ai_revise_question=body.ai_revise_question,
            concurrency=eff_concurrency,
            actor=body.actor,
        )
        return {
            "started": True,
            "run_ids": body.run_ids,
            "ai_revise_question": body.ai_revise_question,
            "concurrency": eff_concurrency,
        }

    @api.put("/runs/{run_id}/question")
    def put_question_draft(run_id: str, body: UpdateQuestionDraftBody) -> dict[str, Any]:
        items = [ChecklistItem.model_validate(c) for c in body.checklist]
        return svc.update_question_draft(
            run_id,
            question_md=body.question_md,
            checklist=items,
            reference_change=body.reference_change,
            actor=body.actor,
        )

    @api.post("/aidp/batch-export")
    def action_batch_export_aidp(body: BatchExportAidpBody) -> dict[str, Any]:
        return svc.batch_export_aidp(only_unsubmitted=body.only_unsubmitted, actor=body.actor)

    @api.get("/aidp/batch-manifest/download")
    def download_batch_manifest() -> FileResponse:
        path = ctx.workspace_root / "exports" / "aidp-batch-manifest.json"
        if not path.exists():
            raise FileNotFoundError("尚未生成批量 AIDP 清单，请先点击「扫描并导出批量清单」。")
        return FileResponse(path, filename="aidp-batch-manifest.json")

    @api.get("/aidp/skill-package")
    def download_aidp_skill() -> FileResponse:
        # Locate packaged skill relative to workbench repo root
        pkg = Path(__file__).resolve().parents[3] / "dist" / "dogfooding-aidp-upload-skill.zip"
        if not pkg.exists():
            raise FileNotFoundError("未找到独立 AIDP Skill 分发包。")
        return FileResponse(pkg, filename="dogfooding-aidp-upload-skill.zip")

    @api.post("/aidp/batch-reconcile")
    def action_batch_reconcile_aidp(body: BatchReconcileAidpBody) -> dict[str, Any]:
        items = [AidpReceiptItem.model_validate(r) for r in body.receipts]
        return svc.batch_reconcile_aidp(items, actor=body.actor)

    @api.post("/runs/{run_id}/actions/export-aidp")
    def action_export_aidp(
        run_id: str, round_no: int | None = None, all_rounds: bool = False
    ) -> dict[str, Any]:
        return svc.export_aidp_manifest(run_id, round_no=round_no, all_rounds=all_rounds, actor="web")

    @api.post("/runs/{run_id}/actions/reconcile-aidp")
    def action_reconcile_aidp(run_id: str, body: ReconcileAidpBody) -> dict[str, Any]:
        state = svc.reconcile_aidp(
            run_id, task_id=body.task_id, round_no=body.round_no, actor=body.actor
        )
        return {"state": state.model_dump(mode="json")}

    @api.post("/runs/{run_id}/rounds/{round_no}/actions/verify-aidp")
    def action_verify_aidp(run_id: str, round_no: int) -> dict[str, Any]:
        report = svc.verify_aidp(run_id, round_no=round_no, actor="web")
        return {"audit": report.model_dump(mode="json")}

    # ------------------------------------------------------------------ SSE Stream

    @api.get("/events/stream")
    async def stream_events(
        request: Request,
        run_id: str | None = Query(default=None),
        last_event_id: int | None = Query(default=None),
    ) -> StreamingResponse:
        header_id = request.headers.get("last-event-id")
        resolved_id = last_event_id
        if resolved_id is None and header_id and header_id.isdigit():
            resolved_id = int(header_id)
        return StreamingResponse(
            event_stream_generator(ctx, request, run_id=run_id, last_event_id=resolved_id),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    app.include_router(api)

    # ------------------------------------------------------------------ Built-in SPA Static Serving

    if STATIC_DIR.exists() and (STATIC_DIR / "index.html").exists():
        assets_dir = STATIC_DIR / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}")
        def serve_spa(full_path: str) -> FileResponse:
            candidate = (STATIC_DIR / full_path).resolve()
            if full_path and candidate.is_relative_to(STATIC_DIR.resolve()) and candidate.is_file():
                return FileResponse(candidate)
            return FileResponse(STATIC_DIR / "index.html")

    return app
