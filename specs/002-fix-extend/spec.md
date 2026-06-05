# Feature Specification: Fleet Orchestrator — Fix & Extend (v2.1)

**Feature Branch**: `002-fix-extend`
**Created**: 2026-06-04
**Status**: Draft
**Input**: Review of `001-fleet-orchestrator` (see `reports/002-fleet-orchestrator-review.md`) + owner goals: MCP callability, maximum fault tolerance (survive hard power-off), periodic DB backups, plus KB-derived ban-safety hardening.

## Context

`001-fleet-orchestrator` delivered a sound architecture and an excellent specification, but the implementation is incomplete and partly non-functional, and the test suite reports false-green (it passes with no database). This feature **(a) restores 001 to its specified, working state**, **(b) adds three owner-required capabilities that 001 never specified** — an MCP interface, crash/restart durability, and periodic database backups — and **(c) hardens ban-safety** using empirical limits from the knowledge base. It does **not** redesign the system; 001's constitution and entity model remain authoritative except where corrected here.

This spec supersedes nothing in 001; it extends and repairs it. Where this document and 001 disagree on a concrete value, **this document wins** and the discrepancy is listed in §Clarifications.

## Purpose & Research Framing *(authoritative — read first)*

This system is **a research harness, not a marketing/outreach product**. Its goal is to **study how an LLM behaves when placed in the conditions of an ordinary human on Telegram** — i.e. an LLM agent (primarily via the MCP interface) acts as the "person" driving a real account, and we observe its behaviour, its survivability, and the realism of its actions. Mass messaging / lead-gen is explicitly **not** the objective.

Consequences that reshape priorities (these override the implicit 001 emphasis on scale):

- **Behavioural realism and method-correctness matter more than throughput.** Success is "the agent can do what a human does and the data models faithfully represent it", not "N actions/sec at 10k accounts".
- **All accounts are disposable.** Sessions are throwaway burners; a ban is an acceptable, even *informative*, outcome (it is a research signal, not a failure). No real/valuable accounts are ever onboarded.
- **The async + task-queue + full-DB architecture is a deliberate design constraint, not premature scaling.** The owner intentionally skipped a trivial synchronous proof-of-work so the foundation is queue/DB-based from the start. Do **not** "simplify" away ARQ/Postgres/Redis — keep them.
- **The LLM is the user.** MCP is therefore a first-class primary interface (the agent calls tools), with n8n/REST as alternative drivers. Parity across the three (FR-128) is essential.
- **Operator OPSEC is a hard constraint** (see Assumptions): the operator never exposes personal devices, phone numbers, or their own Telegram account; every account runs behind its own proxy; the control plane itself must not leak operator identity.

### Phased rollout (validation milestones — drives task ordering)

| Milestone | Scope | Exit criterion |
|---|---|---|
| **M0 — Vertical slice (P0)** | **1 account, 1 real session** | Every action method works against real Telegram and returns correct data; the data models faithfully capture it (US0). |
| **M1 — Traffic/cost reduction** | same 1 account | Watcher/handlers do **not** auto-download media (audio/video/photo); metadata-only; defaults tuned for cheap residential proxies (US7-cost). |
| **M2 — Stability & safety cohort** | **10–50 throwaway accounts** (e.g. 10 parallel runs) | Measured ban-rate / survival-time telemetry per cohort; recovery + backups proven under light parallel load (US3/US4 + telemetry). |
| **M3 — Scale (deferred)** | 100+ accounts | Only considered after M2; partitioning/rotation/api_id-pool become relevant here, not before. |

> M0 is the new top priority. The repairs in US1/US2 are what make M0 possible; everything past M2 (10k-scale partitioning, 300-watcher rotation) is **deferred** and must not block M0–M2.



## User Scenarios & Testing *(mandatory)*

### User Story 0 — Single-account vertical slice on a REAL session (Priority: P0) 🎯 MILESTONE M0

Before any scale concern, prove the whole loop on exactly **one real throwaway account**: onboard it, drive every supported action through to real Telegram, observe inbound, and confirm the data models faithfully represent what came back. This is the experiment's foundation — if one account can't be driven correctly, nothing else matters.

**Why this priority**: This is the actual proof-of-work the owner wants (kurigram + proxy + fingerprint + each method + the data model), deliberately built on the async/queue/DB foundation rather than a throwaway sync script. It must pass before M1/M2.

**Independent Test**: With one real session + one geo-matching proxy, an operator (or an LLM via MCP) runs each action type; each produces the correct real Telegram side-effect and a webhook whose payload validates against the data model; inbound DMs surface within 5 s; killing and restarting the process loses nothing.

**Acceptance Scenarios** *(executed manually per `e2e-plan.md`; automated equivalents use the faked-kurigram boundary)*:

1. **Given** one onboarded real account, **When** each of `send_message`, `join_group`, `react`, `resolve_username`, `invite_to_group` is dispatched, **Then** each performs the real action and returns a result whose fields populate the corresponding model rows without loss or coercion error.
2. **Given** the account is watched, **When** it receives a DM, **Then** an `incoming_message` webhook arrives < 5 s with the correct `account_id`, sender, text, and a persisted access-hash row.
3. **Given** any action, **When** its result/peer data is stored, **Then** the persisted shape matches the data model (no field the agent needs is missing) — i.e. the **data model is validated against reality**, the explicit goal of M0.
4. **Given** the process is killed mid-action and restarted, **When** recovery runs, **Then** the single account's queue unblocks and the task completes (at-least-once) — proving the foundation before adding accounts.

---

### User Story 1 — Outbound dispatch actually executes end-to-end (Priority: P1) 🎯 MVP-blocker

The single most important defect: a queued task must run on a worker and produce a webhook. Today the worker process cannot start a task (no DB session in the ARQ context; broken `enqueue_next`), per-account FIFO is never enforced, Telegram errors are not handled, and deferred tasks are never re-run.

**Why this priority**: This is the core value of the entire system (FR-001/002/013/021). Without it nothing downstream matters.

**Independent Test**: With a real Postgres+Redis and a faked kurigram client, submit `send_message`; a worker claims it, marks it `executing`, executes, marks it `complete`, and a `task_complete` webhook is delivered — and a second task for the same account waits until the first finishes.

**Acceptance Scenarios**:

1. **Given** a queued `send_message` task and a running worker, **When** the worker runs, **Then** the worker obtains a DB session and a Redis connection from its context (no `KeyError`), executes via `StatelessManager`, sets the task `complete`, and delivers a `task_complete` webhook.
2. **Given** an account already has a task in `executing`, **When** a second task for that account is dispatched, **Then** the second task remains `queued` (per-account FIFO, FR-021) and is only enqueued after the first completes via `enqueue_next` (which MUST import settings correctly).
3. **Given** a worker receives `FloodWait(N)`, **When** the error is caught, **Then** the account → `flood` with `flood_until = now + N`, the task → `deferred` with `deferred_until = now + N`, a `flood_wait` webhook is sent, and **no early retry occurs**.
4. **Given** a worker receives `Unauthorized`/`UserDeactivated`, **When** caught, **Then** the account → `banned` with `ban_reason`, a `ban_alert` webhook fires, and no further task is dispatched to that account.
5. **Given** a worker receives `PEER_ID_INVALID`, **When** caught, **Then** the `(account_id, peer_id)` access-hash row is deleted and a `resolve_username` task is enqueued.
6. **Given** tasks in `deferred` whose `deferred_until <= now`, **When** the deferred-task scheduler runs, **Then** each is re-enqueued exactly once, respecting per-account FIFO.

---

### User Story 2 — Account & proxy lifecycle is real, persisted, and migration-backed (Priority: P1)

Onboarding, proxy reserve/assignment, reactivate, and unban are currently stubs that write nothing; their routers are not even registered; there are no Alembic migrations and `peer_access_hashes` is not partitioned.

**Why this priority**: Without onboarding there are no accounts; without migrations the documented schema (incl. partitioning that structurally enforces Principle IV) does not exist.

**Independent Test**: `alembic upgrade head` on an empty DB creates all tables including `peer_access_hashes` partitioned into `pah_0k…pah_9k`; `POST /v1/accounts` with a RU phone + RU residential proxy returns 201 with a real persisted account, fingerprint, and `warmup_tier=fresh`; a US-datacenter proxy returns 422 and creates **no** row.

**Acceptance Scenarios**:

1. **Given** an empty database, **When** `alembic upgrade head` runs, **Then** all 8 entities exist, `peer_access_hashes` is `PARTITION BY RANGE (account_id)` with 10 partitions, the partial unique index on `proxies.account_id` exists, and `alembic downgrade base` cleanly reverses it.
2. **Given** the app starts, **When** the router set loads, **Then** `/v1/accounts`, `/v1/proxies`, `/v1/api-credentials` are reachable (not 404) and protected by the API key (401 without it).
3. **Given** a valid RU phone + RU residential proxy, **When** `POST /v1/accounts`, **Then** 201 with persisted Account (`status=warmup`, `warmup_tier=fresh`), an immutable fingerprint from `device_combos.json`, an api_credential assigned (≤200/api_id), and the proxy row created as `assigned`.
4. **Given** a RU phone + US datacenter proxy, **When** `POST /v1/accounts`, **Then** 422 geo_mismatch and **no** Account/Proxy rows persist.
5. **Given** a `sleeping` account and a healthy geo-matching proxy, **When** `POST /v1/accounts/{id}/reactivate`, **Then** the proxy is health-checked + geo-validated and the account → `active`; an unhealthy proxy → 409 and the account stays `sleeping`.
6. **Given** a `banned` account, **When** `POST /v1/accounts/{id}/unban`, **Then** `status → active`, `ban_reason` cleared, response includes `previous_ban_reason`.
7. **Given** the proxy health-check loop is enabled, **When** an assigned proxy fails, **Then** a geo-compatible reserve is assigned (→ `proxy_swap` webhook) or, if none, the account → `sleeping` (→ `proxy_fail_sleeping` webhook). The loop MUST actually be started at app startup.

---

### User Story 3 — Survive a hard power-off / restart with no lost or stuck work (Priority: P2) — NEW

The machine can be killed at any instant. On restart the system must self-heal: no task stuck `executing`, no account queue permanently blocked, watcher coverage restored, deferred work resumed.

**Why this priority**: Explicit owner requirement ("продолжение работы после рестарта при внезапном выключении"). 001 only implied "PostgreSQL durability".

**Independent Test**: Mark a task `executing` and an orphaned `watcher:shard` for a dead PID, then run startup recovery; the task returns to `queued`, the shard's accounts are redistributed, and processing resumes — all without manual intervention.

**Acceptance Scenarios**:

1. **Given** tasks left in `executing` by a crash, **When** a worker (or gateway) starts, **Then** a recovery routine resets stale `executing` tasks (older than a configurable lease) back to `queued` so the account's FIFO queue unblocks.
2. **Given** an orphaned `watcher:shard:{pid}` whose process is dead, **When** `WatcherRotationManager.crash_recovery()` runs at watcher startup, **Then** that shard's accounts are reclaimed/redistributed with no duplication, and recovery is actually invoked (not dead code).
3. **Given** ARQ jobs enqueued before a Redis/host restart, **When** the system restarts, **Then** in-flight jobs are not silently lost: the recovery routine (scenario 1) + deferred scheduler (US1 sc6) together guarantee every non-terminal task is eventually re-enqueued (at-least-once).
4. **Given** a watcher exits on the 85 % memory threshold, **When** it exits, **Then** it first drains its shard and stops clients gracefully (no half-open sessions, no lost shard ownership beyond TTL).

---

### User Story 4 — Periodic database backups with documented restore (Priority: P2) — NEW

All durable state lives in one Postgres instance. It must be backed up on a schedule and be restorable.

**Why this priority**: Explicit owner requirement ("периодических бэкапов базы данных"). Absent from 001 entirely; without it a disk loss is unrecoverable.

**Independent Test**: The backup job produces a timestamped `pg_dump` artifact on a schedule; a documented restore procedure rebuilds a working database from the newest artifact; artifacts older than the retention window are pruned.

**Acceptance Scenarios**:

1. **Given** the stack is running, **When** the backup interval elapses, **Then** a consistent `pg_dump` (custom format) is written to a persistent, host-mounted volume with a UTC-timestamped filename.
2. **Given** backup artifacts exist, **When** the retention window (configurable, default 7 days) passes, **Then** artifacts older than the window are deleted and at least the newest N are always kept.
3. **Given** a fresh empty Postgres and the newest dump, **When** the documented restore command runs, **Then** all accounts/tasks/proxies/peers/access-hashes/warmup state are recovered and `alembic upgrade head` reports no pending migrations.
4. **Given** a backup run fails (disk full / pg unreachable), **When** it fails, **Then** a structured error log is emitted and (optionally) a `backup_failed` system webhook is sent; the failure does not crash the fleet.

---

### User Story 5 — Callable from an MCP server (Priority: P3) — NEW

The fleet must be drivable by an MCP client (e.g. an LLM agent) in addition to n8n and the REST API.

**Why this priority**: Explicit owner goal ("с возможностью вызовов из под n8n, MCP, api"). Not in 001.

**Independent Test**: An MCP client lists tools and sees fleet operations (dispatch action, onboard account, get fleet status, get account, add proxy); invoking `dispatch_action` enqueues a task and returns a task_id identical in semantics to `POST /v1/action`.

**Acceptance Scenarios**:

1. **Given** an MCP client connects, **When** it lists tools, **Then** it receives at least: `dispatch_action`, `get_task_status`, `onboard_account`, `get_fleet_status`, `get_account`, `add_reserve_proxy`, each with a typed input schema mirroring the REST contract.
2. **Given** a valid `dispatch_action` call, **When** invoked, **Then** the MCP server reuses the same gateway service path (geo-check, persistence, ARQ enqueue) as REST and returns `{task_id, status, account_id}`; results are still delivered to the caller-provided webhook (MCP does not change the async result contract).
3. **Given** MCP is exposed, **When** any tool is invoked, **Then** authentication is enforced (the same static API key / a dedicated MCP credential), and unauthenticated calls are rejected.
4. **Given** the same business operation, **When** invoked via REST vs MCP, **Then** behaviour and validation are identical (single shared service layer; no logic duplicated in the MCP adapter).

---

### User Story 6 — Correct warmup schedule, real rate limits & working observability (Priority: P2)

The warmup schedule contradicts the authoritative data-model (wrong totals and actions); rate limits are vague; logging is never initialised and metrics are never incremented.

**Why this priority**: Directly governs ban-safety (the project's headline goal) and operability.

**Independent Test**: For `use_case=reactions` the pipeline reaches `ready` after exactly 7 warmup-days through the data-model tiers; `/metrics` shows non-zero fleet counters after activity; logs are structured JSON on stdout.

**Acceptance Scenarios**:

1. **Given** the corrected `WARMUP_SCHEDULES`, **When** an account warms up, **Then** totals are reactions 7 / join_groups 14 / cold_dm 30 / inviting 45 days with the exact per-tier actions from data-model.md §9 (`profile_setup`, `subscribe_channels`, `read`, `cross_message_reply`, `forward`, …) — and `fresh` tier emits zero cold messages.
2. **Given** per-account daily limits scaled by age tier, **When** counters are enforced, **Then** they use KB-derived defaults (cold DM 20–40/day, invites 5–40/day, joins 50–100/day, reactions 250–500/day, `resolve` 2–5/min ramping to ≤200/day for aged accounts) and a task exceeding its limit defers rather than executes.
3. **Given** the app starts, **When** `setup_logging()` runs in lifespan, **Then** all components emit structured JSON to stdout; **and** `/metrics` returns non-zero `fleet_*` series after a dispatched task / status change.

---

### Edge Cases

- Recovery lease must exceed the longest legitimate task runtime (job_timeout) so a *running* task is never reset mid-flight — define lease = job_timeout + margin.
- Backup must not corrupt under concurrent writes — use `pg_dump` (MVCC-consistent), not file copy.
- MCP and REST must not double-authenticate or diverge — one service layer, one auth check.
- Reserve proxy that passes health but fails geo for the affected account stays in the pool (already in 001 edge cases) — recovery must not violate this.
- Deferred scheduler must be idempotent — re-enqueue exactly once even if it runs while a previous enqueue is in flight (use row locking / status transition `deferred → queued`).
- On restart, the deferred scheduler + executing-reset must not produce duplicate Telegram side-effects beyond at-least-once (document idempotency expectations; true exactly-once is out of scope).

## Requirements *(mandatory)*

### Functional Requirements — Repairs (restore 001 intent)

- **FR-101**: Worker ARQ context MUST provide a live async DB session factory and Redis connection (`on_startup` mutates `ctx` in place). Each worker MUST open/own a session per job and close it (Principle I). *(fixes C1)*
- **FR-102**: Every worker MUST call `BaseTask.prepare()` (status/geo/flood/working-hours/FIFO guard) before executing and `BaseTask.enqueue_next()` on terminal outcome. `prepare()` MUST stop (return None) when the account is outside working hours, not fall through. *(fixes C2, H3)*
- **FR-103**: `enqueue_next()` MUST resolve config via `app.core.config` (no `import settings`). *(fixes C3)*
- **FR-104**: Workers MUST handle `FloodWait`, `Unauthorized`/`UserDeactivated`, and `PEER_ID_INVALID` distinctly per US1 sc3–sc5. *(fixes C2/FR-013/FR-012)*
- **FR-105**: A deferred-task scheduler MUST re-enqueue tasks whose `deferred_until <= now`, idempotently, respecting FIFO. *(fixes C11)*
- **FR-106**: `POST /v1/accounts`, proxy management, reactivate, and unban MUST be fully implemented and persisted per the 001 contracts. *(fixes C4/C5)*
- **FR-107**: `main.py` MUST register the `accounts`, `proxies`, `api_credentials`, and `webhook_events` routers, and MUST start the ProxyManager 5-minute health-check loop in lifespan. *(fixes C6/M5)*
- **FR-108**: Alembic MUST contain a versioned initial migration creating all entities, the 10 `peer_access_hashes` partitions, and all indexes; `upgrade head` / `downgrade base` MUST run cleanly. Application startup and tests MUST use migrations (not `create_all`). *(fixes C7)*
- **FR-109**: `peer_access_hashes` MUST be `PARTITION BY RANGE (account_id)` with composite PK `(account_id, peer_id)` per data-model §7, structurally enforcing Principle IV. *(fixes C8)*
- **FR-110**: `WARMUP_SCHEDULES` MUST match data-model.md §9 exactly (totals 7/14/30/45 and per-tier action lists). *(fixes C9)*
- **FR-111**: `WebhookSender` MUST persist retry state in `webhook_deliveries` (attempts, next_attempt_at, status) so retries survive a restart, per FR-024 schedule. *(fixes H1)*
- **FR-112**: `setup_logging()` MUST be invoked at startup and Prometheus metrics MUST be incremented at the points listed in 001 T058 (`fleet_accounts_total`, `fleet_tasks_*`, `fleet_webhook_deliveries_total`, `fleet_watcher_sessions_active`, `fleet_proxy_health_failures_total`, `fleet_geo_rejections_total`). *(fixes M2/M3)*
- **FR-113**: The `send_message` request contract MUST be reconciled — either accept `recipient_username` (resolve before enqueue) or change the contract to `peer_id`; the gateway, worker, and `gateway-api.md` MUST agree. *(fixes H6)*
- **FR-114**: `GlobalPeer.peer_id` MUST be UNIQUE; the gateway ARQ pool MUST be a startup-managed singleton (no per-request `create_pool`). *(fixes M1/H5)*

### Functional Requirements — New capabilities

- **FR-120 (Restart durability)**: On startup, the system MUST reset tasks in `executing` older than the recovery lease (= `job_timeout` + margin) to `queued`. The watcher MUST invoke `crash_recovery()` at startup. Together with FR-105 this guarantees at-least-once eventual execution of every non-terminal task after an unplanned restart.
- **FR-121 (Graceful watcher shutdown)**: On the memory-threshold exit (and on SIGTERM), a watcher MUST drain/clear its `watcher:shard` and stop kurigram clients before exiting.
- **FR-122 (Scheduled backups)**: The deployment MUST run a scheduled `pg_dump` (custom format) to a persistent host-mounted volume at a configurable interval (default daily), with timestamped filenames.
- **FR-123 (Backup retention)**: Backups older than a configurable retention window (default 7 days) MUST be pruned while always keeping at least the newest configured count.
- **FR-124 (Restore procedure)**: A documented, tested `pg_restore` procedure MUST recover a working database from the newest artifact; `quickstart.md` and `e2e-plan.md` MUST include it.
- **FR-125 (Backup failure handling)**: A failed backup MUST emit a structured error log and MUST NOT affect fleet availability; a `backup_failed` system webhook MAY be sent.
- **FR-126 (MCP server)**: The system MUST expose an MCP server providing at least the tools in US5 sc1, each delegating to the **same** service layer as REST (no duplicated business logic), preserving the async-webhook result contract.
- **FR-127 (MCP auth)**: MCP tool invocations MUST be authenticated (static API key or dedicated MCP credential); unauthenticated calls MUST be rejected.
- **FR-128 (Unified service layer)**: Gateway REST handlers and MCP tools MUST both call a shared application-service module so behaviour/validation cannot diverge.

### Functional Requirements — Research framing, cost & telemetry (NEW)

- **FR-140 (Vertical slice first)**: The system MUST be deliverable and demonstrable on a **single real account** (M0) with every action method exercised against real Telegram, independent of any scale feature (partitioning, watcher rotation, api_id pools). M3-scale features MUST NOT be prerequisites for M0–M2.
- **FR-141 (No media auto-download)**: Watcher update handling and workers MUST NOT auto-download media (audio, video, photo, documents, voice/round). Only **metadata** (ids, mime, size, captions, flags) is extracted and forwarded. Downloading a specific media MUST require an explicit, opt-in action. *(traffic/cost — M1)*
- **FR-142 (Cheap-proxy posture)**: Defaults MUST assume **residential** proxies (cost-optimised), with proxy-tier configurable per account/use-case; datacenter remains barred from account ops (Principle VI). The geo/health logic MUST tolerate the higher latency/variance of cheap residential proxies (timeouts/retries configurable).
- **FR-143 (Behaviour & ban telemetry — the research instrument)**: The system MUST record, per account and per cohort: account survival time, ban/flood/sleep events with cause and timestamp, the warmup parameters in force, and a structured log of each action the agent took (type, target-kind, outcome). This data MUST be queryable/exportable so cohorts under different safety parameters can be compared. This is the experiment's primary output, not optional observability.
- **FR-144 (LLM/agent as a first-class driver)**: The MCP interface (FR-126) MUST be sufficient for an autonomous agent to drive an account end-to-end (onboard is operator-only; but dispatch/observe/query/status MUST all be MCP-callable) so the "LLM-as-human" experiment can run without a human in the loop per action.
- **FR-145 (Ban-safety as hot config, not code)**: Warmup schedules and rate limits MUST be externally configurable (file/env/DB) and reloadable without code change, so safety parameters can be tuned per cohort as Telegram anti-fraud evolves. Hardcoded constants are prohibited for these values. *(supersedes the spirit of 001 hardcoding; the corrected schedule of FR-110 is the default, not a constant baked into logic)*
- **FR-146 (Imported sessions preserve identity)**: When importing an existing Telegram session (the normal case — this system does not register accounts), onboarding MUST preserve the session's ORIGINAL device fingerprint **and** its original `api_id`/`api_hash`. The MTProto `auth_key` is bound to the `api_id` it was created with, and Telegram links device parameters to session identity — assigning a different fingerprint or api_id to an existing session is a confirmed ban trigger (Principle III). Fingerprint *generation* from `device_combos.json` applies only when no source fingerprint exists. Imported fingerprints may be Desktop/iOS/Android (e.g. the validation session is a Telegram **Desktop** session: `api_id=2040`, `tdesktop`, Windows), so onboarding/`device_combos` MUST NOT assume Android.

### Functional Requirements — Test integrity (Principle VII)

- **FR-130**: Test fixtures MUST NOT swallow infrastructure errors. When Postgres/Redis is unavailable a test MUST be explicitly `skip`ped (with reason) or error — it MUST NEVER pass silently. *(fixes T1)*
- **FR-131**: Integration tests MUST run against an Alembic-migrated schema (real partitions), not `create_all`. *(fixes T2)*
- **FR-132**: The missing `test_s1_sc3_username_resolution_round_robin` MUST be added, and FloodWait test renamed to `sc4`, restoring 1:1 scenario↔test mapping. *(fixes T3)*
- **FR-133**: Each of the 15 (now 16) acceptance scenarios plus every new FR above MUST have at least one genuinely-asserting test (real DB state or real service behaviour, webhooks via `respx`). Hollow tests MUST be replaced. *(fixes T5)*
- **FR-134**: The `async_client` fixture MUST configure auth and required env (`N8N_SYSTEM_WEBHOOK_URL`, `REDIS_URL`) deterministically (monkeypatch), not depend on a developer `.env`. *(fixes test-agent findings 5–7)*
- **FR-135**: Coverage MUST be ≥80 % **per module** for `services/`, `workers/`, `watchers/`, `api/`, and the CI gate MUST enforce it; worker task functions MUST be exercised by real (faked-kurigram) integration tests, not left at 0 %. *(fixes T4)*

### Key Entities (changes only)

- **WebhookDelivery**: now the *source of truth* for retry scheduling (FR-111).
- **PeerAccessHash**: composite PK `(account_id, peer_id)`, range-partitioned (FR-109).
- **GlobalPeer**: `peer_id` UNIQUE (FR-114).
- **BackupArtifact** *(operational, not a DB table)*: a timestamped dump file on the backup volume.
- **RecoveryLease** *(concept)*: the max age beyond which an `executing` task is considered orphaned.
- **No new persistent columns are required for recovery** beyond existing `started_at`/`status`/`deferred_until`.

## Success Criteria *(mandatory)*

- **SC-101**: A `send_message` submitted via REST or MCP completes end-to-end (worker executes faked client, webhook delivered) in an automated integration test — the loop 001 cannot currently complete.
- **SC-102**: `alembic upgrade head` then `downgrade base` run cleanly; `peer_access_hashes` shows 10 partitions in `pg_class`.
- **SC-103**: After killing the process mid-task, startup recovery returns 100 % of orphaned `executing` tasks to `queued` within one recovery cycle and the affected accounts resume processing.
- **SC-104**: A restore from the newest nightly dump reproduces the pre-loss row counts for accounts/tasks/proxies/peers within 0 difference (excluding rows created after the dump).
- **SC-105**: REST and MCP `dispatch_action` produce byte-identical persisted Task records (same validation, same task_type) for the same input.
- **SC-106**: `reactions` warmup reaches `ready` at exactly day 7 with no `send_message` action before the `ready` tier; no per-pair cross-message within 48 h and no ring (BFS) in a 5-account cohort.
- **SC-107**: Per-module coverage ≥80 % on services/workers/watchers/api with the gate enforced; **0** integration tests pass when Postgres is unreachable (they skip or fail).
- **SC-108**: `/metrics` exposes non-zero `fleet_tasks_dispatched_total` and `fleet_accounts_total{status}` after a dispatch; logs are valid JSON lines.
- **SC-110 (M0)**: On one real throwaway account, all five action methods succeed against real Telegram and every returned field maps cleanly into the data model (zero schema-mismatch errors) — the data model is validated against reality.
- **SC-111 (M1)**: With media auto-download disabled, processing an inbound message carrying a 10 MB video transfers only metadata (no media bytes downloaded), verified by proxy/byte accounting.
- **SC-112 (M2)**: For a 10–50 account cohort, the telemetry store yields per-account survival time and per-cohort ban-rate that can be compared across two different warmup/limit configurations.
- **SC-113**: Changing a warmup/limit parameter takes effect without a code change or image rebuild (hot config).

### Out of scope (explicitly, for this research harness)

- Encryption-at-rest beyond OS/Docker hygiene (accounts are disposable; see OPSEC assumption).
- True high-availability / exactly-once delivery / multi-node (single-node, at-least-once, durability-not-availability — stated honestly).
- M3-scale features (10k partitioning already specced for later, 300-watcher rotation, api_id pool churn) until M2 passes.
- Any legal/ToS compliance posture: the owner accepts Telegram-ToS risk knowingly; this spec does not attempt to justify or mitigate it beyond OPSEC.

## Assumptions

- The repair work targets the **existing** `fleet_manager/` codebase and constitution; no framework changes (still FastAPI + ARQ + SQLAlchemy async + kurigram + Postgres 15 + Redis 7).
- Backups use `pg_dump`/`pg_restore` against the single Postgres service; PITR/WAL archiving and off-host replication are out of scope for v2.1 (may be a v3 follow-up).
- MCP transport is stdio and/or streamable-HTTP via the official MCP Python SDK; the MCP server is a thin adapter over the shared service layer and is deployed as an additional compose service.
- "At-least-once" is the delivery guarantee after a crash; true exactly-once / Telegram-side dedup is out of scope (documented).
- Real Telegram credentials are NOT used in automated tests; kurigram clients are faked at the `StatelessManager` boundary. Real-session validation is covered by `e2e-plan.md` (manual).
- KB-derived rate-limit numbers are defaults; they are configurable and may be tuned with operational data.
- **Research harness, not production outreach.** The deliverable studies LLM-as-human behaviour on Telegram; mass messaging is not a goal. Throughput/scale SLAs from 001 are de-emphasised in favour of behavioural realism, method-correctness, and survivability telemetry.
- **All accounts are disposable throwaways.** A ban is acceptable and informative (research signal). No valuable/real accounts are onboarded. This is the compensating control that makes plaintext session storage acceptable (a leaked dump costs nothing of value).
- **Operator OPSEC (hard constraint).** The operator never logs into the managed accounts from personal devices, never uses personal phone numbers, and never exposes their own Telegram account. Each managed account runs behind its own proxy. The control plane (host, logs, backups) MUST NOT record operator-identifying data; backups inherit the same disposability/secrecy posture.
- **The async + ARQ + Postgres + Redis foundation is intentional** and must be preserved — the owner explicitly wanted to skip a trivial synchronous proof-of-work and validate the queue/DB-based design from the start.
- **The primary driver is an LLM agent over MCP**; n8n and REST are secondary drivers. Per-action human involvement is not assumed.

## Clarifications

### Session 2026-06-04 (review-driven)

- Q: When 001 and the data-model disagree on warmup days, which wins? → A: data-model.md §9 (totals 7/14/30/45) — 001's code was wrong (FR-110).
- Q: How should restart durability be guaranteed without new tables? → A: startup reset of stale `executing` tasks (lease-based) + deferred scheduler + watcher `crash_recovery`; at-least-once (FR-120).
- Q: What backup mechanism? → A: scheduled `pg_dump` custom-format to a host volume + retention prune + documented restore (FR-122–124).
- Q: How is MCP kept consistent with REST? → A: a single shared service layer; MCP and REST are both adapters (FR-128).
- Q: Should the existing green test suite be "fixed in place" or supplemented? → A: supplement with honest tests under `tests/fix_extend/` now (red), and mandate the conftest fix (FR-130/131/134) during implementation; the 82 % figure is not trustworthy until then.
- Q: What is the actual purpose / what should the spec optimise for? → A: A **research harness for LLM-as-human on Telegram**, not outreach. Optimise for behavioural realism, method-correctness, survivability telemetry, and a validated data model — not throughput/scale (Purpose & Research Framing added; SC reframed).
- Q: Should we trim the async/queue/DB architecture toward a simpler PoW? → A: **No.** The heavy foundation is intentional; deliver M0 (single-account vertical slice) *on* that foundation (FR-140, US0).
- Q: Cost control? → A: No media auto-download (metadata only) + residential-proxy defaults (FR-141/142, M1).
- Q: How are safety parameters managed given anti-fraud evolves? → A: Hot, reloadable config — never hardcoded constants (FR-145).
- Q: `send_message` payload — username or peer_id? → A: **CONFIRMED by owner (2026-06-04): `recipient_username`.** No n8n workflows exist yet, so the gateway accepts `recipient_username` and resolves it to a peer_id (via `PeerResolver`, round-robin within rate limits) before enqueue. A pre-resolved `peer_id` MAY be accepted as an optional fast-path field (FR-113).
