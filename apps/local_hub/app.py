from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from apps.web.dependencies import AppContainer
from apps.web.routes import (
    ecp_projects,
    subbid,
    tasks,
    template_create,
    template_dedup,
    template_relation,
)
from ecp_tools.agent import AgentRepository
from ecp_tools.config import Settings
from ecp_tools.storage import ArtifactStore
from ecp_tools.subbid import AgentSubbidApi, SubbidApplication
from ecp_tools.tasks import SQLiteTaskRepository
from ecp_tools.tasks.runner import TaskRunner
from ecp_tools.template_create import AgentTemplateCreateApi, TemplateCreateApplication
from ecp_tools.template_dedup import AgentTemplateApi
from ecp_tools.template_dedup.service import TemplateDedupApplication
from ecp_tools.template_relation import (
    AgentTemplateRelationApi,
    TemplateRelationApplication,
)

from .bundle_loader import load_bundle_modules, resolve_bundle_dir
from .direct_executor import LocalDirectExecutor


PROJECT_ROOT = Path(__file__).resolve().parents[2]


def build_local_container(settings: Settings) -> tuple[AppContainer, LocalDirectExecutor]:
    settings.ensure_directories()
    repository = SQLiteTaskRepository(settings.database_path)
    repository.initialize()
    repository.recover_interrupted()
    agent_repository = AgentRepository(settings.database_path)
    agent_repository.initialize()
    artifacts = ArtifactStore(settings.task_root)
    runner = TaskRunner(repository)
    local_executor = LocalDirectExecutor(settings, repository)

    container = AppContainer(
        settings=settings,
        repository=repository,
        agent_repository=agent_repository,
        artifacts=artifacts,
        runner=runner,
        template_dedup=None,  # type: ignore[arg-type]
        template_create=None,  # type: ignore[arg-type]
        template_relation=None,  # type: ignore[arg-type]
        subbid=None,  # type: ignore[arg-type]
    )
    container.template_dedup = TemplateDedupApplication(
        repository=repository,
        artifacts=artifacts,
        template_api_factory=lambda host, environment, execution_node: AgentTemplateApi(
            executor=local_executor,  # type: ignore[arg-type]
            execution_node=execution_node,
            environment=environment,
            host=host,
        ),
    )
    container.template_create = TemplateCreateApplication(
        repository=repository,
        artifacts=artifacts,
        agent_api=AgentTemplateCreateApi(local_executor),  # type: ignore[arg-type]
    )
    container.template_relation = TemplateRelationApplication(
        repository=repository,
        artifacts=artifacts,
        agent_api=AgentTemplateRelationApi(local_executor),  # type: ignore[arg-type]
    )
    container.subbid = SubbidApplication(
        repository=repository,
        artifacts=artifacts,
        agent_api=AgentSubbidApi(local_executor),  # type: ignore[arg-type]
    )
    return container, local_executor


def create_local_app(settings: Settings | None = None) -> FastAPI:
    resolved_settings = settings or Settings.from_env()
    bundle_dir = resolve_bundle_dir(PROJECT_ROOT)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        container, local_executor = build_local_container(resolved_settings)
        app.state.container = container
        app.state.local_executor = local_executor
        yield
        container.runner.shutdown()

    app = FastAPI(title="ECP/ETP 本地一体工作台", lifespan=lifespan)

    static_dir = PROJECT_ROOT / "static"
    if static_dir.is_dir():
        app.mount("/static", StaticFiles(directory=static_dir), name="static")

    bundle_ctx = load_bundle_modules(app, bundle_dir)
    app.state.bundle = bundle_ctx

    app.include_router(template_dedup.router)
    app.include_router(template_create.router)
    app.include_router(subbid.router)
    app.include_router(template_relation.router)
    app.include_router(ecp_projects.router)
    app.include_router(tasks.router)

    web_dist = bundle_ctx.web_dist_dir
    assets_dir = web_dist / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=assets_dir), name="web_assets")

    @app.get("/", include_in_schema=False)
    async def serve_spa_root():
        index_html = web_dist / "index.html"
        if index_html.is_file():
            return FileResponse(index_html)
        return JSONResponse(
            {"status": "frontend_not_built", "hint": "Run npm run build in frontend/"},
            status_code=503,
        )

    @app.get("/ui/{full_path:path}", include_in_schema=False)
    async def serve_spa_subpath(full_path: str):
        index_html = web_dist / "index.html"
        if index_html.is_file():
            return FileResponse(index_html)
        raise HTTPException(status_code=404, detail="Frontend bundle not built")

    return app


app = create_local_app()
