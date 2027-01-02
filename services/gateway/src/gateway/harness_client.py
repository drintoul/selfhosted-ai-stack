import httpx
from urllib.parse import quote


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


    async def post_json(self, path: str, payload: dict, *, correlation_id: str) -> httpx.Response:
        try:
            return await self._client.post(
                path,
                json=payload,
                headers={self.correlation_id_header: correlation_id},
            )
        except httpx.TimeoutException as exc:
            raise HarnessClientTimeout("harness operation timed out") from exc
        except httpx.TransportError as exc:
            raise HarnessClientError("harness operation transport failure") from exc

    async def _send_json(self, method: str, path: str, payload: dict | None, *, correlation_id: str) -> httpx.Response:
        try:
            kwargs = {"headers": {self.correlation_id_header: correlation_id}}
            if payload is not None:
                kwargs["json"] = payload
            return await self._client.request(method, path, **kwargs)
        except httpx.TimeoutException as exc:
            raise HarnessClientTimeout("harness operation timed out") from exc
        except httpx.TransportError as exc:
            raise HarnessClientError("harness operation transport failure") from exc

    async def delete_json(self, path: str, *, correlation_id: str) -> httpx.Response:
        return await self._send_json("DELETE", path, None, correlation_id=correlation_id)

    async def patch_json(self, path: str, payload: dict, *, correlation_id: str) -> httpx.Response:
        return await self._send_json("PATCH", path, payload, correlation_id=correlation_id)

    async def get_json(self, path: str, *, correlation_id: str) -> httpx.Response:
        try:
            return await self._client.get(path, headers={self.correlation_id_header: correlation_id})
        except httpx.TimeoutException as exc:
            raise HarnessClientTimeout("harness operation timed out") from exc
        except httpx.TransportError as exc:
            raise HarnessClientError("harness operation transport failure") from exc

    async def rag_status(self, *, correlation_id: str) -> httpx.Response:
        return await self.get_json("/v1/rag/status", correlation_id=correlation_id)

    async def checkpoint_audit(self, thread_id: str, *, correlation_id: str) -> httpx.Response:
        return await self.get_json(f"/v1/agent/checkpoints/{quote(thread_id, safe='')}", correlation_id=correlation_id)
