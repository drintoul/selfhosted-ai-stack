# Self-hosted AI agent stack

Phases 1A and 1B contain the shared Docker network bootstrap, a thin Python 3.12 agent harness using FastAPI, LangChain, and LangGraph, an independent Ollama inference service, and an independent SearXNG metasearch service. Future UI, scraping, gateway, MCP, browser, and state services are intentionally absent.

## Layout

```text
networks/              External Docker network bootstrap and audit scripts
services/harness/      Independently built and upgraded agent harness
services/ollama/       Independent Ollama inference service and local model data
services/searxng/      Independent internal SearXNG metasearch service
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
    tools["Future browser/scraping tools"]
    state["Future state services"]
    internet([Internet])

    client -.-> ui
    ui -->|ingress · internal| harness
    harness -->|inference · internal| ollama
    harness -->|web_egress · internal alias| searxng
    harness -.->|web_egress · future| tools
    harness -->|state · internal| state
    searxng --> internet

    classDef active fill:#bbf7d0,stroke:#047857,color:#111827;
    classDef planned fill:#f3f4f6,stroke:#6b7280,color:#111827,stroke-dasharray:5 5;
    class harness,ollama,searxng active;
    class ui,tools,state planned;
```

### Network matrix

| Network | Docker mode | Current members | Public egress | Purpose |
| --- | --- | --- | --- | --- |
| `ingress` | internal bridge | harness | No | Future UI/gateway-to-harness traffic only |
| `inference` | internal bridge | harness, Ollama | No | Harness-to-Ollama traffic only |
| `web_egress` | bridge | harness, SearXNG | Yes | Internal search and future scraping/browser-tool traffic |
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

## Harness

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

## Harness API

- `GET /healthz` — process health
- `GET /readyz` — configuration, policy, graph compilation, and adapter-configuration readiness
- `POST /v1/agent/invoke` — minimal LangGraph invocation with budget and tool-policy enforcement

Requests may supply a strict `X-Correlation-ID`; malformed or missing values are replaced with a generated UUID. Responses return the effective correlation ID.

## Security boundary notes

Docker networks provide segmentation by membership, not complete zero-trust enforcement. Any member of a network can reach other members of that network, and the harness is intentionally multi-homed. Because the harness joins `web_egress` so it can reach SearXNG and future tool services, it technically has outbound network capability even though the current minimal agent path does not yet invoke external tools. Later phases should add authenticated service-to-service access, route allowlists, egress filtering, and a controlled outbound proxy.

The deterministic SSRF module currently validates URL syntax and IP literals without resolving DNS. A live adapter must resolve every hostname, validate every resulting A/AAAA record, and connect only to a validated address to reduce DNS-rebinding risk.
