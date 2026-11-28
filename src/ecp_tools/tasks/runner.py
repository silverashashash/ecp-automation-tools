from __future__ import annotations

from collections.abc import Callable, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any

from .models import TaskStatus, safe_error_text
from .repository import SQLiteTaskRepository


class NeedsLoginError(RuntimeError):
    pass


class TaskRunner:
    def __init__(self, repository: SQLiteTaskRepository) -> None:
        self.repository = repository
        self._executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="ecp-tools")
        self._futures: dict[str, Future[Any]] = {}

    def submit(
        self,
        task_id: str,
        operation: Callable[[], Mapping[str, Any]],
    ) -> None:
        active = self._futures.get(task_id)
        if active is not None and not active.done():
            raise RuntimeError("任务正在执行")
        self.repository.update_status(task_id, TaskStatus.QUEUED, progress=0)
        self._futures[task_id] = self._executor.submit(
            self._execute, task_id, operation
        )

    def _execute(
        self,
        task_id: str,
        operation: Callable[[], Mapping[str, Any]],
    ) -> None:
        self.repository.update_status(task_id, TaskStatus.RUNNING, progress=5)
        try:
            result = dict(operation())
        except NeedsLoginError as exc:
            self.repository.update_status(
                task_id,
                TaskStatus.NEEDS_LOGIN,
                progress=0,
                error_code="needs_login",
                error_message=exc,
            )
        except Exception as exc:
            self.repository.update_status(
                task_id,
                TaskStatus.FAILED,
                error_code="operation_failed",
                error_message=safe_error_text(exc),
            )
        else:
            self.repository.update_status(
                task_id,
                TaskStatus.SUCCEEDED,
                progress=100,
                result=result,
            )

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=False)

