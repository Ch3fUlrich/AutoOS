# shellcheck shell=bash
# local-stack.sh — sourced by the setup scripts: find the LOCAL Omnigraph stack.
#
# The names live in ../local-stack.env (one place). The container is looked up under its
# current name first, then under the legacy one, and the docker network always comes from
# `docker inspect` of whichever answers — never from a guess. Nothing here starts docker
# work other than `docker inspect`.
#
#   local_stack_detect   sets LS_NAME (container), LS_NET (network), LS_FOUND (1/0)
#   local_stack_url      prints the API URL a CONTAINER on that network uses for the server
#                        (always the container name, never localhost: inside a container
#                        localhost is the container itself)

_ls_file="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../local-stack.env"
_ls_get() {  # an environment variable of the same name wins over the file
  local cur="${!1:-}"
  if [ -n "$cur" ]; then printf '%s' "$cur"; return; fi
  sed -nE "s/^[[:space:]]*$1[[:space:]]*=[[:space:]]*([^#[:space:]]*).*/\1/p" "$_ls_file" 2>/dev/null | tail -1 | tr -d '\r'
}
LS_CONTAINER="$(_ls_get LOCAL_SERVER_CONTAINER)"
LS_LEGACY="$(_ls_get LOCAL_SERVER_LEGACY_CONTAINER)"
LS_PORT="$(_ls_get LOCAL_SERVER_PORT)"
LS_NET_DEFAULT="$(_ls_get LOCAL_NET_DEFAULT)"
LS_NAME="$LS_CONTAINER"; LS_NET="$LS_NET_DEFAULT"; LS_FOUND=0

local_stack_detect() {
  LS_NAME="$LS_CONTAINER"; LS_NET="$LS_NET_DEFAULT"; LS_FOUND=0
  command -v docker >/dev/null 2>&1 || return 0
  local n net
  for n in "$LS_CONTAINER" "$LS_LEGACY"; do
    [ -n "$n" ] || continue
    net="$(docker inspect "$n" \
      --format '{{range $k,$v := .NetworkSettings.Networks}}{{$k}}{{"\n"}}{{end}}' 2>/dev/null \
      | sed '/^$/d' | head -1 || true)"
    if [ -n "$net" ]; then LS_NAME="$n"; LS_NET="$net"; LS_FOUND=1; return 0; fi
  done
  return 0
}

local_stack_url() { printf 'http://%s:%s' "$LS_NAME" "$LS_PORT"; }
