import re
import uuid

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from harness.logging import correlation_id_context

_SAFE_CORRELATION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{7,127}$")


class CorrelationIdMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, header_name: str):
        super().__init__(app)
        self.header_name = header_name

    async def dispatch(self, request: Request, call_next) -> Response:
        incoming = request.headers.get(self.header_name, "")
        correlation_id = incoming if _SAFE_CORRELATION_ID.fullmatch(incoming) else str(uuid.uuid4())
        token = correlation_id_context.set(correlation_id)
        try:
            response = await call_next(request)
            response.headers[self.header_name] = correlation_id
            return response
        finally:
            correlation_id_context.reset(token)
