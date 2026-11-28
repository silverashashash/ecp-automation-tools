from __future__ import annotations

import logging
from typing import Any, Mapping

import requests

from .models import AgentErrorCode, AgentHeartbeat, AgentPlatform, AgentTaskEnvelope, PairingResult
from .protocol import envelope_from_mapping


class AgentApiClient:
    def __init__(self, server_url: str, agent_id: str, device_secret: str) -> None:
        self.server_url = server_url.rstrip("/")
        self.agent_id = agent_id
        self._device_secret = device_secret
        self._http = requests.Session()
        self._http.trust_env = False
        self._log = logging.getLogger("windows_agent.api")

    @staticmethod
    def pair(
        server_url: str,
        pairing_code: str,
        device_name: str,
        version: str,
        platform: AgentPlatform = AgentPlatform.WINDOWS,
    ) -> PairingResult:
        with requests.Session() as session:
            session.trust_env = False
            response = session.post(
                f"{server_url.rstrip('/')}/api/agents/pair",
                json={
                    "pairing_code": pairing_code,
                    "device_name": device_name,
                    "version": version,
                    "platform": platform.value,
                },
                timeout=(10, 30),
                allow_redirects=False,
            )
        response.raise_for_status()
        value = response.json()
        return PairingResult(
            agent_id=str(value["agent_id"]),
            device_secret=str(value["device_secret"]),
        )

    def poll(self, heartbeat: AgentHeartbeat) -> AgentTaskEnvelope | None:
        value = self._post(
            "/api/agents/poll",
            {
                "version": heartbeat.version,
                "capabilities": list(heartbeat.capabilities),
                "session_statuses": dict(heartbeat.session_statuses),
            },
        )
        task = value.get("task")
        return None if task is None else envelope_from_mapping(task)

    def start(self, task_id: str, lease_token: str) -> None:
        self._post(f"/api/agents/tasks/{task_id}/start", {"lease_token": lease_token})

    def renew(self, task_id: str, lease_token: str) -> bool:
        value = self._post(
            f"/api/agents/tasks/{task_id}/renew", {"lease_token": lease_token}
        )
        return value.get("renewed") is True

    def progress(
        self,
        task_id: str,
        lease_token: str,
        progress: int,
        message: str,
    ) -> None:
        self._post(
            f"/api/agents/tasks/{task_id}/progress",
            {
                "lease_token": lease_token,
                "progress": progress,
                "message": message,
            },
        )

    def complete(
        self, task_id: str, lease_token: str, result: Mapping[str, Any]
    ) -> None:
        self._post(
            f"/api/agents/tasks/{task_id}/complete",
            {"lease_token": lease_token, "result": dict(result)},
        )

    def fail(
        self,
        task_id: str,
        lease_token: str,
        error_code: AgentErrorCode,
        message: str,
    ) -> None:
        self._post(
            f"/api/agents/tasks/{task_id}/fail",
            {
                "lease_token": lease_token,
                "error_code": error_code.value,
                "message": message[:500],
            },
        )

    def _post(self, path: str, body: Mapping[str, Any]) -> Mapping[str, Any]:
        try:
            response = self._http.post(
                f"{self.server_url}{path}",
                headers={
                    "X-Agent-ID": self.agent_id,
                    "Authorization": f"Bearer {self._device_secret}",
                },
                json=dict(body),
                timeout=(10, 30),
                allow_redirects=False,
            )
            self._log.debug("POST %s -> HTTP %s", path, response.status_code)
            response.raise_for_status()
            value = response.json()
            if not isinstance(value, Mapping):
                raise RuntimeError("server response is not an object")
            return value
        except requests.RequestException as exc:
            self._log.warning("POST %s failed: %s", path, type(exc).__name__)
            raise
