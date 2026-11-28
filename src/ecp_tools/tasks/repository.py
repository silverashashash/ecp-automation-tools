from __future__ import annotations

import json
import secrets
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from .models import OperationLevel, TaskRecord, TaskStatus, safe_error_text, utc_now


class SQLiteTaskRepository:
    def __init__(self, database_path: Path) -> None:
        self.database_path = Path(database_path)

    def _connect(self) -> sqlite3.Connection:
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.database_path, timeout=30)
        connection.row_factory = sqlite3.Row
        return connection

    def initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS tasks (
                    task_id TEXT PRIMARY KEY,
                    tool_code TEXT NOT NULL,
                    site TEXT NOT NULL,
                    execution_node TEXT NOT NULL,
                    operation_level TEXT NOT NULL,
                    status TEXT NOT NULL,
                    progress INTEGER NOT NULL DEFAULT 0,
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    result_json TEXT NOT NULL DEFAULT '{}',
                    error_code TEXT NOT NULL DEFAULT '',
                    error_message TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    started_at TEXT,
                    finished_at TEXT
                );
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS artifacts (
                    artifact_id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    path TEXT NOT NULL,
                    media_type TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(task_id) REFERENCES tasks(task_id)
                );
                CREATE INDEX IF NOT EXISTS idx_tasks_created_at
                    ON tasks(created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_artifacts_task_id
                    ON artifacts(task_id);
                """
            )
            connection.execute(
                "INSERT OR IGNORE INTO settings(key, value, updated_at) VALUES(?, ?, ?)",
                ("etp_execution_node", "mac", utc_now()),
            )

    def recover_interrupted(self) -> int:
        now = utc_now()
        with self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE tasks
                SET status=?, error_code=?, error_message=?, updated_at=?, finished_at=?
                WHERE status IN (?, ?)
                """,
                (
                    TaskStatus.FAILED.value,
                    "service_restarted",
                    "服务已重启，请人工重新执行",
                    now,
                    now,
                    TaskStatus.CLAIMED.value,
                    TaskStatus.RUNNING.value,
                ),
            )
            return cursor.rowcount

    def create_task(
        self,
        *,
        tool_code: str,
        site: str,
        execution_node: str,
        operation_level: OperationLevel,
        payload: Mapping[str, Any] | None = None,
    ) -> TaskRecord:
        prefix = "TPL" if tool_code == "etp.template_dedup" else "TASK"
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        task_id = f"{prefix}-{stamp}-{secrets.token_hex(2)}"
        now = utc_now()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO tasks(
                    task_id, tool_code, site, execution_node, operation_level,
                    status, progress, payload_json, result_json, created_at, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, 0, ?, '{}', ?, ?)
                """,
                (
                    task_id,
                    tool_code,
                    site,
                    execution_node,
                    operation_level.value,
                    TaskStatus.QUEUED.value,
                    json.dumps(payload or {}, ensure_ascii=False),
                    now,
                    now,
                ),
            )
        task = self.get(task_id)
        if task is None:
            raise RuntimeError("任务创建后无法读取")
        return task

    def get(self, task_id: str) -> TaskRecord | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM tasks WHERE task_id=?", (task_id,)
            ).fetchone()
        return None if row is None else self._row_to_task(row)

    def list_recent(self, limit: int = 50) -> tuple[TaskRecord, ...]:
        limit = max(1, min(int(limit), 200))
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM tasks ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return tuple(self._row_to_task(row) for row in rows)

    def update_status(
        self,
        task_id: str,
        status: TaskStatus,
        *,
        progress: int | None = None,
        result: Mapping[str, Any] | None = None,
        error_code: str = "",
        error_message: object = "",
    ) -> TaskRecord:
        current = self.get(task_id)
        if current is None:
            raise KeyError(task_id)
        now = utc_now()
        next_progress = current.progress if progress is None else max(0, min(progress, 100))
        started_at = current.started_at
        if status in {TaskStatus.CLAIMED, TaskStatus.RUNNING} and started_at is None:
            started_at = now
        finished_at = current.finished_at
        if status in {TaskStatus.SUCCEEDED, TaskStatus.FAILED, TaskStatus.CANCELLED}:
            finished_at = now
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE tasks SET status=?, progress=?, result_json=?, error_code=?,
                    error_message=?, updated_at=?, started_at=?, finished_at=?
                WHERE task_id=?
                """,
                (
                    status.value,
                    next_progress,
                    json.dumps(result if result is not None else current.result, ensure_ascii=False),
                    error_code,
                    safe_error_text(error_message) if error_message else "",
                    now,
                    started_at,
                    finished_at,
                    task_id,
                ),
            )
        updated = self.get(task_id)
        if updated is None:
            raise RuntimeError("任务更新后无法读取")
        return updated

    def register_artifact(
        self,
        *,
        task_id: str,
        filename: str,
        path: Path,
        media_type: str,
    ) -> str:
        artifact_id = secrets.token_urlsafe(12)
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO artifacts(artifact_id, task_id, filename, path, media_type, created_at)
                VALUES(?, ?, ?, ?, ?, ?)
                """,
                (artifact_id, task_id, filename, str(path), media_type, utc_now()),
            )
        return artifact_id

    def list_artifacts(self, task_id: str) -> tuple[Mapping[str, str], ...]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM artifacts WHERE task_id=? ORDER BY created_at", (task_id,)
            ).fetchall()
        return tuple(dict(row) for row in rows)

    def get_artifact(self, artifact_id: str) -> Mapping[str, str] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM artifacts WHERE artifact_id=?", (artifact_id,)
            ).fetchone()
        return None if row is None else dict(row)

    def get_setting(self, key: str, default: str = "") -> str:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT value FROM settings WHERE key=?", (key,)
            ).fetchone()
        return default if row is None else str(row["value"])

    def set_setting(self, key: str, value: str) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO settings(key, value, updated_at) VALUES(?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
                """,
                (key, value, utc_now()),
            )

    @staticmethod
    def _row_to_task(row: sqlite3.Row) -> TaskRecord:
        return TaskRecord(
            task_id=row["task_id"],
            tool_code=row["tool_code"],
            site=row["site"],
            execution_node=row["execution_node"],
            operation_level=OperationLevel(row["operation_level"]),
            status=TaskStatus(row["status"]),
            progress=int(row["progress"]),
            payload=json.loads(row["payload_json"]),
            result=json.loads(row["result_json"]),
            error_code=row["error_code"],
            error_message=row["error_message"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            started_at=row["started_at"],
            finished_at=row["finished_at"],
        )
