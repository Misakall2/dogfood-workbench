"""Explicit finite state machine and action guards for Dogfooding Workbench."""

from __future__ import annotations

from dogfood_workbench.domain.enums import MAX_ROUNDS, RunStage
from dogfood_workbench.domain.models import HistoryEntry, RunState, utc_now_iso

ALLOWED_TRANSITIONS: dict[RunStage, set[RunStage]] = {
    RunStage.DRAFT: {RunStage.DRAFT, RunStage.READY_FOR_DOUBAO},
    RunStage.READY_FOR_DOUBAO: {RunStage.DRAFT, RunStage.AWAITING_USER_EXECUTION},
    RunStage.AWAITING_USER_EXECUTION: {RunStage.READY_FOR_REVIEW},
    RunStage.READY_FOR_REVIEW: {
        RunStage.READY_FOR_REVIEW,
        RunStage.PENDING_VERIFICATION,
        RunStage.REVIEWED,
    },
    RunStage.PENDING_VERIFICATION: {
        RunStage.READY_FOR_REVIEW,
        RunStage.PENDING_VERIFICATION,
        RunStage.REVIEWED,
    },
    RunStage.REVIEWED: {
        RunStage.FEISHU_UPLOADED,
        RunStage.RETRY_REQUIRED,
        RunStage.FINISHED,
    },
    RunStage.FEISHU_UPLOADED: {
        RunStage.FINISHED,
        RunStage.RETRY_REQUIRED,
    },
    RunStage.RETRY_REQUIRED: {
        RunStage.NEXT_ROUND,
    },
    RunStage.NEXT_ROUND: {
        RunStage.DRAFT,
        RunStage.READY_FOR_DOUBAO,
    },
    RunStage.FINISHED: {
        RunStage.FINISHED,
    },
}


class WorkbenchError(Exception):
    """Base structured error surfaced consistently by CLI and REST API."""

    def __init__(
        self,
        message: str,
        *,
        error_code: str = "WORKBENCH_ERROR",
        status_code: int = 400,
        details: dict[str, object] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.error_code = error_code
        self.status_code = status_code
        self.details = details or {}


class StateTransitionError(WorkbenchError):
    """Raised whenever an action violates the state machine or guards."""

    def __init__(
        self,
        message: str,
        *,
        current_stage: RunStage,
        target_stage: RunStage | None = None,
        allowed_actions: list[str] | None = None,
        error_code: str = "INVALID_STAGE_TRANSITION",
    ) -> None:
        super().__init__(
            message,
            error_code=error_code,
            status_code=409,
            details={
                "current_stage": current_stage.value,
                "target_stage": target_stage.value if target_stage else None,
                "allowed_actions": allowed_actions or [],
            },
        )
        self.current_stage = current_stage
        self.target_stage = target_stage
        self.allowed_actions = allowed_actions or []


def get_allowed_actions(state: RunState) -> list[str]:
    """Return actions legal in the run's current state (drives UI & guards)."""
    stage = state.stage
    if stage == RunStage.DRAFT:
        actions = ["generate_question"]
        if not state.question.validation_errors and state.ai_question_status in (
            "generated",
            "warning",
            "approved",
        ):
            actions.append("approve_question")
        return actions
    if stage == RunStage.NEXT_ROUND:
        return ["generate_question", "approve_question"]
    if stage == RunStage.READY_FOR_DOUBAO:
        return ["export_doubao", "generate_question"]
    if stage == RunStage.AWAITING_USER_EXECUTION:
        return ["import_doubao_result"]
    if stage == RunStage.READY_FOR_REVIEW:
        return ["run_review", "override_checklist", "confirm_review"]
    if stage == RunStage.PENDING_VERIFICATION:
        return ["import_doubao_result", "run_review", "override_checklist", "confirm_review"]
    if stage == RunStage.REVIEWED:
        return ["upload_feishu", "export_aidp"]
    if stage == RunStage.FEISHU_UPLOADED:
        return ["verify_feishu", "export_aidp"]
    if stage == RunStage.RETRY_REQUIRED:
        if state.current_round < MAX_ROUNDS:
            return ["create_next_round"]
        return []
    if stage == RunStage.FINISHED:
        actions = ["export_aidp"]
        if not state.aidp.submitted:
            actions.append("reconcile_aidp")
        return actions
    return []


def get_next_action_label(state: RunState) -> str:
    mapping = {
        RunStage.DRAFT: "生成并确认题目",
        RunStage.NEXT_ROUND: "修订题面并确认下一轮",
        RunStage.READY_FOR_DOUBAO: "导出豆包执行包",
        RunStage.AWAITING_USER_EXECUTION: "在豆包执行并导入结果",
        RunStage.READY_FOR_REVIEW: "运行自动检查与 AI 复核并确认",
        RunStage.PENDING_VERIFICATION: "补充证据并完成复核",
        RunStage.REVIEWED: "上传飞书并回读验证",
        RunStage.FEISHU_UPLOADED: "核验飞书并流转状态",
        RunStage.RETRY_REQUIRED: (
            "填写修订说明并创建下一轮" if state.current_round < MAX_ROUNDS else "已达三轮上限"
        ),
        RunStage.FINISHED: "已提交 AIDP" if state.aidp.submitted else "导出 AIDP 清单或回写题目ID",
    }
    return mapping.get(state.stage, "查看详情")


def assert_can_transition(state: RunState, target: RunStage, reason: str = "") -> None:
    allowed = ALLOWED_TRANSITIONS.get(state.stage, set())
    if target not in allowed:
        msg = (
            f"Cannot transition run '{state.run_id}' from '{state.stage.value}' "
            f"to '{target.value}'."
        )
        if reason:
            msg = f"{msg} {reason}"
        raise StateTransitionError(
            msg,
            current_stage=state.stage,
            target_stage=target,
            allowed_actions=get_allowed_actions(state),
        )


def transition_state(
    state: RunState,
    target: RunStage,
    *,
    event: str,
    actor: str = "system",
    note: str = "",
    round_no: int | None = None,
) -> RunState:
    assert_can_transition(state, target)
    prev = state.stage
    now = utc_now_iso()
    state.stage = target
    state.updated_at = now
    effective_round = round_no if round_no is not None else state.current_round
    if state.rounds:
        try:
            r = state.get_round(effective_round)
            r.stage = target
            r.updated_at = now
        except ValueError:
            pass
    state.history.append(
        HistoryEntry(
            at=now,
            from_stage=prev,
            to_stage=target,
            event=event,
            actor=actor,
            round_no=effective_round,
            note=note,
        )
    )
    return state
