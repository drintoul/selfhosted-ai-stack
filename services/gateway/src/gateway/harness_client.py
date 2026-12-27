import httpx


class HarnessClientError(Exception):
    """The harness upstream could not be reached or returned an unusable response."""


class HarnessClientTimeout(HarnessClientError):
    """The harness upstream timed out."""


class HarnessClient:
    def __init__(
        self,
        *,
        timeout: httpx.Timeout,
        ready_timeout_ms: int,
        correlation_id_header: str,
        client: httpx.AsyncClient,
    ) -> None:
        self.timeout = timeout
        self.ready_timeout_ms = ready_timeout_ms
        self.correlation_id_header = correlation_id_header
        self._client = client

    async def aclose(self) -> None:
        await self._client.aclose()

    async def health(self) -> httpx.Response:
        try:
            return await self._client.get("/healthz", timeout=self.ready_timeout_ms / 1000)
        except httpx.TimeoutException as exc:
            raise HarnessClientTimeout("harness health check timed out") from exc
        except httpx.TransportError as exc:
            raise HarnessClientError("harness health check transport failure") from exc

    async def run_smoke(self, payload: dict[str, str], *, correlation_id: str) -> httpx.Response:
        try:
            return await self._client.post(
                "/v1/agent/smoke",
                json=payload,
                headers={self.correlation_id_header: correlation_id},
            )
        except httpx.TimeoutException as exc:
            raise HarnessClientTimeout("harness run timed out") from exc
        except httpx.TransportError as exc:
            raise HarnessClientError("harness run transport failure") from exc
