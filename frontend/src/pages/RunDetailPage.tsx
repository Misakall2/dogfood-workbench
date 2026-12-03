import React, { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertCircle,
  ArrowLeft,
  ArrowRight,
  Check,
  Copy,
  Download,
  ExternalLink,
  FileText,
  RefreshCw,
  ShieldCheck,
  ThumbsDown,
  ThumbsUp,
  Trash2,
} from "lucide-react";
import { api, type ChecklistItem, type DifficultyLevel, type MergedChecklistResult } from "../api/client";
import { CheckBadge, MiniPill, StageBadge } from "../components/Badges";

interface Props {
  runId: string;
  initialRound?: number | null;
  onBack: () => void;
  onSelectRun?: (runId: string, roundNo?: number) => void;
}

type TabKey = "materials" | "question" | "doubao" | "review" | "feishu" | "audit";

export const RunDetailPage: React.FC<Props> = ({ runId, initialRound = null, onBack, onSelectRun }) => {
  const qc = useQueryClient();
  const [tab, setTab] = useState<TabKey>("question");
  const [sourceQuery, setSourceQuery] = useState("");
  const [onlineCandidates, setOnlineCandidates] = useState<
    Array<{
      provider: string;
      title: string;
      description: string;
      origin_url: string;
      version_or_release: string;
      license: string;
      score_hint: number;
      files: Array<{ name: string; download_url: string; size_bytes: number }>;
    }>
  >([]);
  const [uploadFiles, setUploadFiles] = useState<File[]>([]);
  const [uploadTitle, setUploadTitle] = useState("");
  const [uploadOrigin, setUploadOrigin] = useState("");
  const [uploadLicense, setUploadLicense] = useState("");
  const [selectedRound, setSelectedRound] = useState<number | null>(initialRound);
  const [copied, setCopied] = useState(false);
  const [copiedDir, setCopiedDir] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionNotice, setActionNotice] = useState<string | null>(null);

  // Form states for strict state-machine dialogs
  const [importOutputDir, setImportOutputDir] = useState("");
  const [importFeedback, setImportFeedback] = useState("");
  const [importResultMd, setImportResultMd] = useState("");
  const [importMissingReason, setImportMissingReason] = useState("");
  const [autoReviewAfterImport, setAutoReviewAfterImport] = useState(true);
  const [manualTimeoutStop, setManualTimeoutStop] = useState(false);
  const [manualGenJson, setManualGenJson] = useState("");
  const [manualReviewJson, setManualReviewJson] = useState("");
  const [editingDraft, setEditingDraft] = useState(false);
  const [draftQuestion, setDraftQuestion] = useState("");
  const [draftChecklist, setDraftChecklist] = useState<ChecklistItem[]>([]);
  const [genDifficulty, setGenDifficulty] = useState<DifficultyLevel>("hard");
  const [genInstructions, setGenInstructions] = useState("");
  const [genInitRunId, setGenInitRunId] = useState<string>("");
  const [vote, setVote] = useState<"like" | "dislike">("like");
  const [voteReason, setVoteReason] = useState("");
  const [retryReason, setRetryReason] = useState("");
  const [retrySummary, setRetrySummary] = useState("");
  const [aidpTaskId, setAidpTaskId] = useState("");
  const [aidpAudit, setAidpAudit] = useState<{
    passed: boolean;
    checks: Array<{ name: string; passed: boolean; detail: string }>;
  } | null>(null);
  const [feishuPreview, setFeishuPreview] = useState<Record<string, unknown> | null>(null);
  const [verifyDownload, setVerifyDownload] = useState(false);
  const [overrideTarget, setOverrideTarget] = useState<MergedChecklistResult | null>(null);
  const [overrideStatus, setOverrideStatus] = useState<"pass" | "failed" | "pending">("pass");
  const [overrideReason, setOverrideReason] = useState("");
  const [overrideActor, setOverrideActor] = useState("annotator");

  const { data, isLoading, error } = useQuery({
    queryKey: ["run", runId],
    queryFn: () => api.getRun(runId),
  });

  const { data: navRunsData } = useQuery({
    queryKey: ["runs-nav"],
    queryFn: () => api.listRuns(),
  });

  const orderedRunIds = (navRunsData?.runs ?? [])
    .map((r) => r.run_id)
    .slice()
    .sort((a, b) => a.localeCompare(b));
  const currentIdx = orderedRunIds.indexOf(runId);
  const prevRunId = currentIdx > 0 ? orderedRunIds[currentIdx - 1] : null;
  const nextRunId =
    currentIdx >= 0 && currentIdx < orderedRunIds.length - 1 ? orderedRunIds[currentIdx + 1] : null;

  useEffect(() => {
    setSelectedRound(initialRound ?? null);
    setEditingDraft(false);
    setActionError(null);
    setActionNotice(null);
    setCopied(false);
    setCopiedDir(false);
    // Reset all per-run form inputs so switching runs never leaks previous run's text
    setImportOutputDir("");
    setImportFeedback("");
    setImportResultMd("");
    setImportMissingReason("");
    setManualTimeoutStop(false);
    setSourceQuery("");
    setOnlineCandidates([]);
    setUploadFiles([]);
    setUploadTitle("");
    setUploadOrigin("");
    setUploadLicense("");
    setManualGenJson("");
    setManualReviewJson("");
    setDraftQuestion("");
    setDraftChecklist([]);
    setVote("like");
    setVoteReason("");
    setRetryReason("");
    setRetrySummary("");
    setAidpTaskId("");
    setAidpAudit(null);
    setFeishuPreview(null);
    setOverrideTarget(null);
    setOverrideReason("");
  }, [runId, initialRound]);

  useEffect(() => {
    if (!data || genInitRunId === runId) return;
    setGenInitRunId(runId);
    if (data.question_context?.difficulty_level) {
      setGenDifficulty(data.question_context.difficulty_level);
    }
    if (data.question_context?.custom_instructions !== undefined) {
      setGenInstructions(data.question_context.custom_instructions);
    }
  }, [data, runId, genInitRunId]);

  const { data: feishuStatus } = useQuery({
    queryKey: ["feishu-status"],
    queryFn: api.getFeishuStatus,
    enabled: tab === "feishu",
  });

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["run", runId] });
    qc.invalidateQueries({ queryKey: ["runs"] });
    qc.invalidateQueries({ queryKey: ["dashboard"] });
  };

  const runAction = useMutation({
    mutationFn: async (fn: () => Promise<unknown>) => {
      setActionError(null);
      setActionNotice(null);
      return await fn();
    },
    onSuccess: (res: unknown) => {
      refresh();
      if (res && typeof res === "object" && "timeout_stop_confirmed" in res && (res as Record<string, unknown>).timeout_stop_confirmed) {
        setImportOutputDir("");
        setImportFeedback("");
        setImportResultMd("");
        setImportMissingReason("");
        setManualTimeoutStop(false);
        setActionNotice(
          "已按「运行超 1 小时手动停止」保存日志 ID 与分享链接，并直接确认「失败 + 点踩」（免 AI 复核），现在可直接上传飞书并进入下一轮降难重试。"
        );
      } else if (res && typeof res === "object" && "auto_review_started" in res && (res as Record<string, unknown>).auto_review_started) {
        setImportOutputDir("");
        setImportFeedback("");
        setImportResultMd("");
        setImportMissingReason("");
        setActionNotice(
          "已校验并保存豆包结果，后台已自动启动「AI 复核 + 自动确认 + 生成无 AI 痕迹质检截图」（完成后自动刷新，您可直接切到下一题继续导入）。"
        );
      } else if (res && typeof res === "object" && "auto_exported" in res && "round" in res) {
        const r = res as { round: number; reason?: string; ai_revised?: boolean; auto_exported?: boolean };
        setSelectedRound(null);
        setActionNotice(
          `已创建 Round ${r.round}` +
            (r.ai_revised ? "（已结合上轮失败项由 AI 修订提示词与 Checklist）" : "") +
            (r.auto_exported ? "并导出独立豆包包，可直接复制题目去豆包重跑" : "") +
            (r.reason ? `：${r.reason}` : "")
        );
      } else if (res && typeof res === "object" && "status" in res && (res as Record<string, unknown>).status === "manual_prompt_exported") {
        setActionNotice(`已导出离线提示词：${String((res as Record<string, unknown>).prompt_path)}`);
      } else {
        setActionNotice("操作已执行并同步状态。");
      }
    },
    onError: (err: Error) => {
      setActionError(err.message);
    },
  });

  const deleteMut = useMutation({
    mutationFn: (force: boolean) => api.deleteRun(runId, force),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["runs"] });
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      qc.invalidateQueries({ queryKey: ["catalog-scope"] });
      onBack();
    },
    onError: (err: Error, force) => {
      if (!force && err.message.includes("已关联线上飞书记录")) {
        if (window.confirm(`${err.message}\n\n确定仍要强制删除此本地题目目录与记录吗？`)) {
          deleteMut.mutate(true);
        }
      } else {
        setActionError(`删除失败：${err.message}`);
      }
    },
  });

  if (isLoading) return <div className="py-12 text-center text-slate-500">加载运行详情中...</div>;
  if (error || !data) return <div className="rounded-xl border border-rose-200 bg-rose-50 p-4 text-rose-700">加载失败：{String(error)}</div>;

  const { state, allowed_actions: allowed } = data;
  const activeRoundNo = selectedRound ?? state.current_round;
  const roundDetail =
    data.rounds_detail.find((r) => r.state.round === activeRoundNo) ?? data.rounds_detail[data.rounds_detail.length - 1];
  const activeQuestionMd = roundDetail?.question_md || data.question_md || "";
  const activeChecklist =
    roundDetail?.checklist && roundDetail.checklist.length > 0 ? roundDetail.checklist : data.checklist;

  const can = (action: string) => allowed.includes(action);

  const copyQuestion = async () => {
    await navigator.clipboard.writeText(activeQuestionMd.replace(/[\r\n]+/g, "").trim());
    setCopied(true);
    setTimeout(() => setCopied(false), 1800);
  };

  const copyQuestionAndNext = async () => {
    await navigator.clipboard.writeText(activeQuestionMd.replace(/[\r\n]+/g, "").trim());
    if (nextRunId && onSelectRun) {
      setActionNotice(`已复制「${runId}」完整题目，已自动跳转到下一题「${nextRunId}」。`);
      onSelectRun(nextRunId);
    } else {
      setCopied(true);
      setActionNotice(`已复制「${runId}」完整题目（已是最后一题）。`);
      setTimeout(() => setCopied(false), 1800);
    }
  };

  return (
    <div className="space-y-5">
      {/* Header & Back */}
      <div className="flex flex-wrap items-start justify-between gap-4 rounded-xl border border-slate-200 bg-white p-5">
        <div>
          <div className="mb-2 flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={onBack}
              className="inline-flex items-center gap-1 text-xs font-medium text-slate-500 hover:text-indigo-600"
            >
              <ArrowLeft className="h-3.5 w-3.5" /> 返回运行列表
            </button>
            {onSelectRun && orderedRunIds.length > 1 && currentIdx >= 0 && (
              <div className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-slate-50 px-1.5 py-0.5 text-xs">
                <button
                  type="button"
                  disabled={!prevRunId}
                  onClick={() => prevRunId && onSelectRun(prevRunId)}
                  className="inline-flex items-center gap-0.5 rounded px-1.5 py-0.5 font-medium text-slate-600 hover:bg-white hover:text-indigo-700 disabled:opacity-40"
                >
                  <ArrowLeft className="h-3 w-3" /> 上一题
                </button>
                <span className="px-1 font-mono text-[11px] font-semibold text-slate-500">
                  {currentIdx + 1} / {orderedRunIds.length}
                </span>
                <button
                  type="button"
                  disabled={!nextRunId}
                  onClick={() => nextRunId && onSelectRun(nextRunId)}
                  className="inline-flex items-center gap-0.5 rounded px-1.5 py-0.5 font-medium text-slate-600 hover:bg-white hover:text-indigo-700 disabled:opacity-40"
                >
                  下一题 <ArrowRight className="h-3 w-3" />
                </button>
              </div>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="font-mono text-lg font-bold text-slate-900">{state.run_id}</h1>
            <StageBadge stage={state.stage} />
            <MiniPill value={`Round ${state.current_round} / 3`} tone="blue" />
          </div>
          <p className="mt-1 text-xs text-slate-500">
            {state.question.domain} / {state.question.subdomain} · 参考题 ID：
            <span className="font-mono text-slate-700">{state.question.reference_id}</span>
            {state.first_round_log_id && (
              <>
                {" "}
                · 首轮日志 ID：<span className="font-mono text-slate-700">{state.first_round_log_id}</span>
              </>
            )}
          </p>
          {(roundDetail?.doubao_work_dir || data.doubao_work_dir || data.run_dir) && (
            <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[11px] text-slate-500">
              <span>第 {activeRoundNo} 轮豆包工作目录：</span>
              <code className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-slate-700 break-all">
                {roundDetail?.doubao_work_dir || data.doubao_work_dir || data.run_dir}
              </code>
              <button
                type="button"
                onClick={async () => {
                  const targetDir = roundDetail?.doubao_work_dir || data.doubao_work_dir || data.run_dir || "";
                  await navigator.clipboard.writeText(targetDir);
                  setCopiedDir(true);
                  setTimeout(() => setCopiedDir(false), 1800);
                }}
                className="inline-flex items-center gap-1 rounded border border-slate-200 bg-white px-2 py-0.5 text-[11px] font-medium text-slate-600 hover:bg-slate-50"
              >
                {copiedDir ? <Check className="h-3 w-3 text-emerald-600" /> : <Copy className="h-3 w-3" />}
                {copiedDir ? "已复制路径" : "复制路径"}
              </button>
            </div>
          )}
        </div>

        {/* Round Switcher & Delete */}
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center gap-1.5 rounded-lg bg-slate-100 p-1">
            {data.rounds_detail.map((rd) => (
              <button
                key={rd.state.round}
                type="button"
                onClick={() => setSelectedRound(rd.state.round)}
                className={`rounded-md px-3 py-1.5 text-xs font-semibold transition ${
                  rd.state.round === activeRoundNo ? "bg-white text-indigo-700 shadow-xs" : "text-slate-600 hover:text-slate-900"
                }`}
              >
                Round {rd.state.round}
              </button>
            ))}
          </div>
          <button
            type="button"
            disabled={deleteMut.isPending}
            onClick={() => {
              if (
                window.confirm(
                  `确定删除题目「${state.run_id}」吗？\n这将同时删除本地工作目录（${data.run_dir || state.run_id}）与数据库记录（不可撤销）。`
                )
              ) {
                deleteMut.mutate(false);
              }
            }}
            className="inline-flex items-center gap-1 whitespace-nowrap rounded-lg border border-rose-200 bg-rose-50 px-3 py-1.5 text-xs font-semibold text-rose-700 hover:bg-rose-100 disabled:opacity-50"
          >
            <Trash2 className="h-3.5 w-3.5" /> 删除题目
          </button>
        </div>
      </div>

      {/* Alerts */}
      {runAction.isPending && (
        <div className="flex items-center gap-2 rounded-xl border border-indigo-200 bg-indigo-50 px-4 py-3 text-sm text-indigo-800">
          <RefreshCw className="h-4 w-4 shrink-0 animate-spin" />
          <div>正在执行操作（调用本地 CLI / AI 出题或复核通常需要 15~60 秒，请勿重复点击，完成后将自动刷新）...</div>
        </div>
      )}
      {!runAction.isPending && (actionError || state.last_error) && (
        <div className="flex items-start gap-2 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800">
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
          <div>{actionError || state.last_error}</div>
        </div>
      )}
      {!runAction.isPending && actionNotice && (
        <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800">
          {actionNotice}
        </div>
      )}

      {/* State Machine Action Bar (PRD §6.4 - Strictly driven by allowed_actions) */}
      <div className="rounded-xl border border-indigo-200 bg-indigo-50/50 p-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <div className="text-xs font-semibold uppercase tracking-wider text-indigo-700">当前状态机待办操作</div>
            <div className="mt-0.5 text-sm font-medium text-slate-900">{data.next_action}</div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {can("generate_question") && (
              <>
                <button
                  type="button"
                  disabled={runAction.isPending}
                  onClick={() => {
                    setTab("materials");
                    runAction.mutate(() => api.sourceMaterialsOnline(runId, { custom_query: sourceQuery }));
                  }}
                  className="rounded-lg bg-teal-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-teal-700 disabled:opacity-50"
                >
                  AI 联网找真实素材
                </button>
                <button
                  type="button"
                  disabled={runAction.isPending}
                  onClick={() =>
                    runAction.mutate(() =>
                      api.generateQuestion(runId, {
                        difficulty_level: genDifficulty,
                        custom_instructions: genInstructions,
                      })
                    )
                  }
                  className="rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
                >
                  AI 生成题目 / 导出提示词
                </button>
              </>
            )}
            {can("approve_question") && (
              <button
                type="button"
                disabled={runAction.isPending}
                onClick={() => runAction.mutate(() => api.approveQuestion(runId))}
                className="rounded-lg bg-emerald-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-50"
              >
                确认题目 (Approve)
              </button>
            )}
            {can("export_doubao") && (
              <button
                type="button"
                disabled={runAction.isPending}
                onClick={() => runAction.mutate(() => api.exportDoubao(runId, state.current_round))}
                className="rounded-lg bg-sky-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-sky-700 disabled:opacity-50"
              >
                导出豆包执行包 (R{state.current_round})
              </button>
            )}
            {can("import_doubao_result") && (
              <button
                type="button"
                onClick={() => setTab("doubao")}
                className="rounded-lg bg-amber-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-amber-700"
              >
                前往导入豆包结果
              </button>
            )}
            {can("run_review") && (
              <>
                <button
                  type="button"
                  disabled={runAction.isPending}
                  onClick={() =>
                    runAction.mutate(() =>
                      api.runReview(runId, state.current_round, {
                        use_ai: true,
                        auto_confirm: true,
                        auto_compose_screenshot: true,
                      })
                    )
                  }
                  className="rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
                >
                  AI 复核 + 自动确认 + 生成质检截图
                </button>
                <button
                  type="button"
                  disabled={runAction.isPending}
                  onClick={() =>
                    runAction.mutate(() =>
                      api.runReview(runId, state.current_round, {
                        use_ai: true,
                        auto_confirm: false,
                        auto_compose_screenshot: true,
                      })
                    )
                  }
                  className="rounded-lg border border-indigo-300 bg-indigo-50 px-3 py-2 text-xs font-semibold text-indigo-800 hover:bg-indigo-100 disabled:opacity-50"
                >
                  仅 AI 复核（手动确认）
                </button>
              </>
            )}
            {can("upload_feishu") && (
              <button
                type="button"
                onClick={() => {
                  setTab("feishu");
                  runAction.mutate(async () => {
                    const preview = await api.uploadFeishu(runId, state.current_round, { dry_run: true });
                    setFeishuPreview(preview);
                    return preview;
                  });
                }}
                className="rounded-lg bg-violet-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-violet-700 disabled:opacity-50"
              >
                预览并上传飞书 (R{state.current_round})
              </button>
            )}
            {can("create_next_round") && (
              <>
                <button
                  type="button"
                  disabled={runAction.isPending}
                  onClick={() => runAction.mutate(() => api.quickNextRound(runId, true))}
                  className="inline-flex items-center gap-1 rounded-lg bg-rose-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-rose-700 disabled:opacity-50"
                >
                  <RefreshCw className="h-3.5 w-3.5" />
                  一键按 R{state.current_round} 失败项 AI 修订并创建 R{state.current_round + 1} 导出豆包包
                </button>
                <button
                  type="button"
                  onClick={() => setTab("audit")}
                  className="rounded-lg border border-rose-300 bg-rose-50 px-3 py-2 text-xs font-semibold text-rose-800 hover:bg-rose-100"
                >
                  手动填写修订说明
                </button>
              </>
            )}
            {can("export_aidp") && (
              <button
                type="button"
                disabled={runAction.isPending}
                onClick={() => runAction.mutate(() => api.exportAidp(runId))}
                className="rounded-lg bg-teal-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-teal-700 disabled:opacity-50"
              >
                导出 AIDP 清单
              </button>
            )}
            {data.question_md && (
              <>
                <button
                  type="button"
                  onClick={copyQuestion}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
                >
                  {copied ? <Check className="h-3.5 w-3.5 text-emerald-600" /> : <Copy className="h-3.5 w-3.5" />}
                  {copied ? "已复制题目" : "复制完整题目"}
                </button>
                {onSelectRun && nextRunId && (
                  <button
                    type="button"
                    onClick={copyQuestionAndNext}
                    className="inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-indigo-700"
                    title={`复制本题后直接跳到下一题：${nextRunId}`}
                  >
                    <Copy className="h-3.5 w-3.5" />
                    复制并跳下一题
                    <ArrowRight className="h-3.5 w-3.5" />
                  </button>
                )}
              </>
            )}
          </div>
        </div>
      </div>

      {/* Navigation Tabs */}
      <div className="flex flex-wrap gap-1 border-b border-slate-200">
        {[
          { key: "materials", label: `素材与来源 (${data.input_files?.length ?? 0})` },
          { key: "question", label: "题目与 AI 出题" },
          { key: "doubao", label: "豆包执行与证据" },
          { key: "review", label: "自动检查与 AI 复核" },
          { key: "feishu", label: "飞书回读与 AIDP" },
          { key: "audit", label: "时间线、修订与审计日志" },
        ].map((t) => (
          <button
            key={t.key}
            type="button"
            onClick={() => setTab(t.key as TabKey)}
            className={`border-b-2 px-4 py-2.5 text-sm font-medium transition ${
              tab === t.key
                ? "border-indigo-600 text-indigo-700"
                : "border-transparent text-slate-500 hover:text-slate-800"
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>

      {/* TAB 0: Materials & Online Real Data Sourcing */}
      {tab === "materials" && (
        <div className="grid gap-5 lg:grid-cols-2">
          <div className="min-w-0 space-y-4">
            <div className="rounded-xl border border-teal-200 bg-white p-5 space-y-3 text-xs">
              <div className="flex items-center justify-between">
                <h2 className="text-sm font-bold text-slate-900">AI 联网搜索并拉取真实公开素材（GitHub / Zenodo）</h2>
                <CheckBadge status={data.source_manifest?.provenance_verified ? "pass" : "pending"} />
              </div>
              <p className="text-slate-500">
                自动联网检索领域匹配的真实开源项目或公开科研数据集，实际下载原始文件到 <code>runs/{runId}/input/</code> 并记录真实 URL、许可协议与 SHA-256（绝不编造假数据）。
              </p>
              <div className="flex flex-wrap gap-2">
                <input
                  type="text"
                  value={sourceQuery}
                  onChange={(e) => setSourceQuery(e.target.value)}
                  placeholder="可选：自定义检索关键词（留空则按子领域与参考题自动生成）"
                  className="flex-1 min-w-[200px] rounded-lg border border-slate-200 px-3 py-2"
                />
                <button
                  type="button"
                  disabled={runAction.isPending}
                  onClick={() =>
                    runAction.mutate(async () => {
                      const res = await api.searchOnlineMaterials(runId, sourceQuery);
                      setOnlineCandidates(res.candidates);
                      return res;
                    })
                  }
                  className="rounded-lg border border-teal-300 bg-teal-50 px-3 py-2 font-semibold text-teal-800 hover:bg-teal-100"
                >
                  搜索候选源
                </button>
                <button
                  type="button"
                  disabled={runAction.isPending}
                  onClick={() => runAction.mutate(() => api.sourceMaterialsOnline(runId, { custom_query: sourceQuery }))}
                  className="rounded-lg bg-teal-600 px-3.5 py-2 font-semibold text-white hover:bg-teal-700 disabled:opacity-50"
                >
                  一键拉取公开素材（无果时自动 AI 兜底）
                </button>
                <button
                  type="button"
                  disabled={runAction.isPending}
                  onClick={() => runAction.mutate(() => api.curateMaterialsWithAi(runId, sourceQuery))}
                  className="rounded-lg border border-indigo-300 bg-indigo-50 px-3 py-2 font-semibold text-indigo-800 hover:bg-indigo-100 disabled:opacity-50"
                  title="当网上找不到现成公开文件时，让 AI 基于真实标准/基准构建并自动校验格式与语法可用的输入文件"
                >
                  AI 构建可用输入文件（自动校验）
                </button>
              </div>

              {onlineCandidates.length > 0 && (
                <div className="mt-3 space-y-2">
                  <div className="font-semibold text-slate-700">检索到的真实公开数据源（点击任意一条拉取）：</div>
                  {onlineCandidates.map((cand) => (
                    <div key={cand.origin_url} className="rounded-lg border border-slate-200 bg-slate-50 p-3">
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <div className="flex items-center gap-1.5">
                            <MiniPill value={cand.provider} tone="blue" />
                            <a
                              href={cand.origin_url}
                              target="_blank"
                              rel="noreferrer"
                              className="font-semibold text-indigo-700 hover:underline truncate"
                            >
                              {cand.title}
                            </a>
                          </div>
                          <div className="mt-1 text-slate-600">{cand.description || "-"}</div>
                          <div className="mt-1 font-mono text-[11px] text-slate-500">
                            许可：{cand.license} · 版本：{cand.version_or_release} · 可下载文件：{cand.files.length} 个
                          </div>
                        </div>
                        <button
                          type="button"
                          disabled={runAction.isPending}
                          onClick={() =>
                            runAction.mutate(() =>
                              api.sourceMaterialsOnline(runId, {
                                candidate: cand as unknown as Record<string, unknown>,
                              })
                            )
                          }
                          className="shrink-0 rounded-lg bg-indigo-600 px-3 py-1.5 font-semibold text-white hover:bg-indigo-700"
                        >
                          拉取此源
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <details className="rounded-xl border border-slate-200 bg-white p-5 text-xs">
              <summary className="cursor-pointer font-semibold text-slate-800">
                备选：手动上传本地真实素材文件（补充或替代联网拉取）
              </summary>
              <div className="mt-3 space-y-2.5">
                <input
                  type="file"
                  multiple
                  onChange={(e) => setUploadFiles(Array.from(e.target.files || []))}
                  className="block w-full rounded-lg border border-slate-200 p-2"
                />
                <input
                  type="text"
                  value={uploadTitle}
                  onChange={(e) => setUploadTitle(e.target.value)}
                  placeholder="真实素材名称 *"
                  className="w-full rounded-lg border border-slate-200 px-3 py-2"
                />
                <input
                  type="text"
                  value={uploadOrigin}
                  onChange={(e) => setUploadOrigin(e.target.value)}
                  placeholder="来源 URL 或版本编号 *"
                  className="w-full rounded-lg border border-slate-200 px-3 py-2 font-mono"
                />
                <input
                  type="text"
                  value={uploadLicense}
                  onChange={(e) => setUploadLicense(e.target.value)}
                  placeholder="许可协议（如 Apache-2.0 / MIT / CC-BY）"
                  className="w-full rounded-lg border border-slate-200 px-3 py-2"
                />
                <button
                  type="button"
                  disabled={uploadFiles.length === 0 || !uploadOrigin.trim() || runAction.isPending}
                  onClick={() =>
                    runAction.mutate(() =>
                      api.uploadRunMaterials(runId, uploadFiles, {
                        source_title: uploadTitle || "用户上传真实素材",
                        origin_url: uploadOrigin,
                        license_text: uploadLicense,
                      })
                    )
                  }
                  className="rounded-lg bg-slate-900 px-4 py-2 font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
                >
                  上传素材并更新来源清单
                </button>
              </div>
            </details>
          </div>

          <div className="min-w-0 space-y-4">
            <div className="rounded-xl border border-slate-200 bg-white p-5 text-xs">
              <h3 className="mb-3 text-sm font-semibold text-slate-900">
                已就绪的真实素材文件（runs/{runId}/input/）
              </h3>
              {(data.input_files ?? []).length === 0 ? (
                <p className="text-slate-400">尚未拉取素材文件，点击左侧「一键自动拉取最佳素材」即可联网获取。</p>
              ) : (
                <ul className="divide-y divide-slate-100">
                  {(data.input_files ?? []).map((f) => (
                    <li key={f.rel_path} className="flex items-center justify-between py-2">
                      <span className="font-mono text-slate-700 truncate">{f.rel_path}</span>
                      <a
                        href={api.fileUrl(runId, f.rel_path)}
                        download={f.name}
                        className="shrink-0 font-medium text-indigo-600 hover:underline"
                      >
                        {(f.size_bytes / 1024).toFixed(1)} KB
                      </a>
                    </li>
                  ))}
                </ul>
              )}
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-5 text-xs">
              <h3 className="mb-3 text-sm font-semibold text-slate-900">来源清单（source_manifest.json）</h3>
              {(data.source_manifest?.sources ?? []).length === 0 ? (
                <p className="text-slate-400">暂无已验证的来源记录。</p>
              ) : (
                <div className="space-y-2.5">
                  {(data.source_manifest?.sources ?? []).map((s) => (
                    <div key={s.id} className="rounded-lg border border-slate-200 bg-slate-50 p-3 space-y-1">
                      <div className="font-semibold text-slate-900">{s.id} · {s.title}</div>
                      <div>
                        地址：
                        <a href={s.origin_url} target="_blank" rel="noreferrer" className="font-mono text-indigo-600 hover:underline break-all">
                          {s.origin_url}
                        </a>
                      </div>
                      <div className="text-slate-600">版本：{s.version_or_release || "-"} · 许可：{s.license || "-"}</div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* TAB 1: Question, Checklist & AI Generation */}
      {tab === "question" && (
        <div className="grid gap-5 lg:grid-cols-3">
          <div className="min-w-0 space-y-4 lg:col-span-2">
            {can("generate_question") && (
              <div className="rounded-xl border border-amber-200 bg-amber-50/40 p-4 space-y-2.5 text-xs">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="font-bold text-amber-950">出题难度与定制指令（觉得题目太简单？调高档位后点右侧重新生成）</div>
                  <div className="inline-flex rounded-lg border border-amber-200 bg-white p-0.5">
                    {(
                      [
                        { v: "standard", label: "标准 30min" },
                        { v: "hard", label: "高难 45~60min" },
                        { v: "expert", label: "专家压测级 60+min" },
                      ] as Array<{ v: DifficultyLevel; label: string }>
                    ).map((opt) => (
                      <button
                        key={opt.v}
                        type="button"
                        onClick={() => setGenDifficulty(opt.v)}
                        className={`rounded-md px-2.5 py-1 font-semibold transition ${
                          genDifficulty === opt.v
                            ? "bg-indigo-600 text-white"
                            : "text-slate-600 hover:bg-slate-100"
                        }`}
                      >
                        {opt.label}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="flex flex-wrap gap-2">
                  <input
                    type="text"
                    value={genInstructions}
                    onChange={(e) => setGenInstructions(e.target.value)}
                    placeholder="可选：补充本题具体加难要求（如：必须用 C++17 编译、加入极端对抗用例、性能加速比 > 10x、至少 10 条定量 Checklist）"
                    className="flex-1 min-w-[220px] rounded-lg border border-amber-200 bg-white px-3 py-1.5"
                  />
                  <button
                    type="button"
                    disabled={runAction.isPending}
                    onClick={() =>
                      runAction.mutate(() =>
                        api.generateQuestion(runId, {
                          difficulty_level: genDifficulty,
                          custom_instructions: genInstructions,
                        })
                      )
                    }
                    className="whitespace-nowrap rounded-lg bg-indigo-600 px-3.5 py-1.5 font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
                  >
                    1. 按当前难度 AI 出题
                  </button>
                  {can("approve_question") && (
                    <button
                      type="button"
                      disabled={runAction.isPending}
                      onClick={() => runAction.mutate(() => api.approveQuestion(runId))}
                      className="whitespace-nowrap rounded-lg bg-emerald-600 px-3.5 py-1.5 font-semibold text-white hover:bg-emerald-700 disabled:opacity-50"
                    >
                      2. 直接确认题目 (Approve)
                    </button>
                  )}
                </div>
              </div>
            )}
            <div className="rounded-xl border border-slate-200 bg-white p-5">
              <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                <h2 className="text-sm font-semibold text-slate-900">题目正文（question.md）</h2>
                {can("generate_question") && !editingDraft && (
                  <button
                    type="button"
                    onClick={() => {
                      setDraftQuestion(data.question_md || "");
                      setDraftChecklist(
                        data.checklist.length > 0
                          ? data.checklist.map((c) => ({ ...c }))
                          : [{ id: "C1", requirement: "", verification_method: "", evidence_required: "" }]
                      );
                      setEditingDraft(true);
                    }}
                    className="rounded-lg border border-indigo-200 bg-indigo-50 px-3 py-1 text-xs font-semibold text-indigo-700 hover:bg-indigo-100"
                  >
                    在线编辑题目与 Checklist
                  </button>
                )}
              </div>

              {editingDraft ? (
                <div className="space-y-4">
                  <textarea
                    rows={10}
                    value={draftQuestion}
                    onChange={(e) => setDraftQuestion(e.target.value)}
                    placeholder="直接输入中文口语化的同事交代题面（需点名入口文件与 base/output 交付物）..."
                    className="w-full rounded-lg border border-indigo-200 p-3 text-sm leading-relaxed"
                  />
                  <div className="space-y-2">
                    <div className="flex items-center justify-between">
                      <span className="text-xs font-semibold text-slate-700">Checklist 条目</span>
                      <button
                        type="button"
                        onClick={() =>
                          setDraftChecklist((prev) => [
                            ...prev,
                            { id: `C${prev.length + 1}`, requirement: "", verification_method: "", evidence_required: "" },
                          ])
                        }
                        className="rounded border border-slate-200 px-2 py-1 text-xs text-slate-700 hover:bg-slate-50"
                      >
                        + 添加一条
                      </button>
                    </div>
                    {draftChecklist.map((item, idx) => (
                      <div key={idx} className="grid gap-2 rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs sm:grid-cols-12">
                        <input
                          type="text"
                          value={item.id}
                          onChange={(e) =>
                            setDraftChecklist((prev) => prev.map((c, i) => (i === idx ? { ...c, id: e.target.value } : c)))
                          }
                          className="rounded border border-slate-200 bg-white px-2 py-1 font-mono font-bold sm:col-span-2"
                        />
                        <input
                          type="text"
                          value={item.requirement}
                          onChange={(e) =>
                            setDraftChecklist((prev) => prev.map((c, i) => (i === idx ? { ...c, requirement: e.target.value } : c)))
                          }
                          placeholder="验收要求"
                          className="rounded border border-slate-200 bg-white px-2 py-1 sm:col-span-10"
                        />
                        <input
                          type="text"
                          value={item.verification_method}
                          onChange={(e) =>
                            setDraftChecklist((prev) => prev.map((c, i) => (i === idx ? { ...c, verification_method: e.target.value } : c)))
                          }
                          placeholder="验证方式"
                          className="rounded border border-slate-200 bg-white px-2 py-1 sm:col-span-6"
                        />
                        <input
                          type="text"
                          value={item.evidence_required}
                          onChange={(e) =>
                            setDraftChecklist((prev) => prev.map((c, i) => (i === idx ? { ...c, evidence_required: e.target.value } : c)))
                          }
                          placeholder="证据要求"
                          className="rounded border border-slate-200 bg-white px-2 py-1 sm:col-span-5"
                        />
                        <button
                          type="button"
                          onClick={() => setDraftChecklist((prev) => prev.filter((_, i) => i !== idx))}
                          className="rounded border border-rose-200 px-2 py-1 text-rose-600 hover:bg-rose-50 sm:col-span-1"
                        >
                          删
                        </button>
                      </div>
                    ))}
                  </div>
                  <div className="flex justify-end gap-2">
                    <button
                      type="button"
                      onClick={() => setEditingDraft(false)}
                      className="rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-medium text-slate-600"
                    >
                      取消
                    </button>
                    <button
                      type="button"
                      disabled={runAction.isPending}
                      onClick={() =>
                        runAction.mutate(
                          () =>
                            api.updateQuestionDraft(runId, {
                              question_md: draftQuestion,
                              checklist: draftChecklist,
                            }),
                          { onSuccess: () => setEditingDraft(false) }
                        )
                      }
                      className="rounded-lg bg-indigo-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-indigo-700"
                    >
                      保存并运行确定性校验
                    </button>
                  </div>
                </div>
              ) : activeQuestionMd ? (
                <pre className="whitespace-pre-wrap rounded-lg bg-slate-50 p-4 text-sm leading-relaxed text-slate-800">
                  {activeQuestionMd}
                </pre>
              ) : (
                <p className="text-sm text-slate-400">尚未生成题目，点击上方按钮或「在线编辑题目与 Checklist」。</p>
              )}
            </div>

            {!editingDraft && (
              <div className="rounded-xl border border-slate-200 bg-white p-5">
                <h2 className="mb-3 text-sm font-semibold text-slate-900">
                  Round {activeRoundNo} 结构化 Checklist（{activeChecklist.length} 项）
                </h2>
                <div className="space-y-2.5">
                  {activeChecklist.map((item) => (
                    <div key={item.id} className="rounded-lg border border-slate-200 bg-slate-50/70 p-3 text-xs">
                      <div className="font-mono font-bold text-indigo-700">{item.id}</div>
                      <div className="mt-1 font-medium text-slate-900">{item.requirement}</div>
                      <div className="mt-1.5 text-slate-600">验证方式：{item.verification_method}</div>
                      <div className="mt-0.5 text-slate-500">证据要求：{item.evidence_required}</div>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>

          <div className="min-w-0 space-y-4">
            <div className="rounded-xl border border-slate-200 bg-white p-4">
              <h3 className="text-sm font-semibold text-slate-900">确定性校验与 AI 告警</h3>
              {state.question.validation_errors.length === 0 ? (
                <div className="mt-2 rounded-lg bg-emerald-50 p-3 text-xs text-emerald-700">
                  无阻塞校验错误。
                </div>
              ) : (
                <ul className="mt-2 list-disc space-y-1 pl-4 text-xs text-rose-700">
                  {state.question.validation_errors.map((e, i) => (
                    <li key={i}>{e}</li>
                  ))}
                </ul>
              )}
              {state.question.warnings.length > 0 && (
                <ul className="mt-3 list-disc space-y-1 pl-4 text-xs text-amber-700">
                  {state.question.warnings.map((w, i) => (
                    <li key={i}>{w}</li>
                  ))}
                </ul>
              )}
              {can("generate_question") &&
                (state.question.warnings.length > 0 || state.question.validation_errors.length > 0) && (
                  <div className="mt-4 space-y-2 border-t border-slate-100 pt-3">
                    <div className="text-[11px] font-semibold text-slate-700">
                      针对上述警告/错误一键修复并重新出题：
                    </div>
                    <button
                      type="button"
                      disabled={runAction.isPending}
                      onClick={() =>
                        runAction.mutate(() =>
                          api.fixWarnings(runId, {
                            fix_materials: "auto",
                            difficulty_level: genDifficulty,
                            custom_instructions: genInstructions,
                          })
                        )
                      }
                      className="w-full rounded-lg bg-amber-600 px-3 py-2 text-xs font-semibold text-white hover:bg-amber-700 disabled:opacity-50"
                    >
                      智能修复警告并重出（缺素材自动 AI 补齐）
                    </button>
                    <div className="grid grid-cols-2 gap-1.5">
                      <button
                        type="button"
                        disabled={runAction.isPending}
                        onClick={() =>
                          runAction.mutate(() =>
                            api.fixWarnings(runId, {
                              fix_materials: "none",
                              difficulty_level: genDifficulty,
                              custom_instructions: genInstructions,
                            })
                          )
                        }
                        className="rounded-lg border border-amber-300 bg-amber-50 px-2 py-1.5 text-[11px] font-semibold text-amber-900 hover:bg-amber-100 disabled:opacity-50"
                      >
                        保留素材，仅重出题面
                      </button>
                      <button
                        type="button"
                        disabled={runAction.isPending}
                        onClick={() =>
                          runAction.mutate(() =>
                            api.fixWarnings(runId, {
                              fix_materials: "curate_ai",
                              difficulty_level: genDifficulty,
                              custom_instructions: genInstructions,
                            })
                          )
                        }
                        className="rounded-lg border border-indigo-200 bg-indigo-50 px-2 py-1.5 text-[11px] font-semibold text-indigo-800 hover:bg-indigo-100 disabled:opacity-50"
                      >
                        重建素材 + 重出题面
                      </button>
                    </div>
                  </div>
                )}
            </div>

            {data.ai_artifacts.manual_generation_prompt && (
              <div className="rounded-xl border border-amber-200 bg-amber-50/40 p-4 text-xs space-y-2">
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-amber-900">已导出离线出题提示词</span>
                  <button
                    type="button"
                    onClick={() => navigator.clipboard.writeText(data.ai_artifacts.manual_generation_prompt || "")}
                    className="rounded border border-amber-300 bg-white px-2 py-1 font-medium text-amber-800 hover:bg-amber-50"
                  >
                    一键复制提示词
                  </button>
                </div>
                <pre className="max-h-40 overflow-auto rounded bg-white p-2 font-mono text-[11px] text-slate-700">
                  {data.ai_artifacts.manual_generation_prompt}
                </pre>
              </div>
            )}

            {can("generate_question") && (
              <div className="rounded-xl border border-slate-200 bg-white p-4">
                <h3 className="text-sm font-semibold text-slate-900">离线导入 AI 出题 JSON</h3>
                <textarea
                  rows={5}
                  value={manualGenJson}
                  onChange={(e) => setManualGenJson(e.target.value)}
                  placeholder='粘贴外部模型返回的 {"question": "...", "checklist": [...]} JSON'
                  className="mt-2 w-full rounded-lg border border-slate-200 p-2 font-mono text-xs"
                />
                <button
                  type="button"
                  disabled={!manualGenJson.trim() || runAction.isPending}
                  onClick={() => {
                    try {
                      const parsed = JSON.parse(manualGenJson);
                      runAction.mutate(() => api.generateQuestion(runId, { manual_import_data: parsed }));
                    } catch {
                      setActionError("离线出题 JSON 格式不合法");
                    }
                  }}
                  className="mt-2 w-full rounded-lg bg-slate-900 py-2 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
                >
                  导入并运行确定性校验
                </button>
              </div>
            )}

            <details className="rounded-xl border border-slate-200 bg-white p-4 text-xs">
              <summary className="cursor-pointer font-semibold text-slate-800">
                AI 出题原始请求 / 响应审计
              </summary>
              <pre className="mt-2 max-h-64 overflow-auto rounded bg-slate-900 p-2.5 text-[11px] text-slate-100">
                {JSON.stringify(
                  {
                    request: data.ai_artifacts.generation_request,
                    response: data.ai_artifacts.generation_response,
                  },
                  null,
                  2
                )}
              </pre>
            </details>
          </div>
        </div>
      )}

      {/* TAB 2: Doubao Execution & Evidence */}
      {tab === "doubao" && roundDetail && (
        <div className="grid gap-5 lg:grid-cols-2">
          <div className="min-w-0 space-y-4">
            <div className="rounded-xl border border-slate-200 bg-white p-5 text-sm">
              <h2 className="mb-3 font-semibold text-slate-900">
                Round {roundDetail.state.round} 豆包执行信息
              </h2>
              <dl className="grid grid-cols-2 gap-3 text-xs">
                <div>
                  <dt className="text-slate-400">豆包项目名</dt>
                  <dd className="mt-0.5 font-mono font-medium">{roundDetail.state.doubao_project_name}</dd>
                </div>
                <div>
                  <dt className="text-slate-400">日志 ID</dt>
                  <dd className="mt-0.5 font-mono font-medium">{roundDetail.state.doubao.log_id || "-"}</dd>
                </div>
                <div className="col-span-2">
                  <dt className="text-slate-400">分享链接</dt>
                  <dd className="mt-0.5">
                    {roundDetail.state.doubao.share_link ? (
                      <a
                        href={roundDetail.state.doubao.share_link}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 font-mono text-indigo-600 hover:underline"
                      >
                        {roundDetail.state.doubao.share_link}
                        <ExternalLink className="h-3 w-3" />
                      </a>
                    ) : (
                      "-"
                    )}
                  </dd>
                </div>
              </dl>
              {roundDetail.feedback_raw && (
                <div className="mt-4">
                  <div className="mb-1 text-xs font-medium text-slate-500">原始反馈文本（feedback_raw.txt）</div>
                  <pre className="whitespace-pre-wrap rounded-lg bg-slate-50 p-3 font-mono text-xs text-slate-700">
                    {roundDetail.feedback_raw}
                  </pre>
                </div>
              )}
              {roundDetail.doubao_result_md && (
                <div className="mt-4">
                  <div className="mb-1 text-xs font-medium text-slate-500">豆包最终回复（doubao_result.md）</div>
                  <pre className="max-h-64 overflow-auto whitespace-pre-wrap rounded-lg bg-slate-50 p-3 text-xs text-slate-700">
                    {roundDetail.doubao_result_md}
                  </pre>
                </div>
              )}
            </div>

            {can("import_doubao_result") && roundDetail.state.round === state.current_round && (
              <div className="rounded-xl border border-amber-200 bg-white p-5">
                <h3 className="text-sm font-semibold text-slate-900">导入本轮豆包执行结果</h3>
                <div className="mt-3 space-y-3 text-xs">
                  <div>
                    <label className="block font-medium text-slate-700">本地产物目录路径（留空则使用本轮 output/ 目录）</label>
                    <input
                      type="text"
                      value={importOutputDir}
                      onChange={(e) => setImportOutputDir(e.target.value)}
                      placeholder="/path/to/doubao/base/output"
                      className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 font-mono"
                    />
                  </div>
                  <div>
                    <label className="block font-medium text-slate-700">反馈与举报原文（包含分享链接与日志 ID）</label>
                    <textarea
                      rows={4}
                      value={importFeedback}
                      onChange={(e) => setImportFeedback(e.target.value)}
                      placeholder={"反馈内容: https://www.doubao.com/thread/...\n日志 ID: 2026..."}
                      className="mt-1 w-full rounded-lg border border-slate-200 p-2 font-mono"
                    />
                  </div>
                  <div>
                    <label className="block font-medium text-slate-700">豆包最终回复正文（可选）</label>
                    <textarea
                      rows={3}
                      value={importResultMd}
                      onChange={(e) => setImportResultMd(e.target.value)}
                      className="mt-1 w-full rounded-lg border border-slate-200 p-2"
                    />
                  </div>
                  <div>
                    <label className="block font-medium text-slate-700">若缺少分享链接/日志 ID，填写缺失原因</label>
                    <input
                      type="text"
                      value={importMissingReason}
                      onChange={(e) => setImportMissingReason(e.target.value)}
                      className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2"
                    />
                  </div>
                  <label className="flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50/60 px-3 py-2 text-xs font-medium text-rose-900">
                    <input
                      type="checkbox"
                      checked={manualTimeoutStop}
                      onChange={(e) => setManualTimeoutStop(e.target.checked)}
                    />
                    运行时长超过 1 小时手动停止（允许空产物，免 AI 复核，直接记为「失败 + 点踩」待上传飞书）
                  </label>
                  {!manualTimeoutStop && (
                    <label className="flex items-center gap-2 rounded-lg border border-indigo-100 bg-indigo-50/50 px-3 py-2 text-xs font-medium text-indigo-900">
                      <input
                        type="checkbox"
                        checked={autoReviewAfterImport}
                        onChange={(e) => setAutoReviewAfterImport(e.target.checked)}
                      />
                      保存后自动在后台启动「AI 复核 + 自动确认点赞/点踩 + 生成无 AI 痕迹质检截图」（不阻塞切下一题）
                    </label>
                  )}
                  <button
                    type="button"
                    disabled={runAction.isPending}
                    onClick={() =>
                      runAction.mutate(() =>
                        api.importDoubao(runId, state.current_round, {
                          output_dir: importOutputDir || undefined,
                          feedback_raw_text: importFeedback || undefined,
                          doubao_result_text: importResultMd || undefined,
                          missing_feedback_reason: importMissingReason || undefined,
                          manual_timeout_stop: manualTimeoutStop,
                          auto_review: manualTimeoutStop ? false : autoReviewAfterImport,
                          auto_confirm: true,
                          auto_compose_screenshot: true,
                        })
                      )
                    }
                    className={`w-full rounded-lg py-2 font-semibold text-white disabled:opacity-50 ${
                      manualTimeoutStop
                        ? "bg-rose-600 hover:bg-rose-700"
                        : "bg-amber-600 hover:bg-amber-700"
                    }`}
                  >
                    {manualTimeoutStop
                      ? "按超时(>1h)手动停止保存 → 直接记失败+点踩（待上传飞书）"
                      : autoReviewAfterImport
                        ? "校验并保存结果 → 自动启动 AI 复核 + 确认 + 出图"
                        : "校验并导入结果"}
                  </button>
                </div>
              </div>
            )}
          </div>

          {/* Evidence Files & Downloads (PRD §6.2 #9) */}
          <div className="min-w-0 space-y-4">
            <div className="rounded-xl border border-slate-200 bg-white p-5">
              <h3 className="mb-3 text-sm font-semibold text-slate-900">
                本轮产物文件（{roundDetail.output_files.length}）+ 导出归档（{data.export_files.length}）
              </h3>
              <ul className="divide-y divide-slate-100 text-xs">
                {[...roundDetail.output_files, ...data.export_files].map((f) => (
                  <li key={f.rel_path} className="flex items-center justify-between py-2">
                    <span className="flex items-center gap-2 font-mono text-slate-700">
                      <FileText className="h-3.5 w-3.5 text-slate-400" />
                      {f.rel_path}
                    </span>
                    <a
                      href={api.fileUrl(runId, f.rel_path)}
                      download={f.name}
                      className="inline-flex items-center gap-1 font-medium text-indigo-600 hover:underline"
                    >
                      <Download className="h-3.5 w-3.5" /> {(f.size_bytes / 1024).toFixed(1)} KB
                    </a>
                  </li>
                ))}
              </ul>
            </div>

            {roundDetail.screenshots.length > 0 && (
              <div className="rounded-xl border border-slate-200 bg-white p-5">
                <h3 className="mb-3 text-sm font-semibold text-slate-900">证据与质检截图</h3>
                <div className="grid grid-cols-2 gap-3">
                  {roundDetail.screenshots.map((s) => (
                    <a
                      key={s.rel_path}
                      href={api.fileUrl(runId, s.rel_path)}
                      target="_blank"
                      rel="noreferrer"
                      className="overflow-hidden rounded-lg border border-slate-200 hover:border-indigo-400"
                    >
                      <img src={api.fileUrl(runId, s.rel_path)} alt={s.name} className="h-36 w-full object-cover" />
                      <div className="truncate bg-slate-50 px-2 py-1 font-mono text-[11px] text-slate-600">{s.name}</div>
                    </a>
                  ))}
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* TAB 3: Auto Check, AI Review & Human Confirmation (PRD §5.6, §5.7) */}
      {tab === "review" && roundDetail && (
        <div className="space-y-5">
          {/* Auto Check Report */}
          <div className="rounded-xl border border-slate-200 bg-white p-5">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold text-slate-900">脚本自动检查结果</h2>
              {roundDetail.auto_check && (
                <CheckBadge status={roundDetail.auto_check.passed ? "pass" : "failed"} />
              )}
            </div>
            {roundDetail.auto_check ? (
              <div className="mt-3 grid gap-2 sm:grid-cols-2">
                {roundDetail.auto_check.findings.map((f, idx) => (
                  <div key={idx} className="flex items-center justify-between rounded-lg border border-slate-100 bg-slate-50 px-3 py-2 text-xs">
                    <div className="min-w-0 pr-2">
                      <div className="font-mono font-medium text-slate-800 truncate">{f.target_path || f.check_name}</div>
                      <div className="text-slate-500">{f.detail}</div>
                    </div>
                    <CheckBadge status={f.status} />
                  </div>
                ))}
              </div>
            ) : (
              <p className="mt-2 text-xs text-slate-400">尚未执行自动检查。</p>
            )}
          </div>

          {/* Checklist AI Review + Override Table */}
          <div className="rounded-xl border border-slate-200 bg-white p-5">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-sm font-semibold text-slate-900">Checklist 逐条复核与人工确认</h2>
              {can("run_review") && roundDetail.state.round === state.current_round && (
                <div className="flex items-center gap-2">
                  <input
                    type="text"
                    value={manualReviewJson}
                    onChange={(e) => setManualReviewJson(e.target.value)}
                    placeholder="可选：粘贴离线 AI 复核 JSON"
                    className="rounded-lg border border-slate-200 px-2.5 py-1.5 font-mono text-xs w-64"
                  />
                  {manualReviewJson.trim() && (
                    <button
                      type="button"
                      onClick={() => {
                        try {
                          const parsed = JSON.parse(manualReviewJson);
                          runAction.mutate(() =>
                            api.runReview(runId, state.current_round, { use_ai: true, manual_import_data: parsed })
                          );
                        } catch {
                          setActionError("离线复核 JSON 格式不合法");
                        }
                      }}
                      className="rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-semibold text-white"
                    >
                      导入复核 JSON
                    </button>
                  )}
                </div>
              )}
            </div>

            {roundDetail.execution_review ? (
              <div className="overflow-x-auto">
                <table className="min-w-full divide-y divide-slate-200 text-xs">
                  <thead className="bg-slate-50 text-left text-slate-500">
                    <tr className="whitespace-nowrap">
                      <th className="px-3 py-2">ID</th>
                      <th className="px-3 py-2">要求</th>
                      <th className="px-3 py-2">AI 结论</th>
                      <th className="px-3 py-2">最终结论</th>
                      <th className="px-3 py-2">实测值 / 证据 / 复核说明</th>
                      <th className="px-3 py-2">操作</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {roundDetail.execution_review.checklist_results.map((item) => (
                      <tr key={item.id}>
                        <td className="px-3 py-2.5 font-mono font-bold text-indigo-700">{item.id}</td>
                        <td className="px-3 py-2.5 max-w-xs text-slate-800">{item.requirement}</td>
                        <td className="px-3 py-2.5"><CheckBadge status={item.ai_status} /></td>
                        <td className="px-3 py-2.5">
                          <div className="flex items-center gap-1">
                            <CheckBadge status={item.final_status} />
                            {item.is_overridden && <MiniPill value="人工修改" tone="amber" />}
                          </div>
                        </td>
                        <td className="px-3 py-2.5 text-slate-600">
                          {item.observed_value && <div>实测：{item.observed_value}</div>}
                          {item.evidence_path && <div className="font-mono text-[11px] text-indigo-600">证据：{item.evidence_path}</div>}
                          {item.reason && <div className="text-slate-500">{item.reason}</div>}
                        </td>
                        <td className="px-3 py-2.5">
                          {can("override_checklist") && roundDetail.state.round === state.current_round && (
                            <button
                              type="button"
                              onClick={() => {
                                setOverrideTarget(item);
                                setOverrideStatus((item.final_status as "pass" | "failed" | "pending") || "pass");
                                setOverrideReason("");
                              }}
                              className="rounded border border-slate-300 px-2 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-100"
                            >
                              修改结论
                            </button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p className="text-xs text-slate-400">尚未生成 AI 复核结果。</p>
            )}

            {/* Confirmed Summary Banner */}
            {roundDetail.execution_review?.confirmed && (
              <div className="mt-5 rounded-xl border border-emerald-200 bg-emerald-50/60 p-4 text-xs">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2 font-semibold text-emerald-900">
                    <ShieldCheck className="h-4 w-4 text-emerald-600" />
                    <span>复核已确认</span>
                    <CheckBadge status={roundDetail.execution_review.final_overall_result || "pending"} />
                    <MiniPill
                      value={
                        roundDetail.execution_review.user_vote === "like"
                          ? "点赞 (like)"
                          : roundDetail.execution_review.user_vote === "dislike"
                            ? "点踩 (dislike)"
                            : "未表态"
                      }
                      tone={roundDetail.execution_review.user_vote === "like" ? "green" : "amber"}
                    />
                  </div>
                  <span className="font-mono text-[11px] text-emerald-700">
                    确认方式：{roundDetail.execution_review.confirmed_by || "auto"}
                  </span>
                </div>
                {roundDetail.execution_review.vote_reason && (
                  <p className="mt-2 text-slate-700">
                    结论说明：{roundDetail.execution_review.vote_reason}
                  </p>
                )}
              </div>
            )}

            {/* Neutral QC Comparison Screenshot Preview */}
            {roundDetail.execution_review && (
              <div className="mt-5 rounded-xl border border-slate-200 bg-slate-50/70 p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h3 className="text-xs font-semibold text-slate-900">质检复核对照截图（仅含不通过项 · 无 AI 痕迹）</h3>
                    <p className="mt-0.5 text-[11px] text-slate-500">
                      按规则仅针对未通过/待核实 Checklist 项（或点踩项）生成三列对照图；若全部检查通过且点赞则无需截图（飞书上传自动留空）。
                    </p>
                  </div>
                  <button
                    type="button"
                    disabled={runAction.isPending}
                    onClick={() =>
                      runAction.mutate(() => api.composeScreenshot(runId, roundDetail.state.round))
                    }
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50"
                  >
                    <RefreshCw className="h-3.5 w-3.5" /> 重新生成质检截图
                  </button>
                </div>
                {roundDetail.screenshots.length > 0 ? (
                  <div className="mt-3 grid gap-3 sm:grid-cols-2">
                    {roundDetail.screenshots.map((s) => (
                      <div
                        key={s.rel_path}
                        className="overflow-hidden rounded-lg border border-slate-200 bg-white"
                      >
                        <a
                          href={api.fileUrl(runId, s.rel_path)}
                          target="_blank"
                          rel="noreferrer"
                          className="block hover:opacity-95"
                        >
                          <img
                            src={api.fileUrl(runId, s.rel_path)}
                            alt={s.name}
                            className="max-h-72 w-full object-contain bg-white"
                          />
                        </a>
                        <div className="flex items-center justify-between gap-2 border-t border-slate-100 bg-slate-50 px-3 py-1.5 text-[11px]">
                          <span className="truncate font-mono text-slate-600" title={s.rel_path}>
                            {s.name}
                          </span>
                          <a
                            href={api.fileUrl(runId, s.rel_path)}
                            download={s.name}
                            className="inline-flex shrink-0 items-center gap-1 font-medium text-indigo-600 hover:text-indigo-800"
                          >
                            <Download className="h-3 w-3" /> 下载原图
                          </a>
                        </div>
                      </div>
                    ))}
                  </div>
                ) : roundDetail.execution_review.final_overall_result === "pass" &&
                  roundDetail.execution_review.user_vote !== "dislike" ? (
                  <p className="mt-2 rounded-lg border border-emerald-200 bg-emerald-50/70 px-3 py-2 text-xs text-emerald-800">
                    本题全部 Checklist 已检查通过且未点踩，按规则无需生成人工质检截图（飞书上传将自动留空）。
                  </p>
                ) : (
                  <p className="mt-2 text-xs text-slate-400">
                    尚未生成对照截图，点击右上角「重新生成质检截图」即可生成。
                  </p>
                )}
              </div>
            )}

            {/* Human Confirmation / Override Panel */}
            {can("confirm_review") && roundDetail.execution_review && roundDetail.state.round === state.current_round && (
              <div className="mt-5 rounded-xl border border-indigo-200 bg-indigo-50/40 p-4">
                <h3 className="text-xs font-semibold text-indigo-900">
                  {roundDetail.execution_review.confirmed
                    ? "如需人工调整点赞/点踩或覆盖复核结论"
                    : "人工确认复核结论与点赞/点踩（也可直接使用顶部「AI 复核 + 自动确认」）"}
                </h3>
                <div className="mt-3 flex flex-wrap items-center gap-3">
                  <button
                    type="button"
                    onClick={() => setVote("like")}
                    className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-semibold ${
                      vote === "like" ? "border-emerald-500 bg-emerald-50 text-emerald-700" : "border-slate-200 bg-white text-slate-600"
                    }`}
                  >
                    <ThumbsUp className="h-3.5 w-3.5" /> 点赞
                  </button>
                  <button
                    type="button"
                    onClick={() => setVote("dislike")}
                    className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-semibold ${
                      vote === "dislike" ? "border-rose-500 bg-rose-50 text-rose-700" : "border-slate-200 bg-white text-slate-600"
                    }`}
                  >
                    <ThumbsDown className="h-3.5 w-3.5" /> 点踩（必填原因）
                  </button>
                  <input
                    type="text"
                    value={voteReason}
                    onChange={(e) => setVoteReason(e.target.value)}
                    placeholder="填写本轮真实使用体验或点踩原因..."
                    className="flex-1 min-w-[240px] rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs"
                  />
                  <button
                    type="button"
                    disabled={runAction.isPending}
                    onClick={() =>
                      runAction.mutate(() =>
                        api.confirmReview(runId, state.current_round, {
                          user_vote: vote,
                          vote_reason: voteReason,
                          actor: overrideActor || "annotator",
                        })
                      )
                    }
                    className="inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-indigo-700"
                  >
                    <ShieldCheck className="h-3.5 w-3.5" /> 确认复核结论
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* TAB 4: Feishu & AIDP (MVP-2 live preview, dedup, upload & readback diff) */}
      {tab === "feishu" && roundDetail && (
        <div className="grid gap-5 lg:grid-cols-2">
          <div className="min-w-0 space-y-4">
            <div className="rounded-xl border border-slate-200 bg-white p-5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="text-sm font-semibold text-slate-900">飞书连接状态与上传控制（Round {roundDetail.state.round}）</h2>
                <MiniPill
                  value={feishuStatus?.enabled ? `在线模式 (${feishuStatus.table_type})` : "本地归档模式"}
                  tone={feishuStatus?.enabled ? "green" : "amber"}
                />
              </div>
              {feishuStatus && (
                <div className="mt-3 rounded-lg bg-slate-50 p-3 text-xs text-slate-600 space-y-1">
                  <div>
                    目标表：<span className="font-mono">{feishuStatus.app_token || feishuStatus.sheet_url || "未配置"}</span>
                    {feishuStatus.table_id && <> / <span className="font-mono">{feishuStatus.table_id}</span></>}
                  </div>
                  <div>
                    用户态授权：<span className="font-mono">{feishuStatus.auth?.user_status || "未检查"}</span> · 已读字段：{feishuStatus.fields.length} 列
                  </div>
                  {feishuStatus.error && <div className="text-rose-600">⚠ {feishuStatus.error}</div>}
                </div>
              )}

              <div className="mt-4 flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  disabled={runAction.isPending}
                  onClick={() => runAction.mutate(() => api.composeScreenshot(runId, roundDetail.state.round))}
                  className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                >
                  生成三列对照截图
                </button>
                {can("upload_feishu") && roundDetail.state.round === state.current_round && (
                  <>
                    <button
                      type="button"
                      disabled={runAction.isPending}
                      onClick={() =>
                        runAction.mutate(async () => {
                          const p = await api.uploadFeishu(runId, state.current_round, { dry_run: true });
                          setFeishuPreview(p);
                          return p;
                        })
                      }
                      className="rounded-lg border border-violet-300 bg-violet-50 px-3 py-1.5 text-xs font-semibold text-violet-700 hover:bg-violet-100"
                    >
                      上传前预览 & 查重
                    </button>
                    <button
                      type="button"
                      disabled={runAction.isPending}
                      onClick={() =>
                        runAction.mutate(() =>
                          api.uploadFeishu(runId, state.current_round, {
                            local_only: feishuStatus?.enabled ? false : true,
                            verify_download: verifyDownload,
                          })
                        )
                      }
                      className="rounded-lg bg-violet-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-violet-700 disabled:opacity-50"
                    >
                      {feishuStatus?.enabled ? "上传飞书并回读验证" : "本地打包核验（MVP-1 模式）"}
                    </button>
                  </>
                )}
                {roundDetail.state.feishu.record_id && (
                  <button
                    type="button"
                    disabled={runAction.isPending}
                    onClick={() =>
                      runAction.mutate(() =>
                        api.verifyFeishu(runId, roundDetail.state.round, { verify_download: verifyDownload })
                      )
                    }
                    className="rounded-lg border border-teal-300 bg-teal-50 px-3 py-1.5 text-xs font-semibold text-teal-700 hover:bg-teal-100"
                  >
                    重新回读核验
                  </button>
                )}
              </div>

              <label className="mt-3 inline-flex items-center gap-2 text-xs text-slate-600">
                <input
                  type="checkbox"
                  checked={verifyDownload}
                  onChange={(e) => setVerifyDownload(e.target.checked)}
                />
                回读时下载线上附件校验 SHA-256
              </label>
            </div>

            {feishuPreview && (
              <div className="rounded-xl border border-violet-200 bg-white p-5">
                <h3 className="mb-2 text-sm font-semibold text-violet-900">上传前目标表与字段预览（Dry Run）</h3>
                <pre className="max-h-72 overflow-auto rounded-lg bg-slate-900 p-3 text-[11px] text-slate-100">
                  {JSON.stringify(feishuPreview, null, 2)}
                </pre>
              </div>
            )}

            <div className="rounded-xl border border-slate-200 bg-white p-5">
              <div className="mb-3 flex items-center justify-between">
                <h2 className="text-sm font-semibold text-slate-900">飞书记录与回读核验结果</h2>
                {roundDetail.state.feishu.record_id && (
                  <CheckBadge status={roundDetail.state.feishu.verified ? "pass" : "failed"} />
                )}
              </div>
              {data.feishu_export ? (
                <pre className="max-h-96 overflow-auto rounded-lg bg-slate-900 p-3 text-[11px] text-slate-100">
                  {JSON.stringify(data.feishu_export, null, 2)}
                </pre>
              ) : (
                <p className="text-xs text-slate-400">尚未生成飞书上传记录。</p>
              )}
            </div>
          </div>

          <div className="min-w-0 space-y-4">
            <div className="rounded-xl border border-slate-200 bg-white p-5">
              <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                <h2 className="text-sm font-semibold text-slate-900">
                  AIDP 上传清单与最终对账（Round {roundDetail.state.round}）
                </h2>
                <div className="flex items-center gap-1.5">
                  {roundDetail.state.aidp?.task_id && (
                    <MiniPill value={`题目ID: ${roundDetail.state.aidp.task_id}`} tone="green" />
                  )}
                  {roundDetail.state.aidp?.verified && <CheckBadge status="pass" />}
                </div>
              </div>

              <div className="mb-3 flex flex-wrap gap-2">
                <button
                  type="button"
                  disabled={runAction.isPending}
                  onClick={() => runAction.mutate(() => api.exportAidp(runId, roundDetail.state.round, false))}
                  className="rounded-lg border border-teal-300 bg-teal-50 px-3 py-1.5 text-xs font-semibold text-teal-700 hover:bg-teal-100"
                >
                  导出本轮 AIDP 清单
                </button>
                <button
                  type="button"
                  disabled={runAction.isPending}
                  onClick={() => runAction.mutate(() => api.exportAidp(runId, undefined, true))}
                  className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                >
                  导出全部轮次清单
                </button>
                <button
                  type="button"
                  disabled={runAction.isPending}
                  onClick={() =>
                    runAction.mutate(async () => {
                      const res = await api.verifyAidp(runId, roundDetail.state.round);
                      setAidpAudit(res.audit);
                      return res;
                    })
                  }
                  className="rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-semibold text-white hover:bg-slate-800"
                >
                  执行最终状态核对 (Audit)
                </button>
              </div>

              {data.aidp_export ? (
                <pre className="max-h-64 overflow-auto rounded-lg bg-slate-900 p-3 text-[11px] text-slate-100">
                  {JSON.stringify(data.aidp_export, null, 2)}
                </pre>
              ) : (
                <p className="text-xs text-slate-400">尚未导出 AIDP 上传清单。</p>
              )}

              {(can("reconcile_aidp") || roundDetail.state.feishu.record_id) && (
                <div className="mt-4 flex gap-2">
                  <input
                    type="text"
                    value={aidpTaskId}
                    onChange={(e) => setAidpTaskId(e.target.value)}
                    placeholder={`输入 Round ${roundDetail.state.round} 的 AIDP 平台题目 ID`}
                    className="flex-1 rounded-lg border border-slate-200 px-3 py-2 font-mono text-xs"
                  />
                  <button
                    type="button"
                    disabled={!aidpTaskId.trim() || runAction.isPending}
                    onClick={() =>
                      runAction.mutate(() => api.reconcileAidp(runId, aidpTaskId.trim(), roundDetail.state.round))
                    }
                    className="rounded-lg bg-teal-600 px-4 py-2 text-xs font-semibold text-white hover:bg-teal-700 disabled:opacity-50"
                  >
                    回写题目 ID
                  </button>
                </div>
              )}

              {aidpAudit && (
                <div className="mt-4 space-y-1.5 rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs">
                  <div className="flex items-center justify-between font-semibold text-slate-800">
                    <span>AIDP 最终防篡改与状态核对报告</span>
                    <CheckBadge status={aidpAudit.passed ? "pass" : "failed"} />
                  </div>
                  {aidpAudit.checks.map((chk) => (
                    <div key={chk.name} className="flex items-center justify-between border-t border-slate-200/70 pt-1.5">
                      <div>
                        <span className="font-mono font-medium text-slate-700">{chk.name}</span>
                        <span className="ml-2 text-slate-500">{chk.detail}</span>
                      </div>
                      <CheckBadge status={chk.passed ? "pass" : "failed"} />
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* TAB 5: Timeline, Revisions & Audit Logs */}
      {tab === "audit" && (
        <div className="grid gap-5 lg:grid-cols-2">
          <div className="min-w-0 space-y-4">
            {can("create_next_round") && (
              <div className="rounded-xl border border-rose-200 bg-rose-50/40 p-5">
                <h3 className="flex items-center gap-1.5 text-sm font-semibold text-rose-900">
                  <RefreshCw className="h-4 w-4" /> 创建隔离的下一轮（Round {state.current_round + 1} / 3）
                </h3>
                <p className="mt-1 text-xs text-rose-700">
                  新轮次将从原始素材重新构建只读输入，严禁复制上一轮 output、代码、压缩包或日志。
                </p>
                <div className="mt-3">
                  <button
                    type="button"
                    disabled={runAction.isPending}
                    onClick={() => runAction.mutate(() => api.quickNextRound(runId, true))}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-rose-600 px-4 py-2 text-xs font-semibold text-white hover:bg-rose-700 disabled:opacity-50"
                  >
                    <RefreshCw className="h-3.5 w-3.5" />
                    一键按 R{state.current_round} 失败项 AI 修订并创建 R{state.current_round + 1} 导出豆包包
                  </button>
                </div>
                <div className="mt-3 space-y-2 border-t border-rose-200/80 pt-3 text-xs">
                  <div className="font-medium text-rose-800">或手动自定义修订说明（仅创建下一轮，暂不自动导出）：</div>
                  <input
                    type="text"
                    value={retryReason}
                    onChange={(e) => setRetryReason(e.target.value)}
                    placeholder="必填：本轮失败原因 / 修订目标"
                    className="w-full rounded-lg border border-rose-200 bg-white px-3 py-2"
                  />
                  <textarea
                    rows={2}
                    value={retrySummary}
                    onChange={(e) => setRetrySummary(e.target.value)}
                    placeholder="可选：具体题面或验收口径修订说明"
                    className="w-full rounded-lg border border-rose-200 bg-white p-2"
                  />
                  <button
                    type="button"
                    disabled={!retryReason.trim() || runAction.isPending}
                    onClick={() =>
                      runAction.mutate(() =>
                        api.createNextRound(runId, {
                          reason: retryReason,
                          summary: retrySummary,
                          actor: overrideActor || "annotator",
                        })
                      )
                    }
                    className="rounded-lg bg-rose-600 px-4 py-2 font-semibold text-white hover:bg-rose-700 disabled:opacity-50"
                  >
                    创建下一轮
                  </button>
                </div>
              </div>
            )}

            <div className="rounded-xl border border-slate-200 bg-white p-5">
              <h3 className="mb-3 text-sm font-semibold text-slate-900">流程时间线与每轮修订</h3>
              <div className="space-y-2.5 text-xs">
                {state.history.map((h, i) => (
                  <div key={i} className="border-l-2 border-indigo-200 pl-3">
                    <div className="flex items-center justify-between text-slate-500">
                      <span className="font-mono font-semibold text-indigo-700">{h.event}</span>
                      <span>{h.at}</span>
                    </div>
                    <div className="mt-0.5 text-slate-800">
                      {h.from_stage ? `${h.from_stage} → ` : ""}
                      <span className="font-semibold">{h.to_stage}</span>
                      {h.round_no ? ` (R${h.round_no})` : ""} · {h.actor}
                    </div>
                    {h.note && <div className="text-slate-500">{h.note}</div>}
                  </div>
                ))}
              </div>
            </div>
          </div>

          <div className="min-w-0 space-y-4">
            <div className="rounded-xl border border-slate-200 bg-white p-5">
              <h3 className="mb-3 text-sm font-semibold text-slate-900">人工修改结论审计记录（{data.overrides.length}）</h3>
              {data.overrides.length === 0 ? (
                <p className="text-xs text-slate-400">暂无人工修改 AI 结论记录。</p>
              ) : (
                <div className="space-y-2 text-xs">
                  {data.overrides.map((o) => (
                    <div key={o.id} className="rounded-lg border border-amber-200 bg-amber-50/50 p-3">
                      <div className="font-mono font-semibold text-slate-900">
                        R{o.round_no} · {o.target_id}: {o.before_value} → {o.after_value}
                      </div>
                      <div className="mt-1 text-slate-700">原因：{o.reason}</div>
                      <div className="mt-0.5 text-slate-500">修改人：{o.actor} · {o.created_at}</div>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-5">
              <h3 className="mb-3 text-sm font-semibold text-slate-900">实时事件审计流（events.jsonl）</h3>
              <div className="max-h-80 space-y-2 overflow-auto text-xs">
                {[...data.events].reverse().map((ev) => (
                  <div key={ev.event_id} className="rounded border border-slate-100 bg-slate-50 px-3 py-2">
                    <div className="flex items-center justify-between">
                      <span className="font-mono font-semibold text-slate-800">{ev.event_type}</span>
                      <span className="text-[11px] text-slate-400">{ev.created_at}</span>
                    </div>
                    <div className="mt-0.5 text-slate-700">{ev.message}</div>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Mandatory Audit Override Modal (PRD §5.7) */}
      {overrideTarget && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4">
          <div className="w-full max-w-md rounded-xl bg-white p-5 shadow-xl">
            <h3 className="text-sm font-bold text-slate-900">
              修改 {overrideTarget.id} 复核结论（强制审计留痕）
            </h3>
            <p className="mt-1 text-xs text-slate-500">{overrideTarget.requirement}</p>
            <div className="mt-4 space-y-3 text-xs">
              <div>
                <label className="block font-medium text-slate-700">修改后结论</label>
                <select
                  value={overrideStatus}
                  onChange={(e) => setOverrideStatus(e.target.value as "pass" | "failed" | "pending")}
                  className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2"
                >
                  <option value="pass">pass（证据充分且满足）</option>
                  <option value="failed">failed（明确违反/缺件）</option>
                  <option value="pending">pending（证据不足待核实）</option>
                </select>
              </div>
              <div>
                <label className="block font-medium text-slate-700">修改原因（必填）</label>
                <textarea
                  rows={3}
                  value={overrideReason}
                  onChange={(e) => setOverrideReason(e.target.value)}
                  placeholder="说明具体实测证据或核查依据..."
                  className="mt-1 w-full rounded-lg border border-slate-200 p-2"
                />
              </div>
              <div>
                <label className="block font-medium text-slate-700">修改人（必填）</label>
                <input
                  type="text"
                  value={overrideActor}
                  onChange={(e) => setOverrideActor(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2"
                />
              </div>
            </div>
            <div className="mt-5 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setOverrideTarget(null)}
                className="rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-medium text-slate-600"
              >
                取消
              </button>
              <button
                type="button"
                disabled={!overrideReason.trim() || !overrideActor.trim() || runAction.isPending}
                onClick={() => {
                  runAction.mutate(
                    () =>
                      api.overrideChecklist(runId, state.current_round, {
                        item_id: overrideTarget.id,
                        after_status: overrideStatus,
                        reason: overrideReason,
                        actor: overrideActor,
                      }),
                    { onSuccess: () => setOverrideTarget(null) }
                  );
                }}
                className="rounded-lg bg-indigo-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
              >
                确认并写入审计
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
