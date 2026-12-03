"""Deterministic validation for real project sources, entry files, and manifest."""

from __future__ import annotations

import ast
import csv
import io
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from dogfood_workbench.domain.models import (
    AIMaterialFile,
    SourceEntry,
    SourceFileRecord,
    SourceManifest,
)
from dogfood_workbench.storage.atomic_fs import list_files_recursive, sha256_file, to_posix_rel

SECRET_PATTERNS = [
    (re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"), "private_key"),
    (re.compile(r"\bsk-[A-Za-z0-9]{20,}\b"), "api_secret_key"),
]

PLACEHOLDER_PATTERNS = [
    re.compile(r"\blorem ipsum\b", re.IGNORECASE),
    re.compile(r"\bTODO\s*:", re.IGNORECASE),
    re.compile(r"\bTBD\b"),
    re.compile(r"\.\.\.\s*\(?(?:rest omitted|truncated|省略)", re.IGNORECASE),
]


def validate_ai_material_files(files: list[AIMaterialFile]) -> tuple[list[str], list[str]]:
    """Deterministically verify that AI-curated input files are real, valid, parseable, and non-placeholder."""
    errors: list[str] = []
    checks_passed: list[str] = []

    if not files:
        return ["AI 未生成任何有效输入文件。"], checks_passed

    seen_names: set[str] = set()
    for f in files:
        raw_name = f.filename.strip().replace("\\", "/")
        if not raw_name or raw_name.startswith("/") or ".." in raw_name.split("/"):
            errors.append(f"非法文件名或越权路径：{f.filename}")
            continue
        clean_name = raw_name.removeprefix("base/input/").removeprefix("input/").removeprefix("source/")
        if not clean_name or clean_name.lower() == "readme.md":
            errors.append(f"输入文件名无效或与入口 README 冲突：{f.filename}")
            continue
        if clean_name in seen_names:
            errors.append(f"重复的输入文件名：{clean_name}")
            continue
        seen_names.add(clean_name)

        content = f.content
        if len(content.strip()) < 30:
            errors.append(f"输入文件 {clean_name} 内容过短（<30 字符），不可作为有效项目素材。")
            continue

        for pat, label in SECRET_PATTERNS:
            if pat.search(content):
                errors.append(f"输入文件 {clean_name} 疑似包含敏感凭据 ({label})。")

        for pat in PLACEHOLDER_PATTERNS:
            if pat.search(content):
                errors.append(f"输入文件 {clean_name} 包含占位符/省略标记（{pat.pattern}），不允许生成敷衍数据。")
                break

        ext = Path(clean_name).suffix.lower()
        if ext == ".json":
            try:
                obj = json.loads(content)
                if not obj:
                    errors.append(f"JSON 文件 {clean_name} 为空结构。")
                else:
                    checks_passed.append(f"{clean_name}: JSON 解析通过")
            except json.JSONDecodeError as exc:
                errors.append(f"JSON 文件 {clean_name} 语法无效：{exc}")
        elif ext == ".jsonl":
            lines = [ln for ln in content.splitlines() if ln.strip()]
            if len(lines) < 2:
                errors.append(f"JSONL 文件 {clean_name} 有效记录少于 2 行。")
            else:
                try:
                    for idx, ln in enumerate(lines, start=1):
                        json.loads(ln)
                    checks_passed.append(f"{clean_name}: JSONL 解析通过（{len(lines)} 行）")
                except json.JSONDecodeError as exc:
                    errors.append(f"JSONL 文件 {clean_name} 第 {idx} 行语法无效：{exc}")
        elif ext in (".csv", ".tsv"):
            delim = "\t" if ext == ".tsv" else ","
            rows = list(csv.reader(io.StringIO(content), delimiter=delim))
            non_empty = [r for r in rows if any(cell.strip() for cell in r)]
            if len(non_empty) < 4:
                errors.append(f"{ext.upper()} 文件 {clean_name} 至少需要表头 + 3 行真实数据，当前仅 {len(non_empty)} 行。")
            else:
                col_n = len(non_empty[0])
                bad_rows = [i + 1 for i, r in enumerate(non_empty[1:], start=1) if len(r) != col_n]
                if col_n < 2:
                    errors.append(f"{ext.upper()} 文件 {clean_name} 列数不足（仅 {col_n} 列）。")
                elif bad_rows:
                    errors.append(f"{ext.upper()} 文件 {clean_name} 存在列数不一致行（如第 {bad_rows[:5]} 行）。")
                else:
                    checks_passed.append(f"{clean_name}: 表格解析通过（{len(non_empty) - 1} 行 × {col_n} 列）")
        elif ext == ".xml" or clean_name.endswith((".net.xml", ".rou.xml", ".sumocfg")):
            try:
                ET.fromstring(content)
                checks_passed.append(f"{clean_name}: XML 结构解析通过")
            except ET.ParseError as exc:
                errors.append(f"XML 文件 {clean_name} 语法无效：{exc}")
        elif ext == ".py":
            try:
                ast.parse(content)
                checks_passed.append(f"{clean_name}: Python AST 语法校验通过")
            except SyntaxError as exc:
                errors.append(f"Python 文件 {clean_name} 存在语法错误：{exc}")
        elif ext in (".v", ".sv"):
            if "module " in content and "endmodule" not in content:
                errors.append(f"RTL 文件 {clean_name} 缺少 endmodule。")
            else:
                checks_passed.append(f"{clean_name}: Verilog/SV 基础结构校验通过")
        elif ext in (".c", ".cpp", ".cc", ".h", ".hpp"):
            if content.count("{") != content.count("}"):
                errors.append(f"C/C++ 文件 {clean_name} 花括号不匹配。")
            else:
                checks_passed.append(f"{clean_name}: C/C++ 基础结构校验通过")
        else:
            checks_passed.append(f"{clean_name}: 非空与完整性检查通过（{len(content.encode('utf-8'))} bytes）")

    return errors, checks_passed


def build_and_validate_source_manifest(
    run_dir: Path,
    *,
    sources: list[SourceEntry],
    entry_files: list[str],
    data_dictionaries: list[str] | None = None,
    run_entrypoints: list[str] | None = None,
) -> tuple[SourceManifest, list[str], list[str]]:
    """Verify real input files, provenance metadata, and entrypoints.

    Returns (manifest, blocking_errors, warnings).
    """
    input_dir = run_dir / "input"
    errors: list[str] = []
    warnings: list[str] = []

    all_input_files = list_files_recursive(input_dir)
    if not all_input_files:
        errors.append("输入目录 input/ 为空，必须提供真实项目素材。")

    # Scan small text files for obvious accidental secrets
    for f in all_input_files:
        if f.stat().st_size <= 512_000:
            try:
                text = f.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            for pat, label in SECRET_PATTERNS:
                if pat.search(text):
                    rel = to_posix_rel(f, run_dir)
                    errors.append(f"输入文件 {rel} 疑似包含敏感凭据 ({label})，禁止进入运行目录。")

    def _normalize_input_rel(raw_path: str) -> str:
        clean = raw_path.strip().replace("\\", "/")
        if clean.startswith("base/input/"):
            clean = "input/" + clean.removeprefix("base/input/")
        elif not clean.startswith("input/"):
            clean = "input/" + clean.lstrip("/")
        return clean

    norm_entries = [_normalize_input_rel(p) for p in entry_files if p.strip()]
    norm_dicts = [_normalize_input_rel(p) for p in (data_dictionaries or []) if p.strip()]
    norm_runners = [_normalize_input_rel(p) for p in (run_entrypoints or []) if p.strip()]

    if not norm_entries:
        # Auto-detect README if present, otherwise error
        detected = [
            to_posix_rel(f, run_dir)
            for f in all_input_files
            if f.name.lower().startswith("readme")
        ]
        if detected:
            norm_entries = detected
        else:
            errors.append("未指定入口文件（如 input/README.md），且未自动发现 README。")

    for rel in norm_entries + norm_dicts + norm_runners:
        if not (run_dir / rel).exists():
            errors.append(f"声明的输入/入口文件不存在：{rel}")

    if not sources:
        errors.append("来源清单 sources 为空，必须登记真实素材来源与许可信息。")

    hydrated_sources: list[SourceEntry] = []
    non_synthetic_count = 0
    for idx, src in enumerate(sources, start=1):
        entry = src.model_copy(deep=True)
        if not entry.id:
            entry.id = f"S{idx}"
        if not entry.title.strip():
            errors.append(f"来源 {entry.id} 缺少标题。")
        if entry.is_synthetic:
            warnings.append(f"来源 {entry.id} ({entry.title}) 标记为合成数据，不能作为新题主要素材。")
        else:
            non_synthetic_count += 1
        if not (entry.origin_url.strip() or entry.version_or_release.strip()):
            errors.append(f"来源 {entry.id} ({entry.title}) 缺少来源地址或版本/数据集编号。")
        if not entry.license.strip():
            warnings.append(f"来源 {entry.id} ({entry.title}) 未填写许可协议（license）。")

        # Populate file hashes if omitted on first source or validate declared files
        if entry.files:
            verified_files: list[SourceFileRecord] = []
            for rec in entry.files:
                rel = _normalize_input_rel(rec.rel_path)
                fpath = run_dir / rel
                if not fpath.exists():
                    errors.append(f"来源 {entry.id} 声明的文件不存在：{rel}")
                    continue
                verified_files.append(
                    SourceFileRecord(
                        rel_path=rel,
                        sha256=sha256_file(fpath),
                        size_bytes=fpath.stat().st_size,
                    )
                )
            entry.files = verified_files
        hydrated_sources.append(entry)

    if sources and non_synthetic_count == 0:
        errors.append("全部素材均为合成数据，按规则禁止进入正式试标。")

    # If no explicit file mappings were given on sources, attach all input files to S1
    if hydrated_sources and not any(s.files for s in hydrated_sources) and all_input_files:
        hydrated_sources[0].files = [
            SourceFileRecord(
                rel_path=to_posix_rel(f, run_dir),
                sha256=sha256_file(f),
                size_bytes=f.stat().st_size,
            )
            for f in all_input_files
        ]

    manifest = SourceManifest(
        schema_version=1,
        provenance_verified=(len(errors) == 0),
        entry_files=norm_entries,
        data_dictionaries=norm_dicts,
        run_entrypoints=norm_runners,
        sources=hydrated_sources,
    )
    return manifest, errors, warnings
