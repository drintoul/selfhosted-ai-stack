import logging

import uvicorn
from fastapi import FastAPI

from harness.api.middleware import CorrelationIdMiddleware
from harness.api.routes import router
from harness.config import Settings, load_settings
from harness.logging import configure_logging


def create_app(settings: Settings) -> FastAPI:
    configure_logging(settings.harness_log_level)
    app = FastAPI(
        title="AI agent harness",
        version="0.1.0",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.settings = settings
    app.add_middleware(CorrelationIdMiddleware, header_name=settings.harness_correlation_id_header)
    app.include_router(router)
    return app


def main() -> None:
    settings = load_settings()
    app = create_app(settings)
    logging.getLogger(__name__).info(
        "starting harness",
        extra={"structured_fields": {"host": settings.harness_host, "port": settings.harness_container_port}},
    )
    uvicorn.run(
        app,
        host=settings.harness_host,
        port=settings.harness_container_port,
        log_config=None,
        access_log=False,
    )


if __name__ == "__main__":
    main()
