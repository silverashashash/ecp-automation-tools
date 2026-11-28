from __future__ import annotations

import json
from pathlib import PurePath
from typing import Any, Mapping

from ecp_tools.tasks import OperationLevel

from .models import AgentCommand, AgentTaskEnvelope


_ALLOWED_PAYLOAD_KEYS = {
    AgentCommand.BROWSER_OPEN: {"site", "environment"},
    AgentCommand.SESSION_STATUS: {"site", "environment"},
    AgentCommand.PROJECT_LOOKUP: {"site", "project_code", "environment"},
    AgentCommand.ECP_PROJECT_LOOKUP: {"project_code", "environment"},
    AgentCommand.ETP_TEMPLATE_LIBRARY_FETCH: {"environment"},
    AgentCommand.ETP_TEMPLATE_PAYLOAD_FETCH: {"environment", "template_ids"},
    AgentCommand.ETP_TEMPLATE_CREATE: {"environment", "template", "nodes"},
    AgentCommand.ETP_TEMPLATE_RELATION_GENERATE: {"environment", "procurement_type", "project_code"},
    AgentCommand.ETP_TEMPLATE_RELATION_PREFLIGHT: {"environment", "procurement_type", "project_code", "rows"},
    AgentCommand.ETP_TEMPLATE_RELATION_EXECUTE: {"environment", "procurement_type", "project_code", "rows"},
    AgentCommand.ETP_TEMPLATE_RELATION_VERIFY: {"environment", "procurement_type", "project_code"},
    AgentCommand.ETP_SUBBID_SNAPSHOT: {"environment", "procurement_type", "project_code"},
}
_BLOCKED_KEYS = {"shell", "command_line", "executable", "url", "endpoint", "path"}
_TEMPLATE_KEYS = {
    "name", "report_title", "template_type", "material_category", "version",
    "lowest_score", "highest_score", "organization_ids",
}
_NODE_KEYS = {
    "row_number", "level", "name", "parent_index", "score_factor", "minus",
    "update_default_score", "default_score", "factor_type", "score_type",
    "highest_score", "lowest_score", "level_difference", "score_sequence",
    "ai_score_type",
}
_RELATION_ROW_KEYS = {
    "row_number", "subbid_code", "subbid_name", "package_name",
    "business_preliminary", "technical_preliminary", "business_detailed",
    "technical_detailed", "price_template", "price_parameters",
    "business_weight", "technical_weight", "price_weight",
}
_RELATION_COMMANDS = {
    AgentCommand.ETP_TEMPLATE_RELATION_GENERATE,
    AgentCommand.ETP_TEMPLATE_RELATION_PREFLIGHT,
    AgentCommand.ETP_TEMPLATE_RELATION_EXECUTE,
    AgentCommand.ETP_TEMPLATE_RELATION_VERIFY,
}


def _contains_blocked_key(value: object) -> bool:
    if isinstance(value, Mapping):
        return any(
            str(key).lower() in _BLOCKED_KEYS or _contains_blocked_key(item)
            for key, item in value.items()
        )
    if isinstance(value, list):
        return any(_contains_blocked_key(item) for item in value)
    return False


def _clean_text(value: object, *, maximum: int, allow_empty: bool = False) -> str:
    text = str(value).strip()
    if (not text and not allow_empty) or len(text) > maximum or not text.isprintable():
        raise ValueError("payload text is invalid")
    return text


def _clean_int(value: object, *, minimum: int = 0, maximum: int = 10**18) -> int:
    if isinstance(value, bool):
        raise ValueError("payload number is invalid")
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("payload number is invalid") from exc
    if number < minimum or number > maximum:
        raise ValueError("payload number is invalid")
    return number


def _clean_bool(value: object) -> bool:
    if not isinstance(value, bool):
        raise ValueError("payload boolean is invalid")
    return value


def _validate_template_create_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    if _contains_blocked_key(payload):
        raise ValueError("payload fields are not allowed")
    environment = _clean_text(payload["environment"], maximum=20)
    if environment not in {"external", "internal"}:
        raise ValueError("environment is invalid")
    template = payload["template"]
    nodes = payload["nodes"]
    if not isinstance(template, Mapping) or set(template) != _TEMPLATE_KEYS:
        raise ValueError("template payload is invalid")
    if not isinstance(nodes, list) or not 1 <= len(nodes) <= 2_000:
        raise ValueError("template nodes are invalid")
    organization_ids = template["organization_ids"]
    if not isinstance(organization_ids, list) or not 1 <= len(organization_ids) <= 20:
        raise ValueError("organization ids are invalid")
    clean_template = {
        "name": _clean_text(template["name"], maximum=200),
        "report_title": _clean_text(template["report_title"], maximum=200),
        "template_type": _clean_int(template["template_type"], minimum=1),
        "material_category": _clean_int(template["material_category"], minimum=1),
        "version": _clean_text(template["version"], maximum=50),
        "lowest_score": _clean_text(template["lowest_score"], maximum=50),
        "highest_score": _clean_text(template["highest_score"], maximum=50),
        "organization_ids": [_clean_int(item, minimum=1) for item in organization_ids],
    }
    clean_nodes: list[dict[str, Any]] = []
    seen_rows: set[int] = set()
    for index, raw_node in enumerate(nodes):
        if not isinstance(raw_node, Mapping) or set(raw_node) != _NODE_KEYS:
            raise ValueError("template node is invalid")
        row_number = _clean_int(raw_node["row_number"], minimum=2, maximum=100_000)
        if row_number in seen_rows:
            raise ValueError("template row numbers contain duplicates")
        seen_rows.add(row_number)
        parent = raw_node["parent_index"]
        if parent is not None:
            parent = _clean_int(parent, maximum=index - 1)
        level = _clean_int(raw_node["level"], minimum=1, maximum=20)
        if (level == 1) != (parent is None):
            raise ValueError("template parent relationship is invalid")
        if parent is not None and clean_nodes[parent]["level"] != level - 1:
            raise ValueError("template parent level is invalid")
        clean_nodes.append(
            {
                "row_number": row_number,
                "level": level,
                "name": _clean_text(raw_node["name"], maximum=2_000),
                "parent_index": parent,
                "score_factor": _clean_bool(raw_node["score_factor"]),
                "minus": _clean_bool(raw_node["minus"]),
                "update_default_score": _clean_bool(raw_node["update_default_score"]),
                "default_score": _clean_text(raw_node["default_score"], maximum=50, allow_empty=True),
                "factor_type": _clean_int(raw_node["factor_type"], minimum=1),
                "score_type": _clean_int(raw_node["score_type"], minimum=1),
                "highest_score": _clean_text(raw_node["highest_score"], maximum=50, allow_empty=True),
                "lowest_score": _clean_text(raw_node["lowest_score"], maximum=50, allow_empty=True),
                "level_difference": _clean_text(raw_node["level_difference"], maximum=50, allow_empty=True),
                "score_sequence": _clean_text(raw_node["score_sequence"], maximum=2_000, allow_empty=True),
                "ai_score_type": _clean_int(raw_node["ai_score_type"], minimum=1),
            }
        )
    result = {"environment": environment, "template": clean_template, "nodes": clean_nodes}
    if len(json.dumps(result, ensure_ascii=False).encode("utf-8")) > 2 * 1024 * 1024:
        raise ValueError("template payload is too large")
    return result


def _validate_template_relation_payload(
    command: AgentCommand, payload: Mapping[str, Any]
) -> dict[str, Any]:
    environment = _clean_text(payload["environment"], maximum=20)
    procurement_type = _clean_text(payload["procurement_type"], maximum=20)
    project_code = _clean_text(payload["project_code"], maximum=80)
    if environment not in {"external", "internal"}:
        raise ValueError("environment is invalid")
    if procurement_type not in {"tender", "non_tender"}:
        raise ValueError("procurement type is invalid")
    result: dict[str, Any] = {
        "environment": environment,
        "procurement_type": procurement_type,
        "project_code": project_code,
    }
    if command in {
        AgentCommand.ETP_TEMPLATE_RELATION_PREFLIGHT,
        AgentCommand.ETP_TEMPLATE_RELATION_EXECUTE,
    }:
        rows = payload["rows"]
        if not isinstance(rows, list) or not 1 <= len(rows) <= 2_000:
            raise ValueError("relation rows are invalid")
        clean_rows = []
        for raw in rows:
            if not isinstance(raw, Mapping) or set(raw) != _RELATION_ROW_KEYS:
                raise ValueError("relation row is invalid")
            clean = {"row_number": _clean_int(raw["row_number"], minimum=2, maximum=100_000)}
            for key in _RELATION_ROW_KEYS - {"row_number"}:
                clean[key] = _clean_text(raw[key], maximum=2_000, allow_empty=True)
            clean_rows.append(clean)
        result["rows"] = clean_rows
    if len(json.dumps(result, ensure_ascii=False).encode("utf-8")) > 4 * 1024 * 1024:
        raise ValueError("relation payload is too large")
    return result


def _validate_subbid_snapshot_payload(payload: Mapping[str, Any]) -> dict[str, str]:
    environment = _clean_text(payload["environment"], maximum=20)
    procurement_type = _clean_text(payload["procurement_type"], maximum=20)
    project_code = _clean_text(payload["project_code"], maximum=80)
    if environment not in {"external", "internal"}:
        raise ValueError("environment is invalid")
    if procurement_type not in {"tender", "non_tender"}:
        raise ValueError("procurement type is invalid")
    return {
        "environment": environment,
        "procurement_type": procurement_type,
        "project_code": project_code,
    }


def validate_command_payload(command: AgentCommand, payload: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise ValueError("payload must be an object")
    keys = set(payload)
    allowed = _ALLOWED_PAYLOAD_KEYS[command]
    if keys != allowed or keys & _BLOCKED_KEYS:
        raise ValueError("payload fields are not allowed")

    if command is AgentCommand.ETP_TEMPLATE_CREATE:
        return _validate_template_create_payload(payload)

    if command in _RELATION_COMMANDS:
        return _validate_template_relation_payload(command, payload)

    if command is AgentCommand.ETP_SUBBID_SNAPSHOT:
        return _validate_subbid_snapshot_payload(payload)

    if command is AgentCommand.ETP_TEMPLATE_PAYLOAD_FETCH:
        environment = str(payload["environment"]).strip()
        template_ids = payload["template_ids"]
        if environment not in {"external", "internal"}:
            raise ValueError("environment is invalid")
        if not isinstance(template_ids, list) or not 1 <= len(template_ids) <= 5:
            raise ValueError("template_ids is invalid")
        normalized: list[str] = []
        for value in template_ids:
            template_id = str(value).strip()
            if (
                not 1 <= len(template_id) <= 100
                or not template_id.isprintable()
                or PurePath(template_id).is_absolute()
                or any(char in template_id for char in "/\\?#")
            ):
                raise ValueError("template_id is invalid")
            normalized.append(template_id)
        if len(set(normalized)) != len(normalized):
            raise ValueError("template_ids contains duplicates")
        return {"environment": environment, "template_ids": normalized}

    result = {key: str(payload[key]).strip() for key in allowed}
    if any(not value or PurePath(value).is_absolute() for value in result.values()):
        raise ValueError("payload value is invalid")
    if result.get("environment") not in {"external", "internal"}:
        raise ValueError("environment is invalid")
    if command is AgentCommand.ETP_TEMPLATE_LIBRARY_FETCH:
        return result
    if command in {AgentCommand.BROWSER_OPEN, AgentCommand.SESSION_STATUS}:
        if result.get("site") not in {"ecp", "etp"}:
            raise ValueError("site is invalid")
        if result["site"] == "ecp" and result["environment"] != "external":
            raise ValueError("ECP only supports external environment")
    elif command is AgentCommand.PROJECT_LOOKUP:
        if result.get("site") not in {"ecp", "etp"}:
            raise ValueError("site is invalid")
        if result["site"] == "ecp" and result["environment"] != "external":
            raise ValueError("ECP lookup only supports external environment")
    elif result["environment"] != "external":
        raise ValueError("ECP lookup only supports external environment")
    return result


def envelope_to_mapping(envelope: AgentTaskEnvelope) -> dict[str, Any]:
    return {
        "task_id": envelope.task_id,
        "command": envelope.command.value,
        "operation_level": envelope.operation_level.value,
        "payload": dict(envelope.payload),
        "lease_token": envelope.lease_token,
        "lease_seconds": envelope.lease_seconds,
    }


def envelope_from_mapping(value: Mapping[str, Any]) -> AgentTaskEnvelope:
    command = AgentCommand(str(value["command"]))
    payload = validate_command_payload(command, value["payload"])
    operation_level = OperationLevel(str(value["operation_level"]))
    if command in {AgentCommand.ETP_TEMPLATE_CREATE, AgentCommand.ETP_TEMPLATE_RELATION_EXECUTE} and operation_level is not OperationLevel.WRITE:
        raise ValueError("template creation must be a write operation")
    return AgentTaskEnvelope(
        task_id=str(value["task_id"]),
        command=command,
        operation_level=operation_level,
        payload=payload,
        lease_token=str(value["lease_token"]),
        lease_seconds=int(value["lease_seconds"]),
    )
