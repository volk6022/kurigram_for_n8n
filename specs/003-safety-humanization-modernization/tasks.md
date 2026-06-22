# Tasks: Safety-Limit & Human-Behaviour Modernization

**Input**: `specs/003-safety-humanization-modernization/` (spec.md, plan.md, research.md, data-model.md, contracts/)
**Branch**: `claude/kurigram-modernization-spec-lnixpo`

**TEST-FIRST IS MANDATORY (Constitution VII, FR-360).** For every story, the `[TEST]` task is written, committed, and **observed failing (red)** before its `[IMPL]` task. A reviewer MUST be able to see, in commit history, the failing test commit preceding the implementing commit. Do **not** reference soverein source in any task — all values come from `data-model.md` (FR-361).

## Format: `[ID] [P?] [Story] Description`
- **[P]** = parallelizable (different files, no dependency).
- **[TEST]/[IMPL]** = red test vs implementation; within a story `[TEST]` always precedes `[IMPL]`.

---

## Phase 1: Setup

- [ ] T001 Add test-profile Docker Postgres+Redis wiring confirmation and a `pytest` marker `accelerated` (long, 3.5 h) separate from `unit`/`integration` (so CI can schedule the full cycle nightly). Files: `fleet_manager/pyproject.toml`/`pytest.ini`, `tests/conftest.py`.
- [ ] T002 [P] Add `respx` + `pytest-asyncio` config sanity check; confirm fake-kurigram boundary from `002` is importable in a fixture.

## Phase 2: Foundational — US1 Clock & virtual-session harness (ENABLER, blocks all)

- [ ] T010 [TEST][US1] `tests/unit/test_clock.py`: assert `now()` advances ~48× over a real 2 s sleep at scale 48; assert `scaled_ttl(86400)==1800`, `scaled_ttl(300)==6`, floor `max(1,…)`; assert scale 1 is a no-op (`now()≈datetime.now`, `scaled_ttl(b)==b`). (FR-300/301/302, SC-003)
- [ ] T011 [IMPL][US1] `app/core/clock.py` per `contracts/clock-and-budgets.md`. Inject into app state + ARQ worker `ctx` + watcher startup.
- [ ] T012 [TEST][US1] `tests/integration/conftest.py`: a `virtual_session_factory(n, timezones, use_cases)` test that builds N fake accounts (distinct fingerprint, 1:1 proxy, distinct `proxy_tz_offset`, independent budgets/schedule) on the shared scaled clock; assert independence (mutating one budget doesn't affect another). (FR-303)
- [ ] T013 [IMPL][US1] Implement the factory + scaled-`Clock` fixture; wire `redis_client` TTLs and `humanizer` sleeps to read the injected clock (no behaviour yet beyond plumbing).
- [ ] T014 [IMPL][US1] CI guard test/script: grep safety modules for raw `datetime.now(`/`asyncio.sleep(`/unscaled `setex(` and fail if found (enforces R2 invariant).

## Phase 3: US2 — Full-cycle accelerated integration test (PRIMARY DELIVERABLE)

> Written test-first against US1 + the still-to-be-hardened safety paths; as US3–US7 land, this test goes green. It is the acceptance test for the whole feature.

- [ ] T020 [TEST][US2] `tests/integration/test_accelerated_cycle.py` (marker `accelerated`): ≥3 virtual sessions (UTC+3 `cold_dm`, UTC+0 `join_groups`, UTC−5 `reactions`) at `TIME_SCALE=48`, run one virtual week (~3.5 real h). Assert: (a) daily caps enforced and reset each virtual midnight (sc1); (b) zero actions during each account's night window (sc2); (c) each account took 1–2 rest days, none outbound on rest days (sc3); (d) per-account window offset by its tz (sc4); (e) warmup `fresh→…→ready` on cumulative-day boundaries (sc5); (f) `FloodWait(N)` deferral honoured and resumed (sc6). No real Telegram; only kurigram+webhook faked. (FR-304/305, SC-001)
- [ ] T021 [TEST][US2][P] A fast (`integration`, scale higher e.g. 240×) smoke variant of T020 running ~1 virtual day in <1 min for PR CI, asserting cap-reset + one night boundary only (keeps the 3.5 h test nightly-only).

*(T020 stays red until Phases 4–8 land; that is expected and correct under TDD.)*

## Phase 4: US3 — Enforce ASN & anti-ring gates

- [ ] T030 [TEST][US3] `tests/integration/test_gate_enforcement.py`: account on datacenter-ASN proxy → account-facing action rejected, account `sleeping`, webhook fired; non-account read unaffected (sc1). (FR-310)
- [ ] T031 [TEST][US3] Same file: pair (A,B) messaged <48 virtual h ago → next A↔B warmup deferred; (A,C) allowed (sc2); ring-closing edge rejected, tree allowed (sc3). (FR-311)
- [ ] T032 [TEST][US3] Gate-coverage test: spy/counter proves `prepare()` consulted both the ASN block-list and the anti-ring cooldown; removing either guard makes this test fail (sc4, SC-002). (FR-312)
- [ ] T033 [IMPL][US3] Wire ASN block-list gate into `base_task.prepare()` (reject→sleeping→webhook; exempt reads). Surface block-list from `geo_match`.
- [ ] T034 [IMPL][US3] Move anti-ring cooldown from doc to enforced check in `warmup.py` cross-message path, reading `Clock.now()`; BFS cycle rejection.

## Phase 5: US4 — Schedule, presence, DM-override

- [ ] T040 [TEST][US4] `tests/integration/test_schedule_presence.py`: `generate_weekly` yields 1 mandatory + ~30% second rest day, windows in bounds @15-min (sc1); `should_be_active` false at night/rest, true in-window via tz (sc2); inbound DM opens 20 virtual-min override (sc3); weekly regeneration + bounded cache (sc4). (FR-320-323)
- [ ] T041 [IMPL][US4] `app/services/schedule_service.py` per contract; `ScheduleConfig` defaults from `data-model.md` §3.
- [ ] T042 [IMPL][US4] `working_hours.WorkingHoursGuard.check` delegates to `should_be_active`/`next_open`; presence exposed; reuse existing defer path in `base_task`.

## Phase 6: US5 — Humanizer rewrite + typo injection

- [ ] T050 [TEST][US5] `tests/unit/test_humanizer.py` (seeded): each primitive within `data-model.md` §4 ranges; `typing_delay` 200-char → `TypingTrace` shows 1–3% typos+backspace and non-constant inter-key intervals (sc2); `random_pause` weights within tolerance (sc5); all delays scale with `TIME_SCALE`; missing-config → defaults, no crash (sc4). (FR-330/331/332/333)
- [ ] T051 [IMPL][US5] `app/core/humanizer_config.py` (Pydantic defaults) + rewrite `app/services/humanizer.py` per contract; sleeps via `Clock.sleep`.
- [ ] T052 [IMPL][US5] Replace every call site of the old linear `typing_simulation`; assert (test) no `0.1`-per-char path remains (FR-333). Wire humanizer config into `safety_config` hot-reload.

## Phase 7: US6 — Mature/Premium profiles & aggregate budgets

- [ ] T060 [TEST][US6] `tests/unit/test_budget_profiles.py`: `conservative`==current defaults; `mature` reactions∈[150,250], joins∈[20,40] (sc1); `is_premium` doubles caps, clamped to KB ceiling (sc2); api_id aggregate saturates across accounts → defer despite per-account headroom (sc3); /24 subnet aggregate (sc4); stricter-of wins. (FR-340/341/342)
- [ ] T061 [IMPL][US6] `mature` profile + premium ceilings in `safety_defaults.py`; `app/services/budget.py` (`check_and_consume`) per contract, atomic multi-counter consume.
- [ ] T062 [IMPL][US6] Add `cap_profile`, `is_premium`, `api_id`, `proxy_subnet` resolution into `base_task` action path; replace direct per-action counter calls with `budget.check_and_consume`.

## Phase 8: US7 — Hardening

- [ ] T070 [TEST][US7] `tests/unit/test_redis_atomic.py`: 100 crash-injection trials between INCR and EXPIRE never leave a TTL-less counter (SC-004). (FR-350)
- [ ] T071 [IMPL][US7] Lua atomic `INCR`+`EXPIRE` in `redis_client.rate_limit_increment`; TTLs via `Clock.scaled_ttl`.
- [ ] T072 [TEST][US7][P] `tests/unit/test_floodwait_escalation.py`: unparseable FloodWait → 300 virtual s; 2nd within window → ×2 escalation (sc2). (FR-351)
- [ ] T073 [IMPL][US7] FloodWait fallback 300 s + per-account escalation window in `base_task`/`_tg_errors`.
- [ ] T074 [TEST][US7][P] `tests/unit/test_caches_bounded.py`: schedule cache TTL + dedup/engagement LRU bounds evict (sc3). (FR-352)
- [ ] T075 [IMPL][US7] Add TTL/LRU bounds to all in-memory caches per `data-model.md` §7.
- [ ] T076 [TEST][US7][P] `tests/unit/test_retry_policy.py`: all retry sites read one `RetryPolicy` (sc4). (FR-353)
- [ ] T077 [IMPL][US7] `app/core/retry.py` `RetryPolicy`; replace the scattered `retry=3` literals.

## Phase 9: Convergence & polish

- [ ] T080 Run the full accelerated cycle (T020) to green in ≤3.5 real h; capture telemetry (per-account survival/cap-hit counts) into `reports/`.
- [ ] T081 [P] Verify coverage ≥80% on `services/workers/watchers/api` (Constitution VII / SC-007).
- [ ] T082 [P] `quickstart.md` validated end-to-end; update `CLAUDE.md` "Recent Changes".
- [ ] T083 Re-run Constitution Check (plan.md) post-implementation; record any Complexity-Tracking exceptions.

## Dependency notes

- T010–T014 (US1) block everything.
- T020 (US2 acceptance) is authored early (red) and turns green as Phases 4–8 complete.
- US3, US4, US5, US6, US7 are independent of each other once US1 exists → their `[TEST]`/`[IMPL]` pairs can proceed in parallel across the phases (respecting test-before-impl within each pair).
- Within any story, `[IMPL]` MUST NOT be committed before its `[TEST]` is committed and observed failing.
