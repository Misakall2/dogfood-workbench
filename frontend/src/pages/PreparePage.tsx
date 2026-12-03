import React, { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  FolderPlus,
  Globe,
  Lock,
  Minus,
  Pin,
  Plus,
  RefreshCw,
  Scale,
  Search,
  Sparkles,
  Unlock,
  Upload,
} from "lucide-react";
import { api, type DifficultyLevel, type SubdomainScopeItem } from "../api/client";
import { MiniPill } from "../components/Badges";

interface Props {
  onCreated: (runId: string) => void;
  onGoDashboard?: () => void;
}

export const PreparePage: React.FC<Props> = ({ onCreated, onGoDashboard }) => {
  const qc = useQueryClient();
  const [editingScope, setEditingScope] = useState(true);
  const [activeDomainTab, setActiveDomainTab] = useState<string>("");
  const [scopeSearch, setScopeSearch] = useState("");
  const [draftPinned, setDraftPinned] = useState<string[]>([]);
  const [quotas, setQuotas] = useState<Record<string, number>>({});
  const [targetTotal, setTargetTotal] = useState<number>(10);
  const [batchDifficulty, setBatchDifficulty] = useState<DifficultyLevel>("hard");
  const [batchConcurrency, setBatchConcurrency] = useState<number>(3);
  const [autopilot, setAutopilot] = useState<boolean>(true);
  const [batchInstructions, setBatchInstructions] = useState("");
  const [feedback, setFeedback] = useState<{ type: "ok" | "err"; text: string } | null>(null);

  const { data: settingsData } = useQuery({
    queryKey: ["settings"],
    queryFn: api.getSettings,
  });

  useEffect(() => {
    if (!settingsData) return;
    if (settingsData.config.ai.difficulty_level) {
      setBatchDifficulty(settingsData.config.ai.difficulty_level);
    }
    if (settingsData.config.ai.batch_concurrency) {
      setBatchConcurrency(settingsData.config.ai.batch_concurrency);
    }
  }, [settingsData]);

  const { data: scopeData, isLoading } = useQuery({
    queryKey: ["catalog-scope"],
    queryFn: api.getCatalogScope,
  });

  const allSubdomains = scopeData?.subdomains ?? [];
  const savedPinned = scopeData?.pinned_keys ?? [];

  useEffect(() => {
    if (!scopeData) return;
    setDraftPinned(scopeData.pinned_keys);
    if (scopeData.pinned_keys.length > 0) {
      setEditingScope(false);
    }
    const domainsList = Array.from(new Set(scopeData.subdomains.map((s) => s.domain)));
    if (!activeDomainTab && domainsList.length > 0) {
      setActiveDomainTab(domainsList[0]);
    }
  }, [scopeData]);

  // Keep quotas synced for saved pinned keys
  useEffect(() => {
    setQuotas((prev) => {
      const next: Record<string, number> = {};
      for (const k of savedPinned) {
        next[k] = prev[k] ?? 0;
      }
      return next;
    });
  }, [savedPinned.join("|")]);

  const byKey = new Map<string, SubdomainScopeItem>(allSubdomains.map((s) => [s.key, s]));
  const allDomainNames = Array.from(new Set(allSubdomains.map((s) => s.domain)));

  const visibleScopeItems = allSubdomains.filter((s) => {
    if (scopeSearch.trim()) {
      const q = scopeSearch.toLowerCase();
      return s.domain.toLowerCase().includes(q) || s.subdomain.toLowerCase().includes(q);
    }
    return !activeDomainTab || s.domain === activeDomainTab;
  });

  const pinnedItems = savedPinned
    .map((k) => byKey.get(k))
    .filter((x): x is SubdomainScopeItem => Boolean(x));

  const totalPlanned = pinnedItems.reduce((acc, it) => acc + (quotas[it.key] || 0), 0);
  const projectedCounts = pinnedItems.map((it) => it.run_count + (quotas[it.key] || 0));
  const minProj = projectedCounts.length ? Math.min(...projectedCounts) : 0;
  const maxProj = projectedCounts.length ? Math.max(...projectedCounts) : 0;

  const toggleDraftKey = (item: SubdomainScopeItem) => {
    if (item.is_paused) return;
    setDraftPinned((prev) =>
      prev.includes(item.key) ? prev.filter((k) => k !== item.key) : [...prev, item.key]
    );
  };

  const selectDefault17 = () => {
    const keys = allSubdomains.filter((s) => s.is_default_scope && !s.is_paused).map((s) => s.key);
    setDraftPinned(keys);
  };

  const selectCurrentDomainAll = () => {
    const addKeys = visibleScopeItems
      .filter((s) => !s.is_paused && s.claim_count > 0)
      .map((s) => s.key);
    setDraftPinned((prev) => Array.from(new Set([...prev, ...addKeys])));
  };

  const clearCurrentDomain = () => {
    const rmSet = new Set(visibleScopeItems.map((s) => s.key));
    setDraftPinned((prev) => prev.filter((k) => !rmSet.has(k)));
  };

  const saveScopeMut = useMutation({
    mutationFn: () => api.updateCatalogScope(draftPinned),
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ["catalog-scope"] });
      setEditingScope(false);
      setFeedback({
        type: "ok",
        text: `已永久固定你的 ${res.pinned_keys.length} 个「领域 - 子领域」范围！现在可以按子领域均匀分配并批量出题。`,
      });
    },
    onError: (err: Error) => setFeedback({ type: "err", text: err.message }),
  });

  const balanceMut = useMutation({
    mutationFn: (total: number) => api.computeBalancedQuotas(total, savedPinned),
    onSuccess: (res) => {
      setQuotas(res.quotas);
      setFeedback({
        type: "ok",
        text: `已将 ${res.total_count} 题按「已有题数优先补齐」均匀分配到 ${res.plan.length} 个固定子领域，你仍可逐行自由微调。`,
      });
    },
    onError: (err: Error) => setFeedback({ type: "err", text: err.message }),
  });

  const batchCreateMut = useMutation({
    mutationFn: (opts: {
      auto_source: boolean;
      auto_generate: boolean;
      auto_fix_warnings?: boolean;
      auto_approve_and_export?: boolean;
    }) =>
      api.batchCreateByQuota({
        quotas,
        auto_source: opts.auto_source,
        auto_generate: opts.auto_generate,
        auto_fix_warnings: opts.auto_fix_warnings ?? autopilot,
        auto_approve_and_export: opts.auto_approve_and_export ?? (opts.auto_generate && autopilot),
        difficulty_level: batchDifficulty,
        custom_instructions: batchInstructions.trim() || undefined,
        concurrency: batchConcurrency,
      }),
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ["runs"] });
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      qc.invalidateQueries({ queryKey: ["catalog-scope"] });
      // Reset planned quotas to 0 after launch
      setQuotas(Object.fromEntries(savedPinned.map((k) => [k, 0])));
      if (res.run_ids.length === 1) {
        onCreated(res.run_ids[0]);
      } else if (onGoDashboard) {
        onGoDashboard();
      } else {
        setFeedback({
          type: "ok",
          text: `已按子领域配额批量创建 ${res.run_ids.length} 个任务目录${res.pipeline_started ? "，后台正在联网拉取真实素材并批量 AI 出题" : ""}。`,
        });
      }
    },
    onError: (err: Error) => setFeedback({ type: "err", text: err.message }),
  });

  const syncOnlineMut = useMutation({
    mutationFn: () => api.syncOnlineClaims(),
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ["catalog-scope"] });
      setFeedback({ type: "ok", text: `已从飞书在线认领表同步 ${res.claims_synced} 条记录。` });
    },
    onError: (err: Error) => setFeedback({ type: "err", text: err.message }),
  });

  const uploadSnapMut = useMutation({
    mutationFn: (file: File) => api.uploadClaimSnapshot(file),
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ["catalog-scope"] });
      setFeedback({ type: "ok", text: `已导入本地认领表 ${res.filename}（共 ${res.claims_loaded} 条记录）。` });
    },
    onError: (err: Error) => setFeedback({ type: "err", text: err.message }),
  });

  const setQuotaValue = (key: string, val: number) => {
    const clamped = Math.max(0, Math.min(50, Number.isFinite(val) ? Math.floor(val) : 0));
    setQuotas((prev) => ({ ...prev, [key]: clamped }));
  };

  const setUniformAll = (each: number) => {
    const next: Record<string, number> = {};
    for (const it of pinnedItems) {
      next[it.key] = it.claim_count > 0 ? each : 0;
    }
    setQuotas(next);
  };

  if (isLoading) return <div className="py-12 text-center text-slate-500">加载认领表领域范围中...</div>;

  return (
    <div className="space-y-5">
      {feedback && (
        <div
          className={`rounded-xl border px-4 py-3 text-sm ${
            feedback.type === "ok"
              ? "border-emerald-200 bg-emerald-50 text-emerald-800"
              : "border-rose-200 bg-rose-50 text-rose-800"
          }`}
        >
          {feedback.text}
        </div>
      )}

      {/* Top Data Source Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white p-4">
        <div>
          <h1 className="text-base font-bold text-slate-900">选题范围固定与按子领域均匀批量出题</h1>
          <p className="mt-0.5 text-xs text-slate-500">
            当前数据表共 <strong className="font-mono text-slate-800">{allDomainNames.length}</strong> 个领域 /{" "}
            <strong className="font-mono text-slate-800">{allSubdomains.length}</strong> 个「领域 - 子领域」；你已固定{" "}
            <strong className="font-mono text-indigo-700">{savedPinned.length}</strong> 个目标子领域。
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={syncOnlineMut.isPending}
            onClick={() => syncOnlineMut.mutate()}
            className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <RefreshCw className="h-3.5 w-3.5" /> 同步在线表
          </button>
          <label className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-indigo-200 bg-indigo-50 px-3 py-1.5 text-xs font-medium text-indigo-700 hover:bg-indigo-100">
            <Upload className="h-3.5 w-3.5" /> 导入认领表 CSV/JSON
            <input
              type="file"
              accept=".csv,.json"
              className="hidden"
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) uploadSnapMut.mutate(f);
                e.target.value = "";
              }}
            />
          </label>
        </div>
      </div>

      {/* STEP 1: Pin My Domain - Subdomain Scope */}
      <div className="rounded-xl border border-slate-200 bg-white p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Pin className="h-4 w-4 text-indigo-600" />
            <h2 className="text-sm font-bold text-slate-900">
              第 1 步：从数据表中筛选并固定你的「领域 - 子领域」范围
            </h2>
            {!editingScope && savedPinned.length > 0 && (
              <MiniPill value={`已固定 ${savedPinned.length} 个子领域`} tone="green" />
            )}
          </div>
          {!editingScope && (
            <button
              type="button"
              onClick={() => {
                setDraftPinned(savedPinned);
                setEditingScope(true);
              }}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
            >
              <Unlock className="h-3.5 w-3.5" /> 修改固定范围
            </button>
          )}
        </div>

        {!editingScope ? (
          <div className="flex flex-wrap gap-1.5">
            {pinnedItems.map((it) => (
              <span
                key={it.key}
                className="inline-flex items-center gap-1 rounded-full border border-indigo-200 bg-indigo-50/70 px-2.5 py-1 text-xs text-indigo-900"
              >
                <span className="font-semibold">{it.domain}</span>
                <span className="text-indigo-400">-</span>
                <span>{it.subdomain}</span>
                <span className="ml-1 font-mono text-[10px] text-indigo-600">({it.claim_count}题)</span>
              </span>
            ))}
          </div>
        ) : (
          <div className="space-y-3">
            {/* Domain selector pills + search */}
            <div className="flex flex-wrap items-center gap-1.5">
              {allDomainNames.map((dName) => {
                const countInDomain = allSubdomains.filter((s) => s.domain === dName).length;
                const pickedInDomain = draftPinned.filter((k) => k.startsWith(`${dName}::`)).length;
                const active = !scopeSearch.trim() && activeDomainTab === dName;
                return (
                  <button
                    key={dName}
                    type="button"
                    onClick={() => {
                      setScopeSearch("");
                      setActiveDomainTab(dName);
                    }}
                    className={`rounded-lg border px-2.5 py-1.5 text-xs font-medium transition ${
                      active
                        ? "border-indigo-500 bg-indigo-600 text-white"
                        : pickedInDomain > 0
                          ? "border-indigo-200 bg-indigo-50 text-indigo-800"
                          : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
                    }`}
                  >
                    {dName} ({pickedInDomain}/{countInDomain})
                  </button>
                );
              })}
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="relative flex-1 min-w-[200px]">
                <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-slate-400" />
                <input
                  type="text"
                  value={scopeSearch}
                  onChange={(e) => setScopeSearch(e.target.value)}
                  placeholder="跨全部领域搜索子领域名称..."
                  className="w-full rounded-lg border border-slate-200 py-1.5 pl-8 pr-3 text-xs"
                />
              </div>
              <div className="flex flex-wrap items-center gap-1.5 text-xs">
                <button
                  type="button"
                  onClick={selectDefault17}
                  className="rounded-lg border border-indigo-200 bg-indigo-50 px-2.5 py-1.5 font-medium text-indigo-700 hover:bg-indigo-100"
                >
                  一键勾选默认 17 个规则子领域
                </button>
                <button
                  type="button"
                  onClick={selectCurrentDomainAll}
                  className="rounded-lg border border-slate-200 px-2.5 py-1.5 text-slate-700 hover:bg-slate-50"
                >
                  全选当前有题子领域
                </button>
                <button
                  type="button"
                  onClick={clearCurrentDomain}
                  className="rounded-lg border border-slate-200 px-2.5 py-1.5 text-slate-600 hover:bg-slate-50"
                >
                  取消当前
                </button>
                <button
                  type="button"
                  onClick={() => setDraftPinned([])}
                  className="rounded-lg border border-rose-200 px-2.5 py-1.5 text-rose-600 hover:bg-rose-50"
                >
                  清空全部
                </button>
              </div>
            </div>

            {/* Subdomain checkboxes grid */}
            <div className="max-h-72 overflow-auto rounded-lg border border-slate-200 bg-slate-50/40 p-3">
              <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
                {visibleScopeItems.map((item) => {
                  const checked = draftPinned.includes(item.key);
                  return (
                    <label
                      key={item.key}
                      className={`flex cursor-pointer items-center justify-between gap-2 rounded-lg border px-3 py-2 text-xs transition ${
                        item.is_paused
                          ? "cursor-not-allowed border-amber-200 bg-amber-50/50 text-slate-400"
                          : checked
                            ? "border-indigo-500 bg-indigo-50 text-indigo-900"
                            : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
                      }`}
                    >
                      <div className="flex min-w-0 items-center gap-2">
                        <input
                          type="checkbox"
                          disabled={item.is_paused}
                          checked={checked}
                          onChange={() => toggleDraftKey(item)}
                        />
                        <div className="min-w-0">
                          <div className="truncate font-semibold">{item.subdomain}</div>
                          <div className="truncate text-[10px] text-slate-500">{item.domain}</div>
                        </div>
                      </div>
                      <div className="flex shrink-0 items-center gap-1 font-mono text-[10px]">
                        {item.is_paused ? (
                          <span className="rounded bg-amber-100 px-1.5 py-0.5 text-amber-800">暂停</span>
                        ) : (
                          <>
                            <span className="rounded bg-slate-100 px-1.5 py-0.5 text-slate-600" title="认领表参考题数">
                              表:{item.claim_count}
                            </span>
                            <span className="rounded bg-indigo-100/70 px-1.5 py-0.5 text-indigo-700" title="已有任务数">
                              已:{item.run_count}
                            </span>
                          </>
                        )}
                      </div>
                    </label>
                  );
                })}
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
              <div className="text-xs text-slate-600">
                当前待固定：<strong className="font-mono text-indigo-700">{draftPinned.length}</strong> 个「领域 - 子领域」
              </div>
              <div className="flex items-center gap-2">
                {savedPinned.length > 0 && (
                  <button
                    type="button"
                    onClick={() => {
                      setDraftPinned(savedPinned);
                      setEditingScope(false);
                    }}
                    className="rounded-lg border border-slate-200 px-3 py-2 text-xs font-medium text-slate-600"
                  >
                    取消修改
                  </button>
                )}
                <button
                  type="button"
                  disabled={draftPinned.length === 0 || saveScopeMut.isPending}
                  onClick={() => saveScopeMut.mutate()}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
                >
                  <Lock className="h-3.5 w-3.5" /> 保存并固定我的子领域范围（{draftPinned.length} 个）
                </button>
              </div>
            </div>
          </div>
        )}
      </div>

      {/* STEP 2: Balanced Per-Subdomain Quota Planner & Batch Launch */}
      <div className="rounded-xl border border-indigo-200 bg-white p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-sm font-bold text-slate-900">
              第 2 步：按「领域 - 子领域」均匀分配 & 自由调节出题数
            </h2>
            <p className="mt-0.5 text-xs text-slate-500">
              点击「一键均匀分配」会优先补齐已有题数最少的子领域，分配完后也可对每个子领域单独 +/- 调节。
            </p>
          </div>

          {pinnedItems.length > 0 && (
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <div className="flex items-center gap-1.5 rounded-lg border border-indigo-200 bg-indigo-50/60 px-2.5 py-1.5">
                <span className="font-medium text-indigo-900">本批总出题数</span>
                <input
                  type="number"
                  min={1}
                  max={200}
                  value={targetTotal}
                  onChange={(e) => setTargetTotal(Math.max(1, Number(e.target.value) || 1))}
                  className="w-16 rounded border border-indigo-200 bg-white px-2 py-0.5 text-center font-mono font-bold text-slate-900"
                />
                <button
                  type="button"
                  disabled={balanceMut.isPending}
                  onClick={() => balanceMut.mutate(targetTotal)}
                  className="inline-flex items-center gap-1 rounded-md bg-indigo-600 px-2.5 py-1 font-semibold text-white hover:bg-indigo-700"
                >
                  <Scale className="h-3.5 w-3.5" /> 一键均匀分配
                </button>
              </div>
              <button
                type="button"
                onClick={() => setUniformAll(1)}
                className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 font-medium text-slate-700 hover:bg-slate-50"
              >
                每个子领域各 1 题
              </button>
              <button
                type="button"
                onClick={() => setUniformAll(0)}
                className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-slate-500 hover:bg-slate-50"
              >
                全部清零
              </button>
            </div>
          )}
        </div>

        {pinnedItems.length === 0 ? (
          <div className="rounded-lg border border-dashed border-slate-200 py-10 text-center text-xs text-slate-400">
            请先在第 1 步勾选你负责的「领域 - 子领域」并点击「保存并固定我的子领域范围」。
          </div>
        ) : (
          <>
            <div className="overflow-x-auto rounded-lg border border-slate-200">
              <table className="min-w-full divide-y divide-slate-200 text-xs">
                <thead className="bg-slate-50 text-left text-slate-500">
                  <tr className="whitespace-nowrap">
                    <th className="px-3 py-2.5">领域</th>
                    <th className="px-3 py-2.5">子领域（独立计数粒度）</th>
                    <th className="px-3 py-2.5 text-right">认领参考题数</th>
                    <th className="px-3 py-2.5 text-right">已有题数（多轮=1题）</th>
                    <th className="px-3 py-2.5 text-center">本次计划出题数（可单独调节）</th>
                    <th className="px-3 py-2.5 text-right">完成后预计总题数</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {pinnedItems.map((it) => {
                    const qty = quotas[it.key] || 0;
                    const noClaims = it.claim_count === 0;
                    return (
                      <tr key={it.key} className={noClaims ? "bg-rose-50/40" : qty > 0 ? "bg-indigo-50/30" : ""}>
                        <td className="px-3 py-2.5 font-medium text-slate-700 whitespace-nowrap">{it.domain}</td>
                        <td className="px-3 py-2.5 font-semibold text-slate-900">
                          {it.subdomain}
                          {noClaims && (
                            <span className="ml-2 rounded bg-rose-100 px-1.5 py-0.5 text-[10px] font-medium text-rose-700">
                              认领表无题
                            </span>
                          )}
                        </td>
                        <td className="px-3 py-2.5 text-right font-mono text-slate-600">{it.claim_count}</td>
                        <td className="px-3 py-2.5 text-right font-mono text-slate-700">{it.run_count}</td>
                        <td className="px-3 py-2.5">
                          <div className="flex items-center justify-center gap-1.5">
                            <button
                              type="button"
                              disabled={noClaims || qty <= 0}
                              onClick={() => setQuotaValue(it.key, qty - 1)}
                              className="flex h-7 w-7 items-center justify-center rounded-md border border-slate-200 bg-white text-slate-700 hover:bg-slate-100 disabled:opacity-40"
                            >
                              <Minus className="h-3.5 w-3.5" />
                            </button>
                            <input
                              type="number"
                              min={0}
                              max={50}
                              disabled={noClaims}
                              value={qty}
                              onChange={(e) => setQuotaValue(it.key, Number(e.target.value))}
                              className="h-7 w-14 rounded-md border border-slate-200 bg-white text-center font-mono font-bold text-indigo-700 disabled:bg-slate-100"
                            />
                            <button
                              type="button"
                              disabled={noClaims}
                              onClick={() => setQuotaValue(it.key, qty + 1)}
                              className="flex h-7 w-7 items-center justify-center rounded-md border border-slate-200 bg-white text-slate-700 hover:bg-slate-100 disabled:opacity-40"
                            >
                              <Plus className="h-3.5 w-3.5" />
                            </button>
                          </div>
                        </td>
                        <td className="px-3 py-2.5 text-right font-mono font-semibold text-emerald-700">
                          {it.run_count + qty}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            {/* Batch Difficulty & Custom Guidance */}
            <div className="flex flex-wrap items-center gap-2.5 rounded-xl border border-amber-200 bg-amber-50/40 px-4 py-3 text-xs">
              <span className="font-semibold text-amber-950 whitespace-nowrap">本批出题难度：</span>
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
                    onClick={() => setBatchDifficulty(opt.v)}
                    className={`rounded-md px-2.5 py-1 font-semibold transition ${
                      batchDifficulty === opt.v
                        ? "bg-indigo-600 text-white"
                        : "text-slate-600 hover:bg-slate-100"
                    }`}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
              <div className="flex items-center gap-1.5">
                <span className="font-semibold text-amber-950 whitespace-nowrap">并发数：</span>
                <select
                  value={batchConcurrency}
                  onChange={(e) => setBatchConcurrency(Number(e.target.value))}
                  className="rounded-lg border border-amber-200 bg-white px-2.5 py-1 font-mono font-semibold text-indigo-700"
                >
                  <option value={1}>1（串行）</option>
                  <option value={2}>2 并发</option>
                  <option value={3}>3 并发</option>
                  <option value={4}>4 并发</option>
                  <option value={6}>6 并发</option>
                  <option value={8}>8 并发</option>
                  <option value={10}>10 并发</option>
                </select>
              </div>
              <input
                type="text"
                value={batchInstructions}
                onChange={(e) => setBatchInstructions(e.target.value)}
                placeholder="可选：本批统一补充要求（如：需含基线性能对比与极端边界测试）"
                className="flex-1 min-w-[200px] rounded-lg border border-amber-200 bg-white px-3 py-1.5"
              />
              <label className="flex w-full items-center gap-2 pt-1 text-xs font-medium text-emerald-900">
                <input
                  type="checkbox"
                  checked={autopilot}
                  onChange={(e) => setAutopilot(e.target.checked)}
                />
                全自动闭环（推荐）：有警告自动定向修复 1 次；<strong>仅 0 错误且 0 警告</strong>时自动确认并直接导出豆包执行包（有残留警告的题目停在草稿等您人工把关）
              </label>
            </div>

            {/* Summary & Batch Launch Buttons */}
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl bg-slate-50 p-4">
              <div className="text-xs text-slate-700 space-y-0.5">
                <div>
                  本批共计划出题：<strong className="font-mono text-base text-indigo-700">{totalPlanned}</strong> 题
                  （覆盖 {pinnedItems.filter((it) => (quotas[it.key] || 0) > 0).length} / {pinnedItems.length} 个固定子领域）
                </div>
                <div className="text-slate-500">
                  完成后各固定子领域题量分布范围：<span className="font-mono font-semibold text-slate-800">{minProj} ~ {maxProj}</span> 题
                  {maxProj - minProj <= 1 && totalPlanned > 0 && (
                    <span className="ml-1.5 text-emerald-700 font-semibold">（分布高度均匀）</span>
                  )}
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  disabled={totalPlanned === 0 || batchCreateMut.isPending}
                  onClick={() => batchCreateMut.mutate({ auto_source: false, auto_generate: false })}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50"
                >
                  <FolderPlus className="h-3.5 w-3.5" /> 仅建草稿目录
                </button>
                <button
                  type="button"
                  disabled={totalPlanned === 0 || batchCreateMut.isPending}
                  onClick={() => batchCreateMut.mutate({ auto_source: true, auto_generate: false })}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-teal-300 bg-teal-50 px-3 py-2 text-xs font-semibold text-teal-800 hover:bg-teal-100 disabled:opacity-50"
                >
                  <Globe className="h-3.5 w-3.5" /> 建目录 + AI 联网找素材
                </button>
                <button
                  type="button"
                  disabled={totalPlanned === 0 || batchCreateMut.isPending}
                  onClick={() =>
                    batchCreateMut.mutate({
                      auto_source: true,
                      auto_generate: true,
                      auto_fix_warnings: autopilot,
                      auto_approve_and_export: autopilot,
                    })
                  }
                  className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
                >
                  <Sparkles className="h-4 w-4" />
                  {batchCreateMut.isPending
                    ? "正在按配额批量创建..."
                    : autopilot
                      ? `一键全自动出题 (${totalPlanned} 题) → 0 警告直出豆包包`
                      : `按配额批量创建 (${totalPlanned} 题) + 联网取材并出题`}
                </button>
              </div>
            </div>
          </>
        )}
      </div>
    </div>
  );
};
