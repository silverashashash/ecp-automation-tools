from __future__ import annotations

import json
from pathlib import Path

from ecp_tools.agent import AgentPlatform

from apps.desktop_agent.config import (
    MACOS_CAPABILITIES,
    DesktopAgentConfig,
    validate_server_url,
)


def data_root() -> Path:
    return Path.home() / "Library" / "Application Support" / "ECPToolsAgent"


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
        version=str(value.get("version", "0.1.0")),
        platform=AgentPlatform.MACOS,
        data_root=data_root(),
        capabilities=MACOS_CAPABILITIES,
    )


def save_config(config: DesktopAgentConfig) -> None:
    root = data_root()
    root.mkdir(parents=True, exist_ok=True)
    value = {
        "server_url": validate_server_url(config.server_url),
        "agent_id": config.agent_id,
        "device_name": config.device_name,
        "version": config.version,
    }
    path = config_path()
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    path.chmod(0o600)


def delete_config() -> None:
    path = config_path()
    if path.exists():
        path.unlink()

