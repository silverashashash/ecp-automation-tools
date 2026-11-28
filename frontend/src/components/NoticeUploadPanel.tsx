import { useEffect, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Chrome,
  Download,
  FileSpreadsheet,
  Loader2,
  Play,
  ShieldAlert,
  Upload,
} from "lucide-react";
import type { LockedProject, ToolSiteProps } from "../types";
import ToolWorkspaceLayout, { type LogEntry } from "./ToolWorkspaceLayout";

interface NoticeUploadPanelProps extends ToolSiteProps {
  lockedProject: LockedProject | null;
  onOpenBrowser: (site: "ecp" | "etp", environment: "external" | "internal") => void;
}

interface NoticePreviewRow {
  subbid_name: string;
  pkg_name: string;
  status: string;
  attachment: string;
  org_name: string;
}

interface TemplateResponse {
  project_name: string;
  total_notices: number;
  ready_notices: number;
  filtered_notices: number;
  template_file: { file_id: string; filename: string; download_url: string };
  preview: NoticePreviewRow[];
}

interface UploadJobState {
  job_id: string;
  status: "running" | "succeeded" | "failed";
  progress: number;
  logs: Array<{ at: string; message: string }>;
  error: string;
  summary: { ok: number; fail: number; skip: number };
}

const NOTICE_UPLOAD_MEMOS = [
  "操作顺序：选择站点与采购类型 → 填项目编号点【生成映射表模板】 → 填入本机 PDF/Word 附件路径 → 上传并点【确认批量上传】。",
  "ECP 映射表列出查询页内的全部状态，ETP 映射表只列出「已生成」。两站都只允许给「已生成」的通知书上传附件。",
  "映射表第 3 列「附件文件路径」请填写本机文件的完整绝对路径；留空的行会自动跳过。",
  "每条附件上传并关联成功后，程序都会自动回查一次通知书列表确认线上已挂载对应文件名。",
];

export default function NoticeUploadPanel({
  site,
  environment,
  onSiteChange,
  lockedProject,
  onOpenBrowser,
}: NoticeUploadPanelProps) {
  const [procurementType, setProcurementType] = useState<"tender" | "non_tender">(
    lockedProject?.procurement_type?.includes("非招") ? "non_tender" : "tender"
  );
  const [projectCode, setProjectCode] = useState(lockedProject?.project_code ?? "");

  const [generating, setGenerating] = useState(false);
  const [templateInfo, setTemplateInfo] = useState<TemplateResponse | null>(null);

  const [mappingFile, setMappingFile] = useState<File | null>(null);
  const [uploading, setUploading] = useState(false);
  const [jobId, setJobId] = useState<string | null>(null);
  const [job, setJob] = useState<UploadJobState | null>(null);
  const [localLogs, setLocalLogs] = useState<LogEntry[]>([]);
  const [errorInfo, setErrorInfo] = useState<{ code?: string; message: string } | null>(null);

  useEffect(() => {
    if (!jobId) return;
    let cancelled = false;
    let timer: number | undefined;
    const poll = async () => {
      try {
        const res = await fetch(`/api/v1/notice-upload/jobs/${jobId}`);
        if (!res.ok) return;
        const data: UploadJobState = await res.json();
        if (cancelled) return;
        setJob(data);
        if (data.status === "running") {
          timer = window.setTimeout(poll, 900);
        } else {
          setUploading(false);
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
  }, [jobId]);

  const appendLocalLog = (message: string) => {
    const at = new Date().toTimeString().slice(0, 8);
    setLocalLogs((prev) => [{ at, message }, ...prev].slice(0, 50));
  };

  const handleGenerate = async () => {
    const code = projectCode.trim();
    if (!code) {
      setErrorInfo({ message: "请先填写项目编号！" });
      return;
    }
    setGenerating(true);
    setErrorInfo(null);
    setTemplateInfo(null);
    appendLocalLog(`[预检] 正在查询项目 ${code} 的中标通知书...`);
    try {
      const res = await fetch("/api/v1/notice-upload/generate-template", {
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
        const detail =
          typeof data.detail === "object"
            ? data.detail
            : { message: String(data.detail || "生成失败") };
        setErrorInfo(detail);
        appendLocalLog(`[失败] ${detail.message}`);
      } else {
        setTemplateInfo(data);
        appendLocalLog(
          `映射表生成成功：共 ${data.total_notices} 条通知书，其中「已生成」可上传 ${data.ready_notices} 条。`
        );
      }
    } catch {
      setErrorInfo({ message: "连接本机通知书接口失败" });
      appendLocalLog("[失败] 连接本机通知书接口失败");
    } finally {
      setGenerating(false);
    }
  };

  const handleExecute = async (e: React.FormEvent) => {
    e.preventDefault();
    const code = projectCode.trim();
    if (!code || !mappingFile) {
      setErrorInfo({ message: "请填写项目编号并上传已填好本机文件路径的映射表！" });
      return;
    }
    setUploading(true);
    setErrorInfo(null);
    setJob(null);
    try {
      const fd = new FormData();
      fd.append("site", site);
      fd.append("environment", site === "ecp" ? "external" : environment);
      fd.append("procurement_type", procurementType);
      fd.append("project_code", code);
      fd.append("mapping_file", mappingFile);
      const res = await fetch("/api/v1/notice-upload/execute", {
        method: "POST",
        body: fd,
      });
      const data = await res.json();
      if (!res.ok) {
        const detail =
          typeof data.detail === "object"
            ? data.detail
            : { message: String(data.detail || "上传启动失败") };
        setErrorInfo(detail);
        setUploading(false);
      } else {
        setJobId(data.job_id);
      }
    } catch {
      setErrorInfo({ message: "提交上传任务失败" });
      setUploading(false);
    }
  };

  const displayLogs: LogEntry[] = job
    ? job.logs.map((entry) => ({ at: entry.at.slice(11), message: entry.message }))
    : localLogs;

  return (
    <ToolWorkspaceLayout
      steps={["1 生成通知书映射表", "2 填写本机附件路径", "3 批量上传并回查核实"]}
      activeStep={job ? 2 : templateInfo ? 1 : 0}
      headerNote="仅状态为「已生成」的通知书可上传；写后自动回查"
      memos={NOTICE_UPLOAD_MEMOS}
      logs={displayLogs}
      logTitle="上传与回查日志（最新在上）"
      logProgress={job ? job.progress : null}
      logStatus={job?.status ?? (generating ? "running" : "idle")}
      emptyLogHint="等待执行操作。点击左侧【生成映射表模板】或【确认批量上传】后，进度与回查记录会显示在这里。"
    >
      {errorInfo && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs text-amber-900">
          <span className="flex items-center gap-2">
            <AlertTriangle className="h-4 w-4 shrink-0 text-amber-600" />
            {errorInfo.message}
          </span>
          {errorInfo.code === "needs_login" && (
            <button
              onClick={() => onOpenBrowser(site, site === "ecp" ? "external" : environment)}
              className="inline-flex items-center gap-1 rounded-lg bg-amber-600 px-3 py-1.5 font-medium text-white hover:bg-amber-700"
            >
              <Chrome className="h-3.5 w-3.5" />
              打开专用浏览器登录
            </button>
          )}
        </div>
      )}

      {/* Step 1: Query & Generate Mapping Template */}
      <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs">
        <h3 className="text-xs font-semibold text-teal-800">1 · 生成通知书附件映射表（只读）</h3>
        <div className="mt-3 grid grid-cols-1 gap-3 md:grid-cols-3">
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
          <div>
            <label className="mb-1 block text-[11px] font-medium text-slate-500">采购类型</label>
            <select
              value={procurementType}
              onChange={(e) => setProcurementType(e.target.value as "tender" | "non_tender")}
              className="w-full rounded-xl border border-slate-200 bg-slate-50 px-2.5 py-2 text-xs text-slate-900"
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
              placeholder="输入项目编号"
              className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-900"
            />
          </div>
        </div>

        <div className="mt-3">
          <button
            type="button"
            disabled={generating || uploading || !projectCode.trim()}
            onClick={() => void handleGenerate()}
            className="inline-flex w-full items-center justify-center gap-1.5 rounded-xl bg-slate-900 px-4 py-2.5 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
          >
            {generating ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <FileSpreadsheet className="h-3.5 w-3.5" />
            )}
            生成映射表模板
          </button>
        </div>

        {templateInfo && (
          <div className="mt-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-emerald-200 bg-emerald-50/60 p-3.5 text-xs">
              <div className="text-emerald-950">
                <strong>{templateInfo.project_name}</strong> 当前查询页共 {templateInfo.total_notices} 条通知书，
                映射表已导出 {templateInfo.total_notices - templateInfo.filtered_notices} 条，
                其中「已生成」可上传 <strong>{templateInfo.ready_notices}</strong> 条。
              </div>
              <a
                href={templateInfo.template_file.download_url}
                className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3.5 py-1.5 font-semibold text-white hover:bg-emerald-700"
              >
                <Download className="h-3.5 w-3.5" />
                下载 {templateInfo.template_file.filename}
              </a>
            </div>

            {templateInfo.preview.length > 0 && (
              <div className="max-h-56 overflow-y-auto rounded-xl border border-slate-100">
                <table className="w-full text-left text-xs">
                  <thead className="sticky top-0 bg-slate-50 font-semibold text-slate-500">
                    <tr>
                      <th className="px-3 py-2">分标名称</th>
                      <th className="px-3 py-2">分包名称</th>
                      <th className="px-3 py-2">当前状态</th>
                      <th className="px-3 py-2">已有附件</th>
                      <th className="px-3 py-2">中标单位</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {templateInfo.preview.map((r, i) => (
                      <tr key={i}>
                        <td className="px-3 py-1.5 font-medium text-slate-800">{r.subbid_name}</td>
                        <td className="px-3 py-1.5">{r.pkg_name}</td>
                        <td className="px-3 py-1.5">{r.status}</td>
                        <td className="px-3 py-1.5 text-slate-600">{r.attachment || "—"}</td>
                        <td className="px-3 py-1.5 text-slate-600">{r.org_name}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}
      </section>

      {/* Step 2: Upload Filled Mapping Table & Execute */}
      <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs">
        <h3 className="text-xs font-semibold text-teal-800">2 · 上传映射表并执行批量上传关联</h3>
        <p className="mt-1 text-xs text-slate-500">
          在映射表第 3 列「附件文件路径」填入本机 PDF/Word 绝对路径后上传；系统将逐条上传、关联并回查确认。
        </p>
        <form onSubmit={handleExecute} className="mt-3 space-y-3">
          <label className="flex cursor-pointer items-center gap-2 rounded-xl border border-dashed border-slate-300 bg-slate-50 px-3.5 py-2.5 text-xs text-slate-600 hover:border-teal-400">
            <Upload className="h-4 w-4 shrink-0 text-teal-600" />
            <span className="truncate">
              {mappingFile ? mappingFile.name : "选择已填好本机附件路径的映射表 (.xlsx / .xls)"}
            </span>
            <input
              type="file"
              accept=".xlsx,.xls"
              className="hidden"
              onChange={(e) => setMappingFile(e.target.files?.[0] ?? null)}
            />
          </label>
          <button
            type="submit"
            disabled={uploading || !mappingFile || !projectCode.trim()}
            className="inline-flex w-full items-center justify-center gap-1.5 rounded-xl bg-teal-600 px-5 py-2.5 text-xs font-semibold text-white hover:bg-teal-700 disabled:opacity-50"
          >
            {uploading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
            确认批量上传
          </button>
        </form>
      </section>

      {job?.status === "succeeded" && (
        <div className="flex items-center gap-2 rounded-2xl border border-emerald-200 bg-emerald-50 p-4 text-xs font-semibold text-emerald-900">
          <CheckCircle2 className="h-4 w-4 text-emerald-600" />
          批量处理完成：回查成功 {job.summary.ok} 条 · 失败 {job.summary.fail} 条 · 跳过 {job.summary.skip} 条
        </div>
      )}
      {job?.status === "failed" && (
        <div className="flex items-center gap-2 rounded-2xl border border-rose-200 bg-rose-50 p-4 text-xs text-rose-800">
          <ShieldAlert className="h-4 w-4 shrink-0 text-rose-600" />
          任务中止：{job.error}
        </div>
      )}
    </ToolWorkspaceLayout>
  );
}
