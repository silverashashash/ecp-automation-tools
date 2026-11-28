from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from ecp_tools.config import Settings

from .dependencies import build_container
from .routes import agents, dashboard, ecp_projects, nodes, subbid, tasks, template_create, template_dedup, template_relation


PROJECT_ROOT = Path(__file__).resolve().parents[2]


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved_settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        container = build_container(resolved_settings)
        app.state.container = container
        yield
        container.runner.shutdown()

    app = FastAPI(title="采购工具中心", lifespan=lifespan)
    app.mount("/static", StaticFiles(directory=PROJECT_ROOT / "static"), name="static")
    app.include_router(dashboard.router)
    app.include_router(template_dedup.router)
    app.include_router(template_create.router)
    app.include_router(subbid.router)
    app.include_router(template_relation.router)
    app.include_router(tasks.router)
    app.include_router(nodes.router)
    app.include_router(agents.router)
    app.include_router(ecp_projects.router)
    return app


app = create_app()
