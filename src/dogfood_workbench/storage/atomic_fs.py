"""Cross-platform atomic filesystem, hashing, path safety, and ZIP helpers."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import zipfile
from collections.abc import Iterable
from pathlib import Path
from typing import Any

IGNORED_NAMES = {".DS_Store", "Thumbs.db", "__MACOSX", ".gitkeep"}


def atomic_write_text(path: Path, content: str, encoding: str = "utf-8") -> None:
    """Write text atomically using a temporary file in the same directory + fsync + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline="\n") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def atomic_write_json(path: Path, data: Any) -> None:
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    atomic_write_text(path, text)


def append_jsonl(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False) + "\n"
    with path.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(line)
        fh.flush()
        os.fsync(fh.fileno())


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def to_posix_rel(path: Path, base: Path) -> str:
    return path.resolve().relative_to(base.resolve()).as_posix()


def safe_resolve_inside(base: Path, rel_path: str) -> Path:
    """Resolve rel_path strictly inside base directory to prevent path traversal."""
    base_resolved = base.resolve()
    candidate = (base_resolved / rel_path).resolve()
    if not candidate.is_relative_to(base_resolved):
        raise ValueError(f"Path escapes base directory: {rel_path}")
    return candidate


def list_files_recursive(directory: Path) -> list[Path]:
    if not directory.exists():
        return []
    files: list[Path] = []
    for p in sorted(directory.rglob("*")):
        if p.is_file() and p.name not in IGNORED_NAMES and "__MACOSX" not in p.parts:
            files.append(p)
    return files


def copy_tree_clean(src: Path, dst: Path) -> list[Path]:
    """Copy directory contents cleanly, excluding OS junk files."""
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True, exist_ok=True)
    copied: list[Path] = []
    for f in list_files_recursive(src):
        rel = f.relative_to(src)
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, target)
        copied.append(target)
    return copied


def build_portable_zip(
    source_dir: Path,
    zip_path: Path,
    *,
    root_prefix: str = "",
    exclude_names: Iterable[str] = (),
) -> tuple[Path, str, int]:
    """Create a cross-platform deterministic ZIP archive with POSIX internal paths.

    Returns (zip_path, sha256, file_count).
    """
    excluded = set(IGNORED_NAMES) | set(exclude_names)
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{zip_path.name}.", suffix=".tmp", dir=str(zip_path.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    file_count = 0
    try:
        with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for item in list_files_recursive(source_dir):
                if item.name in excluded:
                    continue
                rel_posix = item.relative_to(source_dir).as_posix()
                arcname = f"{root_prefix.rstrip('/')}/{rel_posix}" if root_prefix else rel_posix
                info = zipfile.ZipInfo(filename=arcname, date_time=(2026, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.create_system = 3  # Unix POSIX consistency across OSes
                info.external_attr = 0o644 << 16
                zf.writestr(info, item.read_bytes())
                file_count += 1
        os.replace(tmp_path, zip_path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise
    return zip_path, sha256_file(zip_path), file_count
