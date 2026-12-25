# Playwright rendering service

Internal Firecrawl Playwright microservice used by the harness for explicit JavaScript rendering escalation.

## Boundary

- Attached only to the external `web_egress` Docker network.
- Publishes no host port.
- Applies upstream private/internal target, DNS, redirect, and subresource protections. Depending on the blocked navigation, these protections can appear as a rendered HTTP error status rather than an outer API error.
- Blocks media payloads and service workers where supported.
- Does not implement application-level authentication; network segmentation is currently the only access-control layer.

## Start

```bash
cd services/playwright
cp .env.example .env
chmod 600 .env
docker compose up -d
docker compose ps
```

The Compose command runs `node dist/api.js` directly instead of the upstream `pnpm start` shim, avoiding a runtime Corepack package-manager download.

The upstream service starts Chromium with `--no-sandbox`; therefore no seccomp profile or extra capabilities are added. Mitigations are the numeric non-root user, read-only root filesystem, dropped capabilities, no-new-privileges, no host port, bounded resources, tmpfs-only writable state, and upstream network guards.

This service renders pages only. It does not provide session persistence or a click/type interaction API.
