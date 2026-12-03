"""AIDP upload manifest schemas, per-round & batch manifest builders (PRD §5.10 / MVP-3)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from dogfood_workbench.domain.enums import CheckResult, UserVote
from dogfood_workbench.domain.models import RunState, utc_now_iso
from dogfood_workbench.domain.state_machine import WorkbenchError
from dogfood_workbench.storage.atomic_fs import (
    build_portable_zip,
    sha256_file,
    sha256_text,
    to_posix_rel,
)
from dogfood_workbench.validators.question_validator import normalize_question_single_line


class AidpArtifactSpec(BaseModel):
    role: str  # attachment | product | screenshot
    rel_path: str
    filename: str
    sha256: str
    size_bytes: int


class AidpImmutableGuard(BaseModel):
    """Fingerprints proving AIDP upload never altered confirmed question, checklist, result, or products."""

    question_sha256: str
    checklist_sha256: str
    input_zip_sha256: str
    product_zip_sha256: str
    overall_result: str
    user_vote: str


class AidpUploadManifest(BaseModel):
    """Traceable per-round upload manifest consumed by the standalone AIDP upload Skill (PRD §5.10)."""

    schema_version: str = "1.0"
    generated_at: str = Field(default_factory=utc_now_iso)
    run_id: str
    round: int
    feishu_record_id: str
    domain: str
    subdomain: str
    software: str = ""
    reference_id: str
    reference_change: str = ""
    log_id: str
    first_round_log_id: str = ""  # Empty for round 1; fixed R1 Doubao log_id for round 2 & 3
    share_link: str = ""
    execution_result: str
    user_vote: str = ""
    feedback_summary: str = ""
    question_path: str
    question_plain_text: str = ""
    checklist_path: str
    attachments: list[str] = Field(default_factory=list)
    products: list[str] = Field(default_factory=list)
    screenshots: list[str] = Field(default_factory=list)
    artifact_specs: list[AidpArtifactSpec] = Field(default_factory=list)
    immutable_guard: AidpImmutableGuard
    reconcile_command: str


class AidpBatchManifest(BaseModel):
    schema_version: str = "1.0"
    generated_at: str = Field(default_factory=utc_now_iso)
    workspace_root: str
    total_items: int
    items: list[AidpUploadManifest] = Field(default_factory=list)


class AidpReceiptItem(BaseModel):
    """One submitted item returned by the standalone AIDP Skill for batch reconciliation."""

    run_id: str
    round: int
    task_id: str
    feishu_record_id: str = ""
    log_id: str = ""
    submitted_at: str = Field(default_factory=utc_now_iso)


class AidpAuditCheck(BaseModel):
    name: str
    passed: bool
    detail: str


class AidpFinalAuditReport(BaseModel):
    run_id: str
    round: int
    audited_at: str = Field(default_factory=utc_now_iso)
    passed: bool
    feishu_record_id: str = ""
    aidp_task_id: str = ""
    feishu_status: str = ""
    checks: list[AidpAuditCheck] = Field(default_factory=list)


def build_round_aidp_manifest(
    *,
    state: RunState,
    round_no: int,
    run_dir: Path,
    question_md: str,
    checklist_json_str: str,
) -> AidpUploadManifest:
    """Build and validate a traceable AidpUploadManifest for a specific round."""
    rnd = state.get_round(round_no)
    rnd_dir = run_dir / "rounds" / f"round-{round_no}"
    exports_dir = run_dir / "exports"

    errors: list[str] = []
    if not question_md.strip():
        errors.append("缺少已确认的题目文件 question.md。")
    if not checklist_json_str.strip():
        errors.append("缺少已确认的 Checklist 文件 checklist.json。")
    if not (rnd.doubao.log_id or "").strip():
        errors.append(f"Round {round_no} 缺少豆包日志 ID（log_id），无法建立 AIDP 追溯映射。")
    if round_no > 1 and not (state.first_round_log_id or "").strip():
        errors.append(f"Round {round_no} 缺少首轮豆包日志 ID（first_round_log_id），无法填写 AIDP 原ID。")
    if not (rnd_dir / "output").exists():
        errors.append(f"Round {round_no} 缺少产物目录 rounds/round-{round_no}/output。")
    if errors:
        raise WorkbenchError(
            "无法导出 AIDP 上传清单：\n- " + "\n- ".join(errors),
            error_code="AIDP_EXPORT_PRECONDITION_FAILED",
            status_code=400,
            details={"errors": errors},
        )

    input_zip = exports_dir / f"input-round-{round_no}.zip"
    product_zip = exports_dir / f"product-round-{round_no}.zip"
    if not input_zip.exists():
        rnd_in = rnd_dir / "input"
        build_portable_zip(rnd_in if rnd_in.exists() else run_dir / "input", input_zip, root_prefix="base/input")
    if not product_zip.exists():
        build_portable_zip(rnd_dir / "output", product_zip, root_prefix="base/output")

    in_sha = sha256_file(input_zip)
    prod_sha = sha256_file(product_zip)
    in_rel = to_posix_rel(input_zip, run_dir)
    prod_rel = to_posix_rel(product_zip, run_dir)

    specs: list[AidpArtifactSpec] = [
        AidpArtifactSpec(
            role="attachment",
            rel_path=in_rel,
            filename=input_zip.name,
            sha256=in_sha,
            size_bytes=input_zip.stat().st_size,
        ),
        AidpArtifactSpec(
            role="product",
            rel_path=prod_rel,
            filename=product_zip.name,
            sha256=prod_sha,
            size_bytes=product_zip.stat().st_size,
        ),
    ]

    screenshots: list[str] = []
    cmp_png = rnd_dir / "screenshots" / "checklist-comparison.png"
    if cmp_png.exists():
        cmp_rel = to_posix_rel(cmp_png, run_dir)
        screenshots.append(cmp_rel)
        specs.append(
            AidpArtifactSpec(
                role="screenshot",
                rel_path=cmp_rel,
                filename=cmp_png.name,
                sha256=sha256_file(cmp_png),
                size_bytes=cmp_png.stat().st_size,
            )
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

    fb_raw = (
        (rnd_dir / "feedback_raw.txt").read_text(encoding="utf-8").strip()
        if (rnd_dir / "feedback_raw.txt").exists()
        else ""
    )
    fb_summary = fb_raw
    if rnd.review.vote_reason:
        fb_summary = f"{fb_raw}\n\n{rnd.review.vote_reason}".strip()

    first_round_id = "" if round_no == 1 else (state.first_round_log_id or "")
    feishu_rec_id = rnd.feishu.record_id or state.feishu.record_id or ""

    guard = AidpImmutableGuard(
        question_sha256=rnd.question_sha256 or sha256_text(question_md),
        checklist_sha256=rnd.checklist_sha256 or sha256_text(checklist_json_str),
        input_zip_sha256=in_sha,
        product_zip_sha256=prod_sha,
        overall_result=(rnd.review.overall_result or CheckResult.PENDING).value,
        user_vote=rnd.review.user_vote.value,
    )

    reconcile_cmd = (
        f"dogfood aidp reconcile {state.run_id} --round {round_no} --task-id <aidp_task_id>"
    )

    q_rel = (
        f"rounds/round-{round_no}/question.md"
        if (rnd_dir / "question.md").exists()
        else state.question.question_path
    )
    c_rel = (
        f"rounds/round-{round_no}/checklist.json"
        if (rnd_dir / "checklist.json").exists()
        else state.question.checklist_path
    )

    return AidpUploadManifest(
        run_id=state.run_id,
        round=round_no,
        feishu_record_id=feishu_rec_id,
        domain=state.question.domain,
        subdomain=state.question.subdomain,
        software=state.question.software,
        reference_id=state.question.reference_id,
        reference_change=state.question.reference_change,
        log_id=rnd.doubao.log_id or "",
        first_round_log_id=first_round_id,
        share_link=rnd.doubao.share_link or "",
        execution_result=result_cn,
        user_vote=vote_cn,
        feedback_summary=fb_summary,
        question_path=q_rel,
        question_plain_text=normalize_question_single_line(question_md),
        checklist_path=c_rel,
        attachments=[in_rel],
        products=[prod_rel],
        screenshots=screenshots,
        artifact_specs=specs,
        immutable_guard=guard,
        reconcile_command=reconcile_cmd,
    )


def verify_manifest_immutability(
    *,
    manifest: AidpUploadManifest,
    state: RunState,
    run_dir: Path,
    question_md: str,
    checklist_json_str: str,
) -> list[AidpAuditCheck]:
    """Verify local artifacts and confirmed fields have not drifted since AIDP export."""
    rnd = state.get_round(manifest.round)
    checks: list[AidpAuditCheck] = []

    # 1. Round origin ID invariant
    expected_origin = "" if manifest.round == 1 else (state.first_round_log_id or "")
    origin_ok = manifest.first_round_log_id == expected_origin and (
        manifest.round == 1 or bool(manifest.first_round_log_id)
    )
    checks.append(
        AidpAuditCheck(
            name="origin_id_invariant",
            passed=origin_ok,
            detail=(
                "Round 1 原ID为空"
                if manifest.round == 1 and origin_ok
                else f"Round {manifest.round} 原ID={manifest.first_round_log_id!r} (期望 {expected_origin!r})"
            ),
        )
    )

    # 2. Confirmed execution result & vote untouched
    cur_res = (rnd.review.overall_result or CheckResult.PENDING).value
    cur_vote = rnd.review.user_vote.value
    review_ok = (
        cur_res == manifest.immutable_guard.overall_result
        and cur_vote == manifest.immutable_guard.user_vote
    )
    checks.append(
        AidpAuditCheck(
            name="review_verdict_immutable",
            passed=review_ok,
            detail=f"result={cur_res} (期望 {manifest.immutable_guard.overall_result}), vote={cur_vote} (期望 {manifest.immutable_guard.user_vote})",
        )
    )

    # 3. Question & checklist hash integrity (compared to round's frozen hash if round != current)
    q_hash = rnd.question_sha256 or sha256_text(question_md)
    c_hash = rnd.checklist_sha256 or sha256_text(checklist_json_str)
    q_ok = q_hash == manifest.immutable_guard.question_sha256 and c_hash == manifest.immutable_guard.checklist_sha256
    checks.append(
        AidpAuditCheck(
            name="question_checklist_immutable",
            passed=q_ok,
            detail="题目与 Checklist 哈希与导出清单一致" if q_ok else "题目或 Checklist 哈希发生漂移",
        )
    )

    # 4. Attachment & product ZIP hashes intact on disk
    for spec in manifest.artifact_specs:
        fpath = run_dir / spec.rel_path
        if not fpath.exists():
            checks.append(
                AidpAuditCheck(
                    name=f"artifact_{spec.role}_exists",
                    passed=False,
                    detail=f"缺少文件 {spec.rel_path}",
                )
            )
        else:
            actual_sha = sha256_file(fpath)
            ok = actual_sha == spec.sha256
            checks.append(
                AidpAuditCheck(
                    name=f"artifact_{spec.role}_sha256",
                    passed=ok,
                    detail=f"{spec.rel_path} SHA-256 {'一致' if ok else '发生变更'}",
                )
            )

    return checks


def check_live_feishu_match_for_reconcile(
    *,
    live_fields: dict[str, Any],
    state: RunState,
    round_no: int,
    field_map: dict[str, str],
) -> list[str]:
    """Verify the target Feishu record matches domain, subdomain, log_id, and share_link before reconcile
    (SKILL.md §S7: 回填前按领域、轮次、分享链接和日志 ID 匹配飞书记录，不能只按标题猜记录).
    """
    rnd = state.get_round(round_no)
    mismatches: list[str] = []

    def _str_val(v: Any) -> str:
        if isinstance(v, list):
            return str(v[0]) if v else ""
        return str(v or "").strip()

    checks = [
        (field_map.get("domain", "领域"), state.question.domain),
        (field_map.get("subdomain", "子领域"), state.question.subdomain),
        (field_map.get("log_id", "日志ID"), rnd.doubao.log_id or ""),
    ]
    if rnd.doubao.share_link:
        checks.append((field_map.get("share_link", "分享链接"), rnd.doubao.share_link))

    for col, expected in checks:
        if not expected:
            continue
        actual = _str_val(live_fields.get(col))
        if actual != expected.strip():
            mismatches.append(f"字段「{col}」不匹配：飞书={actual!r}，本地={expected!r}")
    return mismatches
