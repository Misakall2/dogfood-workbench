"""Pydantic v2 domain models for runs, rounds, checklists, AI IO, and events."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field

from dogfood_workbench.domain.enums import (
    MAX_ROUNDS,
    AIQuestionStatus,
    AIReviewStatus,
    AutoCheckStatus,
    CheckResult,
    DoubaoStatus,
    EventType,
    RunStage,
    UserVote,
)


def utc_now_iso() -> str:
    return datetime.now(UTC).astimezone().isoformat(timespec="seconds")


class SourceFileRecord(BaseModel):
    rel_path: str
    sha256: str
    size_bytes: int


class SourceEntry(BaseModel):
    id: str
    title: str
    origin_url: str = ""
    version_or_release: str = ""
    license: str = ""
    description: str = ""
    is_synthetic: bool = False
    files: list[SourceFileRecord] = Field(default_factory=list)


class SourceManifest(BaseModel):
    schema_version: int = 1
    provenance_verified: bool = False
    entry_files: list[str] = Field(default_factory=list)
    data_dictionaries: list[str] = Field(default_factory=list)
    run_entrypoints: list[str] = Field(default_factory=list)
    sources: list[SourceEntry] = Field(default_factory=list)


class ChecklistItem(BaseModel):
    id: str
    requirement: str
    verification_method: str
    evidence_required: str


class QuestionContext(BaseModel):
    run_id: str
    title_slug: str
    domain: str
    subdomain: str
    software: str = ""
    reference_id: str
    reference_summary: str = ""
    reference_change: str = ""
    difficulty_level: str = "hard"
    difficulty_target: str = "高难（45~60分钟真实工程/科研硬核任务）"
    custom_instructions: str = ""
    output_constraints: list[str] = Field(default_factory=list)
    round_no: int = 1
    round_rules: list[str] = Field(default_factory=list)
    input_files: list[str] = Field(default_factory=list)
    source_manifest: SourceManifest = Field(default_factory=SourceManifest)


class AIGenerationResponse(BaseModel):
    question: str
    checklist: list[ChecklistItem]
    reference_change: str = ""
    source_notes: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class AIMaterialFile(BaseModel):
    filename: str
    content: str
    verification_note: str = ""


class AIMaterialPackResponse(BaseModel):
    title: str
    source_basis: str = "deterministic_engineering_benchmark"
    origin_reference: str
    license: str = "MIT / Verified Benchmark Input"
    description: str = ""
    entry_readme: str
    files: list[AIMaterialFile]
    data_integrity_notes: list[str] = Field(default_factory=list)


class AIChecklistResult(BaseModel):
    id: str
    result: CheckResult
    observed_value: str = ""
    evidence_path: str = ""
    reason: str = ""


class AIReviewResponse(BaseModel):
    overall_result: CheckResult
    checklist_results: list[AIChecklistResult]
    evidence_gaps: list[str] = Field(default_factory=list)
    retry_required: bool = False
    revision_suggestions: list[str] = Field(default_factory=list)
    recommended_vote: str = ""
    vote_reason: str = ""


class AutoCheckFinding(BaseModel):
    check_name: str
    status: AutoCheckStatus
    target_path: str = ""
    detail: str = ""
    sha256: str = ""


class AutoCheckReport(BaseModel):
    checked_at: str = Field(default_factory=utc_now_iso)
    passed: bool
    output_file_count: int = 0
    file_hashes: dict[str, str] = Field(default_factory=dict)
    findings: list[AutoCheckFinding] = Field(default_factory=list)
    reproducible_entrypoints: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class ReviewOverride(BaseModel):
    id: int | None = None
    run_id: str
    round_no: int
    target_type: str  # checklist_item | overall_result | user_vote
    target_id: str
    before_value: str
    after_value: str
    reason: str
    actor: str
    created_at: str = Field(default_factory=utc_now_iso)


class MergedChecklistItemResult(BaseModel):
    id: str
    requirement: str
    verification_method: str
    evidence_required: str
    auto_status: AutoCheckStatus = AutoCheckStatus.NOT_RUN
    auto_detail: str = ""
    ai_status: CheckResult | None = None
    final_status: CheckResult | None = None
    observed_value: str = ""
    evidence_path: str = ""
    reason: str = ""
    is_overridden: bool = False


class ExecutionReview(BaseModel):
    run_id: str
    round_no: int
    updated_at: str = Field(default_factory=utc_now_iso)
    auto_check_passed: bool | None = None
    ai_overall_result: CheckResult | None = None
    final_overall_result: CheckResult | None = None
    user_vote: UserVote = UserVote.NONE
    vote_reason: str = ""
    confirmed: bool = False
    confirmed_by: str = ""
    confirmed_at: str | None = None
    evidence_gaps: list[str] = Field(default_factory=list)
    revision_suggestions: list[str] = Field(default_factory=list)
    checklist_results: list[MergedChecklistItemResult] = Field(default_factory=list)
    overrides: list[ReviewOverride] = Field(default_factory=list)


class DoubaoInfo(BaseModel):
    log_id: str | None = None
    share_link: str | None = None
    feedback_raw_path: str | None = None
    feedback_parse_warning: str | None = None
    doubao_result_path: str | None = None
    output_dir: str | None = None
    screenshots_dir: str | None = None
    work_duration_seconds: int | None = None
    duration_status: str = "unverified"
    imported_at: str | None = None


class RoundReviewSummary(BaseModel):
    auto_check_path: str | None = None
    ai_review_path: str | None = None
    execution_review_path: str | None = None
    auto_check_passed: bool | None = None
    ai_overall_result: CheckResult | None = None
    overall_result: CheckResult | None = None
    user_vote: UserVote = UserVote.NONE
    vote_reason: str = ""
    confirmed: bool = False


class RoundFeishuInfo(BaseModel):
    record_id: str | None = None
    origin_id: str = ""
    status: str | None = None
    verified: bool = False
    uploaded_at: str | None = None
    verified_at: str | None = None


class RoundRevisionInfo(BaseModel):
    from_round: int
    reason: str
    summary: str
    failure_evidence: list[str] = Field(default_factory=list)
    created_at: str = Field(default_factory=utc_now_iso)


class RoundAidpInfo(BaseModel):
    manifest_path: str | None = None
    task_id: str | None = None
    submitted: bool = False
    reconciled_at: str | None = None
    verified: bool = False
    verified_at: str | None = None


class RoundState(BaseModel):
    round: int = Field(ge=1, le=MAX_ROUNDS)
    stage: RunStage = RunStage.DRAFT
    doubao_project_name: str
    question_sha256: str | None = None
    checklist_sha256: str | None = None
    doubao_package_path: str | None = None
    doubao: DoubaoInfo = Field(default_factory=DoubaoInfo)
    review: RoundReviewSummary = Field(default_factory=RoundReviewSummary)
    feishu: RoundFeishuInfo = Field(default_factory=RoundFeishuInfo)
    aidp: RoundAidpInfo = Field(default_factory=RoundAidpInfo)
    revision: RoundRevisionInfo | None = None
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)


class RunQuestionState(BaseModel):
    reference_id: str
    domain: str
    subdomain: str
    software: str = ""
    reference_summary: str = ""
    reference_change: str = ""
    question_path: str = "question.md"
    checklist_path: str = "checklist.json"
    source_manifest_path: str = "source_manifest.json"
    validation_errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    approved: bool = False
    approved_by: str | None = None
    approved_at: str | None = None


class RunFeishuState(BaseModel):
    record_id: str | None = None
    status: str | None = None
    verified: bool = False


class RunAidpState(BaseModel):
    manifest_path: str | None = None
    task_id: str | None = None
    submitted: bool = False
    reconciled_at: str | None = None


class HistoryEntry(BaseModel):
    at: str = Field(default_factory=utc_now_iso)
    from_stage: RunStage | None = None
    to_stage: RunStage
    event: str
    actor: str = "system"
    round_no: int | None = None
    note: str = ""


class RunState(BaseModel):
    schema_version: int = 1
    run_id: str
    title_slug: str
    stage: RunStage = RunStage.DRAFT
    current_round: int = Field(default=1, ge=1, le=MAX_ROUNDS)
    ai_question_status: AIQuestionStatus = AIQuestionStatus.PENDING
    doubao_status: DoubaoStatus = DoubaoStatus.NOT_STARTED
    ai_review_status: AIReviewStatus = AIReviewStatus.PENDING
    question: RunQuestionState
    rounds: list[RoundState] = Field(default_factory=list)
    first_round_log_id: str | None = None
    feishu: RunFeishuState = Field(default_factory=RunFeishuState)
    aidp: RunAidpState = Field(default_factory=RunAidpState)
    last_error: str | None = None
    history: list[HistoryEntry] = Field(default_factory=list)
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)

    def get_round(self, round_no: int | None = None) -> RoundState:
        target = round_no if round_no is not None else self.current_round
        for item in self.rounds:
            if item.round == target:
                return item
        raise ValueError(f"Round {target} not found in run {self.run_id}")


class EventRecord(BaseModel):
    seq: int | None = None
    event_id: str
    run_id: str
    round_no: int | None = None
    event_type: EventType
    actor: str = "system"
    message: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: str = Field(default_factory=utc_now_iso)


class CandidateInput(BaseModel):
    run_id: str | None = None
    title_slug: str
    domain: str
    subdomain: str
    software: str = ""
    reference_id: str
    reference_summary: str = ""
    reference_change: str = ""
    input_dir: str
    entry_files: list[str] = Field(default_factory=list)
    data_dictionaries: list[str] = Field(default_factory=list)
    run_entrypoints: list[str] = Field(default_factory=list)
    sources: list[SourceEntry] = Field(default_factory=list)
    output_constraints: list[str] = Field(default_factory=list)
