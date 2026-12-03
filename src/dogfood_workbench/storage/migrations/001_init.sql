-- Dogfooding Workbench initial schema (v1)

CREATE TABLE IF NOT EXISTS schema_migrations (
    version     INTEGER PRIMARY KEY,
    applied_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS catalog_domains (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    domain          TEXT NOT NULL,
    subdomain       TEXT NOT NULL,
    domain_slug     TEXT NOT NULL,
    subdomain_slug  TEXT NOT NULL,
    is_paused       INTEGER NOT NULL DEFAULT 0,
    pause_reason    TEXT,
    reference_doc   TEXT,
    UNIQUE(domain, subdomain)
);

CREATE TABLE IF NOT EXISTS catalog_claims (
    reference_id    TEXT PRIMARY KEY,
    domain          TEXT NOT NULL,
    subdomain       TEXT NOT NULL,
    software        TEXT NOT NULL DEFAULT '',
    title           TEXT NOT NULL DEFAULT '',
    summary         TEXT NOT NULL DEFAULT '',
    source_type     TEXT NOT NULL,
    source_ref      TEXT NOT NULL,
    synced_at       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    run_id                TEXT PRIMARY KEY,
    title_slug            TEXT NOT NULL,
    domain                TEXT NOT NULL,
    subdomain             TEXT NOT NULL,
    software              TEXT NOT NULL DEFAULT '',
    reference_id          TEXT NOT NULL,
    stage                 TEXT NOT NULL,
    current_round         INTEGER NOT NULL DEFAULT 1 CHECK (current_round BETWEEN 1 AND 3),
    ai_question_status    TEXT NOT NULL DEFAULT 'pending',
    doubao_status         TEXT NOT NULL DEFAULT 'not_started',
    ai_review_status      TEXT NOT NULL DEFAULT 'pending',
    feishu_status         TEXT NOT NULL DEFAULT 'not_uploaded',
    aidp_status           TEXT NOT NULL DEFAULT 'not_exported',
    first_round_log_id    TEXT,
    feishu_record_id      TEXT,
    aidp_task_id          TEXT,
    aidp_submitted        INTEGER NOT NULL DEFAULT 0,
    last_error            TEXT,
    rel_dir               TEXT NOT NULL,
    created_at            TEXT NOT NULL,
    updated_at            TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS rounds (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id                TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
    round_no              INTEGER NOT NULL CHECK (round_no BETWEEN 1 AND 3),
    stage                 TEXT NOT NULL,
    doubao_project_name   TEXT NOT NULL,
    question_sha256       TEXT,
    checklist_sha256      TEXT,
    revision_reason       TEXT,
    revision_summary      TEXT,
    doubao_log_id         TEXT,
    share_link            TEXT,
    feedback_raw_path     TEXT,
    work_duration_seconds INTEGER,
    duration_status       TEXT NOT NULL DEFAULT 'unverified',
    auto_check_passed     INTEGER,
    ai_overall_result     TEXT,
    final_overall_result  TEXT,
    user_vote             TEXT,
    vote_reason           TEXT,
    review_confirmed      INTEGER NOT NULL DEFAULT 0,
    feishu_record_id      TEXT,
    feishu_origin_id      TEXT,
    feishu_status         TEXT,
    feishu_verified       INTEGER NOT NULL DEFAULT 0,
    created_at            TEXT NOT NULL,
    updated_at            TEXT NOT NULL,
    UNIQUE(run_id, round_no)
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_rounds_unique_log_id
    ON rounds(doubao_log_id)
    WHERE doubao_log_id IS NOT NULL AND doubao_log_id != '';

CREATE TABLE IF NOT EXISTS checklist_results (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id                TEXT NOT NULL,
    round_no              INTEGER NOT NULL,
    item_id               TEXT NOT NULL,
    requirement           TEXT NOT NULL,
    verification_method   TEXT NOT NULL,
    evidence_required     TEXT NOT NULL,
    auto_status           TEXT NOT NULL DEFAULT 'not_run',
    auto_detail           TEXT,
    ai_status             TEXT,
    final_status          TEXT,
    observed_value        TEXT,
    evidence_path         TEXT,
    reason                TEXT,
    is_overridden         INTEGER NOT NULL DEFAULT 0,
    UNIQUE(run_id, round_no, item_id),
    FOREIGN KEY (run_id, round_no) REFERENCES rounds(run_id, round_no) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS review_overrides (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id          TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
    round_no        INTEGER NOT NULL,
    target_type     TEXT NOT NULL,
    target_id       TEXT NOT NULL,
    before_value    TEXT NOT NULL,
    after_value     TEXT NOT NULL,
    reason          TEXT NOT NULL,
    actor           TEXT NOT NULL,
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    seq             INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id        TEXT NOT NULL UNIQUE,
    run_id          TEXT NOT NULL,
    round_no        INTEGER,
    event_type      TEXT NOT NULL,
    actor           TEXT NOT NULL DEFAULT 'system',
    message         TEXT NOT NULL DEFAULT '',
    payload_json    TEXT NOT NULL DEFAULT '{}',
    created_at      TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_events_run_seq ON events(run_id, seq);

CREATE TABLE IF NOT EXISTS external_writes (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id          TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
    round_no        INTEGER NOT NULL,
    target          TEXT NOT NULL,
    action          TEXT NOT NULL,
    external_id     TEXT,
    request_path    TEXT,
    response_path   TEXT,
    readback_path   TEXT,
    status          TEXT NOT NULL,
    error_message   TEXT,
    created_at      TEXT NOT NULL
);
