# Self-hosted AI agent stack

This repository is an early, security-first implementation of a self-hosted AI agent stack. It currently provides segmented Docker networks, a thin Python 3.12 agent harness using FastAPI, LangChain, and LangGraph, independent Ollama inference, independent internal SearXNG metasearch, internal Firecrawl extraction, internal Playwright rendering, live harness adapters for inference/search/scrape/browser rendering, and a deterministic in-memory smoke graph that chains search, extraction, rendering fallback, and synthesis.

It is not yet a complete agent product. UI, gateway, MCP integration, browser sessions/actions, persistent state services, service-to-service authorization, and production-grade egress controls remain roadmap work.


## Implementation status and roadmap

| Area | Status | Implemented / remaining |
| --- | --- | --- |
| Docker network segmentation | Implemented | External `ingress`, `inference`, `web_egress`, and `state` networks with bootstrap and audit scripts. Remaining: service-level authorization and stronger egress enforcement. |
| Agent harness foundation | Implemented | FastAPI application, strict configuration, correlation IDs, execution budgets, default-deny tool policy, typed adapter contracts, minimal LangGraph invocation, a deterministic search/extract/synthesize smoke graph, and network-disabled tests. Remaining: production planner and tool-using agent workflows. |
| Local inference | Implemented | Independently deployed Ollama service, internal-only network attachment, local model bind mount, controlled model-pull workflow, and live harness inference adapter. The deterministic smoke graph uses the configured synthesizer role. Remaining: production planner/model routing workflows. |
| Metasearch | Implemented | Independently deployed internal SearXNG service, JSON API configuration, no host port publication, and live harness search adapter with retries, timeouts, correlation headers, typed results, and result-url filtering. Remaining: expose search as an authorized graph tool. |
| Web scraping / Firecrawl | Implemented | Firecrawl Local extraction service and live scraper adapter with bearer authentication, retries, typed output, crawl polling, and result-url filtering. The deterministic smoke graph invokes extraction. Remaining: production graph tool authorization and full Firecrawl server features. |
| Browser automation / Playwright | Partially implemented | Internal Playwright rendering service and live browser render adapter exist. The deterministic smoke graph uses rendering as an explicit extraction fallback. Remaining: production graph escalation policy, browser sessions, and controlled click/type actions. |
| Gateway and UI | Planned | No operator UI or ingress gateway yet; the harness intentionally has no published host port. |
| MCP integration | Planned | No MCP server or tool bridge yet. |
| Persistent state | Planned | The isolated `state` network exists, but Postgres, Redis, checkpointing, memory, and artifact storage services are not implemented. |
| Zero-trust controls | Partially implemented | Containers are hardened, networks segmented, configuration is strict, tool use is default-deny, and basic SSRF policy exists. Remaining: authenticated service-to-service access, route allowlists, DNS-resolution validation and connection pinning, controlled outbound proxying, and egress filtering. |
| Observability and operations | Partially implemented | Health/readiness endpoints, correlation IDs, pinned dependencies, and repeatable tests exist. Remaining: centralized logs, metrics, tracing, alerting, backup/restore, upgrade automation, and release/versioning policy. |

## Layout

```text
networks/              External Docker network bootstrap and audit scripts
services/harness/      Independently built and upgraded agent harness
services/ollama/       Independent Ollama inference service and local model data
services/searxng/      Independent internal SearXNG metasearch service
services/firecrawl/    Locally built internal Firecrawl Local extraction service
services/playwright/   Internal Playwright page-rendering service
```

## Architecture

The harness is the controlled, multi-homed pivot between isolated Docker network trust zones. It publishes no host port.

```mermaid
%%{init: {"themeVariables": {"fontSize": "16px"}}}%%
flowchart TB
    client([Operator / client])
    ui["Future UI / Gateway"]
    harness["agent-harness<br/>FastAPI · LangGraph · policy"]
    ollama["Ollama"]
    searxng["SearXNG"]
    firecrawl["Firecrawl Local"]
    playwright["Playwright renderer"]
    tools["Future browser tools"]
    state["Future state services"]
    internet([Internet])

    client -.-> ui
    ui -->|ingress · internal| harness
    harness -->|inference · internal| ollama
    harness -->|web_egress · internal alias| searxng
    harness -->|web_egress · internal alias| firecrawl
    harness -->|web_egress · internal alias| playwright
    harness -.->|web_egress · future| tools
    harness -->|state · internal| state
    searxng --> internet
    firecrawl --> internet
    playwright --> internet

    classDef active fill:#bbf7d0,stroke:#047857,color:#111827;
    classDef planned fill:#f3f4f6,stroke:#6b7280,color:#111827,stroke-dasharray:5 5;
    class harness,ollama,searxng,firecrawl,playwright active;
    class ui,tools,state planned;
```

### Docker network trust zones

The service/dataflow diagram above shows what each service does. This membership diagram shows the actual Docker network boundary: internal networks have no public egress, while `web_egress` is the only network with controlled outbound Internet access.

```mermaid
%%{init: {"themeVariables": {"fontSize": "16px"}}}%%
flowchart TB
    harness["agent-harness<br/>multi-homed pivot<br/>no published host port"]

    ingress_net(["ingress<br/>internal bridge"])
    inference_net(["inference<br/>internal bridge"])
    egress_net(["web_egress<br/>bridge with public egress"])
    state_net(["state<br/>internal bridge"])

    ui["Future UI / Gateway"]
    ollama["Ollama"]
    searxng["SearXNG"]
    firecrawl["Firecrawl Local"]
    playwright["Playwright renderer"]
    state_services["Future state services"]
    internet([Public Internet])

    harness --- ingress_net
    harness --- inference_net
    harness --- egress_net
    harness --- state_net

    ui -.->|planned member| ingress_net
    ollama --- inference_net
    searxng --- egress_net
    firecrawl --- egress_net
    playwright --- egress_net
    state_services -.->|planned member| state_net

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
    class ui,state_services planned;
```

### Network matrix

| Network | Docker mode | Current members | Public egress | Purpose |
| --- | --- | --- | --- | --- |
| `ingress` | internal bridge | harness | No | Future UI/gateway-to-harness traffic only |
| `inference` | internal bridge | harness, Ollama | No | Harness-to-Ollama traffic only |
| `web_egress` | bridge | harness, SearXNG, Firecrawl, Playwright | Yes | Internal search, extraction, rendering, and future browser-tool traffic |
| `state` | internal bridge | harness | No | Future Postgres/Redis traffic only |

The harness itself never publishes a host port. Future external access should enter through an approved UI/gateway boundary rather than publishing the harness directly.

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
  qwen3:8b \
  nomic-embed-text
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

## Harness

### Current LangGraph flow

The compiled invocation graph is intentionally minimal at this stage. It enforces the execution budget and requested-tool policy, then returns a deterministic response without invoking any external adapter. Ollama, SearXNG, Firecrawl, and Playwright adapters are configured at the application boundary and are exercised by the separate smoke graph below, but they are not yet nodes in this invocation graph or authorized production graph tools.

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

### Deterministic smoke graph

The harness also contains an operator-triggered, in-memory smoke graph that verifies the live adapter chain end to end. It is deliberately separate from the minimal `/v1/agent/invoke` path and does not use a persistence checkpointer.

```mermaid
%%{init: {"themeVariables": {"fontSize": "16px"}}}%%
flowchart TB
    start([START])
    search_node["search_node<br/>SearXNG search<br/>validate result URLs<br/>select top allowed URL"]
    extract_node["extract_node<br/>try Firecrawl scrape<br/>fall back to Playwright render"]
    synthesize_node["synthesize_node<br/>grounded summary<br/>configured synthesizer role"]
    success_node["success_node"]
    error_node["error_node"]
    finish([END])

    start --> search_node
    search_node -->|safe URL selected| extract_node
    search_node -->|no safe URL| error_node
    extract_node -->|content extracted by scrape or browser| synthesize_node
    extract_node -->|all extraction failed| error_node
    synthesize_node -->|synthesis completed| success_node
    synthesize_node -->|inference failed| error_node
    success_node --> finish
    error_node --> finish

    classDef work fill:#fef3c7,stroke:#b45309,color:#111827;
    classDef success fill:#bbf7d0,stroke:#047857,color:#111827;
    classDef failure fill:#fecaca,stroke:#b91c1c,color:#111827;
    class search_node,extract_node,synthesize_node work;
    class start,success_node,finish success;
    class error_node failure;
```

Run it against the live internal services after the harness container is running:

```bash
docker exec agent-harness python -m harness.smoke \
  --query "distributed search engine" \
  --correlation-id live-smoke-validation
```

The command prints structured JSON containing the terminal status, correlation ID, selected URL, source adapter (`scrape` or `browser`), synthesis, errors, step trace, and extracted-content metadata. It exits nonzero when the graph reaches the explicit terminal error state. The synthesizer model is selected only through `INFERENCE_SYNTHESIZER_MODEL`; the graph contains no hardcoded model names.

## Harness API

- `GET /healthz` — process health
- `GET /readyz` — configuration, policy, graph compilation, and adapter-configuration readiness
- `POST /v1/agent/invoke` — minimal LangGraph invocation with budget and tool-policy enforcement

Requests may supply a strict `X-Correlation-ID`; malformed or missing values are replaced with a generated UUID. Responses return the effective correlation ID.

## Security boundary notes

Docker networks provide segmentation by membership, not complete zero-trust enforcement. Any member of a network can reach other members of that network, and the harness is intentionally multi-homed. Because the harness joins `web_egress` so it can reach SearXNG, Firecrawl, and Playwright, it technically has outbound network capability even though the current minimal `/v1/agent/invoke` path does not yet invoke these adapters. Roadmap work should add authenticated service-to-service access, route allowlists, egress filtering, and a controlled outbound proxy.

The deterministic SSRF module currently validates URL syntax and IP literals without resolving DNS. The live adapters validate target, redirected, and result URLs before use or return, while Firecrawl Local and the Playwright service add their own runtime network protections. The harness itself does not yet resolve every hostname, validate every resulting A/AAAA record, and connect only to a validated address; those controls remain necessary to reduce DNS-rebinding risk.
