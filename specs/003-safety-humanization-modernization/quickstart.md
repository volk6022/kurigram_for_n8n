# Quickstart: Running the accelerated safety cycle

**Feature**: `003-safety-humanization-modernization`

This feature lets you verify the **entire ban-safety cycle by elapsed time, safely**
(no real Telegram). Time is compressed: **virtual 24 h = real 30 min** (`TIME_SCALE=48`),
so a full **virtual week = ~3.5 real hours**.

## Prerequisites

- Test-profile Postgres + Redis up (Docker), as for `002` integration tests.
- Fake-kurigram boundary available (no real session, no API keys).
- `pip install -e fleet_manager[dev]` (pytest, pytest-asyncio, respx).

## 1. Unit checks (seconds)

```bash
cd fleet_manager
pytest tests/unit/test_clock.py tests/unit/test_humanizer.py \
       tests/unit/test_budget_profiles.py tests/unit/test_redis_atomic.py \
       tests/unit/test_floodwait_escalation.py tests/unit/test_caches_bounded.py \
       tests/unit/test_retry_policy.py -q
```

These assert the time-scale math, humanizer ranges + typo injection, cap profiles,
atomic counter, FloodWait escalation, bounded caches, and unified retry — all at
small scale, in seconds.

## 2. Fast integration smoke (~1 minute)

```bash
TIME_SCALE=240 pytest tests/integration/test_accelerated_cycle.py -k smoke -q
# ~1 virtual day in <1 min: cap reset + one night boundary
TIME_SCALE=48  pytest tests/integration/test_gate_enforcement.py \
                      tests/integration/test_schedule_presence.py -q
```

## 3. Full virtual-week cycle (~3.5 real hours) — the primary deliverable

```bash
cd fleet_manager
TIME_SCALE=48 pytest -m accelerated tests/integration/test_accelerated_cycle.py -q
```

What it does:
- Spins up **≥3 virtual sessions** in distinct timezones (UTC+3 `cold_dm`, UTC+0
  `join_groups`, UTC−5 `reactions`), each with its own immutable fingerprint, 1:1
  proxy, and independent budget/schedule, all on the shared scaled clock.
- Runs **7 virtual days** while real time elapses ~3.5 h.
- Asserts, by elapsed time:
  - per-action **daily caps enforced and reset** each virtual midnight,
  - **no action during any account's night window**,
  - each account took **1–2 rest days** (none outbound on rest days),
  - **warmup tiers advance** on cumulative-day boundaries,
  - **anti-ring 48 h pair cooldown** honoured (~60 real min),
  - **FloodWait** deferral honoured and resumed.

Expected: green in ≤ 3.5 h with **zero real Telegram calls**. Telemetry
(per-account cap-hit / survival counts) is written under `reports/`.

## 4. Production sanity (no acceleration)

```bash
TIME_SCALE=1 pytest tests/unit/test_clock.py -q   # Clock is a no-op at scale 1
```

At `TIME_SCALE=1` the `Clock`/TTL/sleep layer is byte-for-byte equivalent to
wall-clock — the acceleration exists only for tests (SC-003).

## Tuning without code changes

All limits, schedule bounds, humanizer ranges, and aggregate budgets are
hot-reloadable config with code defaults (see `data-model.md`). Edit
`config/safety.yaml` and `POST /v1/admin/reload-safety` (or `SIGHUP`) — no restart,
no redeploy. Telegram anti-fraud evolves (decay_rate: fast); these are knobs, not constants.
