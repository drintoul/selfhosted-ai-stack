# PostgreSQL state service

PostgreSQL provides durable storage for LangGraph checkpoints and future audit records. It attaches only to the internal `state` network and publishes no host port.

## Start

```bash
cp .env.example .env
chmod 600 .env
# replace POSTGRES_PASSWORD with a long random value
docker compose up -d
docker compose ps
```

The harness must use the same `POSTGRES_DB`, `POSTGRES_USER`, and `POSTGRES_PASSWORD` values in `services/harness/.env`.

## Security properties

- exact upstream tag and image-index digest
- no host port publication
- internal `state` network only
- runs as the image's `postgres` user
- read-only root filesystem
- all Linux capabilities dropped
- `no-new-privileges`
- explicit CPU, memory, PID, tmpfs, and healthcheck limits
- persistent named volume
- SCRAM password authentication

The official PostgreSQL image initializes `POSTGRES_USER` as a database-cluster superuser. This cluster is dedicated to the harness. Splitting migration and runtime database roles remains future hardening work.

Connections inside the internal Docker network are not TLS-encrypted. The network is internal and not host-published, but TLS/service identity remain future zero-trust hardening work.
