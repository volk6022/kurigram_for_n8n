# Implementation Plan: Safety-Limit & Human-Behaviour Modernization

**Branch**: `claude/kurigram-modernization-spec-lnixpo` | **Date**: 2026-06-20 | **Spec**: [spec.md](./spec.md)
**Input**: Feature specification from `specs/003-safety-humanization-modernization/spec.md`

## Summary

Modernize `kurigram_for_n8n` by (1) building a `Clock`/time-scale abstraction that lets the entire ban-safety cycle be observed in compressed real time (virtual 24 h = real 30 min, 48×), (2) writing a time-accelerated integration suite that drives a virtual week across several fake sessions (~3.5 real h) with no real Telegram, and (3) closing the cross-repo audit defects: enforce the declared-but-unenforced anti-ring/ASN gates, port soverein's schedule (rest days, presence, DM-override) and micro-humanizer (reading/typing/scroll/jitter + typo injection), add mature/Premium cap profiles and api_id/subnet aggregate budgets, and harden the rate-limiter (atomic INCR+EXPIRE), FloodWait (300 s + escalation), caches (bounded), and retry (unified policy). **Tests precede code for every change** (Constitution VII). All ported values live in `data-model.md` — soverein source is not needed.

## Technical Context

**Language/Version**: Python 3.11+ (asyncio throughout)
**Primary Dependencies**: FastAPI, ARQ, SQLAlchemy (async), redis.asyncio, kurigram (faked at the test boundary), pydantic-settings, httpx/respx, pytest/pytest-asyncio
**Storage**: PostgreSQL (durable state, schedules, anti-ring pairs), Redis (rate counters, aggregate budgets, caches — all TTLs scaled)
**Testing**: pytest + pytest-asyncio; real Postgres+Redis test-profile services; fake-kurigram boundary; `respx` for webhooks; time-scaled `Clock`
**Target Platform**: Linux server (single host, 6 CPU / 10 GB RAM)
**Project Type**: Web service (`fleet_manager/`: FastAPI gateway + ARQ workers + watchers)
**Performance Goals**: Full-cycle integration test ≤ 3.5 real h at 48×; production behaviour unchanged at `TIME_SCALE=1`
**Constraints**: ≤ 300 watcher sessions; 2 ARQ workers; no real Telegram in tests; ≥ 80% coverage on `services/workers/watchers/api`
**Scale/Scope**: ≥ 3 virtual sessions in the canonical test; mechanisms must hold at fleet scale but the test cohort is small

## Constitution Check

*GATE: must pass before research; re-check after design.*

| Principle | Compliance |
|---|---|
| I. Stateless workers | Unchanged — `Clock`/budgets read state from PG/Redis at task start; no persistent sessions added. |
| II. Geo-coherence | **Strengthened** — FR-310 makes the datacenter-ASN block-list an enforced gate (was declared-only). |
| III. Fingerprint immutability | Unchanged — virtual sessions get immutable fingerprints; no post-creation mutation. |
| IV. Access-hash isolation | Unchanged — no change to `peer_access_hashes`. |
| V. Rate-limit & adaptive warmup | **Strengthened** — atomic counters (FR-350), enforced anti-ring (FR-311), adaptive FloodWait (FR-351), mature/Premium profiles (FR-340/341), aggregates (FR-342). Warmup *day* schedule unchanged (C-2). |
| VI. Proxy 1:1 | Unchanged — per-subnet aggregate is an *additional* budget axis, not a relaxation of 1:1. |
| VII. Test-First (TDD) | **Central** — FR-360 mandates test-before-code per FR; integration tests use real PG/Redis and only fake the TG+webhook boundaries (FR-305). |

**No violations.** One area to watch (Complexity Tracking): the `Clock` indirection must be a true no-op at `TIME_SCALE=1` so it never alters production timing.

## Project Structure

### Documentation (this feature)

```text
specs/003-safety-humanization-modernization/
├── plan.md              # this file
├── spec.md              # feature spec (user stories, FRs, SCs)
├── research.md          # design decisions (clock model, gate wiring, port strategy)
├── data-model.md        # AUTHORITATIVE ported parameters (no soverein needed)
├── quickstart.md        # how to run the 3.5 h accelerated cycle + unit checks
├── contracts/
│   ├── clock-and-budgets.md   # Clock + budget/aggregate internal contracts
│   └── humanizer-and-schedule.md # humanizer + schedule config contracts
├── checklists/
│   └── requirements.md  # spec-quality checklist
└── tasks.md             # ordered, test-first task list
```

### Source Code (repository root — `fleet_manager/`)

```text
fleet_manager/
├── app/
│   ├── core/
│   │   ├── clock.py                 # NEW — Clock/time-scale (FR-300/301/302)
│   │   ├── safety_defaults.py       # +cap profiles (mature), premium ceilings
│   │   ├── safety_config.py         # +profiles/humanizer/schedule hot-reload
│   │   ├── humanizer_config.py      # NEW — Pydantic humanizer/schedule defaults (FR-332)
│   │   └── retry.py                 # NEW — unified RetryPolicy (FR-353)
│   ├── services/
│   │   ├── humanizer.py             # REWRITE — ported jitter + typo injection (FR-330/331/333)
│   │   ├── schedule_service.py      # NEW — weekly schedule, rest days, presence, DM-override (FR-320-323)
│   │   ├── working_hours.py         # reads Clock; delegates to schedule_service
│   │   ├── warmup.py                # anti-ring cooldown read via Clock (FR-311)
│   │   ├── geo_match.py             # ASN block-list surfaced to prepare() gate (FR-310)
│   │   └── budget.py                # NEW — profile/premium/aggregate budgets (FR-340-342)
│   ├── db/
│   │   └── redis_client.py          # atomic INCR+EXPIRE Lua; scaled TTLs (FR-301/350)
│   └── workers/
│       └── base_task.py             # prepare() gates: ASN + anti-ring; budget+clock wiring
└── tests/
    ├── conftest.py                  # +scaled Clock fixture, virtual-session factory (FR-303)
    ├── integration/
    │   ├── test_accelerated_cycle.py   # FULL virtual-week cohort test (FR-304) 🎯
    │   ├── test_gate_enforcement.py     # ASN + anti-ring enforced (FR-310-312)
    │   └── test_schedule_presence.py    # nightly/weekly/DM-override (FR-320-323)
    └── unit/
        ├── test_clock.py                # FR-300/301/302
        ├── test_humanizer.py            # FR-330/331/333
        ├── test_budget_profiles.py      # FR-340/341/342
        ├── test_redis_atomic.py         # FR-350
        ├── test_floodwait_escalation.py # FR-351
        ├── test_caches_bounded.py       # FR-352
        └── test_retry_policy.py         # FR-353
```

**Structure Decision**: Single web-service tree under `fleet_manager/` (matches `001`/`002`). New cross-cutting concerns (`clock.py`, `budget.py`, `retry.py`, `humanizer_config.py`, `schedule_service.py`) are added; existing modules are edited to read through them.

## Phasing (maps user stories → milestones)

| Phase | Stories | Exit criterion |
|---|---|---|
| **P-A Enabler** | US1 | `Clock` works; virtual-session factory yields N independent fake sessions; no-op at scale 1. |
| **P-B Primary** | US2 | Full virtual-week cohort test green in ≤ 3.5 real h (caps+reset, night, rest days, warmup, anti-ring, FloodWait). |
| **P-C Gates** | US3 | ASN + anti-ring enforced in `prepare()`; coverage test fails if a guard is removed. |
| **P-D Behaviour** | US4, US5 | Schedule (rest/presence/DM-override) + ported humanizer with typo injection, config-defaulted. |
| **P-E Capacity** | US6 | Mature/Premium profiles + api_id/subnet aggregates enforced. |
| **P-F Hardening** | US7 | Atomic counter, FloodWait escalation, bounded caches, unified retry. |

US1→US2 are the spine; US3 can land in parallel with US2's gates. US4/US5/US6/US7 are independently shippable once US1 exists.

## Complexity Tracking

| Decision | Why needed | Simpler alternative rejected because |
|---|---|---|
| `Clock` indirection on every time read/TTL/sleep | Only way to observe the real cycle by elapsed time safely (owner mandate) | A mocked/frozen clock would not "verify by time" and would not exercise schedulers in real compressed time. |
| Aggregate budgets (api_id, /24) in addition to per-account | Cascading-ban axes are real (KB) and currently unguarded | Per-account-only leaves api_id/subnet cascades unbounded (audit defect #6). |
| Rewrite (not patch) of `humanizer.py` | Linear `0.1 s/char` is itself a bot signal (audit) | Patching keeps the linear model as a latent call path (FR-333 forbids). |
