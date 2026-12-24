# Ollama service

Independent Ollama inference service for the self-hosted AI agent stack.

## Boundary

- Attached only to the external `inference` Docker network.
- Does not publish port `11434` on the host.
- Intended clients, initially the agent harness, reach it through the `inference` network alias.
- Ollama state and model weights persist in the configured local bind mount. With the example configuration, models are stored under `services/ollama/data/.ollama/models`; this directory is excluded by `.gitignore`.

## Start

```bash
cd services/ollama
cp .env.example .env
chmod 600 .env
mkdir -p data
docker compose up -d
docker compose ps
docker compose logs -f ollama
```

The external `inference` network must already exist:

```bash
../../networks/bootstrap.sh
../../networks/verify.sh
```

## Model availability

The `inference` network is internal and has no public egress. This container therefore cannot download models directly from the Internet. Populate the local model directory through a separately controlled import/download process rather than weakening the inference boundary.

## Verification

```bash
docker inspect agent-ollama
```

Confirm that the container has no published ports, is attached only to `inference`, uses the configured bind mount and numeric user, has the configured NVIDIA reservation, drops all capabilities, uses `no-new-privileges`, and reports a healthy status.
