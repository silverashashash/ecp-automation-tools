from __future__ import annotations

import json
import secrets
import sqlite3
import string
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping

from ecp_tools.tasks import OperationLevel, TaskRecord, TaskStatus
from ecp_tools.tasks.models import safe_error_text, utc_now
from ecp_tools.tasks.repository import SQLiteTaskRepository

from .models import (
    AgentCommand,
    AgentErrorCode,
    AgentHeartbeat,
    AgentPlatform,
    AgentRecord,
    AgentTaskEnvelope,
    PairingResult,
)
from .protocol import validate_command_payload
from .security import hash_secret, secrets_match


_PAIRING_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_TOOL_COMMANDS = {
    "agent.browser.open": AgentCommand.BROWSER_OPEN,
    "agent.session.status": AgentCommand.SESSION_STATUS,
    "project.lookup": AgentCommand.PROJECT_LOOKUP,
    "ecp.project.lookup": AgentCommand.ECP_PROJECT_LOOKUP,
    "etp.template_library.fetch": AgentCommand.ETP_TEMPLATE_LIBRARY_FETCH,
    "etp.template_payload.fetch": AgentCommand.ETP_TEMPLATE_PAYLOAD_FETCH,
    "etp.template.create": AgentCommand.ETP_TEMPLATE_CREATE,
    "etp.template_relation.generate": AgentCommand.ETP_TEMPLATE_RELATION_GENERATE,
    "etp.template_relation.preflight": AgentCommand.ETP_TEMPLATE_RELATION_PREFLIGHT,
    "etp.template_relation.execute": AgentCommand.ETP_TEMPLATE_RELATION_EXECUTE,
    "etp.template_relation.verify": AgentCommand.ETP_TEMPLATE_RELATION_VERIFY,
    "etp.subbid.snapshot": AgentCommand.ETP_SUBBID_SNAPSHOT,
}


def _future_iso(seconds: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat(timespec="seconds")


class AgentRepository:
    def __init__(self, database_path: Path, lease_seconds: int = 60) -> None:
        self.database_path = Path(database_path)
        self.lease_seconds = lease_seconds

    def _connect(self) -> sqlite3.Connection:
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.database_path, timeout=30)
        connection.row_factory = sqlite3.Row
        return connection

    def initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS agents (
                    agent_id TEXT PRIMARY KEY,
                    device_name TEXT NOT NULL,
                    platform TEXT NOT NULL DEFAULT 'windows',
                    secret_hash TEXT NOT NULL,
                    version TEXT NOT NULL,
                    capabilities_json TEXT NOT NULL DEFAULT '[]',
                    session_statuses_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    last_seen_at TEXT,
                    revoked_at TEXT
                );
                CREATE TABLE IF NOT EXISTS agent_pairing_codes (
                    code_hash TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    used_at TEXT
                );
                CREATE TABLE IF NOT EXISTS agent_leases (
                    task_id TEXT PRIMARY KEY,
                    agent_id TEXT NOT NULL,
                    lease_token_hash TEXT NOT NULL,
                    claimed_at TEXT NOT NULL,
                    renewed_at TEXT NOT NULL,
                    lease_expires_at TEXT NOT NULL,
                    FOREIGN KEY(task_id) REFERENCES tasks(task_id),
                    FOREIGN KEY(agent_id) REFERENCES agents(agent_id)
                );
                CREATE INDEX IF NOT EXISTS idx_agent_leases_agent ON agent_leases(agent_id);
                """
            )
            columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(agents)").fetchall()
            }
            if "platform" not in columns:
                connection.execute(
                    "ALTER TABLE agents ADD COLUMN platform TEXT NOT NULL DEFAULT 'windows'"
                )

    def create_pairing_code(self, ttl_seconds: int = 600) -> str:
        code = "".join(secrets.choice(_PAIRING_ALPHABET) for _ in range(10))
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO agent_pairing_codes(code_hash, created_at, expires_at) VALUES(?, ?, ?)",
                (hash_secret(code), utc_now(), _future_iso(ttl_seconds)),
            )
        return code

    def pair(
        self,
        code: str,
        device_name: str,
        version: str,
        platform: AgentPlatform = AgentPlatform.WINDOWS,
    ) -> PairingResult:
        code_hash = hash_secret(code.strip().upper())
        device_name = device_name.strip()[:100]
        version = version.strip()[:40]
        if not device_name or not version:
            raise ValueError("invalid_or_expired_pairing_code")
        prefix = "mac" if platform is AgentPlatform.MACOS else "win"
        agent_id = f"{prefix}-{secrets.token_hex(4)}"
        device_secret = secrets.token_urlsafe(32)
        now = utc_now()
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT expires_at, used_at FROM agent_pairing_codes WHERE code_hash=?",
                (code_hash,),
            ).fetchone()
            if row is None or row["used_at"] is not None or row["expires_at"] < now:
                raise ValueError("invalid_or_expired_pairing_code")
            connection.execute(
                "UPDATE agent_pairing_codes SET used_at=? WHERE code_hash=? AND used_at IS NULL",
                (now, code_hash),
            )
            connection.execute(
                """
                INSERT INTO agents(agent_id, device_name, platform, secret_hash, version, created_at)
                VALUES(?, ?, ?, ?, ?, ?)
                """,
                (
                    agent_id,
                    device_name,
                    platform.value,
                    hash_secret(device_secret),
                    version,
                    now,
                ),
            )
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()
        return PairingResult(agent_id=agent_id, device_secret=device_secret)

    def authenticate(self, agent_id: str, secret: str) -> AgentRecord | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM agents WHERE agent_id=? AND revoked_at IS NULL", (agent_id,)
            ).fetchone()
        if row is None or not secrets_match(secret, row["secret_hash"]):
            return None
        return self._row_to_agent(row)

    def list_agents(self) -> tuple[AgentRecord, ...]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM agents ORDER BY created_at DESC"
            ).fetchall()
        return tuple(self._row_to_agent(row) for row in rows)

    def revoke(self, agent_id: str) -> AgentRecord:
        now = utc_now()
        with self._connect() as connection:
            cursor = connection.execute(
                "UPDATE agents SET revoked_at=? WHERE agent_id=? AND revoked_at IS NULL",
                (now, agent_id),
            )
            if cursor.rowcount != 1:
                raise KeyError(agent_id)
            row = connection.execute("SELECT * FROM agents WHERE agent_id=?", (agent_id,)).fetchone()
        return self._row_to_agent(row)

    def poll(self, agent_id: str, heartbeat: AgentHeartbeat) -> AgentTaskEnvelope | None:
        now = utc_now()
        lease_token = secrets.token_urlsafe(32)
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                """
                UPDATE agents SET version=?, capabilities_json=?, session_statuses_json=?, last_seen_at=?
                WHERE agent_id=? AND revoked_at IS NULL
                """,
                (
                    heartbeat.version[:40],
                    json.dumps(tuple(heartbeat.capabilities), ensure_ascii=False),
                    json.dumps(dict(heartbeat.session_statuses), ensure_ascii=False),
                    now,
                    agent_id,
                ),
            )
            if cursor.rowcount != 1:
                raise PermissionError("agent authentication failed")
            row = connection.execute(
                """
                SELECT * FROM tasks
                WHERE status=? AND execution_node IN (?, ?)
                  AND tool_code IN (
                    'agent.browser.open', 'agent.session.status',
                    'project.lookup', 'ecp.project.lookup',
                    'etp.template_library.fetch', 'etp.template_payload.fetch',
                    'etp.template.create',
                    'etp.template_relation.generate',
                    'etp.template_relation.preflight',
                    'etp.template_relation.execute',
                    'etp.template_relation.verify',
                    'etp.subbid.snapshot'
                  )
                ORDER BY created_at ASC LIMIT 1
                """,
                (
                    TaskStatus.QUEUED.value,
                    f"agent:{agent_id}",
                    f"windows:{agent_id}",
                ),
            ).fetchone()
            if row is None:
                connection.commit()
                return None
            command = _TOOL_COMMANDS[row["tool_code"]]
            payload = validate_command_payload(command, json.loads(row["payload_json"]))
            updated = connection.execute(
                "UPDATE tasks SET status=?, progress=5, updated_at=? WHERE task_id=? AND status=?",
                (TaskStatus.CLAIMED.value, now, row["task_id"], TaskStatus.QUEUED.value),
            )
            if updated.rowcount != 1:
                connection.rollback()
                return None
            connection.execute(
                """
                INSERT INTO agent_leases(task_id, agent_id, lease_token_hash, claimed_at, renewed_at, lease_expires_at)
                VALUES(?, ?, ?, ?, ?, ?)
                """,
                (row["task_id"], agent_id, hash_secret(lease_token), now, now, _future_iso(self.lease_seconds)),
            )
            connection.commit()
            return AgentTaskEnvelope(
                task_id=row["task_id"],
                command=command,
                operation_level=OperationLevel(row["operation_level"]),
                payload=payload,
                lease_token=lease_token,
                lease_seconds=self.lease_seconds,
            )
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def start(self, task_id: str, agent_id: str, lease_token: str) -> TaskRecord:
        return self._transition(task_id, agent_id, lease_token, TaskStatus.CLAIMED, TaskStatus.RUNNING, 10)

    def renew(self, task_id: str, agent_id: str, lease_token: str) -> bool:
        now = utc_now()
        with self._connect() as connection:
            row = self._valid_lease(connection, task_id, agent_id, lease_token)
            if row is None:
                return False
            cursor = connection.execute(
                "UPDATE agent_leases SET renewed_at=?, lease_expires_at=? WHERE task_id=?",
                (now, _future_iso(self.lease_seconds), task_id),
            )
            connection.execute("UPDATE tasks SET updated_at=? WHERE task_id=?", (now, task_id))
            return cursor.rowcount == 1

    def report_progress(
        self,
        task_id: str,
        agent_id: str,
        lease_token: str,
        progress: int,
        message: str,
    ) -> TaskRecord:
        now = utc_now()
        safe_message = safe_error_text(message)[:200]
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            if self._valid_lease(connection, task_id, agent_id, lease_token) is None:
                raise PermissionError("invalid lease")
            row = connection.execute(
                "SELECT progress, result_json FROM tasks WHERE task_id=? AND status=?",
                (task_id, TaskStatus.RUNNING.value),
            ).fetchone()
            if row is None:
                raise ValueError("invalid task transition")
            result = json.loads(row["result_json"] or "{}")
            if not isinstance(result, dict):
                result = {}
            logs = result.get("progress_log", [])
            if not isinstance(logs, list):
                logs = []
            entry = {"at": now, "message": safe_message}
            if not logs or logs[-1].get("message") != safe_message:
                logs.append(entry)
            result["progress_message"] = safe_message
            result["progress_log"] = logs[-100:]
            next_progress = max(int(row["progress"]), max(10, min(int(progress), 95)))
            connection.execute(
                "UPDATE tasks SET progress=?, result_json=?, updated_at=? WHERE task_id=?",
                (next_progress, json.dumps(result, ensure_ascii=False), now, task_id),
            )
            updated = connection.execute(
                "SELECT * FROM tasks WHERE task_id=?", (task_id,)
            ).fetchone()
            connection.commit()
            return SQLiteTaskRepository._row_to_task(updated)
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def complete(
        self,
        task_id: str,
        agent_id: str,
        lease_token: str,
        result: Mapping[str, Any],
    ) -> TaskRecord:
        return self._finish(task_id, agent_id, lease_token, TaskStatus.SUCCEEDED, result=result)

    def fail(
        self,
        task_id: str,
        agent_id: str,
        lease_token: str,
        error_code: AgentErrorCode,
        message: str,
    ) -> TaskRecord:
        status = TaskStatus.NEEDS_LOGIN if error_code is AgentErrorCode.NEEDS_LOGIN else TaskStatus.FAILED
        return self._finish(
            task_id,
            agent_id,
            lease_token,
            status,
            error_code=error_code.value,
            error_message=message,
        )

    def expire_leases(self) -> int:
        now = utc_now()
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                "SELECT task_id FROM agent_leases WHERE lease_expires_at < ?", (now,)
            ).fetchall()
            for row in rows:
                connection.execute(
                    """
                    UPDATE tasks SET status=?, error_code=?, error_message=?, updated_at=?, finished_at=?
                    WHERE task_id=? AND status IN (?, ?)
                    """,
                    (
                        TaskStatus.FAILED.value,
                        AgentErrorCode.AGENT_OFFLINE.value,
                        "执行设备已离线，任务未自动重试",
                        now,
                        now,
                        row["task_id"],
                        TaskStatus.CLAIMED.value,
                        TaskStatus.RUNNING.value,
                    ),
                )
            if rows:
                connection.executemany(
                    "DELETE FROM agent_leases WHERE task_id=?",
                    ((row["task_id"],) for row in rows),
                )
            connection.commit()
            return len(rows)
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def active_task(self, agent_id: str) -> TaskRecord | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT tasks.* FROM tasks JOIN agent_leases USING(task_id)
                WHERE agent_leases.agent_id=? ORDER BY tasks.created_at DESC LIMIT 1
                """,
                (agent_id,),
            ).fetchone()
        return None if row is None else SQLiteTaskRepository._row_to_task(row)

    def _transition(
        self,
        task_id: str,
        agent_id: str,
        lease_token: str,
        expected: TaskStatus,
        target: TaskStatus,
        progress: int,
    ) -> TaskRecord:
        now = utc_now()
        with self._connect() as connection:
            if self._valid_lease(connection, task_id, agent_id, lease_token) is None:
                raise PermissionError("invalid lease")
            cursor = connection.execute(
                """
                UPDATE tasks SET status=?, progress=?, updated_at=?, started_at=COALESCE(started_at, ?)
                WHERE task_id=? AND status=?
                """,
                (target.value, progress, now, now, task_id, expected.value),
            )
            if cursor.rowcount != 1:
                raise ValueError("invalid task transition")
            row = connection.execute("SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone()
        return SQLiteTaskRepository._row_to_task(row)

    def _finish(
        self,
        task_id: str,
        agent_id: str,
        lease_token: str,
        status: TaskStatus,
        *,
        result: Mapping[str, Any] | None = None,
        error_code: str = "",
        error_message: str = "",
    ) -> TaskRecord:
        now = utc_now()
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            if self._valid_lease(connection, task_id, agent_id, lease_token) is None:
                raise PermissionError("invalid lease")
            previous = connection.execute(
                "SELECT result_json FROM tasks WHERE task_id=?", (task_id,)
            ).fetchone()
            previous_result = json.loads(previous["result_json"] or "{}") if previous else {}
            final_result = dict(result or {})
            if isinstance(previous_result, dict):
                if previous_result.get("progress_message"):
                    final_result["progress_message"] = previous_result["progress_message"]
                if isinstance(previous_result.get("progress_log"), list):
                    final_result["progress_log"] = previous_result["progress_log"][-100:]
            cursor = connection.execute(
                """
                UPDATE tasks SET status=?, progress=?, result_json=?, error_code=?, error_message=?,
                    updated_at=?, finished_at=? WHERE task_id=? AND status=?
                """,
                (
                    status.value,
                    100 if status is TaskStatus.SUCCEEDED else 10,
                    json.dumps(final_result, ensure_ascii=False),
                    error_code,
                    safe_error_text(error_message)[:500],
                    now,
                    now,
                    task_id,
                    TaskStatus.RUNNING.value,
                ),
            )
            if cursor.rowcount != 1:
                raise ValueError("invalid task transition")
            connection.execute("DELETE FROM agent_leases WHERE task_id=?", (task_id,))
            row = connection.execute("SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone()
            connection.commit()
            return SQLiteTaskRepository._row_to_task(row)
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def _valid_lease(
        connection: sqlite3.Connection,
        task_id: str,
        agent_id: str,
        lease_token: str,
    ) -> sqlite3.Row | None:
        row = connection.execute(
            "SELECT * FROM agent_leases WHERE task_id=? AND agent_id=?",
            (task_id, agent_id),
        ).fetchone()
        if row is None or row["lease_expires_at"] < utc_now():
            return None
        return row if secrets_match(lease_token, row["lease_token_hash"]) else None

    @staticmethod
    def _row_to_agent(row: sqlite3.Row) -> AgentRecord:
        return AgentRecord(
            agent_id=row["agent_id"],
            device_name=row["device_name"],
            platform=AgentPlatform(row["platform"] or AgentPlatform.WINDOWS.value),
            version=row["version"],
            capabilities=tuple(json.loads(row["capabilities_json"])),
            session_statuses=json.loads(row["session_statuses_json"]),
            created_at=row["created_at"],
            last_seen_at=row["last_seen_at"],
            revoked_at=row["revoked_at"],
        )
