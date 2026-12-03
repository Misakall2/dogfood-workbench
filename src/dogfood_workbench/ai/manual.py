"""Offline manual prompt export / JSON response import provider (PRD §10)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from dogfood_workbench.ai.base import AIProvider, ManualAIResponseRequired
from dogfood_workbench.ai.prompts import (
    GENERATION_SYSTEM_PROMPT,
    REVIEW_SYSTEM_PROMPT,
    build_generation_user_prompt,
    build_review_user_prompt,
)
from dogfood_workbench.storage.atomic_fs import atomic_write_text


class ManualAIProvider(AIProvider):
    """Exports full prompts for external manual model invocation and tells user how to import JSON."""

    def __init__(self, ai_dir: Path, run_id: str, round_no: int = 1) -> None:
        self.ai_dir = ai_dir
        self.run_id = run_id
        self.round_no = round_no

    def generate_question(self, context: dict[str, Any]) -> dict[str, Any]:
        prompt_md = (
            "# Manual AI Question Generation Prompt\n\n"
            "## System Prompt\n\n"
            f"{GENERATION_SYSTEM_PROMPT.strip()}\n\n"
            "## User Prompt\n\n"
            f"{build_generation_user_prompt(context)}\n"
        )
        out_path = self.ai_dir / f"manual_generation_r{self.round_no}_prompt.md"
        atomic_write_text(out_path, prompt_md)
        hint = f"dogfood generate-question {self.run_id} --manual-import <response.json>"
        raise ManualAIResponseRequired(
            f"已导出离线出题提示词到 {out_path}，调用外部模型获取 JSON 后请执行：{hint}",
            prompt_path=str(out_path),
            import_hint=hint,
        )

    def review_run(self, context: dict[str, Any]) -> dict[str, Any]:
        prompt_md = (
            "# Manual AI Review Prompt\n\n"
            "## System Prompt\n\n"
            f"{REVIEW_SYSTEM_PROMPT.strip()}\n\n"
            "## User Prompt\n\n"
            f"{build_review_user_prompt(context)}\n"
        )
        out_path = self.ai_dir / f"manual_review_r{self.round_no}_prompt.md"
        atomic_write_text(out_path, prompt_md)
        hint = f"dogfood review {self.run_id} --round {self.round_no} --ai --manual-import <response.json>"
        raise ManualAIResponseRequired(
            f"已导出离线复核提示词到 {out_path}，调用外部模型获取 JSON 后请执行：{hint}",
            prompt_path=str(out_path),
            import_hint=hint,
        )
