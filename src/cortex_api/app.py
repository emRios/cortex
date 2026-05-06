from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncIterator

import asyncpg
import httpx
from fastapi import FastAPI

from cortex_api.settings import load_settings
from cortex_runtime.api import router as runtime_router
from cortex_runtime.repository import RuntimeRepository
from cortex_runtime.service import RuntimeService
from intent_router.classifier import IntentClassifier
from release_coordinator.api import router as releases_router
from release_coordinator.clients import AdminProjectionClient, GoldenCampaignClient
from release_coordinator.repository import ReleaseRepository
from release_coordinator.service import ReleaseCoordinatorService


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = load_settings()
    pool = await asyncpg.create_pool(settings.database_url)
    http_client = httpx.AsyncClient(timeout=settings.request_timeout_s)

    # Cargar bundle del clasificador para obtener la lista oficial de
    # router_intents válidos. Si el bundle no existe o no se puede deserializar,
    # la API no arranca: preferimos fallar en startup que dejar pasar mappings
    # con intents que el modelo desconoce.
    classifier = IntentClassifier()
    classifier.load(settings.classifier_bundle_path)
    valid_router_intents = set(classifier.clf.classes_)

    runtime_service = RuntimeService(
        RuntimeRepository(pool),
        valid_router_intents=valid_router_intents,
    )
    release_service = ReleaseCoordinatorService(
        repository=ReleaseRepository(pool),
        golden_client=GoldenCampaignClient(
            http_client=http_client,
            base_url=settings.golden_bridge_api_url,
        ),
        runtime=runtime_service,
        admin_projection=AdminProjectionClient(
            http_client=http_client,
            callback_url=settings.admin_release_callback_url,
        ),
        snapshot_dir=settings.release_snapshot_dir,
        golden_campaigns_dir=settings.golden_campaigns_dir,
    )

    app.state.db_pool = pool
    app.state.runtime_service = runtime_service
    app.state.release_service = release_service

    await release_service.resume_incomplete()
    try:
        yield
    finally:
        await http_client.aclose()
        await pool.close()


def create_app() -> FastAPI:
    app = FastAPI(
        title="Cortex API",
        version="0.1.0",
        description="Runtime and release coordination API for Cortex.",
        lifespan=lifespan,
    )
    app.include_router(runtime_router)
    app.include_router(releases_router)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "service": "cortex"}

    return app


app = create_app()
