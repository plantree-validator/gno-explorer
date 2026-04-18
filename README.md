# gno-explorer

A modern, multi-network block explorer for [gno.land](https://gno.land) —
written entirely in Python (FastAPI + Jinja2), backed by Postgres, deployed
with Docker Compose, and configured by a single mounted YAML file.

![python 3.13](https://img.shields.io/badge/python-3.13-blue)
![docker](https://img.shields.io/badge/docker-compose-2496ED)
![license MIT](https://img.shields.io/badge/license-MIT-green)

---

## Features

- **Live consensus view** — height/round/step badge, proposer, validator grid (PV/PC columns) updating every second
- **Validators** — Active / Pending / Candidates / Removed tabs, monikers from the valopers registry, uptime % over the last 10 k blocks
- **Governance** — list + per-proposal voters split by YES/NO/ABSTAIN, vote via [Adena wallet](https://www.adena.app/) when you're a GovDAO member
- **Tokens** — every GRC20 in `gno.land/r/demo/defi/grc20reg`, including factory-minted variants
- **Realms** — render markdown, browse files with Go-syntax highlighting, call read-only functions inline (vm/qeval) or sign state-changing functions through Adena (MsgCall)
- **Accounts / Rich list / Stats / Mempool / Chain params** — first-class pages
- **Block + tx detail** — proper amino tx decoder, success/gas, events
- **Universal search** — block height · tx hash · `g1…` address · realm path
- **JSON API** — every page has `/api/*` mirror; OpenAPI at `/api/docs`
- **WebSocket live feed** on the dashboard with auto-reload fallback
- **Wallet integration** — Adena connect, copy address, send/sign txs
- Multi-network selector in the sidebar; switch chains without reloading state

---

## TL;DR — running locally with Docker Compose

```bash
git clone https://github.com/plantree-validator/gno-explorer.git
cd gno-explorer
cp .env.example .env                    # required step (see Configuration → .env)
docker compose up -d --build
open http://localhost:18080
```

> `.env` is **gitignored**. The repo only ships `.env.example` as a template;
> you create your own `.env` from it on first deploy and edit ports / DB
> credentials / indexer knobs to taste. If the file is missing, compose
> falls back to its `${VAR:-default}` values — the app will still boot but
> you'll be running with the placeholder Postgres credentials and the
> defaults below.

The first run builds the image (~2 min) and starts three containers: Postgres,
the indexer, and the FastAPI web service. The indexer needs a few minutes to
fill its first batch of data; the dashboard shows a per-network "Indexer:
#NNN / #NNN" status with a `lag` pill so you can tell when it's caught up.

---

## Prerequisites

- **Docker** ≥ 24 with Compose v2 (`docker compose`, not `docker-compose`)
- Outbound HTTPS to the chains you configure (default: `rpc.gno.land`,
  `rpc.test11.testnets.gno.land`, `rpc.staging.gno.land`)
- Optional: a domain + reverse proxy if you want to expose the explorer
  publicly

For a minimum-touch deploy you do **not** need Python installed; the image
is self-contained.

---

## Pre-built images (GitHub Container Registry)

Every push to `main` builds a multi-arch (amd64 + arm64) image and pushes it
to GHCR. Two ways to use it:

### A — deploy without cloning the source

The repo includes a self-contained `docker-compose.ghcr.yml` that pulls the
image directly. You only need three files on the server: this compose file,
`.env`, and `config/networks.yaml`. No git clone needed.

```bash
mkdir gno-explorer && cd gno-explorer

# Pull the three files we need
curl -O https://raw.githubusercontent.com/plantree-validator/gno-explorer/main/docker-compose.ghcr.yml
curl -O https://raw.githubusercontent.com/plantree-validator/gno-explorer/main/.env.example
mkdir -p config
curl -o config/networks.yaml https://raw.githubusercontent.com/plantree-validator/gno-explorer/main/config/networks.yaml

# Set up env (always copy the example, never commit your .env)
cp .env.example .env
$EDITOR .env       # at minimum: change POSTGRES_PASSWORD

docker compose -f docker-compose.ghcr.yml pull
docker compose -f docker-compose.ghcr.yml up -d
open http://localhost:18080
```

Pin a specific image by setting `EXPLORER_IMAGE` in `.env`:

```ini
EXPLORER_IMAGE=ghcr.io/plantree-validator/gno-explorer:v1.2.3      # version tag
EXPLORER_IMAGE=ghcr.io/plantree-validator/gno-explorer:sha-abc1234 # commit SHA
EXPLORER_PULL_POLICY=missing                                       # don't always pull
```

Update with `docker compose -f docker-compose.ghcr.yml pull && docker compose -f docker-compose.ghcr.yml up -d`.

### B — keep the source checkout, just point at the image

If you've already cloned the repo, set `EXPLORER_IMAGE` in `.env` and the
default `docker-compose.yml` will use the GHCR image instead of building:

```bash
echo "EXPLORER_IMAGE=ghcr.io/plantree-validator/gno-explorer:latest" >> .env
docker compose pull
docker compose up -d
```

### Image tags published by the workflow

| tag                | when                              |
| ------------------ | --------------------------------- |
| `latest`           | every push to `main`              |
| `sha-<7-char-sha>` | every commit on `main`            |
| `vX.Y.Z` / `X.Y`   | when a `v*.*.*` git tag is pushed |

---

## Configuration

### `.env`

The repo ships `.env.example` as a template. **Always start by copying it
to `.env`** before anything else:

```bash
cp .env.example .env
$EDITOR .env       # change Postgres password, port, etc. as needed
```

`.env` is in `.gitignore` so your local secrets / port choice never end up
on the server / in CI. `docker compose` reads it automatically — no extra
flags needed. All keys are optional individually (`${VAR:-default}` is set
in `docker-compose.yml`), but you should at minimum override
`POSTGRES_PASSWORD` for any non-toy deploy.

```ini
# ---- Web ----
PORT=18080                            # host port; container always listens on 8080
BIND=127.0.0.1                        # 0.0.0.0 to expose on the LAN
CONFIG_FILE=./config/networks.yaml    # path on the host
CONFIG_PATH=/app/config/networks.yaml # path inside the container

# ---- Database ----
POSTGRES_USER=gno
POSTGRES_PASSWORD=gno
POSTGRES_DB=gno_explorer

# ---- Indexer ----
INDEXER_BACKFILL_BLOCKS=20000  # how many blocks to backfill on cold-start
INDEXER_BATCH_SIZE=50          # blocks per write
INDEXER_POLL_SECS=3            # poll interval when caught up
LOG_LEVEL=INFO

# ---- Optional ----
# EXPLORER_IMAGE=ghcr.io/<owner>/gno-explorer:latest
```

### `config/networks.yaml`

The mounted networks file. Add or remove gno.land networks here — the
sidebar's network switcher reflects the list.

```yaml
networks:
  - id: betanet # used in URLs: /betanet/...
    name: Gno.land Betanet # shown in the network dropdown
    chain_id: gnoland1
    rpc_url: https://rpc.gno.land # tm2 JSON-RPC endpoint
    ws_url: wss://rpc.gno.land/websocket
    bech32_prefix: g # "g" for gno.land
    denom: ugnot
    display_denom: GNOT
    decimals: 6
    default: true # which network the root `/` redirects to

  - id: test11
    name: Gno.land Testnet 11
    chain_id: test11
    rpc_url: https://rpc.test11.testnets.gno.land
    ws_url: wss://rpc.test11.testnets.gno.land/websocket
    # ...

  - id: staging
    name: Gno.land Staging
    chain_id: staging
    rpc_url: https://rpc.staging.gno.land
    ws_url: wss://rpc.staging.gno.land/websocket
    # ...

ui:
  site_name: Gno Explorer
  theme: auto # auto | light | dark
  refresh_seconds: 6 # default dashboard refresh interval
  recent_blocks: 12 # blocks shown on the dashboard
```

Per-network optional knobs (defaults shown):

```yaml
gov_realm: gno.land/r/gov/dao
gov_vote_func: MustVoteOnProposalSimple
gov_memberstore_realm: gno.land/r/gov/dao/v3/memberstore
users_realm: gno.land/r/sys/users
valopers_realm: gno.land/r/gnops/valopers
grc20_registry_realm: gno.land/r/demo/defi/grc20reg
```

After editing, `docker compose restart explorer indexer` to apply.

### Attaching a local / private gno node

```yaml
networks:
  - id: local
    name: Local devnet
    chain_id: dev
    rpc_url: http://host.docker.internal:26657
    default: true
```

### Putting it on a domain

The container speaks plain HTTP on `8080`. Front it with whatever you use
(Caddy, Traefik, Nginx, Cloudflare). Example Caddyfile:

```
gno-explorer.example.com {
    reverse_proxy 127.0.0.1:18080
}
```

Bind to localhost only by leaving `BIND=127.0.0.1` and let the proxy own the
external interface.

---

## Architecture

```
┌──────────────┐    ┌────────────────┐    ┌─────────────┐
│ explorer     │    │ indexer        │    │ postgres    │
│ FastAPI +    │    │ async block    │    │ persistent  │
│ Jinja2 + JS  │◄──►│ tailing        │◄──►│ volume      │
│ port 18080   │    │ background svc │    │ port 5432   │
└──────┬───────┘    └────────┬───────┘    └─────────────┘
       │ httpx               │ httpx
       ▼                     ▼
   ┌────────────────────────────────┐
   │       gno.land RPC nodes       │
   │ rpc.gno.land · test11 · staging│
   └────────────────────────────────┘
```

| service    | role                                                           |
| ---------- | -------------------------------------------------------------- |
| `postgres` | persistent storage (named volume `pgdata`)                     |
| `indexer`  | tails each configured network, writes blocks/txs/sigs/balances |
| `explorer` | FastAPI web service, reads from postgres (RPC fallback)        |

The web service runs in **RPC-only mode** automatically if Postgres is
unreachable — useful for read-only deployments without persistence.

---

## Operating

```bash
# update to the latest image
docker compose pull && docker compose up -d

# rebuild after editing source
docker compose up -d --build

# stop everything (keeps the DB volume)
docker compose down

# stop and wipe the indexed data
docker compose down -v

# tail logs
docker compose logs -f indexer

# open a psql shell
docker compose exec postgres psql -U gno -d gno_explorer
```

---

## JSON API

```
GET /api/networks
GET /api/{net}/status
GET /api/{net}/blocks/{height}
GET /api/{net}/tx/{hash}
GET /api/{net}/validators
GET /api/{net}/accounts/{addr}
GET /api/{net}/realms?prefix=gno.land/r
GET /api/{net}/realms/render?pkg_path=...&path=...
POST /api/{net}/realm_eval
GET /api/{net}/recent_txs?limit=25
GET /api/{net}/proposals
GET /api/{net}/proposals/{id}
GET /api/{net}/govdao/members
GET /api/{net}/tokens
GET /api/{net}/mempool
GET /api/{net}/consensus
GET /api/{net}/stats
```

Self-documented at `/api/docs`.

---

## Development

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
DISABLE_DB=1 pytest -q                   # 43 tests, no DB needed
CONFIG_PATH=config/networks.yaml uvicorn app.main:app --reload --port 18080
```

The test suite uses [respx](https://pypi.org/project/respx/) to mock the
RPC and runs the full app in RPC-only mode (no Postgres needed).

CI (`.github/workflows/docker.yml`) runs the same tests on every push and
publishes the image on `main` + version tags.

---

## Troubleshooting

| symptom                                      | fix                                                                                    |
| -------------------------------------------- | -------------------------------------------------------------------------------------- |
| dashboard sticks at "Indexer: #0"            | check `docker compose logs indexer` — usually an RPC URL typo or unreachable network   |
| browser shows stale CSS / JS after an update | hard-reload (Ctrl/Cmd + Shift + R)                                                     |
| wallet popover says "No wallet connected"    | install [Adena](https://www.adena.app/) and reload the page                            |
| consensus PV/PC bars stay grey               | the public RPC strips `votes` from `dump_consensus_state`; point at a self-hosted node |
| `permission denied` on the Postgres volume   | `docker compose down -v` then `up -d` to recreate it                                   |
| port 18080 already in use                    | set `PORT=` in `.env` to anything free                                                 |

---

## Security notes

- The container runs as a non-root user (uid 10001) under `tini`.
- `pkg_path` / `func` / `username` inputs to vm/qeval are validated and
  Go-string-escaped — see `app/formatters.py`.
- Strict CSP, X-Frame-Options DENY, X-Content-Type-Options nosniff,
  strict-origin-when-cross-origin Referrer-Policy on every response.
- Wallet keys never touch the server; Adena signs in the browser and the
  signed tx is broadcast directly to the chain.
- No write endpoints on the explorer — `broadcast_tx_*` is intentionally
  not proxied.

---

## License

MIT.
