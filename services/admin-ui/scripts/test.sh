#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
docker compose --profile test build admin-ui-test
docker compose --profile test run --rm admin-ui-test
