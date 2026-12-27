#!/usr/bin/env bash
set -euo pipefail

service_dir="$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$service_dir"

if [[ ! -f .env ]]; then
    printf 'Missing services/gateway/.env. Copy .env.example first.\n' >&2
    exit 1
fi

printf 'Building gateway test image...\n'
docker compose --profile test build gateway-test

printf 'Running unit tests with container networking disabled...\n'
docker compose --profile test run --rm gateway-test
