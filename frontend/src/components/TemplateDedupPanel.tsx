import { useEffect, useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Chrome,
  Download,
  FileSearch,
  FileText,
  Loader2,
  RefreshCw,
  Search,
  Upload,
} from "lucide-react";
import ToolWorkspaceLayout, { type LogEntry } from "./ToolWorkspaceLayout";

interface TemplateDedupPanelProps {
  onOpenBrowser: (site: "ecp" | "etp", environment: "external" | "internal") => void;
  onRelayToCreate: (sourceTaskId: string, filename: string) => void;
  onTaskFinished: () => void;
}

interface DedupArtifact {
  artifact_id: string;
  filename: string;
  download_url: string;
}

interface CandidateRow {
  selection_key: string;
  local_filename: string;
  name: string;
  version: string;
  template_type: string;
  category: string;
  template_id: string;
  similarity: number;
  reason: string;
}

interface DiffRow {
  kind_label: string;
  local_order: number | null;
  remote_order: number | null;
  field_label: string;
  local_value: string;
  remote_value: string;
}

interface WebReport {
  local_filename: string;
  website_name: string;
  version: string;
  template_id: string;
  status: string;
  local_count: number;
  remote_count: number;
  exact_count: number;
  difference_count: number;
  differences: DiffRow[];
  artifact_id?: string;
}

interface DedupTaskState {
  task_id: string;
  status: string;
  progress: number;
  error_code: string;
  error_message: string;
  stage: string;
  activity: string;
  can_retry: boolean;
  payload: {
    environment?: "external" | "internal";
    filenames?: string[];
  };
  result: {
    rows?: CandidateRow[];
    web_reports?: WebReport[];
    errors?: string[];
    zip_artifact_id?: string;
    parsed_files?: Array<{ filename?: string; item_count?: number }>;
  };
  artifacts: DedupArtifact[];
}

const DEDUP_MEMOS = [
  "操作顺序：上传本地 Word（.docx） → 按名称关键词或模板编码搜索线上已启用候选 → 勾选目标模板并执行差异对比。",
  "查重仅对比评审要素与描述供人工快速审核，不自动判定能否复用或新建。",
  "若对比发现存在实质差异或未找到匹配模板，可直接点击「用此 Word 去新建详评模板」一键接力到 10 号工具，无需重复上传。",
  "默认使用本地已缓存的线上模板库以提速；如果刚在 ETP 启用了新模板，请勾选「强制重新拉取最新模板库」。",
];

export default function TemplateDedupPanel({
  onOpenBrowser,
  onRelayToCreate,
  onTaskFinished,
}: TemplateDedupPanelProps) {
  const [environment, setEnvironment] = useState<"external" | "internal">("external");
  const [selectedFiles, setSelectedFiles] = useState<File[]>([]);
  const [uploading, setUploading] = useState(false);
  const [taskId, setTaskId] = useState<string | null>(null);
  const [task, setTask] = useState<DedupTaskState | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [localLogs, setLocalLogs] = useState<LogEntry[]>([]);

  const [searchMode, setSearchMode] = useState<"keyword" | "code">("keyword");
  const [query, setQuery] = useState("");
  const [forceRefresh, setForceRefresh] = useState(false);
  const [checkedKeys, setCheckedKeys] = useState<string[]>([]);
  const [submitting, setSubmitting] = useState(false);

  const appendLog = (message: string) => {
    const at = new Date().toTimeString().slice(0, 8);
    setLocalLogs((prev) => [{ at, message }, ...prev].slice(0, 80));
  };

  useEffect(() => {
    if (!taskId) return;
    let cancelled = false;
    let timer: number | undefined;
    let lastActivity = "";

    const poll = async () => {
      try {
        const res = await fetch(`/api/v1/template-dedup/tasks/${taskId}`);
        if (!res.ok) {
          if (!cancelled) setErrorMsg(`读取查重任务失败（HTTP ${res.status}）`);
          return;
        }
        const data: DedupTaskState = await res.json();
        if (cancelled) return;
        setTask(data);
        if (data.activity && data.activity !== lastActivity) {
          lastActivity = data.activity;
          appendLog(`[${data.progress}%] ${data.activity}`);
        }
        if (["queued", "claimed", "running"].includes(data.status)) {
          timer = window.setTimeout(poll, 1000);
        } else {
          if (data.status === "succeeded") {
            if (data.stage === "parsed") appendLog("本地 Word 解析完成，请输入关键词或编码搜索线上候选。");
            else if (data.stage === "candidates")
              appendLog(`候选模板检索完成，共返回 ${data.result.rows?.length ?? 0} 条记录。`);
            else if (data.stage === "complete") appendLog("差异对比/要素导出完成，可下载报告或一键接力新建。");
          } else if (data.status === "failed") {
            appendLog(`[失败] ${data.error_message || "任务执行失败"}`);
          }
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

  const handleUpload = async (e: React.FormEvent) => {
    e.preventDefault();
    if (selectedFiles.length === 0) {
      setErrorMsg("请先选择至少一个 .docx 格式的 Word 文件");
      return;
    }
    setUploading(true);
    setErrorMsg(null);
    setCheckedKeys([]);
    appendLog(`上传 ${selectedFiles.length} 个 Word 文件并开始解析...`);
    try {
      const fd = new FormData();
      fd.append("environment", environment);
      selectedFiles.forEach((f) => fd.append("files", f));
      const res = await fetch("/api/v1/template-dedup/upload", {
        method: "POST",
        body: fd,
      });
      const data = await res.json();
      if (!res.ok) {
        setErrorMsg(data.detail || "上传 Word 失败");
        appendLog(`[失败] ${data.detail || "上传 Word 失败"}`);
      } else {
        setTaskId(data.task_id);
      }
    } catch {
      setErrorMsg("无法连接本机模板查重接口");
    } finally {
      setUploading(false);
    }
  };

  const handleSearch = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!taskId) return;
    setSubmitting(true);
    setErrorMsg(null);
    setCheckedKeys([]);
    appendLog(
      `[预检] 开始检索线上候选模板（模式：${searchMode === "code" ? "按编码" : "按关键词"}，查询：${query.trim() || "自动匹配"}）...`
    );
    try {
      const res = await fetch(`/api/v1/template-dedup/tasks/${taskId}/search`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          search_mode: searchMode,
          query: query.trim(),
          force_refresh: forceRefresh,
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        setErrorMsg(data.detail || "搜索候选模板失败");
      } else {
        setTask((prev) => (prev ? { ...prev, status: "running" } : prev));
        const current = taskId;
        setTaskId(null);
        setTimeout(() => setTaskId(current), 50);
      }
    } catch {
      setErrorMsg("搜索请求失败");
    } finally {
      setSubmitting(false);
    }
  };

  const handleSelectionAction = async (endpoint: "compare" | "export-elements") => {
    if (!taskId) return;
    if (checkedKeys.length === 0) {
      setErrorMsg("请先勾选至少一个候选模板");
      return;
    }
    setSubmitting(true);
    setErrorMsg(null);
    appendLog(
      endpoint === "compare"
        ? `开始精细对比已勾选的 ${checkedKeys.length} 个候选模板...`
        : `开始导出已勾选的 ${checkedKeys.length} 个模板评审要素...`
    );
    try {
      const res = await fetch(`/api/v1/template-dedup/tasks/${taskId}/${endpoint}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ selections: checkedKeys }),
      });
      const data = await res.json();
      if (!res.ok) {
        setErrorMsg(data.detail || "提交对比/导出任务失败");
      } else {
        const current = taskId;
        setTaskId(null);
        setTimeout(() => setTaskId(current), 50);
      }
    } catch {
      setErrorMsg("提交任务时发生网络错误");
    } finally {
      setSubmitting(false);
    }
  };

  const handleResume = async () => {
    if (!taskId) return;
    setSubmitting(true);
    setErrorMsg(null);
    try {
      const res = await fetch(`/api/v1/template-dedup/tasks/${taskId}/resume`, {
        method: "POST",
      });
      const data = await res.json();
      if (!res.ok) {
        setErrorMsg(data.detail || "继续执行失败");
      } else {
        const current = taskId;
        setTaskId(null);
        setTimeout(() => setTaskId(current), 50);
      }
    } catch {
      setErrorMsg("继续执行请求失败");
    } finally {
      setSubmitting(false);
    }
  };

  const toggleKey = (key: string) => {
    setCheckedKeys((prev) =>
      prev.includes(key) ? prev.filter((k) => k !== key) : [...prev, key]
    );
  };

  const isRunning =
    uploading || submitting || (task ? ["queued", "claimed", "running"].includes(task.status) : false);
  const currentStep = !task
    ? 0
    : task.stage === "parsed"
      ? 1
      : task.stage === "candidates"
        ? 2
        : task.stage === "complete"
          ? 3
          : 0;
  const firstFilename = task?.payload.filenames?.[0] || selectedFiles[0]?.name || "";
  const logStatus = !task
    ? isRunning
      ? "running"
      : "idle"
    : ["queued", "claimed", "running"].includes(task.status)
      ? "running"
      : task.status === "succeeded"
        ? "succeeded"
        : task.status === "needs_login"
          ? "needs_login"
          : "failed";

  return (
    <ToolWorkspaceLayout
      steps={["1 上传本地 Word", "2 搜索线上候选", "3 勾选并对比", "4 审核报告/接力"]}
      activeStep={currentStep}
      headerRight={
        task ? (
          <button
            onClick={() => {
              setTaskId(null);
              setTask(null);
              setSelectedFiles([]);
              setCheckedKeys([]);
              setErrorMsg(null);
              setLocalLogs([]);
            }}
            className="text-xs font-medium text-teal-700 hover:underline"
          >
            新建查重任务
          </button>
        ) : undefined
      }
      memos={DEDUP_MEMOS}
      logs={localLogs}
      logTitle="查重运行日志（最新在上）"
      logProgress={task ? task.progress : null}
      logStatus={logStatus}
      emptyLogHint="等待上传 Word。上传本地评审模板后，解析、检索和对比日志会实时显示在这里。"
    >
      {errorMsg && (
        <div className="flex items-center justify-between rounded-xl border border-rose-200 bg-rose-50 px-4 py-2.5 text-xs text-rose-800">
          <span>{errorMsg}</span>
          <button onClick={() => setErrorMsg(null)} className="font-medium underline">
            关闭
          </button>
        </div>
      )}

      {task?.status === "needs_login" && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-amber-200 bg-amber-50 p-4 text-xs text-amber-900">
          <div className="flex items-center gap-2">
            <AlertTriangle className="h-4 w-4 shrink-0 text-amber-600" />
            <span>{task.error_message || "ETP 登录已失效，请在原专用浏览器重新登录后点击继续执行。"}</span>
          </div>
          <div className="flex gap-2">
            <button
              onClick={() => onOpenBrowser("etp", task.payload.environment || environment)}
              className="inline-flex items-center gap-1.5 rounded-lg bg-amber-600 px-3 py-1.5 font-medium text-white hover:bg-amber-700"
            >
              <Chrome className="h-3.5 w-3.5" />
              打开 ETP 浏览器登录
            </button>
            {task.can_retry && (
              <button
                onClick={() => void handleResume()}
                className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3 py-1.5 font-medium text-white hover:bg-slate-800"
              >
                <RefreshCw className="h-3.5 w-3.5" />
                登录后继续执行
              </button>
            )}
          </div>
        </div>
      )}

      {task?.status === "failed" && (
        <div className="rounded-2xl border border-rose-200 bg-rose-50 p-4 text-xs text-rose-800">
          任务执行失败：{task.error_message || "未知错误"}
        </div>
      )}

      {isRunning && (
        <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs">
          <div className="flex items-center justify-between text-xs font-medium text-slate-700">
            <span className="flex items-center gap-2">
              <Loader2 className="h-4 w-4 animate-spin text-teal-600" />
              {task?.activity || "正在解析 Word 或从本机 ETP 浏览器读取已启用模板..."}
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

      {/* Step 1: Upload Word */}
      {!task && (
        <form
          onSubmit={handleUpload}
          className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs"
        >
          <h3 className="text-xs font-semibold text-teal-800">1 · 上传本地评审模板 Word（.docx）</h3>
          <p className="mt-1 text-xs text-slate-500">
            比对本地 Word 招标文件与 ETP 线上已启用详评模板，仅比较要素与描述供人工快速审核。
          </p>

          <div className="mt-4 grid grid-cols-1 gap-3 md:grid-cols-3">
            <div>
              <label className="mb-1 block text-[11px] font-medium text-slate-500">ETP 环境</label>
              <select
                value={environment}
                onChange={(e) => setEnvironment(e.target.value as "external" | "internal")}
                className="w-full rounded-xl border border-slate-200 bg-slate-50 px-2.5 py-2 text-xs text-slate-900 focus:border-teal-500 focus:bg-white focus:outline-none"
              >
                <option value="external">ETP 外网</option>
                <option value="internal">ETP 内网</option>
              </select>
            </div>
            <div className="md:col-span-2">
              <label className="mb-1 block text-[11px] font-medium text-slate-500">
                选择 Word 文件（可多选 .docx）
              </label>
              <label className="flex cursor-pointer items-center justify-between rounded-xl border border-dashed border-slate-300 bg-slate-50 px-3.5 py-2 text-xs text-slate-600 hover:border-teal-400 hover:bg-teal-50/40">
                <span className="flex items-center gap-2 truncate">
                  <Upload className="h-4 w-4 shrink-0 text-teal-600" />
                  {selectedFiles.length > 0
                    ? `已选 ${selectedFiles.length} 个文件：${selectedFiles.map((f) => f.name).join("、")}`
                    : "点击选择 .docx 文件"}
                </span>
                <input
                  type="file"
                  accept=".docx"
                  multiple
                  className="hidden"
                  onChange={(e) => setSelectedFiles(Array.from(e.target.files ?? []))}
                />
              </label>
            </div>
          </div>

          <div className="mt-4">
            <button
              type="submit"
              disabled={uploading || selectedFiles.length === 0}
              className="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-teal-600 px-5 py-2.5 text-xs font-semibold text-white transition hover:bg-teal-700 disabled:opacity-50"
            >
              {uploading ? <Loader2 className="h-4 w-4 animate-spin" /> : <FileSearch className="h-4 w-4" />}
              上传并解析本地模板
            </button>
          </div>
        </form>
      )}

      {/* Step 2: Search Online Templates */}
      {task && task.status === "succeeded" && task.stage === "parsed" && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-emerald-200 bg-emerald-50/50 p-4 text-xs">
            <div className="flex items-center gap-2 text-emerald-900">
              <CheckCircle2 className="h-4 w-4 text-emerald-600" />
              <span>Word 解析完成：{task.payload.filenames?.join("、")}</span>
            </div>
            {firstFilename && (
              <button
                onClick={() => onRelayToCreate(task.task_id, firstFilename)}
                className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3 py-1.5 font-medium text-white hover:bg-teal-700"
              >
                直接用此 Word 去新建详评模板
                <ArrowRight className="h-3.5 w-3.5" />
              </button>
            )}
          </div>

          <form
            onSubmit={handleSearch}
            className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs"
          >
            <h3 className="text-xs font-semibold text-teal-800">2 · 搜索 ETP 线上已启用候选模板</h3>
            <div className="mt-3 grid grid-cols-1 gap-3 md:grid-cols-12">
              <div className="md:col-span-4">
                <select
                  value={searchMode}
                  onChange={(e) => setSearchMode(e.target.value as "keyword" | "code")}
                  className="w-full rounded-xl border border-slate-200 bg-slate-50 px-2.5 py-2 text-xs text-slate-900"
                >
                  <option value="keyword">按名称关键词搜索</option>
                  <option value="code">按模板编码精确搜索</option>
                </select>
              </div>
              <div className="md:col-span-5">
                <input
                  type="text"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder={
                    searchMode === "code"
                      ? "输入模板编码"
                      : "输入关键词（留空按文件名自动匹配）"
                  }
                  className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-900"
                />
              </div>
              <div className="md:col-span-3">
                <button
                  type="submit"
                  disabled={isRunning}
                  className="inline-flex w-full items-center justify-center gap-1.5 rounded-xl bg-teal-600 px-3 py-2 text-xs font-semibold text-white hover:bg-teal-700 disabled:opacity-50"
                >
                  <Search className="h-3.5 w-3.5" />
                  搜索候选
                </button>
              </div>
            </div>
            <label className="mt-3 inline-flex cursor-pointer items-center gap-2 text-xs text-slate-600">
              <input
                type="checkbox"
                checked={forceRefresh}
                onChange={(e) => setForceRefresh(e.target.checked)}
                className="accent-teal-600"
              />
              强制从 ETP 重新拉取最新模板库（忽略本地缓存）
            </label>
          </form>
        </div>
      )}

      {/* Step 3: Select Candidates */}
      {task && task.status === "succeeded" && task.stage === "candidates" && (
        <div className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-xs">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 px-4 py-3">
            <div>
              <h3 className="text-xs font-semibold text-slate-900">
                候选模板列表（共 {task.result.rows?.length ?? 0} 条，已勾选 {checkedKeys.length} 条）
              </h3>
            </div>
            <div className="flex flex-wrap gap-2">
              {firstFilename && (
                <button
                  onClick={() => onRelayToCreate(task.task_id, firstFilename)}
                  className="inline-flex items-center gap-1 rounded-xl border border-teal-300 bg-teal-50 px-2.5 py-1.5 text-xs font-semibold text-teal-800 hover:bg-teal-100"
                >
                  用此 Word 新建
                  <ArrowRight className="h-3 w-3" />
                </button>
              )}
              <button
                disabled={checkedKeys.length === 0 || isRunning}
                onClick={() => void handleSelectionAction("export-elements")}
                className="rounded-xl border border-sky-300 bg-sky-50 px-3 py-1.5 text-xs font-semibold text-sky-800 hover:bg-sky-100 disabled:opacity-50"
              >
                仅导出要素
              </button>
              <button
                disabled={checkedKeys.length === 0 || isRunning}
                onClick={() => void handleSelectionAction("compare")}
                className="rounded-xl bg-teal-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-teal-700 disabled:opacity-50"
              >
                对比所选模板
              </button>
            </div>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-50 font-semibold text-slate-500">
                <tr>
                  <th className="w-9 px-3 py-2">选</th>
                  <th className="px-2.5 py-2">线上模板名称</th>
                  <th className="px-2.5 py-2">版本</th>
                  <th className="px-2.5 py-2">编码</th>
                  <th className="px-2.5 py-2">相似度</th>
                  <th className="px-2.5 py-2">匹配原因</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {(task.result.rows ?? []).length === 0 ? (
                  <tr>
                    <td colSpan={6} className="px-4 py-8 text-center text-slate-500">
                      未找到候选模板，可直接点击上方「用此 Word 新建」。
                    </td>
                  </tr>
                ) : (
                  (task.result.rows ?? []).map((row) => (
                    <tr
                      key={row.selection_key}
                      onClick={() => toggleKey(row.selection_key)}
                      className="cursor-pointer hover:bg-teal-50/40"
                    >
                      <td className="px-3 py-2">
                        <input
                          type="checkbox"
                          checked={checkedKeys.includes(row.selection_key)}
                          onChange={() => toggleKey(row.selection_key)}
                          onClick={(e) => e.stopPropagation()}
                          className="accent-teal-600"
                        />
                      </td>
                      <td className="px-2.5 py-2 font-medium text-slate-900">
                        <div>{row.name}</div>
                        <div className="text-[11px] text-slate-400">
                          {row.template_type} · {row.category}
                        </div>
                      </td>
                      <td className="px-2.5 py-2 font-mono text-slate-600">{row.version}</td>
                      <td className="px-2.5 py-2 font-mono text-slate-500">{row.template_id}</td>
                      <td className="px-2.5 py-2 font-mono font-semibold text-teal-700">
                        {Number(row.similarity || 0).toFixed(1)}%
                      </td>
                      <td className="px-2.5 py-2 text-slate-500">{row.reason}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Step 4: Comparison Reports + Word Relay */}
      {task && task.status === "succeeded" && task.stage === "complete" && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-emerald-200 bg-white p-4 shadow-xs">
            <div>
              <h3 className="text-xs font-semibold text-slate-900">
                查重/导出报告已生成（人工审核最终判定）
              </h3>
              <p className="mt-0.5 text-xs text-slate-500">
                需要新建模板时可一键将同一份 Word 接力至「10 新建详评模板」。
              </p>
            </div>
            <div className="flex flex-wrap gap-2">
              {firstFilename && (
                <button
                  onClick={() => onRelayToCreate(task.task_id, firstFilename)}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-slate-900 px-3 py-2 text-xs font-semibold text-white hover:bg-teal-700"
                >
                  <FileText className="h-3.5 w-3.5" />
                  接力去新建模板
                  <ArrowRight className="h-3.5 w-3.5" />
                </button>
              )}
              {task.result.zip_artifact_id && (
                <a
                  href={`/api/v1/template-dedup/artifacts/${task.result.zip_artifact_id}/download`}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-3 py-2 text-xs font-semibold text-white hover:bg-emerald-700"
                >
                  <Download className="h-3.5 w-3.5" />
                  下载全部 ZIP
                </a>
              )}
            </div>
          </div>

          {(task.result.web_reports ?? []).map((rep, idx) => (
            <div key={idx} className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <div className="text-[11px] text-slate-400">{rep.local_filename}</div>
                  <h4 className="text-xs font-semibold text-slate-900">{rep.website_name}</h4>
                  <p className="text-[11px] text-slate-500">
                    版本 {rep.version} · 模板 ID {rep.template_id}
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  <span
                    className={`rounded-full border px-2 py-0.5 text-[11px] font-semibold ${
                      rep.status === "完全一致"
                        ? "border-emerald-200 bg-emerald-50 text-emerald-700"
                        : "border-amber-200 bg-amber-50 text-amber-800"
                    }`}
                  >
                    {rep.status}
                  </span>
                  {rep.artifact_id && (
                    <a
                      href={`/api/v1/template-dedup/artifacts/${rep.artifact_id}/download`}
                      className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100"
                    >
                      <Download className="h-3.5 w-3.5" />
                      对比报告.xlsx
                    </a>
                  )}
                </div>
              </div>

              <div className="mt-3 grid grid-cols-4 gap-2">
                <div className="rounded-xl bg-slate-50 p-2 text-xs">
                  <div className="text-[11px] text-slate-400">本地项</div>
                  <div className="font-semibold text-slate-900">{rep.local_count}</div>
                </div>
                <div className="rounded-xl bg-slate-50 p-2 text-xs">
                  <div className="text-[11px] text-slate-400">网站项</div>
                  <div className="font-semibold text-slate-900">{rep.remote_count}</div>
                </div>
                <div className="rounded-xl bg-slate-50 p-2 text-xs">
                  <div className="text-[11px] text-slate-400">一致项</div>
                  <div className="font-semibold text-emerald-700">{rep.exact_count}</div>
                </div>
                <div className="rounded-xl bg-slate-50 p-2 text-xs">
                  <div className="text-[11px] text-slate-400">差异项</div>
                  <div className="font-semibold text-amber-700">{rep.difference_count}</div>
                </div>
              </div>

              {rep.differences?.length > 0 && (
                <div className="mt-3 overflow-x-auto rounded-xl border border-slate-100">
                  <table className="w-full text-left text-xs">
                    <thead className="bg-slate-50 font-semibold text-slate-500">
                      <tr>
                        <th className="px-2.5 py-1.5">差异</th>
                        <th className="px-2.5 py-1.5">字段</th>
                        <th className="px-2.5 py-1.5">本地内容</th>
                        <th className="px-2.5 py-1.5">网站内容</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {rep.differences.map((d, di) => (
                        <tr key={di} className="hover:bg-slate-50/60">
                          <td className="px-2.5 py-1.5 font-medium text-amber-800">{d.kind_label}</td>
                          <td className="px-2.5 py-1.5">{d.field_label}</td>
                          <td className="px-2.5 py-1.5 text-slate-700">{d.local_value || "—"}</td>
                          <td className="px-2.5 py-1.5 text-slate-700">{d.remote_value || "—"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          ))}

          {task.artifacts.length > 0 && (
            <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs">
              <div className="mb-2 text-xs font-semibold text-slate-700">全部导出文件</div>
              <div className="flex flex-wrap gap-2">
                {task.artifacts.map((a) => (
                  <a
                    key={a.artifact_id}
                    href={a.download_url}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-slate-50 px-3 py-1.5 text-xs font-medium text-slate-700 hover:border-teal-300 hover:bg-teal-50"
                  >
                    <Download className="h-3.5 w-3.5 text-teal-600" />
                    {a.filename}
                  </a>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </ToolWorkspaceLayout>
  );
}
