"""SQLite repositories for indexing runs, rounds, checklists, overrides, catalog, and events."""

from __future__ import annotations

import json
import uuid
from typing import Any

from dogfood_workbench.domain.enums import (
    DEFAULT_DOMAIN_CATALOG,
    EventType,
    RunStage,
)
from dogfood_workbench.domain.models import (
    EventRecord,
    ExecutionReview,
    ReviewOverride,
    RunState,
    utc_now_iso,
)
from dogfood_workbench.domain.state_machine import get_allowed_actions, get_next_action_label
from dogfood_workbench.storage.atomic_fs import to_posix_rel
from dogfood_workbench.storage.run_store import RunFileStore
from dogfood_workbench.storage.sqlite_db import SQLiteDatabase


class WorkbenchRepository:
    def __init__(self, db: SQLiteDatabase, file_store: RunFileStore) -> None:
        self.db = db
        self.file_store = file_store

    # ------------------------------------------------------------------ Catalog

    def seed_default_domains(self) -> None:
        with self.db.transaction() as conn:
            for item in DEFAULT_DOMAIN_CATALOG:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO catalog_domains
                        (domain, subdomain, domain_slug, subdomain_slug, is_paused, pause_reason, reference_doc)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item["domain"],
                        item["subdomain"],
                        item["domain_slug"],
                        item["subdomain_slug"],
                        1 if item["is_paused"] else 0,
                        item["pause_reason"],
                        item["reference_doc"],
                    ),
                )

    def upsert_claims(self, claims: list[dict[str, Any]], *, replace_all: bool = False) -> int:
        now = utc_now_iso()
        with self.db.transaction() as conn:
            if replace_all:
                conn.execute("DELETE FROM catalog_claims")
            for c in claims:
                conn.execute(
                    """
                    INSERT INTO catalog_claims
                        (reference_id, domain, subdomain, software, title, summary,
                         priority, claim_status, claimants, source_type, source_ref, synced_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(reference_id, domain, subdomain) DO UPDATE SET
                        software=excluded.software,
                        title=excluded.title,
                        summary=excluded.summary,
                        priority=excluded.priority,
                        claim_status=excluded.claim_status,
                        claimants=excluded.claimants,
                        source_type=excluded.source_type,
                        source_ref=excluded.source_ref,
                        synced_at=excluded.synced_at
                    """,
                    (
                        c["reference_id"],
                        c.get("domain", ""),
                        c.get("subdomain", ""),
                        c.get("software", ""),
                        c.get("title", ""),
                        c.get("summary", ""),
                        c.get("priority", ""),
                        c.get("claim_status", ""),
                        c.get("claimants", ""),
                        c.get("source_type", "snapshot"),
                        c.get("source_ref", ""),
                        now,
                    ),
                )
        return len(claims)

    def list_domains_with_coverage(self, include_paused: bool = True) -> list[dict[str, Any]]:
        with self.db.transaction() as conn:
            where = "" if include_paused else "WHERE d.is_paused = 0"
            rows = conn.execute(
                f"""
                SELECT
                    d.domain,
                    d.subdomain,
                    d.domain_slug,
                    d.subdomain_slug,
                    d.is_paused,
                    d.pause_reason,
                    d.reference_doc,
                    COUNT(DISTINCT r.run_id) AS run_count,
                    COUNT(DISTINCT c.reference_id) AS claim_count
                FROM catalog_domains d
                LEFT JOIN runs r ON r.domain = d.domain AND r.subdomain = d.subdomain
                LEFT JOIN catalog_claims c ON c.domain = d.domain AND c.subdomain = d.subdomain
                {where}
                GROUP BY d.id
                ORDER BY d.is_paused ASC, run_count ASC, d.domain ASC, d.subdomain ASC
                """
            ).fetchall()
        return [
            {
                "domain": row["domain"],
                "subdomain": row["subdomain"],
                "domain_slug": row["domain_slug"],
                "subdomain_slug": row["subdomain_slug"],
                "is_paused": bool(row["is_paused"]),
                "pause_reason": row["pause_reason"],
                "reference_doc": row["reference_doc"],
                "run_count": row["run_count"],
                "claim_count": row["claim_count"],
            }
            for row in rows
        ]

    def get_domain_entry(self, domain: str, subdomain: str) -> dict[str, Any] | None:
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM catalog_domains WHERE domain = ? AND subdomain = ?",
                (domain, subdomain),
            ).fetchone()
        return dict(row) if row else None

    def list_claims(
        self, domain: str | None = None, subdomain: str | None = None
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if domain:
            clauses.append("domain = ?")
            params.append(domain)
        if subdomain:
            clauses.append("subdomain = ?")
            params.append(subdomain)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.db.transaction() as conn:
            rows = conn.execute(
                f"SELECT * FROM catalog_claims {where} ORDER BY domain, subdomain, reference_id",
                params,
            ).fetchall()
        return [dict(r) for r in rows]

    def list_all_claim_subdomains_with_coverage(self) -> list[dict[str, Any]]:
        """Return every unique (domain, subdomain) from BOTH catalog_domains and imported catalog_claims,
        along with existing independent run count (multi-round counts as 1), claim count, and paused flag.
        """
        with self.db.transaction() as conn:
            paused_rows = conn.execute(
                "SELECT domain, subdomain, is_paused, pause_reason FROM catalog_domains"
            ).fetchall()
            paused_map = {
                (r["domain"], r["subdomain"]): (bool(r["is_paused"]), r["pause_reason"])
                for r in paused_rows
            }

            run_rows = conn.execute(
                "SELECT domain, subdomain, COUNT(DISTINCT run_id) AS cnt FROM runs GROUP BY domain, subdomain"
            ).fetchall()
            run_map = {(r["domain"], r["subdomain"]): int(r["cnt"]) for r in run_rows}

            claim_rows = conn.execute(
                """
                SELECT domain, subdomain, COUNT(*) AS cnt
                FROM catalog_claims
                WHERE domain != '' AND subdomain != ''
                GROUP BY domain, subdomain
                """
            ).fetchall()
            claim_map = {(r["domain"], r["subdomain"]): int(r["cnt"]) for r in claim_rows}

        all_pairs = sorted(set(paused_map.keys()) | set(claim_map.keys()))
        items: list[dict[str, Any]] = []
        for domain, subdomain in all_pairs:
            is_paused, pause_reason = paused_map.get((domain, subdomain), (False, None))
            items.append(
                {
                    "key": f"{domain}::{subdomain}",
                    "domain": domain,
                    "subdomain": subdomain,
                    "is_paused": is_paused,
                    "pause_reason": pause_reason,
                    "run_count": run_map.get((domain, subdomain), 0),
                    "claim_count": claim_map.get((domain, subdomain), 0),
                    "is_default_scope": (domain, subdomain) in paused_map and not is_paused,
                }
            )
        items.sort(key=lambda x: (x["is_paused"], x["domain"], x["run_count"], x["subdomain"]))
        return items

    def get_claim(self, reference_id: str) -> dict[str, Any] | None:
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM catalog_claims WHERE reference_id = ?",
                (reference_id,),
            ).fetchone()
        return dict(row) if row else None

    # ------------------------------------------------------------------ Runs & Rounds

    def sync_run_state(self, state: RunState) -> None:
        """Persist state.json atomically and synchronize SQLite runs + rounds index."""
        self.file_store.save_state(state)
        rel_dir = to_posix_rel(self.file_store.run_dir(state.run_id), self.file_store.workspace_root)
        feishu_status = state.feishu.status or "not_uploaded"
        aidp_status = (
            "submitted"
            if state.aidp.submitted
            else ("exported" if state.aidp.manifest_path else "not_exported")
        )
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO runs (
                    run_id, title_slug, domain, subdomain, software, reference_id,
                    stage, current_round, ai_question_status, doubao_status, ai_review_status,
                    feishu_status, aidp_status, first_round_log_id, feishu_record_id,
                    aidp_task_id, aidp_submitted, last_error, rel_dir, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    title_slug=excluded.title_slug,
                    domain=excluded.domain,
                    subdomain=excluded.subdomain,
                    software=excluded.software,
                    reference_id=excluded.reference_id,
                    stage=excluded.stage,
                    current_round=excluded.current_round,
                    ai_question_status=excluded.ai_question_status,
                    doubao_status=excluded.doubao_status,
                    ai_review_status=excluded.ai_review_status,
                    feishu_status=excluded.feishu_status,
                    aidp_status=excluded.aidp_status,
                    first_round_log_id=excluded.first_round_log_id,
                    feishu_record_id=excluded.feishu_record_id,
                    aidp_task_id=excluded.aidp_task_id,
                    aidp_submitted=excluded.aidp_submitted,
                    last_error=excluded.last_error,
                    rel_dir=excluded.rel_dir,
                    updated_at=excluded.updated_at
                """,
                (
                    state.run_id,
                    state.title_slug,
                    state.question.domain,
                    state.question.subdomain,
                    state.question.software,
                    state.question.reference_id,
                    state.stage.value,
                    state.current_round,
                    state.ai_question_status.value,
                    state.doubao_status.value,
                    state.ai_review_status.value,
                    feishu_status,
                    aidp_status,
                    state.first_round_log_id,
                    state.feishu.record_id,
                    state.aidp.task_id,
                    1 if state.aidp.submitted else 0,
                    state.last_error,
                    rel_dir,
                    state.created_at,
                    state.updated_at,
                ),
            )
            for rnd in state.rounds:
                conn.execute(
                    """
                    INSERT INTO rounds (
                        run_id, round_no, stage, doubao_project_name,
                        question_sha256, checklist_sha256,
                        revision_reason, revision_summary,
                        doubao_log_id, share_link, feedback_raw_path,
                        work_duration_seconds, duration_status,
                        auto_check_passed, ai_overall_result, final_overall_result,
                        user_vote, vote_reason, review_confirmed,
                        feishu_record_id, feishu_origin_id, feishu_status, feishu_verified,
                        aidp_manifest_path, aidp_task_id, aidp_submitted, aidp_verified,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(run_id, round_no) DO UPDATE SET
                        stage=excluded.stage,
                        doubao_project_name=excluded.doubao_project_name,
                        question_sha256=excluded.question_sha256,
                        checklist_sha256=excluded.checklist_sha256,
                        revision_reason=excluded.revision_reason,
                        revision_summary=excluded.revision_summary,
                        doubao_log_id=excluded.doubao_log_id,
                        share_link=excluded.share_link,
                        feedback_raw_path=excluded.feedback_raw_path,
                        work_duration_seconds=excluded.work_duration_seconds,
                        duration_status=excluded.duration_status,
                        auto_check_passed=excluded.auto_check_passed,
                        ai_overall_result=excluded.ai_overall_result,
                        final_overall_result=excluded.final_overall_result,
                        user_vote=excluded.user_vote,
                        vote_reason=excluded.vote_reason,
                        review_confirmed=excluded.review_confirmed,
                        feishu_record_id=excluded.feishu_record_id,
                        feishu_origin_id=excluded.feishu_origin_id,
                        feishu_status=excluded.feishu_status,
                        feishu_verified=excluded.feishu_verified,
                        aidp_manifest_path=excluded.aidp_manifest_path,
                        aidp_task_id=excluded.aidp_task_id,
                        aidp_submitted=excluded.aidp_submitted,
                        aidp_verified=excluded.aidp_verified,
                        updated_at=excluded.updated_at
                    """,
                    (
                        state.run_id,
                        rnd.round,
                        rnd.stage.value,
                        rnd.doubao_project_name,
                        rnd.question_sha256,
                        rnd.checklist_sha256,
                        rnd.revision.reason if rnd.revision else None,
                        rnd.revision.summary if rnd.revision else None,
                        rnd.doubao.log_id,
                        rnd.doubao.share_link,
                        rnd.doubao.feedback_raw_path,
                        rnd.doubao.work_duration_seconds,
                        rnd.doubao.duration_status,
                        None if rnd.review.auto_check_passed is None else (1 if rnd.review.auto_check_passed else 0),
                        rnd.review.ai_overall_result.value if rnd.review.ai_overall_result else None,
                        rnd.review.overall_result.value if rnd.review.overall_result else None,
                        rnd.review.user_vote.value,
                        rnd.review.vote_reason,
                        1 if rnd.review.confirmed else 0,
                        rnd.feishu.record_id,
                        rnd.feishu.origin_id,
                        rnd.feishu.status,
                        1 if rnd.feishu.verified else 0,
                        rnd.aidp.manifest_path,
                        rnd.aidp.task_id,
                        1 if rnd.aidp.submitted else 0,
                        1 if rnd.aidp.verified else 0,
                        rnd.created_at,
                        rnd.updated_at,
                    ),
                )

    def sync_execution_review(self, review: ExecutionReview) -> None:
        self.file_store.save_execution_review(review.run_id, review.round_no, review)
        with self.db.transaction() as conn:
            conn.execute(
                "DELETE FROM checklist_results WHERE run_id = ? AND round_no = ?",
                (review.run_id, review.round_no),
            )
            for item in review.checklist_results:
                conn.execute(
                    """
                    INSERT INTO checklist_results (
                        run_id, round_no, item_id, requirement, verification_method,
                        evidence_required, auto_status, auto_detail, ai_status, final_status,
                        observed_value, evidence_path, reason, is_overridden
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        review.run_id,
                        review.round_no,
                        item.id,
                        item.requirement,
                        item.verification_method,
                        item.evidence_required,
                        item.auto_status.value,
                        item.auto_detail,
                        item.ai_status.value if item.ai_status else None,
                        item.final_status.value if item.final_status else None,
                        item.observed_value,
                        item.evidence_path,
                        item.reason,
                        1 if item.is_overridden else 0,
                    ),
                )

    def record_override(self, override: ReviewOverride) -> ReviewOverride:
        with self.db.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO review_overrides (
                    run_id, round_no, target_type, target_id,
                    before_value, after_value, reason, actor, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    override.run_id,
                    override.round_no,
                    override.target_type,
                    override.target_id,
                    override.before_value,
                    override.after_value,
                    override.reason,
                    override.actor,
                    override.created_at,
                ),
            )
            override.id = cur.lastrowid
        return override

    def list_overrides(self, run_id: str, round_no: int | None = None) -> list[ReviewOverride]:
        with self.db.transaction() as conn:
            if round_no is not None:
                rows = conn.execute(
                    "SELECT * FROM review_overrides WHERE run_id = ? AND round_no = ? ORDER BY id ASC",
                    (run_id, round_no),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM review_overrides WHERE run_id = ? ORDER BY id ASC",
                    (run_id,),
                ).fetchall()
        return [ReviewOverride.model_validate(dict(r)) for r in rows]

    def find_round_by_log_id(self, log_id: str) -> dict[str, Any] | None:
        if not log_id:
            return None
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT run_id, round_no, feishu_record_id FROM rounds WHERE doubao_log_id = ?",
                (log_id,),
            ).fetchone()
        return dict(row) if row else None

    def find_round_by_aidp_task_id(self, task_id: str) -> dict[str, Any] | None:
        if not task_id:
            return None
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT run_id, round_no, feishu_record_id FROM rounds WHERE aidp_task_id = ?",
                (task_id,),
            ).fetchone()
        return dict(row) if row else None

    def delete_run_records(self, run_id: str) -> None:
        """Delete a run and all dependent records from SQLite."""
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM checklist_results WHERE run_id = ?", (run_id,))
            conn.execute("DELETE FROM review_overrides WHERE run_id = ?", (run_id,))
            conn.execute("DELETE FROM external_writes WHERE run_id = ?", (run_id,))
            conn.execute("DELETE FROM rounds WHERE run_id = ?", (run_id,))
            conn.execute("DELETE FROM events WHERE run_id = ?", (run_id,))
            conn.execute("DELETE FROM runs WHERE run_id = ?", (run_id,))

    # ------------------------------------------------------------------ Events

    def emit_event(
        self,
        *,
        run_id: str,
        event_type: EventType,
        actor: str = "system",
        round_no: int | None = None,
        message: str = "",
        payload: dict[str, Any] | None = None,
    ) -> EventRecord:
        event = EventRecord(
            event_id=uuid.uuid4().hex,
            run_id=run_id,
            round_no=round_no,
            event_type=event_type,
            actor=actor,
            message=message,
            payload=payload or {},
            created_at=utc_now_iso(),
        )
        with self.db.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO events (event_id, run_id, round_no, event_type, actor, message, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.event_id,
                    event.run_id,
                    event.round_no,
                    event.event_type.value,
                    event.actor,
                    event.message,
                    json.dumps(event.payload, ensure_ascii=False),
                    event.created_at,
                ),
            )
            event.seq = cur.lastrowid
        # Also append to per-run events.jsonl if run directory exists
        if self.file_store.run_dir(run_id).exists():
            self.file_store.append_event_file(event)
        return event

    def list_events(
        self,
        *,
        run_id: str | None = None,
        after_seq: int = 0,
        limit: int = 200,
    ) -> list[EventRecord]:
        with self.db.transaction() as conn:
            if run_id:
                rows = conn.execute(
                    """
                    SELECT * FROM events
                    WHERE run_id = ? AND seq > ?
                    ORDER BY seq ASC LIMIT ?
                    """,
                    (run_id, after_seq, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM events
                    WHERE seq > ?
                    ORDER BY seq ASC LIMIT ?
                    """,
                    (after_seq, limit),
                ).fetchall()
        result: list[EventRecord] = []
        for r in rows:
            result.append(
                EventRecord(
                    seq=r["seq"],
                    event_id=r["event_id"],
                    run_id=r["run_id"],
                    round_no=r["round_no"],
                    event_type=EventType(r["event_type"]),
                    actor=r["actor"],
                    message=r["message"],
                    payload=json.loads(r["payload_json"] or "{}"),
                    created_at=r["created_at"],
                )
            )
        return result

    def latest_event_seq(self) -> int:
        with self.db.transaction() as conn:
            row = conn.execute("SELECT COALESCE(MAX(seq), 0) AS max_seq FROM events").fetchone()
        return int(row["max_seq"]) if row else 0

    def record_external_write(
        self,
        *,
        run_id: str,
        round_no: int,
        target: str,
        action: str,
        status: str,
        external_id: str | None = None,
        request_path: str | None = None,
        response_path: str | None = None,
        readback_path: str | None = None,
        error_message: str | None = None,
    ) -> int:
        with self.db.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO external_writes (
                    run_id, round_no, target, action, external_id,
                    request_path, response_path, readback_path,
                    status, error_message, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    round_no,
                    target,
                    action,
                    external_id,
                    request_path,
                    response_path,
                    readback_path,
                    status,
                    error_message,
                    utc_now_iso(),
                ),
            )
            return int(cur.lastrowid)

    # ------------------------------------------------------------------ Dashboard & Lists

    def list_runs_summary(
        self,
        *,
        stage: str | None = None,
        domain: str | None = None,
        search: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if stage:
            clauses.append("stage = ?")
            params.append(stage)
        if domain:
            clauses.append("domain = ?")
            params.append(domain)
        if search:
            clauses.append("(run_id LIKE ? OR domain LIKE ? OR subdomain LIKE ? OR reference_id LIKE ?)")
            like = f"%{search}%"
            params.extend([like, like, like, like])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.db.transaction() as conn:
            rows = conn.execute(
                f"SELECT * FROM runs {where} ORDER BY updated_at DESC", params
            ).fetchall()

        items: list[dict[str, Any]] = []
        for row in rows:
            d = dict(row)
            d["aidp_submitted"] = bool(d["aidp_submitted"])
            try:
                state = self.file_store.load_state(d["run_id"])
                d["next_action"] = get_next_action_label(state)
                d["allowed_actions"] = get_allowed_actions(state)
            except Exception:
                d["next_action"] = "检查状态文件"
                d["allowed_actions"] = []
            items.append(d)
        return items

    def get_dashboard_counts(self) -> dict[str, int]:
        """PRD §6.1 汇总计数：进行中、等待人工操作、待复核、待上传、需重试、已完成、出错"""
        with self.db.transaction() as conn:
            rows = conn.execute("SELECT stage, last_error FROM runs").fetchall()

        counts = {
            "in_progress": 0,
            "awaiting_manual": 0,
            "pending_review": 0,
            "pending_upload": 0,
            "retry_required": 0,
            "finished": 0,
            "error": 0,
            "total": len(rows),
        }
        for row in rows:
            stage = row["stage"]
            if row["last_error"]:
                counts["error"] += 1
            if stage in (RunStage.DRAFT.value, RunStage.NEXT_ROUND.value, RunStage.READY_FOR_DOUBAO.value):
                counts["in_progress"] += 1
            elif stage == RunStage.AWAITING_USER_EXECUTION.value:
                counts["awaiting_manual"] += 1
            elif stage in (RunStage.READY_FOR_REVIEW.value, RunStage.PENDING_VERIFICATION.value):
                counts["pending_review"] += 1
            elif stage == RunStage.REVIEWED.value:
                counts["pending_upload"] += 1
            elif stage == RunStage.RETRY_REQUIRED.value:
                counts["retry_required"] += 1
            elif stage in (RunStage.FINISHED.value, RunStage.FEISHU_UPLOADED.value):
                counts["finished"] += 1
        return counts

    # ------------------------------------------------------------------ Recovery / Reindex

    def reindex_from_filesystem(self) -> dict[str, int]:
        """Rebuild SQLite run & review indexes from authoritative runs/<run_id>/ files."""
        indexed_runs = 0
        indexed_reviews = 0
        for run_id in self.file_store.list_run_ids():
            state = self.file_store.load_state(run_id)
            self.sync_run_state(state)
            indexed_runs += 1
            for rnd in state.rounds:
                rev = self.file_store.load_execution_review(run_id, rnd.round)
                if rev is not None:
                    self.sync_execution_review(rev)
                    indexed_reviews += 1
        return {"runs": indexed_runs, "reviews": indexed_reviews}
