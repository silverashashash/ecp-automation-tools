import { useEffect, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Chrome,
  Loader2,
  Play,
  Search,
  Settings2,
  ShieldAlert,
} from "lucide-react";
import type { LockedProject, ToolSiteProps } from "../types";
import ToolWorkspaceLayout, { type LogEntry } from "./ToolWorkspaceLayout";

interface ReportRulesPanelProps extends ToolSiteProps {
  lockedProject: LockedProject | null;
  onOpenBrowser: (site: "ecp" | "etp", environment: "external" | "internal") => void;
}

interface OptionItem {
  code: number;
  label: string;
}

interface SubbidRuleRow {
  subbid_id: string;
  subbid_name: string;
  current_business: number | null;
  current_technical: number | null;
  current_ranks: Array<number | null>;
  target_business: number;
  target_technical: number;
  target_ranks: Array<number | null>;
}

interface WriteJobState {
  job_id: string;
  status: "running" | "succeeded" | "failed";
  progress: number;
  logs: Array<{ at: string; message: string }>;
  error: string;
  verified_count: number;
  total_count: number;
}

const RANK_SLOTS = ["第一排序", "第二排序", "第三排序", "第四排序", "第五排序", "第六排序"];

const REPORT_RULES_MEMOS = [
  "操作顺序：选择站点与采购类型 → 填项目编号点【读取并预检】 → 在表格和编辑区配好各分标规则 → 点【确认写入】。",
  "平均分口径由现场判断：通常评委少于 5 人选「不去掉最高分最低分」，达到 5 人及以上选「去掉一个最高分和一个最低分」。",
  "六级排序规则必须从第一排序开始连续设置，中间不能留空，且同一分标内排序项不能重复。",
  "写入按「先平均分、后排序」顺序执行，并在写完后自动回读核验；中途失败不会自动撤销，请按右侧日志核查。",
];

export default function ReportRulesPanel({
  site,
  environment,
  onSiteChange,
  lockedProject,
  onOpenBrowser,
}: ReportRulesPanelProps) {
  const [procurementType, setProcurementType] = useState<"tender" | "non_tender">(
    lockedProject?.procurement_type?.includes("非招") ? "non_tender" : "tender"
  );
  const [projectCode, setProjectCode] = useState(lockedProject?.project_code ?? "");

  const [avgRules, setAvgRules] = useState<OptionItem[]>([
    { code: 130027001, label: "不去掉最高分最低分" },
    { code: 130027002, label: "去掉一个最高分和一个最低分" },
  ]);
  const [rankOptions, setRankOptions] = useState<OptionItem[]>([
    { code: 130105001, label: "总分高" },
    { code: 130105002, label: "技术分高" },
    { code: 130105003, label: "商务分高" },
    { code: 130105004, label: "价格分高" },
    { code: 130105005, label: "开标价格低" },
    { code: 130105006, label: "投标价格低" },
    { code: 130105007, label: "评标价格低" },
  ]);

  const [sessionId, setSessionId] = useState<string | null>(null);
  const [projectName, setProjectName] = useState("");
  const [rows, setRows] = useState<SubbidRuleRow[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);

  const [editBusiness, setEditBusiness] = useState<number>(130027001);
  const [editTechnical, setEditTechnical] = useState<number>(130027001);
  const [editRanks, setEditRanks] = useState<Array<number | null>>([
    130105001, 130105002, 130105005, null, null, null,
  ]);

  const [reading, setReading] = useState(false);
  const [writing, setWriting] = useState(false);
  const [jobId, setJobId] = useState<string | null>(null);
  const [job, setJob] = useState<WriteJobState | null>(null);
  const [localLogs, setLocalLogs] = useState<LogEntry[]>([]);
  const [errorInfo, setErrorInfo] = useState<{ code?: string; message: string } | null>(null);

  useEffect(() => {
    fetch("/api/v1/report-rules/options")
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        if (!data) return;
        if (Array.isArray(data.avg_rules)) setAvgRules(data.avg_rules);
        if (Array.isArray(data.rank_options)) setRankOptions(data.rank_options);
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    if (!jobId) return;
    let cancelled = false;
    let timer: number | undefined;
    const poll = async () => {
      try {
        const res = await fetch(`/api/v1/report-rules/jobs/${jobId}`);
        if (!res.ok) return;
        const data: WriteJobState = await res.json();
        if (cancelled) return;
        setJob(data);
        if (data.status === "running") {
          timer = window.setTimeout(poll, 900);
        } else {
          setWriting(false);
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

  const avgLabel = (code: number | null) =>
    avgRules.find((x) => x.code === code)?.label ?? (code ? String(code) : "未设置");
  const rankLabel = (code: number | null) =>
    rankOptions.find((x) => x.code === code)?.label ?? "—";

  const selectRow = (row: SubbidRuleRow) => {
    setSelectedId(row.subbid_id);
    setEditBusiness(row.target_business);
    setEditTechnical(row.target_technical);
    setEditRanks([...row.target_ranks.slice(0, 6)]);
  };

  const handleRead = async (e: React.FormEvent) => {
    e.preventDefault();
    const code = projectCode.trim();
    if (!code) return;
    setReading(true);
    setErrorInfo(null);
    setSessionId(null);
    setRows([]);
    setJob(null);
    appendLocalLog(`[预检] 正在读取项目 ${code} 的分标与当前报表规则...`);
    try {
      const res = await fetch("/api/v1/report-rules/read", {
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
            : { message: String(data.detail || "读取失败") };
        setErrorInfo(detail);
        appendLocalLog(`[失败] ${detail.message}`);
      } else {
        setSessionId(data.session_id);
        setProjectName(data.project_name || code);
        const list: SubbidRuleRow[] = data.rows ?? [];
        setRows(list);
        if (list.length > 0) selectRow(list[0]);
        appendLocalLog(`[预检] 读取成功：${data.project_name || code}，共 ${list.length} 个分标。`);
      }
    } catch {
      setErrorInfo({ message: "连接本机报表规则服务失败" });
      appendLocalLog("[失败] 连接本机报表规则服务失败");
    } finally {
      setReading(false);
    }
  };

  const validateEditorRanks = (): string | null => {
    if (!editRanks[0]) return "至少必须设置第一排序";
    const configured = editRanks.filter((v): v is number => v != null);
    if (configured.length !== new Set(configured).size) return "同一分标的排序规则不能重复";
    for (let i = 1; i < 6; i++) {
      if (editRanks[i] && !editRanks[i - 1]) return "排序规则必须连续设置，中间不能留空";
    }
    return null;
  };

  const applyEditor = (toAll: boolean) => {
    const err = validateEditorRanks();
    if (err) {
      setErrorInfo({ message: err });
      return;
    }
    setErrorInfo(null);
    setRows((prev) =>
      prev.map((r) =>
        toAll || r.subbid_id === selectedId
          ? {
              ...r,
              target_business: editBusiness,
              target_technical: editTechnical,
              target_ranks: [...editRanks],
            }
          : r
      )
    );
    appendLocalLog(
      toAll
        ? `已将当前编辑规则批量应用到全部 ${rows.length} 个分标（尚未写入系统）。`
        : `已更新选中分标的目标规则（尚未写入系统）。`
    );
  };

  const handleWrite = async () => {
    if (!sessionId || rows.length === 0) return;
    const confirmed = window.confirm(
      `确认写入 ${rows.length} 个分标的平均分与排序规则吗？程序将按「先平均分、后排序」顺序写入并逐项回读核验，不会自动撤销。`
    );
    if (!confirmed) return;
    setWriting(true);
    setErrorInfo(null);
    try {
      const res = await fetch("/api/v1/report-rules/write", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          session_id: sessionId,
          rules: rows.map((r) => ({
            subbid_id: r.subbid_id,
            target_business: r.target_business,
            target_technical: r.target_technical,
            target_ranks: r.target_ranks,
          })),
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        setErrorInfo({ message: String(data.detail || "启动写入失败") });
        setWriting(false);
      } else {
        setJobId(data.job_id);
      }
    } catch {
      setErrorInfo({ message: "写入请求失败" });
      setWriting(false);
    }
  };

  const displayLogs: LogEntry[] = job
    ? job.logs.map((entry) => ({ at: entry.at.slice(11), message: entry.message }))
    : localLogs;

  return (
    <ToolWorkspaceLayout
      steps={["1 读取分标与现状", "2 逐分标或批量配置", "3 确认写入并回读核验"]}
      activeStep={job ? 2 : rows.length > 0 ? 1 : 0}
      headerNote="先平均分后排序，写后自动回读核验"
      memos={REPORT_RULES_MEMOS}
      logs={displayLogs}
      logTitle="写入与回读核验日志（最新在上）"
      logProgress={job ? job.progress : null}
      logStatus={job?.status ?? (reading ? "running" : "idle")}
      emptyLogHint="等待执行操作。点击左侧【读取并预检】拉取项目分标现状后，配置并写入日志会显示在这里。"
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

      {/* Step 1: Project Selection & Read */}
      <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs">
        <h3 className="text-xs font-semibold text-teal-800">1 · 选择项目与读取现状</h3>
        {site === "ecp" && (
          <div className="mt-3 rounded-xl border border-amber-300 bg-amber-50 px-3.5 py-2 text-xs text-amber-900">
            <strong>ECP 读写待 Windows 现场验证。</strong>基准脚本连接 ETP 内网。写入前请核对平均分和六级排序，写入后与 ECP 页面逐项比对。
          </div>
        )}
        <form onSubmit={handleRead} className="mt-3 space-y-3">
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

          <div className="grid grid-cols-2 gap-3">
            <button
              type="submit"
              disabled={reading || writing || !projectCode.trim()}
              className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-sky-300 bg-sky-50 px-4 py-2.5 text-xs font-semibold text-sky-800 hover:bg-sky-100 disabled:opacity-50"
            >
              {reading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Search className="h-3.5 w-3.5" />}
              1 读取并预检
            </button>
            <button
              type="button"
              disabled={!sessionId || rows.length === 0 || writing}
              onClick={() => void handleWrite()}
              className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-teal-600 px-4 py-2.5 text-xs font-semibold text-white hover:bg-teal-700 disabled:opacity-50"
            >
              {writing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
              2 确认写入并回读核验
            </button>
          </div>
        </form>

      </section>

      {job?.status === "succeeded" && (
        <div className="flex items-center gap-2 rounded-2xl border border-emerald-200 bg-emerald-50 p-4 text-xs font-semibold text-emerald-900">
          <CheckCircle2 className="h-4 w-4 text-emerald-600" />
          全部 {job.verified_count}/{job.total_count} 个分标写入并回读核验通过！
        </div>
      )}
      {job?.status === "failed" && (
        <div className="flex items-center gap-2 rounded-2xl border border-rose-200 bg-rose-50 p-4 text-xs text-rose-800">
          <ShieldAlert className="h-4 w-4 shrink-0 text-rose-600" />
          写入已停止：{job.error}
        </div>
      )}

      {/* Step 2: Subbid Table + Rule Editor */}
      {rows.length > 0 && (
        <>
          <section className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-xs">
            <div className="border-b border-slate-100 px-4 py-3 text-xs font-semibold text-slate-800">
              {projectName} · 共读取 {rows.length} 个分标（点击行可在下方编辑单分标规则）
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="bg-slate-50 font-semibold text-slate-500">
                  <tr>
                    <th className="px-3 py-2">分标名称</th>
                    <th className="px-2.5 py-2">商务平均分</th>
                    <th className="px-2.5 py-2">技术平均分</th>
                    {RANK_SLOTS.map((s) => (
                      <th key={s} className="px-2 py-2">{s}</th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {rows.map((r) => (
                    <tr
                      key={r.subbid_id}
                      onClick={() => selectRow(r)}
                      className={`cursor-pointer transition ${
                        selectedId === r.subbid_id ? "bg-teal-50/70" : "hover:bg-slate-50"
                      }`}
                    >
                      <td className="px-3 py-2 font-medium text-slate-900">{r.subbid_name}</td>
                      <td className="px-2.5 py-2 text-slate-700">{avgLabel(r.target_business)}</td>
                      <td className="px-2.5 py-2 text-slate-700">{avgLabel(r.target_technical)}</td>
                      {r.target_ranks.slice(0, 6).map((rk, i) => (
                        <td key={i} className="px-2 py-2 text-slate-600">{rankLabel(rk)}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="flex items-center gap-1.5 text-xs font-semibold text-teal-800">
                <Settings2 className="h-4 w-4" />
                规则编辑区（当前：{rows.find((x) => x.subbid_id === selectedId)?.subbid_name ?? "未选"}）
              </h3>
              <div className="flex gap-2">
                <button
                  type="button"
                  onClick={() => applyEditor(false)}
                  className="rounded-xl bg-slate-900 px-3 py-1.5 text-xs font-semibold text-white hover:bg-slate-800"
                >
                  应用到选中分标
                </button>
                <button
                  type="button"
                  onClick={() => applyEditor(true)}
                  className="rounded-xl border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                >
                  批量应用到全部分标
                </button>
              </div>
            </div>

            <div className="mt-3 grid grid-cols-1 gap-3 md:grid-cols-2">
              <div>
                <label className="mb-1 block text-[11px] font-medium text-slate-600">商务平均分规则</label>
                <select
                  value={editBusiness}
                  onChange={(e) => setEditBusiness(Number(e.target.value))}
                  className="w-full rounded-xl border border-slate-200 bg-slate-50 px-2.5 py-2 text-xs"
                >
                  {avgRules.map((o) => (
                    <option key={o.code} value={o.code}>{o.label}</option>
                  ))}
                </select>
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-medium text-slate-600">技术平均分规则</label>
                <select
                  value={editTechnical}
                  onChange={(e) => setEditTechnical(Number(e.target.value))}
                  className="w-full rounded-xl border border-slate-200 bg-slate-50 px-2.5 py-2 text-xs"
                >
                  {avgRules.map((o) => (
                    <option key={o.code} value={o.code}>{o.label}</option>
                  ))}
                </select>
              </div>
            </div>

            <div className="mt-3 grid grid-cols-2 gap-2.5 md:grid-cols-3">
              {RANK_SLOTS.map((slot, idx) => (
                <div key={slot}>
                  <label className="mb-1 block text-[11px] font-medium text-slate-500">{slot}</label>
                  <select
                    value={editRanks[idx] ?? ""}
                    onChange={(e) => {
                      const val = e.target.value ? Number(e.target.value) : null;
                      setEditRanks((prev) => prev.map((v, i) => (i === idx ? val : v)));
                    }}
                    className="w-full rounded-xl border border-slate-200 bg-slate-50 px-2 py-1.5 text-xs"
                  >
                    <option value="">-- 不设置 --</option>
                    {rankOptions.map((o) => (
                      <option key={o.code} value={o.code}>{o.label}</option>
                    ))}
                  </select>
                </div>
              ))}
            </div>
          </section>
        </>
      )}
    </ToolWorkspaceLayout>
  );
}
