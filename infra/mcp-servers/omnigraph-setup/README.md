# Setup — Server & Clients

How to run the Omnigraph memory stack (the **server**) and connect **clients**
(your workstation, laptop, other agents), including offline use and automatic
sync.

## Roles

```
                         ┌──────────────────────────────────────┐
   coding.example.internal (SERVER) ── │ omnigraph-server + MinIO + viewer     │
   always-on            │ authoritative `main` branch           │
                         │ exposed: omnigraph.example.org     │
                         └──────────────────────────────────────┘
        ▲ HTTPS + bearer (online)          ▲ sync when online
        │                                  │
  ┌───────────────┐                 ┌──────────────────────────┐
  │ CLIENT online │                 │ CLIENT offline-capable   │
  │ MCP → central │                 │ local omnigraph + sync   │
  │ writes `main` │                 │ writes local `main`      │
  └───────────────┘                 └──────────────────────────┘
```

- **Server** = the single-source stack in
  `<site-repo>/mcp-servers/docker-compose.yml` on `coding.example.internal`. It owns
  the authoritative `main` branch.
- **Client, online** = points its `omnigraph` MCP straight at
  `https://omnigraph.example.org` with the bearer token and works on `main`.
  Nothing to sync — this is the smartest thing when connected.
- **Client, offline-capable** = runs a *local* copy of the stack and works on its
  local `main`; a sync timer reconciles with the server whenever the internet is
  back. See "Offline & sync" below.

## Server setup (coding.example.internal)

Already deployed. To (re)create:

```bash
cd <site-repo>/mcp-servers
cp .env.example .env         # fill MINIO_ROOT_PASSWORD + OMNIGRAPH_TOKEN (openssl rand -hex 32)
docker compose up -d
curl -fsS http://127.0.0.1:8080/healthz
```

Expose via OPNsense os-caddy (already in `server/network/opnsense/caddy.d/`):
`omnigraph.example.org` (API, bearer only) and `omnigraph-ui.example.org`
(viewer, Authelia).

## Two setup scripts — they fix different things

These are constantly confused, so: **the sync is not the bridge.** You usually want both.

| Script | Fixes | Reads | Symptom when missing |
|---|---|---|---|
| `setup-agent-memory.{ps1,sh}` | the **MCP bridge** your agent reads memory *through* | the environment + each repo's `.mcp.json` | agent has no memory, or reads the **wrong graph** |
| `setup-sync.{ps1,sh}` | the **timer** reconciling local ↔ central | `.env` next to it | local and central drift apart |

```powershell
.\setup-agent-memory.ps1 -Check    # diagnose, change nothing   (./setup-agent-memory.sh --check)
.\setup-agent-memory.ps1           # fix what is fixable        (./setup-agent-memory.sh)
```

**Start here if memory looks broken or empty.** Every failure it repairs is *silent* — the
bridge starts, answers, and is simply wrong:

- a same-named `omnigraph` in `~/.claude.json` (**user scope**) overrides every repo's
  `.mcp.json`. One pinned to `graph_id: memory` on 2026-07-17 hid every project's graph; an
  agent read `memory`'s 2 Preferences, concluded `sibling-analysis-repo` (135 nodes, intact) had
  been **wiped**, and began rebuilding it into the globals-only graph.
- `OMNIGRAPH_TOKEN` unset → empty bearer → `missing bearer token`
- `OMNIGRAPH_NET` wrong → `fetch failed` (the network can **exist but be empty**, so
  `docker run` succeeds and only DNS quietly fails)
- `omnigraph-mcp:latest` not built → `pull access denied` (it is published to no registry)

It builds the image, removes the override (backing up `~/.claude.json` first), sets both env
vars — reading the token from `.env.shared` and the network from `docker inspect`, so
neither is typed or guessed — audits every sibling repo's `.mcp.json`, and finally **drives
the real bridge** and prints the row count per graph. `--check` exits non-zero if anything
is wrong, so it works in a health check. A `.mcp.json` belongs to its own repo, so those it
reports rather than edits.

## Setting up the sync

[`setup-sync.ps1`](setup-sync.ps1) (Windows) and [`setup-sync.sh`](setup-sync.sh)
(Linux/macOS/WSL) configure **and schedule** the sync in one command. They read
`OMNIGRAPH_TOKEN` from `../.env.shared`, detect the docker network from the **running**
the running local server container (`omnigraph-local`, or the older `omnigraph-server`), write `.env`, prove it with a dry run, and only then register the
Scheduled Task / systemd timer (default: every 5 minutes).

```powershell
.\setup-sync.ps1 -CentralUrl https://omnigraph.example.org -CentralToken <BEARER>
```
```bash
./setup-sync.sh --central-url https://omnigraph.example.org --central-token <BEARER>
```

Central's bearer is the one value that cannot be derived — it is a different secret from the
local token in `.env.shared`. Pass it once; it is remembered. Re-running is safe: existing
values win over derived ones, and a pre-flight rejects bad credentials **before** your `.env`
is touched. Full reference: [`SYNC-MANUAL.md`](SYNC-MANUAL.md).

## Client setup

Use [`client-setup.sh`](client-setup.sh):

```bash
# Online client (default): register the MCP against the central server.
./client-setup.sh --mode online \
  --url https://omnigraph.example.org --token <BEARER>

# Offline-capable client: bring up a local stack + install the sync timer.
./client-setup.sh --mode offline \
  --url https://omnigraph.example.org --token <BEARER>
```

Online mode just prints/creates the MCP registration (e.g. for Claude Code:
`claude mcp add ... omnigraph`, pointing `OMNIGRAPH_URL` at the central URL).

## Offline & sync (device branches, automatic merge)

**Goal:** agents never manage branches by hand. They always talk to one stable
local endpoint; the automation reconciles with the server.

**When online** there is nothing to do — the client uses the central `main`
directly (online mode). **When a client may go offline**, it runs a local stack
and [`omnigraph-sync.sh`](omnigraph-sync.sh) on a timer
([`omnigraph-sync.timer`](omnigraph-sync.timer)). Each run:

1. Probes the server (`/healthz`). Offline → exit quietly (agent keeps working
   on the local `main`).
2. Online → merges the device's changes onto the server under a per-device
   branch `device/<host>`, then merges that branch into `main`, then pulls
   `main` back to local. Node conflicts resolve by **slug-keyed upsert**
   (last-writer-wins per node); the merge is idempotent for nodes.

So agents write to local `main` and stay dumb about branches; the sync creates
`device/<host>`, merges, and reconciles automatically.

### Honest caveats

- **Edges are not slug-keyed**, so a naive cross-store `export → load --merge`
  can duplicate edges over repeated syncs. `omnigraph-sync.sh` therefore prefers
  Omnigraph's **native `branch merge`** (correct, de-duplicating) when both sides
  share a store, and de-duplicates edges by `(type,from,to)` on the export/merge
  path. For heavy multi-writer use, consider adding `@unique` to edge endpoints
  in `memory.pg` (a schema migration) so edge merges are truly idempotent.
- **True disconnected multi-writer** (two devices editing the same node offline)
  is last-writer-wins on reconnect. For review instead of auto-resolve, keep the
  `device/<host>` branch and merge it manually (visible in the viewer's branch
  nav). This is the escape hatch when automation shouldn't decide.
- **Storage sync alternative:** instead of a local server, mirror the MinIO
  bucket with `mc mirror` / bucket replication for a read cache. Do **not** point
  two live servers at one blindly-replicated bucket (Lance manifest conflicts).

### Sync helpers & the remote test

- [`omnigraph-sync.sh`](omnigraph-sync.sh) (Linux, `--network host`) and
  [`sync-windows.ps1`](sync-windows.ps1) (Docker Desktop: compose network +
  stdin, no `--network host`) run the reconcile with a **local backup first** and
  a **no-duplicates guarantee** — nodes dedupe by slug, edges are de-duplicated
  and verified via [`omnigraph_jsonl.py`](omnigraph_jsonl.py); the local pull is
  an `overwrite` of a deduped central export.
- `-DryRun` / `DRY_RUN=1` snapshots + verifies **both** sides without writing.
- Backups land in `omnigraph-setup/backups/local-main-<ts>.jsonl` (gitignored).
- The full production send/merge procedure — canary-first, the embedding
  reconciliation (standardize on CPU-capable `nomic-embed-text`), risks and
  rollback — is in
  REMOTE-SYNC-TEST-PLAN (retired agent-skills repo, history; see [SYNC-MANUAL.md](SYNC-MANUAL.md)).

See the [structured-memory skill](../../../.agents/skills/structured-memory/SKILL.md).

## Duplicate cleanup (server-side)

Duplicate nodes and edges on central are repaired by the server-side sweep, which is
kept in the owner's private infrastructure repository and runs there on a timer. A client
cannot remove duplicate edges: the fix needs a store reset on the server host. After a
cross-store merge leaves duplicate edges on central, the client sync's `verify` gate
correctly **refuses to pull** (protecting the clean local copy) until that sweep has run.
