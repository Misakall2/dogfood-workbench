import React, { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Database, KeyRound, RefreshCw, Save, ShieldCheck, Terminal } from "lucide-react";
import { AIProviderName, AIProviderOverride, DifficultyLevel, api } from "../api/client";
import { CheckBadge, MiniPill } from "../components/Badges";

const DIFFICULTY_OPTIONS: Array<{ value: DifficultyLevel; title: string; desc: string }> = [
  { value: "standard", title: "标准（约 30 分钟）", desc: "完整单主线项目任务，5~7 条可验证 Checklist" },
  { value: "hard", title: "高难（45~60 分钟 · 推荐）", desc: "3+ 耦合子任务、真实工具链/基线校验、边界压测，7~10 条定量 Checklist" },
  { value: "expert", title: "专家压测级（60+ 分钟）", desc: "跨文件强约束、多目标权衡、对抗回归测试套件、8~12 条硬红线 Checklist" },
];

const PROVIDER_OPTIONS: Array<{ value: AIProviderName; label: string }> = [
  { value: "codex_cli", label: "codex_cli（本地 Codex CLI：codex exec）" },
  { value: "agy_cli", label: "agy_cli（本地 AGY CLI：agy --print）" },
  { value: "openai", label: "openai（OpenAI 兼容 API：地址 + Key）" },
  { value: "enterprise", label: "enterprise（企业内部兼容 API：地址 + Key）" },
  { value: "manual", label: "manual（离线导出提示词 / 手动导入 JSON）" },
];

export const SettingsPage: React.FC = () => {
  const qc = useQueryClient();
  const { data, isLoading } = useQuery({
    queryKey: ["settings"],
    queryFn: api.getSettings,
  });

  const [aiProvider, setAiProvider] = useState<AIProviderName>("manual");
  const [providerGen, setProviderGen] = useState<AIProviderOverride>("");
  const [providerRev, setProviderRev] = useState<AIProviderOverride>("");
  const [difficultyLevel, setDifficultyLevel] = useState<DifficultyLevel>("hard");
  const [customGenInstr, setCustomGenInstr] = useState("");
  const [batchConcurrency, setBatchConcurrency] = useState(3);
  const [baseUrl, setBaseUrl] = useState("");
  const [modelGen, setModelGen] = useState("gpt-5.6");
  const [modelRev, setModelRev] = useState("gpt-5.6");
  const [temperature, setTemperature] = useState(0.2);
  const [apiKeyInput, setApiKeyInput] = useState("");

  // Local CLI provider settings
  const [codexBin, setCodexBin] = useState("codex");
  const [codexModel, setCodexModel] = useState("");
  const [codexProfile, setCodexProfile] = useState("");
  const [codexSandbox, setCodexSandbox] = useState<"read-only" | "workspace-write" | "danger-full-access">("read-only");
  const [agyBin, setAgyBin] = useState("agy");
  const [agyModel, setAgyModel] = useState("");
  const [agyEffort, setAgyEffort] = useState<"" | "low" | "medium" | "high" | "xhigh" | "max">("");
  const [agySandbox, setAgySandbox] = useState(false);
  const [cliTimeout, setCliTimeout] = useState(300);

  const [feishuEnabled, setFeishuEnabled] = useState(false);
  const [tableType, setTableType] = useState<"bitable" | "sheet">("bitable");
  const [appToken, setAppToken] = useState("");
  const [tableId, setTableId] = useState("");
  const [baseUrlFs, setBaseUrlFs] = useState("");
  const [sheetUrl, setSheetUrl] = useState("");
  const [sheetId, setSheetId] = useState("");
  const [claimSheetUrl, setClaimSheetUrl] = useState("");
  const [claimSheetId, setClaimSheetId] = useState("");
  const [defaultStatus, setDefaultStatus] = useState("待质检");
  const [verifyDl, setVerifyDl] = useState(false);
  const [notice, setNotice] = useState<{ type: "ok" | "err"; text: string } | null>(null);

  useEffect(() => {
    if (!data) return;
    setAiProvider(data.config.ai.provider);
    setProviderGen(data.config.ai.provider_generation ?? "");
    setProviderRev(data.config.ai.provider_review ?? "");
    setDifficultyLevel(data.config.ai.difficulty_level || "hard");
    setCustomGenInstr(data.config.ai.custom_generation_instructions || "");
    setBatchConcurrency(data.config.ai.batch_concurrency || 3);
    setBaseUrl(data.config.ai.base_url);
    setModelGen(data.config.ai.model_generation);
    setModelRev(data.config.ai.model_review);
    setTemperature(data.config.ai.temperature);
    setCodexBin(data.config.ai.codex_bin || "codex");
    setCodexModel(data.config.ai.codex_model || "");
    setCodexProfile(data.config.ai.codex_profile || "");
    setCodexSandbox(data.config.ai.codex_sandbox || "read-only");
    setAgyBin(data.config.ai.agy_bin || "agy");
    setAgyModel(data.config.ai.agy_model || "");
    setAgyEffort(data.config.ai.agy_effort || "");
    setAgySandbox(Boolean(data.config.ai.agy_sandbox));
    setCliTimeout(data.config.ai.cli_timeout_seconds || 300);

    setFeishuEnabled(data.config.feishu.enabled);
    setTableType(data.config.feishu.table_type);
    setAppToken(data.config.feishu.app_token);
    setTableId(data.config.feishu.table_id);
    setBaseUrlFs(data.config.feishu.base_url);
    setSheetUrl(data.config.feishu.sheet_url);
    setSheetId(data.config.feishu.sheet_id);
    setClaimSheetUrl(data.config.feishu.claim_sheet_url);
    setClaimSheetId(data.config.feishu.claim_sheet_id);
    setDefaultStatus(data.config.feishu.default_status);
    setVerifyDl(data.config.feishu.verify_attachment_download);
  }, [data]);

  const effGen: AIProviderName = providerGen || aiProvider;
  const effRev: AIProviderName = providerRev || aiProvider;
  const usesApi = effGen === "openai" || effGen === "enterprise" || effRev === "openai" || effRev === "enterprise";
  const usesCodex = effGen === "codex_cli" || effRev === "codex_cli";
  const usesAgy = effGen === "agy_cli" || effRev === "agy_cli";

  const saveMut = useMutation({
    mutationFn: () =>
      api.updateSettings({
        ai: {
          provider: aiProvider,
          provider_generation: providerGen,
          provider_review: providerRev,
          difficulty_level: difficultyLevel,
          custom_generation_instructions: customGenInstr.trim(),
          batch_concurrency: Math.max(1, Math.min(10, Number(batchConcurrency) || 3)),
          base_url: baseUrl.trim(),
          model_generation: modelGen.trim(),
          model_review: modelRev.trim(),
          temperature,
          codex_bin: codexBin.trim() || "codex",
          codex_model: codexModel.trim(),
          codex_profile: codexProfile.trim(),
          codex_sandbox: codexSandbox,
          agy_bin: agyBin.trim() || "agy",
          agy_model: agyModel.trim(),
          agy_effort: agyEffort,
          agy_sandbox: agySandbox,
          cli_timeout_seconds: Math.max(30, Number(cliTimeout) || 300),
        },
        feishu: {
          enabled: feishuEnabled,
          table_type: tableType,
          app_token: appToken.trim(),
          table_id: tableId.trim(),
          base_url: baseUrlFs.trim(),
          sheet_url: sheetUrl.trim(),
          sheet_id: sheetId.trim(),
          claim_sheet_url: claimSheetUrl.trim(),
          claim_sheet_id: claimSheetId.trim(),
          default_status: defaultStatus.trim() || "待质检",
          verify_attachment_download: verifyDl,
        },
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["settings"] });
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      qc.invalidateQueries({ queryKey: ["feishu-status"] });
      setNotice({ type: "ok", text: "配置已保存到 config.toml 并实时热生效（无需重启服务）。" });
    },
    onError: (err: Error) => setNotice({ type: "err", text: err.message }),
  });

  const secretMut = useMutation({
    mutationFn: () => api.setSecret("ai_api_key", apiKeyInput.trim()),
    onSuccess: () => {
      setApiKeyInput("");
      qc.invalidateQueries({ queryKey: ["settings"] });
      setNotice({ type: "ok", text: "AI API Key 已安全写入系统凭据库（Keyring），不会写入配置文件或状态文件。" });
    },
    onError: (err: Error) => setNotice({ type: "err", text: err.message }),
  });

  const feishuTestMut = useMutation({
    mutationFn: api.getFeishuStatus,
    onSuccess: (res) => {
      if (res.error) {
        setNotice({ type: "err", text: `飞书连通检查异常：${res.error}` });
      } else {
        setNotice({
          type: "ok",
          text: `飞书连通正常（用户态：${res.auth?.user_status}，读取到 ${res.fields.length} 列字段）。`,
        });
      }
    },
    onError: (err: Error) => setNotice({ type: "err", text: err.message }),
  });

  const reindexMut = useMutation({
    mutationFn: () => api.runDoctor(true),
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ["runs"] });
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      qc.invalidateQueries({ queryKey: ["settings"] });
      setNotice({
        type: "ok",
        text: `SQLite 索引重建完成：已恢复 ${res.reindexed?.runs ?? 0} 个运行、${res.reindexed?.reviews ?? 0} 份复核记录。`,
      });
    },
    onError: (err: Error) => setNotice({ type: "err", text: err.message }),
  });

  if (isLoading) return <div className="py-12 text-center text-slate-500">加载工作区设置中...</div>;

  const codexStatus = data?.cli_tools?.codex_cli;
  const agyStatus = data?.cli_tools?.agy_cli;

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

      <div className="grid gap-5 lg:grid-cols-2">
        {/* AI Provider Settings */}
        <div className="min-w-0 space-y-4">
          <div className="rounded-xl border border-slate-200 bg-white p-5 space-y-4 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-sm font-bold text-slate-900">AI 引擎配置（支持兼容 API、本地 Codex CLI、本地 AGY CLI）</h2>
            </div>

            {/* Local CLI Detection Banner */}
            <div className="rounded-lg border border-slate-200 bg-slate-50/80 p-3 space-y-2">
              <div className="flex items-center gap-1.5 font-semibold text-slate-700">
                <Terminal className="h-3.5 w-3.5 text-indigo-600" /> 本机 CLI 自动检测状态
              </div>
              <div className="grid gap-2 sm:grid-cols-2">
                <div className="flex items-center justify-between gap-2 rounded-md border border-slate-200 bg-white px-2.5 py-2">
                  <div className="min-w-0">
                    <div className="font-semibold text-slate-800">Codex CLI</div>
                    <div className="truncate font-mono text-[11px] text-slate-500" title={codexStatus?.resolved_path ?? ""}>
                      {codexStatus?.resolved_path || codexStatus?.bin || "codex"}
                    </div>
                  </div>
                  <MiniPill value={codexStatus?.available ? "已就绪" : "未检测到"} tone={codexStatus?.available ? "green" : "amber"} />
                </div>
                <div className="flex items-center justify-between gap-2 rounded-md border border-slate-200 bg-white px-2.5 py-2">
                  <div className="min-w-0">
                    <div className="font-semibold text-slate-800">AGY CLI</div>
                    <div className="truncate font-mono text-[11px] text-slate-500" title={agyStatus?.resolved_path ?? ""}>
                      {agyStatus?.resolved_path || agyStatus?.bin || "agy"}
                    </div>
                  </div>
                  <MiniPill value={agyStatus?.available ? "已就绪" : "未检测到"} tone={agyStatus?.available ? "green" : "amber"} />
                </div>
              </div>
            </div>

            {/* Primary & Per-stage Provider Routing */}
            <div className="grid gap-3 sm:grid-cols-2">
              <div className="sm:col-span-2">
                <label className="block font-medium text-slate-700">默认 AI 引擎（出题与复核默认使用）</label>
                <select
                  value={aiProvider}
                  onChange={(e) => setAiProvider(e.target.value as AIProviderName)}
                  className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 font-medium text-slate-800"
                >
                  {PROVIDER_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="block font-medium text-slate-700">出题引擎单独指定（可选）</label>
                <select
                  value={providerGen}
                  onChange={(e) => setProviderGen(e.target.value as AIProviderOverride)}
                  className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2"
                >
                  <option value="">跟随默认引擎（{aiProvider}）</option>
                  {PROVIDER_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.value}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="block font-medium text-slate-700">复核引擎单独指定（可选）</label>
                <select
                  value={providerRev}
                  onChange={(e) => setProviderRev(e.target.value as AIProviderOverride)}
                  className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2"
                >
                  <option value="">跟随默认引擎（{aiProvider}）</option>
                  {PROVIDER_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.value}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            {/* Effective Summary */}
            <div className="flex flex-wrap items-center gap-2 text-[11px] text-slate-600">
              <span>当前生效：</span>
              <MiniPill value={`出题: ${effGen}`} tone="blue" />
              <MiniPill value={`复核: ${effRev}`} tone="green" />
              <span className="text-slate-400">（可统一选用一种，也可出题用 Codex / 复核用 AGY 混搭）</span>
            </div>

            {/* Codex CLI Parameters */}
            {usesCodex && (
              <div className="rounded-lg border border-indigo-200 bg-indigo-50/40 p-3.5 space-y-3">
                <div className="font-semibold text-indigo-900">本地 Codex CLI 参数（codex exec 非交互模式）</div>
                <div className="grid gap-3 sm:grid-cols-2">
                  <div>
                    <label className="block font-medium text-slate-700">可执行命令 / 路径（codex_bin）</label>
                    <input
                      type="text"
                      value={codexBin}
                      onChange={(e) => setCodexBin(e.target.value)}
                      placeholder="codex"
                      className="mt-1 w-full rounded-lg border border-slate-200 bg-white px-3 py-2 font-mono"
                    />
                  </div>
                  <div>
                    <label className="block font-medium text-slate-700">Sandbox 权限（codex_sandbox）</label>
                    <select
                      value={codexSandbox}
                      onChange={(e) =>
                        setCodexSandbox(e.target.value as "read-only" | "workspace-write" | "danger-full-access")
                      }
                      className="mt-1 w-full rounded-lg border border-slate-200 bg-white px-3 py-2"
                    >
                      <option value="read-only">read-only（推荐，只读读取素材与产物）</option>
                      <option value="workspace-write">workspace-write（允许工作区写入）</option>
                      <option value="danger-full-access">danger-full-access（完全权限）</option>
                    </select>
                  </div>
                  <div>
                    <label className="block font-medium text-slate-700">指定模型（codex_model，留空用本机默认）</label>
                    <input
                      type="text"
                      value={codexModel}
                      onChange={(e) => setCodexModel(e.target.value)}
                      placeholder="留空则使用本机 Codex 默认模型"
                      className="mt-1 w-full rounded-lg border border-slate-200 bg-white px-3 py-2 font-mono"
                    />
                  </div>
                  <div>
                    <label className="block font-medium text-slate-700">Codex Profile（可选）</label>
                    <input
                      type="text"
                      value={codexProfile}
                      onChange={(e) => setCodexProfile(e.target.value)}
                      placeholder="留空用默认 profile"
                      className="mt-1 w-full rounded-lg border border-slate-200 bg-white px-3 py-2 font-mono"
                    />
                  </div>
                </div>
              </div>
            )}

            {/* AGY CLI Parameters */}
            {usesAgy && (
              <div className="rounded-lg border border-teal-200 bg-teal-50/40 p-3.5 space-y-3">
                <div className="font-semibold text-teal-900">本地 AGY CLI 参数（agy --print 非交互模式）</div>
                <div className="grid gap-3 sm:grid-cols-2">
                  <div>
                    <label className="block font-medium text-slate-700">可执行命令 / 路径（agy_bin）</label>
                    <input
                      type="text"
                      value={agyBin}
                      onChange={(e) => setAgyBin(e.target.value)}
                      placeholder="agy"
                      className="mt-1 w-full rounded-lg border border-slate-200 bg-white px-3 py-2 font-mono"
                    />
                  </div>
                  <div>
                    <label className="block font-medium text-slate-700">指定模型 ID（agy_model，留空用默认）</label>
                    <input
                      type="text"
                      value={agyModel}
                      onChange={(e) => setAgyModel(e.target.value)}
                      placeholder="如 gemini-4-hydrogen-medium（留空用默认）"
                      className="mt-1 w-full rounded-lg border border-slate-200 bg-white px-3 py-2 font-mono"
                    />
                  </div>
                  <div>
                    <label className="block font-medium text-slate-700">推理深度（agy_effort，带后缀模型请留默认）</label>
                    <select
                      value={agyEffort}
                      onChange={(e) =>
                        setAgyEffort(e.target.value as "" | "low" | "medium" | "high" | "xhigh" | "max")
                      }
                      className="mt-1 w-full rounded-lg border border-slate-200 bg-white px-3 py-2"
                    >
                      <option value="">默认（推荐，不额外传 --effort）</option>
                      <option value="low">low</option>
                      <option value="medium">medium</option>
                      <option value="high">high</option>
                      <option value="xhigh">xhigh</option>
                      <option value="max">max</option>
                    </select>
                  </div>
                  <div className="flex items-end pb-2">
                    <label className="inline-flex items-center gap-2 font-medium text-slate-700">
                      <input
                        type="checkbox"
                        checked={agySandbox}
                        onChange={(e) => setAgySandbox(e.target.checked)}
                      />
                      启用 AGY --sandbox 沙箱隔离
                    </label>
                  </div>
                </div>
              </div>
            )}

            {(usesCodex || usesAgy) && (
              <div className="grid gap-3 sm:grid-cols-2">
                <div>
                  <label className="block font-medium text-slate-700">本地 CLI 单次调用超时（秒）</label>
                  <input
                    type="number"
                    min={30}
                    max={1800}
                    step={30}
                    value={cliTimeout}
                    onChange={(e) => setCliTimeout(Number(e.target.value))}
                    className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 font-mono"
                  />
                </div>
                <div className="flex items-end pb-1.5 text-[11px] text-slate-500">
                  无需配置 API Key，直接复用你本机已登录的 Codex / AGY 账号与上下文能力，并强制返回结构化 JSON Schema。
                </div>
              </div>
            )}

            {/* OpenAI / Enterprise Compatible API Parameters */}
            {usesApi && (
              <div className="rounded-lg border border-slate-200 bg-slate-50/60 p-3.5 space-y-3">
                <div className="font-semibold text-slate-800">OpenAI 兼容 API 参数</div>
                <div className="grid gap-3 sm:grid-cols-2">
                  <div className="sm:col-span-2">
                    <label className="block font-medium text-slate-700">Base URL（兼容地址，留空默认 OpenAI 官方）</label>
                    <input
                      type="text"
                      value={baseUrl}
                      onChange={(e) => setBaseUrl(e.target.value)}
                      placeholder="https://api.openai.com/v1"
                      className="mt-1 w-full rounded-lg border border-slate-200 bg-white px-3 py-2 font-mono"
                    />
                  </div>
                  <div>
                    <label className="block font-medium text-slate-700">出题模型（model_generation）</label>
                    <input
                      type="text"
                      value={modelGen}
                      onChange={(e) => setModelGen(e.target.value)}
                      className="mt-1 w-full rounded-lg border border-slate-200 bg-white px-3 py-2 font-mono"
                    />
                  </div>
                  <div>
                    <label className="block font-medium text-slate-700">复核模型（model_review）</label>
                    <input
                      type="text"
                      value={modelRev}
                      onChange={(e) => setModelRev(e.target.value)}
                      className="mt-1 w-full rounded-lg border border-slate-200 bg-white px-3 py-2 font-mono"
                    />
                  </div>
                  <div>
                    <label className="block font-medium text-slate-700">Temperature</label>
                    <input
                      type="number"
                      step="0.1"
                      min="0"
                      max="2"
                      value={temperature}
                      onChange={(e) => setTemperature(Number(e.target.value))}
                      className="mt-1 w-full rounded-lg border border-slate-200 bg-white px-3 py-2"
                    />
                  </div>
                </div>
              </div>
            )}

            {/* Default Question Difficulty & Custom Guidance */}
            <div className="rounded-lg border border-amber-200 bg-amber-50/40 p-3.5 space-y-2.5">
              <div className="font-semibold text-amber-950">默认出题难度与补充指令（全局默认，单题页也可随时覆盖）</div>
              <div className="grid gap-2 sm:grid-cols-3">
                {DIFFICULTY_OPTIONS.map((opt) => {
                  const active = difficultyLevel === opt.value;
                  return (
                    <button
                      key={opt.value}
                      type="button"
                      onClick={() => setDifficultyLevel(opt.value)}
                      className={`rounded-lg border p-2.5 text-left transition ${
                        active
                          ? "border-indigo-500 bg-indigo-50 ring-2 ring-indigo-100"
                          : "border-slate-200 bg-white hover:bg-slate-50"
                      }`}
                    >
                      <div className="font-semibold text-slate-900">{opt.title}</div>
                      <div className="mt-1 text-[11px] leading-snug text-slate-500">{opt.desc}</div>
                    </button>
                  );
                })}
              </div>
              <div className="grid gap-3 sm:grid-cols-3">
                <div>
                  <label className="block font-medium text-slate-700">默认批量并发数（1~10）</label>
                  <select
                    value={batchConcurrency}
                    onChange={(e) => setBatchConcurrency(Number(e.target.value))}
                    className="mt-1 w-full rounded-lg border border-slate-200 bg-white px-3 py-2 font-mono"
                  >
                    <option value={1}>1（纯串行）</option>
                    <option value={2}>2 并发</option>
                    <option value={3}>3 并发（本地 CLI 推荐）</option>
                    <option value={4}>4 并发</option>
                    <option value={6}>6 并发（API 推荐）</option>
                    <option value={8}>8 并发（高速 API）</option>
                    <option value={10}>10 并发（满速并发）</option>
                  </select>
                </div>
                <div className="sm:col-span-2">
                  <label className="block font-medium text-slate-700">全局补充出题要求（可选，注入每次 AI 出题）</label>
                  <textarea
                    rows={2}
                    value={customGenInstr}
                    onChange={(e) => setCustomGenInstr(e.target.value)}
                    placeholder="例如：必须包含精确基线对比与极端边界/对抗用例；禁止一步式浅层脚本；Checklist 需含定量时间或精度阈值..."
                    className="mt-1 w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs"
                  />
                </div>
              </div>
            </div>

            <div className="flex justify-end pt-1">
              <button
                type="button"
                disabled={saveMut.isPending}
                onClick={() => saveMut.mutate()}
                className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
              >
                <Save className="h-3.5 w-3.5" /> 保存 AI 引擎配置
              </button>
            </div>
          </div>

          {/* Secure System Keyring */}
          <div className="rounded-xl border border-slate-200 bg-white p-5 space-y-3 text-xs">
            <div className="flex items-center justify-between">
              <h3 className="flex items-center gap-1.5 text-sm font-bold text-slate-900">
                <KeyRound className="h-4 w-4 text-indigo-600" /> 系统凭据安全存储（兼容 API Key）
              </h3>
              <CheckBadge status={data?.secrets.ai_api_key_configured ? "pass" : "pending"} />
            </div>
            <p className="text-slate-500">
              仅在使用 <code>openai</code> / <code>enterprise</code> 兼容 API 时需要设置。Key 存入操作系统安全凭据库（macOS Keychain / Windows 凭据管理器），绝不写入 <code>config.toml</code>。使用本地 Codex / AGY CLI 时可忽略。
            </p>
            <div className="flex gap-2">
              <input
                type="password"
                value={apiKeyInput}
                onChange={(e) => setApiKeyInput(e.target.value)}
                placeholder="输入新的 AI API Key（保存后不回显）"
                className="flex-1 rounded-lg border border-slate-200 px-3 py-2 font-mono"
              />
              <button
                type="button"
                disabled={!apiKeyInput.trim() || secretMut.isPending}
                onClick={() => secretMut.mutate()}
                className="rounded-lg bg-slate-900 px-4 py-2 font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
              >
                安全保存 Key
              </button>
            </div>
          </div>

          {/* Doctor & Reindex */}
          <div className="rounded-xl border border-slate-200 bg-white p-5 space-y-3 text-xs">
            <h3 className="flex items-center gap-1.5 text-sm font-bold text-slate-900">
              <Database className="h-4 w-4 text-teal-600" /> 环境体检与断点恢复（Doctor）
            </h3>
            <div className="grid grid-cols-2 gap-2 rounded-lg bg-slate-50 p-3">
              <div className="col-span-2 truncate">工作目录：<span className="font-mono">{data?.workspace_root}</span></div>
              <div>运行目录：<MiniPill value={data?.doctor.runs_dir_exists ? "正常" : "缺失"} tone="green" /></div>
              <div>SQLite 索引：<MiniPill value={`${data?.doctor.run_count ?? 0} 个运行`} tone="blue" /></div>
            </div>
            <button
              type="button"
              disabled={reindexMut.isPending}
              onClick={() => reindexMut.mutate()}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3.5 py-2 font-semibold text-slate-700 hover:bg-slate-50"
            >
              <RefreshCw className="h-3.5 w-3.5" /> 从 runs/ 文件系统重建 SQLite 索引（断点恢复）
            </button>
          </div>
        </div>

        {/* Feishu Settings */}
        <div className="min-w-0">
          <div className="rounded-xl border border-slate-200 bg-white p-5 space-y-3 text-xs">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-bold text-slate-900">飞书（Feishu）在线同步与回读配置</h2>
              <label className="inline-flex items-center gap-2 font-semibold text-slate-800">
                <input
                  type="checkbox"
                  checked={feishuEnabled}
                  onChange={(e) => setFeishuEnabled(e.target.checked)}
                />
                启用飞书在线写入
              </label>
            </div>

            <div className="grid gap-3 sm:grid-cols-2">
              <div>
                <label className="block font-medium text-slate-700">目标表格类型</label>
                <select
                  value={tableType}
                  onChange={(e) => setTableType(e.target.value as "bitable" | "sheet")}
                  className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2"
                >
                  <option value="bitable">多维表格（Base / bitable）</option>
                  <option value="sheet">Wiki 电子表格（sheet）</option>
                </select>
              </div>
              <div>
                <label className="block font-medium text-slate-700">上传默认状态</label>
                <input
                  type="text"
                  value={defaultStatus}
                  onChange={(e) => setDefaultStatus(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2"
                />
              </div>
              <div>
                <label className="block font-medium text-slate-700">Base app_token</label>
                <input
                  type="text"
                  value={appToken}
                  onChange={(e) => setAppToken(e.target.value)}
                  placeholder="your_base_app_token"
                  className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 font-mono"
                />
              </div>
              <div>
                <label className="block font-medium text-slate-700">Base table_id</label>
                <input
                  type="text"
                  value={tableId}
                  onChange={(e) => setTableId(e.target.value)}
                  placeholder="tblxxxxxxxxxxxxxx"
                  className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 font-mono"
                />
              </div>
              <div className="sm:col-span-2">
                <label className="block font-medium text-slate-700">或填写 Base URL（自动解析坐标）</label>
                <input
                  type="text"
                  value={baseUrlFs}
                  onChange={(e) => setBaseUrlFs(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 font-mono"
                />
              </div>
              <div>
                <label className="block font-medium text-slate-700">Wiki 作业表 URL（sheet 模式）</label>
                <input
                  type="text"
                  value={sheetUrl}
                  onChange={(e) => setSheetUrl(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 font-mono"
                />
              </div>
              <div>
                <label className="block font-medium text-slate-700">Wiki 作业表 sheet_id</label>
                <input
                  type="text"
                  value={sheetId}
                  onChange={(e) => setSheetId(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 font-mono"
                />
              </div>
              <div>
                <label className="block font-medium text-slate-700">在线认领表 Wiki URL</label>
                <input
                  type="text"
                  value={claimSheetUrl}
                  onChange={(e) => setClaimSheetUrl(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 font-mono"
                />
              </div>
              <div>
                <label className="block font-medium text-slate-700">在线认领表 sheet_id</label>
                <input
                  type="text"
                  value={claimSheetId}
                  onChange={(e) => setClaimSheetId(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 font-mono"
                />
              </div>
            </div>

            <label className="inline-flex items-center gap-2 pt-1 text-slate-700">
              <input
                type="checkbox"
                checked={verifyDl}
                onChange={(e) => setVerifyDl(e.target.checked)}
              />
              飞书上传后自动下载线上附件并校验 SHA-256
            </label>

            <div className="flex flex-wrap items-center justify-end gap-2 pt-3">
              <button
                type="button"
                disabled={feishuTestMut.isPending}
                onClick={() => feishuTestMut.mutate()}
                className="inline-flex items-center gap-1.5 rounded-lg border border-teal-300 bg-teal-50 px-3.5 py-2 font-semibold text-teal-700 hover:bg-teal-100"
              >
                <ShieldCheck className="h-3.5 w-3.5" /> 测试飞书授权与读取表字段
              </button>
              <button
                type="button"
                disabled={saveMut.isPending}
                onClick={() => saveMut.mutate()}
                className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
              >
                <Save className="h-3.5 w-3.5" /> 保存全部配置
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
