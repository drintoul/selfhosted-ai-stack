"""Minimal HTTP reverse proxy publishing Langfuse on the LAN edge network.

Mirrors the admin-ui edge pattern but operates at HTTP layer rather than raw TCP
because Langfuse sends framing-protection headers (X-Frame-Options: SAMEORIGIN and
CSP frame-ancestors 'none') that block embedding in the admin console. The proxy:

  - strips X-Frame-Options (it cannot express cross-port-origin allowlists)
  - rewrites the CSP frame-ancestors directive to the configured admin console
    origin, leaving every other CSP directive untouched
  - forwards everything else byte-for-byte

Stdlib-only, threaded, LAN-bound. Bodies are buffered whole: Langfuse's largest
payloads are Next.js static bundles of a few MB, trivial on a LAN tool. WebSocket
upgrades are not supported; the production Langfuse UI uses plain HTTP
(tRPC/polling) and does not require them.
"""

import http.client
import logging
import os
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOP_BY_HOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailer", "transfer-encoding", "upgrade",
}
MAX_BODY_BYTES = 64 * 1024 * 1024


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


def rewrite_csp(value: str, frame_ancestor: str) -> str:
    """Replace the frame-ancestors directive, preserving all other directives."""
    replacement = f"frame-ancestors 'self' {frame_ancestor}"
    if re.search(r"frame-ancestors\s", value):
        return re.sub(r"frame-ancestors\s+[^;]*", replacement, value)
    return value.rstrip() + "; " + replacement


class EdgeHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "LangfuseEdge/0.2"

    def log_message(self, fmt, *args):  # silence per-request stderr noise
        logging.getLogger("edge.access").debug(fmt, *args)

    def _forward(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY_BYTES:
            self.send_error(413, "request body too large")
            return
        body = self.rfile.read(length) if length else None

        target_host = self.server.target_host
        target_port = self.server.target_port
        frame_ancestor = self.server.frame_ancestor

        forward_headers = {}
        for key, value in self.headers.items():
            if key.lower() in HOP_BY_HOP or key.lower() == "host":
                continue
            forward_headers[key] = value
        forward_headers["Host"] = f"{target_host}:{target_port}"
        forward_headers["X-Forwarded-Host"] = self.headers.get("Host", "")
        forward_headers["X-Forwarded-Proto"] = "http"

        try:
            connection = http.client.HTTPConnection(target_host, target_port, timeout=30)
            connection.request(self.command, self.path, body=body, headers=forward_headers)
            upstream = connection.getresponse()
            payload = upstream.read()
        except (OSError, http.client.HTTPException) as exc:
            self.send_error(502, f"upstream unavailable: {exc.__class__.__name__}")
            return

        self.send_response(upstream.status)
        for key, value in upstream.getheaders():
            lower = key.lower()
            if lower in HOP_BY_HOP or lower in {"content-length", "x-frame-options"}:
                continue
            if lower == "content-security-policy" and frame_ancestor:
                value = rewrite_csp(value, frame_ancestor)
            # send_header() cannot represent repeated keys; re-emit per occurrence
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)
        connection.close()

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = _forward


class EdgeServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, handler, *, target_host, target_port, frame_ancestor):
        super().__init__(address, handler)
        self.target_host = target_host
        self.target_port = target_port
        self.frame_ancestor = frame_ancestor


def main() -> None:
    logging.basicConfig(level=logging.INFO, format='{"level":"%(levelname)s","logger":"%(name)s","message":"%(message)s"}')
    host = required_text("EDGE_HOST")
    port = required_int("EDGE_CONTAINER_PORT", 1, 65535)
    target_host = required_text("EDGE_TARGET_HOST")
    target_port = required_int("EDGE_TARGET_PORT", 1, 65535)
    # optional: admin console origin allowed to embed the UI; empty disables rewriting
    frame_ancestor = os.environ.get("EDGE_FRAME_ANCESTOR", "").strip()

    server = EdgeServer(
        (host, port),
        EdgeHandler,
        target_host=target_host,
        target_port=target_port,
        frame_ancestor=frame_ancestor,
    )
    logging.getLogger(__name__).info("langfuse edge proxy listening", extra={"target": f"{target_host}:{target_port}"})
    threading.excepthook = lambda args: logging.getLogger(__name__).error("worker thread failed: %s", args.exc_type.__name__)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()


if __name__ == "__main__":
    main()
