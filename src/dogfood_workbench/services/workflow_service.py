"""Core workflow service shared identically by CLI and FastAPI server.

Every state transition passes through explicit guards and writes atomic state + events.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from dogfood_workbench.adapters.aidp.manifest import (
    AidpAuditCheck,
    AidpBatchManifest,
    AidpFinalAuditReport,
    AidpReceiptItem,
    AidpUploadManifest,
    build_round_aidp_manifest,
    check_live_feishu_match_for_reconcile,
    verify_manifest_immutability,
)
from dogfood_workbench.adapters.catalog import load_claims_from_csv, load_claims_from_json
from dogfood_workbench.adapters.feishu.lark_sheet import LarkCliSheetAdapter
from dogfood_workbench.adapters.sourcing import PublicSourceCandidate
from dogfood_workbench.ai.base import ManualAIResponseRequired
from dogfood_workbench.ai.cli_providers import detect_local_cli_binaries
from dogfood_workbench.ai.prompts import DIFFICULTY_PROFILES, get_difficulty_profile
from dogfood_workbench.config.loader import config_path_for, save_config
from dogfood_workbench.config.models import WorkbenchConfig
from dogfood_workbench.domain.enums import (
    DEFAULT_DOMAIN_CATALOG,
    MAX_ROUNDS,
    AIQuestionStatus,
    AIReviewStatus,
    AutoCheckStatus,
    CheckResult,
    DoubaoStatus,
    EventType,
    RunStage,
    UserVote,
)
from dogfood_workbench.domain.models import (
    AIGenerationResponse,
    AIMaterialPackResponse,
    AIReviewResponse,
    CandidateInput,
    ChecklistItem,
    ExecutionReview,
    MergedChecklistItemResult,
    QuestionContext,
    ReviewOverride,
    RoundRevisionInfo,
    RoundState,
    RunQuestionState,
    RunState,
    SourceEntry,
    utc_now_iso,
)
from dogfood_workbench.domain.state_machine import (
    StateTransitionError,
    WorkbenchError,
    get_allowed_actions,
    get_next_action_label,
    transition_state,
)
from dogfood_workbench.domain.verdict import evaluate_round_verdict
from dogfood_workbench.evidence.comparison_image import (
    compose_three_column_checklist_image,
    needs_qc_screenshot,
    sanitize_qc_text,
)
from dogfood_workbench.services.context import WorkbenchContext
from dogfood_workbench.storage.atomic_fs import (
    atomic_write_json,
    atomic_write_text,
    build_portable_zip,
    copy_tree_clean,
    list_files_recursive,
    sha256_text,
    to_posix_rel,
)
from dogfood_workbench.validators.auto_checker import run_automated_checks
from dogfood_workbench.validators.import_validator import validate_round_import
from dogfood_workbench.validators.question_validator import (
    normalize_question_single_line,
    validate_question_and_checklist,
)
from dogfood_workbench.validators.source_validator import (
    build_and_validate_source_manifest,
    validate_ai_material_files,
)

ASCII_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9\-]*$")


def sanitize_slug(raw: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", raw.lower()).strip("-")
    return slug or "task"


class WorkflowService:
    def __init__(self, ctx: WorkbenchContext) -> None:
        self.ctx = ctx

    # ------------------------------------------------------------------ 1. Init & Doctor

    @staticmethod
    def init_workspace(
        workspace_root: Path,
        *,
        claim_snapshot_source: Path | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        root = workspace_root.resolve()
        root.mkdir(parents=True, exist_ok=True)
        (root / "runs").mkdir(parents=True, exist_ok=True)
        (root / "snapshots").mkdir(parents=True, exist_ok=True)

        cfg_file = config_path_for(root)
        if cfg_file.exists() and not force:
            cfg = WorkbenchConfig.model_validate(
                __import__("tomllib").loads(cfg_file.read_text(encoding="utf-8"))
            )
        else:
            cfg = WorkbenchConfig()
            save_config(root, cfg)

        # Write default domains snapshot if absent
        domains_file = root / cfg.catalog.domains_snapshot
        if not domains_file.exists() or force:
            atomic_write_json(domains_file, DEFAULT_DOMAIN_CATALOG)

        ctx = WorkbenchContext(root, cfg)
        ctx.repo.seed_default_domains()

        claims_loaded = 0
        if claim_snapshot_source and claim_snapshot_source.exists():
            dst = root / "snapshots" / claim_snapshot_source.name
            dst.write_bytes(claim_snapshot_source.read_bytes())
            if claim_snapshot_source.suffix.lower() == ".csv":
                cfg.catalog.claim_snapshot = to_posix_rel(dst, root)
                claims = load_claims_from_csv(dst, root)
            else:
                cfg.catalog.claim_snapshot = to_posix_rel(dst, root)
                claims = load_claims_from_json(dst, root)
            save_config(root, cfg)
            claims_loaded = ctx.repo.upsert_claims(claims)
        else:
            existing_claim = root / cfg.catalog.claim_snapshot
            if existing_claim.exists():
                claims = (
                    load_claims_from_csv(existing_claim, root)
                    if existing_claim.suffix.lower() == ".csv"
                    else load_claims_from_json(existing_claim, root)
                )
                claims_loaded = ctx.repo.upsert_claims(claims)

        return {
            "workspace_root": str(root),
            "config_path": str(cfg_file),
            "db_path": str(cfg.resolve_db_path(root)),
            "runs_dir": str(cfg.resolve_runs_dir(root)),
            "ai_provider": cfg.ai.provider,
            "ai_credentials_configured": ctx.credentials.has_secret(
                "ai_api_key", env_var=cfg.ai.api_key_env
            ),
            "feishu_enabled": cfg.feishu.enabled,
            "claims_loaded": claims_loaded,
        }

    def sync_catalog_snapshots(self) -> dict[str, int]:
        self.ctx.repo.seed_default_domains()
        claim_path = self.ctx.workspace_root / self.ctx.config.catalog.claim_snapshot
        claims_count = 0
        if claim_path.exists():
            claims = (
                load_claims_from_csv(claim_path, self.ctx.workspace_root)
                if claim_path.suffix.lower() == ".csv"
                else load_claims_from_json(claim_path, self.ctx.workspace_root)
            )
            claims_count = self.ctx.repo.upsert_claims(claims)
        return {"claims_loaded": claims_count}

    def doctor(self, *, reindex: bool = False) -> dict[str, Any]:
        reindexed = self.ctx.repo.reindex_from_filesystem() if reindex else None
        return {
            "workspace_root": str(self.ctx.workspace_root),
            "runs_dir_exists": self.ctx.file_store.runs_dir.exists(),
            "db_exists": self.ctx.db.db_path.exists(),
            "ai_provider": self.ctx.config.ai.provider,
            "ai_key_present": self.ctx.credentials.has_secret(
                "ai_api_key", env_var=self.ctx.config.ai.api_key_env
            ),
            "feishu_enabled": self.ctx.config.feishu.enabled,
            "run_count": len(self.ctx.file_store.list_run_ids()),
            "reindexed": reindexed,
        }

    def get_settings_summary(self) -> dict[str, Any]:
        cfg = self.ctx.config
        return {
            "workspace_root": str(self.ctx.workspace_root),
            "config": cfg.model_dump(mode="json"),
            "secrets": {
                "ai_api_key_configured": self.ctx.credentials.has_secret(
                    "ai_api_key", env_var=cfg.ai.api_key_env
                ),
            },
            "cli_tools": detect_local_cli_binaries(cfg.ai),
            "difficulty_profiles": DIFFICULTY_PROFILES,
            "doctor": self.doctor(reindex=False),
        }

    def update_settings(self, updated_config: dict[str, Any]) -> dict[str, Any]:
        """Validate, persist config.toml, and hot-reload runtime config without restarting server."""
        merged = self.ctx.config.model_dump(mode="json")
        for section in ("workspace_name", "default_actor"):
            if section in updated_config:
                merged[section] = updated_config[section]
        for nested in ("ai", "catalog", "feishu", "server"):
            if nested in updated_config and isinstance(updated_config[nested], dict):
                merged[nested] = {**merged.get(nested, {}), **updated_config[nested]}
        new_cfg = WorkbenchConfig.model_validate(merged)
        save_config(self.ctx.workspace_root, new_cfg)
        self.ctx.config = new_cfg
        return self.get_settings_summary()

    def scan_local_input_dir(self, raw_dir: str) -> dict[str, Any]:
        target = Path(raw_dir).expanduser().resolve()
        if not target.exists() or not target.is_dir():
            raise WorkbenchError(
                f"目录不存在或不是文件夹：{target}",
                error_code="INPUT_DIR_NOT_FOUND",
                status_code=400,
            )
        files = list_files_recursive(target)
        items = [
            {
                "rel_path": f"input/{p.relative_to(target).as_posix()}",
                "name": p.name,
                "size_bytes": p.stat().st_size,
            }
            for p in files
        ]
        detected_entries = [
            it["rel_path"]
            for it in items
            if it["name"].lower().startswith("readme")
            or "manifest" in it["name"].lower()
            or "contract" in it["name"].lower()
        ]
        return {
            "resolved_dir": str(target),
            "file_count": len(items),
            "files": items[:200],
            "suggested_entry_files": detected_entries or ([items[0]["rel_path"]] if items else []),
        }

    def import_claim_snapshot_bytes(self, filename: str, content: bytes) -> dict[str, Any]:
        safe_name = Path(filename).name
        if not safe_name.lower().endswith((".csv", ".json")):
            raise WorkbenchError("认领表快照仅支持 .csv 或 .json 文件。", error_code="INVALID_SNAPSHOT_EXT")
        dst = self.ctx.workspace_root / "snapshots" / safe_name
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(content)
        claims = (
            load_claims_from_csv(dst, self.ctx.workspace_root)
            if safe_name.lower().endswith(".csv")
            else load_claims_from_json(dst, self.ctx.workspace_root)
        )
        count = self.ctx.repo.upsert_claims(claims, replace_all=True)
        self.ctx.config.catalog.claim_snapshot = to_posix_rel(dst, self.ctx.workspace_root)
        save_config(self.ctx.workspace_root, self.ctx.config)
        return {"filename": safe_name, "claims_loaded": count}

    def update_question_draft(
        self,
        run_id: str,
        *,
        question_md: str,
        checklist: list[ChecklistItem],
        reference_change: str | None = None,
        actor: str = "web",
    ) -> dict[str, Any]:
        """Allow editing question.md and checklist.json in browser during draft/next_round/ready_for_doubao."""
        state = self.ctx.file_store.load_state(run_id)
        if state.stage not in (RunStage.DRAFT, RunStage.NEXT_ROUND, RunStage.READY_FOR_DOUBAO):
            raise StateTransitionError(
                f"当前阶段 '{state.stage.value}' 不允许编辑题目（仅草稿/修订/待导出阶段可编辑）。",
                current_stage=state.stage,
                allowed_actions=get_allowed_actions(state),
            )

        rdir = self.ctx.file_store.run_dir(run_id)
        normalized_q = normalize_question_single_line(question_md)
        self.ctx.file_store.save_question_and_checklist(
            run_id, normalized_q, checklist, round_no=state.current_round
        )
        manifest = self.ctx.file_store.load_source_manifest(run_id)
        all_claims = self.ctx.repo.list_claims()
        claim_exists = self.ctx.repo.get_claim(state.question.reference_id) is not None

        errors, warnings = validate_question_and_checklist(
            run_dir=rdir,
            reference_id=state.question.reference_id,
            claim_exists=claim_exists,
            has_claim_catalog=bool(all_claims),
            question_md=normalized_q,
            checklist=checklist,
            manifest=manifest,
        )
        if reference_change is not None:
            state.question.reference_change = reference_change.strip()
        state.question.validation_errors = errors
        state.question.warnings = warnings
        state.question.approved = False
        state.question.approved_by = None
        state.question.approved_at = None
        state.ai_question_status = AIQuestionStatus.WARNING if errors else AIQuestionStatus.GENERATED
        state.last_error = "; ".join(errors) if errors else None
        if state.stage != RunStage.DRAFT:
            transition_state(
                state,
                RunStage.DRAFT,
                event=EventType.QUESTION_GENERATED.value,
                actor=actor,
                note="手动编辑题面/Checklist，回到 draft 待确认",
            )
        else:
            state.updated_at = utc_now_iso()

        self.ctx.repo.sync_run_state(state)
        self.ctx.repo.emit_event(
            run_id=run_id,
            round_no=state.current_round,
            event_type=EventType.QUESTION_GENERATED,
            actor=actor,
            message=f"已保存题面与 Checklist 修改（{len(checklist)} 项，{len(errors)} 项阻塞错误）",
            payload={"validation_errors": errors, "warnings": warnings},
        )
        return {
            "state": state.model_dump(mode="json"),
            "validation_errors": errors,
            "warnings": warnings,
        }

    # ------------------------------------------------------------------ 2. Select & Prepare

    def select_candidates(
        self,
        *,
        domain: str | None = None,
        subdomain: str | None = None,
        include_paused: bool = False,
    ) -> dict[str, Any]:
        self.ctx.repo.seed_default_domains()
        domains = self.ctx.repo.list_domains_with_coverage(include_paused=include_paused)
        if domain:
            domains = [d for d in domains if d["domain"] == domain]
        if subdomain:
            domains = [d for d in domains if d["subdomain"] == subdomain]
        claims = self.ctx.repo.list_claims(domain=domain, subdomain=subdomain)
        paused_set = {
            (d["domain"], d["subdomain"])
            for d in self.ctx.repo.list_domains_with_coverage(include_paused=True)
            if d["is_paused"]
        }
        active_claims = [c for c in claims if (c["domain"], c["subdomain"]) not in paused_set]
        return {
            "domains": domains,
            "claims": active_claims,
            "paused_skipped": len(claims) - len(active_claims),
        }

    def get_subdomain_scope(self) -> dict[str, Any]:
        """Return all (domain, subdomain) pairs from imported claims + defaults, plus user's pinned keys."""
        self.ctx.repo.seed_default_domains()
        all_pairs = self.ctx.repo.list_all_claim_subdomains_with_coverage()
        valid_keys = {p["key"] for p in all_pairs if not p["is_paused"]}
        pinned = [k for k in self.ctx.config.catalog.pinned_subdomains if k in valid_keys]
        return {
            "subdomains": all_pairs,
            "pinned_keys": pinned,
        }

    def update_pinned_subdomains(self, pinned_keys: list[str]) -> dict[str, Any]:
        """Persist user's selected (domain::subdomain) scope into config.toml."""
        self.ctx.repo.seed_default_domains()
        all_pairs = self.ctx.repo.list_all_claim_subdomains_with_coverage()
        paused_keys = {p["key"] for p in all_pairs if p["is_paused"]}
        cleaned: list[str] = []
        for k in pinned_keys:
            if "::" not in k:
                continue
            if k in paused_keys:
                continue
            if k not in cleaned:
                cleaned.append(k)
        self.ctx.config.catalog.pinned_subdomains = cleaned
        save_config(self.ctx.workspace_root, self.ctx.config)
        return self.get_subdomain_scope()

    def compute_balanced_quotas(
        self,
        *,
        total_count: int,
        pinned_keys: list[str] | None = None,
    ) -> dict[str, Any]:
        """Water-filling balanced allocation across pinned (domain::subdomain) pairs.

        Always prioritizes subdomains with the fewest existing independent runs (multi-round = 1 run).
        """
        if total_count <= 0:
            raise WorkbenchError("总出题数量必须大于 0。", error_code="INVALID_TOTAL_COUNT")

        scope = self.get_subdomain_scope()
        target_keys = pinned_keys if pinned_keys is not None else scope["pinned_keys"]
        if not target_keys:
            raise WorkbenchError(
                "尚未固定任何「领域 - 子领域」，请先在第 1 步勾选并固定你要做的子领域。",
                error_code="NO_PINNED_SUBDOMAINS",
            )

        by_key = {item["key"]: item for item in scope["subdomains"]}
        eligible = [
            by_key[k]
            for k in target_keys
            if k in by_key and not by_key[k]["is_paused"] and by_key[k]["claim_count"] > 0
        ]
        if not eligible:
            raise WorkbenchError(
                "已固定的子领域在当前认领表中均没有可用参考题（或均已暂停），请检查认领表或调整固定范围。",
                error_code="NO_ELIGIBLE_CLAIMS_IN_SCOPE",
            )

        # Water-filling: repeatedly grant +1 to the subdomain with minimal (existing_runs + planned)
        quotas: dict[str, int] = {e["key"]: 0 for e in eligible}
        for _ in range(total_count):
            best = min(
                eligible,
                key=lambda e: (e["run_count"] + quotas[e["key"]], quotas[e["key"]], e["domain"], e["subdomain"]),
            )
            quotas[best["key"]] += 1

        plan = [
            {
                "key": e["key"],
                "domain": e["domain"],
                "subdomain": e["subdomain"],
                "claim_count": e["claim_count"],
                "existing_runs": e["run_count"],
                "quota": quotas[e["key"]],
                "projected_total": e["run_count"] + quotas[e["key"]],
            }
            for e in eligible
        ]
        return {"total_count": total_count, "quotas": quotas, "plan": plan}

    def expand_quotas_to_claim_items(
        self, quotas: dict[str, int]
    ) -> list[dict[str, Any]]:
        """Deterministically pick real claim rows matching each (domain::subdomain) quota.

        Prefers claims whose reference_id hasn't been used yet in existing runs; cycles evenly if quota > claim_count.
        """
        existing_refs: dict[tuple[str, str, str], int] = {}
        for rid in self.ctx.file_store.list_run_ids():
            try:
                st = self.ctx.file_store.load_state(rid)
                k = (st.question.domain, st.question.subdomain, st.question.reference_id)
                existing_refs[k] = existing_refs.get(k, 0) + 1
            except (FileNotFoundError, ValueError):
                continue

        selected_items: list[dict[str, Any]] = []
        for key, qty in quotas.items():
            if qty <= 0 or "::" not in key:
                continue
            domain, subdomain = key.split("::", 1)
            domain_entry = self.ctx.repo.get_domain_entry(domain, subdomain)
            if domain_entry and domain_entry["is_paused"]:
                raise WorkbenchError(
                    f"子领域「{domain}-{subdomain}」当前规则已暂停，禁止批量出题。",
                    error_code="SUBDOMAIN_PAUSED",
                )
            claims = self.ctx.repo.list_claims(domain=domain, subdomain=subdomain)
            if not claims:
                raise WorkbenchError(
                    f"子领域「{domain} - {subdomain}」在当前认领表中没有参考题，无法按配额出题。",
                    error_code="SUBDOMAIN_NO_CLAIMS",
                )
            # Track local usage to spread picks across distinct claims in this subdomain,
            # while prioritizing claims with publicly obtainable / ready input materials
            # over claims locked to missing private PDF/XLSX attachments.
            def _claim_material_penalty(c: dict[str, Any]) -> int:
                blob = f"{c.get('title', '')} {c.get('summary', '')}".lower()
                penalty = 0
                if "http://" in blob or "https://" in blob or "github.com" in blob or "zenodo" in blob:
                    penalty -= 2  # Direct public link / repo reference
                open_markers = (
                    "10x visium", "visium", "sumo", "verilog", "systemverilog", "chisel",
                    "opentitan", "merfish", "tiff", "csv", "gtfs", "openflights", "fasta",
                )
                if any(m in blob for m in open_markers):
                    penalty -= 1  # Standard open dataset / format readily available online
                if ".pdf" in blob:
                    penalty += 2  # Often references private problem-statement PDF
                if ".xlsx" in blob or ".docx" in blob:
                    penalty += 1  # Often references private spreadsheet/doc attachment
                return penalty

            usage = {
                c["reference_id"]: existing_refs.get((domain, subdomain, c["reference_id"]), 0)
                for c in claims
            }
            for idx in range(qty):
                best_claim = min(
                    claims,
                    key=lambda c: (
                        usage[c["reference_id"]],
                        _claim_material_penalty(c),
                        c["reference_id"],
                    ),
                )
                usage[best_claim["reference_id"]] += 1
                selected_items.append(
                    {
                        "domain": domain,
                        "subdomain": subdomain,
                        "reference_id": best_claim["reference_id"],
                        "software": best_claim.get("software", ""),
                        "title": best_claim.get("title", ""),
                        "reference_summary": best_claim.get("summary", ""),
                        "title_slug": f"{best_claim['reference_id'].split('/')[-1]}-{idx + 1}" if qty > 1 else "",
                    }
                )
        return selected_items

    def _next_run_seq(self) -> int:
        """Return max existing leading numeric prefix + 1 (starts at 1 when workspace has no runs)."""
        max_seq = 0
        for rid in self.ctx.file_store.list_run_ids():
            head = rid.split("-", 1)[0]
            if head.isdigit():
                max_seq = max(max_seq, int(head))
        return max_seq + 1

    def prepare_run(self, candidate: CandidateInput, *, actor: str = "cli") -> RunState:
        self.ctx.repo.seed_default_domains()
        domain_entry = self.ctx.repo.get_domain_entry(candidate.domain, candidate.subdomain)
        if domain_entry and domain_entry["is_paused"]:
            raise WorkbenchError(
                f"子领域「{candidate.domain}-{candidate.subdomain}」当前规则已暂停新出：{domain_entry.get('pause_reason') or ''}",
                error_code="SUBDOMAIN_PAUSED",
                status_code=400,
            )

        all_claims = self.ctx.repo.list_claims()
        claim_row = self.ctx.repo.get_claim(candidate.reference_id)
        if all_claims and claim_row is None:
            raise WorkbenchError(
                f"reference_id '{candidate.reference_id}' 不在当前认领表中，请先核对认领表或更新快照。",
                error_code="REFERENCE_ID_NOT_FOUND",
                status_code=400,
            )

        title_slug = sanitize_slug(candidate.title_slug)
        if candidate.run_id:
            run_id = sanitize_slug(candidate.run_id)
        else:
            seq = self._next_run_seq()
            d_slug = domain_entry["domain_slug"] if domain_entry else sanitize_slug(candidate.domain)
            s_slug = domain_entry["subdomain_slug"] if domain_entry else sanitize_slug(candidate.subdomain)
            run_id = f"{seq:02d}-{d_slug}-{s_slug}-{title_slug}"

        if self.ctx.file_store.run_dir(run_id).exists():
            raise WorkbenchError(
                f"运行目录 '{run_id}' 已存在，请使用唯一的 run_id 或 title_slug。",
                error_code="RUN_ALREADY_EXISTS",
                status_code=409,
            )

        src_input_dir = Path(candidate.input_dir).expanduser().resolve()
        if not src_input_dir.exists() or not src_input_dir.is_dir():
            raise WorkbenchError(
                f"候选输入目录不存在：{src_input_dir}",
                error_code="INPUT_DIR_NOT_FOUND",
                status_code=400,
            )

        rdir = self.ctx.file_store.init_run_dirs(run_id)
        copy_tree_clean(src_input_dir, rdir / "input")

        manifest, errors, warnings = build_and_validate_source_manifest(
            rdir,
            sources=candidate.sources,
            entry_files=candidate.entry_files,
            data_dictionaries=candidate.data_dictionaries,
            run_entrypoints=candidate.run_entrypoints,
        )
        self.ctx.file_store.save_source_manifest(run_id, manifest)

        ref_summary = candidate.reference_summary or (claim_row["summary"] if claim_row else "")
        software = candidate.software or (claim_row["software"] if claim_row else "")
        input_files_rel = [to_posix_rel(p, rdir) for p in list_files_recursive(rdir / "input")]

        q_ctx = QuestionContext(
            run_id=run_id,
            title_slug=title_slug,
            domain=candidate.domain,
            subdomain=candidate.subdomain,
            software=software,
            reference_id=candidate.reference_id,
            reference_summary=ref_summary,
            reference_change=candidate.reference_change,
            output_constraints=candidate.output_constraints,
            round_no=1,
            round_rules=[
                "必须基于真实素材和来源清单出题，严禁编造文件、数据或结果",
                "题面采用中文口语化同事交代方式并明确入口文件与交付位置",
                "Checklist 逐条可验证且覆盖全部交付要求",
            ],
            input_files=input_files_rel,
            source_manifest=manifest,
        )
        self.ctx.file_store.save_question_context(run_id, q_ctx)

        now = utc_now_iso()
        state = RunState(
            run_id=run_id,
            title_slug=title_slug,
            stage=RunStage.DRAFT,
            current_round=1,
            ai_question_status=AIQuestionStatus.WARNING if errors else AIQuestionStatus.PENDING,
            question=RunQuestionState(
                reference_id=candidate.reference_id,
                domain=candidate.domain,
                subdomain=candidate.subdomain,
                software=software,
                reference_summary=ref_summary,
                reference_change=candidate.reference_change,
                validation_errors=errors,
                warnings=warnings,
            ),
            rounds=[
                RoundState(
                    round=1,
                    stage=RunStage.DRAFT,
                    doubao_project_name=f"{run_id}-r1",
                    created_at=now,
                    updated_at=now,
                )
            ],
            last_error="; ".join(errors) if errors else None,
            created_at=now,
            updated_at=now,
        )
        state.history.append(
            __import__("dogfood_workbench.domain.models", fromlist=["HistoryEntry"]).HistoryEntry(
                at=now,
                from_stage=None,
                to_stage=RunStage.DRAFT,
                event=EventType.RUN_CREATED.value,
                actor=actor,
                round_no=1,
                note=f"Prepared run from reference_id={candidate.reference_id}",
            )
        )
        self.ctx.repo.sync_run_state(state)
        self.ctx.repo.emit_event(
            run_id=run_id,
            round_no=1,
            event_type=EventType.RUN_CREATED,
            actor=actor,
            message=f"已创建运行 {run_id}（{candidate.domain} / {candidate.subdomain}）",
            payload={
                "reference_id": candidate.reference_id,
                "validation_errors": errors,
                "warnings": warnings,
            },
        )
        return state

    def create_draft_run_from_claim(
        self,
        *,
        domain: str,
        subdomain: str,
        reference_id: str,
        software: str = "",
        title: str = "",
        reference_summary: str = "",
        reference_change: str = "",
        title_slug: str = "",
        actor: str = "web",
    ) -> RunState:
        """Create an isolated draft run directory runs/<run_id>/ immediately from a selected claim row.

        Materials can then be sourced online via AI or uploaded inside the Run Detail page.
        """
        self.ctx.repo.seed_default_domains()
        domain_entry = self.ctx.repo.get_domain_entry(domain, subdomain)
        if domain_entry and domain_entry["is_paused"]:
            raise WorkbenchError(
                f"子领域「{domain}-{subdomain}」当前规则已暂停新出：{domain_entry.get('pause_reason') or ''}",
                error_code="SUBDOMAIN_PAUSED",
                status_code=400,
            )

        claim_row = self.ctx.repo.get_claim(reference_id)
        ref_tail = reference_id.split("/")[-1] if "/" in reference_id else reference_id
        slug_base = sanitize_slug(title_slug or ref_tail or title or "task")[:36]
        d_slug = domain_entry["domain_slug"] if domain_entry else sanitize_slug(domain)[:18]
        s_slug = domain_entry["subdomain_slug"] if domain_entry else sanitize_slug(subdomain)[:24]

        seq = self._next_run_seq()
        run_id = f"{seq:02d}-{d_slug}-{s_slug}-{slug_base}"
        while self.ctx.file_store.run_dir(run_id).exists():
            seq += 1
            run_id = f"{seq:02d}-{d_slug}-{s_slug}-{slug_base}"

        self.ctx.file_store.init_run_dirs(run_id)
        from dogfood_workbench.domain.models import HistoryEntry, SourceManifest

        empty_manifest = SourceManifest(schema_version=1, provenance_verified=False)
        self.ctx.file_store.save_source_manifest(run_id, empty_manifest)

        eff_summary = reference_summary or (claim_row["summary"] if claim_row else "") or title
        eff_software = software or (claim_row["software"] if claim_row else "")
        q_ctx = QuestionContext(
            run_id=run_id,
            title_slug=slug_base,
            domain=domain,
            subdomain=subdomain,
            software=eff_software,
            reference_id=reference_id,
            reference_summary=eff_summary,
            reference_change=reference_change,
            round_no=1,
            round_rules=[
                "必须基于真实素材和来源清单出题，严禁编造文件、数据或结果",
                "题面采用中文口语化同事交代方式并明确入口文件与交付位置",
                "Checklist 逐条可验证且覆盖全部交付要求",
            ],
            input_files=[],
            source_manifest=empty_manifest,
        )
        self.ctx.file_store.save_question_context(run_id, q_ctx)

        now = utc_now_iso()
        init_err = "尚未拉取或上传真实素材与来源清单（请先点击「AI 联网找真实素材」或上传素材）"
        state = RunState(
            run_id=run_id,
            title_slug=slug_base,
            stage=RunStage.DRAFT,
            current_round=1,
            ai_question_status=AIQuestionStatus.PENDING,
            question=RunQuestionState(
                reference_id=reference_id,
                domain=domain,
                subdomain=subdomain,
                software=eff_software,
                reference_summary=eff_summary,
                reference_change=reference_change,
                validation_errors=[init_err],
            ),
            rounds=[
                RoundState(
                    round=1,
                    stage=RunStage.DRAFT,
                    doubao_project_name=f"{run_id}-r1",
                    created_at=now,
                    updated_at=now,
                )
            ],
            last_error=None,
            created_at=now,
            updated_at=now,
        )
        state.history.append(
            HistoryEntry(
                at=now,
                from_stage=None,
                to_stage=RunStage.DRAFT,
                event=EventType.RUN_CREATED.value,
                actor=actor,
                round_no=1,
                note=f"Created draft task directory from claim reference_id={reference_id}",
            )
        )
        self.ctx.repo.sync_run_state(state)
        self.ctx.repo.emit_event(
            run_id=run_id,
            round_no=1,
            event_type=EventType.RUN_CREATED,
            actor=actor,
            message=f"已创建任务目录 {run_id}（{domain} / {subdomain}），等待联网取材与出题",
            payload={"reference_id": reference_id, "domain": domain, "subdomain": subdomain},
        )
        return state

    def search_online_materials(
        self, run_id: str, *, custom_query: str = ""
    ) -> dict[str, Any]:
        state = self.ctx.file_store.load_state(run_id)
        sourcer = self.ctx.get_material_sourcer()
        queries, candidates = sourcer.search_candidates(
            domain=state.question.domain,
            subdomain=state.question.subdomain,
            title=state.title_slug,
            reference_id=state.question.reference_id,
            custom_query=custom_query,
        )
        return {
            "run_id": run_id,
            "queries": queries,
            "candidates": [c.model_dump(mode="json") for c in candidates],
        }

    def curate_materials_with_ai(
        self,
        run_id: str,
        *,
        custom_guidance: str = "",
        actor: str = "ai_curator",
    ) -> dict[str, Any]:
        """Fallback when no ready public input file is available: let AI build a verified, usable input pack."""
        state = self.ctx.file_store.load_state(run_id)
        if state.stage not in (RunStage.DRAFT, RunStage.NEXT_ROUND):
            raise StateTransitionError(
                f"当前阶段 '{state.stage.value}' 不允许覆盖原始素材目录。",
                current_stage=state.stage,
                allowed_actions=get_allowed_actions(state),
            )

        if self.ctx.config.ai.effective_provider("generation") == "manual" and self.ctx._ai_provider_override is None:
            raise WorkbenchError(
                "当前出题引擎为 manual（离线模式），无法自动构建输入文件；请先在「设置与体检」切换为 agy_cli / codex_cli / openai，或手动上传素材。",
                error_code="AI_CURATION_REQUIRES_LIVE_PROVIDER",
                status_code=400,
            )

        q_ctx = self.ctx.file_store.load_question_context(run_id)
        curation_ctx = {
            "run_id": run_id,
            "domain": state.question.domain,
            "subdomain": state.question.subdomain,
            "software": state.question.software,
            "reference_id": state.question.reference_id,
            "reference_summary": state.question.reference_summary,
            "difficulty_level": q_ctx.difficulty_level or self.ctx.config.ai.difficulty_level,
            "custom_guidance": custom_guidance.strip(),
        }
        provider = self.ctx.get_ai_provider(run_id=run_id, round_no=state.current_round, task="generation")
        try:
            raw_resp = provider.curate_materials(curation_ctx)
            pack = AIMaterialPackResponse.model_validate(raw_resp)
        except WorkbenchError:
            raise
        except Exception as exc:
            msg = f"AI 构建可用输入文件失败: {exc}"
            state.last_error = msg
            self.ctx.repo.sync_run_state(state)
            self.ctx.repo.emit_event(
                run_id=run_id,
                round_no=state.current_round,
                event_type=EventType.ERROR,
                actor=actor,
                message=msg,
            )
            raise WorkbenchError(msg, error_code="AI_MATERIAL_CURATION_FAILED", status_code=502) from exc

        val_errors, checks_passed = validate_ai_material_files(pack.files)
        if val_errors:
            msg = "AI 生成的输入文件未通过真实性与格式可用性自动校验：\n- " + "\n- ".join(val_errors)
            state.last_error = msg
            self.ctx.repo.sync_run_state(state)
            self.ctx.repo.emit_event(
                run_id=run_id,
                round_no=state.current_round,
                event_type=EventType.ERROR,
                actor=actor,
                message=msg,
                payload={"validation_errors": val_errors},
            )
            raise WorkbenchError(
                msg,
                error_code="AI_MATERIAL_VALIDATION_FAILED",
                status_code=422,
                details={"validation_errors": val_errors},
            )

        rdir = self.ctx.file_store.run_dir(run_id)
        in_dir = rdir / "input"
        src_dir = in_dir / "source"
        if src_dir.exists():
            import shutil

            shutil.rmtree(src_dir)
        src_dir.mkdir(parents=True, exist_ok=True)

        written_paths: list[str] = []
        for f in pack.files:
            clean_name = (
                f.filename.strip()
                .replace("\\", "/")
                .removeprefix("base/input/")
                .removeprefix("input/")
                .removeprefix("source/")
            )
            target = src_dir / clean_name
            target.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(target, f.content)
            written_paths.append(to_posix_rel(target, rdir))

        checks_md = "\n".join(f"- {chk}" for chk in checks_passed)
        integrity_md = "\n".join(f"- {n}" for n in pack.data_integrity_notes) if pack.data_integrity_notes else "- 已通过格式与结构一致性自动校验"
        files_md = "\n".join(f"- `{rel}`" for rel in written_paths)
        readme_full = (
            f"{pack.entry_readme.strip()}\n\n"
            f"## 真实性与可用性校验记录（AI 兜底构建）\n\n"
            f"- 依据标准 / 基准来源：{pack.origin_reference}\n"
            f"- 构建类型：`{pack.source_basis}`\n"
            f"- 许可说明：{pack.license}\n\n"
            f"### 输入文件清单\n\n{files_md}\n\n"
            f"### 数据一致性说明\n\n{integrity_md}\n\n"
            f"### 自动格式与语法校验结果\n\n{checks_md}\n"
        )
        atomic_write_text(in_dir / "README.md", readme_full)

        source_entry = SourceEntry(
            id="S1",
            title=pack.title.strip() or f"{state.question.subdomain} 可用基准输入包",
            origin_url=pack.origin_reference.strip() or "Verified deterministic benchmark input",
            version_or_release=f"ai-curated-verified ({pack.source_basis})",
            license=pack.license.strip() or "MIT / Verified Benchmark Input",
            description=(
                f"{pack.description.strip()} | 自动校验通过: {'; '.join(checks_passed)}"
            ).strip(" |"),
            is_synthetic=False,
        )
        manifest, errors, warnings = build_and_validate_source_manifest(
            rdir,
            sources=[source_entry],
            entry_files=["input/README.md"],
        )
        self.ctx.file_store.save_source_manifest(run_id, manifest)
        self.ctx.file_store.save_ai_artifact(
            run_id,
            "material_curation_response.json",
            pack.model_dump(mode="json"),
            round_no=state.current_round,
        )

        q_ctx.source_manifest = manifest
        q_ctx.input_files = [to_posix_rel(p, rdir) for p in list_files_recursive(in_dir)]
        self.ctx.file_store.save_question_context(run_id, q_ctx)

        state.question.validation_errors = errors
        state.question.warnings = warnings
        state.last_error = "; ".join(errors) if errors else None
        state.updated_at = utc_now_iso()
        self.ctx.repo.sync_run_state(state)
        self.ctx.repo.emit_event(
            run_id=run_id,
            round_no=state.current_round,
            event_type=EventType.MATERIALS_SOURCED,
            actor=actor,
            message=f"已由 AI 构建并通过格式校验 {len(written_paths)} 个可用输入文件（{source_entry.title}）",
            payload={
                "mode": "ai_curated_verified",
                "file_count": len(written_paths),
                "checks_passed": checks_passed,
            },
        )
        return {
            "run_id": run_id,
            "mode": "ai_curated_verified",
            "downloaded_count": len(written_paths),
            "source": source_entry.model_dump(mode="json"),
            "checks_passed": checks_passed,
            "validation_errors": errors,
        }

    def source_materials_online(
        self,
        run_id: str,
        *,
        custom_query: str = "",
        candidate: PublicSourceCandidate | None = None,
        allow_ai_fallback: bool = True,
        actor: str = "ai_sourcer",
    ) -> dict[str, Any]:
        """Search real public repositories/datasets online, download real files, and verify manifest.

        If no public repository/dataset yields usable files and `allow_ai_fallback=True` with a live AI
        provider configured, automatically falls back to `curate_materials_with_ai`.
        """
        state = self.ctx.file_store.load_state(run_id)
        if state.stage not in (RunStage.DRAFT, RunStage.NEXT_ROUND):
            raise StateTransitionError(
                f"当前阶段 '{state.stage.value}' 不允许覆盖原始素材目录。",
                current_stage=state.stage,
                allowed_actions=get_allowed_actions(state),
            )

        can_fallback = allow_ai_fallback and candidate is None and (
            self.ctx.config.ai.effective_provider("generation") != "manual"
            or self.ctx._ai_provider_override is not None
        )

        sourcer = self.ctx.get_material_sourcer()
        queries: list[str] = []
        chosen = candidate
        if chosen is None:
            queries, candidates = sourcer.search_candidates(
                domain=state.question.domain,
                subdomain=state.question.subdomain,
                title=state.title_slug,
                reference_id=state.question.reference_id,
                custom_query=custom_query,
            )
            if not candidates:
                if can_fallback:
                    return self.curate_materials_with_ai(
                        run_id, custom_guidance=custom_query, actor=actor
                    )
                msg = f"未能在公开数据源（GitHub / Zenodo）检索到可用真实素材（关键词：{', '.join(queries)}），请更换检索词、使用 AI 兜底构建或手动上传。"
                state.last_error = msg
                self.ctx.repo.sync_run_state(state)
                self.ctx.repo.emit_event(
                    run_id=run_id,
                    round_no=state.current_round,
                    event_type=EventType.ERROR,
                    actor=actor,
                    message=msg,
                )
                raise WorkbenchError(msg, error_code="ONLINE_SOURCING_EMPTY", status_code=404)
            chosen = candidates[0]

        rdir = self.ctx.file_store.run_dir(run_id)
        try:
            source_entry, downloaded = sourcer.download_candidate(chosen, run_dir=rdir)
        except Exception as exc:
            if can_fallback:
                return self.curate_materials_with_ai(
                    run_id, custom_guidance=custom_query, actor=actor
                )
            state.last_error = str(exc)
            self.ctx.repo.sync_run_state(state)
            self.ctx.repo.emit_event(
                run_id=run_id,
                round_no=state.current_round,
                event_type=EventType.ERROR,
                actor=actor,
                message=f"联网拉取素材失败: {exc}",
            )
            raise

        manifest, errors, warnings = build_and_validate_source_manifest(
            rdir,
            sources=[source_entry],
            entry_files=["input/README.md"],
        )
        self.ctx.file_store.save_source_manifest(run_id, manifest)

        q_ctx = self.ctx.file_store.load_question_context(run_id)
        q_ctx.source_manifest = manifest
        q_ctx.input_files = [to_posix_rel(p, rdir) for p in list_files_recursive(rdir / "input")]
        self.ctx.file_store.save_question_context(run_id, q_ctx)

        state.question.validation_errors = errors
        state.question.warnings = warnings
        state.last_error = "; ".join(errors) if errors else None
        state.updated_at = utc_now_iso()
        self.ctx.repo.sync_run_state(state)
        self.ctx.repo.emit_event(
            run_id=run_id,
            round_no=state.current_round,
            event_type=EventType.MATERIALS_SOURCED,
            actor=actor,
            message=f"已从 {chosen.provider} 联网拉取真实素材「{chosen.title}」（共 {len(downloaded)} 个文件，已核验 SHA-256）",
            payload={
                "provider": chosen.provider,
                "title": chosen.title,
                "origin_url": chosen.origin_url,
                "license": chosen.license,
                "downloaded_count": len(downloaded),
            },
        )
        return {
            "run_id": run_id,
            "queries": queries,
            "source": source_entry.model_dump(mode="json"),
            "downloaded_count": len(downloaded),
            "manifest": manifest.model_dump(mode="json"),
            "validation_errors": errors,
            "warnings": warnings,
        }

    def upload_input_materials(
        self,
        run_id: str,
        *,
        files: list[tuple[str, bytes]],
        source_title: str,
        origin_url: str,
        version_or_release: str = "",
        license_text: str = "",
        actor: str = "web",
    ) -> dict[str, Any]:
        """Save real files uploaded from browser into runs/<run_id>/input/ and verify source_manifest."""
        state = self.ctx.file_store.load_state(run_id)
        if state.stage not in (RunStage.DRAFT, RunStage.NEXT_ROUND):
            raise StateTransitionError(
                f"当前阶段 '{state.stage.value}' 不允许修改原始素材目录。",
                current_stage=state.stage,
                allowed_actions=get_allowed_actions(state),
            )
        if not files:
            raise WorkbenchError("请至少选择一个真实素材文件。", error_code="NO_FILES_UPLOADED")

        rdir = self.ctx.file_store.run_dir(run_id)
        in_dir = rdir / "input"
        in_dir.mkdir(parents=True, exist_ok=True)
        for fname, content in files:
            safe_name = Path(fname).name
            (in_dir / safe_name).write_bytes(content)

        # Auto-create factual README.md if user didn't upload one
        if not any(p.name.lower().startswith("readme") for p in list_files_recursive(in_dir)):
            file_lines = "\n".join(
                f"- `base/input/{Path(fn).name}`" for fn, _ in files
            )
            atomic_write_text(
                in_dir / "README.md",
                f"# 项目素材入口\n\n- 来源：{source_title}\n- 地址：{origin_url}\n- 许可：{license_text}\n\n## 文件清单\n\n{file_lines}\n",
            )

        from dogfood_workbench.domain.models import SourceEntry

        entry = SourceEntry(
            id="S1",
            title=source_title.strip() or "用户上传真实项目素材",
            origin_url=origin_url.strip(),
            version_or_release=version_or_release.strip(),
            license=license_text.strip(),
            is_synthetic=False,
        )
        manifest, errors, warnings = build_and_validate_source_manifest(
            rdir, sources=[entry], entry_files=["input/README.md"]
        )
        self.ctx.file_store.save_source_manifest(run_id, manifest)

        q_ctx = self.ctx.file_store.load_question_context(run_id)
        q_ctx.source_manifest = manifest
        q_ctx.input_files = [to_posix_rel(p, rdir) for p in list_files_recursive(in_dir)]
        self.ctx.file_store.save_question_context(run_id, q_ctx)

        state.question.validation_errors = errors
        state.question.warnings = warnings
        state.last_error = "; ".join(errors) if errors else None
        state.updated_at = utc_now_iso()
        self.ctx.repo.sync_run_state(state)
        self.ctx.repo.emit_event(
            run_id=run_id,
            round_no=state.current_round,
            event_type=EventType.MATERIALS_SOURCED,
            actor=actor,
            message=f"已上传 {len(files)} 个真实素材文件并更新来源清单",
            payload={"file_count": len(files), "validation_errors": errors},
        )
        return {"manifest": manifest.model_dump(mode="json"), "validation_errors": errors, "warnings": warnings}

    def run_batch_ai_pipeline(
        self,
        run_ids: list[str],
        *,
        auto_source: bool = True,
        auto_generate: bool = True,
        auto_fix_warnings: bool = True,
        auto_approve_and_export: bool = False,
        difficulty_level: str | None = None,
        custom_instructions: str | None = None,
        concurrency: int | None = None,
        actor: str = "batch_ai",
    ) -> list[dict[str, Any]]:
        """Run online material sourcing, AI generation, optional 1-pass warning auto-fix,
        and strict 0-warning auto-approve + Doubao package export with controllable concurrency.
        """
        from concurrent.futures import ThreadPoolExecutor

        def _process_one(rid: str) -> dict[str, Any]:
            item_res: dict[str, Any] = {
                "run_id": rid,
                "sourced": False,
                "generated": False,
                "auto_fixed": False,
                "approved_and_exported": False,
                "status": "ok",
                "error": None,
            }
            try:
                if auto_source:
                    manifest = self.ctx.file_store.load_source_manifest(rid)
                    if not manifest.provenance_verified:
                        self.source_materials_online(rid, actor=actor)
                        item_res["sourced"] = True
                if auto_generate:
                    gen = self.generate_question(
                        rid,
                        difficulty_level=difficulty_level,
                        custom_instructions=custom_instructions,
                        actor=actor,
                    )
                    item_res["generated"] = True
                    item_res["generation_status"] = gen.get("status")

                    # Optional 1-pass automatic warning remediation when warnings/errors remain
                    if (
                        auto_fix_warnings
                        and gen.get("status") == "generated"
                        and (gen.get("validation_errors") or gen.get("warnings"))
                    ):
                        fixed = self.regenerate_from_warnings(
                            rid,
                            fix_materials="auto",
                            difficulty_level=difficulty_level,
                            custom_instructions=custom_instructions,
                            actor=actor,
                        )
                        item_res["auto_fixed"] = True
                        gen = fixed

                    # Strict 0-error AND 0-warning gate before auto-approving & exporting Doubao package
                    if (
                        auto_approve_and_export
                        and gen.get("status") == "generated"
                        and not (gen.get("validation_errors") or [])
                        and not (gen.get("warnings") or [])
                    ):
                        self.approve_question(rid, actor=f"{actor}:auto")
                        self.export_doubao_package(rid, actor=f"{actor}:auto")
                        item_res["approved_and_exported"] = True
            except Exception as exc:
                item_res["status"] = "error"
                item_res["error"] = str(exc)
            return item_res

        raw_workers = concurrency if concurrency is not None else self.ctx.config.ai.batch_concurrency
        workers = max(1, min(10, int(raw_workers or 1)))
        if workers == 1 or len(run_ids) <= 1:
            return [_process_one(rid) for rid in run_ids]

        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="dogfood-batch") as pool:
            futures = [pool.submit(_process_one, rid) for rid in run_ids]
            return [f.result() for f in futures]

    def batch_approve_and_export_doubao(
        self,
        run_ids: list[str],
        *,
        require_zero_warnings: bool = True,
        actor: str = "web",
    ) -> dict[str, Any]:
        """Batch-approve eligible draft runs (strictly requiring 0 warnings when enabled) and export Doubao packages."""
        succeeded: list[dict[str, Any]] = []
        skipped: list[dict[str, str]] = []
        for rid in run_ids:
            try:
                state = self.ctx.file_store.load_state(rid)
                if state.stage == RunStage.AWAITING_USER_EXECUTION:
                    skipped.append({"run_id": rid, "reason": "已导出豆包执行包，可直接执行"})
                    continue
                if state.stage in (RunStage.DRAFT, RunStage.NEXT_ROUND):
                    if state.question.validation_errors:
                        skipped.append(
                            {
                                "run_id": rid,
                                "reason": f"存在 {len(state.question.validation_errors)} 项阻塞校验错误",
                            }
                        )
                        continue
                    if require_zero_warnings and state.question.warnings:
                        skipped.append(
                            {
                                "run_id": rid,
                                "reason": f"仍有 {len(state.question.warnings)} 条告警，未满足 0 警告自动确认条件",
                            }
                        )
                        continue
                    self.approve_question(rid, actor=actor)
                    exp = self.export_doubao_package(rid, actor=actor)
                    succeeded.append({"run_id": rid, "round": state.current_round, "package_path": exp.get("package_path")})
                elif state.stage == RunStage.READY_FOR_DOUBAO:
                    exp = self.export_doubao_package(rid, actor=actor)
                    succeeded.append({"run_id": rid, "round": state.current_round, "package_path": exp.get("package_path")})
                else:
                    skipped.append({"run_id": rid, "reason": f"当前阶段 '{state.stage.value}' 无需确认导出"})
            except Exception as exc:
                skipped.append({"run_id": rid, "reason": str(exc)})
        return {"succeeded": succeeded, "skipped": skipped}

    # ------------------------------------------------------------------ 3. AI Question Generation & Approval

    def generate_question(
        self,
        run_id: str,
        *,
        manual_export: bool = False,
        manual_import_data: dict[str, Any] | None = None,
        difficulty_level: str | None = None,
        custom_instructions: str | None = None,
        actor: str = "cli",
    ) -> dict[str, Any]:
        state = self.ctx.file_store.load_state(run_id)
        if state.stage not in (RunStage.DRAFT, RunStage.NEXT_ROUND, RunStage.READY_FOR_DOUBAO):
            raise StateTransitionError(
                f"当前阶段 '{state.stage.value}' 不允许重新生成题目。",
                current_stage=state.stage,
                allowed_actions=get_allowed_actions(state),
            )

        rdir = self.ctx.file_store.run_dir(run_id)
        q_ctx = self.ctx.file_store.load_question_context(run_id)
        q_ctx.round_no = state.current_round
        manifest = self.ctx.file_store.load_source_manifest(run_id)
        q_ctx.source_manifest = manifest

        # Apply difficulty profile & custom instructions (per-call override > workspace default)
        eff_level = difficulty_level.strip().lower() if difficulty_level else self.ctx.config.ai.difficulty_level
        profile = get_difficulty_profile(eff_level)
        eff_custom = (
            custom_instructions.strip()
            if custom_instructions is not None
            else (q_ctx.custom_instructions or self.ctx.config.ai.custom_generation_instructions).strip()
        )
        q_ctx.difficulty_level = profile["level"]
        q_ctx.difficulty_target = profile["target_duration"]
        q_ctx.custom_instructions = eff_custom
        self.ctx.file_store.save_question_context(run_id, q_ctx)

        # Include revision context & structured difficulty profile for AI generation
        cur_round = state.get_round(state.current_round)
        request_payload = q_ctx.model_dump(mode="json")
        request_payload["difficulty_profile"] = profile
        if cur_round.revision is not None:
            rev_payload = cur_round.revision.model_dump(mode="json")
            first_q = self.ctx.file_store.load_round_question_text(run_id, 1).strip()
            prev_q = self.ctx.file_store.load_round_question_text(
                run_id, cur_round.revision.from_round
            ).strip()
            prev_chk = self.ctx.file_store.load_round_checklist(
                run_id, cur_round.revision.from_round
            )
            if first_q:
                rev_payload["first_round_question_md"] = first_q
            if prev_q:
                rev_payload["previous_question_md"] = prev_q
            if prev_chk:
                rev_payload["previous_checklist"] = [c.model_dump(mode="json") for c in prev_chk]
            prev_rev_obj = self.ctx.file_store.load_execution_review(
                run_id, cur_round.revision.from_round
            )
            if prev_rev_obj is not None:
                rev_payload["previous_failed_details"] = [
                    {
                        "id": c.id,
                        "requirement": c.requirement,
                        "status": (c.final_status or c.ai_status or CheckResult.PENDING).value,
                        "observed_value": c.observed_value,
                        "evidence_path": c.evidence_path,
                        "reason": c.reason,
                    }
                    for c in prev_rev_obj.checklist_results
                    if (c.final_status or c.ai_status) != CheckResult.PASS
                ]
                if prev_rev_obj.vote_reason:
                    rev_payload["previous_vote_reason"] = prev_rev_obj.vote_reason
                if prev_rev_obj.revision_suggestions:
                    rev_payload["previous_revision_suggestions"] = prev_rev_obj.revision_suggestions
            request_payload["previous_round_revision"] = rev_payload
        self.ctx.file_store.save_ai_artifact(
            run_id, "generation_request.json", request_payload, round_no=state.current_round
        )

        if manual_import_data is not None:
            raw_resp = manual_import_data
        else:
            provider = self.ctx.get_ai_provider(
                run_id=run_id, round_no=state.current_round, task="generation", force_manual=manual_export
            )
            try:
                raw_resp = provider.generate_question(request_payload)
            except ManualAIResponseRequired as exc:
                self.ctx.repo.emit_event(
                    run_id=run_id,
                    round_no=state.current_round,
                    event_type=EventType.QUESTION_GENERATED,
                    actor=actor,
                    message="已导出离线 AI 出题提示词，等待导入 JSON 响应",
                    payload={"manual_prompt_path": exc.prompt_path, "import_hint": exc.import_hint},
                )
                return {
                    "status": "manual_prompt_exported",
                    "prompt_path": exc.prompt_path,
                    "import_hint": exc.import_hint,
                }
            except Exception as exc:
                state.ai_question_status = AIQuestionStatus.FAILED
                state.last_error = str(exc)
                self.ctx.repo.sync_run_state(state)
                self.ctx.repo.emit_event(
                    run_id=run_id,
                    round_no=state.current_round,
                    event_type=EventType.ERROR,
                    actor=actor,
                    message=f"AI 出题失败: {exc}",
                )
                raise

        try:
            parsed = AIGenerationResponse.model_validate(raw_resp)
        except Exception as exc:
            state.ai_question_status = AIQuestionStatus.FAILED
            state.last_error = f"AI 出题返回格式不符合结构化要求: {exc}"
            self.ctx.repo.sync_run_state(state)
            self.ctx.repo.emit_event(
                run_id=run_id,
                round_no=state.current_round,
                event_type=EventType.ERROR,
                actor=actor,
                message=state.last_error,
            )
            raise WorkbenchError(
                state.last_error,
                error_code="AI_RESPONSE_SCHEMA_INVALID",
                status_code=502,
            ) from exc
        parsed.question = normalize_question_single_line(parsed.question)
        self.ctx.file_store.save_ai_artifact(
            run_id,
            "generation_response.json",
            parsed.model_dump(mode="json"),
            round_no=state.current_round,
        )
        self.ctx.file_store.save_question_and_checklist(
            run_id, parsed.question, parsed.checklist, round_no=state.current_round
        )

        all_claims = self.ctx.repo.list_claims()
        claim_exists = self.ctx.repo.get_claim(state.question.reference_id) is not None
        errors, warnings = validate_question_and_checklist(
            run_dir=rdir,
            reference_id=state.question.reference_id,
            claim_exists=claim_exists,
            has_claim_catalog=bool(all_claims),
            question_md=parsed.question,
            checklist=parsed.checklist,
            manifest=manifest,
            ai_warnings=parsed.warnings,
        )

        if parsed.reference_change:
            state.question.reference_change = parsed.reference_change
        state.question.validation_errors = errors
        state.question.warnings = warnings
        state.question.approved = False
        state.question.approved_by = None
        state.question.approved_at = None
        state.ai_question_status = (
            AIQuestionStatus.WARNING if (errors or parsed.warnings) else AIQuestionStatus.GENERATED
        )
        state.last_error = "; ".join(errors) if errors else None
        if state.stage != RunStage.DRAFT:
            transition_state(
                state,
                RunStage.DRAFT,
                event=EventType.QUESTION_GENERATED.value,
                actor=actor,
                note="重新生成题目回到 draft 等待确认",
            )
        else:
            state.updated_at = utc_now_iso()

        self.ctx.repo.sync_run_state(state)
        self.ctx.repo.emit_event(
            run_id=run_id,
            round_no=state.current_round,
            event_type=EventType.QUESTION_GENERATED,
            actor=actor,
            message=(
                f"AI 出题完成（{len(parsed.checklist)} 条 Checklist）"
                + (f"，发现 {len(errors)} 项阻塞校验错误" if errors else "，确定性校验通过")
            ),
            payload={
                "checklist_count": len(parsed.checklist),
                "validation_errors": errors,
                "warnings": warnings,
            },
        )
        return {
            "status": "generated",
            "state": state.model_dump(mode="json"),
            "validation_errors": errors,
            "warnings": warnings,
        }

    def regenerate_from_warnings(
        self,
        run_id: str,
        *,
        fix_materials: str = "auto",
        difficulty_level: str | None = None,
        custom_instructions: str | None = None,
        actor: str = "web",
    ) -> dict[str, Any]:
        """Targeted regeneration addressing the current run's warnings / validation errors.

        - `fix_materials="none"`: keeps existing input files, passes prior warnings as explicit fix instructions.
        - `fix_materials="curate_ai"`: rebuilds verified usable input files via AI using the warnings, then regenerates.
        - `fix_materials="auto"`: rebuilds input files via AI only when warnings/manifest indicate missing or broken
          substantive input materials, then regenerates the question cleanly.
        """
        state = self.ctx.file_store.load_state(run_id)
        if state.stage not in (RunStage.DRAFT, RunStage.NEXT_ROUND, RunStage.READY_FOR_DOUBAO):
            raise StateTransitionError(
                f"当前阶段 '{state.stage.value}' 不允许针对警告重新出题。",
                current_stage=state.stage,
                allowed_actions=get_allowed_actions(state),
            )

        prev_warnings = list(state.question.warnings)
        prev_errors = list(state.question.validation_errors)
        all_issues = prev_errors + prev_warnings
        issues_blob = "\n".join(all_issues)

        manifest = self.ctx.file_store.load_source_manifest(run_id)
        material_defect_markers = (
            "实质性缺失",
            "残缺",
            "缺少任何",
            "缺少实际",
            "缺少现成",
            "仅包含",
            "均未拉取",
            "来源清单未通过核验",
            "输入目录 input/ 为空",
        )
        should_remediate_materials = False
        if fix_materials == "curate_ai":
            should_remediate_materials = True
        elif fix_materials == "auto":
            should_remediate_materials = (not manifest.provenance_verified) or any(
                m in issues_blob for m in material_defect_markers
            )

        remediated = False
        if should_remediate_materials:
            mat_guidance_parts = [
                f"需要解决以下上一版输入素材告警，构建完整、语法合法、可直接运行的真实可用输入包：{issues_blob[:800]}"
                if issues_blob
                else f"为 {state.question.domain}/{state.question.subdomain} 构建完整可用且格式校验通过的输入包"
            ]
            if custom_instructions and custom_instructions.strip():
                mat_guidance_parts.append(f"额外要求：{custom_instructions.strip()}")
            self.curate_materials_with_ai(
                run_id,
                custom_guidance="\n".join(mat_guidance_parts),
                actor=actor,
            )
            remediated = True

        # Compose explicit remediation instructions for question regeneration
        fix_lines: list[str] = []
        if all_issues:
            bullets = "\n".join(f"- {item}" for item in all_issues[:8])
            fix_lines.append(
                "【针对上一版题目的警告/错误进行定向修复】请基于当前工作区 input/ 中现有真实文件重新出题，"
                "彻底消除以下问题，严格只使用当前目录下的相对路径（不含本机绝对路径或 base/ 前缀），确保输出高质量、0 告警的题目与 Checklist：\n"
                + bullets
            )
        if custom_instructions and custom_instructions.strip():
            fix_lines.append(f"【用户补充要求】{custom_instructions.strip()}")

        merged_instr = "\n\n".join(fix_lines) if fix_lines else (custom_instructions or "")
        gen_res = self.generate_question(
            run_id,
            difficulty_level=difficulty_level,
            custom_instructions=merged_instr,
            actor=actor,
        )
        return {
            **gen_res,
            "run_id": run_id,
            "materials_remediated": remediated,
            "previous_issues_count": len(all_issues),
        }

    def batch_regenerate_from_warnings(
        self,
        run_ids: list[str],
        *,
        fix_materials: str = "auto",
        difficulty_level: str | None = None,
        custom_instructions: str | None = None,
        concurrency: int | None = None,
        actor: str = "batch_fix",
    ) -> list[dict[str, Any]]:
        """Concurrently run targeted warning-based regeneration across multiple runs."""
        from concurrent.futures import ThreadPoolExecutor

        def _fix_one(rid: str) -> dict[str, Any]:
            try:
                res = self.regenerate_from_warnings(
                    rid,
                    fix_materials=fix_materials,
                    difficulty_level=difficulty_level,
                    custom_instructions=custom_instructions,
                    actor=actor,
                )
                return {
                    "run_id": rid,
                    "status": "ok",
                    "materials_remediated": res.get("materials_remediated", False),
                    "warnings_remaining": len(res.get("warnings") or []),
                    "errors_remaining": len(res.get("validation_errors") or []),
                }
            except Exception as exc:
                return {"run_id": rid, "status": "error", "error": str(exc)}

        raw_workers = concurrency if concurrency is not None else self.ctx.config.ai.batch_concurrency
        workers = max(1, min(10, int(raw_workers or 1)))
        if workers == 1 or len(run_ids) <= 1:
            return [_fix_one(rid) for rid in run_ids]

        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="dogfood-fixwarn") as pool:
            futures = [pool.submit(_fix_one, rid) for rid in run_ids]
            return [f.result() for f in futures]

    def approve_question(self, run_id: str, *, actor: str = "annotator") -> RunState:
        state = self.ctx.file_store.load_state(run_id)
        if state.stage not in (RunStage.DRAFT, RunStage.NEXT_ROUND):
            raise StateTransitionError(
                f"当前阶段 '{state.stage.value}' 无法执行题目确认。",
                current_stage=state.stage,
                target_stage=RunStage.READY_FOR_DOUBAO,
                allowed_actions=get_allowed_actions(state),
            )

        rdir = self.ctx.file_store.run_dir(run_id)
        question_md = self.ctx.file_store.load_question_text(run_id)
        checklist = self.ctx.file_store.load_checklist(run_id)
        manifest = self.ctx.file_store.load_source_manifest(run_id)
        all_claims = self.ctx.repo.list_claims()
        claim_exists = self.ctx.repo.get_claim(state.question.reference_id) is not None

        errors, warnings = validate_question_and_checklist(
            run_dir=rdir,
            reference_id=state.question.reference_id,
            claim_exists=claim_exists,
            has_claim_catalog=bool(all_claims),
            question_md=question_md,
            checklist=checklist,
            manifest=manifest,
            ai_warnings=state.question.warnings,
        )
        state.question.validation_errors = errors
        state.question.warnings = warnings

        if errors:
            state.ai_question_status = AIQuestionStatus.WARNING
            state.last_error = "; ".join(errors)
            self.ctx.repo.sync_run_state(state)
            self.ctx.repo.emit_event(
                run_id=run_id,
                round_no=state.current_round,
                event_type=EventType.ERROR,
                actor=actor,
                message="题目未通过确定性校验，阻止进入豆包执行",
                payload={"validation_errors": errors},
            )
            raise WorkbenchError(
                "题目未通过确定性校验，已阻止进入豆包执行：\n- " + "\n- ".join(errors),
                error_code="QUESTION_VALIDATION_FAILED",
                status_code=400,
                details={"validation_errors": errors},
            )

        now = utc_now_iso()
        state.question.approved = True
        state.question.approved_by = actor
        state.question.approved_at = now
        state.ai_question_status = AIQuestionStatus.APPROVED
        state.last_error = None
        transition_state(
            state,
            RunStage.READY_FOR_DOUBAO,
            event=EventType.QUESTION_APPROVED.value,
            actor=actor,
            note=f"Round {state.current_round} question approved",
        )
        self.ctx.repo.sync_run_state(state)
        self.ctx.repo.emit_event(
            run_id=run_id,
            round_no=state.current_round,
            event_type=EventType.QUESTION_APPROVED,
            actor=actor,
            message=f"题目已由 {actor} 确认，可导出豆包执行包",
        )
        return state

    # ------------------------------------------------------------------ 4. Doubao Export & Import

    def export_doubao_package(
        self, run_id: str, *, round_no: int | None = None, actor: str = "cli"
    ) -> dict[str, Any]:
        state = self.ctx.file_store.load_state(run_id)
        target_round = round_no if round_no is not None else state.current_round
        if target_round != state.current_round:
            raise WorkbenchError(
                f"只能导出当前轮次（round {state.current_round}），收到 round {target_round}。",
                error_code="ROUND_MISMATCH",
                status_code=400,
            )
        if state.stage != RunStage.READY_FOR_DOUBAO:
            raise StateTransitionError(
                f"当前阶段 '{state.stage.value}' 不能导出豆包执行包，请先确认题目。",
                current_stage=state.stage,
                target_stage=RunStage.AWAITING_USER_EXECUTION,
                allowed_actions=get_allowed_actions(state),
            )

        rdir = self.ctx.file_store.run_dir(run_id)
        rnd_dir = self.ctx.file_store.init_round_dirs(run_id, target_round)
        staged_input = self.ctx.file_store.stage_isolated_round_input(run_id, target_round)
        if target_round >= 2:
            self.ctx.file_store.stage_external_round_workspace(run_id, target_round)

        question_md = self.ctx.file_store.load_question_text(run_id)
        checklist = self.ctx.file_store.load_checklist(run_id)
        # Freeze per-round question & checklist snapshots inside rounds/round-<N>/
        self.ctx.file_store.save_question_and_checklist(
            run_id, question_md, checklist, round_no=target_round
        )
        checklist_json = json.dumps([c.model_dump(mode="json") for c in checklist], ensure_ascii=False, indent=2)

        q_hash = sha256_text(question_md)
        c_hash = sha256_text(checklist_json)

        rnd = state.get_round(target_round)
        rnd.question_sha256 = q_hash
        rnd.checklist_sha256 = c_hash

        import_cmd = (
            f"dogfood doubao import {run_id} --round {target_round} "
            f"--output-dir <你的豆包输出目录> --feedback <feedback_raw.txt> "
            f"--result <doubao_result.md> --screenshots <截图目录>"
        )

        checklist_lines = "\n".join(
            f"- **{c.id}**: {c.requirement}\n  - 验证方式：{c.verification_method}\n  - 所需证据：{c.evidence_required}"
            for c in checklist
        )
        package_md = f"""# 豆包人工执行包 — {rnd.doubao_project_name}

- Run ID: `{run_id}`
- 轮次: Round {target_round} / {MAX_ROUNDS}
- 建议豆包项目名: `{rnd.doubao_project_name}`
- **豆包中直接选定的工作目录**: `{rnd_dir}`（该目录下直接包含 `input/` 与 `output/`，选定后题面里的相对路径可直接定位）
- 隔离只读输入目录: `{staged_input}`
- 本轮输出归档目录: `{rnd_dir / 'output'}`

## 手动执行操作清单（PRD §5.4）

1. 在豆包新建独立项目和会话（项目名建议使用 `{rnd.doubao_project_name}`）。
2. 选择 **本地电脑**、模型（如豆包 2.1 Pro）、思考强度 **高** 并授权项目目录权限。
3. 首条消息输入 `/操作电脑` 选中蓝色技能标识后，**将下方完整题目直接粘贴在同一条消息中发送**。
4. 执行完成后收集：
   - 完整产物目录
   - 运行过程截图 / 验收证据截图
   - 豆包最终回复全文（保存为 `doubao_result.md`）
   - 从最终回复「更多 → 反馈与举报」复制的完整原始文本（含 `https://www.doubao.com/thread/...` 与 `日志 ID: ...`，保存为 `feedback_raw.txt`）
5. 导入结果命令：

```bash
{import_cmd}
```

## 完整题目（直接粘贴给豆包）

{question_md.strip()}

## 本轮 Checklist

{checklist_lines}
"""
        pkg_path = rnd_dir / "doubao_package.md"
        atomic_write_text(pkg_path, package_md)
        rnd.doubao_package_path = to_posix_rel(pkg_path, rdir)

        # Also snapshot round_meta.json
        atomic_write_json(
            rnd_dir / "round_meta.json",
            {
                "run_id": run_id,
                "round": target_round,
                "doubao_project_name": rnd.doubao_project_name,
                "question_sha256": q_hash,
                "checklist_sha256": c_hash,
                "exported_at": utc_now_iso(),
            },
        )

        state.doubao_status = DoubaoStatus.WAITING
        state.last_error = None
        transition_state(
            state,
            RunStage.AWAITING_USER_EXECUTION,
            event=EventType.DOUBAO_WAITING.value,
            actor=actor,
            note=f"Exported Doubao package for round {target_round}",
        )
        self.ctx.repo.sync_run_state(state)
        self.ctx.repo.emit_event(
            run_id=run_id,
            round_no=target_round,
            event_type=EventType.DOUBAO_WAITING,
            actor=actor,
            message=f"Round {target_round} 执行包已导出，等待用户在豆包中手动执行",
            payload={
                "package_path": rnd.doubao_package_path,
                "input_dir": str(staged_input),
                "output_dir": str(rnd_dir / "output"),
                "import_command": import_cmd,
            },
        )
        return {
            "run_id": run_id,
            "round": target_round,
            "doubao_project_name": rnd.doubao_project_name,
            "package_path": str(pkg_path),
            "input_dir": str(staged_input),
            "output_dir": str(rnd_dir / "output"),
            "import_command": import_cmd,
            "question": question_md,
            "checklist": [c.model_dump(mode="json") for c in checklist],
        }

    def import_doubao_result(
        self,
        run_id: str,
        *,
        round_no: int,
        output_dir: Path | None = None,
        feedback_raw_text: str | None = None,
        feedback_raw_file: Path | None = None,
        doubao_result_text: str | None = None,
        doubao_result_file: Path | None = None,
        screenshots_dir: Path | None = None,
        missing_feedback_reason: str | None = None,
        work_duration_seconds: int | None = None,
        manual_timeout_stop: bool = False,
        timeout_note: str = "",
        actor: str = "cli",
    ) -> RunState:
        state = self.ctx.file_store.load_state(run_id)
        if round_no != state.current_round:
            raise WorkbenchError(
                f"只能导入当前轮次（round {state.current_round}），收到 round {round_no}。",
                error_code="ROUND_MISMATCH",
                status_code=400,
            )
        if state.stage not in (RunStage.AWAITING_USER_EXECUTION, RunStage.PENDING_VERIFICATION):
            raise StateTransitionError(
                f"当前阶段 '{state.stage.value}' 不允许导入豆包结果。",
                current_stage=state.stage,
                target_stage=RunStage.READY_FOR_REVIEW,
                allowed_actions=get_allowed_actions(state),
            )

        rdir = self.ctx.file_store.run_dir(run_id)
        rnd_dir = self.ctx.file_store.init_round_dirs(run_id, round_no)
        target_output = rnd_dir / "output"
        target_screenshots = rnd_dir / "screenshots"

        # Resolve output directory:
        # 1) Explicit output_dir provided by user
        # 2) Existing files already in rounds/round-N/output
        # 3) Auto-detect Doubao outputs placed in rounds/round-N/base/output, <run_dir>/output, or <run_dir>/base/output
        if output_dir is not None:
            src_output = output_dir.expanduser().resolve()
            if src_output != target_output.resolve():
                if not src_output.exists() or not src_output.is_dir():
                    raise WorkbenchError(
                        f"指定的产物目录不存在：{src_output}",
                        error_code="OUTPUT_DIR_NOT_FOUND",
                        status_code=400,
                    )
                copy_tree_clean(src_output, target_output)
        elif not list_files_recursive(target_output):
            # Round 1 may write into top-level <run_dir>/output;
            # Round 2/3 strictly read from sibling runs/<run_id>-r<N>/output or rounds/round-N/base/output
            # so they can NEVER accidentally inherit Round 1's stale outputs!
            ext_ws = self.ctx.file_store.doubao_workspace_dir(run_id, round_no)
            auto_candidates: tuple[Path, ...] = (
                (rnd_dir / "base" / "output", rdir / "output", rdir / "base" / "output")
                if round_no == 1
                else (
                    ext_ws / "output",
                    ext_ws / "base" / "output",
                    rnd_dir / "base" / "output",
                )
            )
            for auto_cand in auto_candidates:
                if auto_cand.exists() and auto_cand.is_dir() and list_files_recursive(auto_cand):
                    copy_tree_clean(auto_cand, target_output)
                    break

        if screenshots_dir is not None:
            src_shots = screenshots_dir.expanduser().resolve()
            if src_shots.exists() and src_shots.is_dir() and src_shots != target_screenshots.resolve():
                copy_tree_clean(src_shots, target_screenshots)

        # Resolve feedback_raw.txt
        fb_path = rnd_dir / "feedback_raw.txt"
        if feedback_raw_text is not None:
            raw_fb = feedback_raw_text
        elif feedback_raw_file is not None:
            fb_src = feedback_raw_file.expanduser().resolve()
            if not fb_src.exists():
                raise WorkbenchError(f"反馈文件不存在：{fb_src}", error_code="FEEDBACK_NOT_FOUND")
            raw_fb = fb_src.read_text(encoding="utf-8")
        elif fb_path.exists():
            raw_fb = fb_path.read_text(encoding="utf-8")
        else:
            raw_fb = ""

        # Resolve doubao_result.md
        res_path = rnd_dir / "doubao_result.md"
        if doubao_result_text is not None:
            atomic_write_text(res_path, doubao_result_text)
        elif doubao_result_file is not None:
            r_src = doubao_result_file.expanduser().resolve()
            if not r_src.exists():
                raise WorkbenchError(f"豆包回复文件不存在：{r_src}", error_code="RESULT_NOT_FOUND")
            atomic_write_text(res_path, r_src.read_text(encoding="utf-8"))

        question_md = self.ctx.file_store.load_round_question_text(run_id, round_no)
        checklist = self.ctx.file_store.load_round_checklist(run_id, round_no)
        checklist_json = json.dumps([c.model_dump(mode="json") for c in checklist], ensure_ascii=False, indent=2)

        rnd = state.get_round(round_no)
        prev_output_dirs = [
            self.ctx.file_store.round_dir(run_id, prev) / "output"
            for prev in range(1, round_no)
        ]

        parsed, errors, warnings = validate_round_import(
            output_dir=target_output,
            feedback_raw_text=raw_fb,
            missing_feedback_reason=missing_feedback_reason,
            expected_question_sha256=rnd.question_sha256,
            current_question_sha256=sha256_text(question_md),
            expected_checklist_sha256=rnd.checklist_sha256,
            current_checklist_sha256=sha256_text(checklist_json),
            previous_round_output_dirs=prev_output_dirs,
            allow_empty_output=manual_timeout_stop,
        )

        # Duplicate log_id guard across runs/rounds
        if parsed.log_id:
            existing = self.ctx.repo.find_round_by_log_id(parsed.log_id)
            if existing and not (existing["run_id"] == run_id and existing["round_no"] == round_no):
                errors.append(
                    f"日志 ID '{parsed.log_id}' 已被 {existing['run_id']} round-{existing['round_no']} 使用，同一日志 ID 只能对应一条记录。"
                )

        if errors:
            state.doubao_status = DoubaoStatus.ERROR
            state.last_error = "; ".join(errors)
            self.ctx.repo.sync_run_state(state)
            self.ctx.repo.emit_event(
                run_id=run_id,
                round_no=round_no,
                event_type=EventType.ERROR,
                actor=actor,
                message="豆包结果导入校验失败",
                payload={"errors": errors, "warnings": warnings},
            )
            raise WorkbenchError(
                "豆包结果导入校验失败：\n- " + "\n- ".join(errors),
                error_code="IMPORT_VALIDATION_FAILED",
                status_code=400,
                details={"errors": errors, "warnings": warnings},
            )

        # Save feedback_raw.txt
        atomic_write_text(fb_path, raw_fb)

        now = utc_now_iso()
        rnd.doubao.log_id = parsed.log_id
        rnd.doubao.share_link = parsed.share_link
        rnd.doubao.feedback_raw_path = to_posix_rel(fb_path, rdir)
        rnd.doubao.feedback_parse_warning = (
            missing_feedback_reason or ("; ".join(warnings) if warnings else None)
        )
        rnd.doubao.doubao_result_path = to_posix_rel(res_path, rdir) if res_path.exists() else None
        rnd.doubao.output_dir = to_posix_rel(target_output, rdir)
        rnd.doubao.screenshots_dir = to_posix_rel(target_screenshots, rdir)
        eff_dur = work_duration_seconds if work_duration_seconds is not None else parsed.work_duration_seconds
        if manual_timeout_stop:
            rnd.doubao.work_duration_seconds = max(int(eff_dur or 0), 3600)
            rnd.doubao.duration_status = "timeout_manual_stop"
        else:
            rnd.doubao.work_duration_seconds = eff_dur
            rnd.doubao.duration_status = "verified" if eff_dur is not None else "unverified"
        rnd.doubao.imported_at = now

        # Enforce PRD §5.8 first_round_log_id invariant
        if round_no == 1 and parsed.log_id:
            state.first_round_log_id = parsed.log_id
            rnd.feishu.origin_id = ""
        elif round_no > 1:
            rnd.feishu.origin_id = state.first_round_log_id or ""

        state.doubao_status = DoubaoStatus.IMPORTED
        state.ai_review_status = AIReviewStatus.PENDING
        state.last_error = None
        transition_state(
            state,
            RunStage.READY_FOR_REVIEW,
            event=EventType.DOUBAO_RESULT_IMPORTED.value,
            actor=actor,
            note=(
                f"Imported round {round_no} timeout-stopped run (log_id={parsed.log_id or 'missing'})"
                if manual_timeout_stop
                else f"Imported round {round_no} outputs (log_id={parsed.log_id or 'missing'})"
            ),
        )
        self.ctx.repo.sync_run_state(state)
        self.ctx.repo.emit_event(
            run_id=run_id,
            round_no=round_no,
            event_type=EventType.DOUBAO_RESULT_IMPORTED,
            actor=actor,
            message=(
                f"已按运行超 1 小时手动停止保存 Round {round_no} 反馈（日志 ID: {parsed.log_id or '缺失已说明'}）"
                if manual_timeout_stop
                else f"已导入 Round {round_no} 产物与反馈（日志 ID: {parsed.log_id or '缺失已说明'}）"
            ),
            payload={
                "log_id": parsed.log_id,
                "share_link": parsed.share_link,
                "manual_timeout_stop": manual_timeout_stop,
                "warnings": warnings,
            },
        )

        if manual_timeout_stop:
            note_clean = sanitize_qc_text(timeout_note)
            reason_text = (
                f"运行时长超过 1 小时，已手动停止执行，未在规定时间内完成交付（{note_clean}）。"
                if note_clean
                else "运行时长超过 1 小时，已手动停止执行，未在规定时间内完成交付。"
            )
            merged_items = [
                MergedChecklistItemResult(
                    id=c.id,
                    requirement=c.requirement,
                    verification_method=c.verification_method,
                    evidence_required=c.evidence_required,
                    auto_status=CheckResult.FAILED,
                    auto_detail="运行超 1 小时手动停止",
                    ai_status=CheckResult.FAILED,
                    final_status=CheckResult.FAILED,
                    observed_value="未完成（运行时长超过 1 小时手动停止）",
                    evidence_path="",
                    reason=reason_text,
                    is_overridden=False,
                )
                for c in checklist
            ]
            exec_review = ExecutionReview(
                run_id=run_id,
                round_no=round_no,
                auto_check_passed=False,
                ai_overall_result=CheckResult.FAILED,
                final_overall_result=CheckResult.FAILED,
                user_vote=UserVote.DISLIKE,
                vote_reason=reason_text,
                confirmed=False,
                confirmed_by=actor,
                evidence_gaps=[],
                revision_suggestions=["题面存在耗时过长步骤，建议下一轮基于首轮原题小幅精简并适度降低难度。"],
                checklist_results=merged_items,
                overrides=[],
            )
            rev_path = self.ctx.file_store.save_execution_review(run_id, round_no, exec_review)
            rnd.review.execution_review_path = to_posix_rel(rev_path, rdir)
            rnd.review.ai_overall_result = CheckResult.FAILED
            rnd.review.overall_result = CheckResult.FAILED
            self.ctx.repo.sync_execution_review(exec_review)
            self.ctx.repo.sync_run_state(state)
            self.confirm_review(
                run_id,
                round_no=round_no,
                user_vote=UserVote.DISLIKE,
                vote_reason=reason_text,
                actor=actor,
            )
            state = self.ctx.file_store.load_state(run_id)
        return state

    # ------------------------------------------------------------------ 5. Automated Check & AI Review

    def run_review(
        self,
        run_id: str,
        *,
        round_no: int | None = None,
        use_ai: bool = True,
        manual_export: bool = False,
        manual_import_data: dict[str, Any] | None = None,
        user_hint_result: str | None = None,
        user_hint_vote: str | None = None,
        auto_confirm: bool = False,
        auto_compose_screenshot: bool = True,
        actor: str = "cli",
    ) -> dict[str, Any]:
        state = self.ctx.file_store.load_state(run_id)
        target_round = round_no if round_no is not None else state.current_round
        if state.stage not in (RunStage.READY_FOR_REVIEW, RunStage.PENDING_VERIFICATION):
            raise StateTransitionError(
                f"当前阶段 '{state.stage.value}' 不允许执行复核。",
                current_stage=state.stage,
                allowed_actions=get_allowed_actions(state),
            )

        rdir = self.ctx.file_store.run_dir(run_id)
        rnd_dir = self.ctx.file_store.round_dir(run_id, target_round)
        rnd = state.get_round(target_round)

        # 5a. Deterministic automated check
        auto_report = run_automated_checks(rdir, target_round)
        auto_path = self.ctx.file_store.save_auto_check(run_id, target_round, auto_report)
        rnd.review.auto_check_path = to_posix_rel(auto_path, rdir)
        rnd.review.auto_check_passed = auto_report.passed
        state.ai_review_status = AIReviewStatus.AUTO_CHECKED
        self.ctx.repo.sync_run_state(state)
        self.ctx.repo.emit_event(
            run_id=run_id,
            round_no=target_round,
            event_type=EventType.AUTOMATED_REVIEW_COMPLETED,
            actor=actor,
            message=f"自动检查完成：{'通过' if auto_report.passed else '发现异常'}（{auto_report.output_file_count} 个产物文件）",
            payload={"passed": auto_report.passed, "file_count": auto_report.output_file_count},
        )

        checklist = self.ctx.file_store.load_checklist(run_id)
        existing_review = self.ctx.file_store.load_execution_review(run_id, target_round)
        existing_overrides = self.ctx.repo.list_overrides(run_id, target_round)

        if not use_ai and manual_import_data is None:
            merged_items = [
                MergedChecklistItemResult(
                    id=c.id,
                    requirement=c.requirement,
                    verification_method=c.verification_method,
                    evidence_required=c.evidence_required,
                    auto_status=AutoCheckStatus.PASS if auto_report.passed else AutoCheckStatus.FAILED,
                    auto_detail=f"共检查 {auto_report.output_file_count} 个输出文件",
                    ai_status=None,
                    final_status=CheckResult.PENDING,
                    reason="仅执行了自动检查，尚未运行 AI 独立复核",
                )
                for c in checklist
            ]
            exec_review = ExecutionReview(
                run_id=run_id,
                round_no=target_round,
                auto_check_passed=auto_report.passed,
                checklist_results=merged_items,
                overrides=existing_overrides,
            )
            rev_path = self.ctx.file_store.save_execution_review(run_id, target_round, exec_review)
            rnd.review.execution_review_path = to_posix_rel(rev_path, rdir)
            self.ctx.repo.sync_execution_review(exec_review)
            self.ctx.repo.sync_run_state(state)
            return {
                "status": "auto_checked",
                "auto_check": auto_report.model_dump(mode="json"),
                "execution_review": exec_review.model_dump(mode="json"),
            }

        # 5b. Build AI review context (artifacts summary + screenshots index + auto check + user reference hints)
        output_summaries: list[dict[str, Any]] = []
        for f in list_files_recursive(rnd_dir / "output"):
            rel = to_posix_rel(f, rdir)
            entry: dict[str, Any] = {
                "path": rel,
                "size_bytes": f.stat().st_size,
                "sha256": auto_report.file_hashes.get(rel, ""),
            }
            if f.suffix.lower() in {".md", ".txt", ".json", ".jsonl", ".csv", ".py", ".html", ".toml", ".yaml"}:
                try:
                    entry["preview"] = f.read_text(encoding="utf-8")[:2500]
                except UnicodeDecodeError:
                    entry["preview"] = "<binary>"
            output_summaries.append(entry)

        screenshots_index = [
            to_posix_rel(p, rdir) for p in list_files_recursive(rnd_dir / "screenshots")
        ]
        doubao_reply = (
            (rnd_dir / "doubao_result.md").read_text(encoding="utf-8")[:6000]
            if (rnd_dir / "doubao_result.md").exists()
            else ""
        )

        review_context = {
            "run_id": run_id,
            "round": target_round,
            "question": self.ctx.file_store.load_question_text(run_id),
            "checklist": [c.model_dump(mode="json") for c in checklist],
            "doubao_final_reply": doubao_reply,
            "output_summaries": output_summaries,
            "screenshots_index": screenshots_index,
            "auto_check_report": auto_report.model_dump(mode="json"),
            "user_reference_info": {
                "note": "仅供参考，不可作为唯一判定依据",
                "reported_result": user_hint_result,
                "reported_vote": user_hint_vote or rnd.review.user_vote.value,
            },
        }
        self.ctx.file_store.save_ai_artifact(
            run_id, "review_request.json", review_context, round_no=target_round
        )

        if manual_import_data is not None:
            raw_ai_resp = manual_import_data
        else:
            provider = self.ctx.get_ai_provider(
                run_id=run_id, round_no=target_round, task="review", force_manual=manual_export
            )
            try:
                raw_ai_resp = provider.review_run(review_context)
            except ManualAIResponseRequired as exc:
                self.ctx.repo.emit_event(
                    run_id=run_id,
                    round_no=target_round,
                    event_type=EventType.AI_REVIEW_COMPLETED,
                    actor=actor,
                    message="已导出离线 AI 复核提示词，等待导入 JSON 响应",
                    payload={"manual_prompt_path": exc.prompt_path, "import_hint": exc.import_hint},
                )
                return {
                    "status": "manual_prompt_exported",
                    "prompt_path": exc.prompt_path,
                    "import_hint": exc.import_hint,
                    "auto_check": auto_report.model_dump(mode="json"),
                }
            except Exception as exc:
                state.ai_review_status = AIReviewStatus.FAILED
                state.last_error = str(exc)
                self.ctx.repo.sync_run_state(state)
                self.ctx.repo.emit_event(
                    run_id=run_id,
                    round_no=target_round,
                    event_type=EventType.ERROR,
                    actor=actor,
                    message=f"AI 复核失败: {exc}",
                )
                raise

        try:
            ai_review = AIReviewResponse.model_validate(raw_ai_resp)
        except Exception as exc:
            state.ai_review_status = AIReviewStatus.FAILED
            state.last_error = f"AI 复核返回格式不符合结构化要求: {exc}"
            self.ctx.repo.sync_run_state(state)
            self.ctx.repo.emit_event(
                run_id=run_id,
                round_no=target_round,
                event_type=EventType.ERROR,
                actor=actor,
                message=state.last_error,
            )
            raise WorkbenchError(
                state.last_error,
                error_code="AI_RESPONSE_SCHEMA_INVALID",
                status_code=502,
            ) from exc
        ai_resp_path = self.ctx.file_store.save_ai_artifact(
            run_id,
            "review_response.json",
            ai_review.model_dump(mode="json"),
            round_no=target_round,
        )

        ai_by_id = {item.id: item for item in ai_review.checklist_results}
        merged_items: list[MergedChecklistItemResult] = []
        for c in checklist:
            ai_item = ai_by_id.get(c.id)
            if ai_item is not None:
                merged_items.append(
                    MergedChecklistItemResult(
                        id=c.id,
                        requirement=c.requirement,
                        verification_method=c.verification_method,
                        evidence_required=c.evidence_required,
                        auto_status=AutoCheckStatus.PASS if auto_report.passed else AutoCheckStatus.FAILED,
                        ai_status=ai_item.result,
                        final_status=ai_item.result,
                        observed_value=sanitize_qc_text(ai_item.observed_value),
                        evidence_path=ai_item.evidence_path,
                        reason=sanitize_qc_text(ai_item.reason),
                    )
                )
            else:
                # Missing checklist result from model must become pending, never silently pass
                merged_items.append(
                    MergedChecklistItemResult(
                        id=c.id,
                        requirement=c.requirement,
                        verification_method=c.verification_method,
                        evidence_required=c.evidence_required,
                        auto_status=AutoCheckStatus.PASS if auto_report.passed else AutoCheckStatus.FAILED,
                        ai_status=CheckResult.PENDING,
                        final_status=CheckResult.PENDING,
                        reason="缺少该条核验记录，暂记为待核实。",
                    )
                )

        # Deterministic preliminary overall_result (never blindly trust AI overall_result)
        statuses = [m.final_status or CheckResult.PENDING for m in merged_items]
        prelim_verdict = evaluate_round_verdict(statuses, rnd.review.user_vote, target_round)

        exec_review = ExecutionReview(
            run_id=run_id,
            round_no=target_round,
            auto_check_passed=auto_report.passed,
            ai_overall_result=ai_review.overall_result,
            final_overall_result=prelim_verdict.overall_result,
            user_vote=existing_review.user_vote if existing_review else UserVote.NONE,
            vote_reason=existing_review.vote_reason if existing_review else "",
            confirmed=False,
            evidence_gaps=ai_review.evidence_gaps,
            revision_suggestions=ai_review.revision_suggestions,
            checklist_results=merged_items,
            overrides=existing_overrides,
        )
        rev_path = self.ctx.file_store.save_execution_review(run_id, target_round, exec_review)

        rnd.review.ai_review_path = to_posix_rel(ai_resp_path, rdir)
        rnd.review.execution_review_path = to_posix_rel(rev_path, rdir)
        rnd.review.ai_overall_result = ai_review.overall_result
        rnd.review.overall_result = prelim_verdict.overall_result
        rnd.review.confirmed = False
        state.ai_review_status = AIReviewStatus.AI_REVIEWED
        state.last_error = None

        self.ctx.repo.sync_execution_review(exec_review)
        self.ctx.repo.sync_run_state(state)

        # Always generate a clean, neutral 3-column QC screenshot (zero AI traces) when requested
        screenshot_rel: str | None = None
        if auto_compose_screenshot:
            shot_path = self.compose_comparison_screenshot(run_id, target_round, overwrite=True)
            if shot_path is not None:
                screenshot_rel = to_posix_rel(shot_path, rdir)

        self.ctx.repo.emit_event(
            run_id=run_id,
            round_no=target_round,
            event_type=EventType.AI_REVIEW_COMPLETED,
            actor=actor,
            message=(
                f"AI 独立复核完成：规则判定 {prelim_verdict.overall_result.value}"
                + ("（已生成质检对比截图）" if screenshot_rel else "")
            ),
            payload={
                "ai_overall_result": ai_review.overall_result.value,
                "rule_overall_result": prelim_verdict.overall_result.value,
                "evidence_gaps": ai_review.evidence_gaps,
                "screenshot_path": screenshot_rel,
            },
        )

        # Optional AI-driven auto-confirm (sets like/dislike + clean factual vote_reason + confirms review)
        auto_confirmed_payload: dict[str, Any] | None = None
        if auto_confirm and prelim_verdict.overall_result in (CheckResult.PASS, CheckResult.FAILED):
            auto_vote = UserVote.LIKE if prelim_verdict.overall_result == CheckResult.PASS else UserVote.DISLIKE
            raw_vote_reason = sanitize_qc_text(ai_review.vote_reason)
            if not raw_vote_reason:
                pass_n = sum(1 for m in merged_items if m.final_status == CheckResult.PASS)
                fail_ids = [m.id for m in merged_items if m.final_status == CheckResult.FAILED]
                if auto_vote == UserVote.LIKE:
                    raw_vote_reason = f"全部 {pass_n}/{len(merged_items)} 项验收指标均已核对通过，产物文件与实测数据完整可复现。"
                else:
                    raw_vote_reason = f"验收未通过（失败项：{', '.join(fail_ids) or '核心指标未达标'}），需补充修正后重跑。"
            auto_confirmed_payload = self.confirm_review(
                run_id,
                round_no=target_round,
                user_vote=auto_vote,
                vote_reason=raw_vote_reason,
                actor=actor,
            )
            if auto_compose_screenshot:
                shot_path = self.compose_comparison_screenshot(run_id, target_round, overwrite=True)
                if shot_path is not None:
                    screenshot_rel = to_posix_rel(shot_path, rdir)

        final_review = (
            self.ctx.file_store.load_execution_review(run_id, target_round)
            if auto_confirmed_payload
            else exec_review
        ) or exec_review
        final_state = (
            auto_confirmed_payload["state"]
            if auto_confirmed_payload and "state" in auto_confirmed_payload
            else state.model_dump(mode="json")
        )
        return {
            "status": "confirmed" if auto_confirmed_payload else "ai_reviewed",
            "auto_confirmed": auto_confirmed_payload is not None,
            "screenshot_path": screenshot_rel,
            "state": final_state,
            "auto_check": auto_report.model_dump(mode="json"),
            "execution_review": final_review.model_dump(mode="json"),
            "review": final_review.model_dump(mode="json"),
            "verdict_preview": {
                "overall_result": prelim_verdict.overall_result.value,
                "reason": prelim_verdict.reason,
            },
        }

    def run_review_background(
        self,
        run_id: str,
        *,
        round_no: int | None = None,
        auto_confirm: bool = True,
        auto_compose_screenshot: bool = True,
        actor: str = "auto_review",
    ) -> dict[str, Any]:
        """Safe wrapper for background auto-review after importing Doubao results."""
        try:
            res = self.run_review(
                run_id,
                round_no=round_no,
                use_ai=True,
                auto_confirm=auto_confirm,
                auto_compose_screenshot=auto_compose_screenshot,
                actor=actor,
            )
            return {"run_id": run_id, "status": "ok", **res}
        except Exception as exc:
            from contextlib import suppress

            with suppress(Exception):
                st = self.ctx.file_store.load_state(run_id)
                st.last_error = f"自动 AI 复核失败：{exc}"
                self.ctx.repo.sync_run_state(st)
                self.ctx.repo.emit_event(
                    run_id=run_id,
                    round_no=round_no or st.current_round,
                    event_type=EventType.ERROR,
                    actor=actor,
                    message=f"自动 AI 复核失败：{exc}",
                    payload={"error": str(exc)},
                )
            return {"run_id": run_id, "status": "error", "error": str(exc)}

    def batch_run_review(
        self,
        run_ids: list[str],
        *,
        auto_confirm: bool = True,
        auto_compose_screenshot: bool = True,
        concurrency: int | None = None,
        actor: str = "batch_review",
    ) -> list[dict[str, Any]]:
        """Run AI review + neutral QC screenshot composition + optional auto-confirm across up to 10 runs concurrently."""
        from concurrent.futures import ThreadPoolExecutor

        def _review_one(rid: str) -> dict[str, Any]:
            try:
                st = self.ctx.file_store.load_state(rid)
                res = self.run_review(
                    rid,
                    round_no=st.current_round,
                    use_ai=True,
                    auto_confirm=auto_confirm,
                    auto_compose_screenshot=auto_compose_screenshot,
                    actor=actor,
                )
                return {
                    "run_id": rid,
                    "round": st.current_round,
                    "status": "ok",
                    "review_status": res.get("status"),
                    "auto_confirmed": res.get("auto_confirmed", False),
                    "screenshot_path": res.get("screenshot_path"),
                }
            except Exception as exc:
                return {"run_id": rid, "status": "error", "error": str(exc)}

        raw_workers = concurrency if concurrency is not None else self.ctx.config.ai.batch_concurrency
        workers = max(1, min(10, int(raw_workers or 1)))
        if workers == 1 or len(run_ids) <= 1:
            return [_review_one(rid) for rid in run_ids]

        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="dogfood-review") as pool:
            futures = [pool.submit(_review_one, rid) for rid in run_ids]
            return [f.result() for f in futures]

    # ------------------------------------------------------------------ 6. Human Override & Confirmation

    def override_checklist_item(
        self,
        run_id: str,
        *,
        round_no: int,
        item_id: str,
        after_status: CheckResult,
        reason: str,
        actor: str,
    ) -> ExecutionReview:
        if not reason.strip():
            raise WorkbenchError("修改 AI 复核结论必须填写修改原因（reason）。", error_code="OVERRIDE_REASON_REQUIRED")
        if not actor.strip():
            raise WorkbenchError("修改 AI 复核结论必须记录修改人（actor）。", error_code="OVERRIDE_ACTOR_REQUIRED")

        state = self.ctx.file_store.load_state(run_id)
        if state.stage not in (RunStage.READY_FOR_REVIEW, RunStage.PENDING_VERIFICATION):
            raise StateTransitionError(
                f"当前阶段 '{state.stage.value}' 不允许修改复核结论。",
                current_stage=state.stage,
                allowed_actions=get_allowed_actions(state),
            )

        review = self.ctx.file_store.load_execution_review(run_id, round_no)
        if review is None:
            raise WorkbenchError("尚未生成复核记录，请先运行自动检查与 AI 复核。", error_code="REVIEW_NOT_FOUND")

        target_item = next((c for c in review.checklist_results if c.id == item_id), None)
        if target_item is None:
            raise WorkbenchError(f"Checklist 条目 '{item_id}' 不存在。", error_code="CHECKLIST_ITEM_NOT_FOUND")

        before_val = (target_item.final_status or target_item.ai_status or CheckResult.PENDING).value
        override = ReviewOverride(
            run_id=run_id,
            round_no=round_no,
            target_type="checklist_item",
            target_id=item_id,
            before_value=before_val,
            after_value=after_status.value,
            reason=reason.strip(),
            actor=actor.strip(),
            created_at=utc_now_iso(),
        )
        saved_override = self.ctx.repo.record_override(override)

        target_item.final_status = after_status
        target_item.is_overridden = True
        review.overrides.append(saved_override)
        review.updated_at = utc_now_iso()

        statuses = [c.final_status or CheckResult.PENDING for c in review.checklist_results]
        verdict = evaluate_round_verdict(statuses, review.user_vote, round_no)
        review.final_overall_result = verdict.overall_result

        rnd = state.get_round(round_no)
        rnd.review.overall_result = verdict.overall_result
        rnd.review.confirmed = False

        self.ctx.repo.sync_execution_review(review)
        self.ctx.repo.sync_run_state(state)
        self.ctx.repo.emit_event(
            run_id=run_id,
            round_no=round_no,
            event_type=EventType.REVIEW_OVERRIDDEN,
            actor=actor,
            message=f"{actor} 将 {item_id} 结论从 {before_val} 修改为 {after_status.value}",
            payload=saved_override.model_dump(mode="json"),
        )
        return review

    def confirm_review(
        self,
        run_id: str,
        *,
        round_no: int,
        user_vote: UserVote,
        vote_reason: str = "",
        actor: str = "annotator",
    ) -> dict[str, Any]:
        if user_vote == UserVote.DISLIKE and not vote_reason.strip():
            raise WorkbenchError("点踩时必须填写实际原因（vote_reason）。", error_code="DISLIKE_REASON_REQUIRED")

        state = self.ctx.file_store.load_state(run_id)
        if state.stage not in (RunStage.READY_FOR_REVIEW, RunStage.PENDING_VERIFICATION):
            raise StateTransitionError(
                f"当前阶段 '{state.stage.value}' 不允许确认复核结果。",
                current_stage=state.stage,
                allowed_actions=get_allowed_actions(state),
            )

        review = self.ctx.file_store.load_execution_review(run_id, round_no)
        if review is None:
            raise WorkbenchError("请先运行自动检查与 AI 复核再进行人工确认。", error_code="REVIEW_NOT_FOUND")

        statuses = [c.final_status or CheckResult.PENDING for c in review.checklist_results]
        verdict = evaluate_round_verdict(statuses, user_vote, round_no)

        now = utc_now_iso()
        review.user_vote = user_vote
        review.vote_reason = vote_reason.strip()
        review.final_overall_result = verdict.overall_result
        review.confirmed = verdict.post_confirm_stage == RunStage.REVIEWED
        review.confirmed_by = actor
        review.confirmed_at = now
        review.updated_at = now

        rnd = state.get_round(round_no)
        rnd.review.overall_result = verdict.overall_result
        rnd.review.user_vote = user_vote
        rnd.review.vote_reason = vote_reason.strip()
        rnd.review.confirmed = review.confirmed

        state.ai_review_status = (
            AIReviewStatus.CONFIRMED if review.confirmed else AIReviewStatus.AI_REVIEWED
        )
        transition_state(
            state,
            verdict.post_confirm_stage,
            event=EventType.REVIEW_CONFIRMED.value,
            actor=actor,
            note=verdict.reason,
        )

        self.ctx.repo.sync_execution_review(review)
        self.ctx.repo.sync_run_state(state)
        self.ctx.repo.emit_event(
            run_id=run_id,
            round_no=round_no,
            event_type=EventType.REVIEW_CONFIRMED,
            actor=actor,
            message=f"复核已确认：{verdict.overall_result.value} / 投票：{user_vote.value} → {verdict.post_confirm_stage.value}",
            payload={
                "overall_result": verdict.overall_result.value,
                "user_vote": user_vote.value,
                "post_confirm_stage": verdict.post_confirm_stage.value,
                "post_feishu_stage": verdict.post_feishu_stage.value,
                "reason": verdict.reason,
            },
        )
        return {
            "state": state.model_dump(mode="json"),
            "verdict": {
                "overall_result": verdict.overall_result.value,
                "post_confirm_stage": verdict.post_confirm_stage.value,
                "post_feishu_stage": verdict.post_feishu_stage.value,
                "retry_required": verdict.retry_required,
                "reason": verdict.reason,
            },
        }

    # ------------------------------------------------------------------ 7. Feishu Online & Local Closed Loop (MVP-2)

    def check_feishu_status(self, *, fetch_fields: bool = True) -> dict[str, Any]:
        cfg = self.ctx.config.feishu
        info: dict[str, Any] = {
            "enabled": cfg.enabled,
            "adapter": cfg.adapter,
            "table_type": cfg.table_type,
            "identity": cfg.identity,
            "base_url": cfg.base_url,
            "app_token": cfg.app_token,
            "table_id": cfg.table_id,
            "sheet_url": cfg.sheet_url,
            "sheet_id": cfg.sheet_id,
            "auth": None,
            "fields": [],
            "error": None,
        }
        try:
            adapter = self.ctx.get_feishu_adapter()
            info["auth"] = adapter.check_auth()
            if fetch_fields and (cfg.app_token or cfg.base_url or (cfg.sheet_url and cfg.sheet_id)):
                schema = adapter.list_fields()
                info["fields"] = [m.model_dump(mode="json") for m in schema.values()]
        except Exception as exc:
            info["error"] = str(exc)
        return info

    def sync_online_claims(
        self, *, url: str = "", sheet_id: str = ""
    ) -> dict[str, Any]:
        sheet_adapter = LarkCliSheetAdapter(self.ctx.config.feishu, runner=self.ctx._lark_runner)
        claims = sheet_adapter.read_claim_table(url=url, sheet_id=sheet_id)
        count = self.ctx.repo.upsert_claims(claims)
        return {"claims_synced": count, "source": url or self.ctx.config.feishu.claim_sheet_url}

    def compose_comparison_screenshot(
        self, run_id: str, round_no: int, *, overwrite: bool = False, only_non_passing: bool = True
    ) -> Path | None:
        rnd_dir = self.ctx.file_store.round_dir(run_id, round_no)
        shots_dir = rnd_dir / "screenshots"
        shots_dir.mkdir(parents=True, exist_ok=True)
        target = shots_dir / "checklist-comparison.png"
        state = self.ctx.file_store.load_state(run_id)
        rnd = state.get_round(round_no)
        if rnd.doubao.duration_status == "timeout_manual_stop":
            if target.exists():
                target.unlink(missing_ok=True)
            return None
        review = self.ctx.file_store.load_execution_review(run_id, round_no)
        if review is None or not review.checklist_results:
            return target if target.exists() else None
        if only_non_passing and not needs_qc_screenshot(review):
            if target.exists():
                target.unlink(missing_ok=True)
            return None
        if target.exists() and not overwrite:
            return target
        return compose_three_column_checklist_image(
            review, target, only_non_passing=only_non_passing
        )

    def _feishu_attachment_paths(
        self, run_id: str, round_no: int, payload: dict[str, Any]
    ) -> dict[str, Path]:
        rdir = self.ctx.file_store.run_dir(run_id)
        fmap = self.ctx.config.feishu.field_map
        att_info = payload["attachments"]
        result: dict[str, Path] = {
            fmap.get("attachment_input", "附件"): (rdir / att_info["input_zip"]["rel_path"]).resolve(),
        }
        prod_info = att_info.get("product_zip") or {}
        if prod_info.get("rel_path") and int(prod_info.get("file_count", 1)) > 0:
            result[fmap.get("attachment_product", "产物")] = (rdir / prod_info["rel_path"]).resolve()
        cmp_shot = att_info.get("comparison_screenshot")
        if cmp_shot and cmp_shot.get("rel_path"):
            result[fmap.get("attachment_screenshot", "人工质检截图")] = (
                rdir / cmp_shot["rel_path"]
            ).resolve()
        return result

    def build_feishu_payload(self, run_id: str, round_no: int) -> dict[str, Any]:
        state = self.ctx.file_store.load_state(run_id)
        rnd = state.get_round(round_no)
        rdir = self.ctx.file_store.run_dir(run_id)
        rnd_dir = self.ctx.file_store.round_dir(run_id, round_no)
        exports_dir = self.ctx.file_store.exports_dir(run_id)
        fmap = self.ctx.config.feishu.field_map

        input_src = rnd_dir / "input" if (rnd_dir / "input").exists() else rdir / "input"
        input_zip, input_sha, input_cnt = build_portable_zip(
            input_src, exports_dir / f"input-round-{round_no}.zip", root_prefix="base/input"
        )
        product_zip, prod_sha, prod_cnt = build_portable_zip(
            rnd_dir / "output", exports_dir / f"product-round-{round_no}.zip", root_prefix="base/output"
        )

        # Ensure 3-column checklist comparison screenshot exists
        cmp_path = self.compose_comparison_screenshot(run_id, round_no, overwrite=False)
        cmp_info: dict[str, Any] | None = None
        if cmp_path and cmp_path.exists():
            from dogfood_workbench.storage.atomic_fs import sha256_file as _sha256_file

            cmp_info = {
                "rel_path": to_posix_rel(cmp_path, rdir),
                "name": cmp_path.name,
                "sha256": _sha256_file(cmp_path),
                "size_bytes": cmp_path.stat().st_size,
            }

        # Enforce PRD §5.8 origin ID rule: Round 1 MUST be empty; Round 2/3 MUST be first_round_log_id
        origin_id = "" if round_no == 1 else (state.first_round_log_id or "")
        checklist = self.ctx.file_store.load_round_checklist(run_id, round_no)
        checklist_text = "\n".join(
            f"{c.id}|{c.requirement}|{c.verification_method} / {c.evidence_required}"
            for c in checklist
        )
        result_cn = {
            CheckResult.PASS: "成功",
            CheckResult.FAILED: "失败",
            CheckResult.PENDING: "待核实",
        }.get(rnd.review.overall_result or CheckResult.PENDING, "待核实")
        vote_cn = {
            UserVote.LIKE: "点赞",
            UserVote.DISLIKE: "点踩",
            UserVote.NONE: "",
        }.get(rnd.review.user_vote, "")

        screenshots = [
            to_posix_rel(p, rdir) for p in list_files_recursive(rnd_dir / "screenshots")
        ]
        fb_raw = (
            (rnd_dir / "feedback_raw.txt").read_text(encoding="utf-8").strip()
            if (rnd_dir / "feedback_raw.txt").exists()
            else ""
        )
        feedback_combined = fb_raw
        if rnd.review.vote_reason:
            feedback_combined = f"{fb_raw}\n\n本轮复核与体验说明：{rnd.review.vote_reason}".strip()

        fields = {
            fmap.get("domain", "领域"): state.question.domain,
            fmap.get("subdomain", "子领域"): state.question.subdomain,
            fmap.get("reference_id", "参考题面ID"): state.question.reference_id,
            fmap.get("reference_change", "参考变动"): state.question.reference_change,
            fmap.get("question", "题目"): normalize_question_single_line(
                self.ctx.file_store.load_round_question_text(run_id, round_no)
            ),
            fmap.get("checklist", "checkList"): checklist_text,
            fmap.get("share_link", "分享链接"): rnd.doubao.share_link or "",
            fmap.get("log_id", "日志ID"): rnd.doubao.log_id or "",
            fmap.get("origin_id", "原ID"): origin_id,
            fmap.get("result", "执行结果"): result_cn,
            fmap.get("vote", "点踩/点赞"): vote_cn,
            fmap.get("feedback", "反馈意见"): feedback_combined,
            fmap.get("status", "状态"): self.ctx.config.feishu.default_status,
        }

        return {
            "target": {
                "enabled": self.ctx.config.feishu.enabled,
                "adapter": self.ctx.config.feishu.adapter,
                "table_type": self.ctx.config.feishu.table_type,
                "identity": self.ctx.config.feishu.identity,
                "base_url": self.ctx.config.feishu.base_url,
                "app_token": self.ctx.config.feishu.app_token,
                "table_id": self.ctx.config.feishu.table_id,
                "sheet_url": self.ctx.config.feishu.sheet_url,
                "sheet_id": self.ctx.config.feishu.sheet_id,
            },
            "run_id": run_id,
            "round": round_no,
            "fields": fields,
            "attachments": {
                "input_zip": {
                    "rel_path": to_posix_rel(input_zip, rdir),
                    "name": input_zip.name,
                    "sha256": input_sha,
                    "size_bytes": input_zip.stat().st_size,
                    "file_count": input_cnt,
                },
                "product_zip": {
                    "rel_path": to_posix_rel(product_zip, rdir),
                    "name": product_zip.name,
                    "sha256": prod_sha,
                    "size_bytes": product_zip.stat().st_size,
                    "file_count": prod_cnt,
                },
                "comparison_screenshot": cmp_info,
                "screenshots": screenshots,
            },
        }

    def _enrich_feishu_user_and_date_fields(
        self, adapter: Any, fields: dict[str, Any]
    ) -> dict[str, Any]:
        """Auto-populate 标注人员 (logged-in Feishu user) and 作业时间 when present in target table schema."""
        from contextlib import suppress
        from datetime import datetime

        fmap = self.ctx.config.feishu.field_map
        annotator_col = fmap.get("annotator", "标注人员")
        work_date_col = fmap.get("work_date", "作业时间")
        meta_info: dict[str, Any] = {}

        with suppress(Exception):
            schema = adapter.list_fields()
            ann_meta = schema.get(annotator_col)
            if ann_meta is not None and ann_meta.type == "user" and not fields.get(annotator_col):
                auth_info = adapter.check_auth()
                open_id = str(auth_info.get("open_id") or "").strip()
                user_name = str(auth_info.get("user_name") or "").strip()
                if open_id:
                    fields[annotator_col] = [{"id": open_id}]
                    meta_info["annotator_open_id"] = open_id
                    if user_name:
                        meta_info["annotator_name"] = user_name
            dt_meta = schema.get(work_date_col)
            if dt_meta is not None and dt_meta.type == "datetime" and not fields.get(work_date_col):
                today_str = datetime.now().strftime("%Y-%m-%d 00:00:00")
                fields[work_date_col] = today_str
                meta_info["work_date"] = today_str
        return meta_info

    def upload_feishu(
        self,
        run_id: str,
        *,
        round_no: int | None = None,
        dry_run: bool = False,
        local_only: bool | None = None,
        verify_download: bool | None = None,
        actor: str = "cli",
    ) -> dict[str, Any]:
        """Upload round fields & attachments (input ZIP, product ZIP, 3-col comparison PNG) to Feishu,
        deduplicating by log_id and verifying live readback.

        Falls back to local export mode when `local_only=True` or `config.feishu.enabled=False`.
        """
        state = self.ctx.file_store.load_state(run_id)
        target_round = round_no if round_no is not None else state.current_round
        if state.stage != RunStage.REVIEWED:
            raise StateTransitionError(
                f"当前阶段 '{state.stage.value}' 不允许上传飞书，请先完成人工复核确认。",
                current_stage=state.stage,
                target_stage=RunStage.FEISHU_UPLOADED,
                allowed_actions=get_allowed_actions(state),
            )

        use_local = local_only if local_only is not None else (not self.ctx.config.feishu.enabled)
        payload = self.build_feishu_payload(run_id, target_round)
        fmap = self.ctx.config.feishu.field_map
        log_col = fmap.get("log_id", "日志ID")
        origin_col = fmap.get("origin_id", "原ID")
        vote_col = fmap.get("vote", "点踩/点赞")

        if dry_run:
            dedup_preview: dict[str, Any] = {"checked": False, "existing_record_id": None}
            if not use_local:
                try:
                    adapter = self.ctx.get_feishu_adapter()
                    enriched_meta = self._enrich_feishu_user_and_date_fields(adapter, payload["fields"])
                    existing = adapter.find_by_log_id(str(payload["fields"].get(log_col, "")))
                    dedup_preview = {
                        "checked": True,
                        "existing_record_id": existing.record_id if existing else None,
                        **enriched_meta,
                    }
                except Exception as exc:
                    dedup_preview = {"checked": False, "error": str(exc)}
            return {
                "dry_run": True,
                "mode": "local_export" if use_local else "feishu_online",
                "dedup_preview": dedup_preview,
                "payload": payload,
            }

        rdir = self.ctx.file_store.run_dir(run_id)
        exports_dir = self.ctx.file_store.exports_dir(run_id)
        export_path = exports_dir / "feishu-upload.json"
        round_export_path = exports_dir / f"feishu-upload-round-{target_round}.json"

        self.ctx.repo.emit_event(
            run_id=run_id,
            round_no=target_round,
            event_type=EventType.FEISHU_UPLOAD_STARTED,
            actor=actor,
            message=f"开始处理 Round {target_round} 飞书上传（{'本地归档模式' if use_local else '飞书在线模式'}）",
        )

        now = utc_now_iso()
        rnd = state.get_round(target_round)

        if use_local:
            record_id = rnd.feishu.record_id or f"local_{run_id}_r{target_round}"
            record_bundle: dict[str, Any] = {
                "mode": "local_export",
                "uploaded_at": now,
                "record_id": record_id,
                "verified": True,
                "request": payload,
                "attachment_receipts": [],
                "readback": {
                    "verified": True,
                    "record_id": record_id,
                    "field_diffs": [],
                    "attachment_diffs": [],
                    "readback_fields": payload["fields"],
                    "checked_at": now,
                },
            }
            atomic_write_json(export_path, record_bundle)
            atomic_write_json(round_export_path, record_bundle)
            effective_status = self.ctx.config.feishu.default_status
            action_name = "local_upload_and_verify"
        else:
            adapter = self.ctx.get_feishu_adapter()
            self._enrich_feishu_user_and_date_fields(adapter, payload["fields"])
            log_id = str(payload["fields"].get(log_col, "")).strip()
            attachment_paths = self._feishu_attachment_paths(run_id, target_round, payload)

            try:
                existing = adapter.find_by_log_id(log_id) if log_id else None
                existing_id = existing.record_id if existing else rnd.feishu.record_id
                record_id, upsert_receipt = adapter.upsert_record(
                    payload["fields"],
                    record_id=existing_id,
                    work_dir=exports_dir,
                )
                row_before_att = adapter.get_record(record_id)
                att_receipts = adapter.upload_attachments(
                    record_id,
                    attachment_paths,
                    existing_record=row_before_att,
                )

                empty_fields: list[str] = []
                if target_round == 1:
                    empty_fields.append(origin_col)
                if rnd.review.user_vote == UserVote.NONE:
                    empty_fields.append(vote_col)

                do_dl_verify = (
                    verify_download
                    if verify_download is not None
                    else self.ctx.config.feishu.verify_attachment_download
                )
                verify_res = adapter.verify_record(
                    record_id,
                    expected_fields=payload["fields"],
                    expected_attachments=attachment_paths,
                    empty_fields=empty_fields,
                    verify_download=do_dl_verify,
                    download_dir=exports_dir / f"readback-round-{target_round}",
                )
            except Exception as exc:
                state.last_error = str(exc)
                self.ctx.repo.record_external_write(
                    run_id=run_id,
                    round_no=target_round,
                    target="feishu",
                    action="online_upload",
                    status="failed",
                    error_message=str(exc),
                )
                self.ctx.repo.sync_run_state(state)
                self.ctx.repo.emit_event(
                    run_id=run_id,
                    round_no=target_round,
                    event_type=EventType.ERROR,
                    actor=actor,
                    message=f"飞书上传失败: {exc}",
                )
                raise

            record_bundle = {
                "mode": "feishu_online",
                "uploaded_at": now,
                "record_id": record_id,
                "dedup_matched_existing": bool(existing_id),
                "verified": verify_res.verified,
                "request": payload,
                "upsert_receipt": upsert_receipt,
                "attachment_receipts": [r.model_dump(mode="json") for r in att_receipts],
                "readback": verify_res.model_dump(mode="json"),
            }
            atomic_write_json(export_path, record_bundle)
            atomic_write_json(round_export_path, record_bundle)

            rnd.feishu.record_id = record_id
            rnd.feishu.origin_id = str(payload["fields"].get(origin_col, ""))
            rnd.feishu.uploaded_at = now
            state.feishu.record_id = record_id

            if not verify_res.verified:
                rnd.feishu.verified = False
                state.feishu.verified = False
                diff_summary = (
                    f"字段差异 {len(verify_res.field_diffs)} 项，附件差异 {len(verify_res.attachment_diffs)} 项"
                )
                state.last_error = f"飞书回读核验失败 ({record_id})：{diff_summary}"
                self.ctx.repo.record_external_write(
                    run_id=run_id,
                    round_no=target_round,
                    target="feishu",
                    action="online_upload_and_verify",
                    status="failed",
                    external_id=record_id,
                    request_path=to_posix_rel(export_path, rdir),
                    readback_path=to_posix_rel(export_path, rdir),
                    error_message=state.last_error,
                )
                self.ctx.repo.sync_run_state(state)
                self.ctx.repo.emit_event(
                    run_id=run_id,
                    round_no=target_round,
                    event_type=EventType.ERROR,
                    actor=actor,
                    message=state.last_error,
                    payload=verify_res.model_dump(mode="json"),
                )
                raise WorkbenchError(
                    state.last_error,
                    error_code="FEISHU_READBACK_MISMATCH",
                    status_code=502,
                    details=verify_res.model_dump(mode="json"),
                )

            status_col = fmap.get("status", "状态")
            live_status = verify_res.readback_fields.get(status_col)
            if isinstance(live_status, list) and live_status:
                effective_status = str(live_status[0])
            elif live_status:
                effective_status = str(live_status)
            else:
                effective_status = self.ctx.config.feishu.default_status
            action_name = "online_upload_and_verify"

        rnd.feishu.record_id = record_id
        rnd.feishu.origin_id = str(payload["fields"].get(origin_col, ""))
        rnd.feishu.status = effective_status
        rnd.feishu.verified = True
        rnd.feishu.uploaded_at = now
        rnd.feishu.verified_at = now

        state.feishu.record_id = record_id
        state.feishu.status = effective_status
        state.feishu.verified = True
        state.last_error = None

        transition_state(
            state,
            RunStage.FEISHU_UPLOADED,
            event=EventType.FEISHU_UPLOAD_COMPLETED.value,
            actor=actor,
            note=f"Round {target_round} uploaded & readback verified ({record_id})",
        )

        # Apply deterministic post-Feishu verdict (finished vs retry_required)
        review = self.ctx.file_store.load_execution_review(run_id, target_round)
        statuses = (
            [c.final_status or CheckResult.PENDING for c in review.checklist_results]
            if review
            else [rnd.review.overall_result or CheckResult.PENDING]
        )
        verdict = evaluate_round_verdict(statuses, rnd.review.user_vote, target_round)
        if verdict.post_feishu_stage in (RunStage.FINISHED, RunStage.RETRY_REQUIRED):
            transition_state(
                state,
                verdict.post_feishu_stage,
                event=EventType.FEISHU_UPLOAD_COMPLETED.value,
                actor="rule_engine",
                note=verdict.reason,
            )

        self.ctx.repo.record_external_write(
            run_id=run_id,
            round_no=target_round,
            target="feishu",
            action=action_name,
            status="succeeded",
            external_id=record_id,
            request_path=to_posix_rel(export_path, rdir),
            readback_path=to_posix_rel(export_path, rdir),
        )
        self.ctx.repo.sync_run_state(state)
        self.ctx.repo.emit_event(
            run_id=run_id,
            round_no=target_round,
            event_type=EventType.FEISHU_UPLOAD_COMPLETED,
            actor=actor,
            message=f"Round {target_round} 飞书记录已上传并回读核验（{record_id}），当前阶段 → {state.stage.value}",
            payload={
                "record_id": record_id,
                "mode": record_bundle["mode"],
                "stage": state.stage.value,
                "verdict": verdict.reason,
            },
        )
        return {
            "mode": record_bundle["mode"],
            "record_id": record_id,
            "verified": True,
            "export_path": str(export_path),
            "stage": state.stage.value,
            "verdict_reason": verdict.reason,
            "readback": record_bundle["readback"],
        }

    def verify_feishu(
        self,
        run_id: str,
        *,
        round_no: int | None = None,
        verify_download: bool = False,
        actor: str = "cli",
    ) -> dict[str, Any]:
        """Re-read live Feishu record and verify all fields and attachments against local expectations."""
        state = self.ctx.file_store.load_state(run_id)
        target_round = round_no if round_no is not None else state.current_round
        rnd = state.get_round(target_round)
        record_id = rnd.feishu.record_id
        if not record_id:
            raise WorkbenchError(
                f"Round {target_round} 尚未上传飞书，没有可回读核验的 record_id。",
                error_code="FEISHU_NOT_UPLOADED",
                status_code=400,
            )

        exports_dir = self.ctx.file_store.exports_dir(run_id)
        rdir = self.ctx.file_store.run_dir(run_id)

        if record_id.startswith("local_") or not self.ctx.config.feishu.enabled:
            export_doc = self.ctx.file_store.load_json_if_exists(
                exports_dir / f"feishu-upload-round-{target_round}.json"
            ) or self.ctx.file_store.load_json_if_exists(exports_dir / "feishu-upload.json")
            return {
                "mode": "local_export",
                "record_id": record_id,
                "verified": rnd.feishu.verified,
                "readback": export_doc.get("readback") if export_doc else None,
            }

        payload = self.build_feishu_payload(run_id, target_round)
        attachment_paths = self._feishu_attachment_paths(run_id, target_round, payload)
        fmap = self.ctx.config.feishu.field_map
        empty_fields: list[str] = []
        if target_round == 1:
            empty_fields.append(fmap.get("origin_id", "原ID"))
        if rnd.review.user_vote == UserVote.NONE:
            empty_fields.append(fmap.get("vote", "点踩/点赞"))

        adapter = self.ctx.get_feishu_adapter()
        verify_res = adapter.verify_record(
            record_id,
            expected_fields=payload["fields"],
            expected_attachments=attachment_paths,
            empty_fields=empty_fields,
            verify_download=verify_download,
            download_dir=exports_dir / f"readback-round-{target_round}",
        )
        now = utc_now_iso()
        rnd.feishu.verified = verify_res.verified
        rnd.feishu.verified_at = now
        state.feishu.verified = verify_res.verified
        state.updated_at = now

        verify_file = exports_dir / f"feishu-verify-round-{target_round}.json"
        atomic_write_json(verify_file, verify_res.model_dump(mode="json"))

        # Keep feishu-upload.json readback fresh
        latest_doc = self.ctx.file_store.load_json_if_exists(exports_dir / "feishu-upload.json") or {}
        latest_doc["verified"] = verify_res.verified
        latest_doc["readback"] = verify_res.model_dump(mode="json")
        atomic_write_json(exports_dir / "feishu-upload.json", latest_doc)

        self.ctx.repo.record_external_write(
            run_id=run_id,
            round_no=target_round,
            target="feishu",
            action="verify",
            status="succeeded" if verify_res.verified else "failed",
            external_id=record_id,
            readback_path=to_posix_rel(verify_file, rdir),
        )
        self.ctx.repo.sync_run_state(state)
        self.ctx.repo.emit_event(
            run_id=run_id,
            round_no=target_round,
            event_type=EventType.FEISHU_UPLOAD_COMPLETED if verify_res.verified else EventType.ERROR,
            actor=actor,
            message=f"飞书回读核验{'通过' if verify_res.verified else '发现差异'} ({record_id})",
            payload=verify_res.model_dump(mode="json"),
        )
        return {
            "mode": "feishu_online",
            "record_id": record_id,
            "verified": verify_res.verified,
            "readback": verify_res.model_dump(mode="json"),
        }

    # ------------------------------------------------------------------ 8. Multi-round Retry (Max 3 Rounds, Strict Isolation)

    def create_next_round(
        self,
        run_id: str,
        *,
        reason: str,
        summary: str = "",
        failure_evidence: list[str] | None = None,
        actor: str = "annotator",
    ) -> RunState:
        state = self.ctx.file_store.load_state(run_id)
        if state.current_round >= MAX_ROUNDS:
            raise StateTransitionError(
                f"已完成第 {MAX_ROUNDS} 轮，按规则禁止创建第 {MAX_ROUNDS + 1} 轮。",
                current_stage=state.stage,
                allowed_actions=get_allowed_actions(state),
                error_code="MAX_ROUNDS_REACHED",
            )
        if state.stage != RunStage.RETRY_REQUIRED:
            raise StateTransitionError(
                f"当前阶段 '{state.stage.value}' 不需要或不允许创建下一轮（仅 retry_required 可创建）。",
                current_stage=state.stage,
                target_stage=RunStage.NEXT_ROUND,
                allowed_actions=get_allowed_actions(state),
            )
        if not reason.strip():
            raise WorkbenchError("创建下一轮必须填写修订原因（reason）。", error_code="REVISION_REASON_REQUIRED")

        prev_round_no = state.current_round
        next_round_no = prev_round_no + 1
        now = utc_now_iso()

        # Create clean isolated round directory and copy ONLY original top-level input/
        self.ctx.file_store.init_round_dirs(run_id, next_round_no)
        self.ctx.file_store.stage_isolated_round_input(run_id, next_round_no)
        self.ctx.file_store.stage_external_round_workspace(
            run_id, next_round_no, reset_output=True
        )

        # Collect failed checklist evidence from previous round if not provided
        evidence_list = list(failure_evidence or [])
        if not evidence_list:
            prev_rev = self.ctx.file_store.load_execution_review(run_id, prev_round_no)
            if prev_rev:
                evidence_list = [
                    f"{c.id}: {c.reason or c.observed_value}"
                    for c in prev_rev.checklist_results
                    if c.final_status == CheckResult.FAILED
                ]
                if prev_rev.user_vote == UserVote.DISLIKE and prev_rev.vote_reason:
                    evidence_list.append(f"用户点踩：{prev_rev.vote_reason}")

        new_round = RoundState(
            round=next_round_no,
            stage=RunStage.NEXT_ROUND,
            doubao_project_name=f"{run_id}-r{next_round_no}",
            feishu=__import__("dogfood_workbench.domain.models", fromlist=["RoundFeishuInfo"]).RoundFeishuInfo(
                origin_id=state.first_round_log_id or ""
            ),
            revision=RoundRevisionInfo(
                from_round=prev_round_no,
                reason=reason.strip(),
                summary=summary.strip() or reason.strip(),
                failure_evidence=evidence_list,
                created_at=now,
            ),
            created_at=now,
            updated_at=now,
        )
        state.rounds.append(new_round)
        state.current_round = next_round_no
        state.question.approved = False
        state.question.approved_by = None
        state.question.approved_at = None
        state.ai_question_status = AIQuestionStatus.PENDING
        state.doubao_status = DoubaoStatus.NOT_STARTED
        state.ai_review_status = AIReviewStatus.PENDING
        state.last_error = None

        transition_state(
            state,
            RunStage.NEXT_ROUND,
            event=EventType.RETRY_CREATED.value,
            actor=actor,
            round_no=next_round_no,
            note=f"Created isolated round {next_round_no} from original input; reason={reason.strip()}",
        )
        self.ctx.repo.sync_run_state(state)
        self.ctx.repo.emit_event(
            run_id=run_id,
            round_no=next_round_no,
            event_type=EventType.RETRY_CREATED,
            actor=actor,
            message=f"已创建隔离的 Round {next_round_no}（仅从原始素材整理输入，未复制上轮产物）",
            payload={
                "from_round": prev_round_no,
                "to_round": next_round_no,
                "reason": reason.strip(),
                "failure_evidence": evidence_list,
            },
        )
        return state

    def quick_create_next_round(
        self,
        run_id: str,
        *,
        auto_approve_and_export: bool = True,
        ai_revise_question: bool = True,
        actor: str = "web",
    ) -> dict[str, Any]:
        """Auto-generate a factual revision reason from previous round's failures/dislike,
        create isolated next round (R2/R3), optionally invoke AI to revise the prompt/checklist
        based on prior failures (without lowering core difficulty), and auto-approve + export."""
        state = self.ctx.file_store.load_state(run_id)
        if state.current_round >= MAX_ROUNDS:
            raise StateTransitionError(
                f"已完成第 {MAX_ROUNDS} 轮，按规则禁止创建第 {MAX_ROUNDS + 1} 轮。",
                current_stage=state.stage,
                allowed_actions=get_allowed_actions(state),
                error_code="MAX_ROUNDS_REACHED",
            )
        if state.stage != RunStage.RETRY_REQUIRED:
            raise StateTransitionError(
                f"当前阶段 '{state.stage.value}' 不允许创建下一轮（仅 retry_required 可创建）。",
                current_stage=state.stage,
                target_stage=RunStage.NEXT_ROUND,
                allowed_actions=get_allowed_actions(state),
            )

        prev_round = state.current_round
        next_round = prev_round + 1
        prev_rev = self.ctx.file_store.load_execution_review(run_id, prev_round)
        failed_items = (
            [c for c in prev_rev.checklist_results if c.final_status == CheckResult.FAILED]
            if prev_rev
            else []
        )
        failed_ids = [c.id for c in failed_items]
        vote_reason = sanitize_qc_text(prev_rev.vote_reason) if prev_rev else ""

        if failed_ids:
            reason = f"R{prev_round} 存在未通过项（{', '.join(failed_ids)}），在首轮原题基础上小幅修订并适度降低难度，隔离原素材重跑 R{next_round}。"
        elif prev_rev and prev_rev.user_vote == UserVote.DISLIKE:
            reason = f"R{prev_round} 存在点踩反馈，在首轮原题基础上小幅修订并适度降低难度，隔离原素材重跑 R{next_round}。"
        else:
            reason = f"R{prev_round} 需重试，在首轮原题基础上小幅修订并适度降低难度，隔离原素材重跑 R{next_round}。"

        summary_parts: list[str] = []
        for item in failed_items[:5]:
            detail = sanitize_qc_text(item.reason or item.observed_value or "未达标")
            summary_parts.append(f"{item.id}: {detail}")
        if vote_reason:
            summary_parts.append(f"上轮结论说明：{vote_reason}")
        summary = "；".join(summary_parts) if summary_parts else reason

        new_state = self.create_next_round(
            run_id,
            reason=reason,
            summary=summary,
            actor=actor,
        )

        # AI-guided prompt revision based on R1 original question + prior failure details (slightly lower difficulty, zero round-context leakage)
        ai_revised = False
        eff_gen_provider = self.ctx.config.ai.effective_provider("generation")
        if ai_revise_question and eff_gen_provider != "manual":
            rev_guidance = (
                f"请基于 `previous_round_revision.first_round_question_md`（首轮原题）并结合上轮失败原因（{summary}）做小幅修订、适度降低难度："
                "保留原题核心专业任务与真实素材，精简或放宽导致卡死/超时/失败的过重子步骤与苛刻门槛，把交付物与路径要求写清楚；"
                "注意每轮都是新开独立对话，题目正文中绝对不能出现“第二轮”“第2轮”“第三轮”“上一轮”“首轮”“重试”“R2/R3”等任何上下文或轮次字样，且不能包含任何 Markdown 符号（**、反引号 ` 等）。"
            )
            gen_res = self.generate_question(
                run_id,
                custom_instructions=rev_guidance,
                actor=actor,
            )
            ai_revised = gen_res.get("status") == "generated"
            # If deterministic validation caught any formatting/path error, do 1 targeted self-repair pass
            if gen_res.get("validation_errors"):
                self.regenerate_from_warnings(
                    run_id,
                    fix_materials="none",
                    actor=actor,
                )
            new_state = self.ctx.file_store.load_state(run_id)

        exported_info: dict[str, Any] | None = None
        if auto_approve_and_export and not new_state.question.validation_errors:
            self.approve_question(run_id, actor=actor)
            exported_info = self.export_doubao_package(run_id, round_no=next_round, actor=actor)
            new_state = self.ctx.file_store.load_state(run_id)

        return {
            "state": new_state.model_dump(mode="json"),
            "round": next_round,
            "reason": reason,
            "summary": summary,
            "ai_revised": ai_revised,
            "auto_exported": exported_info is not None,
            "package_path": exported_info.get("package_path") if exported_info else None,
            "doubao_work_dir": str(
                self.ctx.file_store.doubao_workspace_dir(run_id, next_round).resolve()
            ),
        }

    def batch_quick_create_next_round(
        self,
        run_ids: list[str],
        *,
        auto_approve_and_export: bool = True,
        ai_revise_question: bool = True,
        concurrency: int | None = None,
        actor: str = "batch_next_round",
    ) -> dict[str, Any]:
        from concurrent.futures import ThreadPoolExecutor
        from contextlib import suppress

        def _do_one(rid: str) -> tuple[bool, dict[str, Any]]:
            try:
                res = self.quick_create_next_round(
                    rid,
                    auto_approve_and_export=auto_approve_and_export,
                    ai_revise_question=ai_revise_question,
                    actor=actor,
                )
                return True, {
                    "run_id": rid,
                    "round": res["round"],
                    "reason": res["reason"],
                    "ai_revised": res.get("ai_revised", False),
                    "auto_exported": res.get("auto_exported", False),
                    "doubao_work_dir": res["doubao_work_dir"],
                }
            except Exception as exc:
                with suppress(Exception):
                    st = self.ctx.file_store.load_state(rid)
                    st.last_error = f"一键创建下一轮失败：{exc}"
                    self.ctx.repo.sync_run_state(st)
                    self.ctx.repo.emit_event(
                        run_id=rid,
                        round_no=st.current_round,
                        event_type=EventType.ERROR,
                        actor=actor,
                        message=f"一键创建下一轮失败：{exc}",
                        payload={"error": str(exc)},
                    )
                return False, {"run_id": rid, "reason": str(exc)}

        raw_workers = concurrency if concurrency is not None else self.ctx.config.ai.batch_concurrency
        workers = max(1, min(10, int(raw_workers or 1)))
        if workers == 1 or len(run_ids) <= 1:
            outcomes = [_do_one(rid) for rid in run_ids]
        else:
            with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="dogfood-next-rnd") as pool:
                futures = [pool.submit(_do_one, rid) for rid in run_ids]
                outcomes = [f.result() for f in futures]

        succeeded = [info for ok, info in outcomes if ok]
        skipped = [info for ok, info in outcomes if not ok]
        return {"succeeded": succeeded, "skipped": skipped}

    def batch_upload_feishu(
        self,
        run_ids: list[str],
        *,
        local_only: bool | None = None,
        verify_download: bool | None = None,
        concurrency: int | None = 2,
        actor: str = "batch_feishu",
    ) -> list[dict[str, Any]]:
        """Batch upload reviewed runs to Feishu with bounded concurrency to respect API rate limits."""
        from concurrent.futures import ThreadPoolExecutor
        from contextlib import suppress

        def _upload_one(rid: str) -> dict[str, Any]:
            try:
                st = self.ctx.file_store.load_state(rid)
                if st.stage != RunStage.REVIEWED:
                    return {
                        "run_id": rid,
                        "status": "skipped",
                        "reason": f"当前阶段为 {st.stage.value}（仅 reviewed 待上传阶段可上传）",
                    }
                res = self.upload_feishu(
                    rid,
                    round_no=st.current_round,
                    dry_run=False,
                    local_only=local_only,
                    verify_download=verify_download,
                    actor=actor,
                )
                return {
                    "run_id": rid,
                    "round": st.current_round,
                    "status": "ok",
                    "record_id": res.get("record_id"),
                    "verified": res.get("verified"),
                    "stage": res.get("stage"),
                }
            except Exception as exc:
                with suppress(Exception):
                    st = self.ctx.file_store.load_state(rid)
                    st.last_error = f"批量飞书上传失败：{exc}"
                    self.ctx.repo.sync_run_state(st)
                    self.ctx.repo.emit_event(
                        run_id=rid,
                        round_no=st.current_round,
                        event_type=EventType.ERROR,
                        actor=actor,
                        message=f"批量飞书上传失败：{exc}",
                        payload={"error": str(exc)},
                    )
                return {"run_id": rid, "status": "error", "error": str(exc)}

        workers = max(1, min(5, int(concurrency or 2)))
        if workers == 1 or len(run_ids) <= 1:
            return [_upload_one(rid) for rid in run_ids]
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="dogfood-feishu") as pool:
            futures = [pool.submit(_upload_one, rid) for rid in run_ids]
            return [f.result() for f in futures]

    # ------------------------------------------------------------------ 9. AIDP Export, Batch & Final Audit (MVP-3)

    def _export_single_round_aidp(
        self, state: RunState, round_no: int, *, actor: str
    ) -> tuple[Path, AidpUploadManifest]:
        rdir = self.ctx.file_store.run_dir(state.run_id)
        exports_dir = self.ctx.file_store.exports_dir(state.run_id)
        question_md = self.ctx.file_store.load_round_question_text(state.run_id, round_no)
        checklist = self.ctx.file_store.load_round_checklist(state.run_id, round_no)
        checklist_json_str = json.dumps(
            [c.model_dump(mode="json") for c in checklist], ensure_ascii=False, indent=2
        )
        manifest = build_round_aidp_manifest(
            state=state,
            round_no=round_no,
            run_dir=rdir,
            question_md=question_md,
            checklist_json_str=checklist_json_str,
        )
        round_path = exports_dir / f"aidp-upload-round-{round_no}.json"
        latest_path = exports_dir / "aidp-upload.json"
        payload = manifest.model_dump(mode="json")
        atomic_write_json(round_path, payload)
        atomic_write_json(latest_path, payload)

        rnd = state.get_round(round_no)
        rnd.aidp.manifest_path = to_posix_rel(round_path, rdir)
        state.aidp.manifest_path = to_posix_rel(latest_path, rdir)
        state.updated_at = utc_now_iso()
        self.ctx.repo.sync_run_state(state)
        self.ctx.repo.emit_event(
            run_id=state.run_id,
            round_no=round_no,
            event_type=EventType.AIDP_EXPORTED,
            actor=actor,
            message=f"已导出 Round {round_no} AIDP 上传清单：{rnd.aidp.manifest_path}",
            payload=payload,
        )
        return round_path, manifest

    def export_aidp_manifest(
        self,
        run_id: str,
        *,
        round_no: int | None = None,
        all_rounds: bool = False,
        actor: str = "cli",
    ) -> dict[str, Any]:
        state = self.ctx.file_store.load_state(run_id)
        if not all_rounds and state.stage not in (
            RunStage.REVIEWED,
            RunStage.FEISHU_UPLOADED,
            RunStage.RETRY_REQUIRED,
            RunStage.FINISHED,
        ):
            raise StateTransitionError(
                f"当前阶段 '{state.stage.value}' 尚不能导出 AIDP 上传清单。",
                current_stage=state.stage,
                allowed_actions=get_allowed_actions(state),
            )

        if all_rounds:
            exported_items: list[dict[str, Any]] = []
            for rnd in state.rounds:
                if not rnd.doubao.log_id or not rnd.review.confirmed:
                    continue
                rpath, man = self._export_single_round_aidp(state, rnd.round, actor=actor)
                exported_items.append(
                    {"round": rnd.round, "manifest_path": str(rpath), "manifest": man.model_dump(mode="json")}
                )
            if not exported_items:
                raise WorkbenchError(
                    f"运行 '{run_id}' 没有满足导出条件的已复核轮次。",
                    error_code="AIDP_NO_ELIGIBLE_ROUNDS",
                    status_code=400,
                )
            return {
                "run_id": run_id,
                "exported_count": len(exported_items),
                "items": exported_items,
                "manifest_path": exported_items[-1]["manifest_path"],
                "manifest": exported_items[-1]["manifest"],
            }

        target_round = round_no if round_no is not None else state.current_round
        rpath, man = self._export_single_round_aidp(state, target_round, actor=actor)
        return {"manifest_path": str(rpath), "manifest": man.model_dump(mode="json")}

    def batch_export_aidp(
        self,
        *,
        output_path: Path | None = None,
        only_unsubmitted: bool = True,
        actor: str = "cli",
    ) -> dict[str, Any]:
        """Export a workspace-level AIDP batch manifest for all eligible rounds."""
        items: list[AidpUploadManifest] = []
        skipped: list[dict[str, Any]] = []

        for run_id in self.ctx.file_store.list_run_ids():
            state = self.ctx.file_store.load_state(run_id)
            for rnd in state.rounds:
                if only_unsubmitted and rnd.aidp.submitted:
                    continue
                if not rnd.doubao.log_id or not rnd.review.confirmed:
                    continue
                try:
                    _, man = self._export_single_round_aidp(state, rnd.round, actor=actor)
                    items.append(man)
                except WorkbenchError as exc:
                    skipped.append({"run_id": run_id, "round": rnd.round, "reason": exc.message})

        batch = AidpBatchManifest(
            workspace_root=str(self.ctx.workspace_root),
            total_items=len(items),
            items=items,
        )
        target = (
            output_path.expanduser().resolve()
            if output_path
            else (self.ctx.workspace_root / "exports" / "aidp-batch-manifest.json")
        )
        atomic_write_json(target, batch.model_dump(mode="json"))
        return {
            "batch_manifest_path": str(target),
            "total_items": len(items),
            "skipped": skipped,
            "batch": batch.model_dump(mode="json"),
        }

    def reconcile_aidp(
        self,
        run_id: str,
        *,
        task_id: str,
        round_no: int | None = None,
        actor: str = "cli",
    ) -> RunState:
        clean_task_id = task_id.strip()
        if not clean_task_id:
            raise WorkbenchError("AIDP task_id 不能为空。", error_code="AIDP_TASK_ID_REQUIRED")

        state = self.ctx.file_store.load_state(run_id)
        target_round = round_no if round_no is not None else state.current_round
        rnd = state.get_round(target_round)

        if state.stage not in (
            RunStage.FEISHU_UPLOADED,
            RunStage.RETRY_REQUIRED,
            RunStage.NEXT_ROUND,
            RunStage.FINISHED,
        ) and not rnd.feishu.record_id:
            raise StateTransitionError(
                f"当前阶段 '{state.stage.value}' 不允许回写 AIDP 题目 ID。",
                current_stage=state.stage,
                allowed_actions=get_allowed_actions(state),
            )

        # 1. Global task_id deduplication across all runs/rounds
        existing_task = self.ctx.repo.find_round_by_aidp_task_id(clean_task_id)
        if existing_task and not (
            existing_task["run_id"] == run_id and existing_task["round_no"] == target_round
        ):
            raise WorkbenchError(
                f"AIDP 题目 ID '{clean_task_id}' 已被 {existing_task['run_id']} round-{existing_task['round_no']} 使用，拒绝重复回写。",
                error_code="DUPLICATE_AIDP_TASK_ID",
                status_code=409,
                details=existing_task,
            )

        # 2. Check immutable guard if an AIDP manifest was exported for this round
        rdir = self.ctx.file_store.run_dir(run_id)
        exports_dir = self.ctx.file_store.exports_dir(run_id)
        man_path = exports_dir / f"aidp-upload-round-{target_round}.json"
        if man_path.exists():
            man = AidpUploadManifest.model_validate_json(man_path.read_text(encoding="utf-8"))
            q_md = self.ctx.file_store.load_round_question_text(run_id, target_round)
            c_json = json.dumps(
                [
                    c.model_dump(mode="json")
                    for c in self.ctx.file_store.load_round_checklist(run_id, target_round)
                ],
                ensure_ascii=False,
                indent=2,
            )
            guard_checks = verify_manifest_immutability(
                manifest=man, state=state, run_dir=rdir, question_md=q_md, checklist_json_str=c_json
            )
            failed_guards = [chk for chk in guard_checks if not chk.passed]
            if failed_guards:
                raise WorkbenchError(
                    "回写被拦截：检测到已确认的题目、Checklist、产物或复核结果与导出清单不一致：\n- "
                    + "\n- ".join(f"{c.name}: {c.detail}" for c in failed_guards),
                    error_code="AIDP_IMMUTABLE_GUARD_FAILED",
                    status_code=409,
                    details={"failed_checks": [c.model_dump(mode="json") for c in failed_guards]},
                )

        # 3. Strict boundary on live Feishu: match domain/subdomain/log_id/share_link first, then write ONLY 题目ID + 平台提交
        now = utc_now_iso()
        live_record_id = rnd.feishu.record_id or (state.feishu.record_id if target_round == state.current_round else None)
        if (
            self.ctx.config.feishu.enabled
            and live_record_id
            and not live_record_id.startswith("local_")
        ):
            adapter = self.ctx.get_feishu_adapter()
            live_before = adapter.get_record(live_record_id)
            match_errors = check_live_feishu_match_for_reconcile(
                live_fields=live_before.fields,
                state=state,
                round_no=target_round,
                field_map=self.ctx.config.feishu.field_map,
            )
            if match_errors:
                raise WorkbenchError(
                    f"飞书记录 ({live_record_id}) 与本地 Round {target_round} 关键标识不匹配，暂停回写：\n- "
                    + "\n- ".join(match_errors),
                    error_code="AIDP_FEISHU_RECORD_MISMATCH",
                    status_code=409,
                    details={"record_id": live_record_id, "mismatches": match_errors},
                )

            verify_res = adapter.update_aidp_status(
                live_record_id,
                task_id=clean_task_id,
                status_value="平台提交",
                work_dir=exports_dir,
            )
            if not verify_res.verified:
                raise WorkbenchError(
                    f"AIDP 回写飞书后回读核验失败 ({live_record_id})。",
                    error_code="AIDP_FEISHU_RECONCILE_MISMATCH",
                    status_code=502,
                    details=verify_res.model_dump(mode="json"),
                )

        rnd.aidp.task_id = clean_task_id
        rnd.aidp.submitted = True
        rnd.aidp.reconciled_at = now
        rnd.feishu.status = "平台提交"
        rnd.updated_at = now

        if target_round == state.current_round or not state.aidp.submitted:
            state.aidp.task_id = clean_task_id
            state.aidp.submitted = True
            state.aidp.reconciled_at = now
            state.feishu.status = "平台提交"
        state.updated_at = now

        self.ctx.repo.record_external_write(
            run_id=run_id,
            round_no=target_round,
            target="aidp",
            action="reconcile",
            status="succeeded",
            external_id=clean_task_id,
        )
        self.ctx.repo.sync_run_state(state)
        self.ctx.repo.emit_event(
            run_id=run_id,
            round_no=target_round,
            event_type=EventType.AIDP_SUBMITTED,
            actor=actor,
            message=f"已回写 Round {target_round} AIDP 题目 ID ({clean_task_id}) 并将状态更新为「平台提交」",
            payload={"task_id": clean_task_id, "round": target_round},
        )
        return state

    def batch_reconcile_aidp(
        self, receipts: list[AidpReceiptItem], *, actor: str = "cli"
    ) -> dict[str, Any]:
        results: list[dict[str, Any]] = []
        succeeded = 0
        failed = 0
        for item in receipts:
            try:
                state = self.reconcile_aidp(
                    item.run_id,
                    task_id=item.task_id,
                    round_no=item.round,
                    actor=actor,
                )
                succeeded += 1
                results.append(
                    {
                        "ok": True,
                        "run_id": item.run_id,
                        "round": item.round,
                        "task_id": item.task_id,
                        "feishu_status": state.get_round(item.round).feishu.status,
                    }
                )
            except Exception as exc:
                failed += 1
                results.append(
                    {
                        "ok": False,
                        "run_id": item.run_id,
                        "round": item.round,
                        "task_id": item.task_id,
                        "error": str(exc),
                    }
                )
        return {"succeeded": succeeded, "failed": failed, "results": results}

    def verify_aidp(
        self,
        run_id: str,
        *,
        round_no: int | None = None,
        actor: str = "cli",
    ) -> AidpFinalAuditReport:
        """Final status & immutability audit across local manifest, SQLite, and live Feishu (MVP-3)."""
        state = self.ctx.file_store.load_state(run_id)
        target_round = round_no if round_no is not None else state.current_round
        rnd = state.get_round(target_round)
        rdir = self.ctx.file_store.run_dir(run_id)
        exports_dir = self.ctx.file_store.exports_dir(run_id)
        checks: list[AidpAuditCheck] = []

        # 1. Manifest presence & immutability checks
        man_path = exports_dir / f"aidp-upload-round-{target_round}.json"
        if not man_path.exists():
            checks.append(
                AidpAuditCheck(
                    name="manifest_exists",
                    passed=False,
                    detail=f"未找到 Round {target_round} 的 AIDP 上传清单（请先运行 aidp export）",
                )
            )
        else:
            man = AidpUploadManifest.model_validate_json(man_path.read_text(encoding="utf-8"))
            checks.append(
                AidpAuditCheck(name="manifest_exists", passed=True, detail=f"清单已就绪：{man_path.name}")
            )
            q_md = self.ctx.file_store.load_round_question_text(run_id, target_round)
            c_json = json.dumps(
                [
                    c.model_dump(mode="json")
                    for c in self.ctx.file_store.load_round_checklist(run_id, target_round)
                ],
                ensure_ascii=False,
                indent=2,
            )
            checks.extend(
                verify_manifest_immutability(
                    manifest=man, state=state, run_dir=rdir, question_md=q_md, checklist_json_str=c_json
                )
            )

        # 2. Task ID reconciled & status check
        task_id = rnd.aidp.task_id or (state.aidp.task_id if target_round == state.current_round else None) or ""
        reconciled_ok = bool(task_id) and (rnd.aidp.submitted or (target_round == state.current_round and state.aidp.submitted))
        checks.append(
            AidpAuditCheck(
                name="task_id_reconciled",
                passed=reconciled_ok,
                detail=f"task_id={task_id}" if reconciled_ok else "尚未回写 AIDP 平台题目 ID",
            )
        )

        feishu_status = rnd.feishu.status or ""
        status_ok = feishu_status == "平台提交"
        checks.append(
            AidpAuditCheck(
                name="local_feishu_status_submitted",
                passed=status_ok,
                detail=f"本地飞书状态={feishu_status!r}（期望 '平台提交'）",
            )
        )

        # 3. Live Feishu readback verification (when enabled & live record_id exists)
        live_record_id = rnd.feishu.record_id or ""
        if (
            self.ctx.config.feishu.enabled
            and live_record_id
            and not live_record_id.startswith("local_")
        ):
            adapter = self.ctx.get_feishu_adapter()
            live = adapter.get_record(live_record_id)
            fmap = self.ctx.config.feishu.field_map
            task_col = fmap.get("task_id", "题目ID")
            status_col = fmap.get("status", "状态")
            live_task = str(live.fields.get(task_col) or "").strip()
            live_st_raw = live.fields.get(status_col)
            live_st = str(live_st_raw[0]) if isinstance(live_st_raw, list) and live_st_raw else str(live_st_raw or "")

            checks.append(
                AidpAuditCheck(
                    name="feishu_live_task_id_match",
                    passed=(live_task == task_id and bool(task_id)),
                    detail=f"飞书线上 题目ID={live_task!r}，本地={task_id!r}",
                )
            )
            checks.append(
                AidpAuditCheck(
                    name="feishu_live_status_submitted",
                    passed=(live_st == "平台提交"),
                    detail=f"飞书线上 状态={live_st!r}（期望 '平台提交'）",
                )
            )
            match_errs = check_live_feishu_match_for_reconcile(
                live_fields=live.fields, state=state, round_no=target_round, field_map=fmap
            )
            checks.append(
                AidpAuditCheck(
                    name="feishu_protected_fields_untouched",
                    passed=(len(match_errs) == 0),
                    detail="飞书核心字段（领域/子领域/日志ID/分享链接）完好未篡改"
                    if not match_errs
                    else "; ".join(match_errs),
                )
            )

        all_passed = all(c.passed for c in checks)
        now = utc_now_iso()
        report = AidpFinalAuditReport(
            run_id=run_id,
            round=target_round,
            audited_at=now,
            passed=all_passed,
            feishu_record_id=live_record_id,
            aidp_task_id=task_id,
            feishu_status=feishu_status,
            checks=checks,
        )

        audit_path = exports_dir / f"aidp-audit-round-{target_round}.json"
        atomic_write_json(audit_path, report.model_dump(mode="json"))

        rnd.aidp.verified = all_passed
        rnd.aidp.verified_at = now
        state.updated_at = now
        self.ctx.repo.sync_run_state(state)
        self.ctx.repo.emit_event(
            run_id=run_id,
            round_no=target_round,
            event_type=EventType.AIDP_SUBMITTED if all_passed else EventType.ERROR,
            actor=actor,
            message=f"Round {target_round} AIDP 最终对账核验{'通过' if all_passed else '发现异常'} ({task_id or '-'})",
            payload=report.model_dump(mode="json"),
        )
        return report

    def delete_run(
        self,
        run_id: str,
        *,
        force: bool = False,
        actor: str = "web",
    ) -> dict[str, Any]:
        """Delete a run's SQLite records and local workspace directory safely."""
        import shutil

        from dogfood_workbench.storage.atomic_fs import safe_resolve_inside

        rdir = safe_resolve_inside(self.ctx.file_store.runs_dir, run_id)
        if not rdir.exists():
            # Clean up any orphaned DB rows even if directory was already removed
            self.ctx.repo.delete_run_records(run_id)
            return {"deleted": True, "run_id": run_id, "removed_dir": False}

        if not force:
            try:
                state = self.ctx.file_store.load_state(run_id)
                if state.feishu.record_id or state.aidp.submitted:
                    raise WorkbenchError(
                        f"任务 '{run_id}' 已关联线上飞书记录或已提交 AIDP（删除本地目录不会撤回线上记录）；如需强制删除本地任务，请再次确认。",
                        error_code="RUN_HAS_EXTERNAL_RECORDS",
                        status_code=409,
                    )
            except FileNotFoundError:
                pass

        self.ctx.repo.delete_run_records(run_id)
        shutil.rmtree(rdir)
        for rn in range(2, MAX_ROUNDS + 1):
            sib = self.ctx.file_store.doubao_workspace_dir(run_id, rn)
            if sib.exists() and sib.is_dir():
                shutil.rmtree(sib)
        return {"deleted": True, "run_id": run_id, "removed_dir": True}

    def batch_delete_runs(
        self,
        run_ids: list[str],
        *,
        force: bool = False,
        actor: str = "web",
    ) -> dict[str, Any]:
        deleted: list[str] = []
        errors: list[dict[str, str]] = []
        for rid in run_ids:
            try:
                self.delete_run(rid, force=force, actor=actor)
                deleted.append(rid)
            except Exception as exc:
                errors.append({"run_id": rid, "error": str(exc)})
        return {"deleted": deleted, "errors": errors}

    # ------------------------------------------------------------------ 10. Rich Detail View Helper

    def get_run_detail(self, run_id: str) -> dict[str, Any]:
        state = self.ctx.file_store.load_state(run_id)
        rdir = self.ctx.file_store.run_dir(run_id)
        ai_dir = self.ctx.file_store.ai_dir(run_id)
        exports_dir = self.ctx.file_store.exports_dir(run_id)

        rounds_detail: list[dict[str, Any]] = []
        for rnd in state.rounds:
            rnd_dir = self.ctx.file_store.round_dir(run_id, rnd.round)
            auto_chk = self.ctx.file_store.load_auto_check(run_id, rnd.round)
            exec_rev = self.ctx.file_store.load_execution_review(run_id, rnd.round)
            fb_raw = (
                (rnd_dir / "feedback_raw.txt").read_text(encoding="utf-8")
                if (rnd_dir / "feedback_raw.txt").exists()
                else ""
            )
            doubao_res = (
                (rnd_dir / "doubao_result.md").read_text(encoding="utf-8")
                if (rnd_dir / "doubao_result.md").exists()
                else ""
            )
            pkg_md = (
                (rnd_dir / "doubao_package.md").read_text(encoding="utf-8")
                if (rnd_dir / "doubao_package.md").exists()
                else ""
            )
            output_files = [
                {
                    "rel_path": to_posix_rel(p, rdir),
                    "name": p.name,
                    "size_bytes": p.stat().st_size,
                }
                for p in list_files_recursive(rnd_dir / "output")
            ]
            screenshots = [
                {
                    "rel_path": to_posix_rel(p, rdir),
                    "name": p.name,
                    "size_bytes": p.stat().st_size,
                }
                for p in list_files_recursive(rnd_dir / "screenshots")
            ]
            rounds_detail.append(
                {
                    "state": rnd.model_dump(mode="json"),
                    "doubao_work_dir": str(
                        self.ctx.file_store.doubao_workspace_dir(run_id, rnd.round)
                    ),
                    "question_md": self.ctx.file_store.load_round_question_text(run_id, rnd.round),
                    "checklist": [
                        c.model_dump(mode="json")
                        for c in self.ctx.file_store.load_round_checklist(run_id, rnd.round)
                    ],
                    "auto_check": auto_chk.model_dump(mode="json") if auto_chk else None,
                    "execution_review": exec_rev.model_dump(mode="json") if exec_rev else None,
                    "feedback_raw": fb_raw,
                    "doubao_result_md": doubao_res,
                    "doubao_package_md": pkg_md,
                    "output_files": output_files,
                    "screenshots": screenshots,
                }
            )

        export_files = [
            {
                "rel_path": to_posix_rel(p, rdir),
                "name": p.name,
                "size_bytes": p.stat().st_size,
            }
            for p in list_files_recursive(exports_dir)
        ]

        input_files = [
            {
                "rel_path": to_posix_rel(p, rdir),
                "name": p.name,
                "size_bytes": p.stat().st_size,
            }
            for p in list_files_recursive(rdir / "input")
        ]

        return {
            "state": state.model_dump(mode="json"),
            "run_dir": str(rdir),
            "doubao_work_dir": str(
                self.ctx.file_store.doubao_workspace_dir(run_id, state.current_round)
            ),
            "workspace_root": str(self.ctx.workspace_root),
            "allowed_actions": get_allowed_actions(state),
            "next_action": get_next_action_label(state),
            "question_md": self.ctx.file_store.load_question_text(run_id),
            "question_context": (
                self.ctx.file_store.load_question_context(run_id).model_dump(mode="json")
                if (rdir / "question_context.json").exists()
                else None
            ),
            "checklist": [c.model_dump(mode="json") for c in self.ctx.file_store.load_checklist(run_id)],
            "input_files": input_files,
            "source_manifest": self.ctx.file_store.load_source_manifest(run_id).model_dump(mode="json")
            if (rdir / "source_manifest.json").exists()
            else None,
            "ai_artifacts": {
                "generation_request": self.ctx.file_store.load_json_if_exists(ai_dir / "generation_request.json"),
                "generation_response": self.ctx.file_store.load_json_if_exists(ai_dir / "generation_response.json"),
                "review_request": self.ctx.file_store.load_json_if_exists(ai_dir / "review_request.json"),
                "review_response": self.ctx.file_store.load_json_if_exists(ai_dir / "review_response.json"),
                "manual_generation_prompt": (
                    (ai_dir / f"manual_generation_r{state.current_round}_prompt.md").read_text(encoding="utf-8")
                    if (ai_dir / f"manual_generation_r{state.current_round}_prompt.md").exists()
                    else None
                ),
                "manual_review_prompt": (
                    (ai_dir / f"manual_review_r{state.current_round}_prompt.md").read_text(encoding="utf-8")
                    if (ai_dir / f"manual_review_r{state.current_round}_prompt.md").exists()
                    else None
                ),
            },
            "feishu_export": self.ctx.file_store.load_json_if_exists(exports_dir / "feishu-upload.json"),
            "aidp_export": self.ctx.file_store.load_json_if_exists(exports_dir / "aidp-upload.json"),
            "export_files": export_files,
            "rounds_detail": rounds_detail,
            "overrides": [o.model_dump(mode="json") for o in self.ctx.repo.list_overrides(run_id)],
            "events": [e.model_dump(mode="json") for e in self.ctx.repo.list_events(run_id=run_id, limit=500)],
        }
