from __future__ import annotations

import queue
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk
from typing import Callable

from ecp_tools.agent import AgentPlatform

from .config import DesktopAgentConfig
from .runtime import AgentRuntime


class AgentWindow:
    def __init__(
        self,
        runtime: AgentRuntime,
        config: DesktopAgentConfig,
        on_repair: Callable[[], None],
        delete_pairing: Callable[[], None],
    ) -> None:
        self.runtime = runtime
        self.config = config
        self.on_repair = on_repair
        self.delete_pairing = delete_pairing
        self.root = tk.Tk()
        platform_label = "Mac" if config.platform is AgentPlatform.MACOS else "Windows"
        self.root.title(f"ECP / ETP {platform_label} Agent")
        self.root.geometry("560x330")
        self.root.minsize(520, 300)
        self.values = {
            "connection": tk.StringVar(value="正在连接"),
            "ecp": tk.StringVar(value="尚未检查"),
            "etp": tk.StringVar(value="尚未检查"),
            "task": tk.StringVar(value="空闲"),
            "error": tk.StringVar(value="无"),
        }
        self.events: queue.Queue[tuple[str, str]] = queue.Queue()
        self._build(platform_label)
        self.root.protocol("WM_DELETE_WINDOW", self._quit)
        self.root.after(150, self._drain_events)

    def _build(self, platform_label: str) -> None:
        frame = ttk.Frame(self.root, padding=22)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text=f"{platform_label} 执行节点", font=("TkDefaultFont", 18, "bold")).grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 18)
        )
        labels = [("Mac mini 连接", "connection")]
        if "ecp.session.status" in self.config.capabilities:
            labels.append(("ECP 会话", "ecp"))
        if "etp.session.status" in self.config.capabilities:
            labels.append(("ETP 会话", "etp"))
        labels.extend((("当前任务", "task"), ("最近错误", "error")))
        for row, (label, key) in enumerate(labels, start=1):
            ttk.Label(frame, text=label).grid(row=row, column=0, sticky="nw", padx=(0, 18), pady=6)
            ttk.Label(frame, textvariable=self.values[key], wraplength=390).grid(
                row=row, column=1, sticky="nw", pady=6
            )
        buttons = ttk.Frame(frame)
        buttons.grid(row=len(labels) + 2, column=0, columnspan=2, sticky="e", pady=(22, 0))
        ttk.Button(buttons, text="重新配对", command=self._repair).pack(side="left", padx=6)
        ttk.Button(buttons, text="退出 Agent", command=self._quit).pack(side="left")
        frame.columnconfigure(1, weight=1)

    def post_status(self, key: str, value: str) -> None:
        self.events.put((key, value))

    def run(self) -> None:
        self.runtime.start()
        self.root.mainloop()

    def _drain_events(self) -> None:
        try:
            while True:
                key, value = self.events.get_nowait()
                if key in self.values:
                    self.values[key].set(value)
        except queue.Empty:
            pass
        self.root.after(150, self._drain_events)

    def _repair(self) -> None:
        if not messagebox.askyesno("重新配对", "这会删除本机现有设备凭据，是否继续？"):
            return
        self.runtime.stop()
        self.delete_pairing()
        self.root.destroy()
        self.on_repair()

    def _quit(self) -> None:
        if self.runtime.busy and not messagebox.askyesno(
            "任务正在运行", "退出后任务会由服务器标记失败，确认退出？"
        ):
            return
        self.runtime.stop()
        self.root.destroy()


def ask_pairing(root: tk.Tk) -> tuple[str, str, str] | None:
    root.withdraw()
    server = simpledialog.askstring(
        "首次配对",
        "Mac mini Web 地址（例如 http://100.x.x.x:8765）：",
        parent=root,
    )
    if not server:
        return None
    code = simpledialog.askstring("首次配对", "一次性配对码：", parent=root)
    if not code:
        return None
    device = simpledialog.askstring("首次配对", "这台电脑的名称：", parent=root)
    if not device:
        return None
    return server, code, device

