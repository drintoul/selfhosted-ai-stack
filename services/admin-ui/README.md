# LAN admin UI

The admin UI is a thin LAN-only operations console and server-side backend-for-frontend (BFF) for `agent-gateway`. It is intentionally unauthenticated under the current home-lab deployment decision: network reachability is the authorization boundary.

Do not expose the admin port outside the trusted LAN. Anyone who can reach it can invoke gateway operations through the BFF.

## Architecture

```text
LAN browser
  -> agent-admin-ui-edge (published LAN TCP proxy)
  -> agent-admin-ui (unauthenticated FastAPI UI/BFF, ingress only)
  -> agent-gateway (server-side bearer credential injected here)
  -> agent-harness
```

`agent-admin-ui` attaches only to the internal `ingress` network and publishes no host port. Because internal Docker networks cannot provide host access, `agent-admin-ui-edge` is dual-homed on `ingress` and the non-internal `admin_edge` network. It publishes exactly one configured host port and forwards TCP only to the admin UI container.

The browser never receives `ADMIN_UI_GATEWAY_API_KEY` or `GATEWAY_API_KEY`. The key exists only in the server-side environment and upstream authorization header. Static HTML/JavaScript/CSS are local-only and use no CDN, external font, or external browser asset.

## Console screens

- **Run & Trace** — execute `/api/run`, display the bounded research plan, source-document provenance, synthesis, errors, ordered step trace, extraction metadata, thread/correlation IDs, and raw structured output.
- **RAG Explorer** — ingest exactly one of text or URL, search vectors with scores and provenance, and inspect collection status.
- **Readiness & Audit** — inspect gateway/RAG availability, bounded checkpoint metadata by thread ID, and recent audit events. Raw serialized checkpoint contents and raw prompts/document text are not exposed.

## BFF endpoints

Browser JavaScript uses only same-origin endpoints:

- `GET /healthz`
- `GET /api/status`
- `POST /api/run`
- `POST /api/rag/ingest`
- `POST /api/rag/query`
- `GET /api/rag/status`
- `GET /api/checkpoints/{thread_id}`
- `GET /api/audit/events`

The BFF validates strict request bodies, generates or propagates correlation IDs, bounds request size, applies an in-memory per-client-IP fixed-window rate limit, sanitizes upstream failures, and never forwards upstream response bodies on error.

Security response headers include a self-only Content Security Policy, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, and frame denial.

## RAG request contracts

### `POST /api/rag/ingest`

The admin BFF mirrors the gateway/harness `RagIngestRequest` source XOR contract exactly:

- provide `text` XOR `source_url`
- providing both fields returns `422`
- providing neither field returns `422`

Effective admin-BFF bounds:

| Field | Requirement |
| --- | --- |
| `text` | optional source; 1–200000 characters when present |
| `source_url` | optional source; 8–2048 characters when present |
| `thread_id` | optional safe identifier |
| `correlation_id` | optional safe identifier; generated when omitted |
| `metadata` | optional bounded object forwarded with ingestion provenance |

### `POST /api/rag/query`

Effective admin-BFF `RagQueryRequest` fields:

| Field | Requirement |
| --- | --- |
| `query` | required; 1–512 characters |
| `limit` | optional integer; default `5`; range `1–20` |
| `score_threshold` | optional float; range `0.0–1.0` |
| `correlation_id` | optional safe identifier; generated when omitted |

The admin BFF intentionally uses stricter query and limit bounds than the gateway/harness API. Unknown fields are rejected.

## Configuration

```bash
cp .env.example .env
chmod 600 .env
```

Copy the current gateway credential into `ADMIN_UI_GATEWAY_API_KEY` without printing it. When the gateway key rotates, rotate this copy at the same time and recreate the admin UI container.

Important settings:

- `ADMIN_UI_GATEWAY_BASE_URL` — normally `http://gateway:8000`
- `ADMIN_UI_GATEWAY_API_KEY` — server-side gateway credential, at least 32 characters
- `ADMIN_UI_PUBLISH_HOST` / `ADMIN_UI_PUBLISH_PORT` — edge-proxy LAN binding
- `ADMIN_UI_MAX_REQUEST_BYTES` — BFF request-size bound
- `ADMIN_UI_RATE_LIMIT_*` — local fixed-window limiter
- `ADMIN_UI_GATEWAY_*_TIMEOUT_MS` — explicit upstream timeouts

All Compose interpolation is required and has no fallback values. The runtime and edge containers are non-root, read-only, capability-dropped, `no-new-privileges`, and CPU/memory/PID bounded.

## Build, test, and run

```bash
./scripts/test.sh

docker compose up -d --build
docker compose ps
```

The test profile uses `network_mode: none`; proxy-contract tests use mocked gateway transport. They verify upstream paths, methods, payloads, correlation propagation, error sanitization, validation, security headers, rate/size limits, and absence of gateway secrets in browser assets.


## Audit event contract

`GET /api/audit/events` accepts optional `limit` (1–100, default 10), `event_type`, `thread_id`, and `correlation_id` query parameters. The BFF forwards them to the gateway audit endpoint and returns bounded event metadata. Audit rows are intended to contain operational counts/status/provenance only; sensitive metadata keys such as raw query text, prompts, document text, tokens, and credentials are omitted by the harness query layer.
