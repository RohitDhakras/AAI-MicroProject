"""FastAPI application factory for ResumeForge.

Usage::

    uvicorn app.main:app --reload

The ``app`` object at module level is created by calling ``create_app()``.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_v1_router
from app.core.config import get_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging, get_logger


def create_app() -> FastAPI:
    """Construct and configure the FastAPI application.

    This factory:

    1. Configures structured logging (JSON in production, console in dev).
    2. Creates the FastAPI instance with appropriate documentation settings.
    3. Registers CORS middleware from ``settings.ALLOWED_ORIGINS``.
    4. Attaches custom exception handlers.
    5. Mounts the ``/api/v1`` router.
    6. Registers a lifespan handler for startup/shutdown events.

    Returns:
        A fully-configured :class:`FastAPI` application ready for serving.
    """
    settings = get_settings()

    # Configure logging as early as possible so all subsequent code can log.
    configure_logging(environment=settings.ENVIRONMENT)
    logger = get_logger(__name__)

    from app.mcp_server.server import create_mcp_server

    mcp_server = create_mcp_server()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
        """Handle application startup and shutdown lifecycle events."""
        logger.info(
            "resumeforge_startup",
            app_name=settings.APP_NAME,
            version=settings.APP_VERSION,
            environment=settings.ENVIRONMENT,
            debug=settings.DEBUG,
        )
        import os

        from app.cluster.coordinator import get_coordinator

        embedded_cluster = None
        if settings.EMBEDDED_WORKERS > 0:
            from app.cluster.embedded import EmbeddedCluster

            embedded_cluster = EmbeddedCluster(
                settings.EMBEDDED_WORKERS,
                capacity=settings.EMBEDDED_WORKER_CAPACITY,
                restart_seconds=settings.EMBEDDED_WORKER_RESTART_SECONDS,
            )
            await embedded_cluster.start()
            os.environ.setdefault("CLUSTER_WORKERS", ",".join(embedded_cluster.addresses))

        coordinator = get_coordinator()
        if coordinator is not None:
            await coordinator.start()
        # the MCP server's session manager must run for the app's whole life
        async with mcp_server.session_manager.run():
            yield
        if coordinator is not None:
            await coordinator.stop()
        if embedded_cluster is not None:
            await embedded_cluster.stop()
        logger.info("resumeforge_shutdown", app_name=settings.APP_NAME)

    # Disable interactive docs in production to reduce attack surface.
    docs_url = "/docs" if settings.DEBUG else None
    redoc_url = "/redoc" if settings.DEBUG else None
    openapi_url = "/openapi.json" if settings.DEBUG else None

    application = FastAPI(
        title=settings.APP_NAME,
        description=(
            "ResumeForge — AI-powered Resume Engineering SaaS. "
            "Backend REST API."
        ),
        version=settings.APP_VERSION,
        docs_url=docs_url,
        redoc_url=redoc_url,
        openapi_url=openapi_url,
        lifespan=lifespan,
    )

    # ---- CORS ------------------------------------------------------------
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.ALLOWED_ORIGINS,
        allow_origin_regex=settings.ALLOWED_ORIGIN_REGEX or None,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ---- Exception handlers ----------------------------------------------
    register_exception_handlers(application)

    # ---- Routers ---------------------------------------------------------
    application.include_router(
        api_v1_router,
        prefix=settings.API_V1_PREFIX,
    )

    # ---- MCP server (Model Context Protocol) at /mcp/ -----------------------
    application.mount("/mcp", mcp_server.streamable_http_app())

    return application


# Module-level app instance consumed by uvicorn / gunicorn.
app: FastAPI = create_app()
