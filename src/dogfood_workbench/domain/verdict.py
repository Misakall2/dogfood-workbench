"""Deterministic round verdict engine (PRD §5.6).

Final round status is always decided by explicit rules, never freely rewritten by an LLM.
"""

from __future__ import annotations

from dataclasses import dataclass

from dogfood_workbench.domain.enums import MAX_ROUNDS, CheckResult, RunStage, UserVote


@dataclass(frozen=True)
class VerdictDecision:
    overall_result: CheckResult
    post_confirm_stage: RunStage
    post_feishu_stage: RunStage
    retry_required: bool
    reason: str


def evaluate_round_verdict(
    checklist_statuses: list[CheckResult],
    user_vote: UserVote,
    round_no: int,
) -> VerdictDecision:
    """Evaluate deterministic round verdict per PRD §5.6:

    - 全部 Checklist 通过 + 用户点赞 -> finished (after Feishu upload)
    - 任一明确失败或用户点踩 -> retry_required (for round 1 & 2)
    - 只有待核实项且没有失败证据 -> pending_verification
    - 第三轮完成 -> finished，不创建第四轮
    """
    if not checklist_statuses:
        return VerdictDecision(
            overall_result=CheckResult.PENDING,
            post_confirm_stage=RunStage.PENDING_VERIFICATION,
            post_feishu_stage=RunStage.PENDING_VERIFICATION,
            retry_required=False,
            reason="缺少 Checklist 复核条目，需补充证据后再确认。",
        )

    has_failed = any(s == CheckResult.FAILED for s in checklist_statuses)
    has_pending = any(s == CheckResult.PENDING for s in checklist_statuses)
    all_pass = all(s == CheckResult.PASS for s in checklist_statuses)

    # 1. Explicit failure always marks overall_result = failed.
    if has_failed:
        if round_no >= MAX_ROUNDS:
            return VerdictDecision(
                overall_result=CheckResult.FAILED,
                post_confirm_stage=RunStage.REVIEWED,
                post_feishu_stage=RunStage.FINISHED,
                retry_required=False,
                reason="存在明确失败项；当前为第 3 轮，完成后结束，不创建第 4 轮。",
            )
        return VerdictDecision(
            overall_result=CheckResult.FAILED,
            post_confirm_stage=RunStage.REVIEWED,
            post_feishu_stage=RunStage.RETRY_REQUIRED,
            retry_required=True,
            reason="存在明确失败项，上传飞书后需创建下一轮重试。",
        )

    # 2. User dislike triggers retry (for round < 3) even if all checklist items passed.
    if user_vote == UserVote.DISLIKE:
        overall = CheckResult.PASS if all_pass else CheckResult.PENDING
        if has_pending:
            # Pending items with dislike still allow retry or require clarity; PRD says:
            # 任一明确失败或用户点踩 -> retry_required (第3轮则 finished)
            pass
        if round_no >= MAX_ROUNDS:
            return VerdictDecision(
                overall_result=overall,
                post_confirm_stage=RunStage.REVIEWED,
                post_feishu_stage=RunStage.FINISHED,
                retry_required=False,
                reason="用户点踩；当前为第 3 轮，完成后结束，不创建第 4 轮。",
            )
        return VerdictDecision(
            overall_result=overall,
            post_confirm_stage=RunStage.REVIEWED,
            post_feishu_stage=RunStage.RETRY_REQUIRED,
            retry_required=True,
            reason="用户点踩，上传飞书后需创建下一轮重试。",
        )

    # 3. Only pending items and no failure evidence -> pending_verification.
    if has_pending:
        return VerdictDecision(
            overall_result=CheckResult.PENDING,
            post_confirm_stage=RunStage.PENDING_VERIFICATION,
            post_feishu_stage=RunStage.PENDING_VERIFICATION,
            retry_required=False,
            reason="存在待核实项且无明确失败证据，进入 pending_verification 等待补证。",
        )

    # 4. All checklist items pass.
    if all_pass:
        if user_vote == UserVote.LIKE:
            return VerdictDecision(
                overall_result=CheckResult.PASS,
                post_confirm_stage=RunStage.REVIEWED,
                post_feishu_stage=RunStage.FINISHED,
                retry_required=False,
                reason="全部 Checklist 通过且用户点赞，上传飞书后结束。",
            )
        # All passed, no vote yet
        if round_no >= MAX_ROUNDS:
            return VerdictDecision(
                overall_result=CheckResult.PASS,
                post_confirm_stage=RunStage.REVIEWED,
                post_feishu_stage=RunStage.FINISHED,
                retry_required=False,
                reason="全部 Checklist 通过；第 3 轮完成后结束。",
            )
        return VerdictDecision(
            overall_result=CheckResult.PASS,
            post_confirm_stage=RunStage.PENDING_VERIFICATION,
            post_feishu_stage=RunStage.PENDING_VERIFICATION,
            retry_required=False,
            reason="全部 Checklist 通过，尚需用户确认点赞/点踩。",
        )

    return VerdictDecision(
        overall_result=CheckResult.PENDING,
        post_confirm_stage=RunStage.PENDING_VERIFICATION,
        post_feishu_stage=RunStage.PENDING_VERIFICATION,
        retry_required=False,
        reason="复核状态待核实。",
    )
