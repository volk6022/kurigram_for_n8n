# 003 Implementation Notes

Implementation of `specs/003-safety-humanization-modernization` against `fleet_manager/`.
Built test-first (Constitution VII): each module's unit test was written and observed
red before the code.

## What landed

| Spec | Module(s) | Tests | Runnable in CI sandbox? |
|---|---|---|---|
| US1 Clock (FR-300/301/302) | `app/core/clock.py` | `tests/unit/test_clock.py` | ✅ yes (6) |
| US5 Humanizer + typo (FR-330/331/332/333) | `app/core/humanizer_config.py`, `app/services/humanizer.py` (rewrite) | `tests/unit/test_humanizer.py` | ✅ yes (7) |
| US7 RetryPolicy (FR-353) | `app/core/retry.py` | `tests/unit/test_retry_policy.py` | ✅ yes (4) |
| US6 cap profiles/premium (FR-340/341/342) | `app/core/safety_defaults.py` (+profiles/ceilings), `app/core/safety_config.py`, `app/services/budget.py` | `tests/unit/test_budget_profiles.py` | ✅ yes (6) |
| US4 schedule/presence/DM-override (FR-320-323) | `app/services/schedule_service.py` | `tests/unit/test_schedule_service.py` | ✅ yes (6) |
| US3 ASN block-list (FR-310) | `app/services/geo_match.py` (`is_datacenter_asn`), `app/workers/base_task.py` (`prepare` gate) | `tests/unit/test_geo_asn_blocklist.py`, `tests/integration/test_gate_enforcement.py` | unit ✅ (3); integration needs PG+kurigram |
| US3 anti-ring cooldown via Clock (FR-311/312) | `app/services/warmup.py` (`select_cross_pair`/`schedule_cross_message`) | `tests/integration/test_gate_enforcement.py` | needs PG+kurigram |
| US7 atomic rate-limit + scaled TTL (FR-350/301) | `app/db/redis_client.py` (Lua INCR+EXPIRE, `rate_limit_peek`) | `tests/unit/test_redis_atomic.py` | needs Redis |
| US7 FloodWait 300s+escalation (FR-351) | `app/workers/_tg_errors.py`, `app/core/floodwait.py`, `app/workers/base_task.py` | `tests/unit/test_floodwait_escalation.py` | escalation math ✅; fallback needs kurigram |
| US2 full accelerated cycle (FR-303/304/305) | harness in test | `tests/integration/test_accelerated_cycle.py` | schedule-week part ✅; budget/week parts need Redis |

## Sandbox test result

```
68 passed, 2 skipped   (skips = kurigram-only FloodWait fallback asserts)
```

The sandbox has **no Redis, no Postgres, and cannot build kurigram (pyaes wheel fails)**,
and ships a broken `cryptography` that panics on `import redis`. So Redis/Postgres/
kurigram-dependent tests are not exercised here — they are written to skip honestly and
must be run on a host with the test-profile Docker services + kurigram installed:

```bash
cd fleet_manager
pip install -e .[dev]                  # brings in kurigram, respx, etc.
docker compose up -d postgres redis    # test-profile services
pytest tests/unit -q                                   # all unit (incl. redis_atomic, gates math)
pytest tests/integration/test_gate_enforcement.py -q   # ASN + anti-ring enforcement
pytest tests/integration/test_accelerated_cycle.py::test_budget_cap_and_reset_by_time -q
TIME_SCALE=48 pytest -m accelerated -q                 # the ~3.5h virtual-week run
```

## Deliberate scope boundary (honest)

- **Worker-path weekly schedule is now wired via a deterministic stub store (no DB).**
  `ScheduleService.deterministic_schedule` derives each account's weekly schedule (1-2
  rest days, nightly window honouring `work_start`/`work_end`, DM-override, presence) as
  a pure function of `(account.id, virtual week)`, so every stateless worker reaches the
  same schedule with no table and no migration. `WorkingHoursGuard.check()` — which
  `base_task.prepare()` already calls — delegates to the process-wide stub store
  (`get_schedule_service()`) for id-bearing accounts and keeps the original flat-window
  path for id-less mocks. Test/factory accounts (`work_start=0`/`work_end=24`) are
  treated as "always on, no rest days", so existing integration tests stay
  time-independent. Tests: `tests/unit/test_schedule_worker.py` (7).
  *Trade-off vs a DB table:* the schedule is reproducible across workers/restarts within
  a week by construction, but is not persisted — acceptable for the disposable-account
  research harness; swap `deterministic_schedule` for a persisted `WeeklySchedule` table
  later if cross-week audit history is ever needed.
- TLS JA3/JA4 remains explicitly out of scope / backlog per the spec.

## Notes for review

- `Clock` is a strict no-op at `TIME_SCALE=1` (SC-003) — production timing is unchanged.
- The ASN gate uses a numeric block-list (`DATACENTER_ASN_NUMBERS`) because the `Proxy`
  model stores `asn` as an int; the org-string `DATACENTER_ASNS` set was unenforceable
  at dispatch (the audit's "declared but unenforced" defect).
- Anti-ring cooldown now filters on `WarmupCrossPair.cooldown_until` written in *virtual*
  time, so it compresses under acceleration (the old `created_at` wall-clock window did not).

---

## Update 2026-06-22 — runtime wiring, telemetry, invariants (the "enforced" pass)

The first pass built and unit-tested every module but left two safety features defined
**but never called from the worker path** — the same "declared but unenforced" defect
class as the warmup gate. This pass wires them in, adds the FR-143 instrument, and
guards the time invariant. Run on a real host (PG :5434 + Redis :6379, kurigram
installed): **250 passed / 6 skipped / 0 failed** (`-m "not accelerated"`). Live
`get_me` re-confirmed alive against real Telegram via the puls proxy on the imported
tdata session.

### What changed

| Area | Was | Now |
|---|---|---|
| US6 budget (FR-340/341/342) | `budget.check_and_consume` defined, never called | wired into `base_task.run_task`: write actions consume per-account + api_id + /24-subnet budgets, stricter binds, defer at cap (`a23839c`) |
| US5 humanizer (FR-330-333) | `Humanizer` built + unit-tested, never called | `base_task._humanize_before` applies typing/reaction/inter-action delay through the Clock before the kurigram call; `HUMANIZE_ACTIONS` flag (default on; off in tests) (`f7970e1`) |
| FR-143 telemetry | unimplemented (the last red test) | `TelemetryEvent` table + `accounts.cohort/first_seen_at/banned_at` + idempotent migration `0002_telemetry` + `services/telemetry.py`; emits onboarded/action/flood/banned/warmup_tier (`00772b2`) |
| R2 invariant | `warmup.run_warmup_tick` advanced warmup_day on raw `datetime.now` | reads `get_clock().now()`; `tests/unit/test_time_invariant.py` now fails any safety module that reaches for raw `datetime.now(`/`asyncio.sleep(` (`9b73993`) |
| FR-352 caches | schedule LRU bounded but untested | `tests/unit/test_caches_bounded.py` proves cap + LRU eviction (`9b73993`) |

### Defects fixed while wiring

- `budget._aggregate_cap` floored at the per-account cap: for a single api_id/subnet
  member the `0.6×` fraction returned 12 < the account's own cap of 20, throttling a
  lone account below its individual budget. The aggregate now only bites for ≥2 members.
  (Surfaced by the first real-Redis run of `test_budget_cap_and_reset_by_time`.)
- Test double `_FakeArqRedis` gained `eval()` emulating the atomic rate-limit Lua — 003
  moved the counter to `INCR+EXPIRE` via `redis.eval`, which the fake didn't support.
- De-faked `test_s2_sc3_memory_threshold_graceful_restart`: extracted
  `watcher_process.memory_over_threshold()` so the test drives real production code
  instead of calling `sys.exit` itself and asserting it was called.

### Pipeline order now enforced in `base_task.run_task`

`prepare` gates (banned/sleeping/geo/datacenter-ASN/flood/working-hours) → strict
per-account FIFO advisory-lock claim → read/write daily-budget gate → human pacing →
kurigram call → telemetry. All behavioural time flows through `get_clock()`.

### Still out of scope / not wired (honest)

- TLS JA3/JA4 — backlog per spec.
- Telemetry `sleeping` (in `prepare()` geo/asn paths) and `survival_tick` are not yet
  emitted; reads get no humanizer delay (by design — read budget is their pacing).
- `test_full_virtual_week` (the ~3.5 real-h `accelerated` SC-001 run) was launched at
  `TIME_SCALE=48` to validate the budget+schedule cycle end-to-end; it builds its own
  `Clock` and is independent of the wiring above.
- Audit-flagged WEAK tests remain (e.g. mock-tautologies in
  `tests/unit/test_warmup_schedule.py`); not blocking, tracked for a later cleanup.
