from urllib.parse import quote

import httpx


class GatewayClientError(Exception):
    pass


class GatewayClientTimeout(GatewayClientError):
    pass


class GatewayClient:
    def __init__(self, *, client: httpx.AsyncClient, correlation_id_header: str) -> None:
        self._client = client
        self.correlation_id_header = correlation_id_header

    async def aclose(self) -> None:
        await self._client.aclose()

    def _headers(self, correlation_id: str) -> dict[str, str]:
        return {self.correlation_id_header: correlation_id}

    async def send(self, method: str, path: str, payload: dict | None = None, *, correlation_id: str) -> httpx.Response:
        try:
            return await self._client.request(method, path, json=payload, headers={self.correlation_id_header: correlation_id})
        except httpx.TimeoutException as exc:
            raise GatewayClientTimeout("gateway operation timed out") from exc
        except httpx.TransportError as exc:
            raise GatewayClientError("gateway operation transport failure") from exc

    async def get(self, path: str, *, correlation_id: str) -> httpx.Response:
        try:
            return await self._client.get(path, headers=self._headers(correlation_id))
        except httpx.TimeoutException as exc:
            raise GatewayClientTimeout("gateway request timed out") from exc
        except httpx.TransportError as exc:
            raise GatewayClientError("gateway transport failure") from exc

    async def post(self, path: str, payload: dict, *, correlation_id: str) -> httpx.Response:
        try:
            return await self._client.post(path, json=payload, headers=self._headers(correlation_id))
        except httpx.TimeoutException as exc:
            raise GatewayClientTimeout("gateway request timed out") from exc
        except httpx.TransportError as exc:
            raise GatewayClientError("gateway transport failure") from exc

    async def checkpoint(self, thread_id: str, *, correlation_id: str) -> httpx.Response:
        return await self.get(f"/v1/agent/checkpoints/{quote(thread_id, safe='')}", correlation_id=correlation_id)
