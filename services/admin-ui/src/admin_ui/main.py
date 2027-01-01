import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import uvicorn
from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse
import hashlib
from fastapi.staticfiles import StaticFiles

from admin_ui.app import router
from admin_ui.config import Settings, load_settings
from admin_ui.gateway_client import GatewayClient
from admin_ui.logging import configure_logging
from admin_ui.middleware import add_admin_ui_middleware
from admin_ui.rate_limit import InMemoryRateLimiter

STATIC_DIR = Path(__file__).parent / "static"


def build_gateway_client(settings: Settings) -> GatewayClient:
    timeout = httpx.Timeout(
        connect=settings.admin_ui_gateway_connect_timeout_ms / 1000,
        read=settings.admin_ui_gateway_read_timeout_ms / 1000,
        write=settings.admin_ui_gateway_write_timeout_ms / 1000,
        pool=settings.admin_ui_gateway_pool_timeout_ms / 1000,
    )
    client = httpx.AsyncClient(
        base_url=settings.admin_ui_gateway_base_url,
        timeout=timeout,
        headers={"Authorization": f"Bearer {settings.admin_ui_gateway_api_key}"},
    )
    return GatewayClient(client=client, correlation_id_header=settings.admin_ui_gateway_correlation_id_header)


def create_app(settings: Settings, gateway_client_factory=build_gateway_client) -> FastAPI:
    configure_logging(settings.admin_ui_log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        gateway_client = gateway_client_factory(settings)
        app.state.gateway_client = gateway_client
        app.state.rate_limiter = InMemoryRateLimiter(limit=settings.admin_ui_rate_limit_requests, window_seconds=settings.admin_ui_rate_limit_window_seconds)
        try:
            yield
        finally:
            await gateway_client.aclose()

    app = FastAPI(title="AI agent LAN admin UI", version="0.1.0", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.settings = settings
    add_admin_ui_middleware(app, settings)
    app.include_router(router)
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/", include_in_schema=False)
    def index():
        # Inject content-hash version params so browsers always fetch fresh
        # assets after a deploy, regardless of cache state.
        html = (STATIC_DIR / "index.html").read_text()
        for asset in ("app.js", "styles.css"):
            digest = hashlib.sha256((STATIC_DIR / asset).read_bytes()).hexdigest()[:12]
            html = html.replace(f"/static/{asset}", f"/static/{asset}?v={digest}")
        return HTMLResponse(html)

    return app


def main() -> None:
    settings = load_settings()
    app = create_app(settings)
    logging.getLogger(__name__).info("starting admin UI", extra={"structured_fields": {"host": settings.admin_ui_host, "port": settings.admin_ui_container_port}})
    uvicorn.run(app, host=settings.admin_ui_host, port=settings.admin_ui_container_port, log_config=None, access_log=False)


if __name__ == "__main__":
    main()
