import { useState, type ReactNode } from "react";
import { BookOpen, ChevronDown, ChevronUp, ShieldAlert, Terminal } from "lucide-react";

export interface LogEntry {
  at?: string;
  message: string;
}

interface ToolWorkspaceLayoutProps {
  steps: string[];
  activeStep?: number;
  headerNote?: ReactNode;
  headerRight?: ReactNode;
  memos: string[];
  memoTitle?: string;
  logs: LogEntry[];
  logTitle?: string;
  logProgress?: number | null;
  logStatus?: "idle" | "running" | "succeeded" | "failed" | "needs_login";
  emptyLogHint?: string;
  children: ReactNode;
}

function getLogColor(message: string): string {
  if (
    message.includes("[全局拦截]") ||
    message.includes("[错误]") ||
    message.includes("[失败]") ||
    message.includes("[异常]") ||
    message.includes("[核实失败]") ||
    message.includes("失败")
  ) {
    return "text-rose-300";
  }
  if (
    message.includes("[提醒]") ||
    message.includes("[冲突]") ||
    message.includes("[未就绪]") ||
    message.includes("[未找到]") ||
    message.includes("警告") ||
    message.includes("跳过")
  ) {
    return "text-amber-300";
  }
  if (
    message.includes("[写入]") ||
    message.includes("[建包]") ||
    message.includes("[装包]") ||
    message.includes("[配置]") ||
    message.includes("完成") ||
    message.includes("成功") ||
    message.includes("通过")
  ) {
    return "text-emerald-300";
  }
  if (message.includes("【预检】") || message.includes("[预检]") || message.includes("预检")) {
    return "text-sky-300";
  }
  return "text-slate-100";
}

export default function ToolWorkspaceLayout({
  steps,
  activeStep,
  headerNote,
  headerRight,
  memos,
  memoTitle = "操作步骤与备忘录",
  logs,
  logTitle = "运行日志",
  logProgress = null,
  logStatus = "idle",
  emptyLogHint = "等待执行操作。完成左侧步骤后，实时进度与核验记录会显示在这里。",
  children,
}: ToolWorkspaceLayoutProps) {
  const [memoOpen, setMemoOpen] = useState(true);

  return (
    <div className="flex flex-1 flex-col overflow-hidden">
      {/* Unified Top Flow Bar */}
      <div className="flex shrink-0 items-center justify-between gap-3 border-b border-slate-200 bg-white px-6 py-2.5 text-xs">
        <div className="flex flex-wrap items-center gap-2 font-medium text-slate-500">
          {steps.map((step, idx) => {
            const isCurrent = activeStep != null && activeStep === idx;
            const isDone = activeStep != null && activeStep > idx;
            return (
              <div key={step} className="flex items-center gap-2">
                <span
                  className={`rounded-full px-2.5 py-0.5 ${
                    isCurrent
                      ? "bg-teal-600 font-semibold text-white"
                      : isDone || activeStep == null
                        ? "bg-teal-50 font-semibold text-teal-800"
                        : "bg-slate-100 text-slate-500"
                  }`}
                >
                  {step}
                </span>
                {idx < steps.length - 1 && <span className="text-slate-300">→</span>}
              </div>
            );
          })}
        </div>
        <div className="flex shrink-0 items-center gap-3">
          {headerNote && (
            <span className="hidden text-[11px] text-slate-500 xl:inline">{headerNote}</span>
          )}
          {headerRight}
        </div>
      </div>

      {/* Unified 2-Column Body: Left Operations (7) + Right Memo & Log (5) */}
      <div className="grid flex-1 grid-cols-1 gap-5 overflow-hidden p-5 lg:grid-cols-12">
        <div className="space-y-4 overflow-y-auto pr-1 lg:col-span-7">{children}</div>

        <aside className="flex flex-col gap-4 overflow-hidden lg:col-span-5">
          {/* Collapsible Operation Memo Card */}
          <section className="shrink-0 rounded-2xl border border-teal-200 bg-teal-50/60 shadow-xs">
            <button
              type="button"
              onClick={() => setMemoOpen((v) => !v)}
              className="flex w-full items-center justify-between px-4 py-3 text-left text-xs font-semibold text-teal-900 hover:bg-teal-50/80"
            >
              <span className="flex items-center gap-1.5">
                <BookOpen className="h-4 w-4 text-teal-700" />
                {memoTitle}
              </span>
              <span className="inline-flex items-center gap-1 text-[11px] font-medium text-teal-700">
                {memoOpen ? "收起" : "展开"}
                {memoOpen ? (
                  <ChevronUp className="h-3.5 w-3.5" />
                ) : (
                  <ChevronDown className="h-3.5 w-3.5" />
                )}
              </span>
            </button>
            {memoOpen && (
              <ul className="space-y-1.5 border-t border-teal-100 px-4 py-3 text-xs leading-relaxed text-slate-700">
                {memos.map((line, idx) => (
                  <li key={idx} className="flex gap-2">
                    <span className="mt-0.5 shrink-0 font-mono text-[11px] font-semibold text-teal-700">
                      {idx + 1}.
                    </span>
                    <span>{line}</span>
                  </li>
                ))}
              </ul>
            )}
          </section>

          {/* Persistent Runtime Log Console */}
          <section className="flex min-h-[220px] flex-1 flex-col overflow-hidden rounded-2xl border border-slate-200 bg-slate-950 text-xs text-slate-100 shadow-xs">
            <div className="flex shrink-0 items-center justify-between border-b border-slate-800 px-4 py-2.5">
              <span className="flex items-center gap-1.5 font-semibold text-slate-200">
                <Terminal className="h-3.5 w-3.5 text-teal-400" />
                {logTitle}
              </span>
              <div className="flex items-center gap-2">
                {logStatus === "failed" && (
                  <span className="inline-flex items-center gap-1 rounded bg-rose-500/20 px-2 py-0.5 text-[10px] text-rose-300">
                    <ShieldAlert className="h-3 w-3" />
                    异常中止
                  </span>
                )}
                {logProgress != null && (
                  <span className="font-mono text-[11px] text-teal-400">{logProgress}%</span>
                )}
              </div>
            </div>
            <div className="flex-1 space-y-1.5 overflow-y-auto p-4 font-mono text-[11px] leading-relaxed">
              {logs.length === 0 ? (
                <div className="text-slate-500">{emptyLogHint}</div>
              ) : (
                logs.map((entry, idx) => (
                  <div key={idx} className="flex gap-2">
                    {entry.at && (
                      <span className="shrink-0 text-slate-500">{entry.at}</span>
                    )}
                    <span className={getLogColor(entry.message)}>{entry.message}</span>
                  </div>
                ))
              )}
            </div>
          </section>
        </aside>
      </div>
    </div>
  );
}
