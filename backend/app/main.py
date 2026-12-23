"""FastAPI application factory.

Run locally::

    uvicorn app.main:app --reload --port 8000

Interactive API docs: http://localhost:8000/docs
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.api.routes.system import auth_router, health_router, stats_router
from app.api.routes.verifications import router as verifications_router
from app.core.config import Settings, get_settings
from app.core.errors import register_error_handlers
from app.core.logging import configure_logging
from app.services.container import Container, build_container

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None, container: Container | None = None) -> FastAPI:
    settings = container.settings if container else (settings or get_settings())
    configure_logging(settings.log_level)

    insecure = settings.insecure_defaults()
    if insecure and settings.environment == "production":
        raise RuntimeError(f"Refusing to start in production with default secrets: {', '.join(insecure)}")
    if insecure:
        logger.warning("Development defaults in use for: %s", ", ".join(insecure))

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.container = container or build_container(settings)
        await app.state.container.repository.init()
        if settings.warmup_models:
            await asyncio.to_thread(app.state.container.components.warmup)
        logger.info("%s %s ready (%s)", settings.app_name, __version__, settings.environment)
        yield
        await app.state.container.repository.close()

    app = FastAPI(
        title=f"{settings.app_name} API",
        version=__version__,
        description="AI-powered identity verification and fraud detection. See docs/API.md.",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-API-Key", "X-Progress-Token"],
    )
    register_error_handlers(app)

    api = APIRouter(prefix=settings.api_prefix)
    for router in (health_router, auth_router, verifications_router, stats_router):
        api.include_router(router)
    app.include_router(api)
    return app


app = create_app()
