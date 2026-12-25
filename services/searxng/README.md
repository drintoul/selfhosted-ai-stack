# SearXNG service

Independent internal metasearch service for the self-hosted AI agent stack.

## Boundary

- Attached only to the external `web_egress` Docker network.
- Does not publish port `8080` on the host.
- Intended clients, initially the agent harness, reach it through the `web_egress` network alias.
- Public Internet access is limited to this egress-capable service network.
- `settings.yml` is mounted read-only at `/etc/searxng/settings.yml`.

## Start

```bash
cd services/searxng
cp .env.example .env
chmod 600 .env
# Replace SEARXNG_SECRET with a locally generated value:
openssl rand -hex 32
docker compose up -d
docker compose ps
docker compose logs -f searxng
```

The external `web_egress` network must already exist:

```bash
../../networks/bootstrap.sh
../../networks/verify.sh
```

## Configuration notes

JSON responses are enabled under `search.formats`. Without `json`, requests using `format=json` return HTTP 403.

The limiter is disabled because this instance has no public ingress and is intended only for trusted internal service traffic. `public_instance` is also disabled.

Do not hardcode the secret in `settings.yml`. SearXNG's settings layer overrides `server.secret_key` from the `SEARXNG_SECRET` environment variable supplied by Compose.

## Verification

```bash
docker inspect agent-searxng
```

Confirm that the container has no published ports, is attached only to `web_egress`, uses the configured read-only settings mount and numeric user, drops all capabilities, uses `no-new-privileges`, and reports a healthy status.

Upstream search engines can independently return CAPTCHA or rate-limit errors. A healthy SearXNG process does not guarantee that every upstream engine or query succeeds.
