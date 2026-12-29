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

## Pulling models

The `inference` network is internal and has no public egress. Therefore this expected failure occurs when pulling through the long-running service:

```text
pull model manifest: Get "https://registry.ollama.ai/...": dial tcp: lookup registry.ollama.ai on 127.0.0.11:53: server misbehaving
```

Do not weaken the boundary by permanently attaching the runtime service to `web_egress`. Instead, use this controlled maintenance procedure. It starts a temporary egress-capable Ollama server that writes to the same ignored bind mount, then removes that server.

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

until docker exec ollama-model-puller ollama list >/dev/null 2>&1; do
  sleep 1
done

# Use exact Ollama registry names and tags. These are examples, not a
# required model set.
for model in \
  qwen3:14b \
  nomic-embed-text:v1.5
do
  docker exec ollama-model-puller ollama pull "$model"
done

docker stop ollama-model-puller
docker rm ollama-model-puller
docker compose start ollama

docker exec agent-ollama ollama list
```

Properties of this procedure:

- The long-running inference service remains attached only to `inference`.
- The temporary puller is attached only to `web_egress` and publishes no host port.
- Both containers use the same local bind mount, so downloaded blobs and manifests persist under `data/.ollama/models`.
- The configured numeric UID/GID keeps downloaded files owned by the host user.
- Stopping the runtime service first avoids concurrent writes to the model store.
- Remove `ollama-model-puller` even if a pull fails; it is intentionally temporary and egress-capable.
- Once connectivity works, a missing-manifest error means the exact model name or tag should be checked in the registry; it is not a network-boundary failure.

For an offline or fully auditable import, copy a verified Ollama `models` directory into `data/.ollama/models` while the runtime service is stopped, ensure ownership matches `OLLAMA_RUN_USER`, and then start the service again.

## Verification

```bash
docker inspect agent-ollama
```

Confirm that the container has no published ports, is attached only to `inference`, uses the configured bind mount and numeric user, has the configured NVIDIA reservation, drops all capabilities, uses `no-new-privileges`, and reports a healthy status.
