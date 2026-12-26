# Qdrant vector service

Qdrant provides durable vector storage for retrieval-augmented generation. It attaches only to the internal `state` network and publishes no host port.

The upstream image runs as root and does not provide a writable non-root data layout, so the local Dockerfile creates a dedicated `qdrant` user and prepares `/qdrant/data` before switching to that user. The upstream base image remains pinned by exact tag and image-index digest.

## Build and start

```bash
cp .env.example .env
chmod 600 .env
# replace QDRANT_API_KEY with a long random value
docker compose up -d --build
docker compose ps
```

The harness must use the same `QDRANT_API_KEY` value in `services/harness/.env`.

## Security properties

- exact upstream tag and image-index digest
- no host port publication
- internal `state` network only
- non-root `qdrant` user
- read-only root filesystem
- all Linux capabilities dropped
- `no-new-privileges`
- explicit CPU, memory, PID, tmpfs, worker, and healthcheck limits
- persistent named volume
- API-key authentication
- telemetry disabled
- CORS disabled

Qdrant's `/healthz` endpoint is intentionally available without the API key so Docker can perform a local healthcheck. Data-bearing API endpoints require the key.

The harness uses the REST API. Qdrant also starts its gRPC listener because the upstream environment-variable parser cannot represent the null value needed to disable it. The listener is protected by the API key and confined to the internal `state` network.

Connections inside the internal Docker network are not TLS-encrypted. The API key therefore authenticates requests but does not provide transport confidentiality. TLS/service identity remain future zero-trust hardening work.
