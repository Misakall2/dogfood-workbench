"""Request and response schemas for FastAPI REST API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from dogfood_workbench.domain.enums import CheckResult, UserVote


class GenerateQuestionBody(BaseModel):
    manual_export: bool = False
    manual_import_data: dict[str, Any] | None = None
    difficulty_level: str | None = None
    custom_instructions: str | None = None
    actor: str = "web"


class ApproveQuestionBody(BaseModel):
    actor: str = "annotator"


class ExportDoubaoBody(BaseModel):
    actor: str = "web"


class ImportDoubaoBody(BaseModel):
    output_dir: str | None = None
    feedback_raw_text: str | None = None
    doubao_result_text: str | None = None
    screenshots_dir: str | None = None
    missing_feedback_reason: str | None = None
    work_duration_seconds: int | None = None
    manual_timeout_stop: bool = False
    timeout_note: str = ""
    auto_review: bool = False
    auto_confirm: bool = True
    auto_compose_screenshot: bool = True
    actor: str = "web"


class RunReviewBody(BaseModel):
    use_ai: bool = True
    manual_export: bool = False
    manual_import_data: dict[str, Any] | None = None
    user_hint_result: str | None = None
    user_hint_vote: str | None = None
    auto_confirm: bool = False
    auto_compose_screenshot: bool = True
    actor: str = "web"


class OverrideChecklistBody(BaseModel):
    item_id: str
    after_status: CheckResult
    reason: str = Field(min_length=1)
    actor: str = Field(min_length=1)


class ConfirmReviewBody(BaseModel):
    user_vote: UserVote
    vote_reason: str = ""
    actor: str = "annotator"


class UploadFeishuBody(BaseModel):
    dry_run: bool = False
    local_only: bool | None = None
    verify_download: bool | None = None
    actor: str = "web"


class VerifyFeishuBody(BaseModel):
    verify_download: bool = False
    actor: str = "web"


class SyncClaimsBody(BaseModel):
    url: str = ""
    sheet_id: str = ""


class CreateNextRoundBody(BaseModel):
    reason: str = Field(min_length=1)
    summary: str = ""
    failure_evidence: list[str] = Field(default_factory=list)
    actor: str = "annotator"


class QuickNextRoundBody(BaseModel):
    auto_approve_and_export: bool = True
    ai_revise_question: bool = True
    actor: str = "web"


class BatchQuickNextRoundBody(BaseModel):
    run_ids: list[str] = Field(min_length=1)
    auto_approve_and_export: bool = True
    ai_revise_question: bool = True
    concurrency: int | None = Field(default=None, ge=1, le=10)
    actor: str = "web"


class BatchUploadFeishuBody(BaseModel):
    run_ids: list[str] = Field(min_length=1)
    local_only: bool | None = None
    verify_download: bool | None = None
    concurrency: int | None = Field(default=2, ge=1, le=5)
    actor: str = "web"


class ReconcileAidpBody(BaseModel):
    task_id: str = Field(min_length=1)
    round_no: int | None = None
    actor: str = "web"


class BatchExportAidpBody(BaseModel):
    only_unsubmitted: bool = True
    actor: str = "web"


class BatchReconcileAidpBody(BaseModel):
    receipts: list[dict[str, Any]]
    actor: str = "web"


class UpdateSettingsBody(BaseModel):
    workspace_name: str | None = None
    default_actor: str | None = None
    ai: dict[str, Any] | None = None
    catalog: dict[str, Any] | None = None
    feishu: dict[str, Any] | None = None
    server: dict[str, Any] | None = None


class SetSecretBody(BaseModel):
    key: str = Field(min_length=1)
    value: str = Field(min_length=1)


class ScanInputDirBody(BaseModel):
    input_dir: str = Field(min_length=1)


class UpdateQuestionDraftBody(BaseModel):
    question_md: str
    checklist: list[dict[str, Any]]
    reference_change: str | None = None
    actor: str = "web"


class DoctorBody(BaseModel):
    reindex: bool = False


class DraftClaimItem(BaseModel):
    domain: str
    subdomain: str
    reference_id: str
    software: str = ""
    title: str = ""
    reference_summary: str = ""
    reference_change: str = ""
    title_slug: str = ""


class BatchCreateDraftBody(BaseModel):
    items: list[DraftClaimItem] = Field(min_length=1)
    auto_source: bool = False
    auto_generate: bool = False
    auto_fix_warnings: bool = True
    auto_approve_and_export: bool = False
    difficulty_level: str | None = None
    custom_instructions: str | None = None
    concurrency: int | None = Field(default=None, ge=1, le=10)
    actor: str = "web"


class BatchPipelineBody(BaseModel):
    run_ids: list[str] = Field(min_length=1)
    auto_source: bool = True
    auto_generate: bool = True
    auto_fix_warnings: bool = True
    auto_approve_and_export: bool = False
    difficulty_level: str | None = None
    custom_instructions: str | None = None
    concurrency: int | None = Field(default=None, ge=1, le=10)
    actor: str = "web"


class SourceMaterialsBody(BaseModel):
    custom_query: str = ""
    candidate: dict[str, Any] | None = None
    actor: str = "web"


class UpdatePinnedSubdomainsBody(BaseModel):
    pinned_keys: list[str]


class BalancedQuotaBody(BaseModel):
    total_count: int = Field(ge=1, le=200)
    pinned_keys: list[str] | None = None


class BatchCreateByQuotaBody(BaseModel):
    quotas: dict[str, int]
    auto_source: bool = True
    auto_generate: bool = True
    auto_fix_warnings: bool = True
    auto_approve_and_export: bool = False
    difficulty_level: str | None = None
    custom_instructions: str | None = None
    concurrency: int | None = Field(default=None, ge=1, le=10)
    actor: str = "web"


class BatchApproveExportBody(BaseModel):
    run_ids: list[str] = Field(min_length=1)
    require_zero_warnings: bool = True
    actor: str = "web"


class BatchDeleteRunsBody(BaseModel):
    run_ids: list[str] = Field(min_length=1)
    force: bool = False
    actor: str = "web"


class FixWarningsBody(BaseModel):
    fix_materials: Literal["auto", "none", "curate_ai"] = "auto"
    difficulty_level: str | None = None
    custom_instructions: str | None = None
    actor: str = "web"


class BatchFixWarningsBody(BaseModel):
    run_ids: list[str] = Field(min_length=1)
    fix_materials: Literal["auto", "none", "curate_ai"] = "auto"
    difficulty_level: str | None = None
    custom_instructions: str | None = None
    concurrency: int | None = Field(default=None, ge=1, le=10)
    actor: str = "web"


class BatchReviewBody(BaseModel):
    run_ids: list[str] = Field(min_length=1)
    auto_confirm: bool = True
    auto_compose_screenshot: bool = True
    concurrency: int | None = Field(default=None, ge=1, le=10)
    actor: str = "web"
