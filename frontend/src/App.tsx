import React, { useState } from "react";
import { Activity, LayoutGrid, Package, PlusCircle, Radio, Settings } from "lucide-react";
import { useEventStream } from "./hooks/useEventStream";
import { AidpBatchPage } from "./pages/AidpBatchPage";
import { DashboardPage } from "./pages/DashboardPage";
import { PreparePage } from "./pages/PreparePage";
import { RunDetailPage } from "./pages/RunDetailPage";
import { SettingsPage } from "./pages/SettingsPage";

type NavPage = "dashboard" | "prepare" | "aidp" | "settings";

export const App: React.FC = () => {
  const [nav, setNav] = useState<NavPage>("dashboard");
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [selectedInitialRound, setSelectedInitialRound] = useState<number | null>(null);
  const { connected, lastEvent } = useEventStream(selectedRunId ?? undefined);

  const openRun = (id: string, roundNo?: number) => {
    setSelectedRunId(id);
    setSelectedInitialRound(roundNo ?? null);
    setNav("dashboard");
  };

  const navItems: Array<{ key: NavPage; label: string; icon: React.FC<{ className?: string }> }> = [
    { key: "dashboard", label: "运行总览", icon: LayoutGrid },
    { key: "prepare", label: "选题与新建", icon: PlusCircle },
    { key: "aidp", label: "AIDP 批量中心", icon: Package },
    { key: "settings", label: "设置与体检", icon: Settings },
  ];

  return (
    <div className="min-h-screen bg-slate-50">
      <header className="sticky top-0 z-30 border-b border-slate-200 bg-white/95 backdrop-blur">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-2.5 sm:px-6">
          <div className="flex items-center gap-4">
            <button
              type="button"
              onClick={() => {
                setSelectedRunId(null);
                setNav("dashboard");
              }}
              className="flex items-center gap-2.5 text-left"
            >
              <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-600 text-white">
                <Activity className="h-4 w-4" />
              </div>
              <div>
                <div className="text-sm font-bold text-slate-900">Dogfooding Workbench</div>
                <div className="hidden text-[11px] text-slate-500 sm:block">选题 · AI 出题 · 豆包执行 · 复核 · 飞书 · AIDP</div>
              </div>
            </button>

            <nav className="flex items-center gap-1 rounded-lg bg-slate-100 p-1">
              {navItems.map((item) => {
                const Icon = item.icon;
                const active = !selectedRunId && nav === item.key;
                return (
                  <button
                    key={item.key}
                    type="button"
                    onClick={() => {
                      setSelectedRunId(null);
                      setNav(item.key);
                    }}
                    className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-md px-2.5 py-1.5 text-xs font-semibold transition ${
                      active ? "bg-white text-indigo-700 shadow-xs" : "text-slate-600 hover:text-slate-900"
                    }`}
                  >
                    <Icon className="h-3.5 w-3.5" />
                    {item.label}
                  </button>
                );
              })}
            </nav>
          </div>

          <div className="flex items-center gap-3">
            {lastEvent && (
              <div className="hidden max-w-xs truncate rounded-full bg-indigo-50 px-3 py-1 text-xs text-indigo-700 lg:block">
                实时事件：{lastEvent.message || lastEvent.event_type}
              </div>
            )}
            <div
              className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border px-2.5 py-1 text-xs font-medium ${
                connected
                  ? "border-emerald-200 bg-emerald-50 text-emerald-700"
                  : "border-amber-200 bg-amber-50 text-amber-700"
              }`}
            >
              <Radio className={`h-3.5 w-3.5 ${connected ? "animate-pulse" : ""}`} />
              {connected ? "SSE 实时已连接" : "重连中..."}
            </div>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-7xl px-4 py-6 sm:px-6">
        {selectedRunId ? (
          <RunDetailPage
            runId={selectedRunId}
            initialRound={selectedInitialRound}
            onBack={() => {
              setSelectedRunId(null);
              setSelectedInitialRound(null);
            }}
            onSelectRun={openRun}
          />
        ) : nav === "prepare" ? (
          <PreparePage onCreated={openRun} onGoDashboard={() => setNav("dashboard")} />
        ) : nav === "aidp" ? (
          <AidpBatchPage onSelectRun={openRun} />
        ) : nav === "settings" ? (
          <SettingsPage />
        ) : (
          <DashboardPage onSelectRun={openRun} onCreateNew={() => setNav("prepare")} />
        )}
      </main>
    </div>
  );
};

export default App;
