#!/usr/bin/env bash
set -euo pipefail

script_dir="$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
env_file="$script_dir/.env"

if [[ ! -f "$env_file" ]]; then
    printf 'Missing %s. Copy networks/.env.example first.\n' "$env_file" >&2
    exit 1
fi

set -a
# shellcheck source=/dev/null
. "$env_file"
set +a

: "${NETWORK_INGRESS:?Set NETWORK_INGRESS in networks/.env}"
: "${NETWORK_INFERENCE:?Set NETWORK_INFERENCE in networks/.env}"
: "${NETWORK_WEB_EGRESS:?Set NETWORK_WEB_EGRESS in networks/.env}"
: "${NETWORK_STATE:?Set NETWORK_STATE in networks/.env}"
: "${NETWORK_ADMIN_EDGE:?Set NETWORK_ADMIN_EDGE in networks/.env}"

check_network() {
    local name="$1" expected_internal="$2" role="$3" driver internal labels containers
    if ! docker network inspect "$name" >/dev/null 2>&1; then
        printf 'FAIL: %s does not exist\n' "$name" >&2
        return 1
    fi
    driver="$(docker network inspect "$name" --format '{{.Driver}}')"
    internal="$(docker network inspect "$name" --format '{{.Internal}}')"
    labels="$(docker network inspect "$name" --format '{{index .Labels "ai.stack.network-role"}}')"
    containers="$(docker network inspect "$name" --format '{{len .Containers}}')"
    if [[ "$driver" != bridge || "$internal" != "$expected_internal" || "$labels" != "$role" ]]; then
        printf 'FAIL: %s driver=%s internal=%s role=%s containers=%s\n' "$name" "$driver" "$internal" "$labels" "$containers" >&2
        return 1
    fi
    printf 'PASS: %-12s internal=%-5s role=%-10s attached_containers=%s\n' "$name" "$internal" "$labels" "$containers"
}

failures=0
check_network "$NETWORK_INGRESS" true ingress || failures=$((failures + 1))
check_network "$NETWORK_INFERENCE" true inference || failures=$((failures + 1))
check_network "$NETWORK_WEB_EGRESS" false web_egress || failures=$((failures + 1))
check_network "$NETWORK_STATE" true state || failures=$((failures + 1))
check_network "$NETWORK_ADMIN_EDGE" false admin_edge || failures=$((failures + 1))
exit "$failures"
