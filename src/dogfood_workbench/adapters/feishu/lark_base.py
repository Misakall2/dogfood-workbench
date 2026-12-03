"""Feishu Base (Bitable) adapter backed by `lark-cli base` user identity."""

from __future__ import annotations

import json
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from dogfood_workbench.adapters.feishu.base import (
    CommandRunner,
    FeishuAdapter,
    FeishuAttachmentReceipt,
    FeishuDiffItem,
    FeishuFieldMeta,
    FeishuRecord,
    FeishuVerifyResult,
    default_command_runner,
    normalize_whitespace,
    run_lark_cli_json,
)
from dogfood_workbench.config.models import FeishuConfig
from dogfood_workbench.domain.state_machine import WorkbenchError
from dogfood_workbench.storage.atomic_fs import atomic_write_json, sha256_file

STATUS_FALLBACK_ALIASES: dict[str, list[str]] = {
    "已上传待质检": ["已上传待质检", "待质检"],
    "待质检": ["待质检", "已上传待质检"],
}


def unpack_base_rows(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Unpack lark-cli base tabular response {fields, record_id_list, data} into record map."""
    fields = data.get("fields") or []
    rec_ids = data.get("record_id_list") or []
    rows = data.get("data") or []
    result: dict[str, dict[str, Any]] = {}
    for rid, row in zip(rec_ids, rows):
        result[str(rid)] = dict(zip(fields, row))
    return result


class LarkCliBaseAdapter(FeishuAdapter):
    """Real Feishu Base (多维表格) adapter using user-identity `lark-cli base`."""

    def __init__(
        self,
        config: FeishuConfig,
        *,
        runner: CommandRunner = default_command_runner,
    ) -> None:
        self.config = config
        self.runner = runner
        self._resolved_base_token: str | None = config.app_token or None
        self._resolved_table_id: str | None = config.table_id or None
        self._schema_cache: dict[str, FeishuFieldMeta] | None = None

    def _resolve_coordinates(self) -> tuple[str, str]:
        if self._resolved_base_token and self._resolved_table_id:
            return self._resolved_base_token, self._resolved_table_id
        if self.config.base_url:
            env = run_lark_cli_json(
                [
                    "base",
                    "+url-resolve",
                    "--url",
                    self.config.base_url,
                    "--as",
                    self.config.identity,
                    "--format",
                    "json",
                ],
                runner=self.runner,
                profile=self.config.profile,
                action_label="base +url-resolve",
            )
            data = env.get("data", {})
            self._resolved_base_token = data.get("base_token") or self._resolved_base_token
            self._resolved_table_id = (
                data.get("table_id") or data.get("block_id") or self._resolved_table_id
            )
        if not self._resolved_base_token or not self._resolved_table_id:
            raise WorkbenchError(
                "未配置飞书多维表格坐标：请在 config.toml 的 [feishu] 中设置 app_token + table_id 或 base_url。",
                error_code="FEISHU_TARGET_UNCONFIGURED",
                status_code=400,
            )
        return self._resolved_base_token, self._resolved_table_id

    def _base_flags(self) -> list[str]:
        base_token, table_id = self._resolve_coordinates()
        return [
            "--base-token",
            base_token,
            "--table-id",
            table_id,
            "--as",
            self.config.identity,
            "--format",
            "json",
        ]

    def check_auth(self) -> dict[str, Any]:
        env = run_lark_cli_json(
            ["auth", "status"],
            runner=self.runner,
            profile=self.config.profile,
            action_label="auth status",
        )
        identities = env.get("identities", {})
        user_info = identities.get("user", {}) if isinstance(identities, dict) else {}
        return {
            "brand": env.get("brand", "feishu"),
            "identity": self.config.identity,
            "user_status": user_info.get("status", "unknown"),
            "open_id": user_info.get("openId"),
            "user_name": user_info.get("userName"),
            "expires_at": user_info.get("expiresAt"),
            "refresh_expires_at": user_info.get("refreshExpiresAt"),
            "ready": user_info.get("status") in ("ready", "needs_refresh"),
        }

    def list_fields(self) -> dict[str, FeishuFieldMeta]:
        if self._schema_cache is not None:
            return self._schema_cache
        env = run_lark_cli_json(
            ["base", "+field-list", *self._base_flags()],
            runner=self.runner,
            profile=self.config.profile,
            action_label="base +field-list",
        )
        raw_fields = env.get("data", {}).get("fields", [])
        schema: dict[str, FeishuFieldMeta] = {}
        for item in raw_fields:
            opts = [
                opt["name"]
                for opt in (item.get("options") or [])
                if isinstance(opt, dict) and "name" in opt
            ]
            meta = FeishuFieldMeta(
                id=str(item.get("id", "")),
                name=str(item.get("name", "")),
                type=str(item.get("type", "text")),
                multiple=bool(item.get("multiple", False)),
                options=opts,
            )
            if meta.name:
                schema[meta.name] = meta
        self._schema_cache = schema
        return schema

    def find_by_log_id(self, log_id: str) -> FeishuRecord | None:
        if not log_id.strip():
            return None
        log_col = self.config.field_map.get("log_id", "日志ID")
        flt = json.dumps(
            {"logic": "and", "conditions": [[log_col, "==", log_id.strip()]]},
            ensure_ascii=False,
        )
        env = run_lark_cli_json(
            ["base", "+record-list", *self._base_flags(), "--filter-json", flt],
            runner=self.runner,
            profile=self.config.profile,
            action_label="base +record-list (log_id dedup)",
        )
        data = env.get("data", {})
        rows = unpack_base_rows(data)
        if len(rows) > 1 or data.get("has_more"):
            raise WorkbenchError(
                f"飞书作业表中存在多条日志 ID 为 '{log_id}' 的重复记录 ({list(rows.keys())})，按规则同一日志 ID 只能对应一条记录。",
                error_code="DUPLICATE_FEISHU_LOG_ID",
                status_code=409,
                details={"log_id": log_id, "record_ids": list(rows.keys())},
            )
        if not rows:
            return None
        rid, fields = next(iter(rows.items()))
        return FeishuRecord(record_id=rid, fields=fields, raw=data)

    def _sanitize_writable_fields(
        self, fields: dict[str, Any], schema: dict[str, FeishuFieldMeta]
    ) -> dict[str, Any]:
        """Filter and validate field values against the live Base table schema."""
        writable: dict[str, Any] = {}
        for col, val in fields.items():
            meta = schema.get(col)
            if meta is None:
                # Unknown column in target Base: skip gracefully if empty, else error
                if val not in ("", None, []):
                    raise WorkbenchError(
                        f"飞书目标表不存在字段「{col}」，请检查 config.toml 中的 [feishu.field_map] 或表格列名。",
                        error_code="FEISHU_FIELD_NOT_FOUND",
                        status_code=400,
                        details={"missing_field": col, "available_fields": sorted(schema.keys())},
                    )
                continue

            # Attachment, formula, lookup, user fields are never written in normal text upsert
            if meta.type in ("attachment", "formula", "lookup", "created_time", "modified_time"):
                continue

            if meta.type == "user":
                if val in ("", None, []):
                    continue
                if isinstance(val, str):
                    writable[col] = [{"id": val.strip()}]
                elif isinstance(val, list):
                    users: list[dict[str, str]] = []
                    for u in val:
                        if isinstance(u, dict) and u.get("id"):
                            users.append({"id": str(u["id"])})
                        elif isinstance(u, str) and u.strip():
                            users.append({"id": u.strip()})
                    if users:
                        writable[col] = users
            elif meta.type == "select":
                if val in ("", None, []):
                    continue
                chosen = str(val)
                if meta.options and chosen not in meta.options:
                    # Try known safe alias (e.g. 已上传待质检 -> 待质检)
                    aliases = STATUS_FALLBACK_ALIASES.get(chosen, [])
                    matched = next((a for a in aliases if a in meta.options), None)
                    if matched is not None:
                        chosen = matched
                    elif chosen == "待核实":
                        # Pending result is omitted when the select column only allows 成功/失败
                        continue
                    else:
                        raise WorkbenchError(
                            f"字段「{col}」的值 '{chosen}' 不在飞书单选选项 {meta.options} 中。",
                            error_code="FEISHU_INVALID_SELECT_OPTION",
                            status_code=400,
                        )
                writable[col] = [chosen] if meta.multiple else chosen
            else:
                if val is None or val == "":
                    # Omit empty optional text fields like round-1 原ID so cell stays clean
                    continue
                writable[col] = str(val)
        return writable

    def upsert_record(
        self,
        fields: dict[str, Any],
        *,
        record_id: str | None = None,
        work_dir: Path | None = None,
    ) -> tuple[str, dict[str, Any]]:
        schema = self.list_fields()
        sanitized = self._sanitize_writable_fields(fields, schema)

        tmp_cleanup: Path | None = None
        if work_dir is not None:
            work_dir.mkdir(parents=True, exist_ok=True)
            payload_file = work_dir / "feishu-upsert-payload.json"
            atomic_write_json(payload_file, sanitized)
        else:
            fd, tmp_name = tempfile.mkstemp(prefix="feishu-upsert-", suffix=".json")
            import os

            os.close(fd)
            payload_file = Path(tmp_name)
            atomic_write_json(payload_file, sanitized)
            tmp_cleanup = payload_file

        try:
            args = ["base", "+record-upsert", *self._base_flags(), "--json", f"@./{payload_file.name}"]
            if record_id:
                args.extend(["--record-id", record_id])
            env = run_lark_cli_json(
                args,
                runner=self.runner,
                profile=self.config.profile,
                cwd=payload_file.parent,
                action_label="base +record-upsert",
            )
        finally:
            if tmp_cleanup and tmp_cleanup.exists():
                tmp_cleanup.unlink(missing_ok=True)

        data = env.get("data", {})
        if data.get("ignored_fields"):
            raise WorkbenchError(
                f"飞书写入忽略了部分字段：{data['ignored_fields']}",
                error_code="FEISHU_IGNORED_FIELDS",
                status_code=502,
                details={"ignored_fields": data["ignored_fields"]},
            )

        rec_id = record_id
        if not rec_id:
            rec_obj = data.get("record", {})
            id_list = rec_obj.get("record_id_list") if isinstance(rec_obj, dict) else None
            if id_list:
                rec_id = str(id_list[0])
            elif data.get("record_id"):
                rec_id = str(data["record_id"])
            else:
                log_col = self.config.field_map.get("log_id", "日志ID")
                log_val = sanitized.get(log_col, "")
                found = self.find_by_log_id(str(log_val)) if log_val else None
                if found:
                    rec_id = found.record_id
        if not rec_id:
            raise WorkbenchError(
                "飞书创建记录成功但未能解析返回的 record_id。",
                error_code="FEISHU_RECORD_ID_MISSING",
                status_code=502,
            )
        return rec_id, {"written_fields": sanitized, "response": data}

    def upload_attachments(
        self,
        record_id: str,
        attachments: dict[str, Path],
        *,
        existing_record: FeishuRecord | None = None,
    ) -> list[FeishuAttachmentReceipt]:
        schema = self.list_fields()
        current = existing_record or self.get_record(record_id)
        receipts: list[FeishuAttachmentReceipt] = []

        for field_name, file_path in attachments.items():
            resolved = file_path.resolve()
            if not resolved.exists():
                raise WorkbenchError(
                    f"待上传附件不存在 ({field_name}): {resolved}",
                    error_code="ATTACHMENT_NOT_FOUND",
                    status_code=400,
                )
            if field_name not in schema:
                raise WorkbenchError(
                    f"飞书目标表不存在附件字段「{field_name}」。",
                    error_code="FEISHU_FIELD_NOT_FOUND",
                    status_code=400,
                )

            local_size = resolved.stat().st_size
            local_sha = sha256_file(resolved)
            existing_items = current.fields.get(field_name) or []

            if existing_items:
                if (
                    len(existing_items) == 1
                    and existing_items[0].get("name") == resolved.name
                    and int(existing_items[0].get("size", -1)) == local_size
                ):
                    receipts.append(
                        FeishuAttachmentReceipt(
                            field_name=field_name,
                            filename=resolved.name,
                            file_token=str(existing_items[0].get("file_token", "")),
                            size_bytes=local_size,
                            sha256=local_sha,
                            skipped_existing=True,
                        )
                    )
                    continue
                raise WorkbenchError(
                    f"记录 {record_id} 的附件列「{field_name}」已存在不同文件，拒绝重复追加以防覆盖已确认证据。",
                    error_code="FEISHU_ATTACHMENT_CONFLICT",
                    status_code=409,
                    details={"existing": existing_items, "expected": resolved.name},
                )

            env = run_lark_cli_json(
                [
                    "base",
                    "+record-upload-attachment",
                    *self._base_flags(),
                    "--record-id",
                    record_id,
                    "--field-id",
                    field_name,
                    "--file",
                    f"./{resolved.name}",
                ],
                runner=self.runner,
                profile=self.config.profile,
                cwd=resolved.parent,
                action_label=f"base +record-upload-attachment ({field_name})",
            )
            att_map = env.get("data", {}).get("attachments", {}).get(record_id, {})
            field_id = schema[field_name].id
            uploaded_list = att_map.get(field_id) or att_map.get(field_name) or []
            token = str(uploaded_list[0].get("file_token", "")) if uploaded_list else ""
            receipts.append(
                FeishuAttachmentReceipt(
                    field_name=field_name,
                    filename=resolved.name,
                    file_token=token,
                    size_bytes=local_size,
                    sha256=local_sha,
                    skipped_existing=False,
                )
            )
        return receipts

    def get_record(self, record_id: str) -> FeishuRecord:
        env = run_lark_cli_json(
            ["base", "+record-get", *self._base_flags(), "--record-id", record_id],
            runner=self.runner,
            profile=self.config.profile,
            action_label=f"base +record-get ({record_id})",
        )
        data = env.get("data", {})
        rows = unpack_base_rows(data)
        if record_id not in rows:
            raise WorkbenchError(
                f"回读飞书记录失败：未找到 record_id={record_id}。",
                error_code="FEISHU_RECORD_NOT_FOUND",
                status_code=404,
            )
        return FeishuRecord(record_id=record_id, fields=rows[record_id], raw=data)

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
        schema = self.list_fields()
        sanitized = self._sanitize_writable_fields(expected_fields, schema)
        live = self.get_record(record_id)

        field_diffs: list[FeishuDiffItem] = []
        attachment_diffs: list[FeishuDiffItem] = []
        downloaded_hashes: dict[str, str] = {}

        for col, expected in sanitized.items():
            meta = schema.get(col)
            actual = live.fields.get(col)
            if meta and meta.type == "user":
                exp_ids = {
                    str(u.get("id")) if isinstance(u, dict) else str(u)
                    for u in (expected if isinstance(expected, list) else [expected])
                    if u
                }
                act_ids = {
                    str(u.get("id")) if isinstance(u, dict) else str(u)
                    for u in (actual if isinstance(actual, list) else ([actual] if actual else []))
                    if u
                }
                if exp_ids != act_ids:
                    field_diffs.append(
                        FeishuDiffItem(field=col, expected=sorted(exp_ids), actual=sorted(act_ids), reason="人员字段回读不一致")
                    )
            elif meta and meta.type == "datetime":
                exp_day = str(expected or "")[:10]
                act_day = str(actual or "")[:10]
                if exp_day != act_day:
                    field_diffs.append(
                        FeishuDiffItem(field=col, expected=exp_day, actual=act_day, reason="日期字段回读不一致")
                    )
            elif meta and meta.type == "select":
                exp_list = expected if isinstance(expected, list) else [expected]
                act_list = actual if isinstance(actual, list) else ([actual] if actual else [])
                if act_list != exp_list:
                    field_diffs.append(
                        FeishuDiffItem(field=col, expected=exp_list, actual=act_list, reason="单选值不一致")
                    )
            else:
                exp_str = str(expected or "")
                act_str = str(actual or "")
                if exp_str.strip() != act_str.strip() and normalize_whitespace(exp_str) != normalize_whitespace(act_str):
                    field_diffs.append(
                        FeishuDiffItem(
                            field=col,
                            expected=exp_str[:120],
                            actual=act_str[:120],
                            reason="文本值回读不一致",
                        )
                    )

        for empty_col in empty_fields:
            if empty_col not in sanitized:
                val = live.fields.get(empty_col)
                if val not in (None, "", []):
                    field_diffs.append(
                        FeishuDiffItem(
                            field=empty_col,
                            expected=None,
                            actual=val,
                            reason="预期为空字段但实际非空",
                        )
                    )

        for field_name, local_path in expected_attachments.items():
            resolved = local_path.resolve()
            live_items = live.fields.get(field_name) or []
            if not live_items:
                attachment_diffs.append(
                    FeishuDiffItem(field=field_name, expected=resolved.name, actual=None, reason="缺少附件")
                )
                continue
            matched = next(
                (item for item in live_items if item.get("name") == resolved.name),
                None,
            )
            if matched is None:
                attachment_diffs.append(
                    FeishuDiffItem(
                        field=field_name,
                        expected=resolved.name,
                        actual=[i.get("name") for i in live_items],
                        reason="附件文件名不匹配",
                    )
                )
                continue
            local_size = resolved.stat().st_size
            if int(matched.get("size", -1)) != local_size:
                attachment_diffs.append(
                    FeishuDiffItem(
                        field=field_name,
                        expected=local_size,
                        actual=matched.get("size"),
                        reason="附件大小不一致",
                    )
                )
                continue

            if verify_download and matched.get("file_token"):
                dl_root = download_dir or resolved.parent / "feishu_readback_downloads"
                dl_root.mkdir(parents=True, exist_ok=True)
                dl_target = dl_root / f"{field_name}_{resolved.name}"
                run_lark_cli_json(
                    [
                        "base",
                        "+record-download-attachment",
                        *self._base_flags(),
                        "--record-id",
                        record_id,
                        "--file-token",
                        str(matched["file_token"]),
                        "--output",
                        f"./{dl_target.name}",
                    ],
                    runner=self.runner,
                    profile=self.config.profile,
                    cwd=dl_target.parent,
                    action_label=f"base +record-download-attachment ({field_name})",
                )
                dl_hash = sha256_file(dl_target)
                local_hash = sha256_file(resolved)
                downloaded_hashes[field_name] = dl_hash
                if dl_hash != local_hash:
                    attachment_diffs.append(
                        FeishuDiffItem(
                            field=field_name,
                            expected=local_hash,
                            actual=dl_hash,
                            reason="下载回读附件 SHA-256 不一致",
                        )
                    )

        return FeishuVerifyResult(
            verified=(len(field_diffs) == 0 and len(attachment_diffs) == 0),
            record_id=record_id,
            field_diffs=field_diffs,
            attachment_diffs=attachment_diffs,
            readback_fields=live.fields,
            downloaded_hashes=downloaded_hashes,
        )

    def update_aidp_status(
        self,
        record_id: str,
        *,
        task_id: str,
        status_value: str = "平台提交",
        work_dir: Path | None = None,
    ) -> FeishuVerifyResult:
        """Update ONLY 题目ID and 状态 on an existing Base record, then read back to verify."""
        task_col = self.config.field_map.get("task_id", "题目ID")
        status_col = self.config.field_map.get("status", "状态")
        updates = {task_col: task_id, status_col: status_value}
        self.upsert_record(updates, record_id=record_id, work_dir=work_dir)
        return self.verify_record(
            record_id,
            expected_fields=updates,
            expected_attachments={},
        )
