"""Workspace runtime context wiring config, SQLite DB, RunFileStore, credentials, AI, and Feishu."""

from __future__ import annotations

from pathlib import Path

from dogfood_workbench.adapters.feishu.base import (
    CommandRunner,
    FeishuAdapter,
    default_command_runner,
)
from dogfood_workbench.adapters.feishu.factory import create_feishu_adapter
from dogfood_workbench.adapters.sourcing import PublicMaterialSourcer
from dogfood_workbench.ai.base import AIProvider
from dogfood_workbench.ai.cli_providers import (
    AgyCliProvider,
    CliRunner,
    CodexCliProvider,
    default_cli_runner,
)
from dogfood_workbench.ai.manual import ManualAIProvider
from dogfood_workbench.ai.openai_compat import OpenAICompatibleProvider
from dogfood_workbench.config.credentials import CredentialStore
from dogfood_workbench.config.loader import load_config, resolve_workspace_root
from dogfood_workbench.config.models import WorkbenchConfig
from dogfood_workbench.storage.repositories import WorkbenchRepository
from dogfood_workbench.storage.run_store import RunFileStore
from dogfood_workbench.storage.sqlite_db import SQLiteDatabase


class WorkbenchContext:
    def __init__(
        self,
        workspace_root: Path,
        config: WorkbenchConfig,
        *,
        ai_provider_override: AIProvider | None = None,
        feishu_adapter_override: FeishuAdapter | None = None,
        material_sourcer_override: PublicMaterialSourcer | None = None,
        lark_runner: CommandRunner = default_command_runner,
        ai_cli_runner: CliRunner = default_cli_runner,
    ) -> None:
        self.workspace_root = workspace_root.resolve()
        self.config = config
        self.credentials = CredentialStore()
        self.db = SQLiteDatabase(config.resolve_db_path(self.workspace_root))
        self.db.migrate()
        self.file_store = RunFileStore(
            self.workspace_root, config.resolve_runs_dir(self.workspace_root)
        )
        self.repo = WorkbenchRepository(self.db, self.file_store)
        self._ai_provider_override = ai_provider_override
        self._feishu_adapter_override = feishu_adapter_override
        self._material_sourcer_override = material_sourcer_override
        self._lark_runner = lark_runner
        self._ai_cli_runner = ai_cli_runner

    @classmethod
    def open(
        cls,
        workspace: str | Path | None = None,
        *,
        ai_provider_override: AIProvider | None = None,
        feishu_adapter_override: FeishuAdapter | None = None,
        material_sourcer_override: PublicMaterialSourcer | None = None,
        lark_runner: CommandRunner = default_command_runner,
        ai_cli_runner: CliRunner = default_cli_runner,
    ) -> WorkbenchContext:
        root = resolve_workspace_root(workspace)
        cfg = load_config(root)
        return cls(
            root,
            cfg,
            ai_provider_override=ai_provider_override,
            feishu_adapter_override=feishu_adapter_override,
            material_sourcer_override=material_sourcer_override,
            lark_runner=lark_runner,
            ai_cli_runner=ai_cli_runner,
        )

    def get_ai_provider(
        self,
        *,
        run_id: str,
        round_no: int,
        task: str = "generation",
        force_manual: bool = False,
    ) -> AIProvider:
        if self._ai_provider_override is not None and not force_manual:
            return self._ai_provider_override
        eff_provider = (
            "manual"
            if force_manual
            else self.config.ai.effective_provider("review" if task == "review" else "generation")
        )
        if eff_provider == "manual":
            return ManualAIProvider(
                self.file_store.ai_dir(run_id), run_id=run_id, round_no=round_no
            )
        if eff_provider == "codex_cli":
            return CodexCliProvider(
                self.config.ai,
                run_dir=self.file_store.run_dir(run_id),
                runner=self._ai_cli_runner,
            )
        if eff_provider == "agy_cli":
            return AgyCliProvider(
                self.config.ai,
                run_dir=self.file_store.run_dir(run_id),
                runner=self._ai_cli_runner,
            )
        api_key = self.credentials.get_secret("ai_api_key", env_var=self.config.ai.api_key_env)
        return OpenAICompatibleProvider(self.config.ai, api_key=api_key)

    def get_feishu_adapter(self) -> FeishuAdapter:
        if self._feishu_adapter_override is not None:
            return self._feishu_adapter_override
        return create_feishu_adapter(self.config.feishu, runner=self._lark_runner)

    def get_material_sourcer(self) -> PublicMaterialSourcer:
        if self._material_sourcer_override is not None:
            return self._material_sourcer_override
        return PublicMaterialSourcer()
