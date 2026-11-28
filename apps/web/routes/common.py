from __future__ import annotations

from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates


PROJECT_ROOT = Path(__file__).resolve().parents[3]
templates = Jinja2Templates(directory=PROJECT_ROOT / "templates")


def container(request: Request):
    return request.app.state.container


STATUS_LABELS = {
    "queued": "等待执行",
    "claimed": "已领取",
    "running": "运行中",
    "succeeded": "已完成",
    "failed": "失败",
    "needs_login": "需要登录",
    "cancelled": "已取消",
}

