# Code Review & Spec-Compliance Report — Telegram Fleet Orchestrator

**Branch reviewed**: `001-fleet-orchestrator`
**Review branch**: `claude/fleet-orchestrator-review-lgl08`
**Date**: 2026-06-04
**Method**: Multi-agent review (5 × Haiku subagents across services / workers / watchers+DB / API / tests) + knowledge-base research + **maintainer verification of every high-severity claim against source and a live test run** (Postgres 16 on :5434, Redis on :6379).
**Scope of the project (per owner)**: a kurigram-based Telegram middleware callable from **n8n, MCP, and a generic API**, that autonomously **maximises account ban-safety**, sustains **parallel load of many accounts**, and provides **maximum fault tolerance** (resume after a hard power-off, periodic DB backups).

---

## 1. Executive Summary

The 001 branch is an **architecturally sound skeleton with a high-quality specification**, but the implementation is **substantially incomplete and partly non-functional**, and the **test suite gives a false green signal**. Tasks `T001–T063` are all marked `[X]` (done) in `tasks.md`, yet several of them are demonstrably not implemented.

Verdict: **discrepancies are substantial** → per the agreed workflow we proceed to write TDD tests, author **spec `002-fix-extend`**, run the full SpecKit pipeline (no implementation), and deliver `e2e-plan.md`.

Three classes of problem:

1. **Non-functional runtime paths** — the ARQ workers cannot run as written (the worker `ctx` never receives a DB session; `enqueue_next` imports a non-existent `settings` module), so the n8n→gateway→worker→webhook loop that is the project's core value (US1) is broken past the "task queued" step.
2. **Missing / stubbed features that `tasks.md` claims complete** — onboarding (`POST /v1/accounts`), proxy management, reactivate/unban, api-credentials and webhook-events routers are **stubs and/or not even registered** in `main.py`; there are **no Alembic migrations**; `peer_access_hashes` is **not partitioned**; the warmup schedule **contradicts the authoritative data-model**.
3. **Illusory test confidence** — the integration "tests" pass with **no database at all** because `conftest.py` swallows infra errors and yields `None`. 9 of 15 integration tests are hollow. Reported 82 % coverage is inflated by mock-heavy unit tests and does not meet the per-module 80 % gate the constitution requires.

Separately, **three owner-stated requirements are entirely absent from spec 001**: **MCP interface**, **crash-recovery / restart durability**, and **periodic DB backups**. These were never specified, so they are not "bugs" against 001 — they are scope gaps that `002-fix-extend` adds.

---

## 2. How the review was run

- Loaded project skills/standards: `code-py`, `kurigram-dev` (+ references), and the seven-principle `constitution.md`.
- Five Haiku subagents each received the relevant spec excerpts, the constitution, and the skill files, scoped to one subsystem.
- A knowledge-base research agent swept `/home/user/own_knowledge_base` (domain `05-TG-Leadgen`).
- **All CRITICAL/HIGH findings below were independently re-verified by reading the cited source lines** — subagent claims that did not hold up are explicitly marked *Corrected* and excluded from the action list.
- A live suite run: `104 passed, 82% total coverage`; then a **dead-DB run** (`DATABASE_URL` → port 9999) still produced **9 passing integration tests**, proving the hollow-test problem.

---

## 3. Verified findings (severity-ordered)

### 3.1 CRITICAL — runtime is broken / features missing

| # | Finding | Evidence (verified) | Spec/Principle |
|---|---------|---------------------|----------------|
| C1 | **ARQ workers cannot execute.** Every worker reads `db = ctx["db"]`, but `arq_settings.on_startup` only does `return {"redis": ...}`. ARQ ignores the return value of `on_startup` (you must mutate `ctx` in place), so neither `ctx["redis"]` nor `ctx["db"]` is ever set → `KeyError` on first job. | `arq_settings.py:23-27`, `send_message.py:8` | Principle I, FR-001 |
| C2 | **Per-account FIFO is not implemented at the worker.** No worker calls `BaseTask.prepare()` or `BaseTask.enqueue_next()`. `actions.py` enqueues straight to ARQ, so geo/flood/working-hours/FIFO guards in `BaseTask` are **dead code**. | `send_message.py` (no `prepare`/`enqueue_next`), `base_task.py:19-104` | FR-021, FR-013, FR-003, Principle I |
| C3 | **`enqueue_next` is broken**: `import settings` (a non-existent top-level module) instead of `from app.core.config import get_settings`. Would raise `ModuleNotFoundError` if ever reached. | `base_task.py:100` | FR-021 |
| C4 | **Onboarding endpoint is a stub.** `POST /v1/accounts` returns `{"id": 1, "status": "warmup"}` — no geo-validation, no fingerprint, no api-credential assignment, no DB write. `reassign_proxy`, `reactivate`, `unban` all `return {"status": "ok"}`. | `accounts.py:26-47` | FR-006, FR-007, FR-008, FR-023, FR-026, Story 3 |
| C5 | **Proxy management is a stub.** `POST /v1/proxies` returns `{"id": 1, "state": "reserve"}`; no GeoIP, no health check, no DB row. | `proxies.py:9-16` | FR-026, FR-008 |
| C6 | **Routers not registered.** `main.py` only includes `actions` and `fleet`. `accounts`, `proxies`, `api_credentials`, `webhook_events` are **unreachable (404)** even though their files exist and `tasks.md` marks them done. | `main.py:6,48-49` | FR-006/007/008/023/026 |
| C7 | **No Alembic migrations exist.** `migrations/` has only `env.py` + `script.py.mako`; `migrations/versions/` is absent. `alembic upgrade head` creates nothing. Both `main.py` and tests fall back to `Base.metadata.create_all`. T011 is falsely marked done. | `ls migrations/versions` → not found | FR-025, Principle IV |
| C8 | **`peer_access_hashes` is NOT partitioned.** The ORM model is a plain table using a `(global_peer_id, account_id)` unique constraint and a surrogate id, not the data-model's `PARTITION BY RANGE(account_id)` with composite PK `(account_id, peer_id)` and 10 partitions. The structural guarantee behind Principle IV is therefore absent, and the schema diverges from the contract. | `models.py:179-197` vs data-model.md §7 | Principle IV, FR-010, FR-025 |
| C9 | **Warmup schedule contradicts the authoritative data-model.** `data-model.md §9` (declared authoritative, "implement from this file") defines totals 7 / 14 / 30 / 45 days with specific actions (`profile_setup`, `subscribe_channels`, `read`, `cross_message_reply`, `forward`). Code uses cumulative thresholds `3/7/14/21` for **every** use-case (reactions reaches `ready` at day 21 not 7; join_groups 21 not 14; inviting 21 not 45) and different action names. | `warmup.py:15-50` | FR-019, FR-011, Principle V |
| C10 | **No crash-recovery for in-flight work.** Nothing resets `status='executing'` tasks to `queued` on startup; combined with FR-021 a crash leaves an account's queue blocked forever. `rotation_manager.crash_recovery()` exists but is **never called** by `watcher_process`. | `arq_settings.py`, `watcher_process.py`, `rotation_manager.py` | Owner req: fault tolerance; SC-011 |
| C11 | **No deferred-task scheduler.** Tasks set to `deferred` (FloodWait / outside working hours) have a `deferred_until` but **no background job ever re-enqueues them** → deferred tasks are lost. | no scheduler in `main.py`/workers | FR-013, FR-014 |

### 3.2 CRITICAL/HIGH — test integrity (Constitution Principle VII)

| # | Finding | Evidence |
|---|---------|----------|
| T1 | **Integration tests pass with no database.** `conftest.py` wraps engine/redis fixtures in `except Exception: yield None`; tests then no-op. Live proof: pointing `DATABASE_URL` at a dead port still yields **9/15 integration tests "passed"**. This directly violates "integration tests MUST use real PostgreSQL/Redis; mocking persistence is PROHIBITED." | `conftest.py:29-72`; dead-DB run |
| T2 | **conftest uses `Base.metadata.create_all`, not Alembic.** Partitioned tables / partitions / DB-level constraints are never exercised; tests cannot catch C7/C8. | `conftest.py:33-37` |
| T3 | **Missing acceptance scenario.** Spec Story 1 defines **four** scenarios incl. *sc3 username-resolution round-robin*; the test file only has sc1, sc2, and a flood test renamed to `sc3`. The round-robin scenario (FR-009) has **no acceptance test**. | `test_task_dispatch.py` |
| T4 | **Per-module coverage gate fails.** Constitution requires ≥80 % on `services/workers/watchers/api`. Measured: `geo_match.py 56 %`, `proxy_manager.py 71 %`, `deps.py 77 %` — below gate. The 82 % *total* is inflated by mock-heavy unit tests (multiple "coroutine never awaited" warnings show the DB session is an `AsyncMock`). | coverage run |
| T5 | **Hollow integration tests.** Onboarding sc1/sc2/sc3, watcher sc1/sc2/sc3, warmup sc1/sc3 pass without DB because they assert against stubs/mocks or POST to unregistered routes (404 is not asserted against). | dead-DB run + C4/C6 |

### 3.3 HIGH — correctness / safety bugs (verified)

- **H1 `webhook_sender` does not persist retry state** (FR-024). Retries live in-process; a restart loses the `WebhookDelivery` row state and the backoff schedule. `webhook_deliveries` table exists but is unused by the sender. `webhook_sender.py`.
- **H2 `WorkingHoursGuard.deferred_until` is computed in UTC**, replacing the hour with `work_start` against `now_utc` rather than the proxy-local wall clock, so the resume time is wrong by the tz offset. (Note: the *local_hour* comparison itself is fine under Python floor-division — the subagent claim that the hour math is "broken" is *Corrected*; the real bug is the deferral timestamp.) `working_hours.py:8-24`.
- **H3 `BaseTask.prepare` working-hours branch does not stop the current task** — after deferring a *queued* task it falls through and still returns `{"account": ...}`. `base_task.py:55-84`.
- **H4 Watcher message handler closure captures the loop variable** `account_id`; all clients created in the loop would attribute messages to the last account. (Flagged by agent — *plausible, verify against `watcher_process.py` handler registration during 002 design*.)
- **H5 New ARQ pool per request** in `actions.py` (`create_pool` each call, never closed) → Redis connection leak under load. `actions.py:~147`.
- **H6 Contract drift** — `send_message` payload is `{peer_id, text, reply_to_message_id}` in code but `{recipient_username, text, reply_to_msg_id}` in `gateway-api.md`. Gateway has no username→peer resolution before enqueue, so the documented contract cannot work. `actions.py`, `send_message.py:30-42`.
- **H7 No PostgreSQL backup mechanism anywhere** (compose/scripts/cron). Direct conflict with the owner's "periodic DB backups / survive machine loss" requirement (unspecified in 001).

### 3.4 MEDIUM / LOW (selected, verified or low-risk)

- M1 `GlobalPeer.peer_id` lacks a UNIQUE constraint (race can duplicate the username→peer_id mapping). `models.py:159`.
- M2 `setup_logging()` defined but never invoked → FR-022 structured logging not actually configured. `logging.py`, `main.py`.
- M3 Prometheus metrics declared (`core/metrics.py`) but never incremented anywhere → `/metrics` is empty (FR-022, T058 not really done).
- M4 `update_handler` calls `client.resolve_peer()` without error handling (FR-018 passive collection can crash the handler).
- M5 ProxyManager 5-minute health-check loop is **not started** in `main.py` lifespan (T038/T057 incomplete) → FR-008 failover never runs.
- L1 `Account.work_start` default is `9`, spec default is `8` (FR-014 / Assumptions). `models.py`.
- L2 Session strings stored plaintext — *acknowledged tradeoff in 001 Assumptions*; flagged only to confirm OS/Docker-secret hygiene is the compensating control.

> Subagent claims explicitly **not** carried forward (could not be verified / incorrect): "working-hours hour math is broken" (it is correct), "geo_match tz parsing always fails" (depends on GeoIP record type — needs a real `.mmdb` to judge; deferred to 002 research), and a few "missing await" claims that are actually awaited.

---

## 4. Spec-compliance matrix (001)

| Requirement | Status | Note |
|---|---|---|
| FR-001 gateway 202+task_id | ◑ Partial | gateway returns 202 & persists Task; downstream worker broken (C1–C3) |
| FR-002/024 webhook delivery + retry | ◑ Partial | sender exists; no DB-persisted retry (H1) |
| FR-003 geo at gateway | ✔ at gateway (`actions.py`); worker guard dead (C2) |
| FR-004/005 watcher pool | ◑ Code present; not runnable end-to-end; closure bug (H4) |
| FR-006/007 fingerprint+1:1 proxy | ✘ onboarding stub (C4) |
| FR-008/026 health check + reserve failover | ✘ loop not started (M5); failover not wired (C5) |
| FR-009 round-robin resolve | ◑ logic present; no acceptance test (T3) |
| FR-010 access-hash isolation | ◑ per-account in code, **but not partitioned** (C8) |
| FR-011/017/019 warmup | ✘ schedule wrong (C9) |
| FR-013 FloodWait honoring | ✘ no worker error handling; no deferred re-enqueue (C2, C11) |
| FR-014 working hours | ◑ guard exists, deferral time bug (H2), not invoked (C2) |
| FR-015 fleet status | ◑ endpoint shape diverges from contract |
| FR-020 API key | ✔ `deps.verify_api_key` enforced on routers |
| FR-021 FIFO | ✘ not enforced (C2) |
| FR-022 logs/metrics/health | ✘ logging not initialised (M2), metrics empty (M3) |
| FR-023 unban | ✘ stub (C4/C6) |
| FR-025 PostgreSQL integrity | ◑ models exist; no migrations (C7), no partition (C8) |
| FR-027 TDD ≥80 % | ✘ hollow tests, gate failing (T1–T5) |

Legend: ✔ met · ◑ partial · ✘ not met.

---

## 5. Knowledge-base findings → spec enrichment

The vault (`05-TG-Leadgen`) contains **directly applicable, high-confidence** material (Apr–May 2026) that the 001 spec under-specifies. Highlights folded into `002-fix-extend` research:

- **Empirical rate limits** (`telegram-account-limits.md`, `telegram-api-limits-monitoring.md`): cold DM 20–40/day (Premium ≤100), invites 5–40/day, joins 50–100/day, reactions 250–500/day; **1 msg/s DM**, 20 msg/min group; `resolveUsername` safe at **2–5/min/account**, rapid resolves trigger 38 s → ~6 min → ~46 min FloodWaits. → gives concrete numbers for the rate-limit counters that 001 leaves vague.
- **Warmup protocol** (`telegram-farm-monetization.md`, `telegram-fleet-orchestrator.md`): 14-day baseline, 5 cold DMs/day initial then +2–3/week, mutual-exchange phase with 30–120 s delays — corroborates the data-model schedule and confirms C9 is a real regression.
- **Proxy strategy** (`proxy-selection.md`, `mtproto-proxy-sources.md`): mobile 4G/5G > static residential > rotating residential > datacenter (blacklisted); datacenter ASN list (AWS/GCP/Azure/DO/Hetzner/OVH/Linode/Vultr/Alibaba); sticky sessions 30–60 min. → strengthens FR-008/026 proxy-type rules and the geo HIGH/CRITICAL matrix.
- **Trust score & fingerprint coherence** (`telegram-mtproto-trust-score.md`, `telegram-antifraud-mtproto.md`): `initConnection` coherence (device_model/system_version/app_version/lang_code/tz must tell one story), Pyrogram archived/unsafe → kurigram, replay/timing-attack risks, JA4 TLS fingerprinting. → justifies fingerprint immutability and adds an *April-2026 device/app-version freshness* requirement.
- **Access-hash architecture** (`telegram-fleet-orchestrator.md`): global `username→peer_id` cacheable (24 h), `access_hash` per-account permanent in Postgres — exactly the partitioned design that C8 fails to deliver.

These are wired into `specs/002-fix-extend/research.md` with citations.

---

## 6. Scope gaps vs. owner goals (never specified in 001)

| Owner goal | In 001 spec? | Action |
|---|---|---|
| Callable from **MCP** | ✘ (only n8n + REST) | New US in 002: MCP server exposing fleet tools |
| **Survive hard power-off / restart** | ✘ (only "PostgreSQL durability" implied) | New US: crash recovery (executing→queued reset, watcher shard recovery, ARQ job durability, deferred scheduler) |
| **Periodic DB backups** | ✘ | New US: scheduled `pg_dump` + retention + documented restore |
| **Parallel load of many accounts** | ◑ (300 watchers / 2 workers stated) | 002 hardens with recovery + backpressure + the FIFO fix |
| **Max ban-safety** | ✔ heavily specified | 002 tightens with KB-derived numeric limits + warmup fix |

---

## 7. Recommendation

Discrepancies are **substantial and block the core use-case**. Proceed with the agreed plan:

1. **Tests first** (red) capturing corrected + new behaviour — added under `fleet_manager/tests/fix_extend/` with an **honest conftest** (skips explicitly when infra is absent, never silently passes). Coverage target ≥80 % is the gate to satisfy *during* the (out-of-scope) implementation.
2. **`specs/002-fix-extend/`** full SpecKit pipeline: `spec → (clarify) → plan → research → data-model → contracts → quickstart → tasks → analyze → checklist`. **No implementation.**
3. **`e2e-plan.md`** — manual end-to-end procedure with a real Telegram session.

See `specs/002-fix-extend/` and `e2e-plan.md`.
