"""Filesystem store for runs/<run_id>/ layout with atomic persistence."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

from dogfood_workbench.domain.models import (
    AutoCheckReport,
    ChecklistItem,
    EventRecord,
    ExecutionReview,
    QuestionContext,
    RunState,
    SourceManifest,
    utc_now_iso,
)
from dogfood_workbench.storage.atomic_fs import (
    append_jsonl,
    atomic_write_json,
    atomic_write_text,
    copy_tree_clean,
)


class RunFileStore:
    def __init__(self, workspace_root: Path, runs_dir: Path) -> None:
        self.workspace_root = workspace_root.resolve()
        self.runs_dir = runs_dir.resolve()
        self.runs_dir.mkdir(parents=True, exist_ok=True)

    def run_dir(self, run_id: str) -> Path:
        return self.runs_dir / run_id

    def round_dir(self, run_id: str, round_no: int) -> Path:
        return self.run_dir(run_id) / "rounds" / f"round-{round_no}"

    def doubao_workspace_dir(self, run_id: str, round_no: int) -> Path:
        """Top-level folder under runs/ that the user opens in Doubao for a given round.

        - Round 1: runs/<run_id>
        - Round 2+: runs/<run_id>-r<N> (physically isolated sibling folder with only input/ and output/)
        """
        if round_no <= 1:
            return self.run_dir(run_id)
        return self.runs_dir / f"{run_id}-r{round_no}"

    def stage_external_round_workspace(
        self, run_id: str, round_no: int, *, reset_output: bool = False
    ) -> Path:
        """Create/refresh top-level sibling Doubao workspace runs/<run_id>-r<N>/ for round >= 2.

        Contains ONLY clean original input/ and an empty output/ directory so Doubao cannot see
        previous rounds' artifacts, and omits state.json so list_run_ids() ignores it.
        """
        ws_dir = self.doubao_workspace_dir(run_id, round_no)
        if round_no <= 1:
            return ws_dir
        ws_dir.mkdir(parents=True, exist_ok=True)
        src_input = self.run_dir(run_id) / "input"
        dst_input = ws_dir / "input"
        copy_tree_clean(src_input, dst_input)
        out_dir = ws_dir / "output"
        if reset_output and out_dir.exists():
            import shutil

            shutil.rmtree(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        return ws_dir

    def ai_dir(self, run_id: str) -> Path:
        return self.run_dir(run_id) / "ai"

    def exports_dir(self, run_id: str) -> Path:
        return self.run_dir(run_id) / "exports"

    def init_run_dirs(self, run_id: str) -> Path:
        rdir = self.run_dir(run_id)
        for sub in [
            rdir / "input",
            rdir / "ai" / "archive",
            rdir / "exports",
            self.round_dir(run_id, 1) / "output",
            self.round_dir(run_id, 1) / "screenshots",
        ]:
            sub.mkdir(parents=True, exist_ok=True)
        return rdir

    def init_round_dirs(self, run_id: str, round_no: int) -> Path:
        rdir = self.round_dir(run_id, round_no)
        (rdir / "output").mkdir(parents=True, exist_ok=True)
        (rdir / "screenshots").mkdir(parents=True, exist_ok=True)
        return rdir

    def stage_isolated_round_input(self, run_id: str, round_no: int) -> Path:
        """Prepare clean read-only input copy for round N from top-level original input/ only.

        Never copies previous round output, solver, zips, logs, or screenshots.
        """
        src_input = self.run_dir(run_id) / "input"
        dst_input = self.round_dir(run_id, round_no) / "input"
        copy_tree_clean(src_input, dst_input)
        return dst_input

    def save_state(self, state: RunState) -> Path:
        path = self.run_dir(state.run_id) / "state.json"
        atomic_write_json(path, state.model_dump(mode="json"))
        return path

    def load_state(self, run_id: str) -> RunState:
        path = self.run_dir(run_id) / "state.json"
        if not path.exists():
            raise FileNotFoundError(f"Run state not found for '{run_id}'")
        return RunState.model_validate_json(path.read_text(encoding="utf-8"))

    def list_run_ids(self) -> list[str]:
        if not self.runs_dir.exists():
            return []
        return sorted(
            p.name
            for p in self.runs_dir.iterdir()
            if p.is_dir() and (p / "state.json").exists()
        )

    def save_question_context(self, run_id: str, ctx: QuestionContext) -> Path:
        path = self.run_dir(run_id) / "question_context.json"
        atomic_write_json(path, ctx.model_dump(mode="json"))
        return path

    def load_question_context(self, run_id: str) -> QuestionContext:
        path = self.run_dir(run_id) / "question_context.json"
        return QuestionContext.model_validate_json(path.read_text(encoding="utf-8"))

    def save_source_manifest(self, run_id: str, manifest: SourceManifest) -> Path:
        path = self.run_dir(run_id) / "source_manifest.json"
        atomic_write_json(path, manifest.model_dump(mode="json"))
        return path

    def load_source_manifest(self, run_id: str) -> SourceManifest:
        path = self.run_dir(run_id) / "source_manifest.json"
        return SourceManifest.model_validate_json(path.read_text(encoding="utf-8"))

    def save_question_and_checklist(
        self,
        run_id: str,
        question_md: str,
        checklist: list[ChecklistItem],
        *,
        round_no: int | None = None,
    ) -> tuple[Path, Path]:
        q_path = self.run_dir(run_id) / "question.md"
        c_path = self.run_dir(run_id) / "checklist.json"
        cleaned_q = question_md.strip()
        checklist_payload = [c.model_dump(mode="json") for c in checklist]
        atomic_write_text(q_path, cleaned_q)
        atomic_write_json(c_path, checklist_payload)
        if round_no is not None:
            rnd_dir = self.round_dir(run_id, round_no)
            rnd_dir.mkdir(parents=True, exist_ok=True)
            atomic_write_text(rnd_dir / "question.md", cleaned_q)
            atomic_write_json(rnd_dir / "checklist.json", checklist_payload)
        return q_path, c_path

    def load_question_text(self, run_id: str) -> str:
        q_path = self.run_dir(run_id) / "question.md"
        return q_path.read_text(encoding="utf-8") if q_path.exists() else ""

    def load_round_question_text(self, run_id: str, round_no: int) -> str:
        rq_path = self.round_dir(run_id, round_no) / "question.md"
        if rq_path.exists():
            return rq_path.read_text(encoding="utf-8")
        return self.load_question_text(run_id)

    def load_checklist(self, run_id: str) -> list[ChecklistItem]:
        c_path = self.run_dir(run_id) / "checklist.json"
        if not c_path.exists():
            return []
        raw = json.loads(c_path.read_text(encoding="utf-8"))
        return [ChecklistItem.model_validate(item) for item in raw]

    def load_round_checklist(self, run_id: str, round_no: int) -> list[ChecklistItem]:
        rc_path = self.round_dir(run_id, round_no) / "checklist.json"
        if rc_path.exists():
            raw = json.loads(rc_path.read_text(encoding="utf-8"))
            return [ChecklistItem.model_validate(item) for item in raw]
        return self.load_checklist(run_id)

    def save_ai_artifact(
        self,
        run_id: str,
        filename: str,
        payload: dict[str, Any],
        *,
        round_no: int,
    ) -> Path:
        """Save latest ai/<filename> and keep an immutable timestamped archive copy."""
        ai_root = self.ai_dir(run_id)
        latest = ai_root / filename
        atomic_write_json(latest, payload)
        stamp = utc_now_iso().replace(":", "-")
        stem = Path(filename).stem
        suffix = Path(filename).suffix
        archive = ai_root / "archive" / f"r{round_no}_{stamp}_{uuid.uuid4().hex[:6]}_{stem}{suffix}"
        atomic_write_json(archive, payload)
        return latest

    def load_json_if_exists(self, path: Path) -> dict[str, Any] | None:
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def save_auto_check(self, run_id: str, round_no: int, report: AutoCheckReport) -> Path:
        path = self.round_dir(run_id, round_no) / "auto_check.json"
        atomic_write_json(path, report.model_dump(mode="json"))
        return path

    def load_auto_check(self, run_id: str, round_no: int) -> AutoCheckReport | None:
        path = self.round_dir(run_id, round_no) / "auto_check.json"
        if not path.exists():
            return None
        return AutoCheckReport.model_validate_json(path.read_text(encoding="utf-8"))

    def save_execution_review(self, run_id: str, round_no: int, review: ExecutionReview) -> Path:
        path = self.round_dir(run_id, round_no) / "execution_review.json"
        atomic_write_json(path, review.model_dump(mode="json"))
        return path

    def load_execution_review(self, run_id: str, round_no: int) -> ExecutionReview | None:
        path = self.round_dir(run_id, round_no) / "execution_review.json"
        if not path.exists():
            return None
        return ExecutionReview.model_validate_json(path.read_text(encoding="utf-8"))

    def append_event_file(self, event: EventRecord) -> Path:
        path = self.run_dir(event.run_id) / "events.jsonl"
        append_jsonl(path, event.model_dump(mode="json"))
        return path
