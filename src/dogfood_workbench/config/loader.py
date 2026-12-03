"""Config loader and TOML template writer."""

from __future__ import annotations

import tomllib
from pathlib import Path

import tomli_w

from dogfood_workbench.config.models import WorkbenchConfig

CONFIG_FILENAME = "config.toml"


def resolve_workspace_root(workspace: str | Path | None = None) -> Path:
    if workspace is not None:
        return Path(workspace).expanduser().resolve()
    return Path.cwd().resolve()


def config_path_for(workspace_root: Path) -> Path:
    return workspace_root / CONFIG_FILENAME


def load_config(workspace_root: Path) -> WorkbenchConfig:
    cfg_file = config_path_for(workspace_root)
    if not cfg_file.exists():
        raise FileNotFoundError(
            f"Workspace config not found at {cfg_file}. Run `dogfood init` first."
        )
    raw = tomllib.loads(cfg_file.read_text(encoding="utf-8"))
    return WorkbenchConfig.model_validate(raw)


def save_config(workspace_root: Path, config: WorkbenchConfig) -> Path:
    cfg_file = config_path_for(workspace_root)
    cfg_file.parent.mkdir(parents=True, exist_ok=True)
    data = config.model_dump(mode="json")
    cfg_file.write_text(tomli_w.dumps(data), encoding="utf-8")
    return cfg_file
