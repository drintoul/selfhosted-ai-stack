# Self-hosted AI agent stack

Phase 0 contains only the shared Docker network bootstrap and a thin Python 3.12 agent harness using FastAPI, LangChain, and LangGraph. Future UI, inference, search, scraping, gateway, MCP, browser, and state services are intentionally absent.

## Layout

```text
networks/              External Docker network bootstrap and audit scripts
services/harness/      Independently built and upgraded agent harness
```

## Architecture

The harness is the controlled, multi-homed pivot between isolated Docker network trust zones. It publishes no host port in Phase 0.

```mermaid
flowchart LR
    client([Operator / future client])
    internet([Internet])

    subgraph docker["Docker host"]
        ui["Future UI / Gateway"]
        harness["agent-harness<br/>FastAPI · LangGraph · policy"]
        ollama["Future Ollama"]
        tools["Future web tools<br/>SearXNG · Firecrawl · Playwright"]
        state["Future state<br/>Postgres · Redis"]
    end

    client -. future exposure .-> ui
    ui -->|ingress · internal| harness
    harness -->|inference · internal| ollama
    harness -->|web_egress · egress-capable| tools
    harness -->|state · internal| state
    tools --> internet

    classDef active fill:#dcfce7,stroke:#059669,color:#111827;
    classDef planned fill:#f3f4f6,stroke:#6b7280,color:#111827,stroke-dasharray:5 5;
    class harness active;
    class ui,ollama,tools,state planned;
```

### Network matrix

| Network | Docker mode | Phase 0 members | Public egress | Purpose |
| --- | --- | --- | --- | --- |
| `ingress` | internal bridge | harness | No | Future UI/gateway-to-harness traffic only |
| `inference` | internal bridge | harness | No | Future harness-to-Ollama traffic only |
| `web_egress` | bridge | harness | Yes | Future search, scraping, and browser-tool traffic |
| `state` | internal bridge | harness | No | Future Postgres/Redis traffic only |

The harness itself never publishes a host port. Future external access should enter through an approved UI/gateway boundary rather than publishing the harness directly.

## Bootstrap networks

```bash
cp networks/.env.example networks/.env
./networks/bootstrap.sh
./networks/verify.sh
```

The bootstrap creates missing networks only. It refuses to mutate an existing network with an incompatible driver or internal/external mode.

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

## Phase 0 API

- `GET /healthz` — process health
- `GET /readyz` — configuration, policy, and graph compilation readiness
- `POST /v1/agent/invoke` — minimal LangGraph invocation with budget and tool-policy enforcement

Requests may supply a strict `X-Correlation-ID`; malformed or missing values are replaced with a generated UUID. Responses return the effective correlation ID.

## Security boundary notes

Docker networks provide segmentation by membership, not complete zero-trust enforcement. Any member of a network can reach other members of that network, and the harness is intentionally multi-homed. Because the harness joins `web_egress` so it can reach future tool services, it technically has outbound network capability even though Phase 0 makes no external adapter calls. Later phases should add authenticated service-to-service access, route allowlists, egress filtering, and a controlled outbound proxy.

The deterministic SSRF module currently validates URL syntax and IP literals without resolving DNS. A live adapter must resolve every hostname, validate every resulting A/AAAA record, and connect only to a validated address to reduce DNS-rebinding risk.
