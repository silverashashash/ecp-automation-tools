from __future__ import annotations

import math
import os
import re
from collections import defaultdict
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side


FIELD_LABELS = {
    "sub_name": "分标名称",
    "sub_code": "分标编号",
    "pkg_name": "包号",
    "req_code": "采购申请标识",
    "spec_id": "技术规范书编码",
}

FIELD_ALIASES = {
    "sub_name": ("分标名称",),
    "sub_code": ("分标编号",),
    "pkg_name": ("包号", "分包名称"),
    "req_code": ("采购申请标识", "采购申请号"),
    "spec_id": ("技术规范书ID", "技术规范书编码", "技术规范书ID编码"),
}

CORE_FIELDS = ("sub_name", "sub_code", "pkg_name", "req_code")


def _header_key(value: Any) -> str:
    return re.sub(r"[\s　_\-:：()（）]+", "", str(value or "")).lower()


ALIAS_LOOKUP = {
    _header_key(alias): field
    for field, aliases in FIELD_ALIASES.items()
    for alias in aliases
}
ECP_FIELD_ALIASES = {
    **FIELD_ALIASES,
    "req_code": ("采购申请标识", "采购申请号", "采购申请唯一标识"),
    "spec_id": (
        "技术规范书ID", "技术规范书Id", "技术规范书id", "技术规范书ID号",
        "技术规范书编码", "技术规范书编号", "技术规范书ID编码",
    ),
}
ECP_SPEC_KEYS = (
    "techSpecCode", "techSpecId", "techSpecBookId", "tecSpecId", "tecSpecBookId",
    "technicalSpecificationId", "技术规范书ID", "techSpecBookCode", "techSpecNo",
    "tecSpecCode", "technicalSpecificationCode", "技术规范书编码", "技术规范书编号",
)


def _ecp_text(value: Any) -> str:
    if value is None or isinstance(value, float) and math.isnan(value):
        return ""
    text = str(value).strip()
    return text[:-2] if re.fullmatch(r"\d+\.0", text) else text


def ecp_request_code(value: Any) -> str:
    text = _ecp_text(value)
    return text[:-5] if re.fullmatch(r"\d{10}00010", text) else text


def clean_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and math.isnan(value):
        return ""
    return re.sub(r"[\s　]+", " ", str(value)).strip()


def clean_identifier(value: Any) -> str:
    text = clean_text(value).replace(" ", "")
    if re.fullmatch(r"\d+\.0+", text):
        return text.split(".", 1)[0]
    return text


def normalize_package(value: Any) -> str:
    text = clean_text(value)
    if not text:
        return ""
    matched = re.fullmatch(r"包\s*(\d+)", text)
    if not matched and re.fullmatch(r"\d+(?:\.0+)?", text):
        matched_num = int(float(text))
        return f"包{matched_num}" if matched_num > 0 else text
    return f"包{int(matched.group(1))}" if matched and int(matched.group(1)) > 0 else text


def package_sequence(value: Any) -> int | None:
    pkg_name = normalize_package(value)
    matched = re.fullmatch(r"包(\d+)", pkg_name)
    if not matched or int(matched.group(1)) < 1:
        return None
    return int(matched.group(1))


def read_excel_sheets_raw(path: str) -> dict[str, list[list[Any]]]:
    """Read workbook sheets as raw 2D lists via openpyxl (zero pandas requirement for .xlsx)."""
    if path.lower().endswith(".xls"):
        try:
            import pandas as pd  # type: ignore

            sheets = pd.read_excel(path, sheet_name=None, header=None, dtype=str)
            return {
                str(name): df.fillna("").values.tolist()
                for name, df in sheets.items()
            }
        except Exception as exc:
            raise ValueError(f"读取 .xls 文件失败，请另存为 .xlsx 后重试：{exc}") from exc

    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        result: dict[str, list[list[Any]]] = {}
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            result[sheet_name] = [list(row) for row in ws.iter_rows(values_only=True)]
        return result
    finally:
        wb.close()


def read_simple_table(path: str, site: str = "etp") -> tuple[list[str], list[dict[str, str]]]:
    """Read first sheet of an .xlsx/.xls file where row 1 is headers."""
    sheets = read_excel_sheets_raw(path)
    if not sheets:
        return [], []
    first_rows = next(iter(sheets.values()))
    if not first_rows:
        return [], []
    headers = [clean_text(h) for h in first_rows[0]]
    rows: list[dict[str, str]] = []
    for raw_row in first_rows[1:]:
        item: dict[str, str] = {}
        for idx, col_name in enumerate(headers):
            if not col_name:
                continue
            val = raw_row[idx] if idx < len(raw_row) else ""
            if site == "ecp":
                item[col_name] = ecp_request_code(val) if col_name == "采购申请标识" else _ecp_text(val)
            else:
                item[col_name] = clean_identifier(val) if col_name in ("采购申请标识", "分标编号") else clean_text(val)
        rows.append(item)
    return headers, rows


def _demand_columns(header_row, site):
    columns = {}
    if site == "ecp":
        headers = [_ecp_text(value).replace("\n", "").replace("\r", "") for value in header_row]
        for field, aliases in ECP_FIELD_ALIASES.items():
            for alias in aliases:
                if alias in headers:
                    columns[field] = headers.index(alias)
                    break
    else:
        for idx, value in enumerate(header_row):
            field = ALIAS_LOOKUP.get(_header_key(value))
            if field:
                columns.setdefault(field, idx)
    return columns


def load_demand_workbook(path: str, site: str = "etp"):
    """按站点的需求表表头与标识规则读取工作簿。"""
    if not path or not os.path.isfile(path):
        raise ValueError("请选择有效的需求一览表。")
    try:
        sheets = read_excel_sheets_raw(path)
    except Exception as exc:
        raise ValueError(f"读取需求一览表失败：{exc}") from exc

    records = []
    recognized_sheets = []
    recognized_fields = set()
    best_fields = set()
    for sheet_name, raw_rows in sheets.items():
        header_row = None
        column_map = None
        scan_count = len(raw_rows) if site == "ecp" else min(30, len(raw_rows))
        for row_no in range(scan_count):
            candidate = _demand_columns(raw_rows[row_no], site)
            if len(candidate) > len(best_fields):
                best_fields = set(candidate)
            if all(field in candidate for field in CORE_FIELDS):
                header_row, column_map = row_no, candidate
                break
        if header_row is None or column_map is None:
            continue

        recognized_sheets.append(sheet_name)
        recognized_fields.update(column_map)
        for row_no in range(header_row + 1, len(raw_rows)):
            row = raw_rows[row_no]
            record: dict[str, Any] = {}
            for field, col_no in column_map.items():
                raw_val = row[col_no] if col_no < len(row) else ""
                if site == "ecp":
                    record[field] = _ecp_text(raw_val)
                    if field == "req_code":
                        record["raw_req_code"] = record[field]
                        record[field] = ecp_request_code(raw_val)
                elif field in ("req_code", "spec_id"):
                    record[field] = clean_identifier(raw_val)
                elif field == "pkg_name":
                    record[field] = normalize_package(raw_val)
                else:
                    record[field] = clean_text(raw_val)
            for field in FIELD_LABELS:
                record.setdefault(field, "")
            if not any(record[field] for field in CORE_FIELDS + ("spec_id",)):
                continue
            record["_sheet"] = str(sheet_name)
            record["_row"] = row_no + 1
            records.append(record)
        if site == "ecp":
            break

    if not recognized_sheets:
        found = "、".join(FIELD_LABELS[f] for f in FIELD_LABELS if f in best_fields) or "无"
        needed = "、".join(FIELD_LABELS[f] for f in CORE_FIELDS)
        raise ValueError(f"未识别到需求一览表表头。至少需要：{needed}；当前识别到：{found}。")
    if not records:
        raise ValueError("需求一览表已识别，但没有可用数据行。")
    return records, recognized_sheets, recognized_fields


def consolidate_records(records):
    merged: dict[str, dict[str, Any]] = {}
    conflicts: dict[str, set[str]] = defaultdict(set)
    missing_req = []
    for record in records:
        req_code = record["req_code"]
        if not req_code:
            missing_req.append(record)
            continue
        if req_code not in merged:
            merged[req_code] = dict(record)
            merged[req_code]["_sources"] = [(record["_sheet"], record["_row"])]
            continue
        target = merged[req_code]
        target["_sources"].append((record["_sheet"], record["_row"]))
        for field in ("sub_name", "sub_code", "pkg_name", "spec_id"):
            old, new = target.get(field, ""), record.get(field, "")
            if old and new and old != new:
                conflicts[req_code].add(field)
            elif not old and new:
                target[field] = new
    return merged, conflicts, missing_req


TECH_SPEC_KEYS = (
    "techSpecCode", "tecSpecCode", "technicalSpecCode",
    "technicalSpecificationCode", "purReqTechSpecCode", "purreqTechSpecCode",
    "specBookCode", "techSpecNo", "technicalSpecNo", "specBookNo",
)


def extract_tech_spec(row: dict[str, Any]) -> tuple[str, str]:
    for key in TECH_SPEC_KEYS:
        value = clean_identifier(row.get(key))
        if value:
            return value, key
    for key, value in row.items():
        normalized = re.sub(r"[^a-z0-9]", "", str(key).lower())
        if (
            ("tech" in normalized or "tec" in normalized)
            and ("spec" in normalized or "standard" in normalized)
            and any(part in normalized for part in ("code", "no"))
        ):
            cleaned = clean_identifier(value)
            if cleaned:
                return cleaned, str(key)
        if "技术规范书" in str(key) and ("编码" in str(key) or "编号" in str(key)):
            cleaned = clean_identifier(value)
            if cleaned:
                return cleaned, str(key)
    return "", ""


def package_continuity_issues(records_by_req: dict[str, dict[str, Any]]) -> dict[str, list[int]]:
    grouped: dict[str, set[int]] = defaultdict(set)
    for record in records_by_req.values():
        if record.get("sub_code") and record.get("pkg_name"):
            seq = package_sequence(record["pkg_name"])
            if seq:
                grouped[record["sub_code"]].add(seq)
    issues: dict[str, list[int]] = {}
    for group_key, used in grouped.items():
        missing = sorted(set(range(1, max(used) + 1)) - used)
        if missing:
            issues[group_key] = missing
    return issues


def collect_etp_snapshot(api, project_code: str, include_packages: bool = False, log=print):
    items, _ = api.getPurprjMaitByCondition(project_code)
    hits = [item for item in items if clean_identifier(item.get("purprjCode")) == project_code]
    if not hits:
        raise ValueError(f"未找到采购项目 {project_code}，请检查编号与采购类型（招标/非招标）！")
    if len(hits) > 1:
        raise ValueError(f"编号 {project_code} 命中 {len(hits)} 个采购项目，无法自动区分。")
    project = hits[0]
    purprj_id = project["purprjId"]
    log(f"项目已定位：{project.get('purprjName', project_code)}")

    subs = api.selectByPurchase(purprj_id)
    sub_by_id = {str(sub.get("subbidId")): sub for sub in subs if sub.get("subbidId") is not None}
    req_view = subs[0]["subbidId"] if subs else -1
    rows, total = api.selectPurreqByPurchase(purprj_id, req=req_view, page_size=500, page_no=1)
    page_no = 1
    while len(rows) < total:
        page_no += 1
        more, _ = api.selectPurreqByPurchase(purprj_id, req=req_view, page_size=500, page_no=page_no)
        if not more:
            break
        rows.extend(more)
    log(f"已拉取项目物料 {len(rows)}/{total} 条。")

    package_by_purreq: dict[str, dict[str, Any]] = {}
    if include_packages:
        for index, sub in enumerate(subs, 1):
            subbid_id = sub.get("subbidId")
            if subbid_id is None:
                continue
            page_no = 1
            detail_rows, detail_total = api.selectPurreqInfo(
                subbid_id, index=2, page_size=500, page_no=page_no
            )
            while len(detail_rows) < detail_total:
                page_no += 1
                more, _ = api.selectPurreqInfo(
                    subbid_id, index=2, page_size=500, page_no=page_no
                )
                if not more:
                    break
                detail_rows.extend(more)
            for detail in detail_rows:
                purreq_id = detail.get("purreqId")
                if purreq_id is not None:
                    package_by_purreq[str(purreq_id)] = dict(detail)
            if index == len(subs) or index % 10 == 0:
                log(f"已读取分包现状：{index}/{len(subs)} 个分标。")

    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    spec_keys: set[str] = set()
    skipped = 0
    for row in rows:
        req_code = clean_identifier(row.get("provReqUniqueCode"))
        if not req_code:
            skipped += 1
            continue
        merged_row = dict(row)
        detail = package_by_purreq.get(str(row.get("purreqId")))
        if detail:
            merged_row.update({k: v for k, v in detail.items() if v not in (None, "")})
        sub = sub_by_id.get(str(merged_row.get("subbidId")))
        spec_id, spec_key = extract_tech_spec(merged_row)
        if spec_key:
            spec_keys.add(spec_key)
        grouped[req_code].append(
            {
                "req_code": req_code,
                "sub_name": clean_text((sub or {}).get("subbidName") or merged_row.get("subbidName")),
                "sub_code": clean_text((sub or {}).get("subbidCode") or merged_row.get("subbidCode")),
                "pkg_name": normalize_package(merged_row.get("bidpkgName")),
                "spec_id": spec_id,
                "purreq_id": str(merged_row.get("purreqId") or ""),
                "raw": merged_row,
            }
        )

    snapshot = {}
    system_conflicts: dict[str, set[str]] = defaultdict(set)
    for req_code, same_rows in grouped.items():
        combined = dict(same_rows[0])
        for field in ("sub_name", "sub_code", "pkg_name", "spec_id"):
            values = {row[field] for row in same_rows if row[field]}
            if len(values) == 1:
                combined[field] = next(iter(values))
            elif len(values) > 1:
                combined[field] = "、".join(sorted(values))
                system_conflicts[req_code].add(field)
            else:
                combined[field] = ""
        snapshot[req_code] = combined
    return {
        "project": project,
        "purprj_id": purprj_id,
        "subs": subs,
        "materials": snapshot,
        "system_conflicts": system_conflicts,
        "spec_keys": sorted(spec_keys),
        "skipped": skipped,
    }


def build_validation_rows(records_by_req, conflicts, missing_req, recognized_fields, snapshot):
    rows = []
    counts: dict[str, int] = defaultdict(int)
    continuity = package_continuity_issues(records_by_req)
    sub_by_code = {
        clean_text(sub.get("subbidCode")): clean_text(sub.get("subbidName"))
        for sub in snapshot["subs"]
        if clean_text(sub.get("subbidCode"))
    }
    spec_available = bool(snapshot["spec_keys"])

    def report_row(record, system, status, problems):
        source = record.get("_sources") or [(record.get("_sheet", ""), record.get("_row", ""))]
        return {
            "需求表工作表": "、".join(sorted({str(item[0]) for item in source if item[0]})),
            "需求表行号": "、".join(str(item[1]) for item in source if item[1] != ""),
            "校验结果": status,
            "问题说明": "；".join(problems),
            "采购申请标识（需求表）": record.get("req_code", ""),
            "采购申请标识（ETP）": system.get("req_code", "") if system else "",
            "分标名称（需求表）": record.get("sub_name", ""),
            "分标名称（ETP）": system.get("sub_name", "") if system else "",
            "分标编号（需求表）": record.get("sub_code", ""),
            "分标编号（ETP）": system.get("sub_code", "") if system else "",
            "包号（需求表）": record.get("pkg_name", ""),
            "包号（ETP）": system.get("pkg_name", "") if system else "",
            "技术规范书编码（需求表）": record.get("spec_id", ""),
            "技术规范书编码（ETP）": system.get("spec_id", "") if system else "",
            "ETP技术规范书字段": "、".join(snapshot["spec_keys"]),
        }

    for req_code, record in records_by_req.items():
        system = snapshot["materials"].get(req_code)
        problems = []
        unavailable = False
        for field in CORE_FIELDS + ("spec_id",):
            if not record.get(field):
                problems.append(f"需求表{FIELD_LABELS[field]}为空")
        if req_code in conflicts:
            labels = "、".join(FIELD_LABELS[f] for f in sorted(conflicts[req_code]))
            problems.append(f"重复采购申请标识的字段冲突：{labels}")
        if record.get("pkg_name") and package_sequence(record["pkg_name"]) is None:
            problems.append(f"包号「{record['pkg_name']}」不是“包+正整数”")
        continuity_key = record.get("sub_code")
        if continuity_key in continuity:
            missing_names = "、".join(f"包{seq}" for seq in continuity[continuity_key])
            problems.append(f"同一分标的包号不连续，缺少：{missing_names}")

        sub_code, sub_name = record.get("sub_code"), record.get("sub_name")
        if sub_code and sub_code not in sub_by_code:
            problems.append(f"ETP中不存在分标编号「{sub_code}」")
        elif sub_code and sub_name and sub_by_code.get(sub_code) != sub_name:
            problems.append(f"分标编号与名称不对应，ETP名称为「{sub_by_code.get(sub_code)}」")

        if not system:
            status = "ETP未找到"
            problems.append("ETP项目中未找到该采购申请标识")
        else:
            if req_code in snapshot["system_conflicts"]:
                labels = "、".join(
                    FIELD_LABELS[f] for f in sorted(snapshot["system_conflicts"][req_code])
                )
                problems.append(f"ETP同一采购申请标识存在多个值：{labels}")
            if "spec_id" not in recognized_fields:
                problems.append("需求表未识别到技术规范书编码列")
            elif not spec_available:
                problems.append("ETP当前接口未返回技术规范书编码，该字段无法校验")
                unavailable = True
            elif record.get("spec_id") and record["spec_id"] != system.get("spec_id"):
                problems.append("技术规范书编码与ETP不一致")

            if system.get("sub_code") and sub_code != system.get("sub_code"):
                problems.append("实际分标编号与需求表不一致")
            if system.get("sub_name") and sub_name != system.get("sub_name"):
                problems.append("实际分标名称与需求表不一致")
            if system.get("pkg_name") and record.get("pkg_name") != system.get("pkg_name"):
                problems.append("实际包号与需求表不一致")

            hard_problems = [p for p in problems if "无法校验" not in p]
            if hard_problems:
                status = "不一致"
            elif unavailable:
                status = "无法完整校验"
            elif not system.get("sub_code") or not system.get("pkg_name"):
                status = "待分标分包"
            else:
                status = "一致"
        rows.append(report_row(record, system, status, problems))
        counts[status] += 1

    for record in missing_req:
        rows.append(
            report_row(record, None, "不一致", ["需求表采购申请标识为空，无法与ETP匹配"])
        )
        counts["不一致"] += 1

    for req_code, system in snapshot["materials"].items():
        if req_code in records_by_req:
            continue
        record = {"req_code": "", "sub_name": "", "sub_code": "", "pkg_name": "", "spec_id": ""}
        rows.append(report_row(record, system, "需求表缺少", ["ETP存在该物料，需求一览表中未找到"]))
        counts["需求表缺少"] += 1

    status_order = {
        "不一致": 0, "ETP未找到": 1, "需求表缺少": 2,
        "无法完整校验": 3, "待分标分包": 4, "一致": 5,
    }
    rows.sort(
        key=lambda row: (
            status_order.get(row["校验结果"], 9),
            row["采购申请标识（需求表）"] or row["采购申请标识（ETP）"],
        )
    )
    return rows, dict(counts), continuity


def _ecp_subbids(subbids):
    return {
        _ecp_text(sub.get("subbidId")): (_ecp_text(sub.get("subbidName")), _ecp_text(sub.get("subbidCode")))
        for sub in subbids if _ecp_text(sub.get("subbidId"))
    }


def ecp_template_rows(materials, subbids):
    names = _ecp_subbids(subbids)
    assignments = {}
    for material in materials:
        code = ecp_request_code(material.get("provReqUniqueCode"))
        if not code:
            raise ValueError("存在缺少采购申请标识的 ECP 系统记录。")
        sub_id = _ecp_text(material.get("subbidId"))
        target = names.get(sub_id, ("", ""))
        if sub_id and not all(target):
            raise ValueError(f"采购申请 {code} 无法确定分标名称和编号。")
        if code in assignments and assignments[code] != target:
            raise ValueError(f"采购申请 {code} 在系统中对应多个分标。")
        assignments[code] = target
    if not assignments:
        raise ValueError("ECP 没有返回可生成模板的采购申请。")
    return [(name, sub_code, code, "") for code, (name, sub_code) in assignments.items()]


def ecp_validation_rows(demands, materials, subbids):
    names = _ecp_subbids(subbids)
    by_code = defaultdict(list)
    for material in materials:
        raw = _ecp_text(material.get("provReqUniqueCode"))
        if raw:
            name, sub_code = names.get(_ecp_text(material.get("subbidId")), ("", ""))
            spec = next((_ecp_text(material[key]) for key in ECP_SPEC_KEYS if _ecp_text(material.get(key))), "")
            by_code[ecp_request_code(raw)].append((name, sub_code, raw, spec))

    def compare(offline, online):
        if not offline:
            return "线下未提供"
        if not online:
            return "ECP未返回"
        return "一致" if offline == online else "不一致"

    rows = []
    for demand in demands:
        matches = by_code.get(demand["req_code"], [])
        online = ["；".join(sorted({m[i] for m in matches if m[i]})) for i in range(4)]
        sub_name, sub_code, original, spec = online
        name_check = compare(demand["sub_name"], sub_name)
        code_check = compare(demand["sub_code"], sub_code)
        spec_check = compare(demand["spec_id"], spec)
        checks = (name_check, code_check, spec_check)
        if not matches:
            status, issue = "未匹配", "当前 ECP 项目中未找到该采购申请标识"
        elif "不一致" in checks:
            status, issue = "不一致", "存在字段不一致，请核对"
        elif any(check != "一致" for check in checks):
            status, issue = "待人工核对", "线下或 ECP 数据不完整"
        else:
            status, issue = "一致", ""
        rows.append({
            "线下分标名称": demand["sub_name"], "ECP分标名称": sub_name, "分标名称核对结果": name_check,
            "线下分标编号": demand["sub_code"], "ECP分标编号": sub_code, "分标编号核对结果": code_check,
            "原采购申请标识": demand["raw_req_code"], "规范化采购申请标识": demand["req_code"],
            "ECP原始采购申请标识": original, "采购申请核对结果": "一致" if matches else "未匹配",
            "线下包号": demand["pkg_name"], "线下技术规范书标识": demand["spec_id"],
            "ECP技术规范书标识": spec, "技术规范书核对结果": spec_check, "总体核对结果": status, "问题说明": issue,
        })
    return rows


def write_validation_report(rows, project_code: str, out_dir: str, site: str = "etp") -> str:
    if site == "ecp":
        wb = Workbook()
        report = wb.active
        report.title = "核对报告"
        exceptions = wb.create_sheet("异常数据")
        headers = list(rows[0])
        for sheet in (report, exceptions):
            sheet.append(headers)
            for cell in sheet[1]:
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill("solid", fgColor="3A9B8F")
                sheet.column_dimensions[cell.column_letter].width = 24
            for row in rows:
                if sheet is report or row["总体核对结果"] != "一致":
                    sheet.append([row[key] for key in headers])
            for data_row in sheet.iter_rows(min_row=2):
                for cell in data_row:
                    cell.number_format = "@"
            sheet.freeze_panes = "A2"
            sheet.auto_filter.ref = sheet.dimensions
        out = os.path.join(out_dir, f"ECP核对报告_{project_code}.xlsx")
        wb.save(out)
        wb.close()
        return out
    headers = [
        "需求表工作表", "需求表行号", "校验结果", "问题说明",
        "采购申请标识（需求表）", "采购申请标识（ETP）",
        "分标名称（需求表）", "分标名称（ETP）",
        "分标编号（需求表）", "分标编号（ETP）",
        "包号（需求表）", "包号（ETP）",
        "技术规范书编码（需求表）", "技术规范书编码（ETP）",
        "ETP技术规范书字段",
    ]
    wb = Workbook()
    ws = wb.active
    ws.title = "校验报告"
    header_fill = PatternFill("solid", fgColor="3A9B8F")
    thin = Side(style="thin", color="D5E2DF")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    status_fills = {
        "一致": PatternFill("solid", fgColor="E2F0D9"),
        "待分标分包": PatternFill("solid", fgColor="FFF2CC"),
        "不一致": PatternFill("solid", fgColor="F4CCCC"),
        "无法完整校验": PatternFill("solid", fgColor="FCE5CD"),
        "ETP未找到": PatternFill("solid", fgColor="F4CCCC"),
        "需求表缺少": PatternFill("solid", fgColor="F4CCCC"),
    }
    for col_no, header in enumerate(headers, 1):
        cell = ws.cell(1, col_no, header)
        cell.fill = header_fill
        cell.font = Font(bold=True, color="FFFFFF")
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = border
    for row_no, row in enumerate(rows, 2):
        values = [row.get(header, "") for header in headers]
        for col_no, value in enumerate(values, 1):
            cell = ws.cell(row_no, col_no, value)
            cell.number_format = "@"
            cell.alignment = Alignment(vertical="center", wrap_text=(col_no == 4))
            cell.border = border
        ws.cell(row_no, 3).fill = status_fills.get(str(row.get("校验结果", "")), PatternFill())
    widths = [16, 12, 14, 48, 25, 25, 28, 28, 28, 28, 14, 14, 26, 26, 24]
    for col_no, width in enumerate(widths, 1):
        ws.column_dimensions[ws.cell(1, col_no).column_letter].width = width
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:O{max(1, len(rows) + 1)}"
    ws.sheet_view.showGridLines = False
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.abspath(os.path.join(out_dir, f"需求一览表校验报告_{project_code}.xlsx"))
    wb.save(out)
    wb.close()
    return out
