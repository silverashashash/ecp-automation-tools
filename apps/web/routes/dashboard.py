from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Request

from .common import STATUS_LABELS, container, templates


router = APIRouter()


@router.get("/")
def dashboard(request: Request):
    app = container(request)
    recent = app.repository.list_recent(50)
    today = datetime.now().date().isoformat()
    running = sum(task.status.value in {"queued", "claimed", "running"} for task in recent)
    completed_today = sum(
        task.status.value == "succeeded" and task.updated_at[:10] == today
        for task in recent
    )
    return templates.TemplateResponse(
        request,
        "dashboard.html",
        {
            "title": "工作台",
            "active": "dashboard",
            "running": running,
            "completed_today": completed_today,
            "etp_route": app.repository.get_setting("etp_execution_node", "mac"),
            "recent": recent[:5],
            "status_labels": STATUS_LABELS,
        },
    )

