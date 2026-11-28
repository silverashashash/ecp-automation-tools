from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from ecp_tools.agent import AgentPlatform


WINDOWS_CAPABILITIES = (
    "ecp.browser.open",
    "ecp.session.status",
    "ecp.project.lookup",
    "etp.browser.open",
    "etp.session.status",
    "etp.project.lookup",
    "etp.template_library.fetch",
    "etp.template_payload.fetch",
    "etp.template.create",
    "etp.template_relation.read",
    "etp.template_relation.write",
    "etp.subbid.read",
)

MACOS_CAPABILITIES = (
    "etp.browser.open",
    "etp.session.status",
    "etp.project.lookup",
    "etp.template_library.fetch",
    "etp.template_payload.fetch",
    "etp.template.create",
    "etp.template_relation.read",
    "etp.template_relation.write",
    "etp.subbid.read",
)


@dataclass(frozen=True)
class DesktopAgentConfig:
    server_url: str
    agent_id: str
    device_name: str
    version: str
    platform: AgentPlatform
    data_root: Path
    capabilities: tuple[str, ...]
    ecp_port: int = 51918
    etp_external_port: int = 51919
    etp_internal_port: int = 51920
    chrome_path: str = ""


def validate_server_url(value: str) -> str:
    normalized = value.strip().rstrip("/")
    parsed = urlparse(normalized)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
    ):
        raise ValueError("Mac mini Web 地址必须是纯 http(s) 地址，不能包含路径、账号或参数")
    return normalized
