from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from .common import STATUS_LABELS, container, templates


router = APIRouter()


@router.get("/tasks")
def task_list(request: Request):
    app = container(request)
    return templates.TemplateResponse(
        request,
        "tasks/index.html",
        {
            "title": "任务中心",
            "active": "tasks",
            "tasks": app.repository.list_recent(50),
            "status_labels": STATUS_LABELS,
        },
    )


@router.get("/artifacts/{artifact_id}")
def download_artifact(request: Request, artifact_id: str):
    app = container(request)
    artifact = app.repository.get_artifact(artifact_id)
    if artifact is None:
        raise HTTPException(404, "文件不存在")
    try:
        path = app.artifacts.resolve_registered_path(artifact["path"])
    except (ValueError, FileNotFoundError):
        raise HTTPException(404, "文件不存在") from None
    return FileResponse(
        path,
        filename=artifact["filename"],
        media_type=artifact["media_type"],
    )

