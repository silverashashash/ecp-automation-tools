from __future__ import annotations

import logging
import threading
from collections.abc import Callable

import requests

from ecp_tools.agent import AgentErrorCode, AgentHeartbeat, AgentTaskEnvelope
from ecp_tools.agent.client import AgentApiClient
from ecp_tools.tasks.models import safe_error_text

from .config import DesktopAgentConfig
from .dispatcher import CommandDispatcher
from .errors import AgentCommandError


StatusCallback = Callable[[str, str], None]


class AgentRuntime:
    def __init__(
        self,
        config: DesktopAgentConfig,
        client: AgentApiClient,
        dispatcher: CommandDispatcher,
        on_status: StatusCallback | None = None,
    ) -> None:
        self.config = config
        self.client = client
        self.dispatcher = dispatcher
        self.on_status = on_status or (lambda _key, _value: None)
        self.session_statuses: dict[str, str] = {}
        self.current_task = ""
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._log = logging.getLogger("desktop_agent.runtime")

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="agent-poll", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3)

    @property
    def busy(self) -> bool:
        return bool(self.current_task)

    def _run(self) -> None:
        backoffs = (5, 10, 20, 30)
        failures = 0
        while not self._stop.is_set():
            try:
                envelope = self.client.poll(
                    AgentHeartbeat(
                        version=self.config.version,
                        capabilities=self.config.capabilities,
                        session_statuses=dict(self.session_statuses),
                    )
                )
                failures = 0
                self.on_status("connection", "已连接")
                if envelope is None:
                    self._stop.wait(5)
                    continue
                self._execute(envelope)
            except requests.RequestException as exc:
                wait = backoffs[min(failures, len(backoffs) - 1)]
                failures += 1
                self.on_status("connection", "连接中断，正在重试")
                self.on_status("error", type(exc).__name__)
                self._stop.wait(wait)
            except Exception as exc:
                self._log.exception("agent poll loop failed: %s", type(exc).__name__)
                self.on_status("error", safe_error_text(exc))
                self._stop.wait(5)

    def _execute(self, envelope: AgentTaskEnvelope) -> None:
        self.current_task = envelope.task_id
        self.on_status("task", f"{envelope.command.value} · {envelope.task_id}")
        lease_stop = threading.Event()
        renewer: threading.Thread | None = None
        try:
            self.client.start(envelope.task_id, envelope.lease_token)
            renewer = threading.Thread(
                target=self._renew_lease,
                args=(envelope, lease_stop),
                name="agent-lease",
                daemon=True,
            )
            renewer.start()
            def report_progress(progress: int, message: str) -> None:
                try:
                    self.client.progress(
                        envelope.task_id,
                        envelope.lease_token,
                        progress,
                        message,
                    )
                except Exception:
                    self._log.warning(
                        "progress update failed: %s", envelope.task_id
                    )

            result = self.dispatcher.execute(envelope, report_progress)
            site = str(result.get("site", ""))
            state = str(result.get("state", ""))
            environment = str(envelope.payload.get("environment", "external"))
            if site and state:
                self.session_statuses[f"{site}:{environment}"] = state
                self.on_status(site, state)
            if not self._stop.is_set():
                self.client.complete(envelope.task_id, envelope.lease_token, result)
        except AgentCommandError as exc:
            if not self._stop.is_set():
                self.client.fail(
                    envelope.task_id,
                    envelope.lease_token,
                    exc.code,
                    safe_error_text(exc),
                )
            self.on_status("error", safe_error_text(exc))
        except Exception as exc:
            self._log.exception("task execution failed: %s", type(exc).__name__)
            if not self._stop.is_set():
                self.client.fail(
                    envelope.task_id,
                    envelope.lease_token,
                    AgentErrorCode.OPERATION_FAILED,
                    safe_error_text(exc),
                )
            self.on_status("error", safe_error_text(exc))
        finally:
            lease_stop.set()
            if renewer:
                renewer.join(timeout=1)
            self.current_task = ""
            self.on_status("task", "空闲")

    def _renew_lease(self, envelope: AgentTaskEnvelope, stop: threading.Event) -> None:
        while not stop.wait(20):
            try:
                if not self.client.renew(envelope.task_id, envelope.lease_token):
                    return
            except Exception:
                self._log.warning("lease renewal failed: %s", envelope.task_id)
