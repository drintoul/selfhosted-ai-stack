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

require_docker() {
    if ! command -v docker >/dev/null 2>&1; then
        printf 'docker is required.\n' >&2
        exit 1
    fi
    docker info >/dev/null 2>&1 || {
        printf 'Docker daemon is not reachable.\n' >&2
        exit 1
    }
}

network_exists() {
    docker network inspect "$1" >/dev/null 2>&1
}

assert_compatible() {
    local name="$1" expected_internal="$2" actual_driver actual_internal
    actual_driver="$(docker network inspect "$name" --format '{{.Driver}}')"
    actual_internal="$(docker network inspect "$name" --format '{{.Internal}}')"
    if [[ "$actual_driver" != "bridge" || "$actual_internal" != "$expected_internal" ]]; then
        printf 'Network %s exists with driver=%s internal=%s; expected driver=bridge internal=%s. Refusing to mutate it.\n' \
            "$name" "$actual_driver" "$actual_internal" "$expected_internal" >&2
        exit 1
    fi
    printf 'exists: %s (compatible)\n' "$name"
}

create_network() {
    local name="$1" internal="$2" role="$3"
    if network_exists "$name"; then
        assert_compatible "$name" "$internal"
        return
    fi

    local args=(network create --driver bridge --label "ai.stack.network-role=$role" --label 'ai.stack.phase=0')
    if [[ "$internal" == "true" ]]; then
        args+=(--internal)
    fi
    args+=("$name")
    docker "${args[@]}" >/dev/null
    printf 'created: %s (internal=%s)\n' "$name" "$internal"
}

require_docker
create_network "$NETWORK_INGRESS" true ingress
create_network "$NETWORK_INFERENCE" true inference
create_network "$NETWORK_WEB_EGRESS" false web_egress
create_network "$NETWORK_STATE" true state
create_network "$NETWORK_ADMIN_EDGE" false admin_edge
