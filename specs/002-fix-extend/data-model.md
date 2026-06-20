# Data Model Delta: Fix & Extend (v2.1)

**Phase**: 1 — Design
**Branch**: `002-fix-extend`
**Date**: 2026-06-04

This document records only the **changes** to the 001 data model. Everything not listed here is unchanged and remains authoritative in `specs/001-fleet-orchestrator/data-model.md`.

---

## D1. PeerAccessHash — make it match the spec (FR-109)

**Current (001 code, wrong)**: plain table with surrogate `id`, FK `global_peer_id`, `UniqueConstraint(global_peer_id, account_id)`, no partitioning.

**Required (data-model.md §7)**:

```sql
CREATE TABLE peer_access_hashes (
    account_id   BIGINT NOT NULL REFERENCES accounts(id),
    peer_id      BIGINT NOT NULL,
    access_hash  BIGINT NOT NULL,
    is_min       BOOLEAN NOT NULL DEFAULT FALSE,
    obtained_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (account_id, peer_id)
) PARTITION BY RANGE (account_id);
-- pah_0k … pah_9k, 1000 accounts each (see §7)
```

- Composite PK `(account_id, peer_id)`; **no** surrogate `id`.
- Range-partitioned by `account_id` (10 partitions) → structural Principle IV enforcement.
- ORM note: SQLAlchemy cannot declare partitioning natively; the **Alembic migration** creates the parent + partitions in raw SQL; the ORM maps the parent table.

## D2. GlobalPeer — uniqueness (FR-114)

`global_peers.peer_id` MUST carry a UNIQUE constraint (and `username` already UNIQUE). Prevents duplicate username→peer_id rows under concurrent resolves.

## D3. Task — recovery semantics (no column change) (FR-120)

- `started_at` is used as the recovery lease anchor: an `executing` task with `started_at < now() - lease` is reset to `queued`.
- `deferred_until` drives the deferred scheduler (FR-105): `deferred` rows with `deferred_until <= now()` transition `deferred → queued` then enqueue. The transition MUST be a single locked update (`... FOR UPDATE SKIP LOCKED`) for idempotency.
- No new columns required.

## D4. WebhookDelivery — becomes retry source-of-truth (FR-111)

Columns already exist in 001 (`attempts`, `max_attempts`, `status`, `next_attempt_at`, `last_error`, `delivered_at`). Change is behavioural: `WebhookSender` MUST read/write this row each attempt so retry state survives a restart. A background sweeper re-attempts `pending` deliveries whose `next_attempt_at <= now()` using the FR-024 schedule (30/60/120/240/480 s).

## D5. WarmupSchedule (code constant) — correct values (FR-110)

Replace the 001 code constant with the exact structure from `specs/001-fleet-orchestrator/data-model.md §9` (authoritative): totals **reactions 7 / join_groups 14 / cold_dm 30 / inviting 45** days, with the per-tier action lists (`profile_setup`, `subscribe_channels`, `read`, `react`, `forward`, `cross_message_reply`, `join_group`, `send_message`, `invite_to_group`). Tier advancement uses cumulative day thresholds derived from the per-tier `days` so the *total* equals the table.

## D6. Rate-limit counters — KB-derived defaults (FR-110 sc2)

No schema change (Redis counters already defined in 001). Defaults move into config:

| Config key | Default (new acct) | Notes |
|---|---|---|
| `LIMIT_MSG_DAILY` | 30 | ramps with tier; Premium ≤100 |
| `LIMIT_INVITE_DAILY` | 20 | 5–40 range |
| `LIMIT_JOIN_DAILY` | 75 | 50–100 range |
| `LIMIT_REACT_DAILY` | 300 | 250–500 range |
| `LIMIT_RESOLVE_PER_MIN` | 3 | 2–5/min; aged ≤200/day |

## D7. Operational artifacts (not DB tables)

- **BackupArtifact**: `${BACKUP_DIR}/fleet_<UTC timestamp>.dump` (pg_dump -Fc). Retention pruned per FR-123.
- **RecoveryLease**: config `RECOVERY_LEASE_SECONDS` (default 600, MUST be > `job_timeout`).

## D8. Config additions

```
# Recovery
RECOVERY_LEASE_SECONDS=600
DEFERRED_SCHEDULER_INTERVAL_SECONDS=30
# Backups
BACKUP_INTERVAL_SECONDS=86400
BACKUP_RETENTION_DAYS=7
BACKUP_KEEP_MIN=3
BACKUP_DIR=/backups
# MCP
MCP_ENABLED=true
MCP_API_KEY=            # falls back to API_KEY if empty
MCP_HTTP_PORT=8001
# Rate limits (see D6)
LIMIT_MSG_DAILY=30
LIMIT_INVITE_DAILY=20
LIMIT_JOIN_DAILY=75
LIMIT_REACT_DAILY=300
LIMIT_RESOLVE_PER_MIN=3
```

## Referential integrity (unchanged)

All 001 FKs remain. The only structural changes are D1 (partition + composite PK) and D2 (unique). Both are expressed in the new Alembic initial migration (FR-108).

---

## D9. Research-framing additions (M0–M2)

### D9.1 Media-download suppression (FR-141) — config, no schema change
```
MEDIA_AUTODOWNLOAD=false          # never implicitly download_media()
MEDIA_METADATA_ONLY=true          # extract file_id/mime/size/duration/caption/flags only
```
Inbound payloads carry media **metadata** only; an explicit `download_media` action (new TaskType, internal/opt-in) fetches bytes on demand.

### D9.2 Proxy posture (FR-142) — config
```
DEFAULT_PROXY_TYPE=residential
PROXY_CONNECT_TIMEOUT_S=15        # tolerant of cheap-residential latency
PROXY_READ_TIMEOUT_S=30
PROXY_HEALTH_RETRIES=2
```

### D9.3 TelemetryEvent (FR-143) — NEW table (the research instrument)
```sql
CREATE TABLE telemetry_events (
    id            BIGSERIAL PRIMARY KEY,
    account_id    BIGINT REFERENCES accounts(id),
    cohort        VARCHAR(64),               -- experiment cohort label
    event_type    VARCHAR(40) NOT NULL,      -- onboarded|warmup_tier|flood|sleeping|banned|action|survival_tick
    cause         VARCHAR(200),              -- error class / reason
    action_type   VARCHAR(30),               -- when event_type='action'
    target_kind   VARCHAR(30),               -- user|group|channel (no PII payload)
    outcome       VARCHAR(30),               -- ok|flood|peer_invalid|banned|deferred
    warmup_params JSONB,                     -- safety params in force at the time
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_telemetry_account ON telemetry_events(account_id, created_at);
CREATE INDEX idx_telemetry_cohort  ON telemetry_events(cohort, event_type);
```
- `accounts` gains denormalised `cohort VARCHAR(64)` and `first_seen_at`/`banned_at` (for survival-time = banned_at − first_seen_at).
- Exportable (CSV/JSON) for cross-cohort comparison (SC-112). Stores **no message content / no PII** — only behavioural shape, consistent with OPSEC.

### D9.4 Hot-config for safety params (FR-145)
Warmup schedules + rate limits load from `config/safety.yaml` (or env/DB) and are reloadable (SIGHUP / endpoint) without rebuild. The corrected data-model §9 values are the **default file contents**, not code constants.

### D9.5 Config additions (summary)
```
MEDIA_AUTODOWNLOAD=false
MEDIA_METADATA_ONLY=true
DEFAULT_PROXY_TYPE=residential
PROXY_CONNECT_TIMEOUT_S=15
PROXY_READ_TIMEOUT_S=30
SAFETY_CONFIG_PATH=config/safety.yaml   # warmup + limits, hot-reloadable
EXPERIMENT_COHORT=default
```
