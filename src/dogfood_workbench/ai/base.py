"""AIProvider adapter interface (PRD §10)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class ManualAIResponseRequired(Exception):
    """Raised by ManualAIProvider after exporting a prompt for offline LLM execution."""

    def __init__(self, message: str, prompt_path: str, import_hint: str) -> None:
        super().__init__(message)
        self.message = message
        self.prompt_path = prompt_path
        self.import_hint = import_hint


class AIProvider(ABC):
    @abstractmethod
    def generate_question(self, context: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def review_run(self, context: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError

    def curate_materials(self, context: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError("当前 AI Provider 不支持自动构建输入素材包。")
