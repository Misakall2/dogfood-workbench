"""Abstract interfaces and shared models for Feishu (Lark) Base and Sheet adapters."""

from __future__ import annotations

import json
import os
import re
import subprocess
from abc import ABC, abstractmethod
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from dogfood_workbench.domain.models import utc_now_iso
from dogfood_workbench.domain.state_machine import WorkbenchError

LARK_CLI_ENV = {
    "LARKSUITE_CLI_NO_UPDATE_NOTIFIER": "1",
    "LARKSUITE_CLI_NO_SKILLS_NOTIFIER": "1",
}


class FeishuFieldMeta(BaseModel):
    id: str = ""
    name: str
    type: str = "text"
    multiple: bool = False
    options: list[str] = Field(default_factory=list)


class FeishuRecord(BaseModel):
    record_id: str
    fields: dict[str, Any] = Field(default_factory=dict)
    raw: dict[str, Any] = Field(default_factory=dict)


class FeishuAttachmentReceipt(BaseModel):
    field_name: str
    filename: str
    file_token: str = ""
    size_bytes: int = 0
    sha256: str = ""
    skipped_existing: bool = False


class FeishuDiffItem(BaseModel):
    field: str
    expected: Any = None
    actual: Any = None
    reason: str = ""


class FeishuVerifyResult(BaseModel):
    verified: bool
    record_id: str
    checked_at: str = Field(default_factory=utc_now_iso)
    field_diffs: list[FeishuDiffItem] = Field(default_factory=list)
    attachment_diffs: list[FeishuDiffItem] = Field(default_factory=list)
    readback_fields: dict[str, Any] = Field(default_factory=dict)
    downloaded_hashes: dict[str, str] = Field(default_factory=dict)


@dataclass
class CommandResult:
    returncode: int
    stdout: str
    stderr: str


CommandRunner = Callable[[Sequence[str], str | None, Path | None], CommandResult]


def default_command_runner(
    args: Sequence[str],
    stdin_text: str | None = None,
    cwd: Path | None = None,
) -> CommandResult:
    env = dict(os.environ, **LARK_CLI_ENV)
    proc = subprocess.run(
        list(args),
        input=stdin_text,
        capture_output=True,
        text=True,
        cwd=str(cwd) if cwd else None,
        env=env,
        check=False,
    )
    return CommandResult(returncode=proc.returncode, stdout=proc.stdout, stderr=proc.stderr)


def run_lark_cli_json(
    args: Sequence[str],
    *,
    runner: CommandRunner = default_command_runner,
    profile: str = "",
    stdin_text: str | None = None,
    cwd: Path | None = None,
    action_label: str = "lark-cli",
) -> dict[str, Any]:
    cmd: list[str] = ["lark-cli"]
    if profile:
        cmd.extend(["--profile", profile])
    cmd.extend(args)

    try:
        res = runner(cmd, stdin_text, cwd)
    except FileNotFoundError as exc:
        raise WorkbenchError(
            "未检测到 `lark-cli` 可执行文件，请先安装并登录 lark-cli 用户态。",
            error_code="LARK_CLI_NOT_FOUND",
            status_code=503,
        ) from exc

    raw_out = res.stdout.strip() or res.stderr.strip()
    if not raw_out:
        raise WorkbenchError(
            f"{action_label} 无输出 (rc={res.returncode})",
            error_code="LARK_CLI_EMPTY_OUTPUT",
            status_code=502,
        )

    # lark-cli may prefix progress lines before the JSON envelope; locate first '{'
    json_candidate = raw_out
    if not json_candidate.startswith("{"):
        brace_idx = json_candidate.find("{")
        if brace_idx != -1:
            json_candidate = json_candidate[brace_idx:]

    try:
        envelope = json.loads(json_candidate)
    except json.JSONDecodeError as exc:
        if res.returncode != 0:
            raise WorkbenchError(
                f"{action_label} 执行失败 (rc={res.returncode}): {raw_out[:400]}",
                error_code="LARK_CLI_ERROR",
                status_code=502,
            ) from exc
        return {"ok": True, "_raw": raw_out}

    if isinstance(envelope, dict) and envelope.get("ok") is False:
        err = envelope.get("error", {})
        code = err.get("code") if isinstance(err, dict) else None
        msg = err.get("message") if isinstance(err, dict) else str(err)
        if code == 131006:
            raise WorkbenchError(
                f"{action_label} 飞书权限不足（错误码 131006）：当前 lark-cli 登录账号无权访问该在线文档。"
                "请检查：① 表格所有者是否已授权当前账号；②「设置与体检」中的在线认领表 URL/sheet_id 是否为最新地址；"
                "或直接点击「导入快照」上传本地 CSV/JSON 认领表。",
                error_code="FEISHU_PERMISSION_DENIED",
                status_code=403,
                details={"lark_error": err},
            )
        raise WorkbenchError(
            f"{action_label} 飞书返回错误：{msg or json.dumps(envelope, ensure_ascii=False)[:400]}",
            error_code="FEISHU_API_ERROR",
            status_code=502,
            details={"lark_error": err},
        )
    if res.returncode != 0 and isinstance(envelope, dict) and not envelope.get("ok"):
        raise WorkbenchError(
            f"{action_label} 退出码非零 (rc={res.returncode}): {raw_out[:400]}",
            error_code="LARK_CLI_ERROR",
            status_code=502,
        )
    return envelope


def normalize_whitespace(text: str) -> str:
    return re.sub(r"\s+", "", text.strip())


class FeishuAdapter(ABC):
    """Unified adapter contract for Feishu Base (Bitable) and Wiki Sheets."""

    @abstractmethod
    def check_auth(self) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def list_fields(self) -> dict[str, FeishuFieldMeta]:
        raise NotImplementedError

    @abstractmethod
    def find_by_log_id(self, log_id: str) -> FeishuRecord | None:
        raise NotImplementedError

    @abstractmethod
    def upsert_record(
        self,
        fields: dict[str, Any],
        *,
        record_id: str | None = None,
        work_dir: Path | None = None,
    ) -> tuple[str, dict[str, Any]]:
        raise NotImplementedError

    @abstractmethod
    def upload_attachments(
        self,
        record_id: str,
        attachments: dict[str, Path],
        *,
        existing_record: FeishuRecord | None = None,
    ) -> list[FeishuAttachmentReceipt]:
        raise NotImplementedError

    @abstractmethod
    def get_record(self, record_id: str) -> FeishuRecord:
        raise NotImplementedError

    @abstractmethod
    def verify_record(
        self,
        record_id: str,
        *,
        expected_fields: dict[str, Any],
        expected_attachments: dict[str, Path],
        empty_fields: Sequence[str] = (),
        verify_download: bool = False,
        download_dir: Path | None = None,
    ) -> FeishuVerifyResult:
        raise NotImplementedError

    @abstractmethod
    def update_aidp_status(
        self,
        record_id: str,
        *,
        task_id: str,
        status_value: str = "平台提交",
        work_dir: Path | None = None,
    ) -> FeishuVerifyResult:
        raise NotImplementedError

    def read_claim_table(self, *, url: str = "", sheet_id: str = "") -> list[dict[str, Any]]:
        raise NotImplementedError("Claim table sync is supported via Wiki Sheet reader")
