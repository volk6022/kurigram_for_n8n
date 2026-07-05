# Kurigram for n8n — Telegram Fleet Orchestrator

Stateless task-queue system that drives a fleet of Telegram (MTProto) accounts safely:
per-account warmup, human pacing, geo/ASN gates, daily budgets, FloodWait handling and
proxy failover. The orchestrator lives in [`fleet_manager/`](fleet_manager).

- **Gateway** — FastAPI HTTP API (`app.main:app`) for onboarding accounts and enqueueing tasks.
- **Worker** — arq worker (`app.workers.arq_settings.WorkerSettings`) that executes tasks
  through each account's proxy, plus cron jobs (warmup driver, deferred re-enqueue).
- **State** — PostgreSQL (accounts/proxies/tasks/telemetry) + Redis (queue, rate limits).

## Recommended runtime: uv + pm2

- **[uv](https://docs.astral.sh/uv/) for dependency management & deploy.** It reads
  `pyproject.toml` / `uv.lock` and builds a reproducible virtualenv. `uv run` always uses
  that env, so there is no manual venv activation in scripts or process managers.
- **[pm2](https://pm2.keymetrics.io/) to run the processes.** It keeps the gateway and
  worker alive (autorestart), captures logs, and survives terminal/SSH/Claude sessions —
  the processes do **not** depend on the shell that started them. See
  [`ecosystem.config.js`](ecosystem.config.js).

## Prerequisites

- **64-bit Python 3.12+** (pinned via [`fleet_manager/.python-version`](fleet_manager/.python-version)).
  A 32-bit interpreter has no prebuilt wheels for the native crypto extension and will
  fail to install.
- **uv**, **Node.js + pm2** (`npm i -g pm2`), **Docker** (for Postgres + Redis).

> Fast MTProto crypto uses `tgcrypto`. kurigram imports it by that name, but the stock
> `TgCrypto` package has no recent-CPython/Windows wheels (needs a C compiler). This repo
> depends on **`tgcrypto-pyrofork`** instead, which ships prebuilt wheels and installs as
> the same `tgcrypto` module. Without it MTProto is too slow and connections time out.

## Setup

```bash
cd fleet_manager

# 1. Dependencies (creates/uses .venv from the lockfile). For the tdata import script,
#    add `--extra import-tools`; for tests, `--extra dev`.
uv sync

# 2. Config — copy and edit. DATABASE_URL must point at the Postgres below; GeoIP paths
#    may be left empty (proxy country is then read from the provider login hint).
cp .env.example .env

# 3. Postgres (:5434) + Redis (:6379)
docker compose up -d postgres redis

# 4. Schema
uv run alembic upgrade head
```

`.env` essentials:

```ini
DATABASE_URL=postgresql+asyncpg://fleet_user:fleet_password@localhost:5434/fleet_db
REDIS_URL=redis://localhost:6379
API_KEY=change_me_in_production
N8N_SYSTEM_WEBHOOK_URL=http://localhost:5678/webhook/fleet
GEOIP_CITY_DB_PATH=
GEOIP_ASN_DB_PATH=
```

> The full `docker compose up` (gateway/worker in Docker) bind-mounts GeoLite2 `.mmdb`
> files. If you don't have them, run only `postgres`+`redis` in Docker and run the app
> with uv + pm2 as below (GeoIP is optional).

## Importing accounts

Each account needs a kurigram **session string**, an **api_id/api_hash**, a device
**fingerprint**, and a **proxy** whose exit country matches the phone's country (geo
coherence is enforced — a mismatch is rejected).

Two ways in:

- **API** — `POST /v1/accounts/` (see [`app/api/v1/accounts.py`](fleet_manager/app/api/v1/accounts.py)).
- **Bulk seed from existing sessions** — see
  [`scripts/seed_kz_accounts.py`](fleet_manager/scripts/seed_kz_accounts.py), which builds
  session strings straight from pyrogram `.session` SQLite files (no re-login; preserves
  the original auth key + api_id), preserves the seller-JSON device fingerprint, assigns a
  1:1 proxy, and inserts rows as `status=warmup`.

  ```bash
  PYTHONPATH=. uv run python scripts/seed_kz_accounts.py
  ```

Convert Telegram Desktop `tdata` into a session string with
[`scripts/tdata_to_session.py`](fleet_manager/scripts/tdata_to_session.py)
(`uv sync --extra import-tools` first). Validate a session+proxy without sending anything
with [`scripts/smoke_session.py`](fleet_manager/scripts/smoke_session.py) (`get_me` only).

## Proxies

Proxy URLs are used **as-is** — `http://<login>:<pass>@host:port` (also socks5). The exit
country is read from the provider login hint when GeoIP is absent: puls-proxy encodes it
as `…__cr.kz` / `…__cr.ru`, and sticky rotation as `…;sessttl.60` (IP rotates every 60 min).

**Auto port rotation on a bad IP.** Residential/sticky providers occasionally hand out a
dead exit IP — the connection just times out. On any transport-level error
(`ConnectionError`/`TimeoutError`/`OSError`/python-socks `ProxyError`) the worker swaps the
account's proxy to **another port in the sticky range** (same login ⇒ same exit country, so
geo stays valid) and re-runs the task after a short backoff. Tunables in `.env`:

```ini
PROXY_STICKY_PORT_MIN=11000
PROXY_STICKY_PORT_MAX=11019
PROXY_ROTATE_BACKOFF_SECONDS=20      # quick retry on a fresh port
PROXY_MAX_ROTATIONS=6                # rotations per cycle before…
PROXY_ROTATE_COOLDOWN_SECONDS=1800   # …a longer back-off (don't hammer a real outage)
```

Each rotation is recorded as a `proxy_rotate` telemetry event.

## Running with pm2

```bash
# from the repo root (after `uv sync` + alembic upgrade + docker compose up -d postgres redis)
pm2 start ecosystem.config.js     # starts fleet-gateway (:8010) + fleet-worker + fleet-watcher
pm2 status
pm2 logs fleet-worker
pm2 restart all      # / pm2 stop all / pm2 delete all
pm2 save             # persist the process list across reboots
```

`pm2 startup` (Linux/macOS) or `pm2-installer` (Windows) makes pm2 itself start on boot.

The worker's `warmup_tick` cron runs at startup and daily at 03:00 UTC: it advances each
warming account, promotes tiers when due, and enqueues one warmup action per account per
day (currently a non-outbound `get_me` touch). Accounts onboard as `warmup` and graduate to
`active` automatically.

Quick health check:

```bash
curl -H "X-API-Key: <API_KEY>" http://localhost:8010/v1/fleet/status
# {"accounts":{"warmup":2}}
# open http://localhost:8010/docs
```

## Tests

```bash
cd fleet_manager
uv run --extra dev pytest -m "not accelerated"      # normal run (needs Postgres + Redis)
```

`-m "not accelerated"` skips the ~3.5 real-hour virtual-week safety cycle; run that one
nightly with `TIME_SCALE=48 uv run --extra dev pytest -m accelerated`.
