"""Deterministic question & checklist validation (PRD §5.3)."""

from __future__ import annotations

import re
from pathlib import Path

from dogfood_workbench.domain.models import ChecklistItem, SourceManifest

INPUT_PATH_RE = re.compile(r"(?<![A-Za-z0-9_/\-])((?:base/)?input/[A-Za-z0-9_.\-/]+)")
OUTPUT_PATH_RE = re.compile(r"(?<![A-Za-z0-9_/\-])((?:base/)?output/[A-Za-z0-9_.\-/]+)")
HOST_PATH_RE = re.compile(
    r"(/Users/[^\s`'\"]+|/home/[^\s`'\"]+|[A-Za-z]:\\[^\s`'\"]+|live-workspace/[^\s`'\"]+|runs/\d{2}-[A-Za-z0-9_\-]+/)"
)
BANNED_META_PHRASES = [
    "请作为 AI",
    "请作为AI",
    "请深入分析",
    "生成一份高质量报告",
    "根据以下复杂场景完成任务",
]

_CJK_CHARS = r"\u4e00-\u9fff\u3000-\u303f\uff00-\uffef"
_CJK_SPACE_AFTER_RE = re.compile(rf"(?<=[{_CJK_CHARS}])[ \t]+")
_CJK_SPACE_BEFORE_RE = re.compile(rf"[ \t]+(?=[{_CJK_CHARS}])")
_LEADING_BULLET_RE = re.compile(r"^\s*(?:[-*•]\s+)")
_LEADING_HEADING_RE = re.compile(r"^\s*#{1,6}\s+")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
_MD_FENCE_RE = re.compile(r"```[A-Za-z0-9_+-]*")
_MD_BOLD_RE = re.compile(r"\*\*([^*]+?)\*\*")
_MD_STRIKE_RE = re.compile(r"~~([^~]+?)~~")
_MD_UNDERLINE_BOLD_RE = re.compile(r"(?<!\w)__(?!\s)([^_]*[\u4e00-\u9fff][^_]*?)(?<!\s)__(?!\w)")
_MD_CJK_ITALIC_RE = re.compile(r"(?<![\w/])\*([^\s*][^*]*[\u4e00-\u9fff][^*]*?)\*(?!\w)")
_FORBIDDEN_MD_RE = re.compile(r"\*\*|`|~~")
_ROUND_CONTEXT_LEAK_RE = re.compile(
    r"(?:第\s*[二三23]\s*轮|上一轮|上轮|首轮|重试轮|重跑|返修|上次失败|针对上轮|承接上轮|(?<![A-Za-z0-9_])R[23](?![A-Za-z0-9_]))"
)


def strip_markdown_formatting(text: str) -> str:
    """Remove Markdown syntax (bold **, backticks `, headings #, ~~, CJK italics)
    so the plain text stored on Feishu/AIDP matches 100% what Doubao renders."""
    cleaned = _MD_FENCE_RE.sub("", text)
    cleaned = _MD_LINK_RE.sub(r"\1", cleaned)
    # Iteratively unwrap **bold** and ~~strike~~
    for _ in range(3):
        next_c = _MD_BOLD_RE.sub(r"\1", cleaned)
        next_c = _MD_STRIKE_RE.sub(r"\1", next_c)
        next_c = _MD_UNDERLINE_BOLD_RE.sub(r"\1", next_c)
        next_c = _MD_CJK_ITALIC_RE.sub(r"\1", next_c)
        if next_c == cleaned:
            break
        cleaned = next_c
    # Remove any leftover stray ** or backticks `
    cleaned = cleaned.replace("**", "").replace("`", "")
    return cleaned


def normalize_question_single_line(question_md: str) -> str:
    """Flatten a question into a single continuous plain-text line with zero newlines,
    zero Markdown formatting symbols (**, `, #, ~~), and no redundant whitespace.

    - Removes all CR/LF line breaks, blank lines, heading hashes, and indentation spaces.
    - Strips Markdown bold/code/italic symbols so Doubao rendering matches platform plain text 100%.
    - Converts Markdown bullet lines cleanly into inline prose.
    - Collapses repeated spaces and strips superfluous spaces adjacent to CJK characters/punctuation,
      while preserving necessary single spaces inside ASCII commands or identifiers.
    """
    raw_lines = [ln.strip() for ln in question_md.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    lines = [ln for ln in raw_lines if ln]
    if not lines:
        return ""

    parts: list[str] = []
    for ln in lines:
        cleaned = _LEADING_HEADING_RE.sub("", ln)
        cleaned = _LEADING_BULLET_RE.sub("", cleaned)
        cleaned = strip_markdown_formatting(cleaned).strip()
        if not cleaned:
            continue
        if parts:
            prev = parts[-1]
            # Join with a space only when both boundaries are ASCII word chars; otherwise join directly
            if prev[-1].isascii() and prev[-1].isalnum() and cleaned[0].isascii() and cleaned[0].isalnum():
                parts.append(" " + cleaned)
            elif prev[-1] not in "。！？；：，、,.!?;:":
                parts.append("；" + cleaned)
            else:
                parts.append(cleaned)
        else:
            parts.append(cleaned)

    merged = "".join(parts)
    merged = strip_markdown_formatting(merged)
    merged = re.sub(r"[ \t]+", " ", merged).strip()
    merged = _CJK_SPACE_AFTER_RE.sub("", merged)
    merged = _CJK_SPACE_BEFORE_RE.sub("", merged)
    return merged


def validate_question_and_checklist(
    *,
    run_dir: Path,
    reference_id: str,
    claim_exists: bool,
    has_claim_catalog: bool,
    question_md: str,
    checklist: list[ChecklistItem],
    manifest: SourceManifest,
    ai_warnings: list[str] | None = None,
) -> tuple[list[str], list[str]]:
    """Run deterministic checks on generated/edited question and checklist.

    Returns (blocking_errors, warnings).
    """
    errors: list[str] = []
    warnings: list[str] = list(ai_warnings or [])

    # 1. reference_id check
    if not reference_id.strip():
        errors.append("缺少认领表 reference_id。")
    elif has_claim_catalog and not claim_exists:
        errors.append(f"reference_id '{reference_id}' 不在当前认领表中。")

    # 2. Provenance & manifest gate
    if not manifest.provenance_verified or not manifest.sources:
        errors.append("真实素材来源清单未通过核验，阻止进入豆包执行。")

    # 3. Question body checks
    q_text = question_md.strip()
    if len(q_text) < 40:
        errors.append("题目内容过短，未写清背景、输入、操作、输出位置和验收状态。")

    if "\n" in q_text or "\r" in q_text:
        errors.append("题目包含回车或换行符，必须为无回车换行的连续单行文本。")

    if _FORBIDDEN_MD_RE.search(q_text):
        errors.append(
            "题目包含 Markdown 富文本符号（如 ** 加粗、反引号 ` 或 ~~），粘贴到豆包后会被渲染隐藏，导致与平台纯文本题目不一致；请移除这些格式符号。"
        )

    leaked_round_terms = sorted(set(_ROUND_CONTEXT_LEAK_RE.findall(q_text)))
    if leaked_round_terms:
        errors.append(
            f"题目正文中不能包含轮次或上下文描述（发现：{', '.join(leaked_round_terms[:4])}）；每轮都是新开独立对话，请写成完全独立的新题面。"
        )

    for phrase in BANNED_META_PHRASES:
        if phrase in q_text:
            warnings.append(f"题面包含模板化/模型元话术「{phrase}」，建议改为自然口语化交代。")

    # Check for leaked local/host absolute paths (Doubao selects working dir directly)
    leaked_host_paths = sorted(set(HOST_PATH_RE.findall(q_text)))
    if leaked_host_paths:
        errors.append(
            f"题面不能包含本机绝对路径或工作区路径（发现：{', '.join(leaked_host_paths[:3])}），请只写当前目录下的相对路径或文件名（如 input/README.md、output/report.md）。"
        )

    # Check entry files are referenced in question
    if manifest.entry_files:
        mentioned_entry = any(
            (Path(ef).name in q_text) or (ef in q_text) or (f"base/{ef}" in q_text)
            for ef in manifest.entry_files
        )
        if not mentioned_entry:
            errors.append(
                f"题面未点名入口文件（例如 {', '.join(manifest.entry_files)}），不能让豆包自行猜测入口。"
            )

    # Check referenced input paths actually exist
    for raw_in in INPUT_PATH_RE.findall(q_text):
        cleaned_in = raw_in.rstrip(".,;:")
        if not cleaned_in or cleaned_in in ("input", "base/input", "input/", "base/input/"):
            continue
        normalized = cleaned_in.removeprefix("base/")
        target = run_dir / normalized
        if not target.exists():
            errors.append(f"题面要求的输入路径不存在：{cleaned_in}（对应 {normalized}）")

    # 4. Checklist structural & uniqueness checks
    if not checklist:
        errors.append("Checklist 为空，至少需要一条可验证验收项。")
    else:
        seen_ids: set[str] = set()
        for idx, item in enumerate(checklist, start=1):
            cid = item.id.strip()
            if not cid:
                errors.append(f"第 {idx} 条 Checklist 缺少唯一 ID。")
            elif cid in seen_ids:
                errors.append(f"Checklist ID 重复：{cid}")
            else:
                seen_ids.add(cid)

            if not item.requirement.strip():
                errors.append(f"Checklist {cid or idx} 缺少 requirement。")
            if not item.verification_method.strip():
                errors.append(f"Checklist {cid or idx} 缺少 verification_method（验证方式）。")
            if not item.evidence_required.strip():
                errors.append(f"Checklist {cid or idx} 缺少 evidence_required（证据要求）。")

    # 5. Deliverable coverage check: every explicit output file mentioned in question must be covered
    checklist_blob = "\n".join(
        f"{c.requirement} {c.verification_method} {c.evidence_required}" for c in checklist
    )
    output_targets = sorted({p.rstrip(".,;:") for p in OUTPUT_PATH_RE.findall(q_text)})
    for out_ref in output_targets:
        stripped = out_ref.rstrip("/")
        if stripped in ("output", "base/output"):
            continue
        basename = Path(stripped).name
        if stripped not in checklist_blob and basename not in checklist_blob:
            errors.append(
                f"题面要求的输出交付物 `{out_ref}` 未被任何 Checklist 条目覆盖。"
            )

    return errors, warnings
