# dogfooding-aidp-upload Skill

Standalone, portable Skill designed for **Dogfooding Workbench (MVP-3)**.

## What It Does

1. Consumes traceable manifests exported by `dogfood aidp export` or `dogfood aidp batch-export`.
2. Guides/automates uploading per-round tasks and ZIP/screenshot artifacts to the AIDP platform without re-running Doubao or altering confirmed fields.
3. Reconciles returned platform `task_id` values back into Workbench and Feishu (`题目ID` + `状态 = 平台提交`) via `dogfood aidp reconcile` / `dogfood aidp batch-reconcile`.
4. Runs final immutability and status auditing via `dogfood aidp verify`.

## Files

- `SKILL.md`: Main Skill procedure and strict safety boundaries.
- `references/manifest-schema.md`: Complete field specification for `aidp-upload.json`, `aidp-batch-manifest.json`, and `aidp-receipts.json`.
- `MANIFEST.json`: Portable package metadata and SHA-256 checksum.
