from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Mapping, Sequence

from ecp_tools.agent import AgentErrorCode
from ecp_tools.integrations.browser import BrowserCryptoSession
from ecp_tools.integrations.etp import EtpTemplateRelationClient, SessionState

from .config import DesktopAgentConfig
from .errors import AgentCommandError


ProgressReporter = Callable[[int, str], None]
ENABLED_TEMPLATE_USE_FLAG = "130121002"
COLS = {
    "business_preliminary": ("商务初评模板", "BUSSFEVA", "商务"),
    "technical_preliminary": ("技术初评模板", "TECHFEVA", "技术"),
    "business_detailed": ("商务详评模板", "BUSSDEVA", "商务"),
    "technical_detailed": ("技术详评模板", "TECHDEVA", "技术"),
    "price_template": ("价格模板", "PRICEDEVA", "价格"),
}


def _text(value: object) -> str:
    return "" if value is None else str(value).strip()


def _normalize_version(value: object) -> str:
    text = _text(value)
    if len(text) >= 2 and text[0] in "[【(" and text[-1] in "]】)":
        text = text[1:-1].strip()
    if text[:1].lower() == "v":
        text = text[1:].strip()
    try:
        normalized = format(Decimal(text).normalize(), "f")
    except InvalidOperation:
        return text
    return normalized.rstrip("0").rstrip(".") if "." in normalized else normalized


def _version_key(value: object) -> tuple[int, object]:
    normalized = _normalize_version(value)
    try:
        return 1, Decimal(normalized)
    except InvalidOperation:
        return 0, normalized.casefold()


def _ecp_version_key(item: Mapping[str, Any]) -> int:
    # The Windows ECP tool ranks integer versions and gives all other values rank zero.
    version = item.get("ver")
    return version if isinstance(version, int) else 0


def _enabled(item: Mapping[str, Any]) -> bool:
    value = item.get("useFlag")
    if value is None:
        value = item.get("useFlg")
    return str(value).strip() == ENABLED_TEMPLATE_USE_FLAG


def _parse_template_cell(value: str) -> tuple[str, str]:
    name, separator, version = value.partition("|")
    return name.strip(), version.strip() if separator else ""


def _parse_parameters(value: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for part in value.replace("；", ";").split(";"):
        if not part.strip():
            continue
        if "=" not in part:
            raise ValueError(f"参数「{part.strip()}」缺少等号")
        key, item_value = part.split("=", 1)
        if not key.strip():
            raise ValueError("存在空参数名")
        result[key.strip()] = item_value.strip()
    if not result:
        raise ValueError("没有解析到有效参数")
    return result


@dataclass
class _Plan:
    context: Any
    packages: list[dict[str, Any]]
    associations: list[dict[str, Any]]
    parameter_rows: list[dict[str, Any]]
    weight_groups: dict[tuple[float, float, float], list[str]]
    errors: list[str]
    warnings: list[str]


@dataclass
class EtpTemplateRelationTaskHandlers:
    config: DesktopAgentConfig
    session_provider: Callable[[str, str], BrowserCryptoSession]

    def _client(self, payload: Mapping[str, Any], capability: str) -> EtpTemplateRelationClient:
        if capability not in self.config.capabilities:
            raise AgentCommandError(AgentErrorCode.OPERATION_FAILED, "当前设备不支持模板关联")
        site = str(payload.get("site") or "etp")
        environment = "external" if site == "ecp" else str(payload.get("environment") or "external")
        session = self.session_provider(site, environment)
        status = session.status()
        if status.state is not SessionState.READY:
            raise AgentCommandError(AgentErrorCode.NEEDS_LOGIN, status.message)
        return EtpTemplateRelationClient(session, environment, str(payload["procurement_type"]), site=site)

    @staticmethod
    def _package_index(packages: Sequence[Mapping[str, Any]]) -> dict[tuple[str, str], list[str]]:
        result: dict[tuple[str, str], list[str]] = {}
        for item in packages:
            key = (_text(item.get("SUBBIDNAME")), _text(item.get("BIDPKGNAME")))
            package_id = _text(item.get("BIDPKGID"))
            if package_id:
                result.setdefault(key, []).append(package_id)
        return result

    def _build_plan(
        self,
        client: EtpTemplateRelationClient,
        payload: Mapping[str, Any],
        report: ProgressReporter,
    ) -> _Plan:
        context = client.locate_and_activate(str(payload["project_code"]))
        report(18, "项目已定位并激活，正在读取分包和权重类型")
        packages = client.list_packages(context.project_id)
        if not packages:
            raise RuntimeError("项目未读取到可关联的分包")
        package_index = self._package_index(packages)
        all_package_ids = [_text(item.get("BIDPKGID")) for item in packages if item.get("BIDPKGID")]
        weight_types = {
            _text(item.get("wtName")): item.get("purprjScoreWtTypeId")
            for item in client.list_weight_types()
        }
        report(28, f"已读取 {len(packages)} 个分包，正在加载所需模板库")
        rows = [dict(item) for item in payload.get("rows", [])]
        associations: list[dict[str, Any]] = []
        errors: list[str] = []
        warnings: list[str] = []
        is_ecp = client.site == "ecp"
        prefer_lowest = is_ecp and client.procurement_type == "non_tender"

        for key, (label, template_type, weight_name) in COLS.items():
            relevant = [row for row in rows if _text(row.get(key))]
            if not relevant:
                continue
            weight_type_id = weight_types.get(weight_name, 0 if is_ecp and template_type == "PRICEDEVA" else None)
            if weight_type_id is None:
                errors.append(f"{label}：项目没有「{weight_name}」权重类型")
                continue
            if template_type == "PRICEDEVA":
                library = client.list_price_formulas(all_package_ids)
            else:
                library = [
                    item for item in client.list_standard_templates(weight_type_id, template_type)
                    if is_ecp or _enabled(item)
                ]
            by_name: dict[str, list[dict[str, Any]]] = {}
            for item in library:
                name = _text(item.get("fmlName") or item.get("tmplName"))
                if name:
                    by_name.setdefault(name, []).append(item)
            for row in relevant:
                row_number = int(row["row_number"])
                package_key = (_text(row.get("subbid_name")), _text(row.get("package_name")))
                package_ids = package_index.get(package_key)
                if not package_ids:
                    errors.append(f"第 {row_number} 行：找不到分标/分包「{package_key[0]} / {package_key[1]}」")
                    continue
                name, wanted_version = _parse_template_cell(_text(row.get(key)))
                candidates = by_name.get(name, [])
                if not candidates:
                    errors.append(f"第 {row_number} 行 {label}：找不到可关联的模板「{name}」")
                    continue
                chosen: Mapping[str, Any] | None = None
                if template_type == "PRICEDEVA" and (not is_ecp or not wanted_version):
                    chosen = candidates[0]
                elif wanted_version:
                    if is_ecp:
                        chosen = next((item for item in candidates if str(item.get("ver")) == wanted_version), None)
                    else:
                        chosen = next(
                            (item for item in candidates if _normalize_version(item.get("ver")) == _normalize_version(wanted_version)),
                            None,
                        )
                    if chosen is None:
                        versions = [_text(item.get("ver")) for item in candidates]
                        errors.append(f"第 {row_number} 行 {label}：模板「{name}」无版本 {wanted_version}（可选：{versions}）")
                        continue
                else:
                    if is_ecp:
                        choose = min if prefer_lowest else max
                        chosen = choose(candidates, key=_ecp_version_key)
                    else:
                        chosen = max(candidates, key=lambda item: _version_key(item.get("ver")))
                    if len(candidates) > 1:
                        rule = "最低" if prefer_lowest else "最高"
                        warnings.append(f"第 {row_number} 行 {label}：「{name}」自动选择{rule}版本 {_text(chosen.get('ver'))}")
                template_id = chosen.get("templateId") if template_type == "PRICEDEVA" else chosen.get("evabidTmplId")
                if not template_id:
                    errors.append(f"第 {row_number} 行 {label}：模板缺少 ID")
                    continue
                associations.append({
                    "row_number": row_number,
                    "label": label,
                    "template_type": template_type,
                    "weight_type_id": weight_type_id,
                    "template_id": _text(template_id),
                    "template_name": name,
                    "version": _text(chosen.get("ver")),
                    "package_ids": package_ids,
                })

        parameter_rows: list[dict[str, Any]] = []
        for row in rows:
            value = _text(row.get("price_parameters"))
            if not value:
                continue
            try:
                parameters = _parse_parameters(value)
            except ValueError as exc:
                errors.append(f"第 {row['row_number']} 行价格参数：{exc}")
                continue
            package_key = (_text(row.get("subbid_name")), _text(row.get("package_name")))
            package_ids = package_index.get(package_key)
            if not package_ids:
                errors.append(f"第 {row['row_number']} 行价格参数：找不到分标/分包")
                continue
            parameter_rows.append({"row_number": row["row_number"], "package_ids": package_ids, "parameters": parameters})

        weight_groups: dict[tuple[float, float, float], list[str]] = {}
        for row in rows:
            values = [_text(row.get(key)) for key in ("business_weight", "technical_weight", "price_weight")]
            if not any(values):
                continue
            try:
                triple = tuple(float(value or 0) for value in values)
            except ValueError:
                errors.append(f"第 {row['row_number']} 行权重包含非数字")
                continue
            if round(sum(triple), 4) != 100:
                errors.append(f"第 {row['row_number']} 行商务+技术+价格权重不等于 100")
                continue
            if is_ecp:
                triple = tuple(int(value) if value.is_integer() else value for value in triple)
            package_key = (_text(row.get("subbid_name")), _text(row.get("package_name")))
            package_ids = package_index.get(package_key)
            if not package_ids:
                errors.append(f"第 {row['row_number']} 行权重：找不到分标/分包")
                continue
            weight_groups.setdefault(triple, []).extend(package_ids)

        return _Plan(context, packages, associations, parameter_rows, weight_groups, errors, warnings)

    def generate(self, payload: Mapping[str, Any], report_progress: ProgressReporter | None = None) -> Mapping[str, Any]:
        report = report_progress or (lambda _p, _m: None)
        client = self._client(payload, "etp.template_relation.read")
        report(12, "正在查询并定位项目...")
        context = client.locate_and_activate(str(payload["project_code"]))
        report(50, f"项目「{context.project_name}」已激活，正在读取分包列表...")
        packages = client.list_packages(context.project_id)
        report(90, f"已读取 {len(packages)} 个分包，正在生成导入表")
        return {"project_name": context.project_name, "package_count": len(packages), "packages": packages}

    def preflight(self, payload: Mapping[str, Any], report_progress: ProgressReporter | None = None) -> Mapping[str, Any]:
        report = report_progress or (lambda _p, _m: None)
        client = self._client(payload, "etp.template_relation.read")
        report(10, "开始预检：正在定位项目")
        plan = self._build_plan(client, payload, report)
        stage = "prepared" if not plan.errors else "invalid"
        report(92, "预检完成" if not plan.errors else f"预检发现 {len(plan.errors)} 个问题")
        preview = [
            {
                "row_number": item["row_number"], "type": item["label"],
                "template": item["template_name"], "version": item["version"],
                "package_count": len(item["package_ids"]),
            }
            for item in plan.associations[:100]
        ]
        return {
            "stage": stage,
            "project_name": plan.context.project_name,
            "package_count": len(plan.packages),
            "association_count": sum(len(item["package_ids"]) for item in plan.associations),
            "parameter_count": sum(len(item["package_ids"]) for item in plan.parameter_rows),
            "weight_count": sum(len(items) for items in plan.weight_groups.values()),
            "errors": plan.errors,
            "warnings": plan.warnings,
            "preview": preview,
        }

    def execute(self, payload: Mapping[str, Any], report_progress: ProgressReporter | None = None) -> Mapping[str, Any]:
        report = report_progress or (lambda _p, _m: None)
        client = self._client(payload, "etp.template_relation.write")
        report(8, "执行前正在重新预检项目和模板")
        plan = self._build_plan(client, payload, report)
        if plan.errors:
            raise RuntimeError("执行前预检不通过：" + "；".join(plan.errors[:5]))
        association_groups: dict[tuple[str, str, str, str], list[str]] = {}
        for item in plan.associations:
            key = (item["template_type"], item["weight_type_id"], item["template_id"], item["template_name"])
            association_groups.setdefault(key, []).extend(item["package_ids"])
        ok = failed = 0
        errors: list[str] = []
        expected_prices: list[tuple[str, list[str], str]] = []
        total_groups = max(1, len(association_groups))
        for index, ((template_type, weight_type_id, template_id, name), package_ids) in enumerate(association_groups.items(), start=1):
            try:
                client.associate(package_ids, weight_type_id, template_id, template_type, plan.context.user_id)
                if template_type == "PRICEDEVA":
                    expected_prices.append((template_id, package_ids, name))
                else:
                    ok += len(package_ids)
            except Exception as exc:
                failed += len(package_ids)
                errors.append(f"{name}：{exc}")
            report(35 + int(index / total_groups * 25), f"模板关联 {index}/{total_groups}：{name[:50]}")

        refreshed = client.list_packages(plan.context.project_id)
        price_by_package = {_text(item.get("BIDPKGID")): _text(item.get("PRICEDEVAID")) for item in refreshed}
        for template_id, package_ids, name in expected_prices:
            matched = sum(1 for package_id in package_ids if price_by_package.get(package_id) == template_id)
            ok += matched
            failed += len(package_ids) - matched
            if matched != len(package_ids):
                errors.append(f"价格公式「{name}」有 {len(package_ids) - matched} 个分包写后回读不一致")
        parameter_ok = parameter_failed = 0
        submitted_parameter_ids: list[str] = []
        for index, item in enumerate(plan.parameter_rows, start=1):
            groups: dict[str, list[str]] = {}
            for package_id in item["package_ids"]:
                formula_id = price_by_package.get(package_id, "")
                if formula_id:
                    groups.setdefault(formula_id, []).append(package_id)
                else:
                    parameter_failed += 1
                    errors.append(f"第 {item['row_number']} 行：分包未关联价格公式")
            for formula_id, package_ids in groups.items():
                try:
                    params = client.initialize_price_parameters(package_ids, formula_id)
                    name_to_id = {_text(p.get("paramName")): p.get("paramId") for p in params}
                    unknown = [key for key in item["parameters"] if key not in name_to_id]
                    if unknown:
                        raise RuntimeError(f"未知价格参数 {unknown}")
                    values = [item["parameters"].get(_text(p.get("paramName")), _text(p.get("paramVal")) or "0") for p in params]
                    client.save_price_parameters(package_ids, [p.get("paramId") for p in params], values)
                    submitted_parameter_ids.extend(package_ids)
                except Exception as exc:
                    parameter_failed += len(package_ids)
                    errors.append(f"第 {item['row_number']} 行价格参数：{exc}")
            report(65 + int(index / max(1, len(plan.parameter_rows)) * 12), f"价格参数 {index}/{len(plan.parameter_rows)}")
        if submitted_parameter_ids:
            refreshed = client.list_packages(plan.context.project_id)
            value_by_package = {
                _text(item.get("BIDPKGID")): _text(item.get("NAMEANDVALUE")) for item in refreshed
            }
            verified = sum(1 for package_id in submitted_parameter_ids if value_by_package.get(package_id))
            parameter_ok += verified
            parameter_failed += len(submitted_parameter_ids) - verified
            if verified != len(submitted_parameter_ids):
                errors.append(f"价格参数有 {len(submitted_parameter_ids) - verified} 个分包写后回读为空")

        weight_ok = weight_failed = 0
        for index, (triple, package_ids) in enumerate(plan.weight_groups.items(), start=1):
            try:
                client.save_weights(package_ids, *triple)
                weight_ok += len(package_ids)
            except Exception as exc:
                weight_failed += len(package_ids)
                errors.append(f"权重 {triple}：{exc}")
            report(80 + int(index / max(1, len(plan.weight_groups)) * 12), f"权重设置 {index}/{len(plan.weight_groups)}")
        return {
            "stage": "complete" if not errors else "partial_failure",
            "project_name": plan.context.project_name,
            "association_ok": ok, "association_failed": failed,
            "parameter_ok": parameter_ok, "parameter_failed": parameter_failed,
            "weight_ok": weight_ok, "weight_failed": weight_failed,
            "errors": errors, "warnings": plan.warnings,
        }

    def verify(self, payload: Mapping[str, Any], report_progress: ProgressReporter | None = None) -> Mapping[str, Any]:
        report = report_progress or (lambda _p, _m: None)
        client = self._client(payload, "etp.template_relation.read")
        report(10, "正在定位项目并读取当前关联")
        context = client.locate_and_activate(str(payload["project_code"]))
        packages = client.list_packages(context.project_id)
        package_ids = [_text(item.get("BIDPKGID")) for item in packages]
        weight_types = {_text(item.get("wtName")): item.get("purprjScoreWtTypeId") for item in client.list_weight_types()}
        id_info: dict[str, tuple[str, str, str]] = {}
        loaded: set[tuple[str, str]] = set()
        for _key, (_label, template_type, weight_name) in COLS.items():
            if template_type == "PRICEDEVA" or (template_type, weight_name) in loaded:
                continue
            loaded.add((template_type, weight_name))
            weight_type_id = weight_types.get(weight_name)
            if weight_type_id is None:
                continue
            for item in client.list_standard_templates(weight_type_id, template_type):
                id_info[_text(item.get("evabidTmplId"))] = (
                    _text(item.get("tmplName")), _text(item.get("ver")), _text(item.get("tmplCode"))
                )
        for item in client.list_price_formulas(package_ids):
            id_info[_text(item.get("templateId"))] = (
                _text(item.get("fmlName") or item.get("tmplName")), "-", "价格公式"
            )
        weight_map: dict[str, dict[str, Any]] = {}
        weight_value = client.list_weights()
        for item in weight_value.get("items", []) if isinstance(weight_value.get("items"), list) else []:
            if isinstance(item, Mapping):
                values = item.get("wtVals") if isinstance(item.get("wtVals"), list) else []
                weight_map[_text(item.get("bidpkgId"))] = {
                    _text(value.get("wtValName")): value.get("wtVal")
                    for value in values if isinstance(value, Mapping)
                }

        def template_text(package: Mapping[str, Any], template_type: str) -> str:
            template_id = _text(package.get(f"{template_type}ID"))
            if not template_id:
                return ""
            name, version, code = id_info.get(template_id, (_text(package.get(template_type)) or "?", "?", "?"))
            return f"{name}|v{version} ({code})"

        records = []
        for item in packages:
            weights = weight_map.get(_text(item.get("BIDPKGID")), {})
            records.append({
                "subbid_code": _text(item.get("SUBBIDCODE")),
                "subbid_name": _text(item.get("SUBBIDNAME")),
                "package_name": _text(item.get("BIDPKGNAME")),
                "business_preliminary": template_text(item, "BUSSFEVA"),
                "technical_preliminary": template_text(item, "TECHFEVA"),
                "business_detailed": template_text(item, "BUSSDEVA"),
                "technical_detailed": template_text(item, "TECHDEVA"),
                "price_template": template_text(item, "PRICEDEVA"),
                "price_parameters": _text(item.get("NAMEANDVALUE")),
                "business_weight": weights.get("商务", ""),
                "technical_weight": weights.get("技术", ""),
                "price_weight": weights.get("价格", ""),
            })
        report(92, f"已读取 {len(records)} 个分包的当前关联")
        return {"project_name": context.project_name, "package_count": len(records), "records": records}
