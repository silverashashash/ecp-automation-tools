from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping

from ecp_tools.agent import AgentErrorCode
from ecp_tools.integrations.browser import BrowserCryptoSession
from ecp_tools.integrations.etp import EtpTemplateClient, SessionState
from ecp_tools.template_dedup.core import sanitize_remote_payload

from .config import DesktopAgentConfig
from .errors import AgentCommandError


ENABLED_TEMPLATE_USE_FLAG = "130121002"
LIBRARY_FIELDS = (
    "evabidTmplId",
    "tmplName",
    "ver",
    "evabidTmplType",
    "evabidTmplMatCat",
    "tmplCode",
    "useFlag",
)


def _require_capability(config: DesktopAgentConfig, capability: str) -> None:
    if capability not in config.capabilities:
        raise AgentCommandError(
            AgentErrorCode.OPERATION_FAILED,
            "当前设备不支持该操作",
        )


@dataclass
class EtpTemplateTaskHandlers:
    config: DesktopAgentConfig
    session_provider: Callable[[str, str], BrowserCryptoSession]

    def _ready_client(self, environment: str, capability: str) -> EtpTemplateClient:
        _require_capability(self.config, capability)
        session = self.session_provider("etp", environment)
        status = session.status()
        if status.state is SessionState.BROWSER_STOPPED:
            raise AgentCommandError(AgentErrorCode.NEEDS_LOGIN, status.message)
        if status.state is not SessionState.READY:
            raise AgentCommandError(AgentErrorCode.NEEDS_LOGIN, status.message)
        return EtpTemplateClient(host=session.host, session=session)

    def fetch_library(self, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        environment = str(payload["environment"])
        client = self._ready_client(
            environment,
            "etp.template_library.fetch",
        )
        rows_out: list[dict[str, Any]] = []
        scanned = 0
        expected_total: int | None = None
        page_no = 1
        while expected_total is None or scanned < expected_total:
            page = client.list_templates(500, page_no)
            if expected_total is None:
                expected_total = page.total
            elif page.total != expected_total:
                raise AgentCommandError(
                    AgentErrorCode.SITE_RESPONSE_CHANGED,
                    "模板库总数在分页过程中发生变化",
                )
            if not page.rows and scanned < page.total:
                raise AgentCommandError(
                    AgentErrorCode.SITE_RESPONSE_CHANGED,
                    "模板库分页提前结束",
                )
            for raw in page.rows:
                if not isinstance(raw, Mapping):
                    raise AgentCommandError(
                        AgentErrorCode.SITE_RESPONSE_CHANGED,
                        "模板库记录格式异常",
                    )
                scanned += 1
                clean = sanitize_remote_payload(raw)
                if str(clean.get("useFlag", "")) == ENABLED_TEMPLATE_USE_FLAG:
                    rows_out.append({key: clean.get(key, "") for key in LIBRARY_FIELDS})
            if scanned > page.total:
                raise AgentCommandError(
                    AgentErrorCode.SITE_RESPONSE_CHANGED,
                    "模板库返回数量异常",
                )
            page_no += 1
        return {
            "site": "etp",
            "templates": rows_out,
            "match_count": len(rows_out),
        }

    def fetch_payloads(self, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        environment = str(payload["environment"])
        client = self._ready_client(
            environment,
            "etp.template_payload.fetch",
        )
        results: list[dict[str, Any]] = []
        for template_id in payload["template_ids"]:
            normalized_id = str(template_id)
            tree = client.get_template_tree(normalized_id)
            detail = client.get_template_detail(normalized_id)
            clean = sanitize_remote_payload(
                {
                    "tree": tree,
                    "detail_grid": detail.grid,
                    "detail_columns": detail.columns,
                }
            )
            results.append({"template_id": normalized_id, **clean})
        return {"site": "etp", "templates": results}
