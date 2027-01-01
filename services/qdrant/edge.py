"""Minimal TCP forwarder publishing the Qdrant dashboard/API on the LAN edge.

Mirrors the admin-ui edge pattern: the browser reaches this proxy on the published
host port; traffic is forwarded byte-for-byte to qdrant on the internal state
network. No HTTP-layer rewriting is needed because the dashboard is opened in its
own browser tab rather than embedded.
"""

import asyncio
import logging
import os


def required_int(name: str, minimum: int, maximum: int) -> int:
    raw = os.environ.get(name)
    if raw is None:
        raise RuntimeError(f"missing required environment variable {name}")
    try:
        value = int(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be an integer") from exc
    if not minimum <= value <= maximum:
        raise RuntimeError(f"{name} must be between {minimum} and {maximum}")
    return value


def required_text(name: str) -> str:
    value = os.environ.get(name, "")
    if not value or any(char.isspace() for char in value):
        raise RuntimeError(f"{name} must be a non-empty value without whitespace")
    return value


async def pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while True:
            chunk = await reader.read(65536)
            if not chunk:
                break
            writer.write(chunk)
            await writer.drain()
    except (ConnectionError, asyncio.TimeoutError, BrokenPipeError):
        pass
    finally:
        try:
            writer.close()
            await writer.wait_closed()
        except (ConnectionError, BrokenPipeError):
            pass


async def handle_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, target_host: str, target_port: int, idle_timeout: float) -> None:
    try:
        upstream_reader, upstream_writer = await asyncio.wait_for(asyncio.open_connection(target_host, target_port), timeout=idle_timeout)
        await asyncio.wait_for(
            asyncio.gather(pipe(reader, upstream_writer), pipe(upstream_reader, writer), return_exceptions=True),
            timeout=24 * 60 * 60,
        )
    except (ConnectionError, asyncio.TimeoutError, OSError):
        writer.close()
        try:
            await writer.wait_closed()
        except ConnectionError:
            pass


async def run() -> None:
    host = required_text("EDGE_HOST")
    port = required_int("EDGE_CONTAINER_PORT", 1, 65535)
    target_host = required_text("EDGE_TARGET_HOST")
    target_port = required_int("EDGE_TARGET_PORT", 1, 65535)
    max_connections = required_int("EDGE_MAX_CONNECTIONS", 1, 10000)
    idle_timeout = required_int("EDGE_IDLE_TIMEOUT_MS", 1000, 300000) / 1000
    semaphore = asyncio.Semaphore(max_connections)

    async def limited(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        async with semaphore:
            await handle_client(reader, writer, target_host, target_port, idle_timeout)

    server = await asyncio.start_server(limited, host, port, backlog=max_connections)
    logging.getLogger(__name__).info("qdrant edge proxy listening")
    async with server:
        await server.serve_forever()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format='{"level":"%(levelname)s","logger":"%(name)s","message":"%(message)s"}')
    asyncio.run(run())


if __name__ == "__main__":
    main()
