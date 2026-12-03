"""Configuration models for Dogfooding Workbench."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

AIProviderName = Literal["openai", "enterprise", "manual", "codex_cli", "agy_cli"]
DifficultyLevel = Literal["standard", "hard", "expert"]


class AIConfig(BaseModel):
    provider: AIProviderName = "manual"
    # Optional per-stage override: leave empty to inherit `provider`
    provider_generation: Literal["", "openai", "enterprise", "manual", "codex_cli", "agy_cli"] = ""
    provider_review: Literal["", "openai", "enterprise", "manual", "codex_cli", "agy_cli"] = ""
    # Default question generation difficulty, concurrency & custom instructions
    difficulty_level: DifficultyLevel = "hard"
    custom_generation_instructions: str = ""
    batch_concurrency: int = Field(default=3, ge=1, le=10)
    model_generation: str = "gpt-5.6"
    model_review: str = "gpt-5.6"
    base_url: str = ""
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    timeout_seconds: float = Field(default=120.0, gt=0.0)
    api_key_env: str = "DOGFOOD_AI_API_KEY"
    extra_headers: dict[str, str] = Field(default_factory=dict)
    # Local CLI provider settings (codex_cli & agy_cli)
    codex_bin: str = "codex"
    codex_model: str = ""
    codex_profile: str = ""
    codex_sandbox: Literal["read-only", "workspace-write", "danger-full-access"] = "read-only"
    agy_bin: str = "agy"
    agy_model: str = ""
    agy_effort: Literal["", "low", "medium", "high", "xhigh", "max"] = ""
    agy_sandbox: bool = False
    cli_timeout_seconds: float = Field(default=300.0, gt=0.0)

    def effective_provider(self, task: Literal["generation", "review"]) -> AIProviderName:
        if task == "generation" and self.provider_generation:
            return self.provider_generation
        if task == "review" and self.provider_review:
            return self.provider_review
        return self.provider


class CatalogConfig(BaseModel):
    mode: Literal["snapshot", "online", "hybrid"] = "snapshot"
    domains_snapshot: str = "snapshots/domains.json"
    claim_snapshot: str = "snapshots/claim_table.csv"
    examples_snapshot: str = "snapshots/passed_examples.json"
    claim_table_url: str = ""
    examples_table_url: str = ""
    # Persisted user scope as ["领域::子领域", ...]; empty means user hasn't pinned yet
    pinned_subdomains: list[str] = Field(default_factory=list)


class FeishuConfig(BaseModel):
    enabled: bool = False
    adapter: Literal["lark_cli", "openapi"] = "lark_cli"
    table_type: Literal["bitable", "sheet"] = "bitable"
    identity: Literal["user", "bot"] = "user"
    profile: str = ""
    base_url: str = ""
    app_token: str = ""
    table_id: str = ""
    sheet_url: str = ""
    sheet_id: str = ""
    claim_sheet_url: str = ""
    claim_sheet_id: str = ""
    default_status: str = "待质检"
    verify_attachment_download: bool = False
    # Configurable column name mapping so different Feishu Bases/Sheets work without code edits
    field_map: dict[str, str] = Field(
        default_factory=lambda: {
            "domain": "领域",
            "subdomain": "子领域",
            "reference_id": "参考题面ID",
            "reference_change": "参考变动",
            "question": "题目",
            "checklist": "checkList",
            "share_link": "分享链接",
            "log_id": "日志ID",
            "origin_id": "原ID",
            "result": "执行结果",
            "vote": "点踩/点赞",
            "feedback": "反馈意见",
            "status": "状态",
            "task_id": "题目ID",
            "attachment_input": "附件",
            "attachment_product": "产物",
            "attachment_screenshot": "人工质检截图",
        }
    )


class ServerConfig(BaseModel):
    host: str = "127.0.0.1"
    port: int = Field(default=8765, ge=1024, le=65535)


class WorkbenchConfig(BaseModel):
    schema_version: int = 1
    workspace_name: str = "Dogfooding Workbench"
    runs_dir: str = "runs"
    db_path: str = "workbench.db"
    default_actor: str = "annotator"
    ai: AIConfig = Field(default_factory=AIConfig)
    catalog: CatalogConfig = Field(default_factory=CatalogConfig)
    feishu: FeishuConfig = Field(default_factory=FeishuConfig)
    server: ServerConfig = Field(default_factory=ServerConfig)

    def resolve_runs_dir(self, workspace_root: Path) -> Path:
        return (workspace_root / self.runs_dir).resolve()

    def resolve_db_path(self, workspace_root: Path) -> Path:
        return (workspace_root / self.db_path).resolve()
