# Research & Design Decisions: Safety-Limit & Human-Behaviour Modernization

**Feature**: `003-safety-humanization-modernization` | **Date**: 2026-06-20

Each decision records: **Decision · Rationale · Alternatives rejected**. Inputs are the two cross-repo audits in `own_knowledge_base/wiki/tg-leadgen/` and the current `fleet_manager/` code.

## R1 — Time compression by a scaled real clock, not a frozen mock

**Decision**: Introduce `Clock` with `time_scale`; virtual time = anchor + (real elapsed × scale). A single `TIME_SCALE=48` makes virtual 24 h pass in 30 real min and a virtual week in 3.5 real h. Redis TTLs and humanizer sleeps divide by the same factor.

**Rationale**: The owner explicitly wants verification *by elapsed time* ("проверка временем") — the schedulers, TTL expiries, and warmup-day transitions must genuinely fire as real (compressed) time passes, not be stepped instantaneously. One factor applied uniformly (clock + TTL + sleep) keeps the whole system internally consistent so a virtual midnight, a TTL reset, and a humanizer pause all align.

**Alternatives rejected**:
- **Frozen/mocked clock with manual `tick()`** — would not exercise asyncio scheduling, ARQ deferral, or real TTL expiry; it tests arithmetic, not the running system. Violates the "by time" mandate.
- **Per-subsystem ad-hoc time mocks** — drift between subsystems (cap resets at a different virtual instant than the schedule), and forbidden by FR-305 (no mocking the rate-limiter/schedule/clock).

## R2 — Where the scale boundary lives

**Decision**: Three choke points carry the scale: `Clock.now()` (all wall-clock comparisons), `Clock.scaled_ttl()` (every safety Redis TTL), `Clock.scaled_sleep()` (every humanizer sleep). Code never calls `datetime.now()`, `setex(base,…)`, or `asyncio.sleep(base)` directly in safety paths.

**Rationale**: Minimizes surface area; a grep-able invariant (CI can assert no raw `datetime.now()` in safety modules). At `scale=1` all three are exact no-ops, guaranteeing SC-003 (prod unchanged).

**Alternatives rejected**: monkeypatching `datetime`/`asyncio.sleep` globally — brittle, leaks into unrelated libraries, and hides the no-op guarantee.

## R3 — TTL floor and max safe scale

**Decision**: `scaled_ttl = max(1, round(base/scale))`. At 48×, the smallest safety TTL (proxy health 300 s → ~6 s; rate counter 86400 s → 1800 s) stays ≥ 1 s. Document max safe scale = the factor at which the *shortest* meaningful TTL would round below 1 s.

**Rationale**: Redis cannot expire sub-second reliably across a fleet; clamping preserves correctness at the boundary edge case in the spec.

## R4 — Enforce ASN block-list and anti-ring in `prepare()`

**Decision**: `geo_match` already computes ASN risk; surface the datacenter-ASN block-list as a hard gate inside `BaseTask.prepare()` (reject → `sleeping` + webhook), exempting non-account reads. Anti-ring cooldown moves from documentation into a checked condition in the warmup cross-message path, read via `Clock`. A dedicated **gate-coverage test** asserts both guards are consulted (e.g. via a spy/counter on the guard functions), so deleting a guard breaks a test (SC-002).

**Rationale**: Both audits flag "declared-but-unenforced" as the worst defect class (false safety). The fix is not new logic but *wiring + a regression test that proves the wiring*.

**Alternatives rejected**: enforcing only in the worker action body — too late (the prepare gate is the documented enforcement point and is shared by all workers).

## R5 — Port soverein behaviour by value, not by reference

**Decision**: Every soverein parameter (jitter ranges, schedule bounds, rest-day probability, retry constants, cache caps) is copied into `data-model.md` §"Ported parameters" and consumed from config-with-defaults. Implementation reads `data-model.md`, never soverein.

**Rationale**: Owner constraint — soverein may be unavailable at implementation time. The audit articles already enumerate the concrete values; capturing them in the spec removes the dependency entirely (FR-361).

**Alternatives rejected**: git-submodule or vendoring soverein — soverein is archived/read-only and out of scope; we want zero coupling.

## R6 — Humanizer rewrite + typo injection as the highest-ROI signal

**Decision**: Replace the linear `0.1 s/char` model with the ported reading/typing/scroll/Poisson/burst/random-pause set, and add 1–3% typo-with-backspace plus stochastic inter-key intervals. All config-defaulted (Pydantic) so missing config never crashes.

**Rationale**: The human-behaviour audit rates keystroke realism the cheapest, highest-impact anti-detection delta (>450 human / <250 bot biometric thresholds), and calls linear typing itself a bot signal.

**Alternatives rejected**: full mouse-dynamics/JA4 TLS — high cost, transport-level; explicitly deferred to backlog in the audit's priority order.

## R7 — Aggregate budgets as the stricter-wins overlay

**Decision**: Add Redis aggregate counters keyed by `api_id` and proxy `/24`; the effective limit for a sensitive action is `min(per_account_remaining, aggregate_remaining)`.

**Rationale**: KB lists api_id pools and subnets as independent cascading-ban axes; per-account-only budgeting leaves them unguarded (audit defect #6). Stricter-wins is safe by construction.

## R8 — Atomic counter via Lua

**Decision**: Replace `INCR` then conditional `EXPIRE` with one Lua script (`INCR`; if first, `EXPIRE`) returning the count — one round-trip, atomic, concurrency-safe; TTL still scaled.

**Rationale**: Audit defect #3 (🔴): a crash between the two commands leaves an eternal counter that wedges an account over-cap forever. Lua removes the window and the parallel-worker race.

## R9 — Adaptive FloodWait and unified retry

**Decision**: Fallback 60 s → 300 s; track FloodWait timestamps per account and escalate ×2 within a 1 h window. Consolidate the four scattered `retry=3` literals into one `RetryPolicy` object.

**Rationale**: Audit #7 (🟡): 60 s fallback risks re-flooding; scattered retry constants drift. Both are contained, cheap correctness fixes.

## R10 — Test cohort shape

**Decision**: Canonical full-cycle test = ≥ 3 virtual sessions across distinct timezones (e.g. UTC+3 / UTC+0 / UTC−5) and use_cases (`cold_dm`, `join_groups`, `reactions`), run for one virtual week at 48×. Assertions cover caps+reset, night window, rest days, warmup transitions, anti-ring cooldown, FloodWait — proving per-account independence (no global lockstep).

**Rationale**: Satisfies SC-001 and the owner's "several virtual sessions, test them all" requirement while staying within the 3.5 h budget and small enough to run in CI nightly.

## Open items (resolved as defaults, tunable in config)

- `wpm`/`cpm`/`burst_every_n` exact defaults — set reasonable values (wpm≈200, cpm≈300) in `humanizer_config.py`; tuning is a config concern, not a code change (decay_rate: fast).
- Aggregate-budget default fraction (0.6 × sum of member caps) — a starting heuristic; the *mechanism* is what the audit requires, the number is hot-reloadable.
