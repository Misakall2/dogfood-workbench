"""Validation for manual Doubao execution imports (PRD §5.5)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from dogfood_workbench.storage.atomic_fs import list_files_recursive, sha256_file

SHARE_LINK_RE = re.compile(r"https://www\.doubao\.com/thread/[A-Za-z0-9_\-]+")
LOG_ID_RE = re.compile(r"日志\s*ID\s*[:：]\s*([A-Za-z0-9_\-]+)")
DURATION_MIN_SEC_RE = re.compile(r"(\d+)\s*分\s*(\d+)\s*秒")
INVALID_SESSION_URL_RE = re.compile(r"chrome://doubao-chat/chat/")


@dataclass
class ParsedFeedback:
    share_link: str | None
    log_id: str | None
    work_duration_seconds: int | None
    warnings: list[str]
    errors: list[str]


def parse_doubao_feedback(raw_text: str) -> ParsedFeedback:
    """Parse share_link and log_id strictly from Doubao '反馈与举报' raw text."""
    warnings: list[str] = []
    errors: list[str] = []
    text = raw_text.strip()
    if not text:
        errors.append("原始反馈文本 feedback_raw.txt 为空。")
        return ParsedFeedback(None, None, None, warnings, errors)

    if INVALID_SESSION_URL_RE.search(text):
        errors.append(
            "检测到 `chrome://doubao-chat/chat/...` 会话地址，按规则不能替代「反馈与举报」里的分享链接或日志 ID。"
        )

    share_match = SHARE_LINK_RE.search(text)
    log_match = LOG_ID_RE.search(text)
    dur_match = DURATION_MIN_SEC_RE.search(text)

    share_link = share_match.group(0) if share_match else None
    log_id = log_match.group(1) if log_match else None
    duration_seconds = (
        int(dur_match.group(1)) * 60 + int(dur_match.group(2)) if dur_match else None
    )

    if not share_link:
        warnings.append("未能从反馈原文解析分享链接 (https://www.doubao.com/thread/...)。")
    if not log_id:
        warnings.append("未能从反馈原文解析日志 ID (日志 ID: ...)。")

    return ParsedFeedback(
        share_link=share_link,
        log_id=log_id,
        work_duration_seconds=duration_seconds,
        warnings=warnings,
        errors=errors,
    )


def validate_round_import(
    *,
    output_dir: Path,
    feedback_raw_text: str,
    missing_feedback_reason: str | None,
    expected_question_sha256: str | None,
    current_question_sha256: str,
    expected_checklist_sha256: str | None,
    current_checklist_sha256: str,
    previous_round_output_dirs: list[Path],
    allow_empty_output: bool = False,
) -> tuple[ParsedFeedback, list[str], list[str]]:
    """Validate imported Doubao execution artifacts and prevent cross-round contamination."""
    errors: list[str] = []
    warnings: list[str] = []

    if not output_dir.exists() or not output_dir.is_dir():
        if not allow_empty_output:
            errors.append(f"产物目录不存在：{output_dir}")
        output_files: list[Path] = []
    else:
        output_files = list_files_recursive(output_dir)
        if not output_files and not allow_empty_output:
            errors.append("产物目录为空，不能将未产生实际产物的执行记为可复核。")

    parsed = parse_doubao_feedback(feedback_raw_text)
    errors.extend(parsed.errors)
    warnings.extend(parsed.warnings)

    if (not parsed.share_link or not parsed.log_id) and not (missing_feedback_reason or "").strip():
        errors.append(
            "无法从反馈原文解析完整的分享链接和日志 ID；若属界面异常缺失，请显式传入 missing_feedback_reason 说明原因。"
        )

    if expected_question_sha256 and expected_question_sha256 != current_question_sha256:
        errors.append("当前 question.md 版本与本轮导出时的冻结版本不一致，请确认轮次。")
    if expected_checklist_sha256 and expected_checklist_sha256 != current_checklist_sha256:
        errors.append("当前 checklist.json 版本与本轮导出时的冻结版本不一致，请确认轮次。")

    # Cross-round contamination check: ensure no exact previous-round output archive/files were mixed in
    if output_files and previous_round_output_dirs:
        prev_hashes: dict[str, str] = {}
        for prev_dir in previous_round_output_dirs:
            for pf in list_files_recursive(prev_dir):
                # Skip tiny boilerplate files (< 32 bytes) to avoid false positives on empty markers
                if pf.stat().st_size >= 32:
                    prev_hashes[sha256_file(pf)] = pf.name
        contaminated: list[str] = []
        for cur_file in output_files:
            if cur_file.stat().st_size < 32:
                continue
            h = sha256_file(cur_file)
            if h in prev_hashes and cur_file.name == prev_hashes[h]:
                contaminated.append(cur_file.name)
        if contaminated:
            errors.append(
                f"检测到疑似混入上一轮相同产物文件（内容哈希完全一致）：{', '.join(sorted(set(contaminated)))}"
            )

    return parsed, errors, warnings
