#!/usr/bin/env bash
# Start the AutoOS AI stack: OmniRoute gateway, then the app you pick.
#
#   export AUTOOS_OMNIROUTE_KEY='sk-...'   # dashboard -> api-manager
#   ./configuration/start-stack.sh opencode|nvim|opencode-serve
set -euo pipefail

# Source the shared gateway key functions from install.sh
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=../lib/linux/install.sh
. "$ROOT/lib/linux/install.sh"

GATEWAY="http://127.0.0.1:20128"
APP="${1:-none}"
KEYS_FILE="${AUTOOS_KEYS_FILE:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/api-keys.yml}"
# Resolve the client key by the one rule. This script always talks to $GATEWAY, so that URL (not a
# stale AUTOOS_OMNIROUTE_URL left in the environment) decides local vs non-local.
_stack_key="${AUTOOS_OMNIROUTE_KEY:-}"  # a whitespace-only value is no key (the resolver and PowerShell agree)
if [[ -z "${_stack_key//[[:space:]]/}" ]]; then
    # Let stderr through so deprecation warnings and missing-key errors are visible
    AUTOOS_OMNIROUTE_KEY="$(AUTOOS_OMNIROUTE_URL="$GATEWAY" autoos_resolve_client_key "$KEYS_FILE" || true)"
    export AUTOOS_OMNIROUTE_KEY
fi
_stack_key="${AUTOOS_OMNIROUTE_KEY:-}"
if [[ -z "${_stack_key//[[:space:]]/}" ]]; then
    # The error message from autoos_resolve_client_key already names the expected field
    exit 1
fi

gateway_ok() {
    # /api/health, not /v1/models: the latter 401s for a normal client key in
    # this build, so probing it would call a healthy gateway "down" forever.
    curl -sf -m 5 "$GATEWAY/api/health" >/dev/null 2>&1
}

# Docker AI stack (server profile, configuration/docker/ai-stack): the
# gateway and opencode serve are compose services there.
AI_STACK="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/docker/ai-stack/ai-stack.sh"
IN_DOCKER=0
# AUTOOS_AI_STACK_MIGRATING=1 is set by `ai-stack.sh migrate` for its
# opencode step only: the stack owns nothing yet (its marker is written once every
# service answered), but this run must start the compose service.
if [[ "${AUTOOS_AI_STACK_MIGRATING:-}" == 1 ]] || bash "$AI_STACK" is-active >/dev/null 2>&1; then IN_DOCKER=1; fi

if ! gateway_ok && [[ $IN_DOCKER -eq 1 ]]; then
    echo "Starting the gateway container..."
    bash "$AI_STACK" up omniroute
    gateway_ok || { echo "Gateway did not answer. Run: $AI_STACK status"; exit 1; }
elif ! gateway_ok; then
    command -v omniroute >/dev/null || { echo "omniroute is not installed. Run: ./setup.sh --only omniroute --yes"; exit 1; }
    # Raise the chat admission heavy-in-flight limit from the default of 1.
    # Default 1 + 1 healthy-headroom = 2 max concurrent heavy requests; a 3rd
    # concurrent heavy stream gets 503 chat_admission_busy. 8 gives headroom
    # for parallel agents (swarm, multi-lane) without over-allocating heap.
    # Respect a user-set value — do not clobber.
    : "${OMNIROUTE_CHAT_MAX_HEAVY_IN_FLIGHT:=8}"
    export OMNIROUTE_CHAT_MAX_HEAVY_IN_FLIGHT
    echo "Starting OmniRoute in the background..."
    # Sane skip-on-repeated-429 policy (operator 2026-10-01): the gateway reads
    # these from its own process env at startup (open-sse/services/rotationConfig.ts:84-110;
    # provider-breaker family at open-sse/config/constants.ts:251-277), so the
    # launcher that spawns it is the only surface. Rotate a leg only after three
    # 429s inside a 120s window (the shipped default of 1 hops on the first
    # 429), then cool the leg for 300s. Respect-set: an operator value wins.
    export OMNIROUTE_ROTATION_ENABLED="${OMNIROUTE_ROTATION_ENABLED:-true}"
    export OMNIROUTE_ROTATE_ON_429="${OMNIROUTE_ROTATE_ON_429:-true}"
    export OMNIROUTE_ROTATE_429_THRESHOLD="${OMNIROUTE_ROTATE_429_THRESHOLD:-3}"
    export OMNIROUTE_ROTATE_429_WINDOW_SECONDS="${OMNIROUTE_ROTATE_429_WINDOW_SECONDS:-120}"
    export OMNIROUTE_ROTATION_RATE_LIMIT_RESET_SECONDS="${OMNIROUTE_ROTATION_RATE_LIMIT_RESET_SECONDS:-300}"
    export OMNIROUTE_PROVIDER_BREAKER_API_KEY_COOLDOWN_MS="${OMNIROUTE_PROVIDER_BREAKER_API_KEY_COOLDOWN_MS:-1800000}"
    nohup omniroute --no-open --port 20128 >/tmp/omniroute.log 2>&1 &
    for _ in $(seq 1 24); do gateway_ok && break; sleep 5; done
    gateway_ok || { echo "Gateway did not answer. Run: omniroute doctor"; exit 1; }
fi
echo "Gateway OK on $GATEWAY"

case "$APP" in
    opencode)  opencode ;;
    nvim)      nvim ;;
    opencode-serve)
        # Phone fallback UI (phone fallback): resume when
        # down, no-op when up. The wrapper pins the Basic-auth password
        # (user "opencode", ~/.config/autoos/opencode-serve.password) and
        # exports the {env:...} keys the global opencode config references.
        _ss_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
        if [[ $IN_DOCKER -eq 1 ]]; then
            bash "$AI_STACK" up opencode
        elif curl -s -m 5 -o /dev/null "http://127.0.0.1:4096/" 2>/dev/null; then
            echo "opencode serve already up on :4096 - nothing to do."
        elif ! command -v opencode >/dev/null; then
            echo "opencode is not installed. Run: ./setup.sh --only opencode-cli --yes"
            exit 1
        else
            if systemctl --user cat autoos-opencode.service >/dev/null 2>&1; then
                echo "Starting the autoos-opencode unit..."
                systemctl --user start autoos-opencode.service
            else
                "$_ss_root/configuration/autostart/run-opencode-serve.sh" --detach
            fi
            for _ in $(seq 1 24); do
                curl -s -m 5 -o /dev/null "http://127.0.0.1:4096/" 2>/dev/null && break
                sleep 5
            done
            curl -s -m 5 -o /dev/null "http://127.0.0.1:4096/" 2>/dev/null \
                || { echo "opencode serve did not answer on :4096 - see ~/.local/state/autoos/opencode-serve.log"; exit 1; }
            echo "opencode serve up on http://localhost:4096 (user: opencode, password in ~/.config/autoos/opencode-serve.password)."
        fi
        ;;
esac
