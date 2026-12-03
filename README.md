# Dogfooding Workbench

Cross-platform CLI (`dogfood`) + FastAPI/SSE backend + React SPA workbench for managing end-to-end **Dogfooding** evaluation tasks across macOS, Windows, and Linux.

## Key Capabilities

- **Topic & Quota Planning**: Pin active domain/subdomain scopes, sync claim catalogs, and create balanced task batches.
- **Real Public Material Sourcing**: Fetch real open-source repositories/datasets (GitHub / Zenodo) with provenance & SHA-256 verification, plus verified AI material curation fallback.
- **Multi-Engine AI Generation & Review**:
  - Supports OpenAI-compatible APIs, local **Codex CLI** (`codex exec`), local **AGY CLI** (`agy --print`), and offline manual JSON mode with per-stage provider routing and transient-error retry.
  - Enforces single-line plain-text questions (zero newlines, zero Markdown formatting symbols, zero local host paths, zero multi-round context leakage).
  - Supports 3 difficulty tiers (`standard`, `hard`, `expert`), targeted warning remediation, and 0-warning autopilot approval/export.
- **Isolated Multi-Round Execution (R1 / R2 / R3)**:
  - Per-round frozen `question.md` & `checklist.json` snapshots inside `rounds/round-N/`.
  - Dedicated physically isolated sibling Doubao workspaces (`runs/<run_id>-r2`, `runs/<run_id>-r3`) with automatic output discovery on import.
  - Built-in support for `> 1h` manual timeout stop (allows empty output, skips AI review, marks `failed + dislike` directly).
- **Automated AI Review & Neutral QC Screenshots**:
  - Up to 10-way concurrent AI review + auto-confirm (`like` / `dislike`) + neutral 3-column QC comparison screenshots (rendered only for non-passing/disliked items, stripped of AI/tool traces).
- **Feishu Bitable & AIDP Closed Loop**:
  - Online Feishu Base/Sheet writeback via `lark-cli` (auto-populates annotator, work date, origin log ID, attachments, and live readback verification) + batch Feishu upload.
  - Standalone `dogfooding-aidp-upload` skill + immutable-guard AIDP batch manifest export, reconciliation, and final audit.

## Quick Start

### 1. Install Dependencies

```bash
uv sync --extra dev
cd frontend && npm install && npm run build && cd ..
```

### 2. Initialize a Workspace & Start the Workbench

```bash
uv run dogfood init --workspace ./workspace
uv run dogfood serve --workspace ./workspace --host 127.0.0.1 --port 8765
```

Open `http://127.0.0.1:8765` in your browser and configure your AI provider and Feishu target in **设置与体检 (Settings)**.

### 3. Run Tests & Linter

```bash
uv run ruff check src tests
uv run pytest -v
```
