"""Deterministic automated artifact inspection (PRD §5.6)."""

from __future__ import annotations

import ast
import csv
import json
from pathlib import Path

from dogfood_workbench.domain.enums import AutoCheckStatus
from dogfood_workbench.domain.models import AutoCheckFinding, AutoCheckReport, utc_now_iso
from dogfood_workbench.storage.atomic_fs import list_files_recursive, sha256_file, to_posix_rel

ENTRYPOINT_SUFFIXES = {".py", ".sh", ".mjs", ".js", ".ts"}
ENTRYPOINT_NAMES = {"makefile", "readme.md", "run.py", "solver.py", "replay.py", "main.py"}


def run_automated_checks(run_dir: Path, round_no: int) -> AutoCheckReport:
    """Inspect round output directory for existence, structure, hashes, and reproducible entrypoints."""
    round_dir = run_dir / "rounds" / f"round-{round_no}"
    output_dir = round_dir / "output"
    findings: list[AutoCheckFinding] = []
    warnings: list[str] = []
    file_hashes: dict[str, str] = {}
    entrypoints: list[str] = []

    if not output_dir.exists():
        findings.append(
            AutoCheckFinding(
                check_name="output_dir_exists",
                status=AutoCheckStatus.FAILED,
                target_path=to_posix_rel(output_dir, run_dir),
                detail="输出目录不存在",
            )
        )
        return AutoCheckReport(
            checked_at=utc_now_iso(),
            passed=False,
            output_file_count=0,
            findings=findings,
            warnings=["未找到本轮输出目录"],
        )

    files = list_files_recursive(output_dir)
    if not files:
        findings.append(
            AutoCheckFinding(
                check_name="output_non_empty",
                status=AutoCheckStatus.FAILED,
                target_path=to_posix_rel(output_dir, run_dir),
                detail="输出目录为空",
            )
        )
        return AutoCheckReport(
            checked_at=utc_now_iso(),
            passed=False,
            output_file_count=0,
            findings=findings,
            warnings=["输出目录没有任何产物文件"],
        )

    findings.append(
        AutoCheckFinding(
            check_name="output_non_empty",
            status=AutoCheckStatus.PASS,
            target_path=to_posix_rel(output_dir, run_dir),
            detail=f"共发现 {len(files)} 个产物文件",
        )
    )

    any_failed = False
    for f in files:
        rel = to_posix_rel(f, run_dir)
        fhash = sha256_file(f)
        file_hashes[rel] = fhash
        size = f.stat().st_size

        if size == 0:
            any_failed = True
            findings.append(
                AutoCheckFinding(
                    check_name="file_non_empty",
                    status=AutoCheckStatus.FAILED,
                    target_path=rel,
                    detail="文件大小为 0 字节",
                    sha256=fhash,
                )
            )
            continue

        suffix = f.suffix.lower()
        name_lower = f.name.lower()
        if suffix in ENTRYPOINT_SUFFIXES or name_lower in ENTRYPOINT_NAMES:
            entrypoints.append(rel)

        if suffix == ".json":
            try:
                parsed = json.loads(f.read_text(encoding="utf-8"))
                summary = (
                    f"object({len(parsed)} keys)"
                    if isinstance(parsed, dict)
                    else f"array({len(parsed)} items)"
                    if isinstance(parsed, list)
                    else type(parsed).__name__
                )
                findings.append(
                    AutoCheckFinding(
                        check_name="json_structure",
                        status=AutoCheckStatus.PASS,
                        target_path=rel,
                        detail=f"合法 JSON: {summary}",
                        sha256=fhash,
                    )
                )
            except Exception as exc:
                any_failed = True
                findings.append(
                    AutoCheckFinding(
                        check_name="json_structure",
                        status=AutoCheckStatus.FAILED,
                        target_path=rel,
                        detail=f"JSON 解析失败: {exc}",
                        sha256=fhash,
                    )
                )

        elif suffix == ".jsonl":
            try:
                lines = [ln for ln in f.read_text(encoding="utf-8").splitlines() if ln.strip()]
                for idx, ln in enumerate(lines, start=1):
                    json.loads(ln)
                findings.append(
                    AutoCheckFinding(
                        check_name="jsonl_structure",
                        status=AutoCheckStatus.PASS,
                        target_path=rel,
                        detail=f"合法 JSONL: {len(lines)} 行",
                        sha256=fhash,
                    )
                )
            except Exception as exc:
                any_failed = True
                findings.append(
                    AutoCheckFinding(
                        check_name="jsonl_structure",
                        status=AutoCheckStatus.FAILED,
                        target_path=rel,
                        detail=f"JSONL 第 {idx} 行解析失败: {exc}",
                        sha256=fhash,
                    )
                )

        elif suffix == ".csv":
            try:
                with f.open("r", encoding="utf-8", newline="") as fh:
                    reader = list(csv.reader(fh))
                if not reader or not reader[0]:
                    any_failed = True
                    findings.append(
                        AutoCheckFinding(
                            check_name="csv_structure",
                            status=AutoCheckStatus.FAILED,
                            target_path=rel,
                            detail="CSV 缺少表头或为空",
                            sha256=fhash,
                        )
                    )
                else:
                    findings.append(
                        AutoCheckFinding(
                            check_name="csv_structure",
                            status=AutoCheckStatus.PASS,
                            target_path=rel,
                            detail=f"CSV 表头 {len(reader[0])} 列，数据 {max(0, len(reader) - 1)} 行",
                            sha256=fhash,
                        )
                    )
            except Exception as exc:
                any_failed = True
                findings.append(
                    AutoCheckFinding(
                        check_name="csv_structure",
                        status=AutoCheckStatus.FAILED,
                        target_path=rel,
                        detail=f"CSV 读取失败: {exc}",
                        sha256=fhash,
                    )
                )

        elif suffix == ".py":
            try:
                ast.parse(f.read_text(encoding="utf-8"), filename=str(f))
                findings.append(
                    AutoCheckFinding(
                        check_name="python_syntax",
                        status=AutoCheckStatus.PASS,
                        target_path=rel,
                        detail=f"Python AST 语法检查通过 ({size} bytes)",
                        sha256=fhash,
                    )
                )
            except SyntaxError as exc:
                any_failed = True
                findings.append(
                    AutoCheckFinding(
                        check_name="python_syntax",
                        status=AutoCheckStatus.FAILED,
                        target_path=rel,
                        detail=f"Python 语法错误 (line {exc.lineno}): {exc.msg}",
                        sha256=fhash,
                    )
                )
        else:
            findings.append(
                AutoCheckFinding(
                    check_name="file_present",
                    status=AutoCheckStatus.PASS,
                    target_path=rel,
                    detail=f"文件存在 ({size} bytes)",
                    sha256=fhash,
                )
            )

    if not entrypoints:
        warnings.append("未在输出目录检测到可复跑脚本或 README 入口文件。")

    # Check feedback_raw.txt and doubao_result.md presence
    for req_name in ("feedback_raw.txt", "doubao_result.md"):
        p = round_dir / req_name
        if p.exists() and p.stat().st_size > 0:
            findings.append(
                AutoCheckFinding(
                    check_name=f"evidence_{req_name}",
                    status=AutoCheckStatus.PASS,
                    target_path=to_posix_rel(p, run_dir),
                    detail="证据文件已归档",
                    sha256=sha256_file(p),
                )
            )
        else:
            warnings.append(f"本轮缺少或为空的证据文件：{req_name}")

    return AutoCheckReport(
        checked_at=utc_now_iso(),
        passed=(not any_failed),
        output_file_count=len(files),
        file_hashes=file_hashes,
        findings=findings,
        reproducible_entrypoints=sorted(entrypoints),
        warnings=warnings,
    )
