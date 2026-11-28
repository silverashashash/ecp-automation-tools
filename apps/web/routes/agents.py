from __future__ import annotations

import json
from pathlib import PurePath
from typing import Any, Mapping

from fastapi import APIRouter, Body, Header, HTTPException, Request

from ecp_tools.agent import AgentErrorCode, AgentHeartbeat, AgentPlatform
from ecp_tools.agent.protocol import envelope_to_mapping
from ecp_tools.template_dedup.core import sanitize_remote_payload

from .common import container


router = APIRouter(prefix="/api/agents", tags=["windows-agent"])

_TEMPLATE_LIBRARY_FIELDS = (
    "evabidTmplId",
    "tmplName",
    "ver",
    "evabidTmplType",
    "evabidTmplMatCat",
    "tmplCode",
    "useFlag",
)
_ENABLED_TEMPLATE_USE_FLAG = "130121002"
_SUBBID_FIELDS = ("subbid_id", "subbid_code", "subbid_name")
_MATERIAL_FIELDS = (
    "request_code",
    "material_id",
    "current_subbid_id",
    "current_subbid_name",
    "current_package_id",
    "current_package_name",
)


def _result_text(value: object) -> str:
    return "" if value is None else str(value)[:500]


def _valid_template_id(value: object) -> str:
    template_id = str(value).strip()
    if (
        not 1 <= len(template_id) <= 100
        or not template_id.isprintable()
        or PurePath(template_id).is_absolute()
        or any(char in template_id for char in "/\\?#")
    ):
        raise HTTPException(400, "invalid_result")
    return template_id


def _authenticated_agent(
    request: Request,
    agent_id: str | None,
    authorization: str | None,
):
    if not agent_id or not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "agent_authentication_failed")
    secret = authorization[7:].strip()
    agent = container(request).agent_repository.authenticate(agent_id, secret)
    if agent is None:
        raise HTTPException(401, "agent_authentication_failed")
    return agent


def _lease_token(body: Mapping[str, Any]) -> str:
    token = str(body.get("lease_token", "")).strip()
    if not token:
        raise HTTPException(400, "invalid_lease")
    return token


def _filter_result(tool_code: str, value: object) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise HTTPException(400, "invalid_result")
    if tool_code in {"agent.browser.open", "agent.session.status"}:
        result = {
            key: str(value.get(key, ""))[:300]
            for key in ("site", "state", "message")
        }
        if result["site"] not in {"ecp", "etp"}:
            raise HTTPException(400, "invalid_result")
        return result
    if tool_code in {"project.lookup", "ecp.project.lookup"}:
        projects = value.get("projects", [])
        if not isinstance(projects, list):
            raise HTTPException(400, "invalid_result")
        filtered = []
        for item in projects[:200]:
            if not isinstance(item, Mapping):
                continue
            filtered.append(
                {
                    key: str(item.get(key, ""))[:500]
                    for key in (
                        "project_id",
                        "project_code",
                        "project_name",
                        "procurement_type",
                    )
                }
            )
        return {"projects": filtered, "match_count": len(filtered)}
    if tool_code == "etp.template_library.fetch":
        if value.get("site") != "etp":
            raise HTTPException(400, "invalid_result")
        rows = value.get("templates")
        if not isinstance(rows, list) or len(rows) > 20_000:
            raise HTTPException(400, "invalid_result")
        filtered_rows = []
        for item in rows:
            if not isinstance(item, Mapping):
                raise HTTPException(400, "invalid_result")
            filtered_item = {
                key: str(item.get(key, ""))[:500]
                for key in _TEMPLATE_LIBRARY_FIELDS
            }
            if (
                not filtered_item["evabidTmplId"]
                or not filtered_item["tmplName"]
                or filtered_item["useFlag"] != _ENABLED_TEMPLATE_USE_FLAG
            ):
                raise HTTPException(400, "invalid_result")
            filtered_rows.append(filtered_item)
        return {
            "site": "etp",
            "templates": filtered_rows,
            "match_count": len(filtered_rows),
        }
    if tool_code == "etp.template_payload.fetch":
        if value.get("site") != "etp":
            raise HTTPException(400, "invalid_result")
        rows = value.get("templates")
        if not isinstance(rows, list) or not 1 <= len(rows) <= 5:
            raise HTTPException(400, "invalid_result")
        filtered_rows = []
        seen_ids: set[str] = set()
        for item in rows:
            if not isinstance(item, Mapping):
                raise HTTPException(400, "invalid_result")
            template_id = _valid_template_id(item.get("template_id"))
            if template_id in seen_ids:
                raise HTTPException(400, "invalid_result")
            seen_ids.add(template_id)
            tree = item.get("tree")
            detail_grid = item.get("detail_grid")
            detail_columns = item.get("detail_columns")
            if not all(
                isinstance(part, list)
                for part in (tree, detail_grid, detail_columns)
            ):
                raise HTTPException(400, "invalid_result")
            filtered_rows.append(
                {
                    "template_id": template_id,
                    **sanitize_remote_payload(
                        {
                            "tree": tree,
                            "detail_grid": detail_grid,
                            "detail_columns": detail_columns,
                        }
                    ),
                }
            )
        filtered_result = {"site": "etp", "templates": filtered_rows}
        encoded = json.dumps(filtered_result, ensure_ascii=False).encode("utf-8")
        if len(encoded) > 15 * 1024 * 1024:
            raise HTTPException(413, "result_too_large")
        return filtered_result
    if tool_code == "etp.template.create":
        if value.get("site") != "etp":
            raise HTTPException(400, "invalid_result")
        stage = str(value.get("stage", ""))
        if stage not in {"complete", "partial_failure"}:
            raise HTTPException(400, "invalid_result")
        tree = value.get("tree", [])
        warnings = value.get("warnings", [])
        if not isinstance(tree, list) or len(tree) > 2_000 or not isinstance(warnings, list):
            raise HTTPException(400, "invalid_result")
        filtered_tree = []
        for item in tree:
            if not isinstance(item, Mapping):
                raise HTTPException(400, "invalid_result")
            filtered_tree.append(
                {
                    "item_id": str(item.get("item_id", ""))[:100],
                    "parent_id": str(item.get("parent_id", ""))[:100],
                    "name": str(item.get("name", ""))[:2_000],
                    "level": int(item.get("level", 0)),
                    "sort": int(item.get("sort", 0)),
                }
            )
        filtered_result = {
            "site": "etp",
            "stage": stage,
            "last_stage": str(value.get("last_stage", ""))[:100],
            "template_id": _valid_template_id(value.get("template_id")),
            "template_name": str(value.get("template_name", ""))[:200],
            "version": str(value.get("version", ""))[:50],
            "planned_nodes": max(0, int(value.get("planned_nodes", 0))),
            "created_nodes": max(0, int(value.get("created_nodes", 0))),
            "actual_nodes": max(0, int(value.get("actual_nodes", 0))),
            "sorted_groups": max(0, int(value.get("sorted_groups", 0))),
            "failed_row": max(0, int(value.get("failed_row", 0))),
            "error_message": str(value.get("error_message", ""))[:500],
            "warnings": [str(item)[:500] for item in warnings[:100]],
            "tree": filtered_tree,
        }
        if not filtered_result["template_name"]:
            raise HTTPException(400, "invalid_result")
        encoded = json.dumps(filtered_result, ensure_ascii=False).encode("utf-8")
        if len(encoded) > 2 * 1024 * 1024:
            raise HTTPException(413, "result_too_large")
        return filtered_result
    if tool_code == "etp.template_relation.generate":
        packages = value.get("packages", [])
        if not isinstance(packages, list) or len(packages) > 2_000:
            raise HTTPException(400, "invalid_result")
        filtered_packages = []
        for item in packages:
            if not isinstance(item, Mapping):
                raise HTTPException(400, "invalid_result")
            filtered_packages.append({
                key: str(item.get(key, ""))[:500]
                for key in ("SUBBIDCODE", "SUBBIDNAME", "BIDPKGNAME")
            })
        return {
            "project_name": str(value.get("project_name", ""))[:500],
            "package_count": len(filtered_packages),
            "packages": filtered_packages,
        }
    if tool_code == "etp.template_relation.preflight":
        stage = str(value.get("stage", ""))
        preview = value.get("preview", [])
        errors = value.get("errors", [])
        warnings = value.get("warnings", [])
        if stage not in {"prepared", "invalid"} or not all(
            isinstance(item, list) for item in (preview, errors, warnings)
        ):
            raise HTTPException(400, "invalid_result")
        filtered_preview = []
        for item in preview[:100]:
            if not isinstance(item, Mapping):
                raise HTTPException(400, "invalid_result")
            filtered_preview.append({
                "row_number": max(0, int(item.get("row_number", 0))),
                "type": str(item.get("type", ""))[:100],
                "template": str(item.get("template", ""))[:500],
                "version": str(item.get("version", ""))[:50],
                "package_count": max(0, int(item.get("package_count", 0))),
            })
        return {
            "stage": stage,
            "project_name": str(value.get("project_name", ""))[:500],
            "package_count": max(0, int(value.get("package_count", 0))),
            "association_count": max(0, int(value.get("association_count", 0))),
            "parameter_count": max(0, int(value.get("parameter_count", 0))),
            "weight_count": max(0, int(value.get("weight_count", 0))),
            "errors": [str(item)[:500] for item in errors[:200]],
            "warnings": [str(item)[:500] for item in warnings[:200]],
            "preview": filtered_preview,
        }
    if tool_code == "etp.template_relation.execute":
        stage = str(value.get("stage", ""))
        errors = value.get("errors", [])
        warnings = value.get("warnings", [])
        if stage not in {"complete", "partial_failure"} or not isinstance(errors, list) or not isinstance(warnings, list):
            raise HTTPException(400, "invalid_result")
        return {
            "stage": stage,
            "project_name": str(value.get("project_name", ""))[:500],
            **{
                key: max(0, int(value.get(key, 0)))
                for key in (
                    "association_ok", "association_failed", "parameter_ok",
                    "parameter_failed", "weight_ok", "weight_failed",
                )
            },
            "errors": [str(item)[:500] for item in errors[:200]],
            "warnings": [str(item)[:500] for item in warnings[:200]],
        }
    if tool_code == "etp.template_relation.verify":
        records = value.get("records", [])
        if not isinstance(records, list) or len(records) > 2_000:
            raise HTTPException(400, "invalid_result")
        keys = (
            "subbid_code", "subbid_name", "package_name", "business_preliminary",
            "technical_preliminary", "business_detailed", "technical_detailed",
            "price_template", "price_parameters", "business_weight",
            "technical_weight", "price_weight",
        )
        filtered_records = []
        for item in records:
            if not isinstance(item, Mapping):
                raise HTTPException(400, "invalid_result")
            filtered_records.append({key: str(item.get(key, ""))[:2_000] for key in keys})
        return {
            "project_name": str(value.get("project_name", ""))[:500],
            "package_count": len(filtered_records),
            "records": filtered_records,
        }
    if tool_code == "etp.subbid.snapshot":
        if value.get("site") != "etp" or value.get("stage") != "snapshot":
            raise HTTPException(400, "invalid_result")
        subbids = value.get("subbids")
        materials = value.get("materials")
        if (
            not isinstance(subbids, list)
            or len(subbids) > 5_000
            or not isinstance(materials, list)
            or len(materials) > 20_000
        ):
            raise HTTPException(400, "invalid_result")
        filtered_subbids = []
        seen_subbid_ids: set[str] = set()
        for item in subbids:
            if not isinstance(item, Mapping):
                raise HTTPException(400, "invalid_result")
            filtered = {key: _result_text(item.get(key)) for key in _SUBBID_FIELDS}
            subbid_id = filtered["subbid_id"].strip()
            if not subbid_id or subbid_id in seen_subbid_ids:
                raise HTTPException(400, "invalid_result")
            seen_subbid_ids.add(subbid_id)
            filtered_subbids.append(filtered)
        filtered_materials = []
        seen_material_ids: set[str] = set()
        for item in materials:
            if not isinstance(item, Mapping):
                raise HTTPException(400, "invalid_result")
            filtered = {key: _result_text(item.get(key)) for key in _MATERIAL_FIELDS}
            material_id = filtered["material_id"].strip()
            if not material_id or material_id in seen_material_ids:
                raise HTTPException(400, "invalid_result")
            seen_material_ids.add(material_id)
            filtered_materials.append(filtered)
        filtered_result = {
            "site": "etp",
            "stage": "snapshot",
            "project_id": _result_text(value.get("project_id")),
            "project_code": _result_text(value.get("project_code")),
            "project_name": _result_text(value.get("project_name")),
            "subbids": filtered_subbids,
            "materials": filtered_materials,
        }
        if not filtered_result["project_id"].strip() or not filtered_result["project_code"].strip():
            raise HTTPException(400, "invalid_result")
        if len(json.dumps(filtered_result, ensure_ascii=False).encode("utf-8")) > 15 * 1024 * 1024:
            raise HTTPException(413, "result_too_large")
        return filtered_result
    raise HTTPException(400, "unsupported_command")


def _run_lease_action(action):
    try:
        return action()
    except PermissionError:
        raise HTTPException(403, "invalid_lease") from None
    except (KeyError, ValueError):
        raise HTTPException(409, "invalid_task_state") from None


@router.post("/pair")
def pair_agent(request: Request, body: dict[str, Any] = Body(...)):
    try:
        platform = AgentPlatform(str(body.get("platform", "windows")))
        result = container(request).agent_repository.pair(
            str(body.get("pairing_code", "")),
            str(body.get("device_name", "")),
            str(body.get("version", "")),
            platform,
        )
    except ValueError:
        raise HTTPException(400, "invalid_or_expired_pairing_code") from None
    return {"agent_id": result.agent_id, "device_secret": result.device_secret}


@router.post("/poll")
def poll_agent(
    request: Request,
    body: dict[str, Any] = Body(...),
    x_agent_id: str | None = Header(None, alias="X-Agent-ID"),
    authorization: str | None = Header(None),
):
    agent = _authenticated_agent(request, x_agent_id, authorization)
    capabilities = body.get("capabilities", [])
    statuses = body.get("session_statuses", {})
    if not isinstance(capabilities, list) or not isinstance(statuses, Mapping):
        raise HTTPException(400, "invalid_heartbeat")
    heartbeat = AgentHeartbeat(
        version=str(body.get("version", agent.version))[:40],
        capabilities=tuple(str(item)[:100] for item in capabilities[:30]),
        session_statuses={str(key)[:50]: str(value)[:100] for key, value in statuses.items()},
    )
    app = container(request)
    app.agent_repository.expire_leases()
    task = app.agent_repository.poll(agent.agent_id, heartbeat)
    return {
        "task": None if task is None else envelope_to_mapping(task),
        "poll_after_seconds": 5 if task is None else 0,
    }


@router.post("/tasks/{task_id}/start")
def start_task(
    task_id: str,
    request: Request,
    body: dict[str, Any] = Body(...),
    x_agent_id: str | None = Header(None, alias="X-Agent-ID"),
    authorization: str | None = Header(None),
):
    agent = _authenticated_agent(request, x_agent_id, authorization)
    task = _run_lease_action(
        lambda: container(request).agent_repository.start(
            task_id, agent.agent_id, _lease_token(body)
        )
    )
    return {"task_id": task.task_id, "status": task.status.value}


@router.post("/tasks/{task_id}/renew")
def renew_task(
    task_id: str,
    request: Request,
    body: dict[str, Any] = Body(...),
    x_agent_id: str | None = Header(None, alias="X-Agent-ID"),
    authorization: str | None = Header(None),
):
    agent = _authenticated_agent(request, x_agent_id, authorization)
    renewed = container(request).agent_repository.renew(
        task_id, agent.agent_id, _lease_token(body)
    )
    if not renewed:
        raise HTTPException(403, "invalid_lease")
    return {"renewed": True, "lease_seconds": 60}


@router.post("/tasks/{task_id}/progress")
def progress_task(
    task_id: str,
    request: Request,
    body: dict[str, Any] = Body(...),
    x_agent_id: str | None = Header(None, alias="X-Agent-ID"),
    authorization: str | None = Header(None),
):
    agent = _authenticated_agent(request, x_agent_id, authorization)
    try:
        progress = int(body.get("progress", 0))
    except (TypeError, ValueError):
        raise HTTPException(400, "invalid_progress") from None
    message = str(body.get("message", "")).strip()
    if not 10 <= progress <= 95 or not message or len(message) > 200:
        raise HTTPException(400, "invalid_progress")
    task = _run_lease_action(
        lambda: container(request).agent_repository.report_progress(
            task_id,
            agent.agent_id,
            _lease_token(body),
            progress,
            message,
        )
    )
    return {"task_id": task.task_id, "progress": task.progress}


@router.post("/tasks/{task_id}/complete")
def complete_task(
    task_id: str,
    request: Request,
    body: dict[str, Any] = Body(...),
    x_agent_id: str | None = Header(None, alias="X-Agent-ID"),
    authorization: str | None = Header(None),
):
    agent = _authenticated_agent(request, x_agent_id, authorization)
    task = container(request).repository.get(task_id)
    if task is None:
        raise HTTPException(404, "task_not_found")
    result = _filter_result(task.tool_code, body.get("result"))
    completed = _run_lease_action(
        lambda: container(request).agent_repository.complete(
            task_id, agent.agent_id, _lease_token(body), result
        )
    )
    return {"task_id": completed.task_id, "status": completed.status.value}


@router.post("/tasks/{task_id}/fail")
def fail_task(
    task_id: str,
    request: Request,
    body: dict[str, Any] = Body(...),
    x_agent_id: str | None = Header(None, alias="X-Agent-ID"),
    authorization: str | None = Header(None),
):
    agent = _authenticated_agent(request, x_agent_id, authorization)
    try:
        error_code = AgentErrorCode(str(body.get("error_code", "")))
    except ValueError:
        raise HTTPException(400, "invalid_error_code") from None
    message = str(body.get("message", ""))[:500]
    failed = _run_lease_action(
        lambda: container(request).agent_repository.fail(
            task_id, agent.agent_id, _lease_token(body), error_code, message
        )
    )
    return {"task_id": failed.task_id, "status": failed.status.value}
