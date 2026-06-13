# Research: Fix & Extend (v2.1)

**Phase**: 0 — Research
**Branch**: `002-fix-extend`
**Date**: 2026-06-04

This phase resolves the technical unknowns introduced by the three new capabilities (restart durability, backups, MCP) and grounds the ban-safety hardening in the knowledge base.

---

## R1 — Restart durability without new schema

**Decision**: Use a *lease-based reset of orphaned `executing` tasks* at startup, combined with the deferred-task scheduler and the existing watcher `crash_recovery()`.

**Rationale**:
- ARQ persists its job queue in Redis but does **not** re-deliver jobs that were already pulled by a worker that then died; such tasks are left in `executing` in Postgres (the source of truth).
- A startup routine `UPDATE tasks SET status='queued' WHERE status='executing' AND started_at < now() - lease` is simple, idempotent, and requires no new columns (`started_at` already exists).
- Lease MUST exceed `job_timeout` (300 s) plus margin so a *legitimately running* task is never reset; default lease = 600 s.

**Alternatives rejected**:
- A separate "heartbeat per task" table — more moving parts, more writes, no benefit at this scale.
- Relying on ARQ `keep_result`/retries alone — does not cover tasks stuck in `executing`.

**Open risk**: at-least-once means a task interrupted *after* the Telegram side-effect but *before* the DB commit can re-run. Documented; true exactly-once needs Telegram-side idempotency (out of scope).

---

## R2 — Watcher graceful shutdown & shard ownership

**Decision**: Trap SIGTERM and the memory-threshold path through one `graceful_shutdown()` that (1) clears `watcher:shard:{pid}` in Redis, (2) `await client.stop()` for each kurigram client, (3) exits. Reduce shard TTL to ~120 s and refresh via the 60 s heartbeat so a hard-killed PID is reclaimed within ~2 min, not 2 h.

**Rationale**: 001 sets shard TTL 7200 s; a SIGKILLed watcher leaves accounts unmonitored for up to 2 h. `crash_recovery()` already exists but is never called — wire it into `watcher_process.main()` and disambiguate reused PIDs by storing process start-time alongside the PID.

---

## R3 — PostgreSQL backups

**Decision**: A dedicated `backup` compose service running `pg_dump -Fc` (custom format, MVCC-consistent) on a cron-like loop to a host-mounted `./backups` volume, timestamped `fleet_YYYYmmdd_HHMMSS.dump`; prune with `find -mtime +RETENTION -delete` keeping ≥ newest N. Restore: `pg_restore --clean --if-exists -d <db> <dump>` then `alembic upgrade head`.

**Rationale**: `pg_dump -Fc` is consistent under concurrent writes (single transaction snapshot), portable, and restorable selectively. It is the standard for single-node Postgres and matches 001's "single Docker Compose" constraint.

**Alternatives rejected**:
- Volume file copy — risks torn writes; not consistent.
- WAL/PITR (`pg_basebackup` + archive) — superior RPO but operationally heavier; deferred to v3.
- Logical replication to a standby — needs a second node; out of scope (single-node constraint).

**Config**: `BACKUP_INTERVAL_SECONDS` (default 86400), `BACKUP_RETENTION_DAYS` (default 7), `BACKUP_KEEP_MIN` (default 3), `BACKUP_DIR` (default `/backups`).

---

## R4 — MCP server

**Decision**: Add an MCP server (official `mcp` Python SDK) as a thin adapter exposing fleet tools over stdio and streamable-HTTP, delegating to a new shared `app/services/fleet_service.py` that both the FastAPI routers and the MCP tools call.

**Rationale**:
- The owner wants n8n + MCP + API parity. The only safe way to guarantee parity (SC-105) is a single service layer; REST handlers and MCP tools become adapters.
- Tools: `dispatch_action`, `get_task_status`, `onboard_account`, `get_fleet_status`, `get_account`, `add_reserve_proxy`. Inputs are Pydantic models reused from the REST layer.
- Auth: MCP tools require the static API key (or a dedicated `MCP_API_KEY`), validated in the adapter before delegating.

**Alternatives rejected**:
- Duplicating logic in the MCP layer — guarantees drift; violates FR-128.
- Exposing MCP only over stdio — limits remote/containerised use; provide HTTP too.

**Dependency**: add `mcp>=1.x` to `pyproject.toml`. Deployed as compose service `mcp` sharing the app image.

---

## R5 — Ban-safety numbers (from knowledge base)

Source notes in `own_knowledge_base/wiki/tg-leadgen/` (high confidence, Apr–May 2026). These become configurable defaults for rate-limit counters and the geo/proxy policy.

| Action | New-account default/day | Aged/Premium | Rate cap | Source |
|---|---|---|---|---|
| Cold DM (non-contacts) | 20–40 | ≤100 | 1 msg/s | `telegram-account-limits.md` |
| Group invites | 5–40 | ≤50–70 | — | `telegram-account-limits.md` |
| Join groups/channels | 50–100 | ≤200 | 5–10/h before FloodWait | `telegram-account-limits.md` |
| Reactions | 250–500 | ≤1000 | — | `telegram-account-limits.md` |
| `resolveUsername` | 2–5 /min | ≤200/day (2y+) | rapid → 38 s→~6 min→~46 min FloodWait | `telegram-fleet-orchestrator.md` |

**Warmup** (`telegram-farm-monetization.md`): 14-day baseline; setup d1–2, basic activity d3–7 (5 cold DMs then +2–3/week), mutual exchange d8–14 with 30–120 s delays — corroborates data-model.md §9 totals and confirms the 001 code regression (FR-110).

**Proxy trust order** (`proxy-selection.md`, `mtproto-proxy-sources.md`): mobile 4G/5G > static residential (ISP) > rotating residential > datacenter (blacklisted). Datacenter ASNs: AWS, GCP, Azure, DigitalOcean, Hetzner, OVH, Linode, Vultr, Alibaba. Sticky session 30–60 min for auth/checkout. → reinforces geo HIGH (datacenter) / CRITICAL (country mismatch) and the `datacenter → non-account-tasks only` rule.

**Fingerprint coherence & freshness** (`telegram-mtproto-trust-score.md`): `initConnection` params must tell one story (device_model/system_version/app_version/lang_code/system_lang_code/tz all consistent with phone+IP region). April-2026 currency: Android app 12.6.x, SDK 34/35; Pyrogram archived/unsafe → kurigram. → add a maintenance requirement that `device_combos.json` and `app_version` be reviewed quarterly; immutability still applies per Principle III.

**Trust score** (`telegram-mtproto-trust-score.md`): SIM type > account age (first 7 days critical) > behavioural activity > geo consistency; Telegram Premium ≈ +30 % unban success. → informs warmup tier gating and an optional `is_premium` higher-limit path (already a column in 001).

---

## R6 — Test infrastructure

**Decision**: New honest fixtures: skip-with-reason when infra absent (never silent pass); run Alembic migrations once per session against `fleet_test`; deterministic env via monkeypatch; fake kurigram at the `StatelessManager` boundary so worker task functions are exercised by real integration tests (DB real, Telegram faked, webhooks via `respx`). Enforce per-module coverage with `--cov-fail-under=80` plus a per-package check.

**Rationale**: directly closes T1–T5 and FR-130–135; the only sanctioned mock target stays outbound HTTP (webhooks) and the Telegram network boundary (since real MTProto cannot run in CI) — the persistence layer is never mocked.

---

## R7 — Traffic/cost reduction (M1)

**Decision**: Disable kurigram media auto-download globally; the watcher's update handler and workers extract **metadata only** (file_id, mime, size, duration, caption, flags). A specific media is fetched only via an explicit opt-in `download_media` action.

**Rationale**: For a research harness watching many accounts, auto-downloading audio/video/photo dominates proxy traffic and cost (residential proxies bill per GB; KB `proxy-selection.md` shows $2–5/GB). Behaviour study needs the *fact and metadata* of a media message, rarely the bytes. kurigram only downloads when you call `download_media()`, so the requirement is mostly "never call it implicitly + don't request large updates" — cheap to honour.

**Proxy posture**: default to residential (cheapest viable for account ops); make connect/read timeouts and retry counts configurable because cheap residential IPs have higher latency/variance than mobile. Datacenter stays barred for account ops (Principle VI).

## R8 — LLM-as-human framing & telemetry (M2, the actual experiment)

**Decision**: Treat ban/behaviour data as the *primary product*. Add a lightweight telemetry store (a `telemetry_events` table + per-account survival fields, or a time-series export) capturing: account lifecycle transitions with cause+timestamp, the warmup/limit parameters in force at the time, and a per-action log (type, target-kind, outcome). Make warmup/limits **hot-reloadable config** so two cohorts can run under different parameters and be compared.

**Rationale**: The owner's goal is observing LLM behaviour under "ordinary human" constraints, with bans as informative signals. That is an experiment, and an experiment needs measured outcomes per varied parameter — exactly the ban-feedback loop flagged in review. Hardcoding warmup constants (the 001 instinct, FR-110) makes the experiment impossible to run; hence FR-145.

**MCP-first**: since the LLM agent *is* the user, MCP must let an agent dispatch, observe inbound, query status/results, and read its own account state without a human per action (FR-144). Onboarding stays operator-only (real session import).

## R9 — Single-account vertical slice (M0) ahead of scale

**Decision**: Deliver and validate on **one real throwaway account** first; defer all M3-scale machinery (partition routing under load, 300-watcher rotation, api_id-pool churn). The async/ARQ/Postgres/Redis foundation is kept (owner-intentional), but exercised at N=1 before N=10–50 (M2) and N=100+ (M3).

**Rationale**: ~95% of the ban/method/data-model risk resolves at N=1..10. Validating the data model against real Telegram responses (SC-110) is only possible with a real session and is the cheapest place to discover model gaps. Building 10k-scale structures before one message is sent is the precise failure 001 demonstrated.
