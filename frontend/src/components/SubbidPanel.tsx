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
  Settings2,
  Upload,
} from "lucide-react";
import type { LockedProject, ToolSiteProps } from "../types";
import ToolWorkspaceLayout, { type LogEntry } from "./ToolWorkspaceLayout";

interface SubbidPanelProps extends ToolSiteProps {
  lockedProject: LockedProject | null;
  onOpenBrowser: (site: "ecp" | "etp", environment: "external" | "internal") => void;
  onTaskFinished: () => void;
}

interface UploadedFile {
  file_id: string;
  filename: string;
  download_url: string;
}

interface ConfigFieldDef {
  label: string;
  field: string;
  options: Array<{ label: string; code: number }>;
  default_label: string;
  default_code: number;
}

interface ConfigOptionsPayload {
  site: "etp" | "ecp";
  fields: ConfigFieldDef[];
  price_mode_normal: string[];
  price_mode_framework: string[];
  default_config: Record<string, number>;
}

interface SubbidJobState {
  job_id: string;
  action: string;
  dry_run: boolean;
  status: "running" | "succeeded" | "failed" | "needs_login";
  progress: number;
  logs: Array<{ at: string; message: string }>;
  error: string;
  needs_login: boolean;
  material_file: UploadedFile | null;
  validation_file: UploadedFile | null;
  summary: Record<string, unknown>;
}

type ActionTab = "assign" | "package" | "config";

const SUBBID_MEMOS = [
  "操作顺序：选择环境/采购类型并填项目编号 → 导入需求一览表生成物料表 → 依次完成分标分配、自动分包、配置包。",
  "写入前建议先点「仅预检（不写入）」，确认匹配无冲突后再正式写入；写入后会自动重拉全量物资读回核实。",
  "同一分标的包号必须从「包1」开始连续，若缺少任意中间包号，系统将整次拦截、零写入。",
  "系统已有的多余分包会显示在预检日志里。",
];

export default function SubbidPanel({
  site,
  environment,
  onSiteChange,
  lockedProject,
  onOpenBrowser,
  onTaskFinished,
}: SubbidPanelProps) {
  const [procurementType, setProcurementType] = useState<"tender" | "non_tender">(
    lockedProject?.procurement_type?.includes("非招") ? "non_tender" : "tender"
  );
  const [projectCode, setProjectCode] = useState(lockedProject?.project_code ?? "");
  const [sourceMode, setSourceMode] = useState<"demand" | "blank">("demand");

  const [demandFile, setDemandFile] = useState<UploadedFile | null>(null);
  const [materialFile, setMaterialFile] = useState<UploadedFile | null>(null);
  const [validationFile, setValidationFile] = useState<UploadedFile | null>(null);
  const [uploadingKind, setUploadingKind] = useState<"demand" | "material" | null>(null);

  const [activeTab, setActiveTab] = useState<ActionTab>("assign");
  const [configMeta, setConfigMeta] = useState<ConfigOptionsPayload | null>(null);
  const [pkgConfig, setPkgConfig] = useState<Record<string, number | null>>({});

  const [jobId, setJobId] = useState<string | null>(null);
  const [job, setJob] = useState<SubbidJobState | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    setConfigMeta(null);
    setPkgConfig({});
    fetch(`/api/v1/subbid/config-options?site=${site}`)
      .then((r) => {
        if (!r.ok) throw new Error();
        return r.json();
      })
      .then((data: ConfigOptionsPayload) => {
        if (!active || data.site !== site) return;
        setConfigMeta(data);
        setPkgConfig({ ...data.default_config });
      })
      .catch(() => {
        if (active) setFormError(`无法读取 ${site.toUpperCase()} 的包配置选项`);
      });
    return () => { active = false; };
  }, [site]);

  useEffect(() => {
    if (!jobId) return;
    let cancelled = false;
    let timer: number | undefined;

    const poll = async () => {
      try {
        const res = await fetch(`/api/v1/subbid/jobs/${jobId}`);
        if (!res.ok) {
          if (!cancelled) setFormError(`读取任务状态失败（HTTP ${res.status}）`);
          return;
        }
        const data: SubbidJobState = await res.json();
        if (cancelled) return;
        setJob(data);
        if (data.material_file) setMaterialFile(data.material_file);
        if (data.validation_file) setValidationFile(data.validation_file);
        if (data.status === "running") {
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
  }, [jobId, onTaskFinished]);

  const handleUpload = async (kind: "demand" | "material", file: File | undefined) => {
    if (!file) return;
    setUploadingKind(kind);
    setFormError(null);
    try {
      const fd = new FormData();
      fd.append("file", file);
      const res = await fetch(`/api/v1/subbid/upload?kind=${kind}`, {
        method: "POST",
        body: fd,
      });
      const data = await res.json();
      if (!res.ok) {
        setFormError(data.detail || "文件上传失败");
      } else if (kind === "demand") {
        setDemandFile(data);
      } else {
        setMaterialFile(data);
      }
    } catch {
      setFormError("上传文件时发生网络错误");
    } finally {
      setUploadingKind(null);
    }
  };

  const triggerAction = async (
    action: "generate" | "validate_demand" | "assign" | "package" | "config",
    dryRun: boolean = true
  ) => {
    const code = projectCode.trim();
    const offlineImport = site === "ecp" && action === "generate" && sourceMode === "demand";
    if (!code && !offlineImport) {
      setFormError("请先填写项目编号！");
      return;
    }
    if (action === "generate" && sourceMode === "demand" && !demandFile) {
      setFormError("请先上传需求一览表，或切换为“不导入，生成空白待填表”。");
      return;
    }
    if (action === "validate_demand" && !demandFile) {
      setFormError("请先上传需求一览表！");
      return;
    }
    if (["assign", "package", "config"].includes(action) && !materialFile) {
      setFormError("请先生成或上传物料分标表！");
      return;
    }
    if (action === "config" && configMeta?.site !== site) {
      setFormError("本站点的包配置选项尚未加载。");
      return;
    }
    if (action === "config" && !pkgConfig.priceMode) {
      setFormError("切换“是否框架采购”后，请重新选择“报价方式”再执行。");
      return;
    }

    setSubmitting(true);
    setFormError(null);
    try {
      const res = await fetch("/api/v1/subbid/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          site,
          action,
          environment: site === "ecp" ? "external" : environment,
          procurement_type: procurementType,
          project_code: code,
          source_mode: sourceMode,
          demand_file_id: demandFile?.file_id ?? "",
          material_file_id: materialFile?.file_id ?? "",
          dry_run: dryRun,
          pkg_config: action === "config" ? pkgConfig : null,
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        setFormError(data.detail || "启动任务失败");
      } else {
        if (site === "ecp" && (action === "generate" || action === "validate_demand")) {
          setValidationFile(null);
          if (action === "generate") setMaterialFile(null);
        }
        setJobId(data.job_id);
      }
    } catch {
      setFormError("无法连接本机 12 分标分包后端接口");
    } finally {
      setSubmitting(false);
    }
  };

  const handleConfigChange = (field: string, code: number | null) => {
    setPkgConfig((prev) => {
      const next = { ...prev, [field]: code };
      if (field === "visPurprjFlagPkg") {
        next.priceMode = null;
      }
      return next;
    });
  };

  const isRunning = submitting || job?.status === "running";
  const isFramework = pkgConfig.visPurprjFlagPkg === 100038012;
  const activeStep = activeTab === "assign" ? 2 : activeTab === "package" ? 3 : 4;

  const formattedLogs: LogEntry[] = (job?.logs ?? []).map((entry) => ({
    at: entry.at.slice(11),
    message: entry.message,
  }));

  return (
    <ToolWorkspaceLayout
      steps={["1 项目与数据", "2 生成与校验", "3 分标分配", "4 自动分包", "5 配置包"]}
      activeStep={activeStep}
      headerNote="写入前建议先「仅预检」；同一分标包号须从包1连续"
      memos={SUBBID_MEMOS}
      logs={formattedLogs}
      logTitle="运行日志（最新在上 · 实时读回核实）"
      logProgress={job ? job.progress : null}
      logStatus={job?.status ?? "idle"}
      emptyLogHint="等待执行操作。完成左侧任意步骤后，实时进度与读回核实日志会显示在这里。"
    >
      {formError && (
        <div className="flex items-center justify-between rounded-xl border border-rose-200 bg-rose-50 px-4 py-2.5 text-xs text-rose-800">
          <span>{formError}</span>
          <button onClick={() => setFormError(null)} className="font-medium underline">
            关闭
          </button>
        </div>
      )}

      {job?.needs_login && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs text-amber-900">
          <div className="flex items-center gap-2">
            <AlertTriangle className="h-4 w-4 shrink-0 text-amber-600" />
            <span>{job.error || `${site.toUpperCase()} 专用浏览器未登录或已失效，请先完成登录。`}</span>
          </div>
          <button
            onClick={() => onOpenBrowser(site, site === "ecp" ? "external" : environment)}
            className="inline-flex items-center gap-1.5 rounded-lg bg-amber-600 px-3 py-1.5 font-medium text-white hover:bg-amber-700"
          >
            <Chrome className="h-3.5 w-3.5" />
            打开本机 {site.toUpperCase()} 浏览器
          </button>
        </div>
      )}

      {/* Card 1: Project & Source Mode */}
      <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs">
        <h3 className="text-xs font-semibold text-teal-800">1 · 选择项目与数据来源</h3>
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
              placeholder={site === "ecp" && sourceMode === "demand" ? "在线核对和分标分包时填写" : "填写项目编号"}
              className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-900 focus:border-teal-500 focus:bg-white focus:outline-none"
            />
          </div>
        </div>

        <div className="mt-3 grid grid-cols-1 gap-2 md:grid-cols-2">
          <label
            className={`flex cursor-pointer items-start gap-2 rounded-xl border p-2.5 text-xs transition ${
              sourceMode === "demand"
                ? "border-teal-500 bg-teal-50/50"
                : "border-slate-200 hover:bg-slate-50"
            }`}
          >
            <input
              type="radio"
              checked={sourceMode === "demand"}
              onChange={() => setSourceMode("demand")}
              className="mt-0.5 accent-teal-600"
            />
            <div>
              <div className="font-semibold text-slate-800">导入需求一览表（推荐）</div>
              <div className="text-[11px] text-slate-500">
                {site === "ecp"
                  ? "先离线生成标准表。已登录并填写项目编号时会自动核对，也可稍后点击「仅校验需求一览表」。"
                  : "自动识别表头、匹配分标与包号，生成后自动校验"}
              </div>
            </div>
          </label>
          <label
            className={`flex cursor-pointer items-start gap-2 rounded-xl border p-2.5 text-xs transition ${
              sourceMode === "blank"
                ? "border-teal-500 bg-teal-50/50"
                : "border-slate-200 hover:bg-slate-50"
            }`}
          >
            <input
              type="radio"
              checked={sourceMode === "blank"}
              onChange={() => setSourceMode("blank")}
              className="mt-0.5 accent-teal-600"
            />
            <div>
              <div className="font-semibold text-slate-800">不导入，生成空白待填表</div>
              <div className="text-[11px] text-slate-500">保留原流程，由人工填写分标和包号后回传</div>
            </div>
          </label>
        </div>

        <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-dashed border-slate-300 bg-slate-50/70 px-3 py-2 text-xs">
          <div className="flex min-w-0 items-center gap-2 text-slate-600">
            <FileSpreadsheet className="h-4 w-4 shrink-0 text-teal-600" />
            <span className="truncate">
              {demandFile
                ? `已上传需求表：${demandFile.filename}`
                : "需求一览表（支持别名：分包名称、采购申请号、技术规范书编码等）"}
            </span>
          </div>
          <label className="inline-flex shrink-0 cursor-pointer items-center gap-1.5 rounded-lg border border-teal-300 bg-white px-2.5 py-1 text-xs font-medium text-teal-800 hover:bg-teal-50">
            {uploadingKind === "demand" ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Upload className="h-3.5 w-3.5" />
            )}
            选择需求表
            <input
              type="file"
              accept=".xlsx,.xls"
              className="hidden"
              onChange={(e) => void handleUpload("demand", e.target.files?.[0])}
            />
          </label>
        </div>
      </section>

      {/* Card 2: Generate & Validate */}
      <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs">
        <h3 className="text-xs font-semibold text-teal-800">2 · 生成与校验</h3>
        <div className="mt-3 grid grid-cols-1 gap-2.5 md:grid-cols-3">
          <button
            disabled={isRunning}
            onClick={() => void triggerAction("generate", true)}
            className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-slate-900 px-4 py-2.5 text-xs font-semibold text-white transition hover:bg-slate-800 disabled:opacity-50 md:col-span-2"
          >
            {isRunning && job?.action === "generate" ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Play className="h-3.5 w-3.5" />
            )}
            生成物料分标表{sourceMode === "demand" ? "（并自动校验）" : ""}
          </button>
          <button
            disabled={isRunning}
            onClick={() => void triggerAction("validate_demand", true)}
            className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-sky-300 bg-sky-50 px-3 py-2.5 text-xs font-semibold text-sky-800 transition hover:bg-sky-100 disabled:opacity-50"
          >
            {isRunning && job?.action === "validate_demand" ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Search className="h-3.5 w-3.5" />
            )}
            仅校验需求一览表
          </button>
        </div>

        <div className="mt-3 grid grid-cols-1 gap-2 md:grid-cols-2">
          <div className="flex items-center justify-between rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs">
            <div className="min-w-0">
              <div className="text-[11px] text-slate-400">当前物料分标表（步骤 3–5 输入）</div>
              <div className="truncate font-medium text-slate-800">
                {materialFile ? materialFile.filename : "尚未生成或上传"}
              </div>
            </div>
            <div className="flex shrink-0 items-center gap-1.5">
              {materialFile && (
                <a
                  href={materialFile.download_url}
                  title="下载物料分标表"
                  className="rounded-lg bg-emerald-600 p-1.5 text-white hover:bg-emerald-700"
                >
                  <Download className="h-3.5 w-3.5" />
                </a>
              )}
              <label className="cursor-pointer rounded-lg border border-slate-300 bg-white px-2 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-100">
                {uploadingKind === "material" ? "上传中..." : "上传已填表"}
                <input
                  type="file"
                  accept=".xlsx,.xls"
                  className="hidden"
                  onChange={(e) => void handleUpload("material", e.target.files?.[0])}
                />
              </label>
            </div>
          </div>

          <div className="flex items-center justify-between rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs">
            <div className="min-w-0">
              <div className="text-[11px] text-slate-400">需求一览表校验报告</div>
              <div className="truncate font-medium text-slate-800">
                {validationFile ? validationFile.filename : "尚未生成校验报告"}
              </div>
            </div>
            {validationFile && (
              <a
                href={validationFile.download_url}
                className="inline-flex shrink-0 items-center gap-1 rounded-lg bg-sky-600 px-2.5 py-1.5 text-[11px] font-medium text-white hover:bg-sky-700"
              >
                <Download className="h-3.5 w-3.5" />
                下载报告
              </a>
            )}
          </div>
        </div>

        {job && (
          <div className="mt-3">
            <div className="flex items-center justify-between text-[11px] text-slate-500">
              <span>
                {job.status === "running"
                  ? "执行中..."
                  : job.status === "succeeded"
                    ? "✓ 任务完成"
                    : job.status === "needs_login"
                      ? "等待登录"
                      : "✗ 执行异常"}
              </span>
              <span className="font-mono">{job.progress}%</span>
            </div>
            {job.status === "failed" && job.material_file && job.error && (
              <p className="mt-1 text-xs text-amber-800">{job.error}</p>
            )}
            <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-slate-100">
              <div
                className={`h-full rounded-full transition-all duration-300 ${
                  job.status === "failed"
                    ? "bg-rose-500"
                    : job.status === "succeeded"
                      ? "bg-emerald-500"
                      : "bg-teal-600"
                }`}
                style={{ width: `${Math.max(4, job.progress)}%` }}
              />
            </div>
          </div>
        )}
      </section>

      {/* Card 3: Steps 3-5 Tabs */}
      <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs">
        <div className="flex items-center justify-between border-b border-slate-100 pb-2.5">
          <h3 className="text-xs font-semibold text-teal-800">3–5 · 执行 {site.toUpperCase()} 分标分包与配置</h3>
          <div className="flex rounded-xl bg-slate-100 p-1 text-xs font-medium">
            {[
              { id: "assign" as ActionTab, label: "3 分标分配" },
              { id: "package" as ActionTab, label: "4 自动分包" },
              { id: "config" as ActionTab, label: "5 配置包" },
            ].map((t) => (
              <button
                key={t.id}
                onClick={() => setActiveTab(t.id)}
                className={`rounded-lg px-3 py-1 transition ${
                  activeTab === t.id
                    ? "bg-white font-semibold text-teal-800 shadow-xs"
                    : "text-slate-500 hover:text-slate-800"
                }`}
              >
                {t.label}
              </button>
            ))}
          </div>
        </div>

        {activeTab === "assign" && (
          <div className="mt-3 space-y-3">
            <p className="text-xs text-slate-600">
              物料 → 分标（读取列：<code className="rounded bg-slate-100 px-1">分标名称 / 分标编号 / 采购申请标识</code>）。写完后自动重拉全量物资读回核实。
            </p>
            <div className="grid grid-cols-2 gap-3">
              <button
                disabled={isRunning}
                onClick={() => void triggerAction("assign", true)}
                className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-sky-300 bg-sky-50 px-4 py-2.5 text-xs font-semibold text-sky-800 hover:bg-sky-100 disabled:opacity-50"
              >
                <Search className="h-3.5 w-3.5" />
                仅预检（不写入）
              </button>
              <button
                disabled={isRunning}
                onClick={() => void triggerAction("assign", false)}
                className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-teal-600 px-4 py-2.5 text-xs font-semibold text-white hover:bg-teal-700 disabled:opacity-50"
              >
                <CheckCircle2 className="h-3.5 w-3.5" />
                确认分配
              </button>
            </div>
          </div>
        )}

        {activeTab === "package" && (
          <div className="mt-3 space-y-3">
            <p className="text-xs text-slate-600">
              已分标物料 → 包（读取列：<code className="rounded bg-slate-100 px-1">分标编号 / 采购申请标识 / 包号</code>）。若任一分标缺少包号（如缺包2），将<strong>整次拦截、零写入</strong>；系统多余已有包只提示不删除。
            </p>
            <div className="grid grid-cols-2 gap-3">
              <button
                disabled={isRunning}
                onClick={() => void triggerAction("package", true)}
                className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-sky-300 bg-sky-50 px-4 py-2.5 text-xs font-semibold text-sky-800 hover:bg-sky-100 disabled:opacity-50"
              >
                <Search className="h-3.5 w-3.5" />
                仅预检（不写入）
              </button>
              <button
                disabled={isRunning}
                onClick={() => void triggerAction("package", false)}
                className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-teal-600 px-4 py-2.5 text-xs font-semibold text-white hover:bg-teal-700 disabled:opacity-50"
              >
                <CheckCircle2 className="h-3.5 w-3.5" />
                确认分包
              </button>
            </div>
          </div>
        )}

        {activeTab === "config" && (
          <div className="mt-3 space-y-3">
            <p className="text-xs text-slate-600">
              按物料表的 <code className="rounded bg-slate-100 px-1">分标编号</code>
              {site === "ecp" ? " 设置报价方式、行项目附件上传要求和评标办法。" : " 配置 5 项属性。切换「是否框架采购」后，请重新选择报价方式。"}
            </p>
            <div className="grid grid-cols-1 gap-2.5 md:grid-cols-2">
              {(configMeta?.fields ?? []).map((f) => {
                const allowedLabels =
                  site === "etp" && f.field === "priceMode"
                    ? isFramework
                      ? configMeta?.price_mode_framework ?? []
                      : configMeta?.price_mode_normal ?? []
                    : null;
                const visibleOpts = allowedLabels
                  ? f.options.filter((o) => allowedLabels.includes(o.label))
                  : f.options;
                const val = pkgConfig[f.field];
                return (
                  <div key={f.field}>
                    <label className="mb-1 block text-[11px] font-medium text-slate-600">
                      {f.label}
                    </label>
                    <select
                      value={val == null ? "" : String(val)}
                      onChange={(e) =>
                        handleConfigChange(
                          f.field,
                          e.target.value ? Number(e.target.value) : null
                        )
                      }
                      className={`w-full rounded-xl border px-2.5 py-1.5 text-xs focus:border-teal-500 focus:bg-white focus:outline-none ${
                        val == null
                          ? "border-amber-400 bg-amber-50 text-amber-900"
                          : "border-slate-200 bg-slate-50 text-slate-900"
                      }`}
                    >
                      {val == null && <option value="">请重新选择报价方式</option>}
                      {visibleOpts.map((opt) => (
                        <option key={opt.code} value={opt.code}>
                          {opt.label}
                        </option>
                      ))}
                    </select>
                  </div>
                );
              })}
            </div>
            <div className="grid grid-cols-2 gap-3 pt-1">
              <button
                disabled={isRunning || configMeta?.site !== site}
                onClick={() => void triggerAction("config", true)}
                className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-sky-300 bg-sky-50 px-4 py-2.5 text-xs font-semibold text-sky-800 hover:bg-sky-100 disabled:opacity-50"
              >
                <Search className="h-3.5 w-3.5" />
                仅预检（不写入）
              </button>
              <button
                disabled={isRunning || configMeta?.site !== site}
                onClick={() => void triggerAction("config", false)}
                className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-teal-600 px-4 py-2.5 text-xs font-semibold text-white hover:bg-teal-700 disabled:opacity-50"
              >
                <Settings2 className="h-3.5 w-3.5" />
                确认配置
              </button>
            </div>
          </div>
        )}
      </section>
    </ToolWorkspaceLayout>
  );
}
