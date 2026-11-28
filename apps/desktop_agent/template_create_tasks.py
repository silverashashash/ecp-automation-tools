from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping

from ecp_tools.agent import AgentErrorCode
from ecp_tools.integrations.browser import BrowserCryptoSession
from ecp_tools.integrations.etp import EtpTemplateAdminClient, SessionState
from ecp_tools.tasks.models import safe_error_text

from .config import DesktopAgentConfig
from .errors import AgentCommandError


ProgressReporter = Callable[[int, str], None]


def _identifier(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _tree_name(item: Mapping[str, Any]) -> str:
    return str(item.get("name") or item.get("itemName") or "")


def _tree_id(item: Mapping[str, Any]) -> str:
    return _identifier(item.get("evabidTmplItemId") or item.get("itemId") or item.get("id"))


def _tree_parent(item: Mapping[str, Any]) -> str:
    return _identifier(item.get("parItemId") or item.get("parentId"))


def _template_id_from_response(response: Mapping[str, Any]) -> str:
    value = response.get("resultValue")
    if isinstance(value, Mapping):
        return _identifier(value.get("evabidTmplId") or value.get("id") or value.get("tmplId"))
    return _identifier(value) if _identifier(value).isdigit() else ""


def _compact_tree(tree: list[dict[str, Any]], template_id: str) -> list[dict[str, Any]]:
    result = []
    for item in tree:
        item_id = _tree_id(item)
        if not item_id or item_id == template_id or item.get("root") in {1, "1", True}:
            continue
        result.append(
            {
                "item_id": item_id,
                "parent_id": _tree_parent(item),
                "name": _tree_name(item),
                "level": int(item.get("levelNumber") or item.get("level") or 0),
                "sort": int(item.get("sortNum") or item.get("sort") or item.get("sortNo") or 0),
            }
        )
    return result


@dataclass
class EtpTemplateCreateTaskHandler:
    config: DesktopAgentConfig
    session_provider: Callable[[str, str], BrowserCryptoSession]

    def _ready_client(self, environment: str, site: str = "etp") -> EtpTemplateAdminClient:
        if "etp.template.create" not in self.config.capabilities:
            raise AgentCommandError(AgentErrorCode.OPERATION_FAILED, "当前设备不支持新建模板")
        resolved_env = "external" if site == "ecp" else environment
        session = self.session_provider(site, resolved_env)
        status = session.status()
        if status.state is not SessionState.READY:
            raise AgentCommandError(AgentErrorCode.NEEDS_LOGIN, status.message)
        return EtpTemplateAdminClient(session, resolved_env, site=site)

    @staticmethod
    def _find_item(
        tree: list[dict[str, Any]],
        *,
        name: str,
        parent_id: str,
        used: set[str],
    ) -> str:
        for item in tree:
            item_id = _tree_id(item)
            if (
                item_id
                and item_id not in used
                and _tree_name(item) == name
                and _tree_parent(item) == parent_id
            ):
                return item_id
        return ""

    @staticmethod
    def _id_sort_key(value: object) -> tuple[int, object]:
        text = _identifier(value)
        return (1, int(text)) if text.isdigit() else (0, text)

    def _recover_template_id(
        self, client: EtpTemplateAdminClient, template_name: str
    ) -> str:
        matches: list[object] = []
        scanned = 0
        page_number = 1
        total: int | None = None
        while page_number <= 60 and (total is None or scanned < total):
            page = client.list_templates(500, page_number)
            total = page.total
            if not page.rows:
                break
            for item in page.rows:
                scanned += 1
                if str(item.get("tmplName", "")) == template_name:
                    matches.append(item.get("evabidTmplId"))
            if matches:
                break
            page_number += 1
        return _identifier(max(matches, key=self._id_sort_key)) if matches else ""

    def execute(
        self,
        payload: Mapping[str, Any],
        report_progress: ProgressReporter | None = None,
    ) -> Mapping[str, Any]:
        report = report_progress or (lambda _progress, _message: None)
        site = str(payload.get("site") or "etp")
        environment = str(payload.get("environment") or "external")
        client = self._ready_client(environment, site=site)
        metadata = dict(payload["template"])
        nodes = [dict(item) for item in payload["nodes"]]
        template_id = ""
        created = 0
        failed_row = 0
        last_stage = "validated"
        try:
            report(15, f"{site.upper()} 登录状态已确认，开始创建模板")
            header = client.create_header(metadata)
            report(20, "模板基本信息已提交，正在取得模板 ID")
            template_id = _template_id_from_response(header)
            if not template_id:
                template_id = self._recover_template_id(client, str(metadata["name"]))
            if not template_id:
                raise RuntimeError("模板头已提交，但未能找回模板 ID")
            last_stage = "header_created"
            report(25, f"模板头创建成功，准备创建 {len(nodes)} 个要素")

            resolved_ids: list[str] = [""] * len(nodes)
            used_ids: set[str] = set()
            levels = sorted({int(node["level"]) for node in nodes})
            maximum_level = max(levels)
            report_interval = max(1, len(nodes) // 20)
            for level in levels:
                indexes = [index for index, node in enumerate(nodes) if int(node["level"]) == level]
                for index in indexes:
                    node = nodes[index]
                    failed_row = int(node["row_number"])
                    parent_index = node["parent_index"]
                    parent_id = None if parent_index is None else resolved_ids[int(parent_index)]
                    if parent_index is not None and not parent_id:
                        raise RuntimeError(f"第 {failed_row} 行的父要素 ID 尚未取得")
                    client.add_item(template_id, node, parent_id)
                    created += 1
                    if created == len(nodes) or created % report_interval == 0:
                        progress = 25 + int(created / len(nodes) * 55)
                        node_name = str(node["name"])
                        name_preview = node_name[:50] + ("…" if len(node_name) > 50 else "")
                        report(
                            progress,
                            f"正在创建要素：{created}/{len(nodes)} · {name_preview}",
                        )
                last_stage = f"level_{level}_created"
                if level < maximum_level:
                    report(
                        25 + int(created / len(nodes) * 55),
                        f"第 {level} 层创建完成，正在回读要素 ID",
                    )
                    tree = client.get_tree(template_id)
                    for index in indexes:
                        node = nodes[index]
                        parent_index = node["parent_index"]
                        expected_parent = template_id if parent_index is None else resolved_ids[int(parent_index)]
                        item_id = self._find_item(
                            tree,
                            name=str(node["name"]),
                            parent_id=expected_parent,
                            used=used_ids,
                        )
                        if not item_id:
                            failed_row = int(node["row_number"])
                            raise RuntimeError(f"第 {failed_row} 行要素创建后未能读回 ID")
                        resolved_ids[index] = item_id
                        used_ids.add(item_id)

            report(84, "全部要素已提交，正在回读并核对要素 ID")
            tree = client.get_tree(template_id)
            for index, node in enumerate(nodes):
                if resolved_ids[index]:
                    continue
                parent_index = node["parent_index"]
                expected_parent = template_id if parent_index is None else resolved_ids[int(parent_index)]
                item_id = self._find_item(
                    tree,
                    name=str(node["name"]),
                    parent_id=expected_parent,
                    used=used_ids,
                )
                if not item_id:
                    failed_row = int(node["row_number"])
                    raise RuntimeError(f"第 {failed_row} 行要素创建后未能读回 ID")
                resolved_ids[index] = item_id
                used_ids.add(item_id)
            last_stage = "items_created"

            report(89, "要素 ID 核对完成，正在调整同级要素排序")
            groups: dict[str, list[str]] = {}
            for index, node in enumerate(nodes):
                parent_index = node["parent_index"]
                parent_id = template_id if parent_index is None else resolved_ids[int(parent_index)]
                groups.setdefault(parent_id, []).append(resolved_ids[index])
            sorted_groups = 0
            for item_ids in groups.values():
                if len(item_ids) > 1:
                    client.sort_items(
                        template_id,
                        {item_id: order for order, item_id in enumerate(item_ids, start=1)},
                    )
                    sorted_groups += 1
            last_stage = "sorted"
            report(95, "排序完成，正在执行最终回读核验")
            final_tree = _compact_tree(client.get_tree(template_id), template_id)
            report(95, f"最终回读完成，共取得 {len(final_tree)} 个要素")
            warnings = []
            if len(final_tree) != len(nodes):
                warnings.append(f"计划 {len(nodes)} 个要素，最终回读 {len(final_tree)} 个，请人工核对")
            return {
                "site": site,
                "stage": "complete",
                "last_stage": last_stage,
                "template_id": template_id,
                "template_name": metadata["name"],
                "version": metadata["version"],
                "planned_nodes": len(nodes),
                "created_nodes": created,
                "actual_nodes": len(final_tree),
                "sorted_groups": sorted_groups,
                "failed_row": 0,
                "error_message": "",
                "warnings": warnings,
                "tree": final_tree,
            }
        except Exception as exc:
            if not template_id:
                raise
            return {
                "site": site,
                "stage": "partial_failure",
                "last_stage": last_stage,
                "template_id": template_id,
                "template_name": metadata["name"],
                "version": metadata["version"],
                "planned_nodes": len(nodes),
                "created_nodes": created,
                "actual_nodes": 0,
                "sorted_groups": 0,
                "failed_row": failed_row,
                "error_message": safe_error_text(exc),
                "warnings": [f"模板已部分创建，请按模板 ID 进入 {site.upper()} 人工检查"],
                "tree": [],
            }
