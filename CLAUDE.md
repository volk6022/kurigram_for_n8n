# kurigram_for_n8n Development Guidelines

Auto-generated from all feature plans. Last updated: 2026-04-08

## Active Technologies

- Python 3.11+ (asyncio throughout) (001-fleet-orchestrator)

## Project Structure

```text
backend/
frontend/
tests/
```

## Commands

cd src [ONLY COMMANDS FOR ACTIVE TECHNOLOGIES][ONLY COMMANDS FOR ACTIVE TECHNOLOGIES] pytest [ONLY COMMANDS FOR ACTIVE TECHNOLOGIES][ONLY COMMANDS FOR ACTIVE TECHNOLOGIES] ruff check .

## Code Style

Python 3.11+ (asyncio throughout): Follow standard conventions

## Recent Changes

- 003-safety-humanization-modernization: time-scale Clock (virtual 24h = real 30min at
  TIME_SCALE=48), ported micro-humanizer + typo injection, weekly schedule/presence,
  mature/Premium cap profiles + api_id/subnet aggregate budgets, enforced datacenter-ASN
  & anti-ring gates, atomic Lua rate-limit, FloodWait 300s+escalation, unified RetryPolicy.
- 001-fleet-orchestrator: Added Python 3.11+ (asyncio throughout)

<!-- MANUAL ADDITIONS START -->

### 003 runtime wiring (the safety features are ENFORCED, not just defined)

The single worker path `app/workers/base_task.run_task` applies, in order: account
gates (`prepare`: banned/sleeping/geo/datacenter-ASN/flood/working-hours) → strict
per-account FIFO advisory-lock claim → read/write daily-budget gate
(`budget.check_and_consume`, per-account + api_id + /24-subnet, stricter binds) →
human pacing (`_humanize_before`, gated by `HUMANIZE_ACTIONS`) → the kurigram call →
telemetry. All behavioural time flows through `app/core/clock.get_clock()` so it
compresses under `TIME_SCALE` (R2 invariant, guarded by
`tests/unit/test_time_invariant.py`).

- `HUMANIZE_ACTIONS` (Settings, default **True**; tests set it off so the 60–300 s
  inter-action floor doesn't sleep real minutes at scale 1).
- `TelemetryEvent` (`app/services/telemetry.py`) is the research instrument
  (FR-143): onboarded/action/flood/banned/warmup_tier, plus `accounts.first_seen_at`/
  `banned_at`/`cohort` for survival analysis. No message content / no PII.

### Running the test suite on a host (PG + Redis required)

```bash
cd fleet_manager
docker compose up -d postgres redis            # postgres on :5434, redis on :6379
# create the test DB once: docker exec <pg> psql -U fleet_user -d fleet_db -c "CREATE DATABASE fleet_test;"
DATABASE_URL=postgresql+asyncpg://fleet_user:fleet_password@localhost:5434/fleet_test \
  REDIS_URL=redis://localhost:6379 API_KEY=change_me_in_production \
  uv run pytest tests/ -m "not accelerated"     # MUST exclude accelerated (see below)
```

`-m "not accelerated"` is mandatory for normal runs: `test_full_virtual_week` is the
canonical ~3.5 **real-hour** cycle (`TIME_SCALE=48`); run it alone, nightly:
`TIME_SCALE=48 uv run pytest -m accelerated`. The conftest builds the schema with
`alembic upgrade head`; reset `fleet_test`'s public schema between runs so onboarding
rows don't collide.

<!-- MANUAL ADDITIONS END -->
