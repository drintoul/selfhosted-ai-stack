import logging
import time
import uuid

from fastapi import FastAPI
from starlette.requests import Request
from starlette.responses import JSONResponse

from admin_ui.config import Settings
from admin_ui.logging import correlation_id_context

logger = logging.getLogger(__name__)
_BODY_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def add_admin_ui_middleware(app: FastAPI, settings: Settings) -> None:
    @app.middleware("http")
    async def security_size_correlation_and_access_log(request: Request, call_next):
        start = time.perf_counter()
        correlation_id = str(uuid.uuid4())
        request.state.correlation_id = correlation_id
        status_code = 500
        response = None
        try:
            if request.method in _BODY_METHODS:
                content_length = request.headers.get("content-length")
                if content_length is None:
                    response = JSONResponse(status_code=411, content={"detail": "content-length required"})
                else:
                    try:
                        body_size = int(content_length)
                    except ValueError:
                        body_size = -1
                    if body_size < 0:
                        response = JSONResponse(status_code=400, content={"detail": "invalid content-length"})
                    elif body_size > settings.admin_ui_max_request_bytes:
                        response = JSONResponse(status_code=413, content={"detail": "request body too large"})
            if response is None:
                response = await call_next(request)
            status_code = response.status_code
            effective = getattr(request.state, "correlation_id", correlation_id)
            response.headers[settings.admin_ui_gateway_correlation_id_header] = effective
            frame_src = "frame-src 'self'"
            if settings.admin_ui_langfuse_external_url:
                frame_src += f" {settings.admin_ui_langfuse_external_url}"
            response.headers["Content-Security-Policy"] = f"default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; {frame_src}; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
            if request.url.path == "/" or request.url.path.startswith("/static/"):
                response.headers["Cache-Control"] = "no-cache"
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["X-Frame-Options"] = "DENY"
            return response
        finally:
            latency_ms = (time.perf_counter() - start) * 1000
            effective = getattr(request.state, "correlation_id", correlation_id)
            token = correlation_id_context.set(effective)
            try:
                logger.info(
                    "request completed",
                    extra={"structured_fields": {"route": request.url.path, "method": request.method, "status_code": status_code, "latency_ms": round(latency_ms, 3)}},
                )
            finally:
                correlation_id_context.reset(token)
