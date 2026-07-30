from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .api.routers import auth, chat, ingest, library, papers, projects, system, workspaces
from .auth.session import MemorySessionStore
from .config import get_settings
from .db.schema import init_db
from .services.paper_processing import PaperProcessingExecutor
from .services.paper_l1_overviews import PaperL1OverviewExecutor
from .services.workspace.builds import WorkspaceBuildExecutor


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    init_db()
    settings = get_settings()
    paper_executor = PaperProcessingExecutor() if settings.paper_processing_enabled else None
    application.state.paper_processing_executor = paper_executor
    paper_l1_executor = PaperL1OverviewExecutor()
    application.state.paper_l1_overview_executor = paper_l1_executor
    workspace_executor = WorkspaceBuildExecutor()
    application.state.workspace_build_executor = workspace_executor
    if paper_executor is not None:
        paper_executor.start()
    paper_l1_executor.start()
    workspace_executor.start()
    try:
        yield
    finally:
        workspace_executor.stop()
        if paper_executor is not None:
            paper_executor.stop()
        paper_l1_executor.stop()


def create_app() -> FastAPI:
    application = FastAPI(title="PaperWiki API", version="0.3.0", lifespan=lifespan)
    application.state.session_store = MemorySessionStore(get_settings().session_ttl_seconds)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://127.0.0.1:5173",
            "http://localhost:5173",
            "http://127.0.0.1:5174",
            "http://localhost:5174",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    application.include_router(auth.router)
    application.include_router(system.router)
    application.include_router(ingest.router)
    application.include_router(papers.router)
    application.include_router(chat.router)
    application.include_router(library.router)
    application.include_router(projects.router)
    application.include_router(workspaces.router)
    return application


app = create_app()
