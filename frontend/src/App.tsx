import { useCallback, useEffect, useRef, useState } from "react";
import {
  Activity,
  ArrowRight,
  Box,
  CheckCircle2,
  Chrome,
  FolderGit2,
  Hammer,
  Laptop,
  Layers,
  Loader2,
  Pin,
  RefreshCw,
  Search,
  Server,
  ShieldCheck,
  Sparkles,
  X,
} from "lucide-react";
import SubbidPanel from "./components/SubbidPanel";
import TemplateDedupPanel from "./components/TemplateDedupPanel";
import TemplateCreatePanel from "./components/TemplateCreatePanel";
import TemplateRelationPanel from "./components/TemplateRelationPanel";
import ScoreValidatorPanel from "./components/ScoreValidatorPanel";
import ReportRulesPanel from "./components/ReportRulesPanel";
import NoticeUploadPanel from "./components/NoticeUploadPanel";
import type {
  LockedProject,
  ProjectItem,
  SessionItem,
  SystemInfo,
  TaskRow,
} from "./types";

type ActivePlatform = "etp" | "ecp";

type NavKey =
  | "overview"
  | "subbid"
  | "template-dedup"
  | "template-create"
  | "template-relation"
  | "score-validator"
  | "report-rules"
  | "notice-upload"
  | "system";

interface SidebarTool {
  key: NavKey;
  code: string;
  label: string;
  stage: number;
  nativeReady: boolean;
  badge?: string;
  summary: string;
  migrationNote: string;
}

const ETP_TOOLS: SidebarTool[] = [
  {
    key: "subbid",
    code: "12",
    label: "ETP 分标分包",
    stage: 1,
    nativeReady: true,
    badge: "原生",
    summary: "完整 5 步：需求一览表导入与校验、物料表生成、分标分配、自动分包（缺包号整次拦截）与配置包。",
    migrationNote: "已完成 1:1 全量原生迁移。",
  },
  {
    key: "template-dedup",
    code: "13",
    label: "ETP 模板查重",
    stage: 2,
    nativeReady: true,
    badge: "原生",
    summary: "对比本地 Word 招标文件与 ETP 线上已启用评审模板，输出人工审核差异报告，并支持一键接力到新建模板。",
    migrationNote: "已原生接入本机直连执行器。",
  },
  {
    key: "template-create",
    code: "10",
    label: "ETP 新建详评模板",
    stage: 2,
    nativeReady: true,
    badge: "原生",
    summary: "Word 转要素 Excel（支持从查重一键接力），人工核对分值后预检写入 ETP，保留部分写入安全护栏。",
    migrationNote: "已原生接入本机直连执行器。",
  },
  {
    key: "template-relation",
    code: "08",
    label: "ETP 模板关联",
    stage: 2,
    nativeReady: true,
    badge: "原生",
    summary: "生成导入表、预检并关联评审模板、价格参数与权重，并支持只读核对当前关联（严禁清空关联）。",
    migrationNote: "已原生接入本机直连执行器。",
  },
  {
    key: "score-validator",
    code: "03",
    label: "打分模板校验",
    stage: 3,
    nativeReady: true,
    badge: "原生·离线",
    summary: "纯本地离线工具，零浏览器依赖，支持客观分对照表生成、专家打分横向校验与自定义总分分差阈值。",
    migrationNote: "已原生接入外置热更新模块。",
  },
  {
    key: "report-rules",
    code: "07",
    label: "ETP 报表规则设置",
    stage: 3,
    nativeReady: true,
    badge: "原生",
    summary: "按分标读取预检、独立或批量设置商务/技术平均分与六级排序规则，写后自动回读核验。",
    migrationNote: "已原生接入外置热更新模块。",
  },
  {
    key: "notice-upload",
    code: "11",
    label: "ETP 上传通知书",
    stage: 4,
    nativeReady: true,
    badge: "原生",
    summary: "查询项目已生成通知书并导出映射表，批量上传附件、关联路径并自动回查核实。",
    migrationNote: "已原生接入外置热更新模块。",
  },
];

const ECP_TOOLS: SidebarTool[] = [
  {
    key: "subbid",
    code: "12",
    label: "ECP 分标分包",
    stage: 1,
    nativeReady: true,
    badge: "原生",
    summary: "完整 5 步：需求一览表导入与校验、物料表生成、分标分配、自动分包与配置包（自动拼接 /ecp2.0 前缀）。",
    migrationNote: "已完成 ECP 原生迁移。",
  },
  {
    key: "template-create",
    code: "10",
    label: "ECP 新建详评模板",
    stage: 2,
    nativeReady: true,
    badge: "原生",
    summary: "Word 转要素 Excel，人工核对分值后预检写入 ECP，支持自定义适用单位 orgId 与部分写入护栏。",
    migrationNote: "已完成 ECP 原生迁移。",
  },
  {
    key: "template-relation",
    code: "09",
    label: "ECP 模板关联",
    stage: 2,
    nativeReady: true,
    badge: "原生",
    summary: "生成导入表、上传预检、正式关联评审模板/价格参数/权重，并支持只读核对当前关联（严禁清空关联）。",
    migrationNote: "已完成 ECP 原生迁移。",
  },
  {
    key: "score-validator",
    code: "03",
    label: "打分模板校验",
    stage: 3,
    nativeReady: true,
    badge: "原生·离线",
    summary: "纯本地离线工具，ECP/ETP 通用，支持客观分对照表生成、专家打分横向校验与自定义总分分差阈值。",
    migrationNote: "已原生接入外置热更新模块。",
  },
  {
    key: "report-rules",
    code: "07",
    label: "ECP 报表规则设置",
    stage: 3,
    nativeReady: true,
    badge: "待 Windows 验证",
    summary: "Windows 基准脚本连接 ETP 内网。ECP 的平均分和排序规则读写仍待 Windows 实测。",
    migrationNote: "已原生接入外置热更新模块。",
  },
  {
    key: "notice-upload",
    code: "11",
    label: "ECP 上传通知书",
    stage: 4,
    nativeReady: true,
    badge: "原生",
    summary: "导出 ECP 通知书映射表，为已生成的通知书上传附件并回查文件名。",
    migrationNote: "已原生接入外置热更新模块。",
  },
];

const LOCKED_PROJECT_STORAGE_KEY = "ecp_workbench_locked_project_v1";
const TARGET_STORAGE_KEY = "ecp_workbench_target_v1";

const SESSION_DOT: Record<SessionItem["state"], { dot: string; text: string; label: string }> = {
  ready: { dot: "bg-emerald-500", text: "text-emerald-800 bg-emerald-50 border-emerald-200", label: "已登录" },
  needs_login: { dot: "bg-amber-500", text: "text-amber-800 bg-amber-50 border-amber-200", label: "待登录" },
  browser_stopped: { dot: "bg-slate-400", text: "text-slate-600 bg-slate-100 border-slate-200", label: "未启动" },
  unsupported: { dot: "bg-slate-300", text: "text-slate-500 bg-slate-100 border-slate-200", label: "不可用" },
  error: { dot: "bg-rose-500", text: "text-rose-800 bg-rose-50 border-rose-200", label: "异常" },
};

const TASK_STATUS_LABEL: Record<string, string> = {
  queued: "排队中",
  running: "执行中",
  succeeded: "已完成",
  failed: "失败",
  cancelled: "已取消",
  needs_login: "需登录",
};

const SITE_LABELS: Record<string, string> = {
  "etp:external": "ETP 外网",
  "etp:internal": "ETP 内网",
  "ecp:external": "ECP 内外网",
};

export default function App() {
  const [activeNav, setActiveNav] = useState<NavKey>("overview");
  const [sysInfo, setSysInfo] = useState<SystemInfo | null>(null);
  const [sessions, setSessions] = useState<SessionItem[]>([]);
  const [tasks, setTasks] = useState<TaskRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [openingKey, setOpeningKey] = useState<string | null>(null);
  const [banner, setBanner] = useState<{ type: "info" | "error"; text: string } | null>(null);
  const [relayedWord, setRelayedWord] = useState<{ sourceTaskId: string; filename: string } | null>(null);

  const [lockedProject, setLockedProject] = useState<LockedProject | null>(() => {
    try {
      const raw = localStorage.getItem(LOCKED_PROJECT_STORAGE_KEY);
      const project = raw ? JSON.parse(raw) : null;
      if (project?.site === "ecp" && project.environment === "external") return project;
      if (project?.site === "etp" && ["external", "internal"].includes(project.environment)) return project;
      return null;
    } catch {
      return null;
    }
  });
  const [{ site: activePlatform, environment: activeEnvironment }, setTarget] =
    useState<Pick<SessionItem, "site" | "environment">>(() => {
      if (lockedProject) return { site: lockedProject.site, environment: lockedProject.environment };
      try {
        const saved = sessionStorage.getItem(TARGET_STORAGE_KEY);
        if (saved === "ecp:external") return { site: "ecp", environment: "external" };
        if (saved === "etp:internal") return { site: "etp", environment: "internal" };
      } catch {
        // Storage can be disabled in a managed browser.
      }
      return { site: "etp", environment: "external" };
    });
  const [pickerOpen, setPickerOpen] = useState(false);
  const [lookupSite, setLookupSite] = useState<ActivePlatform>(activePlatform);
  const [lookupEnv, setLookupEnv] = useState<SessionItem["environment"]>(activeEnvironment);
  const [lookupProcurementType, setLookupProcurementType] = useState<"tender" | "non_tender">("tender");
  const [projectCode, setProjectCode] = useState("");
  const [lookupLoading, setLookupLoading] = useState(false);
  const [lookupError, setLookupError] = useState<{ code?: string; message: string } | null>(null);
  const [projects, setProjects] = useState<LockedProject[]>([]);
  const [hasSearched, setHasSearched] = useState(false);
  const lookupRequest = useRef<AbortController | null>(null);

  const persistLockedProject = (next: LockedProject | null) => {
    setLockedProject(next);
    try {
      if (next) {
        localStorage.setItem(LOCKED_PROJECT_STORAGE_KEY, JSON.stringify(next));
      } else {
        localStorage.removeItem(LOCKED_PROJECT_STORAGE_KEY);
      }
    } catch {
      // ignore storage errors
    }
  };

  const selectTarget = (site: ActivePlatform, environment: SessionItem["environment"]) => {
    if (site === activePlatform && environment === activeEnvironment) return;
    setTarget({ site, environment });
    try {
      sessionStorage.setItem(TARGET_STORAGE_KEY, `${site}:${environment}`);
    } catch {
      // The in-memory selection still applies in this tab.
    }
    setLookupSite(site);
    setLookupEnv(environment);
    setProjectCode("");
    setBanner(null);
    if (lockedProject && (lockedProject.site !== site || lockedProject.environment !== environment)) {
      persistLockedProject(null);
    }
    if (site !== activePlatform) {
      setRelayedWord(null);
      if (activeNav === "template-dedup" && site === "ecp") setActiveNav("overview");
    }
  };

  useEffect(() => {
    setProjects([]);
    setHasSearched(false);
    setLookupError(null);
    setLookupLoading(false);
    return () => lookupRequest.current?.abort();
  }, [pickerOpen, lookupSite, lookupEnv, lookupProcurementType, projectCode]);

  const loadAll = useCallback(async () => {
    setLoading(true);
    try {
      const [infoRes, sessRes, taskRes] = await Promise.all([
        fetch("/api/v1/system/info"),
        fetch("/api/v1/sessions"),
        fetch("/api/v1/tasks?limit=25"),
      ]);
      if (infoRes.ok) setSysInfo(await infoRes.json());
      if (sessRes.ok) {
        const data = await sessRes.json();
        setSessions(data.sessions ?? []);
      }
      if (taskRes.ok) {
        const data = await taskRes.json();
        setTasks(data.tasks ?? []);
      }
    } catch {
      setBanner({ type: "error", text: "无法连接本机中枢服务（请确认 127.0.0.1:18765 已启动）。" });
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleOpenBrowser = async (site: "ecp" | "etp", environment: "external" | "internal") => {
    const key = `${site}:${environment}`;
    selectTarget(site, environment);
    setOpeningKey(key);
    setBanner(null);
    try {
      const res = await fetch("/api/v1/sessions/open", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ site, environment }),
      });
      const data = await res.json();
      if (!res.ok) {
        setBanner({ type: "error", text: data.detail || "打开本机浏览器失败" });
      } else {
        setBanner({
          type: "info",
          text: `${SITE_LABELS[key] ?? key}：${data.message || "已在本机拉起专用浏览器，请完成登录后点击刷新状态。"}`,
        });
        const sessRes = await fetch("/api/v1/sessions");
        if (sessRes.ok) {
          const sdata = await sessRes.json();
          setSessions(sdata.sessions ?? []);
        }
      }
    } catch {
      setBanner({ type: "error", text: "请求打开浏览器时发生网络异常" });
    } finally {
      setOpeningKey(null);
    }
  };

  const handleProjectLookup = async (e: React.FormEvent) => {
    e.preventDefault();
    const code = projectCode.trim();
    if (!code) return;
    const effectiveEnv = lookupSite === "ecp" ? "external" : lookupEnv;
    lookupRequest.current?.abort();
    const controller = new AbortController();
    lookupRequest.current = controller;
    setLookupLoading(true);
    setProjects([]);
    setLookupError(null);
    setHasSearched(true);
    try {
      const res = await fetch("/api/v1/projects/lookup", {
        signal: controller.signal,
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          site: lookupSite,
          environment: effectiveEnv,
          procurement_type: lookupProcurementType,
          project_code: code,
        }),
      });
      const data = await res.json();
      if (controller.signal.aborted) return;
      if (!res.ok) {
        const detail =
          typeof data.detail === "object"
            ? data.detail
            : { message: String(data.detail || "查询失败") };
        setLookupError(detail);
        setProjects([]);
      } else {
        const matches: ProjectItem[] = data.projects ?? [];
        setProjects(matches.map(item => ({
          ...item,
          site: lookupSite,
          environment: effectiveEnv,
          site_label: SITE_LABELS[`${lookupSite}:${effectiveEnv}`],
          procurement_type: item.procurement_type || (lookupProcurementType === "non_tender" ? "非招标" : "招标采购"),
        })));
      }
    } catch {
      if (controller.signal.aborted) return;
      setLookupError({ message: "连接本机查询接口失败" });
      setProjects([]);
    } finally {
      if (!controller.signal.aborted) setLookupLoading(false);
    }
  };

  const handleLockProject = (item: LockedProject) => {
    selectTarget(item.site, item.environment);
    persistLockedProject(item);
    setPickerOpen(false);
    setBanner({
      type: "info",
      text: `已锁定当前项目：[${item.site_label} · ${item.procurement_type}] ${item.project_code} · ${item.project_name}`,
    });
  };

  const currentTools = activePlatform === "etp" ? ETP_TOOLS : ECP_TOOLS;
  const toolSite = { site: activePlatform, environment: activeEnvironment, onSiteChange: selectTarget };
  const targetKey = `${activePlatform}:${activeEnvironment}`;
  const projectKey = JSON.stringify([targetKey, lockedProject?.project_id, lockedProject?.project_code, lockedProject?.procurement_type]);
  const activeTool = currentTools.find((t) => t.key === activeNav);

  const stageGroups = [
    { stage: 1, title: "阶段 1 · 项目准备" },
    { stage: 2, title: "阶段 2 · 评审模板" },
    { stage: 3, title: "阶段 3 · 开评标辅助" },
    { stage: 4, title: "阶段 4 · 定标收尾" },
  ];

  return (
    <div className="flex h-screen overflow-hidden bg-slate-50 text-slate-900">
      {/* Workflow-Driven Left Navigation Sidebar */}
      <aside className="flex w-64 shrink-0 flex-col border-r border-slate-200 bg-white">
        <div className="border-b border-slate-100 px-4 py-3.5">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-teal-600 text-white shadow-sm">
              <Layers className="h-5 w-5" />
            </div>
            <div>
              <h1 className="text-sm font-semibold tracking-tight text-slate-900">
                ECP / ETP 工作台
              </h1>
              <p className="text-[11px] font-medium text-teal-700">
                Local-First 业务流水线
              </p>
            </div>
          </div>

          {/* ETP / ECP Dynamic Platform Switcher */}
          <div className="mt-3 grid grid-cols-2 rounded-xl bg-slate-100 p-1 text-xs font-semibold">
            <button
              onClick={() => selectTarget("etp", activePlatform === "etp" ? activeEnvironment : "external")}
              className={`rounded-lg py-1.5 transition ${
                activePlatform === "etp"
                  ? "bg-white text-teal-800 shadow-xs"
                  : "text-slate-500 hover:text-slate-800"
              }`}
            >
              ETP 平台
            </button>
            <button
              onClick={() => selectTarget("ecp", "external")}
              className={`rounded-lg py-1.5 transition ${
                activePlatform === "ecp"
                  ? "bg-white text-indigo-800 shadow-xs"
                  : "text-slate-500 hover:text-slate-800"
              }`}
            >
              ECP 平台
            </button>
          </div>
        </div>

        <nav className="flex-1 space-y-4 overflow-y-auto px-3 py-3 text-sm">
          <button
            onClick={() => setActiveNav("overview")}
            className={`flex w-full items-center gap-2.5 rounded-lg px-3 py-2 font-medium transition ${
              activeNav === "overview"
                ? "bg-teal-50 text-teal-800"
                : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
            }`}
          >
            <Laptop className="h-4 w-4" />
            工作台总览
          </button>

          {stageGroups.map((group) => {
            const items = currentTools.filter((t) => t.stage === group.stage);
            if (items.length === 0) return null;
            return (
              <div key={group.stage}>
                <div className="mb-1 px-3 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                  {group.title}
                </div>
                <div className="space-y-1">
                  {items.map((item) => (
                    <button
                      key={`${activePlatform}-${item.key}`}
                      onClick={() => setActiveNav(item.key)}
                      className={`flex w-full items-center justify-between rounded-lg px-3 py-2 text-left text-[13px] font-medium transition ${
                        activeNav === item.key
                          ? activePlatform === "etp"
                            ? "bg-teal-50 text-teal-800"
                            : "bg-indigo-50 text-indigo-800"
                          : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
                      }`}
                    >
                      <span className="flex min-w-0 items-center gap-2">
                        <span className="w-5 shrink-0 font-mono text-xs text-slate-400">{item.code}</span>
                        <span className="truncate">{item.label}</span>
                      </span>
                      {item.badge && (
                        <span
                          className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                            item.nativeReady
                              ? "bg-teal-100 text-teal-800"
                              : "bg-slate-100 text-slate-500"
                          }`}
                        >
                          {item.badge}
                        </span>
                      )}
                    </button>
                  ))}
                </div>
              </div>
            );
          })}

          <div>
            <div className="mb-1 px-3 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
              底座与运维
            </div>
            <button
              onClick={() => setActiveNav("system")}
              className={`flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-[13px] font-medium transition ${
                activeNav === "system"
                  ? "bg-teal-50 text-teal-800"
                  : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
              }`}
            >
              <Server className="h-4 w-4" />
              任务记录与热更新包
            </button>
          </div>
        </nav>

        <div className="border-t border-slate-100 p-3.5 text-xs text-slate-500">
          <div className="flex items-center justify-between">
            <span className="flex items-center gap-1.5 font-medium text-slate-700">
              <ShieldCheck className="h-3.5 w-3.5 text-emerald-600" />
              纯本机中枢
            </span>
            <span className="font-mono text-[11px] text-slate-400">
              v{sysInfo?.bundle_version ?? "..."}
            </span>
          </div>
          <p className="mt-1 truncate text-[11px] text-slate-400">
            {sysInfo ? `${sysInfo.device_name} · ${sysInfo.os}` : "正在读取本机信息..."}
          </p>
        </div>
      </aside>

      {/* Main Content Area */}
      <main className="flex flex-1 flex-col overflow-hidden">
        {/* Global Top Header */}
        <header className="flex h-14 shrink-0 items-center justify-between gap-3 border-b border-slate-200 bg-white px-5">
          <div className="flex min-w-0 items-center gap-2">
            {lockedProject ? (
              <div className="flex min-w-0 items-center gap-2 rounded-xl border border-teal-200 bg-teal-50/70 px-3 py-1.5 text-xs">
                <Pin className="h-3.5 w-3.5 shrink-0 text-teal-600" />
                <span className="shrink-0 rounded bg-teal-600 px-1.5 py-0.5 text-[10px] font-semibold text-white">
                  {lockedProject.site_label}
                </span>
                {lockedProject.procurement_type && (
                  <span className="shrink-0 rounded bg-white px-1.5 py-0.5 text-[10px] font-medium text-teal-800 ring-1 ring-teal-200">
                    {lockedProject.procurement_type}
                  </span>
                )}
                <span className="shrink-0 font-mono font-semibold text-teal-900">
                  {lockedProject.project_code}
                </span>
                <span className="max-w-[180px] truncate text-teal-800">
                  {lockedProject.project_name}
                </span>
                <button
                  onClick={() => {
                    setLookupSite(lockedProject.site);
                    setLookupEnv(lockedProject.environment);
                    setLookupProcurementType(
                      lockedProject.procurement_type?.includes("非招") ? "non_tender" : "tender"
                    );
                    setPickerOpen(true);
                  }}
                  className="shrink-0 font-medium text-teal-700 underline hover:text-teal-900"
                >
                  切换
                </button>
                <button
                  onClick={() => persistLockedProject(null)}
                  title="解除项目锁定"
                  className="shrink-0 rounded p-0.5 text-teal-600 hover:bg-teal-100"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </div>
            ) : (
              <button
                onClick={() => {
                  setLookupSite(activePlatform);
                  setLookupEnv(activeEnvironment);
                  setPickerOpen(true);
                }}
                className="inline-flex items-center gap-2 rounded-xl border border-dashed border-slate-300 bg-slate-50 px-3 py-1.5 text-xs font-medium text-slate-600 transition hover:border-teal-400 hover:bg-teal-50/50 hover:text-teal-800"
              >
                <Search className="h-3.5 w-3.5 text-teal-600" />
                锁定当前项目（全局带入各工具）
              </button>
            )}
          </div>

          {/* 3 Persistent Session Capsules */}
          <div className="flex shrink-0 items-center gap-2">
            {sessions.map((s) => {
              const style = SESSION_DOT[s.state] ?? SESSION_DOT.browser_stopped;
              const isOpening = openingKey === s.key;
              return (
                <button
                  key={s.key}
                  disabled={!s.supported || isOpening}
                  onClick={() => void handleOpenBrowser(s.site, s.environment)}
                  title={`${s.label} (${s.host}) · ${s.message || s.note} · 点击打开专用浏览器`}
                  className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium transition hover:opacity-85 disabled:opacity-50 ${style.text}`}
                >
                  {isOpening ? (
                    <Loader2 className="h-3 w-3 animate-spin" />
                  ) : (
                    <span className={`h-2 w-2 rounded-full ${style.dot}`} />
                  )}
                  <span>{s.label}</span>
                  <span className="text-[10px] opacity-75">{style.label}</span>
                </button>
              );
            })}

            <button
              onClick={() => void loadAll()}
              disabled={loading}
              title="刷新所有浏览器会话状态与任务"
              className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-50 disabled:opacity-50"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            </button>
          </div>
        </header>

        {banner && (
          <div
            className={`mx-6 mt-3 flex items-center justify-between rounded-xl border px-4 py-2 text-xs ${
              banner.type === "error"
                ? "border-rose-200 bg-rose-50 text-rose-800"
                : "border-teal-200 bg-teal-50 text-teal-900"
            }`}
          >
            <span>{banner.text}</span>
            <button
              onClick={() => setBanner(null)}
              className="font-medium underline opacity-75 hover:opacity-100"
            >
              关闭
            </button>
          </div>
        )}

        {/* Overview Dashboard */}
        {activeNav === "overview" && (
          <div className="flex-1 space-y-6 overflow-y-auto p-6">
            <section
              className={`rounded-2xl border border-slate-200 p-5 text-white shadow-xs ${
                activePlatform === "etp"
                  ? "bg-gradient-to-r from-slate-900 to-teal-900"
                  : "bg-gradient-to-r from-slate-900 to-indigo-900"
              }`}
            >
              <div className="flex flex-wrap items-center justify-between gap-4">
                <div>
                  <div className="inline-flex items-center gap-1.5 rounded-full bg-white/10 px-2.5 py-0.5 text-[11px] font-medium text-teal-200">
                    <Sparkles className="h-3 w-3" />
                    当前视图：{activePlatform === "etp" ? "ETP 平台工具集" : "ECP 平台工具集"}
                  </div>
                  <h2 className="mt-2 text-lg font-semibold">
                    {lockedProject
                      ? `当前锁定：${lockedProject.project_code} · ${lockedProject.project_name}`
                      : "点击右上角站点胶囊打开专用浏览器，再锁定项目进入作业流"}
                  </h2>
                  <p className="mt-1 text-xs text-slate-300">
                    左侧顶部可随时切换 ETP / ECP 视图；点击右上角「ECP 内外网」或「ETP 外网/内网」胶囊也会自动联动对应站点视图。
                  </p>
                </div>
                <div className="flex gap-2.5">
                  <button
                    onClick={() => {
                      setLookupSite(activePlatform);
                      setLookupEnv(activeEnvironment);
                      setPickerOpen(true);
                    }}
                    className="inline-flex items-center gap-1.5 rounded-xl bg-white px-4 py-2 text-xs font-semibold text-slate-900 transition hover:bg-teal-50"
                  >
                    <Search className="h-3.5 w-3.5 text-teal-700" />
                    {lockedProject ? "切换锁定项目" : "检索并锁定项目"}
                  </button>
                  <button
                    onClick={() => setActiveNav("subbid")}
                    className="inline-flex items-center gap-1.5 rounded-xl bg-teal-500 px-4 py-2 text-xs font-semibold text-white transition hover:bg-teal-400"
                  >
                    进入 12 {activePlatform === "etp" ? "ETP" : "ECP"} 分标分包
                    <ArrowRight className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            </section>

            <section className="grid grid-cols-1 gap-4 md:grid-cols-3">
              <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs">
                <div className="flex items-center justify-between text-xs font-medium text-slate-500">
                  运行架构
                  <Laptop className="h-4 w-4 text-teal-600" />
                </div>
                <p className="mt-1.5 text-base font-semibold text-slate-900">本机一体中枢</p>
                <p className="mt-0.5 text-xs text-slate-500">零 Tailscale，断外网内网终端独立运行</p>
              </div>
              <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs">
                <div className="flex items-center justify-between text-xs font-medium text-slate-500">
                  热更新业务模块
                  <Box className="h-4 w-4 text-indigo-600" />
                </div>
                <p className="mt-1.5 text-base font-semibold text-slate-900">
                  {sysInfo?.loaded_modules.length ?? 0} 个动态模块已挂载
                </p>
                <p className="mt-0.5 text-xs text-slate-500">
                  覆盖 <code className="rounded bg-slate-100 px-1">app_bundle/</code> 即可更新，免重打底座
                </p>
              </div>
              <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs">
                <div className="flex items-center justify-between text-xs font-medium text-slate-500">
                  本地任务记录
                  <Activity className="h-4 w-4 text-amber-600" />
                </div>
                <p className="mt-1.5 text-base font-semibold text-slate-900">{tasks.length} 条历史记录</p>
                <p className="mt-0.5 text-xs text-slate-500">任务、导出表格与日志全部保留在本机</p>
              </div>
            </section>

            <section>
              <div className="mb-3 flex items-center justify-between">
                <h3 className="text-sm font-semibold text-slate-800">
                  {activePlatform === "etp" ? "ETP 平台工具目录" : "ECP 平台工具目录"}
                </h3>
                <span className="text-xs text-slate-500">
                  已彻底移除旧版 iframe 套娃，全部按原生热更新模块接入
                </span>
              </div>
              <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-3">
                {currentTools.map((tool) => (
                  <div
                    key={`${activePlatform}-${tool.key}`}
                    className="flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-4 shadow-xs transition hover:border-teal-300"
                  >
                    <div>
                      <div className="flex items-center justify-between">
                        <span className="text-sm font-semibold text-slate-900">
                          <span className="mr-1.5 font-mono text-xs text-slate-400">{tool.code}</span>
                          {tool.label}
                        </span>
                        <span
                          className={`rounded-full border px-2 py-0.5 text-[11px] font-medium ${
                            tool.nativeReady
                              ? "border-emerald-200 bg-emerald-50 text-emerald-700"
                              : "border-slate-200 bg-slate-100 text-slate-600"
                          }`}
                        >
                          {tool.nativeReady ? "原生就绪" : tool.badge}
                        </span>
                      </div>
                      <p className="mt-2 text-xs leading-relaxed text-slate-600">{tool.summary}</p>
                    </div>
                    <div className="mt-4">
                      <button
                        onClick={() => setActiveNav(tool.key)}
                        className="inline-flex w-full items-center justify-center gap-1.5 rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs font-medium text-slate-800 transition hover:border-teal-300 hover:bg-teal-50 hover:text-teal-800"
                      >
                        {tool.nativeReady ? "进入原生工具" : "查看迁移说明"}
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </section>
          </div>
        )}

        {/* Native Flagship Tools (ETP & ECP Unified) */}
        {activeNav === "subbid" && (
          <SubbidPanel
            key={projectKey}
            {...toolSite}
            lockedProject={lockedProject}
            onOpenBrowser={(s, env) => void handleOpenBrowser(s, env)}
            onTaskFinished={loadAll}
          />
        )}
        {activeNav === "template-dedup" && activePlatform === "etp" && (
          <TemplateDedupPanel
            onOpenBrowser={(s, env) => void handleOpenBrowser(s, env)}
            onRelayToCreate={(sourceTaskId, filename) => {
              setRelayedWord({ sourceTaskId, filename });
              setActiveNav("template-create");
            }}
            onTaskFinished={loadAll}
          />
        )}
        {activeNav === "template-create" && (
          <TemplateCreatePanel
            key={targetKey}
            {...toolSite}
            relayedWord={relayedWord}
            onClearRelay={() => setRelayedWord(null)}
            onOpenBrowser={(s, env) => void handleOpenBrowser(s, env)}
            onTaskFinished={loadAll}
          />
        )}
        {activeNav === "template-relation" && (
          <TemplateRelationPanel
            key={projectKey}
            {...toolSite}
            lockedProject={lockedProject}
            onOpenBrowser={(s, env) => void handleOpenBrowser(s, env)}
            onTaskFinished={loadAll}
          />
        )}
        {activeNav === "score-validator" && <ScoreValidatorPanel />}
        {activeNav === "report-rules" && (
          <ReportRulesPanel
            key={projectKey}
            {...toolSite}
            lockedProject={lockedProject}
            onOpenBrowser={(s, env) => void handleOpenBrowser(s, env)}
          />
        )}
        {activeNav === "notice-upload" && (
          <NoticeUploadPanel
            key={projectKey}
            {...toolSite}
            lockedProject={lockedProject}
            onOpenBrowser={(s, env) => void handleOpenBrowser(s, env)}
          />
        )}

        {/* Native Clean Placeholder for Any Unmigrated Tool */}
        {activeTool && !activeTool.nativeReady && (
          <div className="flex flex-1 items-center justify-center p-6">
            <div className="w-full max-w-xl rounded-2xl border border-slate-200 bg-white p-7 shadow-xs">
              <div className="flex items-center gap-3">
                <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-slate-100 text-slate-700">
                  <Hammer className="h-5 w-5" />
                </div>
                <div>
                  <div className="flex items-center gap-2">
                    <span className="font-mono text-xs text-slate-400">{activeTool.code}</span>
                    <h3 className="text-base font-semibold text-slate-900">{activeTool.label}</h3>
                    <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-600">
                      {activeTool.badge}
                    </span>
                  </div>
                  <p className="mt-0.5 text-xs text-slate-500">原生 React + 本机直连 API 迁移通道</p>
                </div>
              </div>

              <p className="mt-4 text-sm leading-relaxed text-slate-700">{activeTool.summary}</p>
              <div className="mt-4 rounded-xl border border-slate-200 bg-slate-50 p-3.5 text-xs leading-relaxed text-slate-600">
                {activeTool.migrationNote}
              </div>

              <div className="mt-5 flex flex-wrap gap-2.5">
                <button
                  onClick={() => setActiveNav("overview")}
                  className="rounded-xl border border-slate-200 bg-white px-4 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
                >
                  返回工作台总览
                </button>
                {activePlatform === "etp" && (
                  <button
                    onClick={() => setActiveNav("subbid")}
                    className="inline-flex items-center gap-1.5 rounded-xl bg-teal-600 px-4 py-2 text-xs font-medium text-white hover:bg-teal-700"
                  >
                    先体验原生 12 ETP 分标分包
                    <ArrowRight className="h-3.5 w-3.5" />
                  </button>
                )}
              </div>
            </div>
          </div>
        )}

        {/* System & Hot-Swap Bundle Info */}
        {activeNav === "system" && (
          <div className="flex-1 space-y-6 overflow-y-auto p-6">
            <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs">
              <h3 className="flex items-center gap-2 text-sm font-semibold text-slate-800">
                <FolderGit2 className="h-4 w-4 text-teal-600" />
                固定底座与外置跨平台业务包（免重打包热更新）
              </h3>
              <div className="mt-4 grid grid-cols-1 gap-3 text-xs md:grid-cols-2">
                <div className="rounded-xl bg-slate-50 p-3">
                  <div className="text-slate-400">业务包目录 (app_bundle)</div>
                  <div className="mt-1 break-all font-mono text-slate-800">{sysInfo?.bundle_dir ?? "-"}</div>
                </div>
                <div className="rounded-xl bg-slate-50 p-3">
                  <div className="text-slate-400">本地数据目录 (ECP_TOOLS_DATA_ROOT)</div>
                  <div className="mt-1 break-all font-mono text-slate-800">{sysInfo?.data_root ?? "-"}</div>
                </div>
              </div>
              <div className="mt-4">
                <div className="mb-2 text-xs font-medium text-slate-500">已动态加载的 Python 业务模块</div>
                <div className="space-y-2">
                  {(sysInfo?.loaded_modules ?? []).map((m) => (
                    <div
                      key={m.file}
                      className="flex items-center justify-between rounded-xl border border-slate-100 bg-slate-50/70 px-3.5 py-2.5 text-xs"
                    >
                      <div>
                        <span className="font-semibold text-slate-800">{m.name}</span>
                        <span className="ml-2 font-mono text-slate-400">{m.file}</span>
                        <p className="mt-0.5 text-slate-500">{m.description}</p>
                      </div>
                      <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 font-mono text-[11px] text-emerald-700">
                        <CheckCircle2 className="h-3 w-3" />
                        {m.prefix || "/"}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            </section>

            <section className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-xs">
              <div className="border-b border-slate-100 px-5 py-3 text-sm font-semibold text-slate-800">
                最近任务记录
              </div>
              {tasks.length === 0 ? (
                <div className="p-8 text-center text-sm text-slate-500">暂无本地任务记录。</div>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead className="bg-slate-50 font-semibold text-slate-500">
                      <tr>
                        <th className="px-5 py-3">任务 ID</th>
                        <th className="px-5 py-3">工具编码</th>
                        <th className="px-5 py-3">状态</th>
                        <th className="px-5 py-3">进度</th>
                        <th className="px-5 py-3">更新时间</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {tasks.map((t) => (
                        <tr key={t.task_id} className="hover:bg-slate-50/70">
                          <td className="px-5 py-3 font-mono text-slate-700">{t.task_id}</td>
                          <td className="px-5 py-3 font-mono text-slate-600">{t.tool_code}</td>
                          <td className="px-5 py-3">{TASK_STATUS_LABEL[t.status] ?? t.status}</td>
                          <td className="px-5 py-3">{t.progress}%</td>
                          <td className="px-5 py-3 font-mono text-slate-400">{t.updated_at?.slice(0, 19)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          </div>
        )}
      </main>

      {/* Global Project Picker Modal */}
      {pickerOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/45 p-4 backdrop-blur-[1px]">
          <div className="flex max-h-[85vh] w-full max-w-3xl flex-col overflow-hidden rounded-2xl bg-white shadow-2xl">
            <div className="flex items-center justify-between border-b border-slate-100 px-5 py-4">
              <div>
                <h3 className="text-sm font-semibold text-slate-900">
                  检索并锁定当前工作项目（只读查询，不激活项目）
                </h3>
                <p className="mt-0.5 text-xs text-slate-500">
                  锁定后会自动联动左侧 ETP / ECP 平台视图，并在原生工具中自动带入项目编号与环境。
                </p>
              </div>
              <button
                onClick={() => setPickerOpen(false)}
                className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="border-b border-slate-100 p-5">
              <form onSubmit={handleProjectLookup} className="grid grid-cols-1 gap-3 md:grid-cols-12">
                <div className="md:col-span-4">
                  <select
                    value={`${lookupSite}:${lookupSite === "ecp" ? "external" : lookupEnv}`}
                    onChange={(e) => {
                      const [s, env] = e.target.value.split(":") as ["etp" | "ecp", "external" | "internal"];
                      setLookupSite(s);
                      setLookupEnv(env);
                    }}
                    className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-900 focus:border-teal-500 focus:bg-white focus:outline-none"
                  >
                    <option value="etp:external">ETP 外网</option>
                    <option value="etp:internal">ETP 内网</option>
                    <option value="ecp:external">ECP 内外网</option>
                  </select>
                </div>
                <div className="md:col-span-2">
                  <select
                    value={lookupProcurementType}
                    onChange={(e) =>
                      setLookupProcurementType(e.target.value as "tender" | "non_tender")
                    }
                    className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-900 focus:border-teal-500 focus:bg-white focus:outline-none"
                  >
                    <option value="tender">招标采购</option>
                    <option value="non_tender">非招标</option>
                  </select>
                </div>
                <div className="md:col-span-4">
                  <input
                    type="text"
                    value={projectCode}
                    onChange={(e) => setProjectCode(e.target.value)}
                    placeholder="输入项目编号查询"
                    autoFocus
                    className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-2 text-sm text-slate-900 focus:border-teal-500 focus:bg-white focus:outline-none"
                  />
                </div>
                <div className="md:col-span-2">
                  <button
                    type="submit"
                    disabled={lookupLoading || !projectCode.trim()}
                    className="inline-flex w-full items-center justify-center gap-1.5 rounded-xl bg-teal-600 px-3 py-2 text-sm font-medium text-white transition hover:bg-teal-700 disabled:opacity-50"
                  >
                    {lookupLoading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Search className="h-4 w-4" />}
                    查询
                  </button>
                </div>
              </form>

              {lookupError && (
                <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-xs text-amber-900">
                  <span>{lookupError.message}</span>
                  {(lookupError.code === "needs_login" || lookupError.code === "browser_not_started") && (
                    <button
                      onClick={() =>
                        void handleOpenBrowser(
                          lookupSite,
                          lookupSite === "ecp" ? "external" : lookupEnv
                        )
                      }
                      className="inline-flex items-center gap-1 rounded-lg bg-amber-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-amber-700"
                    >
                      <Chrome className="h-3.5 w-3.5" />
                      打开本机登录浏览器
                    </button>
                  )}
                </div>
              )}
            </div>

            <div className="flex-1 overflow-y-auto p-5">
              {!hasSearched ? (
                <p className="py-6 text-center text-xs text-slate-400">
                  输入项目编号点击查询后，可从列表中一键锁定目标项目。
                </p>
              ) : projects.length === 0 && !lookupLoading && !lookupError ? (
                <p className="py-6 text-center text-xs text-slate-500">未查询到匹配项目。</p>
              ) : (
                <div className="space-y-2">
                  {projects.map((p) => (
                    <div
                      key={p.project_id}
                      className="flex items-center justify-between gap-3 rounded-xl border border-slate-200 p-3 transition hover:border-teal-300 hover:bg-teal-50/30"
                    >
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <span className="font-mono text-xs font-semibold text-teal-800">
                            {p.project_code}
                          </span>
                          {p.procurement_type && (
                            <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-600">
                              {p.procurement_type}
                            </span>
                          )}
                        </div>
                        <p className="mt-0.5 truncate text-sm font-medium text-slate-900">
                          {p.project_name}
                        </p>
                      </div>
                      <button
                        onClick={() => handleLockProject(p)}
                        className="inline-flex shrink-0 items-center gap-1 rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-teal-700"
                      >
                        <Pin className="h-3 w-3" />
                        锁定项目
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
