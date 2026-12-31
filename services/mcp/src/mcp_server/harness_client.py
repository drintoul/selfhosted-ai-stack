import httpx2


class HarnessClientError(Exception):
    """The harness upstream could not be reached or returned an unusable response."""


class HarnessClientTimeout(HarnessClientError):
    """The harness upstream timed out."""


class HarnessClient:
    def __init__(
        self,
        *,
        timeout: httpx2.Timeout,
        ready_timeout_ms: int,
        correlation_id_header: str,
        client: httpx2.AsyncClient,
    ) -> None:
        self.timeout = timeout
        self.ready_timeout_ms = ready_timeout_ms
        self.correlation_id_header = correlation_id_header
        self._client = client

    async def aclose(self) -> None:
        await self._client.aclose()

    async def health(self) -> httpx2.Response:
        try:
            return await self._client.get("/healthz", timeout=self.ready_timeout_ms / 1000)
        except httpx2.TimeoutException as exc:
            raise HarnessClientTimeout("harness health check timed out") from exc
        except httpx2.TransportError as exc:
            raise HarnessClientError("harness health check transport failure") from exc

    async def run_smoke(self, payload: dict[str, str], *, correlation_id: str) -> httpx2.Response:
        try:
            return await self._client.post(
                "/v1/agent/smoke",
                json=payload,
                headers={self.correlation_id_header: correlation_id},
            )
        except httpx2.TimeoutException as exc:
            raise HarnessClientTimeout("harness run timed out") from exc
        except httpx2.TransportError as exc:
            raise HarnessClientError("harness run transport failure") from exc


    async def post_json(self, path: str, payload: dict, *, correlation_id: str) -> httpx2.Response:
        try:
            return await self._client.post(
                path,
                json=payload,
                headers={self.correlation_id_header: correlation_id},
            )
        except httpx2.TimeoutException as exc:
            raise HarnessClientTimeout("harness operation timed out") from exc
        except httpx2.TransportError as exc:
            raise HarnessClientError("harness operation transport failure") from exc

    async def get_json(self, path: str, *, correlation_id: str) -> httpx2.Response:
        try:
            return await self._client.get(path, headers={self.correlation_id_header: correlation_id})
        except httpx2.TimeoutException as exc:
            raise HarnessClientTimeout("harness operation timed out") from exc
        except httpx2.TransportError as exc:
            raise HarnessClientError("harness operation transport failure") from exc
