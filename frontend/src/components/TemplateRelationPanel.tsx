import { useEffect, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Chrome,
  Download,
  FileSpreadsheet,
  Loader2,
  Play,
  Search,
  ShieldAlert,
  Upload,
} from "lucide-react";
import type { LockedProject, ToolSiteProps } from "../types";
import ToolWorkspaceLayout, { type LogEntry } from "./ToolWorkspaceLayout";

interface TemplateRelationPanelProps extends ToolSiteProps {
  lockedProject: LockedProject | null;
  onOpenBrowser: (site: "ecp" | "etp", environment: "external" | "internal") => void;
  onTaskFinished: () => void;
}

interface ArtifactItem {
  artifact_id: string;
  filename: string;
  download_url: string;
}

interface RelationTaskState {
  task_id: string;
  tool_code: string;
  status: string;
  progress: number;
  error_code: string;
  error_message: string;
  stage: string;
  progress_message: string;
  progress_log: Array<{ at?: string; progress?: number; message?: string } | string>;
  result: {
    project_name?: string;
    package_count?: number;
    association_count?: number;
    parameter_count?: number;
    weight_count?: number;
    association_ok?: number;
    association_failed?: number;
    parameter_ok?: number;
    parameter_failed?: number;
    weight_ok?: number;
    weight_failed?: number;
    errors?: string[];
    warnings?: string[];
    preview?: Array<{
      row_number: number;
      type: string;
      template: string;
      version?: string;
      package_count: number;
    }>;
  };
  artifacts: ArtifactItem[];
}

export default function TemplateRelationPanel({
  site,
  environment,
  onSiteChange,
  lockedProject,
  onOpenBrowser,
  onTaskFinished,
}: TemplateRelationPanelProps) {
  const [procurementType, setProcurementType] = useState<"tender" | "non_tender">(
    lockedProject?.procurement_type?.includes("非招") ? "non_tender" : "tender"
  );
  const [projectCode, setProjectCode] = useState(lockedProject?.project_code ?? "");
  const [workbookFile, setWorkbookFile] = useState<File | null>(null);

  const [taskId, setTaskId] = useState<string | null>(null);
  const [task, setTask] = useState<RelationTaskState | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    if (!taskId) return;
    let cancelled = false;
    let timer: number | undefined;

    const poll = async () => {
      try {
        const res = await fetch(`/api/v1/template-relation/tasks/${taskId}`);
        if (!res.ok) {
          if (!cancelled) {
            setErrorMsg(`读取任务状态失败（HTTP ${res.status}），请查看终端日志`);
          }
          return;
        }
        const data: RelationTaskState = await res.json();
        if (cancelled) return;
        setTask(data);
        if (["queued", "claimed", "running"].includes(data.status)) {
          timer = window.setTimeout(poll, 1000);
        } else {
          onTaskFinished();
        }
      } catch {
        if (!cancelled) timer = window.setTimeout(poll, 2000);
      }
    };

    void poll();
    return () => {
      cancelled = true;
      if (timer) window.clearTimeout(timer);
    };
  }, [taskId, onTaskFinished]);

  const triggerProjectAction = async (endpoint: "generate" | "verify") => {
    const code = projectCode.trim();
    if (!code) {
      setErrorMsg("请先填写项目编号！");
      return;
    }
    setSubmitting(true);
    setErrorMsg(null);
    setTask(null);
    try {
      const res = await fetch(`/api/v1/template-relation/${endpoint}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          site,
          environment: site === "ecp" ? "external" : environment,
          procurement_type: procurementType,
          project_code: code,
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        setErrorMsg(data.detail || "启动任务失败");
      } else {
        setTaskId(data.task_id);
      }
    } catch {
      setErrorMsg("连接本机模板关联接口失败");
    } finally {
      setSubmitting(false);
    }
  };

  const handlePrepare = async (e: React.FormEvent) => {
    e.preventDefault();
    const code = projectCode.trim();
    if (!code || !workbookFile) {
      setErrorMsg("请填写项目编号并选择已填好的导入表（.xlsx / .xlsm）！");
      return;
    }
    setSubmitting(true);
    setErrorMsg(null);
    setTask(null);
    try {
      const fd = new FormData();
      fd.append("site", site);
      fd.append("environment", site === "ecp" ? "external" : environment);
      fd.append("procurement_type", procurementType);
      fd.append("project_code", code);
      fd.append("workbook_file", workbookFile);
      const res = await fetch("/api/v1/template-relation/prepare", {
        method: "POST",
        body: fd,
      });
      const data = await res.json();
      if (!res.ok) {
        setErrorMsg(data.detail || "上传预检失败");
      } else {
        setTaskId(data.task_id);
      }
    } catch {
      setErrorMsg("上传预检请求失败");
    } finally {
      setSubmitting(false);
    }
  };

  const handleConfirm = async () => {
    if (!taskId) return;
    setSubmitting(true);
    setErrorMsg(null);
    try {
      const res = await fetch(`/api/v1/template-relation/tasks/${taskId}/confirm`, {
        method: "POST",
      });
      const data = await res.json();
      if (!res.ok) {
        setErrorMsg(data.detail || "确认执行失败");
      } else {
        const current = taskId;
        setTaskId(null);
        setTimeout(() => setTaskId(current), 50);
      }
    } catch {
      setErrorMsg("提交写入请求失败");
    } finally {
      setSubmitting(false);
    }
  };

  const isRunning =
    submitting || (task ? ["queued", "claimed", "running"].includes(task.status) : false);
  const canConfirm = Boolean(
    task &&
      task.tool_code === "etp.template_relation" &&
      task.status === "succeeded" &&
      task.stage === "prepared" &&
      !isRunning
  );

  const formattedLogs: LogEntry[] = (task?.progress_log ?? []).map((entry) =>
    typeof entry === "string"
      ? { message: entry }
      : { at: `${entry.progress ?? 0}%`, message: entry.message ?? "" }
  );

  const logStatus = !task
    ? "idle"
    : ["queued", "claimed", "running"].includes(task.status)
      ? "running"
      : task.status === "succeeded"
        ? "succeeded"
        : task.status === "needs_login"
          ? "needs_login"
          : "failed";

  const versionRule = site === "ecp" && procurementType === "non_tender"
    ? "同名标准模板默认取最低版本"
    : "同名标准模板默认取最高版本";

  return (
    <ToolWorkspaceLayout
      steps={["1 生成导入模板", "2 上传并预检", "3 开始关联", "4 核对当前关联"]}
      headerNote={`${versionRule}，可用「模板名称|版本」指定。`}
      memos={[
        "生成导入模板，填好后上传预检，核对分包和模板版本再开始关联。",
        versionRule,
        site === "ecp" ? "指定版本时按线上版本的原值填写，如「模板名称|4」。" : "指定版本可填「模板名称|4」「模板名称|[4]」「模板名称|v4」或「模板名称|4.0」。",
        "核对当前关联会导出线上已生效的模板版本、编码、价格参数和权重。",
      ]}
      memoTitle="操作步骤与版本选择备忘录"
      logs={formattedLogs}
      logProgress={task ? task.progress : null}
      logStatus={logStatus}
      emptyLogHint="等待执行操作。点击左侧【生成导入模板】【上传并预检】【开始关联】或【核对当前关联】后，实时进度会显示在这里。"
    >
      {errorMsg && (
        <div className="flex items-center justify-between rounded-xl border border-rose-200 bg-rose-50 px-4 py-2.5 text-xs text-rose-800">
          <span>{errorMsg}</span>
          <button onClick={() => setErrorMsg(null)} className="font-medium underline">
            关闭
          </button>
        </div>
      )}

      {/* Step 1: Environment + Generate Import Workbook */}
      <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs">
        <h3 className="text-xs font-semibold text-teal-800">1 · 选择业务环境与生成导入模板</h3>
        <div className="mt-3 grid grid-cols-1 gap-3 md:grid-cols-3">
          <div>
            <label className="mb-1 block text-[11px] font-medium text-slate-500">目标站点</label>
            <select
              value={`${site}:${site === "ecp" ? "external" : environment}`}
              onChange={(e) => {
                const [s, env] = e.target.value.split(":") as ["etp" | "ecp", "external" | "internal"];
                onSiteChange(s, env);
              }}
              className="w-full rounded-xl border border-slate-200 bg-slate-50 px-2.5 py-2 text-xs text-slate-900 focus:border-teal-500 focus:bg-white focus:outline-none"
            >
              <option value="etp:external">ETP 外网</option>
              <option value="etp:internal">ETP 内网</option>
              <option value="ecp:external">ECP 内外网</option>
            </select>
          </div>
          <div>
            <label className="mb-1 block text-[11px] font-medium text-slate-500">采购类型</label>
            <select
              value={procurementType}
              onChange={(e) => setProcurementType(e.target.value as "tender" | "non_tender")}
              className="w-full rounded-xl border border-slate-200 bg-slate-50 px-2.5 py-2 text-xs text-slate-900 focus:border-teal-500 focus:bg-white focus:outline-none"
            >
              <option value="tender">招标采购</option>
              <option value="non_tender">非招标</option>
            </select>
          </div>
          <div>
            <label className="mb-1 block text-[11px] font-medium text-slate-500">项目编号</label>
            <input
              type="text"
              value={projectCode}
              onChange={(e) => setProjectCode(e.target.value)}
              placeholder="输入项目编号（或顶栏锁定自动带入）"
              className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-900 focus:border-teal-500 focus:bg-white focus:outline-none"
            />
          </div>
        </div>

        <div className="mt-3">
          <button
            disabled={isRunning || !projectCode.trim()}
            onClick={() => void triggerProjectAction("generate")}
            className="inline-flex w-full items-center justify-center gap-1.5 rounded-xl bg-slate-900 px-4 py-2.5 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
          >
            <FileSpreadsheet className="h-4 w-4" />
            生成导入模板
          </button>
        </div>
      </section>

      {/* Step 2: Upload Filled Workbook -> Preflight -> Start Relation */}
      <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs">
        <h3 className="text-xs font-semibold text-teal-800">2 · 导入填写完成的模板并执行关联</h3>
        <p className="mt-1 text-xs text-slate-500">
          先上传导入表，核对预检结果后点击「开始关联」，将关联写入 {site.toUpperCase()}。
        </p>
        <form onSubmit={handlePrepare} className="mt-3 space-y-3">
          <div className="flex flex-wrap items-center gap-3">
            <label className="flex min-w-[220px] flex-1 cursor-pointer items-center gap-2 rounded-xl border border-dashed border-slate-300 bg-slate-50 px-3.5 py-2 text-xs text-slate-600 hover:border-teal-400">
              <Upload className="h-4 w-4 shrink-0 text-teal-600" />
              <span className="truncate">
                {workbookFile ? workbookFile.name : "选择已填好的导入模板 (.xlsx / .xlsm)"}
              </span>
              <input
                type="file"
                accept=".xlsx,.xlsm"
                className="hidden"
                onChange={(e) => setWorkbookFile(e.target.files?.[0] ?? null)}
              />
            </label>
            <button
              type="submit"
              disabled={isRunning || !workbookFile || !projectCode.trim()}
              className="inline-flex items-center gap-1.5 rounded-xl border border-sky-300 bg-sky-50 px-4 py-2 text-xs font-semibold text-sky-800 hover:bg-sky-100 disabled:opacity-50"
            >
              <Play className="h-3.5 w-3.5" />
              上传并预检
            </button>
          </div>

          <button
            type="button"
            disabled={!canConfirm}
            onClick={() => void handleConfirm()}
            className="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-teal-600 px-5 py-2.5 text-xs font-semibold text-white hover:bg-teal-700 disabled:cursor-not-allowed disabled:bg-slate-200 disabled:text-slate-500"
          >
            <CheckCircle2 className="h-4 w-4" />
            {canConfirm
              ? `开始关联（写入 ${site.toUpperCase()}）`
              : "开始关联（请先上传导入表并通过预检）"}
          </button>
        </form>
      </section>

      {/* Step 3: Auxiliary Read-Only Verify */}
      <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs">
        <h3 className="text-xs font-semibold text-teal-800">3 · 辅助操作（只读复查）</h3>
        <div className="mt-3">
          <button
            disabled={isRunning || !projectCode.trim()}
            onClick={() => void triggerProjectAction("verify")}
            className="inline-flex w-full items-center justify-center gap-2 rounded-xl border border-sky-300 bg-sky-50 px-4 py-2.5 text-xs font-semibold text-sky-800 hover:bg-sky-100 disabled:opacity-50"
          >
            <Search className="h-4 w-4" />
            核对当前关联
          </button>
          <p className="mt-2 text-xs text-slate-500">
            从 {site.toUpperCase()} 读取当前生效的模板版本、编码、参数和权重，导出核对表。
          </p>
        </div>
      </section>

      {task?.status === "needs_login" && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-amber-200 bg-amber-50 p-4 text-xs text-amber-900">
          <span className="flex items-center gap-2">
            <AlertTriangle className="h-4 w-4 text-amber-600" />
            {task.error_message || `${site.toUpperCase()} 专用浏览器未登录，请先完成登录。`}
          </span>
          <button
            onClick={() => onOpenBrowser(site, site === "ecp" ? "external" : environment)}
            className="inline-flex items-center gap-1.5 rounded-lg bg-amber-600 px-3 py-1.5 font-medium text-white hover:bg-amber-700"
          >
            <Chrome className="h-3.5 w-3.5" />
            打开本机 {site.toUpperCase()} 浏览器
          </button>
        </div>
      )}

      {task?.status === "failed" && (
        <div className="flex items-center gap-2 rounded-2xl border border-rose-200 bg-rose-50 p-4 text-xs text-rose-800">
          <ShieldAlert className="h-4 w-4 shrink-0 text-rose-600" />
          <span>{task.error_message || "任务执行失败"}</span>
        </div>
      )}

      {isRunning && (
        <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs">
          <div className="flex items-center justify-between text-xs font-medium text-slate-700">
            <span className="flex items-center gap-2">
              <Loader2 className="h-4 w-4 animate-spin text-teal-600" />
              {task?.progress_message || `正在通过本机 ${site.toUpperCase()} 浏览器处理模板关联任务...`}
            </span>
            <span className="font-mono text-teal-700">{task?.progress ?? 10}%</span>
          </div>
          <div className="mt-2.5 h-2 overflow-hidden rounded-full bg-slate-100">
            <div
              className="h-full rounded-full bg-teal-600 transition-all duration-300"
              style={{ width: `${Math.max(10, task?.progress ?? 10)}%` }}
            />
          </div>
        </div>
      )}

      {task && task.status === "succeeded" && ["prepared", "invalid"].includes(task.stage) && (
        <section className="rounded-2xl border-2 border-teal-200 bg-white p-4 shadow-xs">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-3">
            <div>
              <h3 className="text-xs font-semibold text-slate-900">
                {task.stage === "prepared"
                  ? `预检通过（尚未写入 ${site.toUpperCase()}）— ${task.result.project_name || projectCode}`
                  : "预检未通过，请修正导入表"}
              </h3>
              <p className="mt-0.5 text-xs text-slate-500">
                分包 {task.result.package_count ?? 0} · 模板关联 {task.result.association_count ?? 0} ·
                价格参数 {task.result.parameter_count ?? 0} · 权重设置 {task.result.weight_count ?? 0}
              </p>
            </div>
            {task.stage === "prepared" && (
              <button
                disabled={isRunning}
                onClick={() => void handleConfirm()}
                className="inline-flex items-center gap-1.5 rounded-xl bg-teal-600 px-4 py-2 text-xs font-semibold text-white hover:bg-teal-700 disabled:opacity-50"
              >
                <CheckCircle2 className="h-4 w-4" />
                开始关联
              </button>
            )}
          </div>

          {(task.result.errors ?? []).map((err, i) => (
            <div key={i} className="mt-2 rounded-lg bg-rose-50 px-3 py-2 text-xs text-rose-800">
              {err}
            </div>
          ))}
          {(task.result.warnings ?? []).map((w, i) => (
            <div key={i} className="mt-2 rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-800">
              {w}
            </div>
          ))}

          {(task.result.preview ?? []).length > 0 && (
            <div className="mt-3 max-h-60 overflow-y-auto rounded-xl border border-slate-100">
              <table className="w-full text-left text-xs">
                <thead className="sticky top-0 bg-slate-50 font-semibold text-slate-500">
                  <tr>
                    <th className="px-3 py-2">Excel行</th>
                    <th className="px-3 py-2">类型</th>
                    <th className="px-3 py-2">匹配模板</th>
                    <th className="px-3 py-2">版本</th>
                    <th className="px-3 py-2">分包数</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {(task.result.preview ?? []).map((item, idx) => (
                    <tr key={idx}>
                      <td className="px-3 py-1.5 font-mono text-slate-400">{item.row_number}</td>
                      <td className="px-3 py-1.5">{item.type}</td>
                      <td className="px-3 py-1.5 font-medium text-slate-900">{item.template}</td>
                      <td className="px-3 py-1.5 font-mono text-slate-600">{item.version || "—"}</td>
                      <td className="px-3 py-1.5 font-mono">{item.package_count}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      {task && ["generated", "verified", "complete", "partial_failure"].includes(task.stage) && (
        <section className="rounded-2xl border border-emerald-200 bg-white p-4 shadow-xs">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h3 className="text-xs font-semibold text-slate-900">
                {task.stage === "generated" && "导入模板已生成"}
                {task.stage === "verified" && "当前关联核对表已导出（只读）"}
                {task.stage === "complete" && "模板关联写入完成（建议再点「核对当前关联」复查）"}
                {task.stage === "partial_failure" && "关联部分完成（未自动重试，请先点「核对当前关联」核查）"}
              </h3>
              {["complete", "partial_failure"].includes(task.stage) && (
                <p className="mt-1 text-xs text-slate-600">
                  模板成功/失败：{task.result.association_ok ?? 0}/{task.result.association_failed ?? 0} ·
                  价格参数：{task.result.parameter_ok ?? 0}/{task.result.parameter_failed ?? 0} ·
                  权重：{task.result.weight_ok ?? 0}/{task.result.weight_failed ?? 0}
                </p>
              )}
            </div>
            <div className="flex flex-wrap gap-2">
              {task.artifacts.map((a) => (
                <a
                  key={a.artifact_id}
                  href={a.download_url}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-emerald-700"
                >
                  <Download className="h-3.5 w-3.5" />
                  下载 {a.filename}
                </a>
              ))}
            </div>
          </div>
        </section>
      )}
    </ToolWorkspaceLayout>
  );
}
