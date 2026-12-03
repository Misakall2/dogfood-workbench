export interface DashboardCounts {
  in_progress: number;
  awaiting_manual: number;
  pending_review: number;
  pending_upload: number;
  retry_required: number;
  finished: number;
  error: number;
  total: number;
}

export interface DomainCoverage {
  domain: string;
  subdomain: string;
  domain_slug: string;
  subdomain_slug: string;
  is_paused: boolean;
  pause_reason?: string | null;
  run_count: number;
  claim_count: number;
}

export interface RoundSummaryItem {
  round: number;
  is_current: boolean;
  stage: string;
  ai_question_status: string;
  doubao_status: string;
  ai_review_status: string;
  overall_result?: string | null;
  user_vote?: string;
  feishu_record_id?: string | null;
  feishu_status: string;
  aidp_submitted: boolean;
  aidp_task_id?: string | null;
  aidp_status: string;
  log_id?: string | null;
  origin_id?: string | null;
  doubao_work_dir?: string;
  next_action: string;
}

export interface RunSummary {
  run_id: string;
  title_slug: string;
  domain: string;
  subdomain: string;
  software: string;
  reference_id: string;
  stage: string;
  current_round: number;
  ai_question_status: string;
  doubao_status: string;
  ai_review_status: string;
  feishu_status: string;
  aidp_status: string;
  first_round_log_id?: string | null;
  feishu_record_id?: string | null;
  aidp_task_id?: string | null;
  aidp_submitted: boolean;
  last_error?: string | null;
  updated_at: string;
  next_action: string;
  allowed_actions: string[];
  doubao_work_dir?: string;
  has_question?: boolean;
  rounds_summary?: RoundSummaryItem[];
}

export interface ChecklistItem {
  id: string;
  requirement: string;
  verification_method: string;
  evidence_required: string;
}

export interface MergedChecklistResult extends ChecklistItem {
  auto_status: string;
  auto_detail: string;
  ai_status?: string | null;
  final_status?: string | null;
  observed_value: string;
  evidence_path: string;
  reason: string;
  is_overridden: boolean;
}

export interface ReviewOverride {
  id: number;
  run_id: string;
  round_no: number;
  target_type: string;
  target_id: string;
  before_value: string;
  after_value: string;
  reason: string;
  actor: string;
  created_at: string;
}

export interface EventRecord {
  seq?: number;
  event_id: string;
  run_id: string;
  round_no?: number | null;
  event_type: string;
  actor: string;
  message: string;
  payload: Record<string, unknown>;
  created_at: string;
}

export interface FileItem {
  rel_path: string;
  name: string;
  size_bytes: number;
}

export interface RoundDetail {
  state: {
    round: number;
    stage: string;
    doubao_project_name: string;
    question_sha256?: string | null;
    checklist_sha256?: string | null;
    doubao_package_path?: string | null;
    doubao: {
      log_id?: string | null;
      share_link?: string | null;
      feedback_raw_path?: string | null;
      feedback_parse_warning?: string | null;
      doubao_result_path?: string | null;
      work_duration_seconds?: number | null;
      duration_status: string;
      imported_at?: string | null;
    };
    review: {
      auto_check_passed?: boolean | null;
      ai_overall_result?: string | null;
      overall_result?: string | null;
      user_vote: string;
      vote_reason: string;
      confirmed: boolean;
    };
    feishu: {
      record_id?: string | null;
      origin_id: string;
      status?: string | null;
      verified: boolean;
    };
    aidp?: {
      manifest_path?: string | null;
      task_id?: string | null;
      submitted: boolean;
      reconciled_at?: string | null;
      verified: boolean;
      verified_at?: string | null;
    };
    revision?: {
      from_round: number;
      reason: string;
      summary: string;
      failure_evidence: string[];
      created_at: string;
    } | null;
  };
  auto_check?: {
    checked_at: string;
    passed: boolean;
    output_file_count: number;
    file_hashes: Record<string, string>;
    findings: Array<{
      check_name: string;
      status: string;
      target_path: string;
      detail: string;
      sha256: string;
    }>;
    reproducible_entrypoints: string[];
    warnings: string[];
  } | null;
  execution_review?: {
    run_id: string;
    round_no: number;
    auto_check_passed?: boolean | null;
    ai_overall_result?: string | null;
    final_overall_result?: string | null;
    user_vote: string;
    vote_reason: string;
    confirmed: boolean;
    confirmed_by: string;
    evidence_gaps: string[];
    revision_suggestions: string[];
    checklist_results: MergedChecklistResult[];
    overrides: ReviewOverride[];
  } | null;
  feedback_raw: string;
  doubao_work_dir?: string;
  question_md?: string;
  checklist?: ChecklistItem[];
  doubao_result_md: string;
  doubao_package_md: string;
  output_files: FileItem[];
  screenshots: FileItem[];
}

export interface RunDetail {
  state: {
    run_id: string;
    title_slug: string;
    stage: string;
    current_round: number;
    ai_question_status: string;
    doubao_status: string;
    ai_review_status: string;
    first_round_log_id?: string | null;
    last_error?: string | null;
    question: {
      reference_id: string;
      domain: string;
      subdomain: string;
      software: string;
      reference_change: string;
      validation_errors: string[];
      warnings: string[];
      approved: boolean;
      approved_by?: string | null;
      approved_at?: string | null;
    };
    feishu: {
      record_id?: string | null;
      status?: string | null;
      verified: boolean;
    };
    aidp: {
      manifest_path?: string | null;
      task_id?: string | null;
      submitted: boolean;
    };
    history: Array<{
      at: string;
      from_stage?: string | null;
      to_stage: string;
      event: string;
      actor: string;
      round_no?: number | null;
      note: string;
    }>;
  };
  allowed_actions: string[];
  next_action: string;
  run_dir?: string;
  doubao_work_dir?: string;
  workspace_root?: string;
  question_md: string;
  question_context?: {
    difficulty_level?: DifficultyLevel;
    difficulty_target?: string;
    custom_instructions?: string;
  } | null;
  checklist: ChecklistItem[];
  input_files?: FileItem[];
  source_manifest: {
    provenance_verified?: boolean;
    entry_files?: string[];
    sources?: Array<{
      id: string;
      title: string;
      origin_url: string;
      version_or_release: string;
      license: string;
      description?: string;
      files?: Array<{ rel_path: string; sha256: string; size_bytes: number }>;
    }>;
  } | null;
  ai_artifacts: {
    generation_request: Record<string, unknown> | null;
    generation_response: Record<string, unknown> | null;
    review_request: Record<string, unknown> | null;
    review_response: Record<string, unknown> | null;
    manual_generation_prompt?: string | null;
    manual_review_prompt?: string | null;
  };
  feishu_export: Record<string, unknown> | null;
  aidp_export: Record<string, unknown> | null;
  export_files: FileItem[];
  rounds_detail: RoundDetail[];
  overrides: ReviewOverride[];
  events: EventRecord[];
}

export interface SubdomainScopeItem {
  key: string; // "领域::子领域"
  domain: string;
  subdomain: string;
  is_paused: boolean;
  pause_reason?: string | null;
  run_count: number;
  claim_count: number;
  is_default_scope: boolean;
}

export interface ClaimItem {
  id?: number;
  reference_id: string;
  domain: string;
  subdomain: string;
  software: string;
  title: string;
  summary: string;
  priority?: string;
  claim_status?: string;
  claimants?: string;
  source_type: string;
  source_ref: string;
}

export type AIProviderName = "manual" | "openai" | "enterprise" | "codex_cli" | "agy_cli";
export type AIProviderOverride = "" | AIProviderName;
export type DifficultyLevel = "standard" | "hard" | "expert";

export interface CliToolStatus {
  bin: string;
  available: boolean;
  resolved_path?: string | null;
}

export interface SettingsSummary {
  workspace_root: string;
  config: {
    workspace_name: string;
    default_actor: string;
    ai: {
      provider: AIProviderName;
      provider_generation: AIProviderOverride;
      provider_review: AIProviderOverride;
      difficulty_level: DifficultyLevel;
      custom_generation_instructions: string;
      batch_concurrency: number;
      model_generation: string;
      model_review: string;
      base_url: string;
      temperature: number;
      timeout_seconds: number;
      api_key_env: string;
      codex_bin: string;
      codex_model: string;
      codex_profile: string;
      codex_sandbox: "read-only" | "workspace-write" | "danger-full-access";
      agy_bin: string;
      agy_model: string;
      agy_effort: "" | "low" | "medium" | "high" | "xhigh" | "max";
      agy_sandbox: boolean;
      cli_timeout_seconds: number;
    };
    catalog: {
      mode: string;
      claim_snapshot: string;
    };
    feishu: {
      enabled: boolean;
      adapter: string;
      table_type: "bitable" | "sheet";
      identity: "user" | "bot";
      base_url: string;
      app_token: string;
      table_id: string;
      sheet_url: string;
      sheet_id: string;
      claim_sheet_url: string;
      claim_sheet_id: string;
      default_status: string;
      verify_attachment_download: boolean;
    };
  };
  secrets: {
    ai_api_key_configured: boolean;
  };
  cli_tools?: {
    codex_cli: CliToolStatus;
    agy_cli: CliToolStatus;
  };
  doctor: {
    workspace_root: string;
    runs_dir_exists: boolean;
    db_exists: boolean;
    ai_provider: string;
    ai_key_present: boolean;
    feishu_enabled: boolean;
    run_count: number;
    reindexed?: { runs: number; reviews: number } | null;
  };
}

async function apiFetch<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(init?.headers || {}) },
    ...init,
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(body.message || body.detail || `HTTP ${res.status}`);
  }
  return body as T;
}

export const api = {
  getDashboard: () =>
    apiFetch<{
      counts: DashboardCounts;
      domains: DomainCoverage[];
      workspace_root: string;
      ai_provider: string;
      ai_provider_generation?: string;
      ai_provider_review?: string;
      feishu_enabled: boolean;
    }>("/api/v1/dashboard"),

  listRuns: (params?: { stage?: string; domain?: string; search?: string }) => {
    const qs = new URLSearchParams();
    if (params?.stage) qs.set("stage", params.stage);
    if (params?.domain) qs.set("domain", params.domain);
    if (params?.search) qs.set("search", params.search);
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return apiFetch<{ runs: RunSummary[] }>(`/api/v1/runs${suffix}`);
  },

  getRun: (runId: string) => apiFetch<RunDetail>(`/api/v1/runs/${encodeURIComponent(runId)}`),

  deleteRun: (runId: string, force = false) =>
    apiFetch<{ deleted: boolean; run_id: string; removed_dir: boolean }>(
      `/api/v1/runs/${encodeURIComponent(runId)}?force=${force}`,
      { method: "DELETE" }
    ),

  batchDeleteRuns: (runIds: string[], force = false) =>
    apiFetch<{ deleted: string[]; errors: Array<{ run_id: string; error: string }> }>(
      "/api/v1/runs/batch-delete",
      {
        method: "POST",
        body: JSON.stringify({ run_ids: runIds, force, actor: "web" }),
      }
    ),

  fileUrl: (runId: string, relPath: string) =>
    `/api/v1/runs/${encodeURIComponent(runId)}/files/${relPath.split("/").map(encodeURIComponent).join("/")}`,

  generateQuestion: (
    runId: string,
    payload: {
      manual_export?: boolean;
      manual_import_data?: Record<string, unknown>;
      difficulty_level?: DifficultyLevel;
      custom_instructions?: string;
    }
  ) =>
    apiFetch(`/api/v1/runs/${encodeURIComponent(runId)}/actions/generate-question`, {
      method: "POST",
      body: JSON.stringify({ ...payload, actor: "web" }),
    }),

  fixWarnings: (
    runId: string,
    payload: {
      fix_materials?: "auto" | "none" | "curate_ai";
      difficulty_level?: DifficultyLevel;
      custom_instructions?: string;
    } = {}
  ) =>
    apiFetch<{
      status: string;
      materials_remediated: boolean;
      previous_issues_count: number;
      validation_errors: string[];
      warnings: string[];
    }>(`/api/v1/runs/${encodeURIComponent(runId)}/actions/fix-warnings`, {
      method: "POST",
      body: JSON.stringify({ fix_materials: "auto", ...payload, actor: "web" }),
    }),

  batchFixWarnings: (payload: {
    run_ids: string[];
    fix_materials?: "auto" | "none" | "curate_ai";
    difficulty_level?: DifficultyLevel;
    custom_instructions?: string;
    concurrency?: number;
  }) =>
    apiFetch<{ started: boolean; run_ids: string[]; concurrency?: number }>("/api/v1/runs/batch-fix-warnings", {
      method: "POST",
      body: JSON.stringify({ fix_materials: "auto", ...payload, actor: "web" }),
    }),

  approveQuestion: (runId: string, actor = "annotator") =>
    apiFetch(`/api/v1/runs/${encodeURIComponent(runId)}/actions/approve-question`, {
      method: "POST",
      body: JSON.stringify({ actor }),
    }),

  exportDoubao: (runId: string, roundNo: number) =>
    apiFetch(`/api/v1/runs/${encodeURIComponent(runId)}/rounds/${roundNo}/actions/export-doubao`, {
      method: "POST",
      body: JSON.stringify({ actor: "web" }),
    }),

  importDoubao: (
    runId: string,
    roundNo: number,
    payload: {
      output_dir?: string;
      feedback_raw_text?: string;
      doubao_result_text?: string;
      screenshots_dir?: string;
      missing_feedback_reason?: string;
      manual_timeout_stop?: boolean;
      timeout_note?: string;
      auto_review?: boolean;
      auto_confirm?: boolean;
      auto_compose_screenshot?: boolean;
    }
  ) =>
    apiFetch<{
      state: Record<string, unknown>;
      auto_review_started?: boolean;
      timeout_stop_confirmed?: boolean;
    }>(
      `/api/v1/runs/${encodeURIComponent(runId)}/rounds/${roundNo}/actions/import-doubao`,
      {
        method: "POST",
        body: JSON.stringify({ ...payload, actor: "web" }),
      }
    ),

  runReview: (
    runId: string,
    roundNo: number,
    payload: {
      use_ai?: boolean;
      auto_confirm?: boolean;
      auto_compose_screenshot?: boolean;
      manual_export?: boolean;
      manual_import_data?: Record<string, unknown>;
    }
  ) =>
    apiFetch(`/api/v1/runs/${encodeURIComponent(runId)}/rounds/${roundNo}/actions/run-review`, {
      method: "POST",
      body: JSON.stringify({ ...payload, actor: "web" }),
    }),

  overrideChecklist: (
    runId: string,
    roundNo: number,
    payload: { item_id: string; after_status: string; reason: string; actor: string }
  ) =>
    apiFetch(`/api/v1/runs/${encodeURIComponent(runId)}/rounds/${roundNo}/actions/override-checklist`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  confirmReview: (
    runId: string,
    roundNo: number,
    payload: { user_vote: string; vote_reason: string; actor: string }
  ) =>
    apiFetch(`/api/v1/runs/${encodeURIComponent(runId)}/rounds/${roundNo}/actions/confirm-review`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  getFeishuStatus: () =>
    apiFetch<{
      enabled: boolean;
      adapter: string;
      table_type: string;
      identity: string;
      app_token: string;
      table_id: string;
      base_url: string;
      sheet_url: string;
      sheet_id: string;
      auth: { brand?: string; user_status?: string; ready?: boolean } | null;
      fields: Array<{ id: string; name: string; type: string; options: string[] }>;
      error?: string | null;
    }>("/api/v1/feishu/status"),

  composeScreenshot: (runId: string, roundNo: number) =>
    apiFetch<{ path: string | null }>(
      `/api/v1/runs/${encodeURIComponent(runId)}/rounds/${roundNo}/actions/compose-screenshot`,
      { method: "POST" }
    ),

  uploadFeishu: (
    runId: string,
    roundNo: number,
    payload: { dry_run?: boolean; local_only?: boolean | null; verify_download?: boolean }
  ) =>
    apiFetch<Record<string, unknown>>(
      `/api/v1/runs/${encodeURIComponent(runId)}/rounds/${roundNo}/actions/upload-feishu`,
      {
        method: "POST",
        body: JSON.stringify({ ...payload, actor: "web" }),
      }
    ),

  verifyFeishu: (runId: string, roundNo: number, payload: { verify_download?: boolean } = {}) =>
    apiFetch<{
      mode: string;
      record_id: string;
      verified: boolean;
      readback?: {
        field_diffs?: Array<{ field: string; expected: unknown; actual: unknown; reason: string }>;
        attachment_diffs?: Array<{ field: string; expected: unknown; actual: unknown; reason: string }>;
        readback_fields?: Record<string, unknown>;
      };
    }>(`/api/v1/runs/${encodeURIComponent(runId)}/rounds/${roundNo}/actions/verify-feishu`, {
      method: "POST",
      body: JSON.stringify({ ...payload, actor: "web" }),
    }),

  createNextRound: (runId: string, payload: { reason: string; summary: string; actor: string }) =>
    apiFetch(`/api/v1/runs/${encodeURIComponent(runId)}/actions/create-next-round`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  quickNextRound: (runId: string, autoApproveAndExport = true, aiReviseQuestion = true) =>
    apiFetch<{
      state: Record<string, unknown>;
      round: number;
      reason: string;
      summary: string;
      ai_revised: boolean;
      auto_exported: boolean;
      package_path?: string | null;
      doubao_work_dir: string;
    }>(`/api/v1/runs/${encodeURIComponent(runId)}/actions/quick-next-round`, {
      method: "POST",
      body: JSON.stringify({
        auto_approve_and_export: autoApproveAndExport,
        ai_revise_question: aiReviseQuestion,
        actor: "web",
      }),
    }),

  batchQuickNextRound: (
    runIds: string[],
    autoApproveAndExport = true,
    aiReviseQuestion = true,
    concurrency?: number
  ) =>
    apiFetch<{
      started: boolean;
      run_ids: string[];
      ai_revise_question: boolean;
      concurrency: number;
    }>("/api/v1/runs/batch-quick-next-round", {
      method: "POST",
      body: JSON.stringify({
        run_ids: runIds,
        auto_approve_and_export: autoApproveAndExport,
        ai_revise_question: aiReviseQuestion,
        concurrency,
        actor: "web",
      }),
    }),

  batchUploadFeishu: (payload: {
    run_ids: string[];
    local_only?: boolean | null;
    verify_download?: boolean;
    concurrency?: number;
  }) =>
    apiFetch<{ started: boolean; run_ids: string[]; concurrency?: number }>(
      "/api/v1/runs/batch-upload-feishu",
      {
        method: "POST",
        body: JSON.stringify({ ...payload, actor: "web" }),
      }
    ),

  exportAidp: (runId: string, roundNo?: number, allRounds = false) => {
    const qs = new URLSearchParams();
    if (roundNo !== undefined) qs.set("round_no", String(roundNo));
    if (allRounds) qs.set("all_rounds", "true");
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return apiFetch(`/api/v1/runs/${encodeURIComponent(runId)}/actions/export-aidp${suffix}`, { method: "POST" });
  },

  reconcileAidp: (runId: string, taskId: string, roundNo?: number) =>
    apiFetch(`/api/v1/runs/${encodeURIComponent(runId)}/actions/reconcile-aidp`, {
      method: "POST",
      body: JSON.stringify({ task_id: taskId, round_no: roundNo, actor: "web" }),
    }),

  verifyAidp: (runId: string, roundNo: number) =>
    apiFetch<{
      audit: {
        run_id: string;
        round: number;
        passed: boolean;
        feishu_record_id: string;
        aidp_task_id: string;
        feishu_status: string;
        checks: Array<{ name: string; passed: boolean; detail: string }>;
      };
    }>(`/api/v1/runs/${encodeURIComponent(runId)}/rounds/${roundNo}/actions/verify-aidp`, {
      method: "POST",
    }),

  listDomains: (includePaused = true) =>
    apiFetch<{ domains: DomainCoverage[] }>(`/api/v1/catalog/domains?include_paused=${includePaused}`),

  listClaims: (params?: { domain?: string; subdomain?: string }) => {
    const qs = new URLSearchParams();
    if (params?.domain) qs.set("domain", params.domain);
    if (params?.subdomain) qs.set("subdomain", params.subdomain);
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return apiFetch<{ claims: ClaimItem[] }>(`/api/v1/catalog/claims${suffix}`);
  },

  getCatalogScope: () =>
    apiFetch<{ subdomains: SubdomainScopeItem[]; pinned_keys: string[] }>("/api/v1/catalog/scope"),

  updateCatalogScope: (pinnedKeys: string[]) =>
    apiFetch<{ subdomains: SubdomainScopeItem[]; pinned_keys: string[] }>("/api/v1/catalog/scope", {
      method: "PUT",
      body: JSON.stringify({ pinned_keys: pinnedKeys }),
    }),

  computeBalancedQuotas: (totalCount: number, pinnedKeys?: string[]) =>
    apiFetch<{
      total_count: number;
      quotas: Record<string, number>;
      plan: Array<{
        key: string;
        domain: string;
        subdomain: string;
        claim_count: number;
        existing_runs: number;
        quota: number;
        projected_total: number;
      }>;
    }>("/api/v1/catalog/balanced-quotas", {
      method: "POST",
      body: JSON.stringify({ total_count: totalCount, pinned_keys: pinnedKeys }),
    }),

  batchCreateByQuota: (payload: {
    quotas: Record<string, number>;
    auto_source: boolean;
    auto_generate: boolean;
    auto_fix_warnings?: boolean;
    auto_approve_and_export?: boolean;
    difficulty_level?: DifficultyLevel;
    custom_instructions?: string;
    concurrency?: number;
  }) =>
    apiFetch<{
      created: Array<{ run_id: string }>;
      run_ids: string[];
      errors: Array<{ reference_id: string; subdomain: string; error: string }>;
      pipeline_started: boolean;
      concurrency?: number;
    }>("/api/v1/runs/batch-create-by-quota", {
      method: "POST",
      body: JSON.stringify({ ...payload, actor: "web" }),
    }),

  syncOnlineClaims: (payload: { url?: string; sheet_id?: string } = {}) =>
    apiFetch<{ claims_synced: number; source: string }>("/api/v1/feishu/sync-claims", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  uploadClaimSnapshot: async (file: File) => {
    const form = new FormData();
    form.append("file", file);
    const res = await fetch("/api/v1/catalog/claims/upload", { method: "POST", body: form });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(body.message || `HTTP ${res.status}`);
    return body as { filename: string; claims_loaded: number };
  },

  scanInputDir: (inputDir: string) =>
    apiFetch<{
      resolved_dir: string;
      file_count: number;
      files: FileItem[];
      suggested_entry_files: string[];
    }>("/api/v1/fs/scan-input", {
      method: "POST",
      body: JSON.stringify({ input_dir: inputDir }),
    }),

  prepareRun: (payload: {
    run_id?: string;
    title_slug: string;
    domain: string;
    subdomain: string;
    software: string;
    reference_id: string;
    reference_summary: string;
    reference_change: string;
    input_dir: string;
    entry_files: string[];
    sources: Array<{
      id: string;
      title: string;
      origin_url: string;
      version_or_release: string;
      license: string;
      is_synthetic: boolean;
    }>;
  }) =>
    apiFetch<{ state: { run_id: string } }>("/api/v1/runs", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  updateQuestionDraft: (
    runId: string,
    payload: { question_md: string; checklist: ChecklistItem[]; reference_change?: string }
  ) =>
    apiFetch<{ validation_errors: string[]; warnings: string[] }>(
      `/api/v1/runs/${encodeURIComponent(runId)}/question`,
      {
        method: "PUT",
        body: JSON.stringify({ ...payload, actor: "web" }),
      }
    ),

  batchExportAidp: (onlyUnsubmitted = true) =>
    apiFetch<{
      batch_manifest_path: string;
      total_items: number;
      skipped: Array<{ run_id: string; round: number; reason: string }>;
      batch: {
        items: Array<{
          run_id: string;
          round: number;
          feishu_record_id: string;
          domain: string;
          subdomain: string;
          log_id: string;
          first_round_log_id: string;
          execution_result: string;
          user_vote: string;
          reconcile_command: string;
        }>;
      };
    }>("/api/v1/aidp/batch-export", {
      method: "POST",
      body: JSON.stringify({ only_unsubmitted: onlyUnsubmitted, actor: "web" }),
    }),

  batchReconcileAidp: (receipts: Array<{ run_id: string; round: number; task_id: string }>) =>
    apiFetch<{
      succeeded: number;
      failed: number;
      results: Array<{
        ok: boolean;
        run_id: string;
        round: number;
        task_id: string;
        feishu_status?: string;
        error?: string;
      }>;
    }>("/api/v1/aidp/batch-reconcile", {
      method: "POST",
      body: JSON.stringify({ receipts, actor: "web" }),
    }),

  getSettings: () => apiFetch<SettingsSummary>("/api/v1/settings"),

  updateSettings: (payload: Record<string, unknown>) =>
    apiFetch<SettingsSummary>("/api/v1/settings", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),

  setSecret: (key: string, value: string) =>
    apiFetch<{ ok: boolean; key: string; configured: boolean }>("/api/v1/settings/secrets", {
      method: "POST",
      body: JSON.stringify({ key, value }),
    }),

  runDoctor: (reindex = false) =>
    apiFetch<SettingsSummary["doctor"]>("/api/v1/doctor", {
      method: "POST",
      body: JSON.stringify({ reindex }),
    }),

  batchCreateRuns: (payload: {
    items: Array<{
      domain: string;
      subdomain: string;
      reference_id: string;
      software?: string;
      title?: string;
      reference_summary?: string;
      reference_change?: string;
      title_slug?: string;
    }>;
    auto_source: boolean;
    auto_generate: boolean;
  }) =>
    apiFetch<{
      created: Array<{ run_id: string }>;
      run_ids: string[];
      errors: Array<{ reference_id: string; subdomain: string; error: string }>;
      pipeline_started: boolean;
    }>("/api/v1/runs/batch-create", {
      method: "POST",
      body: JSON.stringify({ ...payload, actor: "web" }),
    }),

  runBatchPipeline: (payload: {
    run_ids: string[];
    auto_source: boolean;
    auto_generate: boolean;
    auto_fix_warnings?: boolean;
    auto_approve_and_export?: boolean;
    concurrency?: number;
  }) =>
    apiFetch<{ started: boolean; run_ids: string[]; concurrency?: number; auto_approve_and_export?: boolean }>(
      "/api/v1/runs/batch-pipeline",
      {
        method: "POST",
        body: JSON.stringify({ ...payload, actor: "web" }),
      }
    ),

  batchApproveExport: (runIds: string[], requireZeroWarnings = true) =>
    apiFetch<{
      succeeded: Array<{ run_id: string; round: number; package_path?: string }>;
      skipped: Array<{ run_id: string; reason: string }>;
    }>("/api/v1/runs/batch-approve-export", {
      method: "POST",
      body: JSON.stringify({ run_ids: runIds, require_zero_warnings: requireZeroWarnings, actor: "web" }),
    }),

  batchReview: (payload: {
    run_ids: string[];
    auto_confirm?: boolean;
    auto_compose_screenshot?: boolean;
    concurrency?: number;
  }) =>
    apiFetch<{
      started: boolean;
      run_ids: string[];
      concurrency?: number;
      auto_confirm?: boolean;
      auto_compose_screenshot?: boolean;
    }>("/api/v1/runs/batch-review", {
      method: "POST",
      body: JSON.stringify({ ...payload, actor: "web" }),
    }),

  searchOnlineMaterials: (runId: string, customQuery = "") =>
    apiFetch<{
      run_id: string;
      queries: string[];
      candidates: Array<{
        provider: string;
        title: string;
        description: string;
        origin_url: string;
        version_or_release: string;
        license: string;
        score_hint: number;
        files: Array<{ name: string; download_url: string; size_bytes: number }>;
      }>;
    }>(`/api/v1/runs/${encodeURIComponent(runId)}/materials/search-online`, {
      method: "POST",
      body: JSON.stringify({ custom_query: customQuery, actor: "web" }),
    }),

  sourceMaterialsOnline: (
    runId: string,
    payload: { custom_query?: string; candidate?: Record<string, unknown> } = {}
  ) =>
    apiFetch<{
      run_id: string;
      downloaded_count: number;
      source: { title: string; origin_url: string; license: string };
      validation_errors: string[];
    }>(`/api/v1/runs/${encodeURIComponent(runId)}/materials/source-online`, {
      method: "POST",
      body: JSON.stringify({ ...payload, actor: "web" }),
    }),

  curateMaterialsWithAi: (runId: string, customGuidance = "") =>
    apiFetch<{
      run_id: string;
      mode: string;
      downloaded_count: number;
      checks_passed: string[];
      source: { title: string; origin_url: string; license: string };
      validation_errors: string[];
    }>(`/api/v1/runs/${encodeURIComponent(runId)}/materials/curate-ai`, {
      method: "POST",
      body: JSON.stringify({ custom_query: customGuidance, actor: "web" }),
    }),

  uploadRunMaterials: async (
    runId: string,
    files: File[],
    meta: { source_title: string; origin_url: string; version_or_release?: string; license_text?: string }
  ) => {
    const form = new FormData();
    for (const f of files) form.append("files", f);
    form.append("source_title", meta.source_title);
    form.append("origin_url", meta.origin_url);
    form.append("version_or_release", meta.version_or_release || "");
    form.append("license_text", meta.license_text || "");
    const res = await fetch(`/api/v1/runs/${encodeURIComponent(runId)}/materials/upload`, {
      method: "POST",
      body: form,
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(body.message || `HTTP ${res.status}`);
    return body;
  },
};
