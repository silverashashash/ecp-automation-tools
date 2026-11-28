from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Mapping


class TaskStatus(str, Enum):
    QUEUED = "queued"
    CLAIMED = "claimed"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    NEEDS_LOGIN = "needs_login"
    CANCELLED = "cancelled"


class OperationLevel(str, Enum):
    HEALTH = "health"
    READ = "read"
    DOWNLOAD = "download"
    WRITE = "write"


@dataclass(frozen=True)
class TaskRecord:
    task_id: str
    tool_code: str
    site: str
    execution_node: str
    operation_level: OperationLevel
    status: TaskStatus
    progress: int
    payload: Mapping[str, Any]
    result: Mapping[str, Any]
    error_code: str
    error_message: str
    created_at: str
    updated_at: str
    started_at: str | None = None
    finished_at: str | None = None


_SECRET_ASSIGNMENT = re.compile(
    r"(?i)(authorization|cookie|token|password|passwd|pin|验证码|secret|api[_-]?key)"
    r"\s*[:=]\s*([^\s,;]+)"
)
_URL_QUERY = re.compile(r"(https?://[^\s?]+)\?[^\s]+", re.IGNORECASE)


def safe_error_text(value: object) -> str:
    text = str(value).replace("\r", " ").replace("\n", " ")
    text = _URL_QUERY.sub(r"\1?[REDACTED]", text)
    text = _SECRET_ASSIGNMENT.sub(r"\1=[REDACTED]", text)
    return text[:1000] or "未知错误"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

