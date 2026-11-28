from __future__ import annotations

import subprocess
import sys
import tkinter as tk
from dataclasses import replace
from tkinter import messagebox

from ecp_tools.agent import AgentPlatform
from ecp_tools.agent.client import AgentApiClient

from apps.desktop_agent.config import MACOS_CAPABILITIES, DesktopAgentConfig, validate_server_url
from apps.desktop_agent.dispatcher import build_dispatcher
from apps.desktop_agent.logging import configure_logging
from apps.desktop_agent.runtime import AgentRuntime
from apps.desktop_agent.window import AgentWindow, ask_pairing
from apps.mac_agent import VERSION
from apps.mac_agent.config import data_root, delete_config, load_config, save_config
from apps.mac_agent.credential import delete_credential, load_credential, save_credential


def activate_browser() -> None:
    subprocess.run(
        ["/usr/bin/open", "-a", "Google Chrome"],
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _pair_interactively() -> tuple[DesktopAgentConfig, str] | None:
    root = tk.Tk()
    try:
        values = ask_pairing(root)
        if values is None:
            return None
        server, code, device_name = values
        server = validate_server_url(server)
        result = AgentApiClient.pair(
            server,
            code.strip().upper(),
            device_name.strip(),
            VERSION,
            AgentPlatform.MACOS,
        )
        config = DesktopAgentConfig(
            server_url=server,
            agent_id=result.agent_id,
            device_name=device_name.strip(),
            version=VERSION,
            platform=AgentPlatform.MACOS,
            data_root=data_root(),
            capabilities=MACOS_CAPABILITIES,
        )
        save_config(config)
        save_credential(result.device_secret)
        return config, result.device_secret
    except Exception as exc:
        messagebox.showerror("配对失败", f"无法完成配对：{type(exc).__name__}", parent=root)
        return None
    finally:
        root.destroy()


def main() -> None:
    if sys.platform != "darwin":
        raise RuntimeError("Mac Agent 只能在 macOS 上运行")
    configure_logging(data_root())
    while True:
        config = load_config()
        if config is not None:
            config = replace(config, version=VERSION)
        secret = load_credential()
        if config is None or not secret:
            paired = _pair_interactively()
            if paired is None:
                return
            config, secret = paired

        client = AgentApiClient(config.server_url, config.agent_id, secret)
        runtime = AgentRuntime(config, client, build_dispatcher(config, activate_browser))
        repair_requested = False

        def request_repair() -> None:
            nonlocal repair_requested
            repair_requested = True

        def delete_pairing() -> None:
            delete_credential()
            delete_config()

        window = AgentWindow(runtime, config, request_repair, delete_pairing)
        runtime.on_status = window.post_status
        window.run()
        if not repair_requested:
            return


if __name__ == "__main__":
    main()
