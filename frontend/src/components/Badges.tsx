import React from "react";

const STAGE_META: Record<string, { label: string; cls: string }> = {
  draft: { label: "草稿 / 出题中", cls: "bg-slate-100 text-slate-700 border-slate-200" },
  ready_for_doubao: { label: "待导出豆包", cls: "bg-sky-50 text-sky-700 border-sky-200" },
  awaiting_user_execution: { label: "等待人工豆包执行", cls: "bg-amber-50 text-amber-800 border-amber-200" },
  ready_for_review: { label: "待复核", cls: "bg-indigo-50 text-indigo-700 border-indigo-200" },
  pending_verification: { label: "待补证核实", cls: "bg-orange-50 text-orange-800 border-orange-200" },
  reviewed: { label: "已复核待上传", cls: "bg-violet-50 text-violet-700 border-violet-200" },
  feishu_uploaded: { label: "飞书已上传", cls: "bg-teal-50 text-teal-700 border-teal-200" },
  retry_required: { label: "需重试下一轮", cls: "bg-rose-50 text-rose-700 border-rose-200" },
  next_round: { label: "下一轮修订中", cls: "bg-fuchsia-50 text-fuchsia-700 border-fuchsia-200" },
  finished: { label: "已完成", cls: "bg-emerald-50 text-emerald-700 border-emerald-200" },
};

const CHECK_META: Record<string, { label: string; cls: string }> = {
  pass: { label: "PASS", cls: "bg-emerald-50 text-emerald-700 border-emerald-200" },
  failed: { label: "FAILED", cls: "bg-rose-50 text-rose-700 border-rose-200" },
  pending: { label: "PENDING", cls: "bg-amber-50 text-amber-800 border-amber-200" },
  not_run: { label: "未运行", cls: "bg-slate-100 text-slate-500 border-slate-200" },
};

export const StageBadge: React.FC<{ stage: string }> = ({ stage }) => {
  const m = STAGE_META[stage] ?? { label: stage, cls: "bg-slate-100 text-slate-700 border-slate-200" };
  return (
    <span className={`inline-flex items-center whitespace-nowrap rounded-full border px-2.5 py-0.5 text-xs font-medium ${m.cls}`}>
      {m.label}
    </span>
  );
};

export const CheckBadge: React.FC<{ status?: string | null }> = ({ status }) => {
  const key = status || "not_run";
  const m = CHECK_META[key] ?? { label: key, cls: "bg-slate-100 text-slate-600 border-slate-200" };
  return (
    <span className={`inline-flex items-center whitespace-nowrap rounded border px-2 py-0.5 text-xs font-semibold ${m.cls}`}>
      {m.label}
    </span>
  );
};

export const MiniPill: React.FC<{ value: string; tone?: "slate" | "blue" | "green" | "amber" | "red" }> = ({
  value,
  tone = "slate",
}) => {
  const styles = {
    slate: "bg-slate-100 text-slate-700",
    blue: "bg-blue-50 text-blue-700",
    green: "bg-emerald-50 text-emerald-700",
    amber: "bg-amber-50 text-amber-800",
    red: "bg-rose-50 text-rose-700",
  };
  return <span className={`inline-block whitespace-nowrap rounded px-2 py-0.5 text-xs font-medium ${styles[tone]}`}>{value}</span>;
};
