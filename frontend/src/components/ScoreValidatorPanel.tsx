import { useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Download,
  FileSpreadsheet,
  Loader2,
  Play,
  Upload,
} from "lucide-react";
import ToolWorkspaceLayout, { type LogEntry } from "./ToolWorkspaceLayout";

interface FileMeta {
  file_id: string;
  filename: string;
  download_url: string;
}

interface LookupSheetSummary {
  sheet_name: string;
  total_elements: number;
  objective_count: number;
  objective_items: string[];
}

interface SheetValidationSummary {
  sheet_name: string;
  objective_columns: number;
  total_columns: number;
  objective_issues: number;
  total_issues: number;
  objective_rows: Array<Record<string, unknown>>;
  total_rows: Array<Record<string, unknown>>;
}

interface ValidationResult {
  file_count: number;
  elem_row: number;
  max_total_diff: number;
  objective_report_file: FileMeta;
  total_report_file: FileMeta;
  sheets: SheetValidationSummary[];
}

const VALIDATOR_MEMOS = [
  "纯本地离线工具，无需登录浏览器，ETP 与 ECP 导出的打分表通用。",
  "第一步自动识别指定行中已标黄/填充底色的要素为「客观分」；生成对照表后可下载微调再重新上传。",
  "第二步批量上传同一标段/评标组的全部专家打分表（至少 2 份），系统横向检查客观分一致性、未评分项与超半数重复分。",
  "「总分分差预警阈值」由你按项目要求自行设定（不写死），超出阈值的供应商行会在总分结果表中高亮预警。",
];

export default function ScoreValidatorPanel() {
  const [elemRow, setElemRow] = useState("4");
  const [maxTotalDiff, setMaxTotalDiff] = useState("7");

  const [sourceTemplateFile, setSourceTemplateFile] = useState<File | null>(null);
  const [lookupFile, setLookupFile] = useState<FileMeta | null>(null);
  const [lookupSheets, setLookupSheets] = useState<LookupSheetSummary[]>([]);
  const [generatingLookup, setGeneratingLookup] = useState(false);

  const [scoreFiles, setScoreFiles] = useState<File[]>([]);
  const [validating, setValidating] = useState(false);
  const [result, setResult] = useState<ValidationResult | null>(null);
  const [activeSheetIdx, setActiveSheetIdx] = useState(0);
  const [resultTab, setResultTab] = useState<"objective" | "total">("objective");
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [logs, setLogs] = useState<LogEntry[]>([]);

  const appendLog = (message: string) => {
    const at = new Date().toTimeString().slice(0, 8);
    setLogs((prev) => [{ at, message }, ...prev].slice(0, 80));
  };

  const handleGenerateLookup = async () => {
    if (!sourceTemplateFile) {
      setErrorMsg("请先选择一份已标黄的空白模板或专家打分表（.xlsx）");
      return;
    }
    const rowNum = Number(elemRow);
    if (!Number.isInteger(rowNum) || rowNum < 1) {
      setErrorMsg("打分要素所在行号必须是正整数");
      return;
    }
    setGeneratingLookup(true);
    setErrorMsg(null);
    appendLog(`正在解析 ${sourceTemplateFile.name}（第 ${rowNum} 行）生成客观分对照表...`);
    try {
      const fd = new FormData();
      fd.append("elem_row", String(rowNum));
      fd.append("source_file", sourceTemplateFile);
      const res = await fetch("/api/v1/score-validator/generate-lookup", {
        method: "POST",
        body: fd,
      });
      const data = await res.json();
      if (!res.ok) {
        setErrorMsg(data.detail || "生成客观分对照表失败");
        appendLog(`[失败] ${data.detail || "生成客观分对照表失败"}`);
      } else {
        setLookupFile(data.lookup_file);
        setLookupSheets(data.sheets ?? []);
        appendLog(`客观分对照表生成成功：共识别 ${(data.sheets ?? []).length} 个工作表。`);
      }
    } catch {
      setErrorMsg("连接本机校验服务失败");
      appendLog("[失败] 连接本机校验服务失败");
    } finally {
      setGeneratingLookup(false);
    }
  };

  const handleUploadLookup = async (file: File | undefined) => {
    if (!file) return;
    setGeneratingLookup(true);
    setErrorMsg(null);
    appendLog(`正在上传自定义客观分对照表：${file.name}...`);
    try {
      const fd = new FormData();
      fd.append("lookup_file", file);
      const res = await fetch("/api/v1/score-validator/upload-lookup", {
        method: "POST",
        body: fd,
      });
      const data = await res.json();
      if (!res.ok) {
        setErrorMsg(data.detail || "上传客观分对照表失败");
        appendLog(`[失败] ${data.detail || "上传客观分对照表失败"}`);
      } else {
        setLookupFile(data.lookup_file);
        setLookupSheets([]);
        appendLog(`已加载对照表：${data.lookup_file.filename}。`);
      }
    } catch {
      setErrorMsg("上传对照表失败");
      appendLog("[失败] 上传对照表失败");
    } finally {
      setGeneratingLookup(false);
    }
  };

  const handleValidate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!lookupFile) {
      setErrorMsg("请先生成或上传客观分对照表！");
      return;
    }
    if (scoreFiles.length < 2) {
      setErrorMsg("请至少选择 2 份专家打分表（.xlsx）进行横向校验！");
      return;
    }
    const diffNum = Number(maxTotalDiff);
    if (Number.isNaN(diffNum) || diffNum < 0) {
      setErrorMsg("请输入有效的总分分差预警阈值（非负数字）");
      return;
    }

    setValidating(true);
    setErrorMsg(null);
    appendLog(`开始校验 ${scoreFiles.length} 份专家打分表（总分分差阈值：${diffNum} 分）...`);
    try {
      const fd = new FormData();
      fd.append("elem_row", String(Number(elemRow)));
      fd.append("max_total_diff", String(diffNum));
      fd.append("lookup_file_id", lookupFile.file_id);
      scoreFiles.forEach((f) => fd.append("score_files", f));
      const res = await fetch("/api/v1/score-validator/validate", {
        method: "POST",
        body: fd,
      });
      const data = await res.json();
      if (!res.ok) {
        setErrorMsg(data.detail || "校验失败");
        appendLog(`[失败] ${data.detail || "校验失败"}`);
      } else {
        setResult(data);
        setActiveSheetIdx(0);
        const totalIssues = (data.sheets ?? []).reduce(
          (acc: number, s: SheetValidationSummary) => acc + s.objective_issues + s.total_issues,
          0
        );
        appendLog(
          totalIssues === 0
            ? `校验完成：${data.file_count} 份打分表未发现客观分差异或总分预警。`
            : `[提醒] 校验完成：共发现 ${totalIssues} 条客观分差异或总分预警，请在左侧核查并下载结果表。`
        );
      }
    } catch {
      setErrorMsg("执行打分校验时发生网络错误");
      appendLog("[失败] 执行打分校验时发生网络错误");
    } finally {
      setValidating(false);
    }
  };

  const activeSheet = result?.sheets[activeSheetIdx] ?? null;
  const previewRows =
    activeSheet == null
      ? []
      : resultTab === "objective"
        ? activeSheet.objective_rows
        : activeSheet.total_rows;
  const previewCols = previewRows.length > 0 ? Object.keys(previewRows[0]) : [];

  return (
    <ToolWorkspaceLayout
      steps={["1 生成/上传对照表", "2 批量上传打分表", "3 核查差异与下载报告"]}
      activeStep={result ? 2 : lookupFile ? 1 : 0}
      headerNote="纯本地离线校验 · 零浏览器依赖 · ETP/ECP 通用"
      memos={VALIDATOR_MEMOS}
      logs={logs}
      logTitle="校验运行日志（最新在上）"
      logStatus={validating || generatingLookup ? "running" : result ? "succeeded" : "idle"}
      emptyLogHint="等待上传表格。生成客观分对照表或执行批量打分校验后，记录会显示在这里。"
    >
      {errorMsg && (
        <div className="flex items-center justify-between rounded-xl border border-rose-200 bg-rose-50 px-4 py-2.5 text-xs text-rose-800">
          <span>{errorMsg}</span>
          <button onClick={() => setErrorMsg(null)} className="font-medium underline">
            关闭
          </button>
        </div>
      )}

      {/* Step 1: Lookup Table */}
      <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-xs font-semibold text-teal-800">1 · 生成或上传客观分对照表</h3>
          <div className="flex items-center gap-2 text-xs">
            <label className="font-medium text-slate-600">要素所在行号</label>
            <input
              type="number"
              min={1}
              max={100}
              value={elemRow}
              onChange={(e) => setElemRow(e.target.value)}
              className="w-16 rounded-lg border border-slate-200 bg-slate-50 px-2 py-1 text-center font-mono text-xs text-slate-900"
            />
          </div>
        </div>

        <div className="mt-3 space-y-2.5">
          <label className="flex cursor-pointer items-center gap-2 rounded-xl border border-dashed border-slate-300 bg-slate-50 px-3.5 py-2 text-xs text-slate-600 hover:border-teal-400">
            <FileSpreadsheet className="h-4 w-4 shrink-0 text-teal-600" />
            <span className="truncate">
              {sourceTemplateFile
                ? sourceTemplateFile.name
                : "选择已标黄的空白模板或任意一份专家打分表 (.xlsx)"}
            </span>
            <input
              type="file"
              accept=".xlsx"
              className="hidden"
              onChange={(e) => setSourceTemplateFile(e.target.files?.[0] ?? null)}
            />
          </label>
          <div className="grid grid-cols-2 gap-2.5">
            <button
              disabled={generatingLookup || !sourceTemplateFile}
              onClick={() => void handleGenerateLookup()}
              className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-slate-900 px-3.5 py-2 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
            >
              {generatingLookup ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Play className="h-3.5 w-3.5" />
              )}
              生成客观分对照表
            </button>
            <label className="inline-flex cursor-pointer items-center justify-center gap-1.5 rounded-xl border border-sky-300 bg-sky-50 px-3.5 py-2 text-xs font-semibold text-sky-800 hover:bg-sky-100">
              <Upload className="h-3.5 w-3.5" />
              直接上传已有对照表
              <input
                type="file"
                accept=".xlsx"
                className="hidden"
                onChange={(e) => void handleUploadLookup(e.target.files?.[0])}
              />
            </label>
          </div>
        </div>

        {lookupFile && (
          <div className="mt-3 rounded-xl border border-emerald-200 bg-emerald-50/50 p-3 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="flex items-center gap-1.5 font-semibold text-emerald-900">
                <CheckCircle2 className="h-4 w-4 text-emerald-600" />
                当前对照表：{lookupFile.filename}
              </span>
              <a
                href={lookupFile.download_url}
                className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-2.5 py-1 font-medium text-white hover:bg-emerald-700"
              >
                <Download className="h-3.5 w-3.5" />
                下载核对
              </a>
            </div>
            {lookupSheets.length > 0 && (
              <div className="mt-2 flex flex-wrap gap-1.5">
                {lookupSheets.map((s) => (
                  <span
                    key={s.sheet_name}
                    className="rounded-md bg-white px-2 py-1 text-[11px] text-slate-700 shadow-2xs"
                  >
                    {s.sheet_name}：共 {s.total_elements} 项，客观分{" "}
                    <strong className="text-teal-700">{s.objective_count}</strong> 项
                  </span>
                ))}
              </div>
            )}
          </div>
        )}
      </section>

      {/* Step 2: Upload Expert Score Files & Run Validation */}
      <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs">
        <h3 className="text-xs font-semibold text-teal-800">2 · 批量上传专家打分表并执行校验</h3>
        <form onSubmit={handleValidate} className="mt-3 space-y-3">
          <div className="grid grid-cols-1 gap-3 md:grid-cols-12">
            <div className="md:col-span-8">
              <label className="mb-1 block text-[11px] font-medium text-slate-500">
                选择全部专家打分表（支持多选 .xlsx）
              </label>
              <label className="flex cursor-pointer items-center gap-2 rounded-xl border border-dashed border-slate-300 bg-slate-50 px-3 py-2 text-xs text-slate-600 hover:border-teal-400">
                <Upload className="h-4 w-4 shrink-0 text-teal-600" />
                <span className="truncate">
                  {scoreFiles.length > 0
                    ? `已选 ${scoreFiles.length} 份：${scoreFiles.map((f) => f.name).join("、")}`
                    : "批量选择专家打分表（至少 2 份）"}
                </span>
                <input
                  type="file"
                  accept=".xlsx"
                  multiple
                  className="hidden"
                  onChange={(e) => setScoreFiles(Array.from(e.target.files ?? []))}
                />
              </label>
            </div>
            <div className="md:col-span-4">
              <label className="mb-1 block text-[11px] font-medium text-slate-500">
                总分分差预警阈值（分）
              </label>
              <input
                type="number"
                step="0.5"
                min={0}
                value={maxTotalDiff}
                onChange={(e) => setMaxTotalDiff(e.target.value)}
                className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 font-mono text-xs text-slate-900"
              />
            </div>
          </div>

          <button
            type="submit"
            disabled={validating || !lookupFile || scoreFiles.length < 2}
            className="inline-flex w-full items-center justify-center gap-1.5 rounded-xl bg-teal-600 px-4 py-2.5 text-xs font-semibold text-white hover:bg-teal-700 disabled:opacity-50"
          >
            {validating ? <Loader2 className="h-4 w-4 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
            开始批量校验
          </button>
        </form>
      </section>

      {/* Step 3: Validation Results */}
      {result && (
        <section className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-emerald-200 bg-white p-4 shadow-xs">
            <div>
              <h3 className="text-xs font-semibold text-slate-900">
                校验完成（{result.file_count} 份打分表 · 阈值 {result.max_total_diff} 分）
              </h3>
            </div>
            <div className="flex flex-wrap gap-2">
              <a
                href={result.objective_report_file.download_url}
                className="inline-flex items-center gap-1 rounded-xl bg-teal-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-teal-700"
              >
                <Download className="h-3.5 w-3.5" />
                客观分结果表
              </a>
              <a
                href={result.total_report_file.download_url}
                className="inline-flex items-center gap-1 rounded-xl bg-slate-900 px-3 py-1.5 text-xs font-semibold text-white hover:bg-slate-800"
              >
                <Download className="h-3.5 w-3.5" />
                总分结果表
              </a>
            </div>
          </div>

          {activeSheet && (
            <div className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-xs">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 px-4 py-2.5">
                <div className="flex flex-wrap gap-1.5">
                  {result.sheets.map((sh, idx) => (
                    <button
                      key={sh.sheet_name}
                      onClick={() => setActiveSheetIdx(idx)}
                      className={`rounded-lg px-2.5 py-1 text-xs font-medium transition ${
                        idx === activeSheetIdx
                          ? "bg-teal-600 text-white"
                          : "bg-slate-100 text-slate-600 hover:bg-slate-200"
                      }`}
                    >
                      {sh.sheet_name}
                      {(sh.objective_issues > 0 || sh.total_issues > 0) && (
                        <span className="ml-1 rounded-full bg-amber-400 px-1.5 text-[10px] font-bold text-slate-950">
                          {sh.objective_issues + sh.total_issues}
                        </span>
                      )}
                    </button>
                  ))}
                </div>

                <div className="flex rounded-xl bg-slate-100 p-0.5 text-xs font-medium">
                  <button
                    onClick={() => setResultTab("objective")}
                    className={`rounded-lg px-2.5 py-1 ${
                      resultTab === "objective"
                        ? "bg-white font-semibold text-teal-800 shadow-xs"
                        : "text-slate-500"
                    }`}
                  >
                    客观分（{activeSheet.objective_issues}）
                  </button>
                  <button
                    onClick={() => setResultTab("total")}
                    className={`rounded-lg px-2.5 py-1 ${
                      resultTab === "total"
                        ? "bg-white font-semibold text-teal-800 shadow-xs"
                        : "text-slate-500"
                    }`}
                  >
                    总分预警（{activeSheet.total_issues}）
                  </button>
                </div>
              </div>

              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="bg-slate-50 font-semibold text-slate-500">
                    <tr>
                      {previewCols.map((col) => (
                        <th key={col} className="whitespace-nowrap px-3 py-2">
                          {col}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {previewRows.map((row, ri) => {
                      const isClean = row["行号"] === 0;
                      return (
                        <tr key={ri} className={isClean ? "bg-emerald-50/40" : "hover:bg-amber-50/30"}>
                          {previewCols.map((col) => (
                            <td key={col} className="max-w-xs whitespace-pre-wrap px-3 py-1.5 text-slate-700">
                              {col === "差异说明" && !isClean ? (
                                <span className="inline-flex items-center gap-1 font-medium text-amber-800">
                                  <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-amber-600" />
                                  {String(row[col] ?? "")}
                                </span>
                              ) : (
                                String(row[col] ?? "")
                              )}
                            </td>
                          ))}
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </section>
      )}
    </ToolWorkspaceLayout>
  );
}
