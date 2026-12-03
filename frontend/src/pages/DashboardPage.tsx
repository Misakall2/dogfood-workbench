import React, { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Clock,
  Layers,
  RefreshCw,
  Search,
  Sparkles,
  Trash2,
  UploadCloud,
  Wrench,
} from "lucide-react";
import { api } from "../api/client";
import { MiniPill, StageBadge } from "../components/Badges";

interface Props {
  onSelectRun: (runId: string, roundNo?: number) => void;
  onCreateNew?: () => void;
}

export const DashboardPage: React.FC<Props> = ({ onSelectRun, onCreateNew }) => {
  const qc = useQueryClient();
  const [stageFilter, setStageFilter] = useState<string>("");
  const [domainFilter, setDomainFilter] = useState<string>("");
  const [search, setSearch] = useState<string>("");
  const [viewMode, setViewMode] = useState<"all" | "active" | "finished">(() => {
    const saved = typeof window !== "undefined" ? window.localStorage.getItem("dogfood_dash_view_mode") : null;
    return saved === "active" || saved === "finished" || saved === "all" ? saved : "all";
  });
  const [selectedRunIds, setSelectedRunIds] = useState<string[]>([]);
  const [batchConcurrency, setBatchConcurrency] = useState<number>(3);
  const [batchMsg, setBatchMsg] = useState<string | null>(null);

  const changeViewMode = (mode: "all" | "active" | "finished") => {
    setViewMode(mode);
    if (typeof window !== "undefined") {
      window.localStorage.setItem("dogfood_dash_view_mode", mode);
    }
    if (mode !== "all" && stageFilter) {
      setStageFilter("");
    }
  };

  const invalidateAll = () => {
    qc.invalidateQueries({ queryKey: ["runs"] });
    qc.invalidateQueries({ queryKey: ["dashboard"] });
    qc.invalidateQueries({ queryKey: ["catalog-scope"] });
  };

  const batchMut = useMutation({
    mutationFn: (opts: {
      auto_source: boolean;
      auto_generate: boolean;
      auto_fix_warnings?: boolean;
      auto_approve_and_export?: boolean;
    }) =>
      api.runBatchPipeline({ run_ids: selectedRunIds, concurrency: batchConcurrency, ...opts }),
    onSuccess: (res) => {
      setBatchMsg(
        `已启动后台批量任务（${res.run_ids.length} 个运行，${res.concurrency ?? batchConcurrency} 并发` +
          (res.auto_approve_and_export ? "，0 警告自动确认并导出豆包包" : "") +
          "），进度将通过 SSE 自动刷新。"
      );
      setSelectedRunIds([]);
    },
    onError: (err: Error) => setBatchMsg(`批量启动失败：${err.message}`),
  });

  const batchApproveMut = useMutation({
    mutationFn: (runIds: string[]) => api.batchApproveExport(runIds, true),
    onSuccess: (res) => {
      setSelectedRunIds([]);
      invalidateAll();
      const skipText =
        res.skipped.length > 0
          ? `；跳过 ${res.skipped.length} 题（${res.skipped
              .slice(0, 3)
              .map((s) => `${s.run_id}: ${s.reason}`)
              .join("；")}）`
          : "";
      setBatchMsg(
        `批量确认并导出豆包包完成：成功 ${res.succeeded.length} 题（已就绪可直接复制目录与题目去豆包运行）${skipText}`
      );
    },
    onError: (err: Error) => setBatchMsg(`批量确认导出失败：${err.message}`),
  });

  const batchFixWarnMut = useMutation({
    mutationFn: (fixMaterials: "auto" | "none" | "curate_ai") =>
      api.batchFixWarnings({
        run_ids: selectedRunIds,
        fix_materials: fixMaterials,
        concurrency: batchConcurrency,
      }),
    onSuccess: (res) => {
      setBatchMsg(
        `已启动针对警告的批量重出（${res.run_ids.length} 道题，${res.concurrency ?? batchConcurrency} 并发），进度将通过 SSE 自动刷新。`
      );
      setSelectedRunIds([]);
    },
    onError: (err: Error) => setBatchMsg(`针对警告批量重出失败：${err.message}`),
  });

  const batchReviewMut = useMutation({
    mutationFn: (runIds: string[]) =>
      api.batchReview({
        run_ids: runIds,
        auto_confirm: true,
        auto_compose_screenshot: true,
        concurrency: batchConcurrency,
      }),
    onSuccess: (res) => {
      setBatchMsg(
        `已启动后台并发 AI 复核 + 自动确认点赞/点踩 + 生成无 AI 痕迹质检截图（${res.run_ids.length} 道题，${res.concurrency ?? batchConcurrency} 并发），进度将通过 SSE 自动刷新。`
      );
      setSelectedRunIds([]);
    },
    onError: (err: Error) => setBatchMsg(`并发批量复核失败：${err.message}`),
  });

  const batchUploadFeishuMut = useMutation({
    mutationFn: (runIds: string[]) =>
      api.batchUploadFeishu({
        run_ids: runIds,
        verify_download: false,
        concurrency: Math.min(3, Math.max(1, batchConcurrency)),
      }),
    onSuccess: (res) => {
      setBatchMsg(
        `已启动后台批量上传飞书并自动回读校验（${res.run_ids.length} 道题，${res.concurrency ?? 2} 并发），上传完成后页面将自动更新状态（失败/点踩题自动进入「需重试」，通过+点赞题自动「已完成」）。`
      );
      setSelectedRunIds([]);
    },
    onError: (err: Error) => setBatchMsg(`批量上传飞书失败：${err.message}`),
  });

  const batchQuickRetryMut = useMutation({
    mutationFn: (runIds: string[]) =>
      api.batchQuickNextRound(runIds, true, true, batchConcurrency),
    onSuccess: (res) => {
      setSelectedRunIds([]);
      setBatchMsg(
        `已启动后台并发创建下一轮（${res.run_ids.length} 题，${res.concurrency} 并发）：自动结合上轮失败项 AI 修订提示词（不降难）→ 创建独立 -r2/-r3 目录并导出豆包包，进度将通过 SSE 自动刷新。`
      );
    },
    onError: (err: Error) => setBatchMsg(`批量创建下一轮失败：${err.message}`),
  });

  const deleteSingleMut = useMutation({
    mutationFn: ({ runId, force }: { runId: string; force: boolean }) => api.deleteRun(runId, force),
    onSuccess: (res) => {
      setSelectedRunIds((prev) => prev.filter((id) => id !== res.run_id));
      invalidateAll();
      setBatchMsg(`已删除题目「${res.run_id}」及其本地工作目录。`);
    },
    onError: (err: Error, vars) => {
      if (!vars.force && err.message.includes("已关联线上飞书记录")) {
        if (window.confirm(`${err.message}\n\n确定仍要强制删除本地目录与记录吗？`)) {
          deleteSingleMut.mutate({ runId: vars.runId, force: true });
        }
      } else {
        setBatchMsg(`删除失败：${err.message}`);
      }
    },
  });

  const batchDeleteMut = useMutation({
    mutationFn: ({ runIds, force }: { runIds: string[]; force: boolean }) =>
      api.batchDeleteRuns(runIds, force),
    onSuccess: (res, vars) => {
      setSelectedRunIds([]);
      invalidateAll();
      if (res.errors.length > 0 && !vars.force) {
        const blocked = res.errors.map((e) => e.run_id);
        if (
          window.confirm(
            `已删除 ${res.deleted.length} 个题目，另有 ${res.errors.length} 个已关联飞书/AIDP：\n${res.errors
              .map((e) => `- ${e.run_id}: ${e.error}`)
              .join("\n")}\n\n是否强制删除这些题目的本地记录与目录？`
          )
        ) {
          batchDeleteMut.mutate({ runIds: blocked, force: true });
          return;
        }
      }
      setBatchMsg(
        `批量删除完成：已删除 ${res.deleted.length} 个题目` +
          (res.errors.length ? `，${res.errors.length} 个未删除` : "。")
      );
    },
    onError: (err: Error) => setBatchMsg(`批量删除失败：${err.message}`),
  });

  const toggleRun = (id: string) => {
    setSelectedRunIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  const { data: dashboard } = useQuery({
    queryKey: ["dashboard"],
    queryFn: api.getDashboard,
  });

  const { data: runsData, isLoading } = useQuery({
    queryKey: ["runs", stageFilter, domainFilter, search],
    queryFn: () =>
      api.listRuns({
        stage: stageFilter || undefined,
        domain: domainFilter || undefined,
        search: search || undefined,
      }),
  });

  const counts = dashboard?.counts;
  const runs = runsData?.runs ?? [];
  const activeRunCount = runs.filter((r) => r.stage !== "finished").length;
  const finishedRunCount = runs.filter((r) => r.stage === "finished").length;

  const visibleRoundRows = runs.flatMap((r) => {
    const roundItems =
      r.rounds_summary && r.rounds_summary.length > 0
        ? r.rounds_summary
        : [
            {
              round: r.current_round,
              is_current: true,
              stage: r.stage,
              ai_question_status: r.ai_question_status,
              doubao_status: r.doubao_status,
              ai_review_status: r.ai_review_status,
              overall_result: null,
              user_vote: "none",
              feishu_record_id: r.feishu_record_id,
              feishu_status: r.feishu_status,
              aidp_submitted: r.aidp_submitted,
              aidp_task_id: r.aidp_task_id,
              aidp_status: r.aidp_status,
              log_id: r.first_round_log_id,
              origin_id: null,
              doubao_work_dir: r.doubao_work_dir,
              next_action: r.next_action,
            },
          ];
    return roundItems
      .filter((rd) => {
        if (stageFilter) {
          return rd.is_current && rd.stage === stageFilter;
        }
        if (viewMode === "active") {
          return rd.is_current && rd.stage !== "finished";
        }
        if (viewMode === "finished") {
          return rd.stage === "finished" || !rd.is_current;
        }
        return true;
      })
      .map((rd) => ({ r, rd }));
  });
  const warningRunIds = runs
    .filter((r) => r.ai_question_status === "warning" && r.allowed_actions.includes("generate_question"))
    .map((r) => r.run_id);
  const readyZeroWarnDraftIds = runs
    .filter(
      (r) =>
        (r.stage === "draft" && r.ai_question_status === "generated") ||
        r.stage === "ready_for_doubao"
    )
    .map((r) => r.run_id);
  const pendingReviewRunIds = runs
    .filter((r) => r.stage === "ready_for_review" || r.stage === "pending_verification")
    .map((r) => r.run_id);
  const readyUploadRunIds = runs
    .filter((r) => r.stage === "reviewed")
    .map((r) => r.run_id);
  const retryRunIds = runs
    .filter((r) => r.stage === "retry_required" && r.current_round < 3)
    .map((r) => r.run_id);

  const cards = [
    { key: "in_progress", label: "进行中", value: counts?.in_progress ?? 0, stage: "draft", icon: Layers, accent: "text-sky-600" },
    { key: "awaiting_manual", label: "等待人工操作", value: counts?.awaiting_manual ?? 0, stage: "awaiting_user_execution", icon: Clock, accent: "text-amber-600" },
    { key: "pending_review", label: "待复核", value: counts?.pending_review ?? 0, stage: "ready_for_review", icon: Wrench, accent: "text-indigo-600" },
    { key: "pending_upload", label: "待上传", value: counts?.pending_upload ?? 0, stage: "reviewed", icon: UploadCloud, accent: "text-violet-600" },
    { key: "retry_required", label: "需重试", value: counts?.retry_required ?? 0, stage: "retry_required", icon: RefreshCw, accent: "text-rose-600" },
    { key: "finished", label: "已完成", value: counts?.finished ?? 0, stage: "finished", icon: CheckCircle2, accent: "text-emerald-600" },
    { key: "error", label: "出错", value: counts?.error ?? 0, stage: "", icon: AlertTriangle, accent: "text-red-600" },
  ];

  const uniqueDomains = Array.from(new Set((dashboard?.domains ?? []).map((d) => d.domain)));

  return (
    <div className="space-y-6">
      {/* 7 Summary Count Cards (PRD §6.1) */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-7">
        {cards.map((c) => {
          const Icon = c.icon;
          const active = stageFilter && stageFilter === c.stage;
          return (
            <button
              key={c.key}
              type="button"
              onClick={() => setStageFilter(active ? "" : c.stage)}
              className={`rounded-xl border bg-white p-3.5 text-left transition hover:shadow-sm ${
                active ? "border-indigo-500 ring-2 ring-indigo-100" : "border-slate-200"
              }`}
            >
              <div className="flex items-center justify-between">
                <span className="text-xs font-medium text-slate-500">{c.label}</span>
                <Icon className={`h-4 w-4 ${c.accent}`} />
              </div>
              <div className="mt-2 text-2xl font-bold text-slate-900">{c.value}</div>
            </button>
          );
        })}
      </div>

      {/* Filters */}
      <div className="flex flex-wrap items-center gap-3 rounded-xl border border-slate-200 bg-white p-4">
        <div className="relative flex-1 min-w-[220px]">
          <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="搜索运行 ID、子领域或 reference_id..."
            className="w-full rounded-lg border border-slate-200 bg-slate-50 py-2 pl-9 pr-3 text-sm focus:border-indigo-500 focus:bg-white focus:outline-none"
          />
        </div>
        <div className="inline-flex rounded-lg border border-slate-200 bg-slate-100 p-0.5 text-xs">
          {(
            [
              { key: "active", label: `正在做 (${activeRunCount})` },
              { key: "all", label: "全部" },
              { key: "finished", label: `已完成/归档 (${finishedRunCount})` },
            ] as const
          ).map((opt) => {
            const active = !stageFilter && viewMode === opt.key;
            return (
              <button
                key={opt.key}
                type="button"
                onClick={() => changeViewMode(opt.key)}
                className={`whitespace-nowrap rounded-md px-2.5 py-1.5 font-semibold transition ${
                  active
                    ? "bg-white text-indigo-700 shadow-xs"
                    : "text-slate-600 hover:text-slate-900"
                }`}
              >
                {opt.label}
              </button>
            );
          })}
        </div>
        <select
          value={domainFilter}
          onChange={(e) => setDomainFilter(e.target.value)}
          className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm text-slate-700"
        >
          <option value="">全部领域</option>
          {uniqueDomains.map((d) => (
            <option key={d} value={d}>
              {d}
            </option>
          ))}
        </select>
        {stageFilter && (
          <button
            type="button"
            onClick={() => setStageFilter("")}
            className="rounded-lg border border-slate-200 px-3 py-2 text-xs font-medium text-slate-600 hover:bg-slate-100"
          >
            清除阶段筛选 ({stageFilter})
          </button>
        )}
        {readyZeroWarnDraftIds.length > 0 && (
          <button
            type="button"
            disabled={batchApproveMut.isPending}
            onClick={() => batchApproveMut.mutate(readyZeroWarnDraftIds)}
            className="whitespace-nowrap rounded-lg bg-emerald-600 px-3 py-2 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-50"
          >
            一键确认并导出全部 0 警告题 ({readyZeroWarnDraftIds.length})
          </button>
        )}
        {warningRunIds.length > 0 && (
          <button
            type="button"
            onClick={() => setSelectedRunIds(warningRunIds)}
            className="whitespace-nowrap rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-xs font-semibold text-amber-800 hover:bg-amber-100"
          >
            勾选全部告警题 ({warningRunIds.length})
          </button>
        )}
        {pendingReviewRunIds.length > 0 && (
          <button
            type="button"
            onClick={() => {
              setSelectedRunIds(pendingReviewRunIds);
              if (pendingReviewRunIds.length >= 6 && batchConcurrency < 10) {
                setBatchConcurrency(Math.min(10, pendingReviewRunIds.length));
              }
            }}
            className="whitespace-nowrap rounded-lg border border-indigo-300 bg-indigo-50 px-3 py-2 text-xs font-semibold text-indigo-800 hover:bg-indigo-100"
          >
            勾选全部待复核题 ({pendingReviewRunIds.length})
          </button>
        )}
        {readyUploadRunIds.length > 0 && (
          <button
            type="button"
            disabled={batchUploadFeishuMut.isPending}
            onClick={() => {
              if (
                window.confirm(
                  `确定将全部 ${readyUploadRunIds.length} 道待上传题批量上传至飞书多维表格（含附件、产物、质检截图与自动回读校验）吗？`
                )
              ) {
                batchUploadFeishuMut.mutate(readyUploadRunIds);
              }
            }}
            className="inline-flex items-center gap-1 whitespace-nowrap rounded-lg bg-violet-600 px-3 py-2 text-xs font-semibold text-white hover:bg-violet-700 disabled:opacity-50"
          >
            <UploadCloud className="h-3.5 w-3.5" /> 一键批量上传飞书 ({readyUploadRunIds.length})
          </button>
        )}
        {retryRunIds.length > 0 && (
          <button
            type="button"
            disabled={batchQuickRetryMut.isPending}
            onClick={() => batchQuickRetryMut.mutate(retryRunIds)}
            className="inline-flex items-center gap-1 whitespace-nowrap rounded-lg bg-rose-600 px-3 py-2 text-xs font-semibold text-white hover:bg-rose-700 disabled:opacity-50"
          >
            <RefreshCw className="h-3.5 w-3.5" /> 一键批量创建下一轮并导出 ({retryRunIds.length})
          </button>
        )}
        <div className="ml-auto flex items-center gap-3">
          <div className="text-xs text-slate-500">
            AI 引擎:{" "}
            <span className="font-mono font-medium text-slate-700">
              {dashboard?.ai_provider_generation &&
              dashboard?.ai_provider_review &&
              dashboard.ai_provider_generation !== dashboard.ai_provider_review
                ? `出题:${dashboard.ai_provider_generation} / 复核:${dashboard.ai_provider_review}`
                : dashboard?.ai_provider_generation ?? dashboard?.ai_provider ?? "-"}
            </span>
          </div>
          {onCreateNew && (
            <button
              type="button"
              onClick={onCreateNew}
              className="whitespace-nowrap rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-indigo-700"
            >
              + 选题并新建任务
            </button>
          )}
        </div>
      </div>

      {/* Batch AI Action Bar */}
      {(selectedRunIds.length > 0 || batchMsg) && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-indigo-200 bg-indigo-50/70 px-4 py-3 text-xs">
          <div className="font-medium text-indigo-900">
            {selectedRunIds.length > 0
              ? `已勾选 ${selectedRunIds.length} 个任务`
              : batchMsg}
          </div>
          {selectedRunIds.length > 0 && (
            <div className="flex flex-wrap items-center gap-2">
              <select
                value={batchConcurrency}
                onChange={(e) => setBatchConcurrency(Number(e.target.value))}
                title="批量并发数"
                className="rounded-lg border border-indigo-200 bg-white px-2.5 py-1.5 font-mono font-semibold text-indigo-800"
              >
                <option value={1}>1 串行</option>
                <option value={2}>2 并发</option>
                <option value={3}>3 并发</option>
                <option value={4}>4 并发</option>
                <option value={6}>6 并发</option>
                <option value={8}>8 并发</option>
                <option value={10}>10 并发</option>
              </select>
              <button
                type="button"
                disabled={batchReviewMut.isPending}
                onClick={() => batchReviewMut.mutate([...selectedRunIds])}
                className="inline-flex items-center gap-1 rounded-lg bg-indigo-700 px-3 py-1.5 font-semibold text-white hover:bg-indigo-800 disabled:opacity-50"
              >
                <CheckCircle2 className="h-3.5 w-3.5" /> 并发 AI 复核 + 自动确认 + 出图
              </button>
              <button
                type="button"
                disabled={batchUploadFeishuMut.isPending}
                onClick={() => {
                  if (
                    window.confirm(
                      `确定批量上传已勾选的 ${selectedRunIds.length} 个任务中的待上传题到飞书吗？（非待上传阶段会自动跳过）`
                    )
                  ) {
                    batchUploadFeishuMut.mutate([...selectedRunIds]);
                  }
                }}
                className="inline-flex items-center gap-1 rounded-lg bg-violet-600 px-3 py-1.5 font-semibold text-white hover:bg-violet-700 disabled:opacity-50"
              >
                <UploadCloud className="h-3.5 w-3.5" /> 批量上传飞书
              </button>
              <button
                type="button"
                disabled={batchQuickRetryMut.isPending}
                onClick={() => batchQuickRetryMut.mutate([...selectedRunIds])}
                className="inline-flex items-center gap-1 rounded-lg bg-rose-600 px-3 py-1.5 font-semibold text-white hover:bg-rose-700 disabled:opacity-50"
              >
                <RefreshCw className="h-3.5 w-3.5" /> 批量创建下一轮并导出
              </button>
              <button
                type="button"
                disabled={batchMut.isPending}
                onClick={() =>
                  batchMut.mutate({
                    auto_source: true,
                    auto_generate: true,
                    auto_fix_warnings: true,
                    auto_approve_and_export: true,
                  })
                }
                className="inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-3 py-1.5 font-semibold text-white hover:bg-indigo-700"
              >
                <Sparkles className="h-3.5 w-3.5" /> 全自动取材+出题（0 警告直出豆包包）
              </button>
              <button
                type="button"
                disabled={batchApproveMut.isPending}
                onClick={() => batchApproveMut.mutate([...selectedRunIds])}
                className="rounded-lg bg-emerald-600 px-3 py-1.5 font-semibold text-white hover:bg-emerald-700 disabled:opacity-50"
              >
                批量确认并导出豆包包（仅 0 警告）
              </button>
              <button
                type="button"
                disabled={batchFixWarnMut.isPending}
                onClick={() => batchFixWarnMut.mutate("auto")}
                className="rounded-lg bg-amber-600 px-3 py-1.5 font-semibold text-white hover:bg-amber-700 disabled:opacity-50"
              >
                针对警告智能修复并重出
              </button>
              <button
                type="button"
                disabled={batchDeleteMut.isPending}
                onClick={() => {
                  if (
                    window.confirm(
                      `确定删除已勾选的 ${selectedRunIds.length} 个题目吗？\n这将同时清理对应的本地 runs/ 目录和数据库记录（不可撤销）。`
                    )
                  ) {
                    batchDeleteMut.mutate({ runIds: [...selectedRunIds], force: false });
                  }
                }}
                className="inline-flex items-center gap-1 rounded-lg border border-rose-300 bg-rose-50 px-3 py-1.5 font-semibold text-rose-700 hover:bg-rose-100 disabled:opacity-50"
              >
                <Trash2 className="h-3.5 w-3.5" /> 批量删除 ({selectedRunIds.length})
              </button>
              <button
                type="button"
                onClick={() => setSelectedRunIds([])}
                className="text-slate-500 hover:text-slate-800"
              >
                取消
              </button>
            </div>
          )}
        </div>
      )}

      {/* Runs Table */}
      <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xs">
        <div className="overflow-x-auto">
          <table className="w-full min-w-[1080px] divide-y divide-slate-200 text-xs">
            <thead className="bg-slate-50 text-left text-[11px] font-semibold uppercase tracking-wider text-slate-500">
              <tr className="whitespace-nowrap">
                <th className="w-9 px-2.5 py-3"></th>
                <th className="px-3 py-3">运行名称</th>
                <th className="px-3 py-3">领域 / 子领域</th>
                <th className="px-2 py-3">轮次</th>
                <th className="px-2 py-3">当前阶段</th>
                <th className="px-2 py-3">AI 出题</th>
                <th className="px-2 py-3">豆包执行</th>
                <th className="px-2 py-3">AI 复核</th>
                <th className="px-2 py-3">飞书 / AIDP</th>
                <th className="px-3 py-3">下一步操作</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {isLoading ? (
                <tr>
                  <td colSpan={10} className="px-4 py-10 text-center text-slate-400">
                    加载运行列表中...
                  </td>
                </tr>
              ) : visibleRoundRows.length === 0 ? (
                <tr>
                  <td colSpan={10} className="px-4 py-12 text-center text-slate-500">
                    {runs.length === 0
                      ? "暂无运行记录。点击右上角「+ 选题并新建任务」即可勾选认领参考题批量创建。"
                      : viewMode === "active"
                        ? "当前没有正在进行中的题目，可切换「全部」或「已完成/归档」查看历史记录。"
                        : "当前筛选条件下暂无匹配记录。"}
                  </td>
                </tr>
              ) : (
                visibleRoundRows.map(({ r, rd }) => {
                  const isCurrent = rd.is_current;
                  const displayId = rd.round >= 2 ? `${r.run_id}-r${rd.round}` : r.run_id;
                  const reviewLabel =
                    rd.overall_result === "pass"
                      ? rd.user_vote === "like"
                        ? "通过·点赞"
                        : rd.user_vote === "dislike"
                          ? "通过·点踩"
                          : "通过"
                      : rd.overall_result === "failed"
                        ? "失败·点踩"
                        : rd.ai_review_status;
                  return (
                    <tr
                      key={`${r.run_id}::r${rd.round}`}
                      onClick={() => onSelectRun(r.run_id, rd.round)}
                      className={`cursor-pointer transition hover:bg-indigo-50/40 ${
                        !isCurrent ? "bg-slate-50/60 text-slate-500" : ""
                      }`}
                    >
                      <td
                        className="px-2.5 py-3"
                        onClick={(e) => {
                          e.stopPropagation();
                          if (isCurrent) toggleRun(r.run_id);
                        }}
                      >
                        {isCurrent ? (
                          <input
                            type="checkbox"
                            checked={selectedRunIds.includes(r.run_id)}
                            onChange={() => {}}
                          />
                        ) : (
                          <span
                            className="inline-block rounded bg-slate-200/80 px-1 py-0.5 text-[10px] font-medium text-slate-600"
                            title="已归档历史轮次（独立保留，不可被覆盖）"
                          >
                            归档
                          </span>
                        )}
                      </td>
                      <td className="max-w-[220px] px-3 py-3">
                        <div
                          className={`truncate font-mono text-xs font-semibold ${
                            isCurrent ? "text-slate-900" : "text-slate-600"
                          }`}
                          title={displayId}
                        >
                          {displayId}
                        </div>
                        <div className="mt-0.5 truncate text-[11px] text-slate-500" title={r.reference_id}>
                          {rd.log_id ? `log: ${rd.log_id}` : `ref: ${r.reference_id}`}
                        </div>
                        {isCurrent && r.last_error && (
                          <div className="mt-1 truncate text-[11px] text-rose-600" title={r.last_error}>
                            ⚠ {r.last_error}
                          </div>
                        )}
                      </td>
                      <td className="max-w-[130px] px-3 py-3">
                        <div className="truncate font-medium text-slate-800" title={r.domain}>
                          {r.domain}
                        </div>
                        <div className="truncate text-[11px] text-slate-500" title={r.subdomain}>
                          {r.subdomain}
                        </div>
                      </td>
                      <td className="whitespace-nowrap px-2 py-3 font-mono text-xs font-semibold text-slate-700">
                        <span
                          className={`rounded px-1.5 py-0.5 ${
                            isCurrent
                              ? "bg-indigo-100 text-indigo-800"
                              : "bg-slate-200/70 text-slate-600"
                          }`}
                        >
                          R{rd.round}/3
                        </span>
                      </td>
                      <td className="whitespace-nowrap px-2 py-3">
                        <StageBadge stage={rd.stage} />
                      </td>
                      <td className="whitespace-nowrap px-2 py-3">
                        <MiniPill
                          value={rd.ai_question_status}
                          tone={
                            rd.ai_question_status === "approved"
                              ? "green"
                              : rd.ai_question_status === "warning"
                                ? "amber"
                                : "slate"
                          }
                        />
                      </td>
                      <td className="whitespace-nowrap px-2 py-3">
                        <MiniPill
                          value={rd.doubao_status}
                          tone={
                            rd.doubao_status === "imported"
                              ? "green"
                              : rd.doubao_status === "waiting"
                                ? "amber"
                                : "slate"
                          }
                        />
                      </td>
                      <td className="whitespace-nowrap px-2 py-3">
                        <MiniPill
                          value={reviewLabel}
                          tone={
                            rd.overall_result === "failed"
                              ? "amber"
                              : rd.ai_review_status === "confirmed"
                                ? "green"
                                : rd.ai_review_status === "ai_reviewed"
                                  ? "blue"
                                  : "slate"
                          }
                        />
                      </td>
                      <td className="whitespace-nowrap px-2 py-3">
                        <div className="flex flex-col items-start gap-1">
                          <MiniPill
                            value={`飞书:${rd.feishu_status}`}
                            tone={rd.feishu_record_id ? "green" : "slate"}
                          />
                          <MiniPill
                            value={`AIDP:${rd.aidp_status}`}
                            tone={rd.aidp_submitted ? "green" : "slate"}
                          />
                        </div>
                      </td>
                      <td className="whitespace-nowrap px-3 py-3">
                        <div className="flex items-center justify-between gap-2">
                          <span
                            className={`inline-flex items-center gap-1 text-xs font-medium ${
                              isCurrent ? "text-indigo-700" : "text-slate-500"
                            }`}
                            title={rd.next_action}
                          >
                            <span>{rd.next_action}</span>
                            <ArrowRight className="h-3.5 w-3.5 shrink-0" />
                          </span>
                          {isCurrent && (
                            <button
                              type="button"
                              title={`删除题目 ${r.run_id}`}
                              disabled={deleteSingleMut.isPending}
                              onClick={(e) => {
                                e.stopPropagation();
                                if (
                                  window.confirm(
                                    `确定删除题目「${r.run_id}」吗？\n将同时删除本地工作目录（含全部轮次）和数据库记录（不可撤销）。`
                                  )
                                ) {
                                  deleteSingleMut.mutate({ runId: r.run_id, force: false });
                                }
                              }}
                              className="shrink-0 rounded-md p-1 text-slate-400 transition hover:bg-rose-50 hover:text-rose-600"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* Subdomain Coverage Overview */}
      {dashboard?.domains && dashboard.domains.length > 0 && (
        <div className="rounded-xl border border-slate-200 bg-white p-4">
          <div className="mb-3 flex items-center justify-between">
            <h2 className="text-sm font-semibold text-slate-800">子领域覆盖统计（自动标注暂停项）</h2>
            <span className="text-xs text-slate-400">总计 {dashboard.domains.length} 个子领域</span>
          </div>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-5">
            {dashboard.domains.map((d) => (
              <div
                key={`${d.domain}-${d.subdomain}`}
                className={`rounded-lg border px-3 py-2 text-xs ${
                  d.is_paused ? "border-amber-200 bg-amber-50/50 text-slate-500" : "border-slate-200 bg-slate-50/60"
                }`}
              >
                <div className="flex items-center justify-between gap-1">
                  <span className="font-medium text-slate-800 truncate">{d.subdomain}</span>
                  {d.is_paused ? (
                    <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-semibold text-amber-800">暂停</span>
                  ) : (
                    <span className="font-mono font-semibold text-indigo-700">{d.run_count}</span>
                  )}
                </div>
                <div className="mt-0.5 text-[11px] text-slate-500">{d.domain}</div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
};
