"""Catalog loader supporting CSV and JSON snapshots (and future online tables)."""

from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path
from typing import Any

from dogfood_workbench.storage.atomic_fs import to_posix_rel

ROW_PREFIX_RE = re.compile(r"(?m)^\[row=\d+\]\s*")


def _decode_text(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def load_claims_from_csv(csv_path: Path, workspace_root: Path) -> list[dict[str, Any]]:
    """Parse claim table CSV snapshot cleanly (preserves multiline quoted cells & strips [row=N] prefixes)."""
    if not csv_path.exists():
        return []
    text = _decode_text(csv_path.read_bytes())
    cleaned = ROW_PREFIX_RE.sub("", text)
    reader = csv.DictReader(io.StringIO(cleaned, newline=""))
    claims: list[dict[str, Any]] = []
    source_ref = (
        to_posix_rel(csv_path, workspace_root)
        if csv_path.resolve().is_relative_to(workspace_root.resolve())
        else str(csv_path)
    )
    for row in reader:
        if not row:
            continue
        ref_id = (
            row.get("reference_id")
            or row.get("题目ID")
            or row.get("参考题面ID")
            or row.get("参考题目ID")
            or ""
        ).strip()
        if not ref_id:
            continue
        claims.append(
            {
                "reference_id": ref_id,
                "domain": (row.get("domain") or row.get("领域") or "").strip(),
                "subdomain": (row.get("subdomain") or row.get("子领域") or "").strip(),
                "software": (row.get("software") or row.get("软件") or "").strip(),
                "title": (row.get("title") or row.get("参考标题") or "").strip(),
                "summary": (row.get("summary") or row.get("参考题目") or "").strip()[:1200],
                "priority": (row.get("priority") or row.get("优先级") or "").strip(),
                "claim_status": (row.get("claim_status") or row.get("认领状态") or "").strip(),
                "claimants": (row.get("claimants") or row.get("数据认领人") or "").strip(),
                "source_type": "csv_snapshot",
                "source_ref": source_ref,
            }
        )
    return claims


def load_claims_from_json(json_path: Path, workspace_root: Path) -> list[dict[str, Any]]:
    if not json_path.exists():
        return []
    raw = json.loads(_decode_text(json_path.read_bytes()))
    rows = raw if isinstance(raw, list) else raw.get("records", raw.get("claims", []))
    source_ref = (
        to_posix_rel(json_path, workspace_root)
        if json_path.resolve().is_relative_to(workspace_root.resolve())
        else str(json_path)
    )
    claims: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        ref_id = str(
            row.get("reference_id")
            or row.get("题目ID")
            or row.get("参考题面ID")
            or row.get("id")
            or ""
        ).strip()
        if not ref_id:
            continue
        claims.append(
            {
                "reference_id": ref_id,
                "domain": str(row.get("domain") or row.get("领域") or "").strip(),
                "subdomain": str(row.get("subdomain") or row.get("子领域") or "").strip(),
                "software": str(row.get("software") or row.get("软件") or "").strip(),
                "title": str(row.get("title") or row.get("参考标题") or "").strip(),
                "summary": str(row.get("summary") or row.get("参考题目") or row.get("prompt") or "").strip()[:1200],
                "priority": str(row.get("priority") or row.get("优先级") or "").strip(),
                "claim_status": str(row.get("claim_status") or row.get("认领状态") or "").strip(),
                "claimants": str(row.get("claimants") or row.get("数据认领人") or "").strip(),
                "source_type": "json_snapshot",
                "source_ref": source_ref,
            }
        )
    return claims
