-- Migration v3: allow multiple subdomains to share the same reference_id in catalog_claims
-- and store priority / claim_status / claimants from Feishu claim tables.

CREATE TABLE IF NOT EXISTS catalog_claims_v3 (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    reference_id    TEXT NOT NULL,
    domain          TEXT NOT NULL,
    subdomain       TEXT NOT NULL,
    software        TEXT NOT NULL DEFAULT '',
    title           TEXT NOT NULL DEFAULT '',
    summary         TEXT NOT NULL DEFAULT '',
    priority        TEXT NOT NULL DEFAULT '',
    claim_status    TEXT NOT NULL DEFAULT '',
    claimants       TEXT NOT NULL DEFAULT '',
    source_type     TEXT NOT NULL,
    source_ref      TEXT NOT NULL,
    synced_at       TEXT NOT NULL,
    UNIQUE(reference_id, domain, subdomain)
);

INSERT OR IGNORE INTO catalog_claims_v3
    (reference_id, domain, subdomain, software, title, summary, source_type, source_ref, synced_at)
SELECT reference_id, domain, subdomain, software, title, summary, source_type, source_ref, synced_at
FROM catalog_claims;

DROP TABLE catalog_claims;
ALTER TABLE catalog_claims_v3 RENAME TO catalog_claims;

CREATE INDEX IF NOT EXISTS idx_catalog_claims_ref ON catalog_claims(reference_id);
CREATE INDEX IF NOT EXISTS idx_catalog_claims_domain ON catalog_claims(domain, subdomain);
