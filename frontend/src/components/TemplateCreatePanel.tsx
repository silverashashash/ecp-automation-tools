import { useEffect, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Chrome,
  Download,
  FileSpreadsheet,
  FileText,
  Loader2,
  Play,
  ShieldAlert,
  Sparkles,
  Upload,
} from "lucide-react";
import ToolWorkspaceLayout, { type LogEntry } from "./ToolWorkspaceLayout";

import type { ToolSiteProps } from "../types";

interface RelayedWord {
  sourceTaskId: string;
  filename: string;
}

interface TemplateCreatePanelProps extends ToolSiteProps {
  relayedWord: RelayedWord | null;
  onClearRelay: () => void;
  onOpenBrowser: (site: "ecp" | "etp", environment: "external" | "internal") => void;
  onTaskFinished: () => void;
}

interface ArtifactItem {
  artifact_id: string;
  filename: string;
  download_url: string;
}

interface CreateTaskState {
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
    row_count?: number;
    filename?: string;
    template_id?: string;
    created_count?: number;
    metadata?: {
      name?: string;
      organization_ids?: number[];
      version?: string;
      lowest_score?: string;
      highest_score?: string;
    };
    summary?: {
      node_count?: number;
      score_factor_count?: number;
      minus_count?: number;
      levels?: Record<string, number>;
      preview?: Array<{
        row_number: number;
        level: number;
        name: string;
        score_factor: boolean;
      }>;
    };
  };
  artifacts: ArtifactItem[];
}

const CREATE_MEMOS = [
  "操作顺序：先将 Word 转为要素 Excel（或直接接收 13 查重接力） → 下载并人工核对分值、层级与扣分项 → 上传预检 → 确认写入。",
  "预检展示模板信息和要素树，可在提交前核对。",
  "正式写入不会自动重试、删除或回滚；若中途发生部分失败，请在目标站点的模板管理页按已创建的模板 ID 人工核对。",
  "新建完成后的模板处于草稿/待启用状态，请在目标站点复核后手动启用。",
];

export default function TemplateCreatePanel({
  site,
  environment,
  onSiteChange,
  relayedWord,
  onClearRelay,
  onOpenBrowser,
  onTaskFinished,
}: TemplateCreatePanelProps) {
  const [templateTypes, setTemplateTypes] = useState<string[]>([
    "技术详评模板",
    "商务详评模板",
  ]);
  const [materialCategories, setMaterialCategories] = useState<string[]>(["其他"]);

  const [wordFile, setWordFile] = useState<File | null>(null);
  const [convertTaskId, setConvertTaskId] = useState<string | null>(null);
  const [convertTask, setConvertTask] = useState<CreateTaskState | null>(null);
  const [converting, setConverting] = useState(false);

  const [organizationId, setOrganizationId] = useState("");
  const [defaultEcpOrg, setDefaultEcpOrg] = useState("");
  const [templateName, setTemplateName] = useState("");

  const [templateType, setTemplateType] = useState("技术详评模板");
  const [materialCategory, setMaterialCategory] = useState("其他");
  const [version, setVersion] = useState("V1.0");
  const [lowestScore, setLowestScore] = useState("0");
  const [highestScore, setHighestScore] = useState("100");
  const [workbookFile, setWorkbookFile] = useState<File | null>(null);

  const [createTaskId, setCreateTaskId] = useState<string | null>(null);
  const [createTask, setCreateTask] = useState<CreateTaskState | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    fetch("/api/v1/template-create/options")
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        if (!data) return;
        if (Array.isArray(data.ecp_default_org_ids)) {
          setDefaultEcpOrg(data.ecp_default_org_ids.join(", "));
        }
        if (Array.isArray(data.template_types) && data.template_types.length > 0) {
          setTemplateTypes(data.template_types);
          setTemplateType(data.template_types[0]);
        }
        if (Array.isArray(data.material_categories) && data.material_categories.length > 0) {
          setMaterialCategories(data.material_categories);
          setMaterialCategory(data.material_categories[0]);
        }
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    if (!convertTaskId) return;
    let cancelled = false;
    let timer: number | undefined;
    const poll = async () => {
      try {
        const res = await fetch(`/api/v1/template-create/tasks/${convertTaskId}`);
        if (!res.ok) return;
        const data: CreateTaskState = await res.json();
        if (cancelled) return;
        setConvertTask(data);
        if (["queued", "claimed", "running"].includes(data.status)) {
          timer = window.setTimeout(poll, 900);
        }
      } catch {
        if (!cancelled) timer = window.setTimeout(poll, 1800);
      }
    };
    void poll();
    return () => {
      cancelled = true;
      if (timer) window.clearTimeout(timer);
    };
  }, [convertTaskId]);

  useEffect(() => {
    if (!createTaskId) return;
    let cancelled = false;
    let timer: number | undefined;
    const poll = async () => {
      try {
        const res = await fetch(`/api/v1/template-create/tasks/${createTaskId}`);
        if (!res.ok) {
          if (!cancelled) setErrorMsg(`读取任务状态失败（HTTP ${res.status}）`);
          return;
        }
        const data: CreateTaskState = await res.json();
        if (cancelled) return;
        setCreateTask(data);
        if (["queued", "claimed", "running"].includes(data.status)) {
          timer = window.setTimeout(poll, 900);
        } else {
          onTaskFinished();
        }
      } catch {
        if (!cancelled) timer = window.setTimeout(poll, 1800);
      }
    };
    void poll();
    return () => {
      cancelled = true;
      if (timer) window.clearTimeout(timer);
    };
  }, [createTaskId, onTaskFinished]);

  const handleConvertWord = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!wordFile) return;
    setConverting(true);
    setErrorMsg(null);
    try {
      const fd = new FormData();
      fd.append("word_file", wordFile);
      fd.append("site", site);
      const res = await fetch("/api/v1/template-create/convert-word", {
        method: "POST",
        body: fd,
      });
      const data = await res.json();
      if (!res.ok) {
        setErrorMsg(data.detail || "Word 转换失败");
      } else {
        setConvertTaskId(data.task_id);
      }
    } catch {
      setErrorMsg("转换请求失败");
    } finally {
      setConverting(false);
    }
  };

  const handleConvertRelayed = async () => {
    if (!relayedWord) return;
    setConverting(true);
    setErrorMsg(null);
    try {
      const res = await fetch("/api/v1/template-create/convert-from-dedup", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          source_task_id: relayedWord.sourceTaskId,
          filename: relayedWord.filename,
          site,
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        setErrorMsg(data.detail || "接力转换 Word 失败");
      } else {
        setConvertTaskId(data.task_id);
        onClearRelay();
      }
    } catch {
      setErrorMsg("接力转换请求失败");
    } finally {
      setConverting(false);
    }
  };

  const handlePrepare = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!workbookFile || !templateName.trim()) {
      setErrorMsg("请填写模板名称并上传已人工核对分值的要素 Excel！");
      return;
    }
    setSubmitting(true);
    setErrorMsg(null);
    try {
      const fd = new FormData();
      fd.append("site", site);
      fd.append("environment", site === "ecp" ? "external" : environment);
      if (site === "ecp") fd.append("organization_id", organizationId.trim());
      fd.append("template_name", templateName.trim());
      fd.append("template_type", templateType);
      fd.append("material_category", materialCategory);
      fd.append("version", version.trim());
      fd.append("lowest_score", lowestScore.trim());
      fd.append("highest_score", highestScore.trim());
      fd.append("workbook_file", workbookFile);
      const res = await fetch("/api/v1/template-create/prepare", {
        method: "POST",
        body: fd,
      });
      const data = await res.json();
      if (!res.ok) {
        setErrorMsg(data.detail || "预检失败");
      } else {
        setCreateTaskId(data.task_id);
      }
    } catch {
      setErrorMsg("提交预检请求失败");
    } finally {
      setSubmitting(false);
    }
  };

  const handleConfirmWrite = async () => {
    if (!createTaskId) return;
    setSubmitting(true);
    setErrorMsg(null);
    try {
      const res = await fetch(`/api/v1/template-create/tasks/${createTaskId}/confirm`, {
        method: "POST",
      });
      const data = await res.json();
      if (!res.ok) {
        setErrorMsg(data.detail || "提交创建失败");
      } else {
        const current = createTaskId;
        setCreateTaskId(null);
        setTimeout(() => setCreateTaskId(current), 50);
      }
    } catch {
      setErrorMsg("确认写入请求失败");
    } finally {
      setSubmitting(false);
    }
  };

  const isWriting = createTask ? ["queued", "claimed", "running"].includes(createTask.status) : false;
  const canConfirm = Boolean(
    createTask &&
      createTask.stage === "prepared" &&
      createTask.status === "succeeded" &&
      !submitting &&
      !isWriting
  );

  const activeLogsSource =
    createTask && createTask.progress_log.length > 0
      ? createTask.progress_log
      : convertTask?.progress_log ?? [];
  const formattedLogs: LogEntry[] = activeLogsSource.map((entry) =>
    typeof entry === "string"
      ? { message: entry }
      : { at: `${entry.progress ?? 0}%`, message: entry.message ?? "" }
  );

  const activeTask = createTask ?? convertTask;
  const logStatus = !activeTask
    ? "idle"
    : ["queued", "claimed", "running"].includes(activeTask.status)
      ? "running"
      : activeTask.status === "succeeded"
        ? "succeeded"
        : activeTask.status === "needs_login"
          ? "needs_login"
          : "failed";

  return (
    <ToolWorkspaceLayout
      steps={["1 Word 转要素 Excel", "2 人工核对并预检", `3 确认写入 ${site.toUpperCase()}`, "4 核对结果"]}
      headerNote="写入不自动重试或回滚；中途失败请按模板 ID 核对"
      memos={CREATE_MEMOS}
      logs={formattedLogs}
      logTitle="实时创建日志"
      logProgress={activeTask ? activeTask.progress : null}
      logStatus={logStatus}
      emptyLogHint="等待执行操作。转换 Word、上传预检或正式写入的实时日志都会显示在这里。"
    >
      {errorMsg && (
        <div className="flex items-center justify-between rounded-xl border border-rose-200 bg-rose-50 px-4 py-2.5 text-xs text-rose-800">
          <span>{errorMsg}</span>
          <button onClick={() => setErrorMsg(null)} className="font-medium underline">
            关闭
          </button>
        </div>
      )}

      {relayedWord && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-teal-300 bg-teal-50 p-4 text-xs text-teal-900">
          <div className="flex items-center gap-2">
            <Sparkles className="h-4 w-4 shrink-0 text-teal-600" />
            <span>
              已从「13 模板查重」接力带入：<strong>{relayedWord.filename}</strong>
            </span>
          </div>
          <div className="flex gap-2">
            <button
              disabled={converting}
              onClick={() => void handleConvertRelayed()}
              className="inline-flex items-center gap-1.5 rounded-xl bg-teal-600 px-3 py-1.5 font-semibold text-white hover:bg-teal-700 disabled:opacity-50"
            >
              {converting ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <FileSpreadsheet className="h-3.5 w-3.5" />
              )}
              一键转为要素 Excel
            </button>
            <button
              onClick={onClearRelay}
              className="rounded-lg px-2 py-1 text-teal-700 hover:bg-teal-100"
            >
              取消
            </button>
          </div>
        </div>
      )}

      {/* Step 1: Word to Excel */}
      <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs">
        <h3 className="text-xs font-semibold text-teal-800">1 · Word 转详评要素 Excel（供人工核对分值）</h3>
        <form onSubmit={handleConvertWord} className="mt-3 flex flex-wrap items-center gap-3">
          <label className="flex min-w-[220px] flex-1 cursor-pointer items-center gap-2 rounded-xl border border-dashed border-slate-300 bg-slate-50 px-3.5 py-2 text-xs text-slate-600 hover:border-teal-400">
            <FileText className="h-4 w-4 shrink-0 text-teal-600" />
            <span className="truncate">{wordFile ? wordFile.name : "选择本地 .docx 文件"}</span>
            <input
              type="file"
              accept=".docx"
              className="hidden"
              onChange={(e) => setWordFile(e.target.files?.[0] ?? null)}
            />
          </label>
          <button
            type="submit"
            disabled={!wordFile || converting}
            className="inline-flex items-center gap-1.5 rounded-xl bg-slate-900 px-4 py-2 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
          >
            {converting ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
            转换为 Excel
          </button>
        </form>

        {convertTask && (
          <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-2.5 text-xs">
            {convertTask.status === "succeeded" ? (
              <>
                <span className="flex items-center gap-1.5 font-medium text-emerald-800">
                  <CheckCircle2 className="h-4 w-4 text-emerald-600" />
                  转换成功（共 {convertTask.result.row_count ?? 0} 行），请下载核对分值
                </span>
                <div className="flex gap-2">
                  {convertTask.artifacts.map((a) => (
                    <a
                      key={a.artifact_id}
                      href={a.download_url}
                      className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-3 py-1 font-medium text-white hover:bg-emerald-700"
                    >
                      <Download className="h-3.5 w-3.5" />
                      下载 {a.filename}
                    </a>
                  ))}
                </div>
              </>
            ) : convertTask.status === "failed" ? (
              <span className="text-rose-700">转换失败：{convertTask.error_message}</span>
            ) : (
              <span className="flex items-center gap-2 text-slate-600">
                <Loader2 className="h-3.5 w-3.5 animate-spin text-teal-600" />
                正在解析 Word 生成 Excel...
              </span>
            )}
          </div>
        )}
      </section>

      {/* Step 2: Metadata + Upload Checked Excel -> Preflight -> Confirm */}
      <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs">
        <h3 className="text-xs font-semibold text-teal-800">2 · 填写模板信息、预检并写入 {site.toUpperCase()}</h3>
        <form onSubmit={handlePrepare} className="mt-3 space-y-3">
          <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
            <div>
              <label className="mb-1 block text-[11px] font-medium text-slate-500">目标站点</label>
              <select
                value={`${site}:${site === "ecp" ? "external" : environment}`}
                onChange={(e) => {
                  const [s, env] = e.target.value.split(":") as ["etp" | "ecp", "external" | "internal"];
                  onSiteChange(s, env);
                }}
                className="w-full rounded-xl border border-slate-200 bg-slate-50 px-2.5 py-2 text-xs text-slate-900"
              >
                <option value="etp:external">ETP 外网</option>
                <option value="etp:internal">ETP 内网</option>
                <option value="ecp:external">ECP 内外网</option>
              </select>
            </div>
            <div className="md:col-span-2">
              <label className="mb-1 block text-[11px] font-medium text-slate-500">模板名称</label>
              <input
                type="text"
                value={templateName}
                onChange={(e) => setTemplateName(e.target.value)}
                placeholder="输入要新建的详评模板完整名称"
                className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-900"
              />
            </div>
            <div>
              <label className="mb-1 block text-[11px] font-medium text-slate-500">模板类型</label>
              <select
                value={templateType}
                onChange={(e) => setTemplateType(e.target.value)}
                className="w-full rounded-xl border border-slate-200 bg-slate-50 px-2.5 py-2 text-xs text-slate-900"
              >
                {templateTypes.map((t) => (
                  <option key={t} value={t}>{t}</option>
                ))}
              </select>
            </div>
            <div>
              <label className="mb-1 block text-[11px] font-medium text-slate-500">模板分类</label>
              <select
                value={materialCategory}
                onChange={(e) => setMaterialCategory(e.target.value)}
                className="w-full rounded-xl border border-slate-200 bg-slate-50 px-2.5 py-2 text-xs text-slate-900"
              >
                {materialCategories.map((c) => (
                  <option key={c} value={c}>{c}</option>
                ))}
              </select>
            </div>
            <div className="grid grid-cols-3 gap-2">
              <div>
                <label className="mb-1 block text-[11px] font-medium text-slate-500">版本号</label>
                <input
                  type="text"
                  value={version}
                  onChange={(e) => setVersion(e.target.value)}
                  className="w-full rounded-xl border border-slate-200 bg-slate-50 px-2 py-2 text-xs"
                />
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-medium text-slate-500">最低分</label>
                <input
                  type="text"
                  value={lowestScore}
                  onChange={(e) => setLowestScore(e.target.value)}
                  className="w-full rounded-xl border border-slate-200 bg-slate-50 px-2 py-2 text-xs"
                />
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-medium text-slate-500">最高分</label>
                <input
                  type="text"
                  value={highestScore}
                  onChange={(e) => setHighestScore(e.target.value)}
                  className="w-full rounded-xl border border-slate-200 bg-slate-50 px-2 py-2 text-xs"
                />
              </div>
            </div>
          </div>

          {site === "ecp" && (
            <div className="rounded-xl border border-amber-200 bg-amber-50/70 p-3 text-xs">
              <label className="mb-1 block text-[11px] font-semibold text-amber-900">
                ECP 适用单位 orgId{defaultEcpOrg ? `（留空使用 ${defaultEcpOrg}）` : "（选填）"}
              </label>
              <input
                type="text"
                value={organizationId}
                onChange={(e) => setOrganizationId(e.target.value)}
                placeholder="如需指定其他适用单位，请填写 orgId，多个单位用逗号分隔"
                className="w-full rounded-lg border border-amber-300 bg-white px-2.5 py-1.5 font-mono text-xs text-slate-900"
              />
            </div>
          )}

          <div className="flex flex-wrap items-center gap-3">
            <label className="flex min-w-[220px] flex-1 cursor-pointer items-center gap-2 rounded-xl border border-dashed border-slate-300 bg-slate-50 px-3.5 py-2 text-xs text-slate-600 hover:border-teal-400">
              <Upload className="h-4 w-4 shrink-0 text-teal-600" />
              <span className="truncate">
                {workbookFile ? workbookFile.name : "上传已人工核对的要素表 (.xlsx / .xlsm)"}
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
              disabled={submitting || isWriting || !workbookFile || !templateName.trim()}
              className="inline-flex items-center gap-1.5 rounded-xl border border-sky-300 bg-sky-50 px-4 py-2 text-xs font-semibold text-sky-800 hover:bg-sky-100 disabled:opacity-50"
            >
              上传并预检
            </button>
          </div>

          <button
            type="button"
            disabled={!canConfirm}
            onClick={() => void handleConfirmWrite()}
            className="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-teal-600 px-5 py-2.5 text-xs font-semibold text-white hover:bg-teal-700 disabled:cursor-not-allowed disabled:bg-slate-200 disabled:text-slate-500"
          >
            <CheckCircle2 className="h-4 w-4" />
            {canConfirm
              ? `确认并写入 ${site.toUpperCase()}`
              : `确认并写入 ${site.toUpperCase()}（请先上传要素表并通过预检）`}
          </button>
        </form>
      </section>

      {createTask && createTask.stage === "prepared" && createTask.status === "succeeded" && (
        <section className="rounded-2xl border-2 border-teal-200 bg-white p-4 shadow-xs">
          <div className="border-b border-slate-100 pb-2.5">
            <h3 className="text-xs font-semibold text-slate-900">
              预检通过（尚未写入 {site.toUpperCase()}）— {createTask.result.metadata?.name}
            </h3>
            <p className="mt-0.5 text-xs text-slate-500">
              {site === "ecp" && `适用单位 ${createTask.result.metadata?.organization_ids?.join(", ") ?? ""} · `}
              全部节点 {createTask.result.summary?.node_count ?? 0} 个 · 评分细则{" "}
              {createTask.result.summary?.score_factor_count ?? 0} 条 · 扣分项{" "}
              {createTask.result.summary?.minus_count ?? 0} 条
            </p>
          </div>

          {(createTask.result.summary?.preview ?? []).length > 0 && (
            <div className="mt-3 max-h-60 overflow-y-auto rounded-xl border border-slate-100">
              <table className="w-full text-left text-xs">
                <thead className="sticky top-0 bg-slate-50 font-semibold text-slate-500">
                  <tr>
                    <th className="w-14 px-2.5 py-2">行号</th>
                    <th className="w-12 px-2.5 py-2">层级</th>
                    <th className="px-2.5 py-2">要素名称（前 30 条预览）</th>
                    <th className="w-20 px-2.5 py-2">类型</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {(createTask.result.summary?.preview ?? []).map((n, i) => (
                    <tr key={i}>
                      <td className="px-2.5 py-1.5 font-mono text-slate-400">{n.row_number}</td>
                      <td className="px-2.5 py-1.5 font-mono">L{n.level}</td>
                      <td
                        className="px-2.5 py-1.5 text-slate-800"
                        style={{ paddingLeft: `${10 + (n.level - 1) * 16}px` }}
                      >
                        {n.name}
                      </td>
                      <td className="px-2.5 py-1.5 text-slate-500">
                        {n.score_factor ? "评分细则" : "标题"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      {createTask?.status === "needs_login" && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-amber-200 bg-amber-50 p-4 text-xs text-amber-900">
          <span className="flex items-center gap-2">
            <AlertTriangle className="h-4 w-4 text-amber-600" />
            {createTask.error_message || `${site.toUpperCase()} 专用浏览器未登录，请先完成登录。`}
          </span>
          <button
            onClick={() => onOpenBrowser(site, site === "ecp" ? "external" : environment)}
            className="inline-flex items-center gap-1.5 rounded-lg bg-amber-600 px-3 py-1.5 font-medium text-white hover:bg-amber-700"
          >
            <Chrome className="h-3.5 w-3.5" />
            打开 {site.toUpperCase()} 浏览器登录
          </button>
        </div>
      )}

      {(createTask?.stage === "partial_failure" || createTask?.error_code === "partial_failure") && (
        <div className="rounded-2xl border-2 border-amber-400 bg-amber-50 p-4 text-xs text-amber-950">
          <div className="flex items-center gap-2 font-semibold text-amber-900">
            <ShieldAlert className="h-4 w-4 text-amber-600" />
            部分写入提醒（未自动重试或回滚）
          </div>
          <p className="mt-1">
            {createTask.error_message}
            {createTask.result.template_id && `（模板 ID：${createTask.result.template_id}）`}
            。请前往 {site.toUpperCase()} 模板管理页按模板 ID 人工核对。
          </p>
        </div>
      )}

      {createTask?.stage === "complete" && createTask.status === "succeeded" && (
        <div className="rounded-2xl border border-emerald-200 bg-emerald-50 p-4 text-xs text-emerald-900">
          <div className="flex items-center gap-2 font-semibold">
            <CheckCircle2 className="h-4 w-4 text-emerald-600" />
            详评模板创建成功！
            {createTask.result.template_id && (
              <span className="font-mono">模板 ID：{createTask.result.template_id}</span>
            )}
          </div>
        </div>
      )}
    </ToolWorkspaceLayout>
  );
}
