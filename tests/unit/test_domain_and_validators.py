"""Unit tests for verdict engine, feedback parser, validators, and cross-platform ZIP."""

from __future__ import annotations

import zipfile
from pathlib import Path

from dogfood_workbench.domain.enums import CheckResult, RunStage, UserVote
from dogfood_workbench.domain.models import ChecklistItem, SourceEntry
from dogfood_workbench.domain.verdict import evaluate_round_verdict
from dogfood_workbench.storage.atomic_fs import build_portable_zip
from dogfood_workbench.validators.import_validator import parse_doubao_feedback
from dogfood_workbench.validators.question_validator import validate_question_and_checklist
from dogfood_workbench.validators.source_validator import build_and_validate_source_manifest


def test_verdict_engine_all_rules() -> None:
    # 1. All pass + like -> finished (round 1)
    v1 = evaluate_round_verdict([CheckResult.PASS, CheckResult.PASS], UserVote.LIKE, round_no=1)
    assert v1.overall_result == CheckResult.PASS
    assert v1.post_confirm_stage == RunStage.REVIEWED
    assert v1.post_feishu_stage == RunStage.FINISHED
    assert not v1.retry_required

    # 2. Any failed -> retry_required (round 1 & 2)
    v2 = evaluate_round_verdict([CheckResult.PASS, CheckResult.FAILED], UserVote.LIKE, round_no=1)
    assert v2.overall_result == CheckResult.FAILED
    assert v2.post_feishu_stage == RunStage.RETRY_REQUIRED
    assert v2.retry_required

    # 3. All pass + dislike -> retry_required (round 2)
    v3 = evaluate_round_verdict([CheckResult.PASS], UserVote.DISLIKE, round_no=2)
    assert v3.post_feishu_stage == RunStage.RETRY_REQUIRED
    assert v3.retry_required

    # 4. Pending only + no failure/dislike -> pending_verification
    v4 = evaluate_round_verdict([CheckResult.PASS, CheckResult.PENDING], UserVote.LIKE, round_no=1)
    assert v4.overall_result == CheckResult.PENDING
    assert v4.post_confirm_stage == RunStage.PENDING_VERIFICATION
    assert not v4.retry_required

    # 5. Round 3 always finishes, never creates round 4
    v5 = evaluate_round_verdict([CheckResult.FAILED], UserVote.DISLIKE, round_no=3)
    assert v5.post_feishu_stage == RunStage.FINISHED
    assert not v5.retry_required


def test_parse_doubao_feedback_valid_and_invalid() -> None:
    good = (
        "反馈内容: https://www.doubao.com/thread/xIrgldC62jZdjfFEE\n"
        "日志 ID: 2026112512542238D6146BC20176B40CB5\n"
        "-------\n"
        "用时 17 分 32 秒\n"
    )
    parsed = parse_doubao_feedback(good)
    assert not parsed.errors
    assert parsed.share_link == "https://www.doubao.com/thread/xIrgldC62jZdjfFEE"
    assert parsed.log_id == "2026112512542238D6146BC20176B40CB5"
    assert parsed.work_duration_seconds == 17 * 60 + 32

    bad_session = "分享链接: chrome://doubao-chat/chat/38455904281421314\n日志 ID: 12345"
    parsed_bad = parse_doubao_feedback(bad_session)
    assert any("chrome://doubao-chat" in e for e in parsed_bad.errors)


def test_source_and_question_validators_enforce_gates(tmp_path: Path) -> None:
    run_dir = tmp_path / "run1"
    (run_dir / "input").mkdir(parents=True)
    (run_dir / "input" / "README.md").write_text("# Real GTFS Project\n", encoding="utf-8")
    (run_dir / "input" / "stops.csv").write_text("stop_id,name\n1,Central\n", encoding="utf-8")

    # Reject synthetic-only sources
    _, syn_errors, _ = build_and_validate_source_manifest(
        run_dir,
        sources=[SourceEntry(id="S1", title="Fake", origin_url="https://example.com", license="MIT", is_synthetic=True)],
        entry_files=["input/README.md"],
    )
    assert any("合成数据" in e for e in syn_errors)

    # Valid real source
    manifest, errors, _ = build_and_validate_source_manifest(
        run_dir,
        sources=[SourceEntry(id="S1", title="MBTA GTFS", origin_url="https://cdn.mbta.com/gtfs.zip", license="MassDOT")],
        entry_files=["input/README.md"],
    )
    assert not errors
    assert manifest.provenance_verified

    # Question missing coverage for output/report.json & non-existent input path
    q_errors, _ = validate_question_and_checklist(
        run_dir=run_dir,
        reference_id="engineering/gtfs_1",
        claim_exists=True,
        has_claim_catalog=True,
        question_md=(
            "先看 `base/input/README.md` 和 `base/input/missing.csv`，整理站点后把结果写入 "
            "`base/output/routes.json` 和 `base/output/report.json`。"
        ),
        checklist=[
            ChecklistItem(
                id="C1",
                requirement="生成 routes.json 并核对字段",
                verification_method="解析 JSON",
                evidence_required="output/routes.json",
            ),
            ChecklistItem(
                id="C1",  # duplicate ID
                requirement="重复 ID 检查",
                verification_method="",
                evidence_required="",
            ),
        ],
        manifest=manifest,
    )
    assert any("missing.csv" in e for e in q_errors)
    assert any("report.json" in e for e in q_errors)
    assert any("重复" in e for e in q_errors)


def test_portable_zip_ignores_os_junk_and_uses_posix_paths(tmp_path: Path) -> None:
    src = tmp_path / "src"
    (src / "sub").mkdir(parents=True)
    (src / "sub" / "data.json").write_text('{"ok": true}\n', encoding="utf-8")
    (src / ".DS_Store").write_bytes(b"junk")

    zip1, sha1, count1 = build_portable_zip(src, tmp_path / "out1.zip", root_prefix="base/output")
    _zip2, sha2, count2 = build_portable_zip(src, tmp_path / "out2.zip", root_prefix="base/output")
    assert count1 == 1 and count2 == 1
    assert sha1 == sha2  # deterministic across invocations
    with zipfile.ZipFile(zip1) as zf:
        names = zf.namelist()
        assert names == ["base/output/sub/data.json"]
