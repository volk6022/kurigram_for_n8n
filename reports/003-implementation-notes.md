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
62 passed, 2 skipped   (skips = kurigram-only FloodWait fallback asserts)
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

- **Worker-path weekly schedule persistence is NOT yet wired.** `ScheduleService`
  (rest days / presence / DM-override) is complete and unit-tested and is consumed by
  the harness; the stateless worker still gates off the existing flat `work_start/
  work_end` window in `working_hours.py` (now Clock-aware via `base_task._now()`, so it
  compresses under `TIME_SCALE`). Persisting a per-account `WeeklySchedule` to Postgres
  (a new table + Alembic migration) so workers use the rich schedule is the one
  remaining follow-up — it was left out here because the migration cannot be validated
  in this sandbox (no Postgres) and an unverified schema change is riskier than the value.
- TLS JA3/JA4 remains explicitly out of scope / backlog per the spec.

## Notes for review

- `Clock` is a strict no-op at `TIME_SCALE=1` (SC-003) — production timing is unchanged.
- The ASN gate uses a numeric block-list (`DATACENTER_ASN_NUMBERS`) because the `Proxy`
  model stores `asn` as an int; the org-string `DATACENTER_ASNS` set was unenforceable
  at dispatch (the audit's "declared but unenforced" defect).
- Anti-ring cooldown now filters on `WarmupCrossPair.cooldown_until` written in *virtual*
  time, so it compresses under acceleration (the old `created_at` wall-clock window did not).
