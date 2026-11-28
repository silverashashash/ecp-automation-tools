from __future__ import annotations

import json
import os
from pathlib import Path

from ecp_tools.agent import AgentPlatform

from apps.desktop_agent.config import (
    DesktopAgentConfig,
    WINDOWS_CAPABILITIES,
    validate_server_url,
)


def data_root() -> Path:
    local_app_data = os.environ.get("LOCALAPPDATA")
    if not local_app_data:
        raise RuntimeError("Windows LOCALAPPDATA unavailable")
    return Path(local_app_data) / "ECPToolsAgent"


def config_path() -> Path:
    return data_root() / "config.json"


def load_config() -> DesktopAgentConfig | None:
    path = config_path()
    if not path.is_file():
        return None
    value = json.loads(path.read_text(encoding="utf-8"))
    return DesktopAgentConfig(
        server_url=validate_server_url(str(value["server_url"])),
        agent_id=str(value["agent_id"]),
        device_name=str(value["device_name"]),
        version=str(value.get("version", "0.2.0")),
        platform=AgentPlatform.WINDOWS,
        data_root=data_root(),
        capabilities=WINDOWS_CAPABILITIES,
        ecp_port=int(value.get("ecp_port", 51918)),
        etp_external_port=int(value.get("etp_external_port", value.get("etp_port", 51919))),
        etp_internal_port=int(value.get("etp_internal_port", 51920)),
        chrome_path=str(value.get("chrome_path", "")),
    )


def save_config(config: DesktopAgentConfig) -> None:
    root = data_root()
    root.mkdir(parents=True, exist_ok=True)
    safe = {
        "server_url": validate_server_url(config.server_url),
        "agent_id": config.agent_id,
        "device_name": config.device_name,
        "version": config.version,
        "ecp_port": config.ecp_port,
        "etp_external_port": config.etp_external_port,
        "etp_internal_port": config.etp_internal_port,
        "chrome_path": config.chrome_path,
    }
    config_path().write_text(
        json.dumps(safe, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def delete_config() -> None:
    path = config_path()
    if path.exists():
        path.unlink()
