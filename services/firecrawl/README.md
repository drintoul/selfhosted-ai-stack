# Firecrawl extraction service

Internal Firecrawl Local service for static extraction, crawl, and map operations.

## Boundary

- Attached only to the external `web_egress` Docker network.
- Publishes no host port.
- Requires a bearer token and an allowed Docker network Host name.
- Runs with `FIRECRAWL_CLOUD=off`, so unsupported routes and blocked-page fallback do not go to Firecrawl Cloud.
- Contains no Chromium or Node.js. Extraction is intentionally static-only; JavaScript-heavy pages can return incomplete output with a warning, which the harness uses as a signal for Playwright render escalation.
- Firecrawl Local refuses private/localhost targets by default and applies its own DNS/redirect protections.

## Build and start

```bash
cd services/firecrawl
cp .env.example .env
chmod 600 .env
# Replace FIRECRAWL_LOCAL_TOKEN with: openssl rand -hex 32
# Copy the same value to FIRECRAWL_TOKEN in ../harness/.env
docker compose build
docker compose up -d
docker compose ps
```

The image is locally built from pinned base-image digests and an exact `firecrawl-local` crate version. Crawl and batch jobs are held in memory and disappear when the container restarts.
