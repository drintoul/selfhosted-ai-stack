# Self-hosted AI agent stack

This repository is an early, security-first implementation of a self-hosted AI agent stack. It currently provides segmented Docker networks, an ingress-only FastAPI API gateway, an ingress-only MCP Streamable HTTP adapter, a thin Python 3.12 agent harness using FastAPI, LangChain, and LangGraph, independent Ollama inference, independent internal SearXNG metasearch, internal Firecrawl extraction, internal Playwright rendering, live harness adapters for inference/search/scrape/browser rendering, PostgreSQL checkpointing, Qdrant vector storage, and a checkpointed comparative research smoke graph that plans bounded subqueries, searches them in parallel, extracts multiple egress-validated sources with rendering fallback, and synthesizes citation-aware answers.

It is not yet a complete agent product. production MCP tool coverage, browser sessions/actions, service-to-service authorization, UI authentication/TLS hardening, and production-grade egress controls remain roadmap work.


## Implementation status and roadmap

| Area | Status | Implemented / remaining |
| --- | --- | --- |
| Docker network segmentation | Implemented | External `ingress`, `inference`, `web_egress`, and `state` networks with bootstrap and audit scripts. Remaining: service-level authorization and stronger egress enforcement. |
| Agent harness foundation | Implemented | FastAPI application, strict configuration, correlation IDs, execution budgets, default-deny tool policy, typed adapter contracts, minimal LangGraph invocation, a bounded planner/multi-source research smoke graph, and network-disabled tests. Remaining: production tool-using agent workflows beyond the deterministic research graph. |
| Local inference | Implemented | Independently deployed Ollama service, internal-only network attachment, local model bind mount, controlled model-pull workflow, and live harness inference adapter. The smoke graph uses the configured router role for bounded query planning and the synthesizer role for grounded answers. Remaining: production planner/model routing workflows. |
| Metasearch | Implemented | Independently deployed internal SearXNG service, JSON API configuration, no host port publication, and live harness search adapter with retries, timeouts, correlation headers, typed results, and result-url filtering. Remaining: expose search as an authorized graph tool. |
| Web scraping / Firecrawl | Implemented | Firecrawl Local extraction service and live scraper adapter with bearer authentication, retries, typed output, crawl polling, and result-url filtering. The smoke graph invokes bounded parallel extraction for up to three selected sources. Remaining: production graph tool authorization and full Firecrawl server features. |
| Browser automation / Playwright | Partially implemented | Internal Playwright rendering service and live browser render adapter exist. The smoke graph uses rendering as an explicit per-source extraction fallback. Remaining: production graph escalation policy, browser sessions, and controlled click/type actions. |
| Gateway | Partially implemented | Ingress-only bearer-authenticated FastAPI gateway fronts deterministic comparative smoke execution, asynchronous run submission/status, RAG ingestion/query/delete/status, checkpoint metadata, and audit-event query routes, with two-tier read/write rate limiting so UI polling cannot starve submissions. It publishes no host port and attaches only to `ingress`. Remaining: production agent routes and stronger distributed rate limiting. |
| UI | Partially implemented | The LAN-only admin console provides Run & Trace with asynchronous submission, live polling, a workflow graph, answer-first verdict cards, and Langfuse trace deep links; RAG Explorer; readiness, checkpoint metadata, and audit-event views through a server-side gateway BFF; plus top-level links to the Langfuse and Qdrant operational UIs. It is intentionally unauthenticated under the current trusted-LAN deployment decision. Remaining: optional authentication, TLS termination, richer operational controls, and production hardening beyond LAN use. |
| MCP integration | Partially implemented | Ingress-only bearer-authenticated MCP Streamable HTTP server exposes the `run_agent_smoke`, `run_agent_submit`, `run_agent_status`, `rag_ingest`, and `rag_search` tools (the submit/status pair drives long-running asynchronous research runs programmatically). It publishes no host port, attaches only to `ingress`, and invokes harness endpoints directly. Remaining: production tool coverage, stronger distributed rate limiting, and broader client-compatibility validation. |
| Persistent state | Partially implemented | PostgreSQL durable LangGraph checkpoints, audit-event records, and Qdrant vector storage run on the isolated `state` network. The harness wires a PostgreSQL checkpointer, writes bounded audit events for smoke/RAG operations, and exposes bounded audit queries through the gateway and admin UI. Redis is intentionally omitted because there is no current queue/cache/coordination consumer. Remaining: backup/restore, retention, memory lifecycle, and least-privilege database roles. |
| Zero-trust controls | Partially implemented | Containers are hardened, networks segmented, configuration is strict, tool use is default-deny, IP-literal SSRF policy exists, and smoke/RAG target hostnames are DNS-resolved and rejected when any resolved address is non-public. Remaining: authenticated service-to-service access, route allowlists, connection pinning to validated addresses, controlled outbound proxying, and egress filtering. |
| Observability and operations | Partially implemented | Health/readiness endpoints, correlation IDs, pinned dependencies, and repeatable tests exist. Distributed tracing is implemented: a fire-and-forget harness emitter ships one trace per run (keyed by correlation id) with generation observations for every model call to the self-hosted Langfuse v4 stack in `services/langfuse/`, deep-linked from the admin console. Remaining: centralized logs, metrics, alerting, backup/restore, upgrade automation, release/versioning policy, and migrating the emitter from the legacy ingestion API to native OTLP. |

## Layout

```text
networks/              External Docker network bootstrap and audit scripts
services/gateway/      Ingress-only REST API gateway in front of the harness
services/mcp/          Ingress-only MCP Streamable HTTP adapter in front of the harness
services/harness/      Independently built and upgraded agent harness
services/ollama/       Independent Ollama inference service and local model data
services/searxng/      Independent internal SearXNG metasearch service
services/firecrawl/    Locally built internal Firecrawl Local extraction service
services/playwright/   Internal Playwright page-rendering service
services/postgres/     Internal PostgreSQL checkpoint/state database
services/qdrant/       Internal non-root Qdrant vector database
services/admin-ui/     LAN admin console and server-side gateway BFF
services/langfuse/     Optional self-hosted Langfuse v4 observability stack
```

## Architecture

The gateway and MCP server are parallel ingress protocol adapters, and the harness is the controlled, multi-homed pivot between isolated Docker network trust zones. The admin UI is a third ingress-side service: the UI container itself stays on `ingress`, while a small dedicated TCP edge proxy provides the only LAN host-port publication. The gateway, MCP server, harness, and admin-ui backend containers publish no host ports.

```mermaid
%%{init: {"themeVariables": {"fontSize": "16px"}}}%%
flowchart TB
    client([REST operator / client])
    mcp_client([MCP client])
    lan_client([LAN browser])
    gateway["agent-gateway<br/>REST · bearer auth · rate limit"]
    mcp["agent-mcp<br/>MCP · bearer auth · rate limit"]
    admin["agent-admin-ui<br/>unauthenticated LAN UI · server-side BFF"]
    edge["agent-admin-ui-edge<br/>TCP reverse proxy · one LAN port"]
    harness["agent-harness<br/>FastAPI · LangGraph · policy"]
    ollama["Ollama"]
    searxng["SearXNG"]
    firecrawl["Firecrawl Local"]
    playwright["Playwright renderer"]
    tools["Future browser tools"]
    postgres["PostgreSQL<br/>checkpoints"]
    qdrant["Qdrant<br/>vectors"]
    internet([Internet])

    client --> gateway
    mcp_client --> mcp
    lan_client -->|admin_edge host port 18082| edge
    edge -->|ingress · internal| admin
    admin -->|ingress · internal| gateway
    gateway -->|ingress · internal| harness
    mcp -->|ingress · internal| harness
    harness -->|inference · internal| ollama
    harness -->|web_egress · internal alias| searxng
    harness -->|web_egress · internal alias| firecrawl
    harness -->|web_egress · internal alias| playwright
    harness -.->|web_egress · future| tools
    harness -->|state · internal| postgres
    harness -->|state · internal| qdrant
    searxng --> internet
    firecrawl --> internet
    playwright --> internet

    classDef active fill:#bbf7d0,stroke:#047857,color:#111827;
    classDef planned fill:#f3f4f6,stroke:#6b7280,color:#111827,stroke-dasharray:5 5;
    class harness,gateway,mcp,admin,edge,ollama,searxng,firecrawl,playwright active;
    class postgres,qdrant active;
    class tools planned;
```

### Docker network trust zones

The service/dataflow diagram above shows what each service does. This membership diagram shows the actual Docker network boundary: internal networks have no public egress, while `web_egress` is the controlled outbound Internet access zone. `admin_edge` is also non-internal because Docker host-port publication requires it, but it contains only the admin edge proxy and is not a general workload egress zone.

```mermaid
%%{init: {"themeVariables": {"fontSize": "16px"}}}%%
flowchart TB
    harness["agent-harness<br/>multi-homed pivot<br/>no published host port"]

    ingress_net(["ingress<br/>internal bridge"])
    inference_net(["inference<br/>internal bridge"])
    egress_net(["web_egress<br/>bridge with public egress"])
    state_net(["state<br/>internal bridge"])
    admin_edge_net(["admin_edge<br/>LAN exposure bridge"])

    gateway["agent-gateway<br/>REST · bearer auth"]
    mcp["agent-mcp<br/>MCP · bearer auth"]
    admin["agent-admin-ui<br/>LAN admin UI · no host port"]
    edge["agent-admin-ui-edge<br/>TCP edge proxy · LAN port"]
    ollama["Ollama"]
    searxng["SearXNG"]
    firecrawl["Firecrawl Local"]
    playwright["Playwright renderer"]
    postgres["PostgreSQL"]
    qdrant["Qdrant"]
    internet([Public Internet])

    harness --- ingress_net
    harness --- inference_net
    harness --- egress_net
    harness --- state_net

    gateway --- ingress_net
    mcp --- ingress_net
    admin --- ingress_net
    edge --- ingress_net
    edge --- admin_edge_net
    ollama --- inference_net
    searxng --- egress_net
    firecrawl --- egress_net
    playwright --- egress_net
    postgres --- state_net
    qdrant --- state_net

    egress_net -->|NAT / public egress| internet

    classDef pivot fill:#bfdbfe,stroke:#1d4ed8,color:#111827;
    classDef internal fill:#e0e7ff,stroke:#4338ca,color:#111827;
    classDef egress fill:#fef3c7,stroke:#b45309,color:#111827;
    classDef active fill:#bbf7d0,stroke:#047857,color:#111827;
    classDef planned fill:#f3f4f6,stroke:#6b7280,color:#111827,stroke-dasharray:5 5;

    class harness pivot;
    class ingress_net,inference_net,state_net internal;
    class egress_net egress;
    class ollama,searxng,firecrawl,playwright active;
    class postgres,qdrant,gateway,mcp,admin,edge active;
```

### Network matrix

| Network | Docker mode | Current members | Public egress | Purpose |
| --- | --- | --- | --- | --- |
| `ingress` | internal bridge | gateway, MCP server, admin UI, admin UI edge proxy, harness | No | Protocol-adapter-to-harness and admin-BFF traffic only |
| `inference` | internal bridge | harness, Ollama | No | Harness-to-Ollama traffic only |
| `web_egress` | bridge | harness, SearXNG, Firecrawl, Playwright | Yes | Internal search, extraction, rendering, and future browser-tool traffic |
| `state` | internal bridge | harness, PostgreSQL, Qdrant | No | Checkpoint, audit, and vector-storage traffic only |
| `admin_edge` | bridge | admin UI edge proxy only | Yes, inherent to non-internal bridge | LAN host-port publication for the admin console only; not a general workload egress network |

Neither the gateway, the MCP server, the harness, nor the admin-ui backend container publishes a host port. External REST/MCP access should enter through a reverse proxy attached to `ingress` and route only to the gateway or MCP server; never publish the harness directly. The LAN admin console is the intentional exception to browser reachability: `agent-admin-ui-edge` is a narrow TCP proxy attached to both `ingress` and `admin_edge`, publishes only the configured admin UI port, and forwards only to `agent-admin-ui`.

## Bootstrap networks

```bash
cp networks/.env.example networks/.env
./networks/bootstrap.sh
./networks/verify.sh
```

The bootstrap creates missing networks only. It refuses to mutate an existing network with an incompatible driver or internal/external mode.

## Ollama

```bash
cd services/ollama
cp .env.example .env
chmod 600 .env
mkdir -p data
docker compose up -d
docker compose ps
```

Ollama attaches only to `inference` and does not publish a host port. Model weights persist in the local bind mount at `services/ollama/data/.ollama/models`, which is excluded by `.gitignore`.

Because `inference` is internal, running `docker compose exec ollama ollama pull ...` against the runtime service is expected to fail with registry DNS/connectivity errors. Do not attach the runtime service to `web_egress` to work around this. Use a temporary, egress-capable puller container instead:

```bash
cd services/ollama
set -a
. ./.env
set +a

# Avoid concurrent writes to the model store during the maintenance window.
docker compose stop ollama

host_data_path=$(realpath "${OLLAMA_DATA_PATH}")

docker run -d \
  --name ollama-model-puller \
  --network web_egress \
  --user "${OLLAMA_RUN_USER}" \
  --cap-drop ALL \
  --security-opt no-new-privileges:true \
  --cpus "${OLLAMA_CPUS}" \
  --memory "${OLLAMA_MEMORY}" \
  --pids-limit "${OLLAMA_PIDS_LIMIT}" \
  -e "HOME=${OLLAMA_CONTAINER_HOME}" \
  -v "${host_data_path}:${OLLAMA_CONTAINER_HOME}" \
  "${OLLAMA_IMAGE}"

# Wait until the temporary server is accepting local commands.
until docker exec ollama-model-puller ollama list >/dev/null 2>&1; do
  sleep 1
done

# Replace these examples with exact registry model names and tags.
for model in \
  qwen3:30b-a3b-instruct-2507-q4_K_M \
  nomic-embed-text:v1.5
do
  docker exec ollama-model-puller ollama pull "$model"
done

# Always remove the temporary egress-capable server, then restart the
# internal runtime service.
docker stop ollama-model-puller
docker rm ollama-model-puller
docker compose start ollama

docker exec agent-ollama ollama list
```

The puller never publishes a host port and is attached only to `web_egress`; the long-running Ollama service remains attached only to `inference`. If pulling reaches the registry but reports a missing manifest, verify that the model name and tag exist in the Ollama registry. See `services/ollama/README.md` for additional operational details.


## SearXNG

```bash
cd services/searxng
cp .env.example .env
chmod 600 .env
# Replace SEARXNG_SECRET with the output of: openssl rand -hex 32
docker compose up -d
docker compose ps
```

SearXNG attaches only to `web_egress` and does not publish a host port. The harness reaches it through the internal Docker network alias `searxng` using `SEARXNG_BASE_URL`; no hardcoded endpoint or fallback exists in Compose or application configuration.

`settings.yml` is mounted read-only and enables JSON responses. The instance limiter is disabled because the service has no public ingress and is intended only for trusted internal service traffic. `server.secret_key` is supplied through the `SEARXNG_SECRET` environment variable rather than being committed to YAML.

The harness search adapter is implemented as a live HTTP client but is not yet invoked by the minimal LangGraph path. It uses explicit connect/read/write/pool timeouts, bounded retries, safe correlation headers, typed contracts, and SSRF filtering of result URLs. Readiness reports the adapter as configured but intentionally does not probe live search.

`settings.yml` enables a diversified engine set because keyless scraping engines suspend independently under CAPTCHA/rate-limit pressure: `bing`, `brave`, and `qwant` are enabled alongside defaults, `wikipedia` is active as a bonus source (it requires a contact URL), and the keyed `braveapi` engine provides the reliable backbone. The Brave Search API key is never committed: `settings.yml` carries a `__BRAVE_API_KEY__` placeholder, the Compose entrypoint renders a container-local copy at `/tmp/settings.rendered.yml` substituting `SEARXNG_BRAVE_API_KEY` from the private `.env`, and the process reads that rendered copy via `SEARXNG_SETTINGS_PATH` (the repository YAML itself stays mounted read-only). `SEARXNG_CONTACT_URL` in `.env` identifies the instance to upstream services. `ecosia` cannot be used at all (its engine module was removed upstream), and `mojeek`/`startpage` ship upstream-inactivated because they require proof-of-work CAPTCHAs; `swisscows` is enabled but uses shortcut `swc` because upstream's documented `sc` collides with soundcloud and is fatal at startup. Note two upstream quirks encoded in the YAML: engines inheriting upstream defaults need explicit `disabled: false`/`inactive: false` overrides to activate, and the swisscows module ships `results_per_page` 50 while validating a maximum of 20.

Upstream search engines can independently return CAPTCHA or rate-limit responses. A healthy SearXNG process therefore does not guarantee that every upstream engine or query succeeds.


## Firecrawl and Playwright

```bash
cd services/firecrawl
cp .env.example .env
chmod 600 .env
# Replace FIRECRAWL_LOCAL_TOKEN, then copy the same value to FIRECRAWL_TOKEN in ../harness/.env
docker compose build
docker compose up -d

cd ../playwright
cp .env.example .env
chmod 600 .env
docker compose up -d
```

Firecrawl Local provides extraction, crawl, and map operations without Redis, PostgreSQL, RabbitMQ, or Firecrawl Cloud fallback. It has no Chromium or Node.js runtime in this deployment: extraction is intentionally static-only, and JavaScript-heavy pages produce a warning that the harness can use for Playwright render escalation. The service requires a bearer token, uses Host-header allowlisting, and publishes no host port. Crawl jobs are in-memory and do not survive restart.

The Playwright service renders individual pages for JavaScript escalation. It publishes no host port, blocks media where supported, bypasses the upstream `pnpm start` shim so Corepack does not download a package manager at container startup, and uses upstream DNS/redirect/subresource SSRF protections. It is render-only; browser sessions and click/type interactions remain roadmap work.

The harness implements live Firecrawl scrape/crawl and Playwright render adapters with strict configuration, timeouts, bounded retries, correlation headers, typed contracts, and URL validation. They are invoked by the deterministic smoke graph, but not by the minimal `/v1/agent/invoke` LangGraph path.

## PostgreSQL and Qdrant state services

```bash
cd services/postgres
cp .env.example .env
chmod 600 .env
# Replace POSTGRES_PASSWORD with a long random value, then copy the same
# database/user/password values to ../harness/.env
docker compose up -d

cd ../qdrant
cp .env.example .env
chmod 600 .env
# Replace QDRANT_API_KEY with a long random value, then copy the same
# value to QDRANT_API_KEY in ../harness/.env
docker compose up -d --build
```

PostgreSQL stores durable LangGraph checkpoints and bounded operational audit-event records. Qdrant stores embedding vectors for retrieval/RAG. Both attach only to the internal `state` network, publish no host ports, use named persistent volumes, drop all capabilities, run with `no-new-privileges`, and have explicit resource and healthcheck limits.

PostgreSQL runs as the image's `postgres` user. Qdrant uses a small locally built derivative of the pinned upstream image so it can run as a dedicated non-root `qdrant` user with a read-only root filesystem. Qdrant API-key authentication is enabled, telemetry and CORS are disabled, and the harness uses the REST API.

Redis is intentionally not deployed in this phase. LangGraph checkpointing uses PostgreSQL directly, Qdrant provides its own durable storage, and no service currently requires a shared cache, queue, lock, or transient coordination primitive.

Checkpoint data can contain user prompts, selected URLs, extracted web content, synthesis output, errors, and step traces. Treat the PostgreSQL volume as sensitive data. Qdrant payloads can likewise contain embedded source text and caller metadata.


## Gateway

```bash
cd services/gateway
cp .env.example .env
chmod 600 .env
# Replace GATEWAY_API_KEY with a long random value
docker compose up -d --build
docker compose ps

# Network-disabled unit tests
./scripts/test.sh
```

The gateway attaches only to the external `ingress` network, which is an internal Docker bridge and publishes no host port. Nginx or `cloudflared` should join `ingress` and route to `http://gateway:8000` (or the configured container port). Backend networks remain unreachable from the gateway: it has no `inference`, `web_egress`, or `state` membership.

Gateway endpoints:

- `GET /healthz` — unauthenticated process health
- `GET /readyz` — unauthenticated readiness that checks harness health
- `POST /v1/run` — bearer-authenticated deterministic comparative smoke execution (synchronous, bounded policy budget)
- `POST /v1/runs` — bearer-authenticated asynchronous run submission; returns immediately with a `run_id`
- `GET /v1/runs/{run_id}` — bearer-authenticated run status poll with live step trace and final embedded result
- `POST /v1/rag/ingest` — bearer-authenticated deterministic text/URL ingestion
- `POST /v1/rag/query` — bearer-authenticated vector retrieval
- `POST /v1/rag/delete` — bearer-authenticated selector-scoped vector deletion
- `GET /v1/rag/status` — bearer-authenticated collection status
- `GET /v1/agent/checkpoints/{thread_id}` — bearer-authenticated checkpoint metadata audit
- `GET /v1/audit/events` — bearer-authenticated bounded audit-event query with optional `event_type`, `thread_id`, and `correlation_id` filters

The authenticated API requires `Authorization: Bearer <GATEWAY_API_KEY>`, validates strict JSON schemas, enforces a configured request-size bound and two-tier per-token in-memory rate limiting (inexpensive read endpoints such as run-status polls use the generous `GATEWAY_READ_RATE_LIMIT_REQUESTS` bucket while expensive write endpoints keep the strict bucket, so UI polling cannot starve submissions), generates an omitted `correlation_id`, propagates the correlation ID to the harness in both header and payload, and returns validated structured responses. If `thread_id` is omitted for `/v1/run` or RAG ingestion, the harness generates a UUID. RAG ingestion is deterministic: normalized source text is chunked deterministically, each chunk has a SHA-256-derived identity, repeated unchanged ingestion is deduplicated, and changed content for the same `source_url` overwrites stale chunks for that URL in place. Qdrant payloads carry `source_url`, `content_hash`, `thread_id`, `correlation_id`, `ingested_at`, chunk position, source type, and extraction adapter provenance.

Example through a reverse-proxy container attached to `ingress`:

```bash
docker exec <proxy-container> curl -fsS \
  -H "Authorization: Bearer <redacted>" \
  -H "Content-Type: application/json" \
  -d '{"query":"distributed search engine"}' \
  http://gateway:8000/v1/run
```

The gateway logs structured JSON containing correlation ID, route, method, status, and latency. It must not log bearer tokens, authorization headers, or full request bodies. See `services/gateway/README.md` for detailed configuration and threat-boundary notes.


## MCP server

```bash
cd services/mcp
cp .env.example .env
chmod 600 .env
# Replace MCP_API_KEY with a long random value independent of GATEWAY_API_KEY
docker compose up -d --build
docker compose ps

# Network-disabled unit tests
./scripts/test.sh
```

The MCP server attaches only to the external `ingress` network and publishes no host port. It is a parallel ingress adapter rather than a gateway plugin: MCP clients use `agent-mcp`, REST clients use `agent-gateway`, and both call the harness over `ingress`. Nginx or `cloudflared` should route MCP traffic to `http://mcp:8000/mcp` (or the configured container port) and must forward an exact configured Host value. Backend networks remain unreachable from the MCP server: it has no `inference`, `web_egress`, or `state` membership.

MCP endpoints:

- `GET /healthz` — unauthenticated process health
- `GET /readyz` — unauthenticated readiness that checks harness health
- `/mcp` — bearer-authenticated MCP Streamable HTTP endpoint using JSON responses with stateful session management

The server exposes five tools: `run_agent_smoke`, `run_agent_submit`, `run_agent_status`, `rag_ingest`, and `rag_search`. They invoke dedicated harness endpoints directly. Each validates a strict closed input schema, rejects unknown arguments, generates an omitted `correlation_id`, propagates it in both header and payload, and returns structured output. If `thread_id` is omitted, the harness generates one. `rag_ingest` accepts exactly one of `text` or `source_url`; `rag_search` accepts a query, optional limit, optional score threshold, and optional correlation ID. Destructive RAG deletion is intentionally not exposed as an MCP tool.

`MCP_API_KEY` is independent of `GATEWAY_API_KEY`; do not reuse credentials across protocol adapters. The MCP server performs its own constant-time bearer verification, exact Host/Origin validation, request-size bound, and fixed-window in-memory per-token rate limiting because it does not pass through the gateway. Logs are structured JSON containing correlation and latency metadata and must not include bearer tokens, authorization headers, query text, or full request bodies. See `services/mcp/README.md` for detailed configuration and threat-boundary notes.


## LAN admin UI

The run detail view also surfaces an observability line: when Langfuse is configured, each finished run links directly to its trace in the Langfuse UI (trace id = correlation id), and `/api/observability/langfuse` reports stack reachability and version.

```bash
cd services/admin-ui
cp .env.example .env
chmod 600 .env
# Copy the current gateway key into ADMIN_UI_GATEWAY_API_KEY without printing it
docker compose up -d --build
docker compose ps

# Network-disabled unit tests
./scripts/test.sh
```

The admin UI is intentionally unauthenticated because this deployment is LAN-only. This means every host that can reach the published admin port can invoke the gateway through the server-side BFF. Do not expose the port outside the trusted LAN; bind or firewall it appropriately if the LAN is not fully trusted.

`agent-admin-ui` attaches only to `ingress` and publishes no host port. Because `ingress` is an internal Docker network, `agent-admin-ui-edge` provides the LAN publication boundary: it is a small non-root TCP proxy attached to `ingress` and the non-internal `admin_edge` network, publishes only the configured host port, and forwards only to `agent-admin-ui`. The browser never receives `GATEWAY_API_KEY`/`ADMIN_UI_GATEWAY_API_KEY`; the FastAPI BFF injects it server-side on upstream gateway requests.

The console provides:

- Run & Trace — asynchronous run submission with live polling (the workflow graph lights up node-by-node while the run executes, with repeat badges when the research loop fires), an answer-first result card that separates run success from answer quality (verdict chip: Answered / Partial answer / Cannot determine / failed, with the answer rendered as prose above collapsed technical sections), research plan, per-iteration evidence evaluations, source documents, knowledge base hits, errors, ordered step trace, and extraction metadata
- RAG Explorer — text/URL ingestion, vector search with scores and provenance, collection status
- Readiness & Audit — gateway/RAG readiness, checkpoint metadata lookup by thread ID, and recent bounded audit events

![LAN admin UI Run & Trace console](assets/admin-ui-console.png)

The BFF endpoints are same-origin `/api/*` routes. They enforce request-size and in-memory IP-based rate limits, strict input validation, security headers including CSP/frame denial/no-referrer/nosniff, honest upstream error propagation (client-actionable 4xx responses such as rate-limit 429s pass through with their real status and `Retry-After` instead of collapsing to misleading 502s, while upstream 5xx/transport failures remain sanitized), and correlation propagation. Static assets are local-only and use no CDN or external browser resources. The checkpoint audit intentionally returns counts, namespaces, channels, and latest checkpoint metadata rather than serialized checkpoint contents.


## Harness

### Current LangGraph flow

The compiled invocation graph is intentionally minimal at this stage. It enforces the execution budget and requested-tool policy, then returns a deterministic response without invoking any external adapter. Invocations are checkpointed in PostgreSQL using a strict thread ID. Ollama, SearXNG, Firecrawl, and Playwright adapters are configured at the application boundary and are exercised by the separate smoke graph below, but they are not yet nodes in this invocation graph or authorized production graph tools.

```mermaid
%%{init: {"themeVariables": {"fontSize": "16px"}}}%%
flowchart TB
    invoke([POST /v1/agent/invoke])
    input_policy["input_policy<br/>consume one budget step<br/>enforce requested-tool policy"]
    finalize["finalize<br/>consume one budget step<br/>return deterministic response"]
    finish([END])

    invoke --> input_policy
    input_policy --> finalize
    finalize -->|no adapter invocation in the current graph| finish

    classDef policy fill:#fef3c7,stroke:#b45309,color:#111827;
    classDef terminal fill:#bbf7d0,stroke:#047857,color:#111827;
    class input_policy,finalize policy;
    class invoke,finish terminal;
```

```bash
cd services/harness
cp .env.example .env
docker compose build
docker compose up -d
docker compose ps

# Unit tests
./scripts/test.sh
```

The test script is equivalent to:

```bash
docker compose --profile test build harness-test
docker compose --profile test run --rm harness-test
```

`docker-compose.yml` uses required `${VAR:?}` interpolation and has no fallback configuration values. Keep `.env` private (`chmod 600 .env`); it is intentionally ignored by Git.

The test runner builds a separate test image and executes pytest with container networking disabled. No host Python installation, virtual environment, or package installation is required.

### Deterministic comparative research smoke graph

The harness also contains an operator-triggered smoke graph that verifies the live adapter chain end to end. It is deliberately separate from the minimal `/v1/agent/invoke` path. Smoke execution is checkpointed in PostgreSQL; nested state is stored as JSON-compatible primitives so strict checkpoint deserialization does not reconstruct arbitrary project classes.

The graph is a bounded iterative research loop with evidence-driven self-correction. It is not a general autonomous agent: it cannot execute multi-step dependent task plans, take actions, or iterate beyond its loop budget — but it does re-search with reformulated queries when evidence is poor or absent:

1. `plan_node` asks the configured router model to rewrite the user question as at most three concise web-search queries. Comparative questions are intended to become entity/option-focused subqueries. Planner output is parsed as JSON when possible, accepts only bounded strings, deduplicates case-insensitively, and falls back deterministically to the original query when the adapter fails or output is malformed.
2. `retrieve_node` queries the indexed `default_collection` knowledge base with the original user question using the configured `SMOKE_RAG_LIMIT` and `SMOKE_RAG_SCORE_THRESHOLD`. Retrieved chunks are carried in state with point IDs, similarity scores, and provenance metadata. Retrieval failure is always recoverable: the web path continues and the error is recorded.
3. `search_node` executes the bounded queries in parallel through SearXNG. Each query requests at most eight results, all result URLs are syntax/IP-literal egress validated, duplicates are removed, and at most three sources are selected. Selection first covers distinct subqueries and then fills remaining slots with relevance-ranked results while preferring distinct hostnames where possible. Relevance uses lexical evidence in the title, snippet, URL, and host, with a bounded direct operator-domain preference for entity lookups and a penalty for low-quality social/login-walled sources. Search execution accumulates every query it runs in state so loop iterations never re-issue a tried query, and source selection excludes URLs already extracted or already failed in earlier iterations. When search yields no usable sources, the run continues to evidence evaluation rather than terminating.
4. `extract_node` extracts selected sources in parallel. Each source is DNS-resolution egress validated immediately before use. Firecrawl scrape is tried first with main-content extraction enabled; Playwright rendering is the explicit fallback for JavaScript-required, empty, error-status, or scrape-failed pages. Raw source text is retained up to 60,000 characters, then deterministic non-overlapping windows are selected against visible markdown text rather than link targets. Low-text-density navigation/boilerplate windows are excluded. Extraction failures for one source are recoverable while at least one other source succeeds. Evidence accumulates across loop iterations: extracted content and source documents append with stable `Source N` numbering up to the merged evidence cap, and failed URLs are tracked so they are never re-selected.
5. `evaluate_node` is the quality-driven control loop. The router model first identifies the question's core named entities (organizations, brands, places, products) and reports per-entity coverage, then judges whether the accumulated evidence explicitly covers the entities, dimensions, and quantities the question requires. Two deterministic guards override rubber-stamped sufficiency verdicts: a verdict of sufficient is downgraded to a loop when the evaluator's own coverage map marks an entity missing (with entity-targeted fallback follow-up queries synthesized even if the model supplied none), and a first-pass sufficient verdict is downgraded when total evidence items (extracted sources plus knowledge base hits) fall below a floor of three — the per-iteration extraction cap — so degraded first-pass extraction can never be declared sufficient (the floor is first-pass-only and costs at most one extra iteration). When evidence is sufficient, the run proceeds to synthesis. When it is thin, irrelevant, or missing — including the zero-search-results case — the evaluator emits up to three reformulated follow-up queries (phrased differently from every tried query) and the graph loops back to `search_node`. Looping is strictly bounded: it requires novel queries, enough remaining step/wall-clock budget for a full iteration, and at most `SMOKE_MAX_LOOPS` iterations (default 2, per-run overridable). Evaluation parse/adapter failures degrade gracefully to synthesis with the evidence at hand, and budget exhaustion always terminates at synthesis or error rather than cycling. Every judgment is recorded in the run's `evaluations` output with its missing-coverage phrase, follow-up queries, and exit outcome.
6. `synthesize_node` passes the explicitly delimited evidence to the configured synthesizer role as untrusted data: knowledge base chunks first (prefixed with point ID, similarity score, and provenance), then web source excerpts. It instructs the model not to invent facts, to scan for quantities and countable-list evidence before answering, to structure comparisons as evidence followed by an answer, to restate concrete quantities with citations in the answer rather than compressing numeric comparisons into bare rankings, not to infer a winner from missing evidence, and to cite factual claims as `[Source N]` for web evidence or `[KB N]` for local knowledge base chunks. For questions about local or indexed documents or this stack's own architecture, knowledge base evidence is authoritative; the model must flag explicitly which parts of the answer are not covered by local documents and must never fabricate knowledge base contents or provenance. Runs terminate with an error only when neither web nor local retrieval produced any usable evidence.

The inference adapter pins Ollama models in memory with the configured `INFERENCE_KEEP_ALIVE` duration (default `24h` in the example environment) so repeated runs do not cold-load models after the Ollama default five-minute expiry. At harness startup a bounded background warmup preloads the distinct router/synthesizer chat models and the embeddings model; warmup failures are logged and retried without blocking startup. Chat and embedding `load_duration` values reported by Ollama are surfaced in node `step_trace` details (`model_load=`/`embed_load=`) so one-time cold loads are distinguishable from generation latency. The configured models must fit in VRAM simultaneously when pinned; a larger model set can cause unload/reload ping-ponging that is worse than cold starts.

Bounds are deliberate: at most three research queries per iteration, three selected sources per iteration, fifteen merged search-result records per iteration, eight knowledge base hits, fifteen accumulated source documents across iterations, 60,000 raw characters per source before relevant-window selection, at most 12,000 retained characters per source, 18,000 merged source characters, and 6,000 merged knowledge base prompt characters. Extraction parallelism does not create additional graph steps; the existing node/execution budget still applies.

### Asynchronous runs

`POST /v1/agent/runs` (harness) / `POST /v1/runs` (gateway) submits a run for background execution and returns immediately with a `run_id`. `GET /v1/agent/runs/{run_id}` / `GET /v1/runs/{run_id}` polls status. While in flight, the response carries a live `step_trace` snapshot updated after every graph superstep; when terminal, it embeds the full smoke result. Runs are durably recorded in the PostgreSQL `agent_runs` table and execute with their own larger default budgets (`RUNS_DEFAULT_MAX_STEPS`/`RUNS_DEFAULT_WALL_CLOCK_MS`, bounded by `RUNS_MAX_STEPS_CAP`/`RUNS_WALL_CLOCK_CAP_MS`); submissions may override `max_loops` (0-4), `max_steps`, and `wall_clock_timeout_ms` within server caps. Concurrency is bounded by `RUNS_MAX_CONCURRENT`. Because execution is checkpointed per superstep, a harness restart does not lose in-flight work: at startup, runs still marked `running` are resumed from their latest checkpoint, or marked `interrupted` when no checkpoint exists. The synchronous `/v1/agent/smoke` and `/v1/run` endpoints remain for bounded single-request execution with the smaller policy budget.

```mermaid
%%{init: {"themeVariables": {"fontSize": "16px"}}}%%
flowchart TB
    start([START])
    plan_node["plan_node<br/>router model plans max 3 queries<br/>deterministic original-query fallback"]
    retrieve_node["retrieve_node<br/>local KB vector search<br/>recoverable on failure"]
    search_node["search_node<br/>parallel SearXNG subqueries<br/>validate URLs; select max 3 diverse sources"]
    extract_node["extract_node<br/>parallel per-source extraction<br/>Firecrawl first, Playwright fallback"]
    evaluate_node["evaluate_node<br/>evidence sufficiency judge<br/>loops back with reformulated queries"]
    synthesize_node["synthesize_node<br/>grounded hybrid answer<br/>[Source N]/[KB N] citations"]
    success_node["success_node"]
    error_node["error_node"]
    finish([END])

    start --> plan_node
    plan_node --> retrieve_node
    retrieve_node --> search_node
    search_node -->|safe source selected| extract_node
    search_node -->|no usable sources| evaluate_node
    extract_node --> evaluate_node
    evaluate_node -->|evidence insufficient; novel follow-ups| search_node
    evaluate_node -->|evidence sufficient or loop budget spent| synthesize_node
    evaluate_node -->|no evidence at all| error_node
    synthesize_node -->|synthesis completed| success_node
    synthesize_node -->|inference failed| error_node
    success_node --> finish
    error_node --> finish

    classDef work fill:#fef3c7,stroke:#b45309,color:#111827;
    classDef success fill:#bbf7d0,stroke:#047857,color:#111827;
    classDef failure fill:#fecaca,stroke:#b91c1c,color:#111827;
    class plan_node,retrieve_node,search_node,extract_node,evaluate_node,synthesize_node work;
    class start,success_node,finish success;
    class error_node failure;
```

Run it against the live internal services after the harness container is running:

```bash
docker exec agent-harness python -m harness.smoke \
  --query "distributed search engine" \
  --correlation-id live-smoke-validation \
  --thread-id live-smoke-thread-001
```

The command prints structured JSON containing the terminal status, correlation ID, checkpoint thread ID, planner status, bounded research queries, compatibility `selected_url`/`source_adapter` fields, up to three `selected_urls` and `source_documents`, synthesis, errors, step trace, and extracted-content metadata. Each source document reports its index, URL, title, research query, extraction adapter, and retained character count. Omitting `--thread-id` generates a fresh UUID thread; supplying the same thread ID intentionally continues that checkpointed thread. It exits nonzero when the graph reaches the explicit terminal error state. Router and synthesizer models are selected only through `INFERENCE_ROUTER_MODEL` and `INFERENCE_SYNTHESIZER_MODEL`; the graph contains no hardcoded model names. Because one run invokes both roles, the two aliases must refer to models that can remain co-resident in the Ollama runtime. This deployment intentionally aliases both roles to `qwen3:30b-a3b-instruct-2507-q4_K_M` (a mixture-of-experts model with roughly 3B active parameters, chosen because its per-token speed approaches a small dense model while its evidence evaluation and legal/factual reasoning measurably outperform `qwen3:14b` in side-by-side eval runs; see `eval-results/`). The Ollama service sets `OLLAMA_CONTEXT_LENGTH` (12288 in the example environment) so the large-context model does not allocate its full training-context KV cache; both the chat model and the embeddings model must fit in VRAM simultaneously when pinned. Use a smaller distinct router only when the local GPU/memory layout can keep it loaded alongside the synthesizer without model swapping.

## Langfuse observability

`services/langfuse/` is an optional self-hosted Langfuse v4.98.0 stack (web, worker, ClickHouse, PostgreSQL, Redis, MinIO, plus a small edge proxy mirroring the admin-ui edge pattern). When enabled, the harness ships one trace per run — keyed by the run's correlation id — with generation observations for every model call (router, synthesizer, embeddings), including token usage.

Key deployment facts:

- v4 is OTLP-native; the classic batch ingestion endpoint stays enabled via `LANGFUSE_MIGRATION_V4_WRITE_MODE=dual` on web and worker until the harness emitter migrates to OTLP natively.
- Datastore containers run as their target non-root users (`user:` directive) because their image entrypoints privilege-drop via setuid/setpriv, which `cap_drop: ALL` forbids. ClickHouse needs `LANGFUSE_CLICKHOUSE_PIDS_LIMIT=2048` — lower values crash it at boot with thread-pool exhaustion.
- MinIO's Docker Hub repository is defunct; the deployment uses `cgr.dev/chainguard/minio` pinned by digest.
- The org, project, user, and API keys are auto-provisioned at first boot through `LANGFUSE_INIT_*` variables in `services/langfuse/.env`. The project keys are copied into `services/harness/.env` (`LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY`); `NEXTAUTH_URL` must match the browser-facing URL or login cookies break.
- Emission is fire-and-forget: observability failures are counted and contained, never fail a run. Leaving all three harness `LANGFUSE_*` values empty disables emission entirely.
- The admin UI run view links each finished run to its Langfuse trace when `ADMIN_UI_LANGFUSE_*` variables are set in `services/admin-ui/.env`; the status endpoint `/api/observability/langfuse` reports reachability through the shared `admin_edge` network.

## Harness API

- `GET /healthz` — process health
- `GET /readyz` — configuration, policy, graph compilation, and adapter-configuration readiness
- `POST /v1/agent/invoke` — minimal LangGraph invocation with budget and tool-policy enforcement
- `POST /v1/agent/smoke` — internal deterministic smoke-graph execution used by the gateway and MCP server
- `POST /v1/rag/ingest` — deterministic text/URL ingestion into Qdrant
- `POST /v1/rag/query` — embedded vector retrieval with provenance payloads
- `POST /v1/rag/delete` — selector-scoped deletion by content hash, thread ID, and/or source URL
- `GET /v1/rag/status` — collection existence/configuration/count
- `GET /v1/agent/checkpoints/{thread_id}` — bounded checkpoint metadata audit without serialized state
- `GET /v1/audit/events` — bounded audit-event query with optional `limit`, `event_type`, `thread_id`, and `correlation_id` filters

Requests may supply a strict `X-Correlation-ID`; malformed or missing values are replaced with a generated UUID. Responses return the effective correlation ID and checkpoint `thread_id`. `/v1/agent/invoke` accepts an optional validated `thread_id`; when omitted, a fresh UUID thread is generated so repeated use of one correlation ID cannot accidentally merge independent conversations.

The RAG pipeline embeds text through the existing `INFERENCE_EMBEDDINGS_MODEL` role (currently `nomic-embed-text:v1.5`), infers vector dimensions from the embedding response, creates or validates the configured Qdrant collection, upserts deterministic UUID-keyed chunks, and searches with typed normalization. It does not hardcode an embedding model or vector dimension. Embedding requests pass a bounded Ollama `num_thread` value from required `INFERENCE_EMBEDDING_NUM_THREADS`; keep it aligned with the Ollama container CPU budget because the current Ollama/llama.cpp runtime otherwise sizes embedding workers from the much larger host CPU count.

Ingestion normalizes source text deterministically, computes a SHA-256 content hash, chunks with explicit size/overlap/count bounds, and derives deterministic point IDs from content hash plus chunk index. Repeated unchanged ingestion skips already-present points and reports them as deduplicated. For URL sources, changed content upserts the new content-addressed chunks and deletes stale chunks for the same canonical `source_url`, implementing overwrite-in-place per URL while preserving idempotency. URL ingestion validates egress policy, tries Firecrawl extraction first, and can fall back to Playwright rendering. Payload provenance includes source URL/type/adapter, content hash, thread/correlation IDs, ingestion timestamp, and chunk position.

The harness creates the `audit_events` table at startup and records bounded audit events for smoke execution and RAG ingestion/query/delete operations, including pipeline failures after request validation. Event metadata is limited to operational counts, statuses, selectors, source type, adapter, and content hash; raw prompts, queries, URLs, document text, secrets, and response bodies are intentionally excluded. Audit queries additionally omit sensitive metadata keys defensively before returning rows.

## Security boundary notes

Docker networks provide segmentation by membership, not complete zero-trust enforcement. Any member of a network can reach other members of that network, and the harness is intentionally multi-homed. The gateway and MCP server are deliberately single-homed on `ingress`; compromising either adapter does not by itself grant Docker-network reachability to inference, web egress, or state services, although it can still invoke the exposed harness execution path if bearer credentials are compromised. Because the harness joins `web_egress` so it can reach SearXNG, Firecrawl, and Playwright, it technically has outbound network capability even though the current minimal `/v1/agent/invoke` path does not yet invoke these adapters. Roadmap work should add authenticated service-to-service access, route allowlists, egress filtering, and a controlled outbound proxy.

PostgreSQL and Qdrant listeners are confined to the internal `state` network and have no host port publication. Their internal transports are plaintext: PostgreSQL uses SCRAM authentication and Qdrant uses an API key, but neither yet provides transport confidentiality or cryptographic service identity inside the network. TLS and stronger service identity remain roadmap work.

The SSRF module validates URL syntax and IP literals, and smoke/RAG extraction paths resolve target hostnames immediately before use and reject them when any resolved A/AAAA record is loopback, private, link-local, multicast, reserved, or otherwise non-public. The live adapters validate target, redirected, and result URLs before use or return, while Firecrawl Local and the Playwright service add their own runtime network protections. This reduces simple DNS-rebinding risk, but downstream HTTP clients still perform their own resolution; connection pinning to validated addresses remains necessary.
