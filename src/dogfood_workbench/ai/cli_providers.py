"""Local CLI AI providers invoking `codex exec` and `agy --print` non-interactively.

Both providers:
- Invoke local binaries via subprocess.run(list_args) without shell interpolation.
- Enforce structured JSON output via --output-schema (codex) / --json-schema (agy).
- Archive raw CLI invocation receipts under runs/<run_id>/ai/archive/ for auditability.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_TRANSIENT_CLI_ERROR_MARKERS = (
    ": eof",
    "unexpected eof",
    "connection reset",
    "broken pipe",
    "tls handshake timeout",
    "i/o timeout",
    "context deadline exceeded",
    "temporary failure",
    "service unavailable",
    "bad gateway",
    "too many requests",
    "http 502",
    "http 503",
    "http 504",
    "http 429",
    "loadcodeassist",
)


def _is_transient_cli_error(text: str) -> bool:
    low = (text or "").lower()
    return any(marker in low for marker in _TRANSIENT_CLI_ERROR_MARKERS)

from dogfood_workbench.ai.base import AIProvider
from dogfood_workbench.ai.openai_compat import extract_json_object
from dogfood_workbench.ai.prompts import (
    GENERATION_SYSTEM_PROMPT,
    MATERIAL_CURATION_SYSTEM_PROMPT,
    REVIEW_SYSTEM_PROMPT,
    build_generation_user_prompt,
    build_material_curation_user_prompt,
    build_review_user_prompt,
)
from dogfood_workbench.config.models import AIConfig
from dogfood_workbench.domain.models import (
    AIGenerationResponse,
    AIMaterialPackResponse,
    AIReviewResponse,
)
from dogfood_workbench.domain.state_machine import WorkbenchError


@dataclass
class CliExecResult:
    returncode: int
    stdout: str
    stderr: str


CliRunner = Callable[[Sequence[str], str | None, Path | None, float], CliExecResult]


def default_cli_runner(
    args: Sequence[str],
    stdin_text: str | None,
    cwd: Path | None,
    timeout: float,
) -> CliExecResult:
    proc = subprocess.run(
        list(args),
        input=stdin_text,
        capture_output=True,
        text=True,
        cwd=str(cwd) if cwd else None,
        timeout=timeout,
        check=False,
    )
    return CliExecResult(returncode=proc.returncode, stdout=proc.stdout, stderr=proc.stderr)


def _make_strict_json_schema(
    model_cls: type[AIGenerationResponse | AIReviewResponse | AIMaterialPackResponse],
) -> dict[str, Any]:
    """Build strict JSON Schema with additionalProperties=false for Codex/AGY schema enforcement."""
    schema = model_cls.model_json_schema()

    def _patch(node: Any) -> None:
        if isinstance(node, dict):
            if node.get("type") == "object":
                node.setdefault("additionalProperties", False)
                props = node.get("properties")
                if isinstance(props, dict):
                    node["required"] = list(props.keys())
            for v in node.values():
                _patch(v)
        elif isinstance(node, list):
            for item in node:
                _patch(item)

    _patch(schema)
    return schema


def unwrap_cli_json_response(raw_text: str, *, expected_keys: tuple[str, ...]) -> dict[str, Any]:
    """Parse JSON returned by local CLIs, unwrapping outer envelopes if present."""
    parsed = extract_json_object(raw_text)
    if any(k in parsed for k in expected_keys):
        return parsed

    for wrapper_key in ("structured_output", "output", "result", "response", "content", "message", "text", "data"):
        inner = parsed.get(wrapper_key)
        if isinstance(inner, dict):
            if any(k in inner for k in expected_keys):
                return inner
            # Nested one level deeper (e.g., data.result)
            for sub_key in ("structured_output", "result", "content", "text"):
                sub = inner.get(sub_key)
                if isinstance(sub, dict) and any(k in sub for k in expected_keys):
                    return sub
                if isinstance(sub, str) and sub.strip():
                    candidate = extract_json_object(sub)
                    if any(k in candidate for k in expected_keys):
                        return candidate
        elif isinstance(inner, str) and inner.strip():
            candidate = extract_json_object(inner)
            if any(k in candidate for k in expected_keys):
                return candidate

    return parsed


def detect_local_cli_binaries(config: AIConfig) -> dict[str, dict[str, Any]]:
    codex_path = shutil.which(config.codex_bin)
    agy_path = shutil.which(config.agy_bin)
    return {
        "codex_cli": {
            "bin": config.codex_bin,
            "available": bool(codex_path),
            "resolved_path": codex_path,
        },
        "agy_cli": {
            "bin": config.agy_bin,
            "available": bool(agy_path),
            "resolved_path": agy_path,
        },
    }


class CodexCliProvider(AIProvider):
    """Calls local `codex exec` non-interactively with strict JSON Schema output."""

    def __init__(
        self,
        config: AIConfig,
        *,
        run_dir: Path,
        runner: CliRunner = default_cli_runner,
    ) -> None:
        self.config = config
        self.run_dir = run_dir
        self.runner = runner

    def _invoke(
        self,
        *,
        prompt: str,
        schema_model: type[AIGenerationResponse | AIReviewResponse | AIMaterialPackResponse],
        expected_keys: tuple[str, ...],
        label: str,
    ) -> dict[str, Any]:
        binary = shutil.which(self.config.codex_bin) or self.config.codex_bin
        if not shutil.which(self.config.codex_bin) and not Path(binary).exists() and self.runner is default_cli_runner:
            raise WorkbenchError(
                f"未找到本地 Codex CLI（{self.config.codex_bin}），请确认已安装或在「设置与体检」中配置正确路径。",
                error_code="CODEX_CLI_NOT_FOUND",
                status_code=503,
            )

        with tempfile.TemporaryDirectory(prefix="dogfood-codex-") as tmp:
            tmp_dir = Path(tmp)
            schema_file = tmp_dir / "schema.json"
            out_file = tmp_dir / "last_message.json"
            schema_file.write_text(
                json.dumps(_make_strict_json_schema(schema_model), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

            cmd: list[str] = [
                binary,
                "exec",
                "--skip-git-repo-check",
                "--ephemeral",
                "--color",
                "never",
                "--sandbox",
                self.config.codex_sandbox,
                "-C",
                str(self.run_dir),
                "--output-schema",
                str(schema_file),
                "-o",
                str(out_file),
            ]
            if self.config.codex_model.strip():
                cmd.extend(["-m", self.config.codex_model.strip()])
            if self.config.codex_profile.strip():
                cmd.extend(["-p", self.config.codex_profile.strip()])
            cmd.append("-")  # Read prompt via stdin

            try:
                res = self.runner(cmd, prompt, self.run_dir, self.config.cli_timeout_seconds)
            except subprocess.TimeoutExpired as exc:
                raise WorkbenchError(
                    f"Codex CLI ({label}) 执行超时（>{self.config.cli_timeout_seconds}s）。",
                    error_code="CODEX_CLI_TIMEOUT",
                    status_code=504,
                ) from exc
            except FileNotFoundError as exc:
                raise WorkbenchError(
                    f"无法执行本地 Codex CLI：{binary}",
                    error_code="CODEX_CLI_NOT_FOUND",
                    status_code=503,
                ) from exc

            raw_message = out_file.read_text(encoding="utf-8").strip() if out_file.exists() else ""
            if res.returncode != 0 and not raw_message:
                err_preview = (res.stderr or res.stdout)[:500]
                raise WorkbenchError(
                    f"Codex CLI ({label}) 执行失败 (rc={res.returncode}): {err_preview}",
                    error_code="CODEX_CLI_FAILED",
                    status_code=502,
                )
            text_to_parse = raw_message or res.stdout.strip()
            if not text_to_parse:
                raise WorkbenchError(
                    f"Codex CLI ({label}) 未返回有效输出。",
                    error_code="CODEX_CLI_EMPTY",
                    status_code=502,
                )
            unwrapped = unwrap_cli_json_response(text_to_parse, expected_keys=expected_keys)
            if res.returncode != 0 and not any(k in unwrapped for k in expected_keys):
                err_preview = (res.stderr or res.stdout)[:500]
                raise WorkbenchError(
                    f"Codex CLI ({label}) 执行失败 (rc={res.returncode}): {err_preview}",
                    error_code="CODEX_CLI_FAILED",
                    status_code=502,
                )
            return unwrapped

    def generate_question(self, context: dict[str, Any]) -> dict[str, Any]:
        prompt = f"{GENERATION_SYSTEM_PROMPT}\n\n{build_generation_user_prompt(context)}"
        return self._invoke(
            prompt=prompt,
            schema_model=AIGenerationResponse,
            expected_keys=("question", "checklist"),
            label="generate_question",
        )

    def review_run(self, context: dict[str, Any]) -> dict[str, Any]:
        prompt = f"{REVIEW_SYSTEM_PROMPT}\n\n{build_review_user_prompt(context)}"
        return self._invoke(
            prompt=prompt,
            schema_model=AIReviewResponse,
            expected_keys=("overall_result", "checklist_results"),
            label="review_run",
        )

    def curate_materials(self, context: dict[str, Any]) -> dict[str, Any]:
        prompt = f"{MATERIAL_CURATION_SYSTEM_PROMPT}\n\n{build_material_curation_user_prompt(context)}"
        return self._invoke(
            prompt=prompt,
            schema_model=AIMaterialPackResponse,
            expected_keys=("title", "files"),
            label="curate_materials",
        )


class AgyCliProvider(AIProvider):
    """Calls local Antigravity (`agy --print`) non-interactively with strict JSON Schema output."""

    def __init__(
        self,
        config: AIConfig,
        *,
        run_dir: Path,
        runner: CliRunner = default_cli_runner,
    ) -> None:
        self.config = config
        self.run_dir = run_dir
        self.runner = runner

    def _invoke(
        self,
        *,
        prompt: str,
        schema_model: type[AIGenerationResponse | AIReviewResponse | AIMaterialPackResponse],
        expected_keys: tuple[str, ...],
        label: str,
    ) -> dict[str, Any]:
        binary = shutil.which(self.config.agy_bin) or self.config.agy_bin
        if not shutil.which(self.config.agy_bin) and not Path(binary).exists() and self.runner is default_cli_runner:
            raise WorkbenchError(
                f"未找到本地 AGY CLI（{self.config.agy_bin}），请确认已安装或在「设置与体检」中配置正确路径。",
                error_code="AGY_CLI_NOT_FOUND",
                status_code=503,
            )

        with tempfile.TemporaryDirectory(prefix="dogfood-agy-") as tmp:
            tmp_dir = Path(tmp)
            schema_file = tmp_dir / "schema.json"
            schema_file.write_text(
                json.dumps(_make_strict_json_schema(schema_model), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

            cmd: list[str] = [
                binary,
                "--output-format",
                "json",
                "--json-schema",
                str(schema_file),
                "--disable-slash-commands",
                "--add-dir",
                str(self.run_dir),
            ]
            if self.config.agy_model.strip():
                cmd.extend(["--model", self.config.agy_model.strip()])
            if self.config.agy_effort.strip():
                cmd.extend(["--effort", self.config.agy_effort.strip()])
            if self.config.agy_sandbox:
                cmd.append("--sandbox")
            if self.config.cli_timeout_seconds > 0:
                cmd.extend(["--print-timeout", f"{int(self.config.cli_timeout_seconds)}s"])

            # Attach prompt directly to --print=<prompt> so agy never consumes another flag as the prompt
            # and prompts starting with '-' are never misinterpreted as CLI options.
            cmd.append(f"--print={prompt}")

            retry_delays = (2.0, 5.0) if self.runner is default_cli_runner else (0.0, 0.0)
            max_attempts = 1 + len(retry_delays)
            res: CliExecResult | None = None
            for attempt in range(max_attempts):
                try:
                    res = self.runner(cmd, None, self.run_dir, self.config.cli_timeout_seconds + 15.0)
                except subprocess.TimeoutExpired as exc:
                    raise WorkbenchError(
                        f"AGY CLI ({label}) 执行超时（>{self.config.cli_timeout_seconds}s）。",
                        error_code="AGY_CLI_TIMEOUT",
                        status_code=504,
                    ) from exc
                except FileNotFoundError as exc:
                    raise WorkbenchError(
                        f"无法执行本地 AGY CLI：{binary}",
                        error_code="AGY_CLI_NOT_FOUND",
                        status_code=503,
                    ) from exc

                combined_err = f"{res.stderr}\n{res.stdout}"
                if (
                    res.returncode != 0
                    and attempt < len(retry_delays)
                    and _is_transient_cli_error(combined_err)
                ):
                    delay = retry_delays[attempt]
                    if delay > 0:
                        time.sleep(delay)
                    continue
                break

            assert res is not None

            raw_out = res.stdout.strip()
            if not raw_out:
                if res.returncode != 0:
                    err_preview = res.stderr.strip()[:500]
                    raise WorkbenchError(
                        f"AGY CLI ({label}) 执行失败 (rc={res.returncode}): {err_preview}",
                        error_code="AGY_CLI_FAILED",
                        status_code=502,
                    )
                raise WorkbenchError(
                    f"AGY CLI ({label}) 未返回有效输出。",
                    error_code="AGY_CLI_EMPTY",
                    status_code=502,
                )

            try:
                outer = extract_json_object(raw_out)
            except Exception as exc:
                err_preview = (res.stderr.strip() or raw_out)[:500]
                raise WorkbenchError(
                    f"AGY CLI ({label}) 输出不是有效 JSON (rc={res.returncode}): {err_preview}",
                    error_code="AGY_CLI_FAILED",
                    status_code=502,
                ) from exc

            outer_status = str(outer.get("status", "")).upper()
            outer_error = str(outer.get("error", "") or "").strip()
            finished_reason = str(outer.get("finished_reason", "") or "").lower()
            if outer_status == "ERROR" or finished_reason == "error" or outer_error:
                hint = ""
                if "invalid model selection" in outer_error or "--effort is not supported" in outer_error:
                    hint = (
                        "（提示：请在「设置与体检」中使用 `agy models` 中的标准模型 ID，"
                        "例如 `gemini-4-hydrogen-medium` / `gemini-4-neon-high`，"
                        "并将「推理深度」留空为默认）"
                    )
                raise WorkbenchError(
                    f"AGY CLI ({label}) 执行失败 (rc={res.returncode}): "
                    f"{outer_error or res.stderr.strip()[:400] or 'unknown error'}{hint}",
                    error_code="AGY_CLI_FAILED",
                    status_code=502,
                )

            unwrapped = unwrap_cli_json_response(raw_out, expected_keys=expected_keys)
            if not any(k in unwrapped for k in expected_keys):
                err_preview = (res.stderr.strip() or raw_out)[:500]
                raise WorkbenchError(
                    f"AGY CLI ({label}) 未返回预期结构化字段 {expected_keys} (rc={res.returncode}): {err_preview}",
                    error_code="AGY_CLI_FAILED",
                    status_code=502,
                )
            return unwrapped

    def generate_question(self, context: dict[str, Any]) -> dict[str, Any]:
        prompt = f"{GENERATION_SYSTEM_PROMPT}\n\n{build_generation_user_prompt(context)}"
        return self._invoke(
            prompt=prompt,
            schema_model=AIGenerationResponse,
            expected_keys=("question", "checklist"),
            label="generate_question",
        )

    def review_run(self, context: dict[str, Any]) -> dict[str, Any]:
        prompt = f"{REVIEW_SYSTEM_PROMPT}\n\n{build_review_user_prompt(context)}"
        return self._invoke(
            prompt=prompt,
            schema_model=AIReviewResponse,
            expected_keys=("overall_result", "checklist_results"),
            label="review_run",
        )

    def curate_materials(self, context: dict[str, Any]) -> dict[str, Any]:
        prompt = f"{MATERIAL_CURATION_SYSTEM_PROMPT}\n\n{build_material_curation_user_prompt(context)}"
        return self._invoke(
            prompt=prompt,
            schema_model=AIMaterialPackResponse,
            expected_keys=("title", "files"),
            label="curate_materials",
        )
