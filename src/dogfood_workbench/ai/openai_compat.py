"""OpenAI-compatible and Enterprise internal LLM API provider."""

from __future__ import annotations

import json
import re
from typing import Any

import httpx

from dogfood_workbench.ai.base import AIProvider
from dogfood_workbench.ai.prompts import (
    GENERATION_SYSTEM_PROMPT,
    MATERIAL_CURATION_SYSTEM_PROMPT,
    REVIEW_SYSTEM_PROMPT,
    build_generation_user_prompt,
    build_material_curation_user_prompt,
    build_review_user_prompt,
)
from dogfood_workbench.config.models import AIConfig
from dogfood_workbench.domain.state_machine import WorkbenchError

JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*\})\s*```", re.DOTALL)


def extract_json_object(raw_text: str) -> dict[str, Any]:
    text = raw_text.strip()
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    match = JSON_FENCE_RE.search(text)
    if match:
        parsed = json.loads(match.group(1))
        if isinstance(parsed, dict):
            return parsed
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        parsed = json.loads(text[start : end + 1])
        if isinstance(parsed, dict):
            return parsed
    raise WorkbenchError(
        "AI 响应不是合法的 JSON 对象。",
        error_code="AI_INVALID_JSON",
        status_code=502,
        details={"raw_preview": text[:400]},
    )


class OpenAICompatibleProvider(AIProvider):
    """Supports OpenAI API and configurable enterprise OpenAI-compatible gateways."""

    def __init__(self, config: AIConfig, api_key: str | None) -> None:
        self.config = config
        self.api_key = api_key

    def _endpoint(self) -> str:
        base = (self.config.base_url or "https://api.openai.com/v1").rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        return f"{base}/chat/completions"

    def _call_chat(self, *, model: str, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        if not self.api_key and self.config.provider == "openai":
            raise WorkbenchError(
                f"未配置 AI API Key（请设置环境变量 {self.config.api_key_env} 或写入系统凭据库，或切换为 manual 模式）。",
                error_code="AI_CREDENTIALS_MISSING",
                status_code=400,
            )

        headers = {
            "Content-Type": "application/json",
            **self.config.extra_headers,
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        payload = {
            "model": model,
            "temperature": self.config.temperature,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        try:
            with httpx.Client(timeout=self.config.timeout_seconds) as client:
                resp = client.post(self._endpoint(), headers=headers, json=payload)
                resp.raise_for_status()
                body = resp.json()
        except httpx.HTTPError as exc:
            raise WorkbenchError(
                f"调用 AI API 失败: {exc}",
                error_code="AI_API_ERROR",
                status_code=502,
            ) from exc

        try:
            content = body["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise WorkbenchError(
                "AI API 返回格式缺少 choices[0].message.content。",
                error_code="AI_RESPONSE_MALFORMED",
                status_code=502,
                details={"body_keys": list(body.keys()) if isinstance(body, dict) else []},
            ) from exc

        return extract_json_object(content)

    def generate_question(self, context: dict[str, Any]) -> dict[str, Any]:
        return self._call_chat(
            model=self.config.model_generation,
            system_prompt=GENERATION_SYSTEM_PROMPT,
            user_prompt=build_generation_user_prompt(context),
        )

    def review_run(self, context: dict[str, Any]) -> dict[str, Any]:
        return self._call_chat(
            model=self.config.model_review,
            system_prompt=REVIEW_SYSTEM_PROMPT,
            user_prompt=build_review_user_prompt(context),
        )

    def curate_materials(self, context: dict[str, Any]) -> dict[str, Any]:
        return self._call_chat(
            model=self.config.model_generation,
            system_prompt=MATERIAL_CURATION_SYSTEM_PROMPT,
            user_prompt=build_material_curation_user_prompt(context),
        )
