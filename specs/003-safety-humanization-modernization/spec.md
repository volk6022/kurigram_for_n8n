# Feature Specification: Safety-Limit & Human-Behaviour Modernization (with time-accelerated integration testing)

**Feature Branch**: `claude/kurigram-modernization-spec-lnixpo` (spec dir `003-safety-humanization-modernization`)
**Created**: 2026-06-20
**Status**: Draft
**Input**: Owner goal — modernize `kurigram_for_n8n` (the from-scratch successor of the archived `soverein_v2`) by (a) closing the limit/anti-ban defects found in the cross-repo audit and (b) porting `soverein_v2`'s proven micro-humanization and schedule mechanisms — **without depending on soverein source code at implementation time**. Critique sources (own_knowledge_base, `wiki/tg-leadgen/`):
- `function-limits-cross-repo.md` — numeric audit of limits + §5 critique.
- `human-behavior-mechanisms-cross-repo.md` — human-emulation mechanisms audit + §7 critique.

## Context

`soverein_v2` is **archived and read-only**. It worked end-to-end but suffered integration problems, which is why the fleet was rebuilt from scratch as `kurigram_for_n8n` (`fleet_manager/`). Two assets of the old project remain valuable and are NOT yet fully present in the new one:

1. **Working limit machinery** — per-action daily caps, FloodWait handling, schedule with rest days, DM-override.
2. **Working human-like behaviour** — `jitter.py` (reading/typing/scroll/Poisson/burst/random-pause) and `schedule_service.py` (weekly schedule with 1–2 rest days, nightly working hours, presence).

This feature ports those mechanisms into `kurigram_for_n8n` and fixes the defects the audit found in **both** repos. Because soverein may be unavailable when this is implemented, **every concrete value, range, and weight needed to reimplement those mechanisms is captured in this spec and in `data-model.md` §"Ported parameters (authoritative)"**. No task in this feature may say "see soverein"; the spec is the single source of truth.

This spec extends — does not replace — the `001`/`002` architecture and the project Constitution (v1.1.0). Where this spec and an older one disagree on a concrete value, **this spec wins**, and the conflict is listed in §Clarifications.

> **soverein is out of scope for any change.** It is referenced only as the historical origin of ported parameters, which are reproduced here so its source is never needed.

## Purpose & Research Framing *(authoritative — read first)*

Consistent with `002`, this system is a **research harness, not a marketing product**: the goal is to study how an LLM-driven account behaves under realistic human constraints and **how long it survives**. Therefore:

- **Safety mechanisms must be real, enforced, and observable** — a *declared-but-unenforced* limit is the worst possible outcome (false sense of safety) and is explicitly treated as a defect here.
- **Limits and behaviour parameters are fast-decaying tuning knobs** (Telegram anti-fraud evolves). They MUST be hot-reloadable config with code defaults, never hardcoded at the point of use.
- **All accounts are disposable burners.** A ban is a research signal. This is why the safety cycle can — and MUST — be exercised by a test harness rather than only in production.

## The testing mandate *(authoritative — drives the whole feature)*

The owner's non-negotiable requirements for HOW this feature is built and verified:

1. **Test-first, always.** For every behaviour below, a failing automated test MUST be written and committed **before** the implementing code (Constitution Principle VII). This is restated per-FR and enforced in `tasks.md` ordering (every story's test task precedes its implementation task).

2. **Integration tests exercise the REAL safety cycle, without a real Telegram session.** Running a real anti-ban cycle against a live TG session is dangerous (bans, FloodWait, account loss), so the integration suite MUST:
   - drive the **real** limit/schedule/humanizer code paths (no mocking of the rate-limiter, schedule, warmup, or clock);
   - replace **only** the Telegram boundary with the existing fake-kurigram client and the webhook boundary with `respx`;
   - use **time compression** so that the full cycle is observed by *actual elapsed time* ("проверка временем"), not by an instantaneously mocked clock: **virtual 24 h = real 30 min** (a time-scale factor of **48×**).
   - At 48×, a full **virtual week (7 days) = real 3.5 h**, which is the target wall-clock budget for the full-cycle integration test.

3. **The full cycle, end to end, on multiple virtual sessions.** The integration test MUST create **several virtual sessions** (multiple fake accounts with distinct fingerprints/proxies/timezones), run them all concurrently for the 3.5 h virtual-week, and assert the complete limit machinery: per-action **daily caps and their reset at virtual midnight**, the **nightly schedule** (no actions during off-hours), the **weekly schedule** (1–2 rest days observed), warmup **tier day-transitions**, anti-ring **48 h pair cooldown**, and FloodWait deferral — all in compressed real time, with no real Telegram involved.

The enabling mechanism for (2)–(3) is a single injectable **Clock / time-scale** abstraction (US1): every wall-clock read, every Redis TTL, and every humanizer sleep in safety-relevant code MUST go through it, so one `TIME_SCALE` setting compresses the entire system uniformly.

---

## User Scenarios & Testing *(mandatory)*

### User Story 1 — Time-accelerated safety-test harness (Priority: P1) 🎯 ENABLER

A developer can run the entire ban-safety cycle in compressed real time against fake Telegram. A single `TIME_SCALE` setting makes virtual time pass faster uniformly: all wall-clock comparisons, Redis TTLs, and humanizer sleeps scale by the same factor, so a 7-day cycle completes in 3.5 real hours and the schedulers genuinely run (verified by elapsed time, not a frozen mock).

**Why this priority**: Nothing else in this feature can be *verified the way the owner requires* without it. It is the foundation every other story's acceptance test stands on.

**Independent Test**: Set `TIME_SCALE=48`, start the fleet against fake-kurigram, advance real time; assert that `Clock.now()` virtual time advances at ~48× real, that a counter written with a 24 h virtual TTL disappears after ~30 real minutes, and that a humanizer `inter_action` of virtual 300 s sleeps ~6.25 real seconds.

**Acceptance Scenarios**:

1. **Given** `TIME_SCALE=48`, **When** `Clock.now()` is read twice 60 real seconds apart, **Then** the virtual delta is ~48 min (within tolerance).
2. **Given** `TIME_SCALE=1` (production default), **When** any safety code reads time/TTL/sleep, **Then** behaviour is identical to wall-clock (the abstraction is a no-op in prod).
3. **Given** a daily-cap counter written via the budget API with the 24 h virtual TTL, **When** ~30 real minutes pass at 48×, **Then** the counter has expired (cap resets) — proven by elapsed time, not by mutating a mock.
4. **Given** the harness, **When** an integration test requests `N` virtual sessions, **Then** it gets `N` fake accounts with distinct fingerprints, proxies, timezones, and independent budgets/schedules, all driven by the same scaled clock.

---

### User Story 2 — Full-cycle limit & schedule integration test on virtual sessions (Priority: P1) 🎯 PRIMARY DELIVERABLE

The owner can run one integration test that, in ~3.5 real hours, exercises a virtual week across several throwaway accounts and proves the daily caps, nightly working-hours window, and weekly rest-day schedule all actually fire — with no real Telegram.

**Why this priority**: This *is* the deliverable the owner asked for: real verification of the limit/safety system by time, safely.

**Independent Test**: With `TIME_SCALE=48`, fake-kurigram, and ≥3 virtual sessions in different timezones, run the suite for one virtual week; assert daily caps hit and reset each virtual midnight, no action executes during any account's off-hours, each account takes 1–2 rest days, and warmup tiers advance on schedule.

**Acceptance Scenarios**:

1. **Given** a virtual `cold_dm` account at `ready` tier with `messages_per_day=20`, **When** the harness dispatches 25 message tasks within one virtual day, **Then** exactly 20 execute and 5 are deferred with `RATE_LIMITED`, and at the next virtual midnight the cap resets and deferred work runs.
2. **Given** an account with working hours 09:00–21:00 local, **When** virtual time crosses into the 21:00–09:00 night window, **Then** no action executes and queued tasks defer to the next local open; presence reflects offline at night.
3. **Given** a 7-virtual-day run, **When** the week completes (~3.5 real h), **Then** each account observed exactly 1 mandatory rest day plus a second rest day in ~30% of accounts, and on rest days zero outbound actions executed.
4. **Given** ≥3 virtual sessions in distinct timezones, **When** the week runs, **Then** each account's open/close window is offset by its own `proxy_tz_offset` (no global lockstep), demonstrating per-account independence.
5. **Given** a `join_groups` account starting at `fresh`, **When** 14 virtual days elapse, **Then** it transitions `fresh→basic→intermediate→ready` on the cumulative-day boundaries and only emits the actions gated for its current tier.
6. **Given** any virtual session, **When** the fake client raises `FloodWait(N)` (N in virtual seconds), **Then** the account enters `flood` until the scaled `flood_until`, no early retry occurs, and it resumes after the virtual wait — observed within the compressed run.

---

### User Story 3 — Enforce declared-but-unenforced safety gates (Priority: P1)

Two safety mechanisms are documented but never checked at runtime: the **anti-ring 48 h pair cooldown** and the **datacenter-ASN block-list**. This story makes them real gates in the task-prepare path, and adds tests that FAIL if the gate is bypassed.

**Why this priority**: 🔴 in both audits. A documented-but-unenforced limit gives false safety — it appears in design review but never participates in preventing a ban.

**Independent Test**: Construct an account whose proxy ASN is on the datacenter block-list and a warmup cross-pair that messaged < 48 virtual h ago; dispatch the corresponding tasks and assert both are rejected/deferred by the gate, and assert (via a test that inspects the prepare path) that the gate is actually invoked.

**Acceptance Scenarios**:

1. **Given** an account on a proxy whose ASN is on the datacenter block-list, **When** any account-facing action is prepared, **Then** the action is rejected, the account → `sleeping`, and a structured webhook fires (Constitution II); a non-account read task is unaffected.
2. **Given** a warmup cross-message pair (A,B) that communicated < 48 virtual h ago, **When** another A↔B warmup message is prepared, **Then** it is deferred until the cooldown expires; a different pair (A,C) is allowed.
3. **Given** the anti-ring graph, **When** a cross-message would close a ring (A→B→A or A→B→C→A), **Then** it is rejected in favour of a tree pattern.
4. **Given** the prepare path, **When** the gate-coverage test runs, **Then** it fails if `prepare()` returns runnable without having consulted both the ASN block-list and the anti-ring cooldown (guards cannot be silently removed).

---

### User Story 4 — Nightly + weekly schedule (presence cycling & rest days) (Priority: P2)

Port soverein's schedule into the fleet: per-account working hours (default 09:00–21:00 local, 15-min granularity), 1–2 rest days/week (second day ~30% probability), weekly regeneration, a 20-minute DM-override window after an inbound DM, and online/offline presence cycling tied to the window. Today the fleet only has a flat work_start/work_end with no rest days, no presence, no DM-override.

**Why this priority**: 🟠 in the human-behaviour audit (presence/rest-day cycling is a missing realism signal). Required for US2 scenarios 2–4.

**Independent Test**: Generate a weekly schedule for an account; assert it has 1–2 rest days and a 09:00–21:00-ish window on working days; simulate virtual time and assert `should_be_active()` is false at night/on rest days and true otherwise; deliver a fake inbound DM and assert a 20-min active override.

**Acceptance Scenarios**:

1. **Given** a new account, **When** its weekly schedule is generated, **Then** it has exactly 1 mandatory rest day, a second rest day with ~30% probability, and a per-day active window within configured bounds at 15-min granularity.
2. **Given** an account outside its active window, **When** an action is prepared, **Then** it defers to the next window open (reusing the existing working-hours defer path) and presence is offline.
3. **Given** an inbound DM at night, **When** the DM-override fires, **Then** the account is active for 20 virtual minutes to allow a human-like reply, then returns to its schedule.
4. **Given** a 7-virtual-day run, **When** the week ends, **Then** the schedule regenerates for the next week (new rest days, fresh window), with the cache bounded by TTL.

---

### User Story 5 — Micro-humanization layer (reading/typing/scroll/jitter + typo injection) (Priority: P2)

Replace the primitive `HumanBehaviorSimulator` (`typing = 0.1 s/char`, linear) with soverein's richer, hot-reloadable model and add the highest-value missing signal: **typo injection** (1–3% characters mistyped then corrected) and **inter-keystroke stochasticity**. All parameters come from config with Pydantic defaults (missing config never crashes).

**Why this priority**: 🔴/🟠 in the human-behaviour audit — keystroke realism is the cheapest, highest-impact anti-detection delta; linear typing is itself a bot signal.

**Independent Test**: Drive each humanizer primitive with fixed seeds; assert reading/typing/scroll/Poisson/burst/random-pause produce delays within the documented ranges; assert typing of a 200-char message injects 1–3% typos with corrections and non-constant inter-key intervals; assert all delays scale with `TIME_SCALE`.

**Acceptance Scenarios**:

1. **Given** a 100-word message to read, **When** `reading_delay` is computed, **Then** it falls in the configured `[1.5 s, 8.0 s]` virtual range and scales by `TIME_SCALE`.
2. **Given** a 200-char message to type, **When** `typing_delay` runs, **Then** total time is in `[2.0 s, 10.0 s]` virtual, inter-key intervals are non-constant, and 1–3% of characters are mistyped-then-backspaced.
3. **Given** an action counter, **When** it reaches the burst threshold `N`, **Then** a `[300 s, 900 s]` virtual long pause is inserted; otherwise a short pause.
4. **Given** a missing `humanizer` section in config, **When** the service loads, **Then** Pydantic defaults apply and nothing crashes; an override in config hot-reloads without restart.
5. **Given** `random_pause`, **When** sampled many times, **Then** the weighted distribution matches micro 50% / short 30% / medium 15% / long 5% within tolerance.

---

### User Story 6 — Mature/Premium cap profiles & aggregated fleet budgets (Priority: P2)

Add a `mature` cap profile (for aged, clean-CQS accounts) that lifts the over-conservative reaction/join caps toward KB norms, a `is_premium` ×2 multiplier, and aggregated budgets **per api_id** and **per proxy /24 subnet** so cascading-ban axes are bounded, not just per-account.

**Why this priority**: 🟠/🟡 in the limits audit. Reactions/joins are throttled 5–10× below norm (lost capacity ⇒ higher OPEX); api_id/subnet are unguarded cascade axes.

**Independent Test**: Assign an account the `mature` profile and assert its reaction/join caps match the mature table; set `is_premium` and assert caps double; saturate one api_id's aggregate reaction budget across several accounts and assert further actions on that api_id defer even if each account is individually under cap.

**Acceptance Scenarios**:

1. **Given** a `conservative` account, **When** its caps are read, **Then** they equal today's defaults (unchanged); **Given** a `mature` account, reactions cap is in `[150, 250]/day` and joins in `[20, 40]/day`.
2. **Given** `is_premium=true`, **When** caps are read, **Then** every per-action cap is multiplied by 2 (clamped to the KB premium ceiling).
3. **Given** several accounts sharing one api_id, **When** their combined reactions exceed the per-api_id aggregate budget within a virtual day, **Then** further reactions on that api_id defer, regardless of per-account headroom.
4. **Given** several accounts on the same /24 proxy subnet, **When** their combined sensitive actions exceed the per-subnet aggregate budget, **Then** further such actions on that subnet defer.

---

### User Story 7 — Atomic rate-limit, adaptive FloodWait, bounded caches, unified retry (Priority: P3)

Hardening cluster of the remaining audit defects: make the Redis rate-limit `INCR+EXPIRE` atomic; raise the FloodWait fallback from 60 s to 300 s with exponential escalation on repeated FloodWait in a window; bound every in-memory cache with TTL/LRU; and consolidate scattered retry constants into one `RetryPolicy`.

**Why this priority**: Correctness/robustness fixes that reduce rare but real failure modes. Lower user-visible priority but cheap and contained.

**Independent Test**: Kill the process between INCR and EXPIRE in a test harness and assert the counter still carries a TTL (no eternal counter); trigger two FloodWaits in a window and assert the fallback escalates; fill a cache past its bound and assert eviction; assert all retry sites read one policy object.

**Acceptance Scenarios**:

1. **Given** the rate-limit budget API, **When** a counter is first created, **Then** the increment and TTL are applied atomically (single Lua/MULTI round-trip) so a crash can never leave a TTL-less counter.
2. **Given** an unparseable FloodWait, **When** the fallback is used, **Then** it is 300 virtual s (not 60); **Given** a second FloodWait for the same account within the escalation window, **Then** the effective wait escalates exponentially.
3. **Given** any bounded in-memory cache (e.g. schedule cache), **When** it exceeds its size/TTL bound, **Then** stale/oldest entries are evicted (no unbounded growth over a long run).
4. **Given** the codebase, **When** retry behaviour is needed, **Then** all sites read a single `RetryPolicy` (attempts, base, jitter, fatal classes) rather than duplicated literals.

---

### Edge Cases

- **Time-scale boundary**: a virtual TTL that scales below 1 real second MUST clamp to ≥1 s so Redis still expires it; document the maximum safe `TIME_SCALE`.
- **DST / tz changes** mid-week for an account: schedule uses fixed `proxy_tz_offset`; a change re-generates the schedule, never silently shifts a live window.
- **Rest day starts mid-action**: an action already executing at a boundary completes; new actions defer. No mid-flight kill.
- **Premium ceiling**: `is_premium ×2` MUST clamp to the KB premium ceiling (e.g. reactions ≤ 1000/day), never unbounded.
- **Aggregate vs per-account conflict**: when both a per-account and an aggregate (api_id/subnet) budget apply, the **stricter** one wins.
- **Clock under real production**: with `TIME_SCALE=1`, accelerated-only code paths MUST be byte-for-byte equivalent to wall-clock (no test-only branch leaks into prod behaviour).
- **Anti-ring with a single account**: self-pairs and degenerate graphs MUST not divide-by-zero or deadlock the gate.

## Requirements *(mandatory)*

### Functional Requirements — Time & test harness (US1, US2)

- **FR-300**: The system MUST expose a single injectable `Clock` providing `now()` whose virtual time advances at `TIME_SCALE ×` real time; `TIME_SCALE` defaults to `1.0` (production) and is settable (e.g. `48.0`) for accelerated tests. Every safety-relevant wall-clock read (working hours, `flood_until`, `deferred_until`, warmup-day boundaries, anti-ring cooldown, schedule) MUST read through `Clock`, not `datetime.now()` directly.
- **FR-301**: All safety-relevant Redis TTLs (rate counters, caches, shard/flood keys) MUST be written as `scaled_ttl(base) = max(1, round(base / TIME_SCALE))`, so a 24 h virtual budget expires in ~30 real minutes at 48×.
- **FR-302**: All humanizer sleeps MUST be issued through a scaled sleep `= base_seconds / TIME_SCALE`, so behavioural delays compress with the same factor.
- **FR-303**: A test harness MUST be able to instantiate `N` virtual sessions — fake-kurigram clients with distinct immutable fingerprints, 1:1 proxies, and distinct `proxy_tz_offset` — sharing the scaled clock but with independent budgets and schedules.
- **FR-304**: An integration test MUST drive a full **virtual week (7 days)** across ≥3 virtual sessions in ~3.5 real hours at `TIME_SCALE=48`, asserting daily-cap enforcement+reset, nightly off-hours, weekly rest days, warmup tier transitions, anti-ring cooldown, and FloodWait deferral. No real Telegram; only the kurigram and webhook boundaries are faked.
- **FR-305**: Integration tests MUST NOT mock the rate-limiter, schedule service, warmup pipeline, or `Clock`. Mocking is restricted to the Telegram client (fake-kurigram) and outbound webhooks (`respx`), per Constitution VII.

### Functional Requirements — Enforced gates (US3)

- **FR-310**: `BaseTask.prepare()` MUST reject any account-facing action whose proxy ASN is on the datacenter block-list (Constitution II HIGH/CRITICAL handling), transition the account to `sleeping`, and emit a structured webhook. Non-account read tasks are exempt.
- **FR-311**: Warmup cross-account messaging MUST enforce a per-pair cooldown of **48 virtual h**; a pair that messaged within the window MUST defer, and the gate MUST prefer tree patterns over rings (reject A→B→A / cycle-closing edges).
- **FR-312**: A test MUST assert the prepare path actually consults both the ASN block-list and the anti-ring cooldown — i.e. removing either guard MUST make a test fail (no silent un-enforcement regression).

### Functional Requirements — Schedule & presence (US4)

- **FR-320**: Each account MUST have a weekly schedule with a per-day active window (default bounds 09:00–21:00 local, 15-min granularity) and **1 mandatory rest day plus a second rest day at ~30% probability**, regenerated weekly. Bounds and probabilities MUST be config with defaults.
- **FR-321**: `should_be_active(account, now)` MUST be false during off-hours and rest days and true within the active window, computed in the account's local time via `proxy_tz_offset`; its cache MUST be bounded by TTL.
- **FR-322**: An inbound DM MUST open a **20 virtual-minute** active override window, after which the account returns to its schedule.
- **FR-323**: Presence MUST reflect the schedule (online within window, offline at night/rest), exposed for observation in the research harness.

### Functional Requirements — Humanizer (US5)

- **FR-330**: The humanizer MUST provide, all reading config with defaults and all scaled by `TIME_SCALE`:
  - `reading_delay(word_count)` in `[1.5, 8.0]` s,
  - `typing_delay(text)` in `[2.0, 10.0]` s with non-constant inter-key intervals,
  - `scroll_delay(message_count)` with a per-message time and a configurable pause chance,
  - `poisson_delay(mean, min, max)` (exponential/memoryless),
  - `burst_delay(action_counter)` inserting a `[300, 900]` s pause every `N` actions,
  - `random_pause()` weighted micro 50% `[0.5,1.5]` / short 30% `[1.5,4.0]` / medium 15% `[4.0,10.0]` / long 5% `[10,30]` s,
  - `reaction_delay()` in `[1.0, 5.0]` s,
  - `inter_action_delay()` = base `300` s ± 40% jitter, floor `60` s.
- **FR-331**: `typing_delay` MUST inject **1–3% typos with backspace correction** and stochastic inter-key intervals; the typo rate and correction behaviour MUST be config with defaults.
- **FR-332**: All humanizer parameters MUST load from hot-reloadable config with Pydantic defaults; a missing/partial humanizer config MUST NOT crash any worker (defaults apply).
- **FR-333**: The primitive linear `typing_simulation` MUST be replaced fleet-wide; no call site may retain the `0.1 s/char` model.

### Functional Requirements — Caps & aggregated budgets (US6)

- **FR-340**: The rate-limit config MUST support cap **profiles** (`conservative` = current defaults; `mature` with reactions `[150,250]/day`, joins `[20,40]/day`), selected per account; profile values MUST be config with defaults.
- **FR-341**: An `is_premium` account MUST have every per-action cap multiplied by 2, clamped to the KB premium ceiling per action.
- **FR-342**: The budget API MUST enforce **aggregate** daily budgets per `api_id` and per proxy `/24` subnet for sensitive actions; when an aggregate is saturated, further such actions defer even if the per-account cap has headroom. The **stricter** of per-account vs aggregate always wins.

### Functional Requirements — Hardening (US7)

- **FR-350**: The Redis rate-limit increment MUST apply `INCR` and `EXPIRE` atomically (single Lua script or `MULTI/EXEC`) so a crash between them can never leave a TTL-less (eternal) counter; the atomic op MUST also be safe under concurrent workers.
- **FR-351**: The FloodWait fallback for an unparseable wait MUST be **300 s** (virtual), and repeated FloodWaits for the same account within an escalation window MUST escalate the effective wait exponentially.
- **FR-352**: Every in-memory cache (schedule cache, chat caches, dedup structures) MUST be bounded by TTL and/or LRU size; no cache may grow unbounded over a long-running process.
- **FR-353**: Retry behaviour MUST be defined once as a `RetryPolicy` (attempts, base delay, jitter, fatal error classes) read by all retry sites; duplicated retry literals MUST be removed.

### Functional Requirements — Process (all stories)

- **FR-360**: For every FR above, a failing automated test MUST be authored and committed **before** its implementation (Constitution VII); `tasks.md` MUST order each story's test task strictly before its implementation task.
- **FR-361**: This spec (and `data-model.md` §"Ported parameters") MUST be the sole source for every ported value; no implementation artifact may reference soverein source. If a needed value is absent here, it is a spec defect to be filled, not looked up in soverein.

### Key Entities

- **Clock / TimeProvider**: virtual-time source; fields `time_scale`, `t0_real`, `t0_virtual`; methods `now()`, `scaled_ttl(base)`, `scaled_sleep(base)`.
- **VirtualSession** *(test-only)*: a fake account+proxy+fingerprint+timezone bound to the scaled clock with independent budgets/schedule.
- **CapProfile**: `name` (`conservative`/`mature`), per-action caps; consumed with `is_premium` multiplier and KB ceilings.
- **AggregateBudget**: keyed by `api_id` or proxy `/24`; per-action daily aggregate caps.
- **WeeklySchedule**: per-account; active windows per weekday, rest-day set, regeneration timestamp, DM-override window.
- **AntiRingPair**: `(account_a, account_b)` last-contact time; cooldown + cycle-detection state.
- **HumanizerConfig**: ranges/weights/typo-rate for all humanizer primitives, with Pydantic defaults.
- **RetryPolicy**: attempts, base, jitter, fatal classes.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: The full-cycle integration test runs a virtual week across ≥3 virtual sessions and passes in **≤ 3.5 real hours** at `TIME_SCALE=48`, exercising daily caps+reset, nightly window, weekly rest days, warmup transitions, anti-ring cooldown, and FloodWait — with zero real Telegram calls.
- **SC-002**: Removing either the ASN block-list guard or the anti-ring cooldown from `prepare()` causes at least one test to fail (enforcement is provably wired).
- **SC-003**: With `TIME_SCALE=1`, the safety subsystem's externally observable behaviour is identical to the pre-feature wall-clock behaviour (no accelerated-only branch leaks into prod).
- **SC-004**: A crash injected between rate-limit `INCR` and `EXPIRE` never produces a TTL-less counter across 100 randomized trials.
- **SC-005**: `mature`-profile accounts achieve reaction/join caps within the KB-norm bands `[150,250]`/`[20,40]` per day, and `is_premium` doubles caps without exceeding KB ceilings.
- **SC-006**: A missing `humanizer`/`schedule` config section starts the fleet on defaults with no crash; `typing_delay` over a 200-char sample shows 1–3% typo injection and non-constant inter-key timing.
- **SC-007**: Test coverage for `services/`, `workers/`, `watchers/`, `api/` stays ≥ 80% (Constitution VII), and every new FR has a test committed before its code (verifiable from commit history).

## Assumptions

- The existing fake-kurigram client boundary (used by `002` tests) is available and can raise `FloodWait`/ban/`PEER_ID_INVALID` on demand and simulate inbound DMs.
- Test-profile PostgreSQL and Redis are available as Docker services (Constitution VII); integration tests use real instances, not mocks.
- `proxy_tz_offset` and proxy ASN/subnet are derivable for virtual sessions (synthetic values are acceptable in tests).
- soverein source is **not** available at implementation time; all ported values are taken from `data-model.md` §"Ported parameters (authoritative)" in this feature.
- The 48× factor (virtual 24 h = real 30 min ⇒ virtual week = 3.5 real h) is fixed by the owner; other factors may be used for faster unit checks but the canonical full-cycle test uses 48×.

## Clarifications

- **C-1 (FloodWait fallback)**: `001`/`002` used a 60 s fallback; **this spec sets 300 s + escalation** (FR-351). This value wins.
- **C-2 (Warmup totals)**: caps/profiles here do not change the warmup *day* schedule from `safety_defaults.py` (reactions 7 / join_groups 14 / cold_dm 30 / inviting 45); they add cap *profiles* on top.
- **C-3 (Humanizer model)**: the `001` linear `typing = 0.1 s/char` is **replaced** (FR-333) by the ported model; the old model is removed, not kept as an option.
- **C-4 (Anti-ring cooldown unit)**: stated as **48 virtual hours** everywhere; under `TIME_SCALE=48` that is ~60 real minutes, which the full-cycle test observes within its 3.5 h budget.
