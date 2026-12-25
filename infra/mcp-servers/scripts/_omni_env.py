"""Detect the live Omnigraph stack's docker wiring, so scripts work on any host.

The names of the local (offline-profile) stack live in one place, `../local-stack.env`:
server container `omnigraph-local`, network `mcp-client_client-net`. Older local stacks
ran the container as `omnigraph-server`; that name is looked up second, so such a machine
keeps working. The network is always taken from `docker inspect`, never assumed, because
it differs per host (a central stack runs under another compose project and network). A
`docker volume rm` aimed at a bind mount is a silent no-op that leaves the store intact,
so the MinIO store's *type* is detected too.

Explicit flags/env always win over detection. Nothing here mutates anything —
`docker inspect` only.
"""

import os
import subprocess

_NAMES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "local-stack.env")


def _load_names(path: str = _NAMES_FILE) -> dict:
    """KEY=VALUE pairs of local-stack.env; an environment variable of the same name wins."""
    names = {}
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.split("#", 1)[0].strip()
                if "=" in line:
                    k, v = line.split("=", 1)
                    names[k.strip()] = v.strip()
    except OSError:
        pass
    for k in list(names):
        names[k] = os.environ.get(k) or names[k]
    return names


_N = _load_names()
LOCAL_SERVER = _N.get("LOCAL_SERVER_CONTAINER", "omnigraph-local")
LEGACY_SERVER = _N.get("LOCAL_SERVER_LEGACY_CONTAINER", "omnigraph-server")
LOCAL_NET = _N.get("LOCAL_NET_DEFAULT", "mcp-client_client-net")
LOCAL_MINIO = _N.get("LOCAL_MINIO_CONTAINER", "omnigraph-local-minio")
LEGACY_MINIO = _N.get("LOCAL_MINIO_LEGACY_CONTAINER", "omnigraph-minio")
LOCAL_MINIO_VOLUME = "mcp-client_omnigraph_local_minio"

DEFAULT_SITE_ENV = "~/.config/autoos/site.env"


def site_env(name: str, default: str | None = None, path: str | None = None) -> str | None:
    """A site-specific value, resolved first-hit-wins: environment, then `path`
    (default `~/.config/autoos/site.env`), then `default`.

    The file is KEY=VALUE lines (blank/# lines ignored, whitespace trimmed, one pair of
    matching surrounding quotes stripped). A missing file is not an error. Values are
    returned exactly as written — expansion is the caller's business.
    """
    if name in os.environ:
        return os.environ[name]
    if path is None:
        path = DEFAULT_SITE_ENV
    try:
        with open(os.path.expanduser(path), encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                if key.strip() != name:
                    continue
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                    value = value[1:-1]
                return value
    except OSError:
        pass
    return default


def _inspect(container: str, fmt: str) -> str | None:
    """`docker inspect` one container, or None if docker/the container is absent."""
    try:
        r = subprocess.run(["docker", "inspect", container, "--format", fmt],
                           capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def detect_server(default_net: str = LOCAL_NET, containers=None):
    """(container name, network, found): the first of the current name, then the legacy
    name, that docker knows; the network is the one docker reports for it. When neither
    runs here, the current name and `default_net` come back with found=False."""
    for name in (containers or (LOCAL_SERVER, LEGACY_SERVER)):
        out = _inspect(name, "{{range $n,$_ := .NetworkSettings.Networks}}{{$n}} {{end}}")
        nets = out.split() if out else []
        if nets:
            return (name, nets[0], True)
    return ((containers or (LOCAL_SERVER,))[0], default_net, False)


def detect_network(default: str = LOCAL_NET, container: str | None = None) -> str:
    """The docker network the live local omnigraph server is attached to (container
    names tried: the current one, then the legacy one; or just `container` if given).

    Returns `default` when no such container is on this host.
    """
    return detect_server(default, (container,) if container else None)[1]


def detect_minio_store(container: str | None = None, dest: str = "/data"):
    """How MinIO's data dir is backed: ('bind', <host path>) or ('volume', <name>).

    Returns (None, None) when the container isn't on this host — callers should then
    keep their own default. Clearing a bind mount needs an `rm -rf` in a container;
    clearing a named volume needs `docker volume rm`. Using the wrong one silently
    does nothing, so the *type* matters as much as the value.
    """
    out = None
    for name in ((container,) if container else (LOCAL_MINIO, LEGACY_MINIO)):
        out = _inspect(name, "{{range .Mounts}}{{.Type}}|{{.Name}}|{{.Source}}|{{.Destination}}\n{{end}}")
        if out:
            break
    if not out:
        return (None, None)
    for line in out.splitlines():
        parts = line.split("|")
        if len(parts) < 4 or parts[3].strip() != dest:
            continue
        mtype, name, source = parts[0].strip(), parts[1].strip(), parts[2].strip()
        if mtype == "bind":
            return ("bind", source)
        return ("volume", name or source)
    return (None, None)


def describe(network: str, minio_kind: str | None, minio_val: str | None) -> str:
    """One-line provenance for logs — say what was detected vs assumed."""
    store = f"{minio_kind}={minio_val}" if minio_kind else "minio=<not detected>"
    return f"network={network} {store}"


if __name__ == "__main__":  # quick probe: python scripts/_omni_env.py
    net = detect_network()
    kind, val = detect_minio_store()
    print(describe(net, kind, val))
