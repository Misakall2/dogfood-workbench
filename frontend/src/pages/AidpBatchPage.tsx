import React, { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Download, Package, Send } from "lucide-react";
import { api } from "../api/client";
import { CheckBadge, MiniPill } from "../components/Badges";

interface Props {
  onSelectRun: (runId: string) => void;
}

export const AidpBatchPage: React.FC<Props> = ({ onSelectRun }) => {
  const qc = useQueryClient();
  const [onlyUnsubmitted, setOnlyUnsubmitted] = useState(true);
  const [taskIdMap, setTaskIdMap] = useState<Record<string, string>>({});
  const [receiptJson, setReceiptJson] = useState("");
  const [notice, setNotice] = useState<{ type: "ok" | "err"; text: string } | null>(null);

  const exportMut = useMutation({
    mutationFn: () => api.batchExportAidp(onlyUnsubmitted),
    onSuccess: (res) => {
      setNotice({ type: "ok", text: `已扫描并导出 ${res.total_items} 条待上传 AIDP 清单。` });
    },
    onError: (err: Error) => setNotice({ type: "err", text: err.message }),
  });

  const reconcileMut = useMutation({
    mutationFn: (receipts: Array<{ run_id: string; round: number; task_id: string }>) =>
      api.batchReconcileAidp(receipts),
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ["runs"] });
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      setNotice({
        type: res.failed === 0 ? "ok" : "err",
        text: `批量回写完成：成功 ${res.succeeded} 条，失败 ${res.failed} 条。`,
      });
    },
    onError: (err: Error) => setNotice({ type: "err", text: err.message }),
  });

  const items = exportMut.data?.batch.items ?? [];

  const submitInlineTable = () => {
    const receipts = items
      .map((it) => ({
        run_id: it.run_id,
        round: it.round,
        task_id: (taskIdMap[`${it.run_id}#${it.round}`] || "").trim(),
      }))
      .filter((r) => r.task_id.length > 0);
    if (receipts.length === 0) {
      setNotice({ type: "err", text: "请先在表格中至少填写一条平台题目 ID。" });
      return;
    }
    reconcileMut.mutate(receipts);
  };

  const submitJsonReceipts = () => {
    try {
      const parsed = JSON.parse(receiptJson);
      if (!Array.isArray(parsed)) throw new Error("回执必须是 JSON 数组");
      reconcileMut.mutate(parsed);
    } catch (err) {
      setNotice({ type: "err", text: `回执 JSON 解析失败：${String(err)}` });
    }
  };

  return (
    <div className="space-y-5">
      {notice && (
        <div
          className={`rounded-xl border px-4 py-3 text-sm ${
            notice.type === "ok"
              ? "border-emerald-200 bg-emerald-50 text-emerald-800"
              : "border-rose-200 bg-rose-50 text-rose-800"
          }`}
        >
          {notice.text}
        </div>
      )}

      {/* Batch Export Header Card */}
      <div className="rounded-xl border border-slate-200 bg-white p-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-base font-bold text-slate-900">AIDP 批量上传清单与对账中心</h1>
            <p className="mt-0.5 text-xs text-slate-500">
              扫描整个工作区待提交轮次，导出给独立 <code className="rounded bg-slate-100 px-1">dogfooding-aidp-upload</code> Skill 执行，再批量回写平台题目 ID。
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <label className="inline-flex items-center gap-1.5 text-xs text-slate-600">
              <input
                type="checkbox"
                checked={onlyUnsubmitted}
                onChange={(e) => setOnlyUnsubmitted(e.target.checked)}
              />
              仅未提交轮次
            </label>
            <button
              type="button"
              disabled={exportMut.isPending}
              onClick={() => exportMut.mutate()}
              className="inline-flex items-center gap-1.5 rounded-lg bg-teal-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-teal-700 disabled:opacity-50"
            >
              <Package className="h-3.5 w-3.5" /> 扫描并导出批量清单
            </button>
            <a
              href="/api/v1/aidp/batch-manifest/download"
              download="aidp-batch-manifest.json"
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              <Download className="h-3.5 w-3.5" /> 下载批量清单
            </a>
            <a
              href="/api/v1/aidp/skill-package"
              download="dogfooding-aidp-upload-skill.zip"
              className="inline-flex items-center gap-1.5 rounded-lg border border-indigo-200 bg-indigo-50 px-3 py-2 text-xs font-medium text-indigo-700 hover:bg-indigo-100"
            >
              <Download className="h-3.5 w-3.5" /> 下载独立 AIDP Skill 包
            </a>
          </div>
        </div>
      </div>

      {/* Exported Items Table with Inline Task ID Reconcile */}
      <div className="rounded-xl border border-slate-200 bg-white p-5">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-semibold text-slate-900">待提交轮次明细（{items.length} 条）</h2>
          {items.length > 0 && (
            <button
              type="button"
              disabled={reconcileMut.isPending}
              onClick={submitInlineTable}
              className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
            >
              <Send className="h-3.5 w-3.5" /> 批量回写已填题目 ID
            </button>
          )}
        </div>

        <div className="overflow-x-auto">
          <table className="min-w-full divide-y divide-slate-200 text-xs">
            <thead className="bg-slate-50 text-left text-slate-500">
              <tr className="whitespace-nowrap">
                <th className="px-3 py-2">运行 / 轮次</th>
                <th className="px-3 py-2">领域 / 子领域</th>
                <th className="px-3 py-2">飞书记录 ID</th>
                <th className="px-3 py-2">日志 ID / 原 ID</th>
                <th className="px-3 py-2">结果 / 投票</th>
                <th className="px-3 py-2">回填 AIDP 平台题目 ID</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {items.length === 0 ? (
                <tr>
                  <td colSpan={6} className="px-3 py-8 text-center text-slate-400">
                    点击右上角「扫描并导出批量清单」查看可提交 AIDP 的全部轮次。
                  </td>
                </tr>
              ) : (
                items.map((it) => {
                  const key = `${it.run_id}#${it.round}`;
                  return (
                    <tr key={key}>
                      <td className="px-3 py-2.5">
                        <button
                          type="button"
                          onClick={() => onSelectRun(it.run_id)}
                          className="font-mono font-semibold text-indigo-700 hover:underline"
                        >
                          {it.run_id}
                        </button>
                        <div className="mt-0.5"><MiniPill value={`Round ${it.round}`} tone="blue" /></div>
                      </td>
                      <td className="px-3 py-2.5">
                        <div className="font-medium text-slate-800">{it.domain}</div>
                        <div className="text-slate-500">{it.subdomain}</div>
                      </td>
                      <td className="px-3 py-2.5 font-mono text-slate-700">{it.feishu_record_id || "-"}</td>
                      <td className="px-3 py-2.5 font-mono text-[11px] text-slate-600">
                        <div>日志: {it.log_id}</div>
                        <div>原ID: {it.first_round_log_id || "(首轮留空)"}</div>
                      </td>
                      <td className="px-3 py-2.5">
                        <MiniPill value={`${it.execution_result} / ${it.user_vote || "无"}`} />
                      </td>
                      <td className="px-3 py-2.5">
                        <input
                          type="text"
                          value={taskIdMap[key] || ""}
                          onChange={(e) => setTaskIdMap((prev) => ({ ...prev, [key]: e.target.value }))}
                          placeholder="粘贴平台题目 ID"
                          className="w-48 rounded-lg border border-slate-200 px-2.5 py-1.5 font-mono text-xs"
                        />
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* JSON Batch Receipt Importer */}
      <div className="rounded-xl border border-slate-200 bg-white p-5 space-y-3">
        <h2 className="text-sm font-semibold text-slate-900">或：粘贴独立 AIDP Skill 回执 JSON 批量回写</h2>
        <textarea
          rows={4}
          value={receiptJson}
          onChange={(e) => setReceiptJson(e.target.value)}
          placeholder='[{"run_id": "...", "round": 1, "task_id": "7709..."}]'
          className="w-full rounded-lg border border-slate-200 p-2.5 font-mono text-xs"
        />
        <button
          type="button"
          disabled={!receiptJson.trim() || reconcileMut.isPending}
          onClick={submitJsonReceipts}
          className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-4 py-2 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
        >
          <CheckCircle2 className="h-3.5 w-3.5" /> 执行批量回写与防篡改校验
        </button>

        {reconcileMut.data && (
          <div className="mt-3 space-y-1.5 rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs">
            {reconcileMut.data.results.map((r, i) => (
              <div key={i} className="flex items-center justify-between gap-2">
                <span className="font-mono">
                  {r.run_id} R{r.round} → {r.task_id} {r.error ? `(${r.error})` : `(${r.feishu_status})`}
                </span>
                <CheckBadge status={r.ok ? "pass" : "failed"} />
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
};
