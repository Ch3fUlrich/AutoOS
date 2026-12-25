# shellcheck shell=bash
# sourced by tests/run-tests.sh; shares its harness and globals
# shellcheck disable=SC2034,SC2154

describe "omnigraph local stack names"

# ─── The local stack's names live in one place (local-stack.env) ──────────────
# The offline profile of docker-compose.client.yml runs `omnigraph-local` on the compose
# network `mcp-client_client-net`; older local stacks ran `omnigraph-server`. Every client
# script finds the server through local-stack.sh / local-stack.ps1 / _omni_env.py: the
# current name first, then the legacy one, the network from `docker inspect`, and a bridge
# container is never handed localhost. The stand-in docker below answers `inspect <name>`
# for the names in STUB_PRESENT only, with the network `net-of-<name>`, and records nothing
# else — no real docker is ever reached.
ls_stub_bin() {  # <dir>: a docker stand-in that knows the containers named in $STUB_PRESENT
    mkdir -p "$1"
    cat >"$1/docker" <<'STUB'
#!/bin/sh
if [ "$1" = inspect ]; then
    for n in $STUB_PRESENT; do
        if [ "$n" = "$2" ]; then printf 'net-of-%s\n' "$n"; exit 0; fi
    done
    exit 1
fi
exit 1
STUB
    chmod 755 "$1/docker"
}

LS_SH="$ROOT/infra/mcp-servers/omnigraph-setup/local-stack.sh"

# ls_probe <STUB_PRESENT>: name|net|found|url as local_stack_detect resolves them
ls_probe() {
    local tmp bin out; tmp="$(mktemp -d)"; bin="$tmp/bin"; ls_stub_bin "$bin"
    out="$(env -i PATH="$bin:/usr/bin:/bin" STUB_PRESENT="$1" bash -c \
        ". '$LS_SH'; local_stack_detect; printf '%s|%s|%s|%s' \"\$LS_NAME\" \"\$LS_NET\" \"\$LS_FOUND\" \"\$(local_stack_url)\"")"
    rm -rf "$tmp"; printf '%s' "$out"
}

if it "local stack: only the new container name is found, with its own network"; then
    assert_eq "$(ls_probe 'omnigraph-local')" "omnigraph-local|net-of-omnigraph-local|1|http://omnigraph-local:8080"
fi

if it "local stack: only the legacy container name is found, with its own network"; then
    assert_eq "$(ls_probe 'omnigraph-server')" "omnigraph-server|net-of-omnigraph-server|1|http://omnigraph-server:8080"
fi

if it "local stack: the new name wins when both run"; then
    assert_eq "$(ls_probe 'omnigraph-server omnigraph-local')" "omnigraph-local|net-of-omnigraph-local|1|http://omnigraph-local:8080"
fi

if it "local stack: no container falls back to the names file, not found"; then
    assert_eq "$(ls_probe '')" "omnigraph-local|mcp-client_client-net|0|http://omnigraph-local:8080"
fi

if it "local stack: client-setup.sh --mode offline hands the bridge the container name, never localhost"; then
    ok=1
    for present in 'omnigraph-local' 'omnigraph-server' ''; do
        tmp="$(mktemp -d)"; ls_stub_bin "$tmp/bin"
        # a scratch copy: the offline mode writes a .env next to the script
        mkdir -p "$tmp/mcp/omnigraph-setup"
        cp infra/mcp-servers/local-stack.env "$tmp/mcp/"
        cp infra/mcp-servers/omnigraph-setup/{client-setup.sh,local-stack.sh} "$tmp/mcp/omnigraph-setup/"
        out="$(PATH="$tmp/bin:$PATH" STUB_PRESENT="$present" HOME="$tmp" bash "$tmp/mcp/omnigraph-setup/client-setup.sh" \
            --mode offline --url https://central.invalid --token t 2>&1 || true)"
        out+=$'\n'"$(cat "$tmp/mcp/omnigraph-setup/.env" 2>/dev/null || true)"
        want="${present:-omnigraph-local}"
        [[ "$out" == *"OMNIGRAPH_BASE_URL=http://$want:8080"* ]] \
            || { ok=0; echo "[$present] bridge URL is not http://$want:8080: ${out:0:300}" >&2; }
        [[ "$out" != *"OMNIGRAPH_BASE_URL=http://localhost"* ]] \
            || { ok=0; echo "[$present] the bridge was handed localhost" >&2; }
        [[ "$out" == *"LOCAL_URL_CONTAINER=http://$want:8080"* ]] \
            || { ok=0; echo "[$present] LOCAL_URL_CONTAINER is not http://$want:8080" >&2; }
        rm -rf "$tmp"
    done
    (( ok )) && pass || fail "client-setup.sh does not follow the running local container"
fi

if it "local stack: setup-sync.sh follows the running container (new, old, none) and its network"; then
    ok=1
    for present in 'omnigraph-local' 'omnigraph-server' ''; do
        tmp="$(mktemp -d)"; ls_stub_bin "$tmp/bin"
        # a scratch copy, so the real .env / .env.shared of this checkout are never touched
        mkdir -p "$tmp/mcp/omnigraph-setup" "$tmp/mcp/scripts"
        cp infra/mcp-servers/local-stack.env "$tmp/mcp/"
        cp infra/mcp-servers/omnigraph-setup/{setup-sync.sh,local-stack.sh,omnigraph-sync.sh} "$tmp/mcp/omnigraph-setup/"
        printf 'OMNIGRAPH_TOKEN=%s\n' 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa' >"$tmp/mcp/.env.shared"
        # an older .env that still remembers the legacy container and a dead network: what
        # docker answers now must beat it when a container runs (--show writes nothing)
        printf 'LOCAL_URL_CONTAINER=http://stale:8080\nDOCKER_NET=stale-net\n' >"$tmp/mcp/omnigraph-setup/.env"
        out="$(cd "$tmp/mcp/omnigraph-setup" && PATH="$tmp/bin:$PATH" STUB_PRESENT="$present" HOME="$tmp" \
            timeout 60 bash setup-sync.sh --show --central-url https://central.invalid --central-token t 2>&1 || true)"
        env_txt="$(sed -E 's/^ +//' <<<"$out")"
        want="${present:-omnigraph-local}"
        wantnet="net-of-$present"
        if [[ -z "$present" ]]; then wantnet="stale-net"; want="stale"; fi   # nothing runs: the remembered values stand
        grep -qxF "LOCAL_URL_CONTAINER=http://$want:8080" <<<"$env_txt" \
            || { ok=0; echo "[$present] LOCAL_URL_CONTAINER wrong: $(grep LOCAL_URL_CONTAINER <<<"$env_txt")" >&2; }
        grep -qxF "DOCKER_NET=$wantnet" <<<"$env_txt" \
            || { ok=0; echo "[$present] DOCKER_NET wrong: $(grep DOCKER_NET <<<"$env_txt")" >&2; }
        rm -rf "$tmp"
    done
    (( ok )) && pass || fail "setup-sync.sh does not follow the running local container"
fi

if it "local stack: the PowerShell twins and the JSON template use the one names file, no literal old names"; then
    ok=1
    mcp=infra/mcp-servers
    for f in omnigraph-setup/setup-sync.ps1 omnigraph-setup/setup-agent-memory.ps1 omnigraph-setup/sync-windows.ps1 scripts/compact-graphs.ps1; do
        grep -q 'local-stack.ps1' "$mcp/$f" || { ok=0; echo "$f does not load local-stack.ps1" >&2; }
        if grep -qE "mcp-server_mcp-net|http://omnigraph-server" "$mcp/$f"; then ok=0; echo "$f carries a literal old name" >&2; fi
    done
    for f in omnigraph-setup/setup-sync.sh omnigraph-setup/setup-agent-memory.sh omnigraph-setup/client-setup.sh; do
        grep -q 'local-stack.sh' "$mcp/$f" || { ok=0; echo "$f does not source local-stack.sh" >&2; }
        if grep -qE "mcp-server_mcp-net|http://omnigraph-server" "$mcp/$f"; then ok=0; echo "$f carries a literal old name" >&2; fi
    done
    srv="$(sed -nE 's/^LOCAL_SERVER_CONTAINER=//p' "$mcp/local-stack.env")"
    net="$(sed -nE 's/^LOCAL_NET_DEFAULT=//p' "$mcp/local-stack.env")"
    json="$mcp/config/mcp-claude-code.json"
    grep -qF "OMNIGRAPH_NET:-$net}" "$json" || { ok=0; echo "$json: network default is not $net" >&2; }
    grep -qF "http://$srv:8080}" "$json" || { ok=0; echo "$json: URL default is not http://$srv:8080" >&2; }
    (( ok )) && pass || fail "the local stack's names are not held in one place"
fi
