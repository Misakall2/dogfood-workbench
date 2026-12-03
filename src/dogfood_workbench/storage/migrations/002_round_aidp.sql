-- Migration v2: per-round AIDP tracking and global task_id uniqueness

ALTER TABLE rounds ADD COLUMN aidp_manifest_path TEXT;
ALTER TABLE rounds ADD COLUMN aidp_task_id TEXT;
ALTER TABLE rounds ADD COLUMN aidp_submitted INTEGER NOT NULL DEFAULT 0;
ALTER TABLE rounds ADD COLUMN aidp_verified INTEGER NOT NULL DEFAULT 0;

CREATE UNIQUE INDEX IF NOT EXISTS idx_rounds_unique_aidp_task_id
    ON rounds(aidp_task_id)
    WHERE aidp_task_id IS NOT NULL AND aidp_task_id != '';
