"""Feishu Wiki / Spreadsheet adapter backed by `lark-cli sheets` user identity."""

from __future__ import annotations

import csv
import io
import json
import re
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
from dogfood_workbench.storage.atomic_fs import sha256_file

DEFAULT_SHEET_COLUMNS = [
    "领域",
    "子领域",
    "参考题面ID",
    "参考变动",
    "题目",
    "checkList",
    "附件",
    "产物",
    "分享链接",
    "日志ID",
    "执行结果",
    "点踩/点赞",
    "人工质检截图",
    "反馈意见",
    "原ID",
    "状态",
    "题目ID",
]


def _col_letter(index_1based: int) -> str:
    s = ""
    n = index_1based
    while n > 0:
        n, rem = divmod(n - 1, 26)
        s = chr(65 + rem) + s
    return s


def parse_annotated_csv(raw: str) -> list[tuple[int, list[str]]]:
    """Parse `lark-cli sheets +csv-get` output with `[row=N] ...` prefixes."""
    parts = re.split(r"(?:^|\n)\[row=(\d+)\]\s+", raw)
    rows: list[tuple[int, list[str]]] = []
    for i in range(1, len(parts), 2):
        row_num = int(parts[i])
        body = parts[i + 1]
        try:
            rec = next(csv.reader(io.StringIO(body)))
        except StopIteration:
            continue
        rows.append((row_num, rec))
    return rows


class LarkCliSheetAdapter(FeishuAdapter):
    """Wiki Sheet / Spreadsheet adapter using `lark-cli sheets` user identity."""

    def __init__(
        self,
        config: FeishuConfig,
        *,
        runner: CommandRunner = default_command_runner,
    ) -> None:
        self.config = config
        self.runner = runner
        self._headers_cache: list[str] | None = None

    def _require_sheet_target(self) -> tuple[str, str]:
        if not self.config.sheet_url or not self.config.sheet_id:
            raise WorkbenchError(
                "未配置飞书 Wiki 表格地址：请在 config.toml 的 [feishu] 中设置 sheet_url 与 sheet_id。",
                error_code="FEISHU_TARGET_UNCONFIGURED",
                status_code=400,
            )
        return self.config.sheet_url, self.config.sheet_id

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
            "ready": user_info.get("status") in ("ready", "needs_refresh"),
        }

    def _read_all_rows(self) -> tuple[list[str], list[tuple[int, dict[str, str]]]]:
        url, sheet_id = self._require_sheet_target()
        env = run_lark_cli_json(
            [
                "sheets",
                "+csv-get",
                "--url",
                url,
                "--sheet-id",
                sheet_id,
                "--range",
                "A1:Z500",
                "--as",
                self.config.identity,
                "--format",
                "json",
            ],
            runner=self.runner,
            profile=self.config.profile,
            action_label="sheets +csv-get",
        )
        parsed = parse_annotated_csv(env.get("data", {}).get("annotated_csv", ""))
        if not parsed:
            headers = list(DEFAULT_SHEET_COLUMNS)
            self._headers_cache = headers
            return headers, []
        _, raw_headers = parsed[0]
        headers = [h.strip() for h in raw_headers if h.strip()] or list(DEFAULT_SHEET_COLUMNS)
        self._headers_cache = headers
        records: list[tuple[int, dict[str, str]]] = []
        for row_num, cells in parsed[1:]:
            padded = (cells + [""] * len(headers))[: len(headers)]
            if not any(c.strip() for c in padded):
                continue
            records.append((row_num, dict(zip(headers, padded))))
        return headers, records

    def list_fields(self) -> dict[str, FeishuFieldMeta]:
        headers, _ = self._read_all_rows()
        return {
            h: FeishuFieldMeta(id=_col_letter(idx), name=h, type="text")
            for idx, h in enumerate(headers, start=1)
        }

    def find_by_log_id(self, log_id: str) -> FeishuRecord | None:
        if not log_id.strip():
            return None
        log_col = self.config.field_map.get("log_id", "日志ID")
        _, rows = self._read_all_rows()
        matches = [(rnum, r) for rnum, r in rows if r.get(log_col, "").strip() == log_id.strip()]
        if len(matches) > 1:
            raise WorkbenchError(
                f"Wiki 表格存在多行日志 ID '{log_id}'（行号：{[m[0] for m in matches]}）。",
                error_code="DUPLICATE_FEISHU_LOG_ID",
                status_code=409,
            )
        if not matches:
            return None
        row_num, row_dict = matches[0]
        return FeishuRecord(record_id=f"row:{row_num}", fields=row_dict, raw={"row": row_num})

    def _next_free_row(self) -> int:
        _, rows = self._read_all_rows()
        return (max(rnum for rnum, _ in rows) + 1) if rows else 2

    def upsert_record(
        self,
        fields: dict[str, Any],
        *,
        record_id: str | None = None,
        work_dir: Path | None = None,
    ) -> tuple[str, dict[str, Any]]:
        url, sheet_id = self._require_sheet_target()
        headers, rows = self._read_all_rows()
        if record_id and record_id.startswith("row:"):
            row_num = int(record_id.split(":", 1)[1])
            existing_map = next((r for n, r in rows if n == row_num), {})
        else:
            row_num = self._next_free_row()
            existing_map = {}

        merged = dict(existing_map)
        for k, v in fields.items():
            if k in headers:
                merged[k] = "" if v is None else str(v)

        cells = []
        for h in headers:
            val = merged.get(h, "")
            if "\n" in val:
                cells.append({"rich_text": [{"type": "text", "text": val}]})
            else:
                cells.append({"value": val})
        end_col = _col_letter(len(headers))
        rng = f"A{row_num}:{end_col}{row_num}"
        env = run_lark_cli_json(
            [
                "sheets",
                "+cells-set",
                "--url",
                url,
                "--sheet-id",
                sheet_id,
                "--range",
                rng,
                "--cells",
                "-",
                "--as",
                self.config.identity,
                "--format",
                "json",
            ],
            runner=self.runner,
            profile=self.config.profile,
            stdin_text=json.dumps(cells, ensure_ascii=False),
            action_label=f"sheets +cells-set ({rng})",
        )
        return f"row:{row_num}", {"written_fields": merged, "range": rng, "response": env.get("data", {})}

    def upload_attachments(
        self,
        record_id: str,
        attachments: dict[str, Path],
        *,
        existing_record: FeishuRecord | None = None,
    ) -> list[FeishuAttachmentReceipt]:
        url, sheet_id = self._require_sheet_target()
        headers = self._headers_cache or list(self.list_fields().keys())
        row_num = int(record_id.split(":", 1)[1])
        receipts: list[FeishuAttachmentReceipt] = []

        for field_name, file_path in attachments.items():
            resolved = file_path.resolve()
            if not resolved.exists():
                raise WorkbenchError(f"附件不存在 ({field_name}): {resolved}", error_code="ATTACHMENT_NOT_FOUND")
            if field_name not in headers:
                continue
            col_idx = headers.index(field_name) + 1
            col_let = _col_letter(col_idx)
            rng = f"{col_let}{row_num}:{col_let}{row_num}"

            if resolved.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}:
                env = run_lark_cli_json(
                    [
                        "sheets",
                        "+cells-set-image",
                        "--url",
                        url,
                        "--sheet-id",
                        sheet_id,
                        "--range",
                        rng,
                        "--image",
                        str(resolved),
                        "--as",
                        self.config.identity,
                        "--format",
                        "json",
                    ],
                    runner=self.runner,
                    profile=self.config.profile,
                    action_label=f"sheets +cells-set-image ({rng})",
                )
                token = str(env.get("data", {}).get("image_token", ""))
            else:
                # Wiki Sheet cells cannot hold arbitrary ZIP binary blobs directly; write deterministic filename + sha256 note
                token = ""
                note = f"{resolved.name} (sha256:{sha256_file(resolved)[:12]})"
                run_lark_cli_json(
                    [
                        "sheets",
                        "+cells-set",
                        "--url",
                        url,
                        "--sheet-id",
                        sheet_id,
                        "--range",
                        rng,
                        "--cells",
                        "-",
                        "--as",
                        self.config.identity,
                        "--format",
                        "json",
                    ],
                    runner=self.runner,
                    profile=self.config.profile,
                    stdin_text=json.dumps([{"value": note}], ensure_ascii=False),
                    action_label=f"sheets +cells-set ({rng})",
                )
            receipts.append(
                FeishuAttachmentReceipt(
                    field_name=field_name,
                    filename=resolved.name,
                    file_token=token,
                    size_bytes=resolved.stat().st_size,
                    sha256=sha256_file(resolved),
                )
            )
        return receipts

    def get_record(self, record_id: str) -> FeishuRecord:
        url, sheet_id = self._require_sheet_target()
        headers = self._headers_cache or list(self.list_fields().keys())
        row_num = int(record_id.split(":", 1)[1])
        end_col = _col_letter(len(headers))
        rng = f"A{row_num}:{end_col}{row_num}"
        env = run_lark_cli_json(
            [
                "sheets",
                "+cells-get",
                "--url",
                url,
                "--sheet-id",
                sheet_id,
                "--range",
                rng,
                "--include",
                "value",
                "--as",
                self.config.identity,
                "--format",
                "json",
            ],
            runner=self.runner,
            profile=self.config.profile,
            action_label=f"sheets +cells-get ({rng})",
        )
        ranges = env.get("data", {}).get("ranges", [])
        cells = ranges[0]["cells"][0] if ranges else []
        fields = {
            name: (cell.get("value", "") if isinstance(cell, dict) else "")
            for name, cell in zip(headers, cells)
        }
        return FeishuRecord(record_id=record_id, fields=fields, raw=env.get("data", {}))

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
        live = self.get_record(record_id)
        headers = self._headers_cache or list(live.fields.keys())
        field_diffs: list[FeishuDiffItem] = []

        for col, exp in expected_fields.items():
            if col not in headers or exp in (None, ""):
                continue
            exp_s = str(exp)
            act_s = str(live.fields.get(col, ""))
            if exp_s.strip() != act_s.strip() and normalize_whitespace(exp_s) != normalize_whitespace(act_s):
                field_diffs.append(
                    FeishuDiffItem(field=col, expected=exp_s[:120], actual=act_s[:120], reason="回读不一致")
                )

        return FeishuVerifyResult(
            verified=(len(field_diffs) == 0),
            record_id=record_id,
            field_diffs=field_diffs,
            readback_fields=live.fields,
        )

    def update_aidp_status(
        self,
        record_id: str,
        *,
        task_id: str,
        status_value: str = "平台提交",
        work_dir: Path | None = None,
    ) -> FeishuVerifyResult:
        task_col = self.config.field_map.get("task_id", "题目ID")
        status_col = self.config.field_map.get("status", "状态")
        self.upsert_record({task_col: task_id, status_col: status_value}, record_id=record_id)
        return self.verify_record(
            record_id,
            expected_fields={task_col: task_id, status_col: status_value},
            expected_attachments={},
        )

    def read_claim_table(self, *, url: str = "", sheet_id: str = "") -> list[dict[str, Any]]:
        target_url = url or self.config.claim_sheet_url or self.config.sheet_url
        target_sheet = sheet_id or self.config.claim_sheet_id
        if not target_url or not target_sheet:
            raise WorkbenchError(
                "未配置认领表 Wiki URL 或 sheet_id（[feishu.claim_sheet_url] / [feishu.claim_sheet_id]）。",
                error_code="CLAIM_SHEET_UNCONFIGURED",
                status_code=400,
            )
        env = run_lark_cli_json(
            [
                "sheets",
                "+csv-get",
                "--url",
                target_url,
                "--sheet-id",
                target_sheet,
                "--range",
                "A1:F500",
                "--as",
                self.config.identity,
                "--format",
                "json",
            ],
            runner=self.runner,
            profile=self.config.profile,
            action_label="sheets +csv-get (claim table)",
        )
        parsed = parse_annotated_csv(env.get("data", {}).get("annotated_csv", ""))
        if not parsed:
            return []
        _, headers = parsed[0]
        header_names = [h.strip() for h in headers]
        claims: list[dict[str, Any]] = []
        for _, cells in parsed[1:]:
            padded = (cells + [""] * len(header_names))[: len(header_names)]
            row = dict(zip(header_names, padded))
            ref_id = (row.get("题目ID") or row.get("reference_id") or row.get("参考题面ID") or "").strip()
            if not ref_id:
                continue
            claims.append(
                {
                    "reference_id": ref_id,
                    "domain": (row.get("领域") or row.get("domain") or "").strip(),
                    "subdomain": (row.get("子领域") or row.get("subdomain") or "").strip(),
                    "software": (row.get("软件") or row.get("software") or "").strip(),
                    "title": (row.get("参考标题") or row.get("title") or "").strip(),
                    "summary": (row.get("参考题目") or row.get("summary") or "").strip()[:1200],
                    "source_type": "online",
                    "source_ref": f"{target_url}#{target_sheet}",
                }
            )
        return claims
