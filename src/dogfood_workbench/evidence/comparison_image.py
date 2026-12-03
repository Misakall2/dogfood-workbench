"""Programmatic 3-column Checklist comparison image composer (SKILL.md §S4).

Layout strictly follows user-approved style:
- Narrow Column 1: Checklist ID (C1, C2, ...)
- Column 2 (Left): Requirement / verification baseline / required evidence
- Column 3 (Right): Actual evidence path and observed value (plus factual status)
- Clean light divider lines; no AI hype, titles, badges, or commentary.
"""

from __future__ import annotations

import os
import re
import tempfile
from collections.abc import Iterable
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from dogfood_workbench.domain.enums import UserVote
from dogfood_workbench.domain.models import ExecutionReview, MergedChecklistItemResult

_AI_TRACE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"由\s*Dogfooding\s*Workbench\s*生成[。.]?", re.IGNORECASE), ""),
    (re.compile(r"Dogfooding\s*Workbench", re.IGNORECASE), ""),
    (re.compile(r"AI\s*(?:独立)?复核|大模型复核|模型复核|自动复核", re.IGNORECASE), "核验"),
    (re.compile(r"AI\s*判定|模型判定|LLM\s*判定|AI\s*认为|模型认为|大模型认为", re.IGNORECASE), "核对确认"),
    (re.compile(r"AI\s*实测|AI\s*检查|AI\s*核验", re.IGNORECASE), "实测"),
    (re.compile(r"AI\s*响应|模型响应", re.IGNORECASE), "核验记录"),
    (re.compile(r"脚本自动检查|自动(?:化)?检查(?:显示)?|自动校验", re.IGNORECASE), "实测检查"),
    (re.compile(r"\b(?:AI|LLM)\b\s*(?=[核实查判认析评建])", re.IGNORECASE), ""),
    (re.compile(r"^[，,：:\s]+"), ""),
]

_STATUS_LABELS: dict[str, tuple[str, tuple[int, int, int]]] = {
    "pass": ("通过", (21, 128, 61)),
    "failed": ("未通过", (185, 28, 28)),
    "pending": ("待核实", (180, 83, 9)),
}


def sanitize_qc_text(text: str) -> str:
    """Strip any accidental AI/model/tool self-references so QC screenshots look purely factual."""
    cleaned = (text or "").strip()
    for pat, repl in _AI_TRACE_PATTERNS:
        cleaned = pat.sub(repl, cleaned)
    return re.sub(r"[ \t]{2,}", " ", cleaned).strip()

FONT_CANDIDATES = [
    # macOS
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/STHeiti Light.ttc",
    "/Library/Fonts/Arial Unicode.ttf",
    # Windows
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    # Linux
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for candidate in FONT_CANDIDATES:
        p = Path(candidate)
        if p.exists():
            try:
                return ImageFont.truetype(str(p), size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _wrap_text(
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: int,
) -> list[str]:
    lines: list[str] = []
    for para in (text or "-").splitlines():
        if not para:
            lines.append("")
            continue
        buf = ""
        for ch in para:
            trial = buf + ch
            if font.getlength(trial) <= max_width or not buf:
                buf = trial
            else:
                lines.append(buf)
                buf = ch
        if buf:
            lines.append(buf)
    return lines or ["-"]


def _effective_status(item: MergedChecklistItemResult) -> str:
    return (
        item.final_status.value
        if item.final_status
        else item.ai_status.value
        if item.ai_status
        else "pending"
    ).lower()


def select_items_for_qc_screenshot(
    review: ExecutionReview, *, only_non_passing: bool = True
) -> list[MergedChecklistItemResult]:
    """Select checklist items to render into the QC screenshot.

    By default only non-passing (`failed` / `pending`) items are included;
    runs where all checklist items passed and user voted like do not need a screenshot.
    """
    if not only_non_passing:
        return list(review.checklist_results)
    return [item for item in review.checklist_results if _effective_status(item) != "pass"]


def needs_qc_screenshot(review: ExecutionReview) -> bool:
    """Return True if a run requires a QC screenshot (has non-passing items or dislike vote)."""
    if not review.checklist_results:
        return False
    if select_items_for_qc_screenshot(review, only_non_passing=True):
        return True
    return review.user_vote == UserVote.DISLIKE


def compose_three_column_checklist_image(
    review: ExecutionReview,
    output_path: Path,
    *,
    width: int = 1600,
    only_non_passing: bool = True,
) -> Path | None:
    """Render a clean 3-column Checklist verification table PNG atomically.

    When `only_non_passing=True` (default):
    - Only renders non-passing (`failed` / `pending`) checklist items.
    - If all items passed and `user_vote != DISLIKE`, removes any stale PNG and returns `None`.
    - If all items passed but `user_vote == DISLIKE`, renders a single factual dislike-reason row.
    """
    target_items = select_items_for_qc_screenshot(review, only_non_passing=only_non_passing)
    include_dislike_fallback = False
    if not target_items:
        if only_non_passing and review.user_vote == UserVote.DISLIKE:
            include_dislike_fallback = True
        else:
            if output_path.exists():
                output_path.unlink(missing_ok=True)
            return None

    font_header = _load_font(20)
    font_id = _load_font(20)
    font_body = _load_font(18)

    pad_x = 24
    pad_y = 16
    line_height = 26
    col1_w = 110
    col2_w = (width - col1_w - pad_x * 2) // 2
    col3_w = width - col1_w - col2_w - pad_x * 2

    x1 = pad_x
    x2 = x1 + col1_w
    x3 = x2 + col2_w

    rows_layout: list[tuple[list[str], list[str], list[str], int]] = []
    header_h = 52

    if include_dislike_fallback:
        id_lines = _wrap_text("反馈", font_id, col1_w - 16)
        left_lines = _wrap_text("整体验收与体验核查（点踩项说明）", font_body, col2_w - 28)
        reason_clean = sanitize_qc_text(review.vote_reason) or "存在体验或交付瑕疵，需下轮重跑核验。"
        right_lines = _wrap_text(f"核对：{reason_clean}\n结论：未通过", font_body, col3_w - 28)
        max_lines = max(len(id_lines), len(left_lines), len(right_lines))
        row_h = max_lines * line_height + pad_y * 2
        rows_layout.append((id_lines, left_lines, right_lines, row_h))

    for item in target_items:
        id_lines = _wrap_text(item.id, font_id, col1_w - 16)
        left_text = (
            f"{sanitize_qc_text(item.requirement)}\n"
            f"基准：{sanitize_qc_text(item.verification_method)}\n"
            f"要求证据：{sanitize_qc_text(item.evidence_required)}"
        )
        left_lines = _wrap_text(left_text, font_body, col2_w - 28)

        raw_status = _effective_status(item)
        status_label, _ = _STATUS_LABELS.get(raw_status, ("待核实", (100, 116, 139)))
        right_parts: list[str] = []
        if item.evidence_path:
            right_parts.append(f"位置：{sanitize_qc_text(item.evidence_path)}")
        if item.observed_value:
            right_parts.append(f"实测：{sanitize_qc_text(item.observed_value)}")
        if item.reason:
            right_parts.append(f"核对：{sanitize_qc_text(item.reason)}")
        right_parts.append(f"结论：{status_label}")
        right_lines = _wrap_text("\n".join(right_parts), font_body, col3_w - 28)

        max_lines = max(len(id_lines), len(left_lines), len(right_lines))
        row_h = max_lines * line_height + pad_y * 2
        rows_layout.append((id_lines, left_lines, right_lines, row_h))

    total_h = header_h + sum(r[3] for r in rows_layout) + pad_y
    img = Image.new("RGB", (width, max(total_h, 160)), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)

    # Header bar
    draw.rectangle([(0, 0), (width, header_h)], fill=(248, 250, 252))
    draw.text((x1 + 8, 14), "编号", fill=(30, 41, 59), font=font_header)
    draw.text((x2 + 12, 14), "原始要求 / 验收基准", fill=(30, 41, 59), font=font_header)
    draw.text((x3 + 12, 14), "实际文件位置与实测值", fill=(30, 41, 59), font=font_header)
    draw.line([(0, header_h), (width, header_h)], fill=(203, 213, 225), width=2)

    # Vertical column dividers
    draw.line([(x2, 0), (x2, total_h)], fill=(226, 232, 240), width=1)
    draw.line([(x3, 0), (x3, total_h)], fill=(226, 232, 240), width=1)

    y = header_h
    for idx, (id_lines, left_lines, right_lines, row_h) in enumerate(rows_layout):
        if idx % 2 == 1:
            draw.rectangle([(0, y + 1), (width, y + row_h)], fill=(252, 253, 255))
            draw.line([(x2, y), (x2, y + row_h)], fill=(226, 232, 240), width=1)
            draw.line([(x3, y), (x3, y + row_h)], fill=(226, 232, 240), width=1)

        def _draw_lines(
            x_pos: int,
            top_y: int,
            text_lines: Iterable[str],
            font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
            color: tuple[int, int, int],
        ) -> None:
            cy = top_y + pad_y
            for ln in text_lines:
                draw.text((x_pos, cy), ln, fill=color, font=font)
                cy += line_height

        _draw_lines(x1 + 8, y, id_lines, font_id, (15, 23, 42))
        _draw_lines(x2 + 12, y, left_lines, font_body, (30, 41, 59))
        _draw_lines(x3 + 12, y, right_lines, font_body, (15, 23, 42))

        y += row_h
        draw.line([(0, y), (width, y)], fill=(226, 232, 240), width=1)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".checklist-cmp-", suffix=".png", dir=str(output_path.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        img.save(tmp_path, format="PNG", optimize=True)
        os.replace(tmp_path, output_path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise
    return output_path
