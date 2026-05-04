# Data Model: Telegram Fleet Orchestrator v2.0

**Phase**: 1 — Design & Contracts
**Branch**: `001-fleet-orchestrator`
**Date**: 2026-04-08

---

## Entities Overview

| Entity | Storage | Notes |
|--------|---------|-------|
| `Account` | PostgreSQL | Core account record; fingerprint immutable after creation |
| `ApiCredential` | PostgreSQL | api_id pool; ≤200 accounts per api_id |
| `Proxy` | PostgreSQL | Assigned or reserve; 1:1 with Account when assigned |
| `Task` | PostgreSQL | Unit of work dispatched by n8n via gateway |
| `WebhookDelivery` | PostgreSQL | Outbound webhook retry tracking |
| `GlobalPeer` | PostgreSQL | Shared username → peer_id mapping |
| `PeerAccessHash` | PostgreSQL (partitioned) | Per-account access hashes; never shared |
| `WarmupSchedule` | Code constant | Static per-use-case configuration |
| `WarmupCrossPair` | PostgreSQL | Anti-ring cross-messaging history |

---

## 1. Account

```sql
CREATE TABLE accounts (
    id                  BIGSERIAL PRIMARY KEY,
    phone               VARCHAR(20) UNIQUE NOT NULL,
    phone_country       CHAR(2) NOT NULL,          -- ISO 3166-1 alpha-2
    session_string      TEXT NOT NULL,             -- plaintext, no app-level encryption

    -- API credentials (immutable after assignment)
    api_credential_id   INTEGER NOT NULL REFERENCES api_credentials(id),

    -- Device fingerprint (set ONCE at creation, NEVER modified)
    device_model        VARCHAR(100) NOT NULL,
    system_version      VARCHAR(50) NOT NULL,
    app_version         VARCHAR(50) NOT NULL,
    lang_code           VARCHAR(10) NOT NULL DEFAULT 'en',
    system_lang_code    VARCHAR(10) NOT NULL DEFAULT 'en-US',

    -- Proxy (1:1; NULL only transiently during onboarding)
    proxy_id            INTEGER REFERENCES proxies(id),

    -- Status
    status              VARCHAR(20) NOT NULL DEFAULT 'warmup',
                        -- warmup | active | flood | sleeping | banned
    flood_until         TIMESTAMPTZ,
    ban_reason          VARCHAR(200),

    -- Warmup
    warmup_tier         VARCHAR(20) NOT NULL DEFAULT 'fresh',
                        -- fresh | basic | intermediate | ready
    warmup_started_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    warmup_day          INTEGER NOT NULL DEFAULT 0,
    use_case            VARCHAR(30) NOT NULL,
                        -- reactions | join_groups | cold_dm | inviting

    -- Working hours (local proxy time, stored as hour integers 0-23)
    work_start          SMALLINT NOT NULL DEFAULT 8,
    work_end            SMALLINT NOT NULL DEFAULT 22,
    is_premium          BOOLEAN NOT NULL DEFAULT FALSE,

    -- Daily counters (reset at midnight local proxy time)
    resolve_count_today INTEGER NOT NULL DEFAULT 0,
    messages_sent_today INTEGER NOT NULL DEFAULT 0,
    invites_sent_today  INTEGER NOT NULL DEFAULT 0,

    -- Timestamps
    last_activity_at    TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_accounts_status ON accounts(status);
CREATE INDEX idx_accounts_use_case ON accounts(use_case);
CREATE INDEX idx_accounts_proxy_id ON accounts(proxy_id);
```

**State transitions**:
```
                  ┌─────────────────────────────────────────┐
                  │                                         │
    onboard  ─▶  warmup  ──complete──▶  active  ◀──restore──┤
                    │                     │                 │
                    │            FloodWait│          admin  │
                    │                     ▼          unban  │
                    │                  flood  ─expire──▶ active
                    │                     │
                    ├──geo_mismatch──▶ sleeping ◀──proxy_fail──┤
                    │                     │                    │
                    │              admin  │                    │
                    │           reactivate│                    │
                    │                     ▼                    │
                    └──ban_error──▶   banned                  │
                                         │                    │
                                    admin unban               │
                                         └────────────────────┘
```

**Validation rules**:
- `phone_country` must match `proxies.country` for the assigned proxy (geo-coherence)
- Fingerprint fields (`device_model`, `system_version`, `app_version`, `lang_code`, `system_lang_code`) are immutable — enforced by application guard in `StatelessManager`
- `status = 'banned'` → no tasks dispatched; requires admin un-ban to restore
- `status = 'sleeping'` → no tasks dispatched; requires admin reactivate with healthy proxy

---

## 2. ApiCredential

```sql
CREATE TABLE api_credentials (
    id          SERIAL PRIMARY KEY,
    api_id      INTEGER NOT NULL UNIQUE,
    api_hash    VARCHAR(100) NOT NULL,
    account_count INTEGER NOT NULL DEFAULT 0,  -- denormalized counter
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
```

**Validation rules**:
- `account_count` MUST NOT exceed 200 per api_id (enforced at account creation)
- Preferred api_id 6 (official Android) reserved for first 200 accounts

---

## 3. Proxy

```sql
CREATE TABLE proxies (
    id          SERIAL PRIMARY KEY,
    url         TEXT NOT NULL UNIQUE,    -- socks5://user:pass@ip:port
    host        VARCHAR(255) NOT NULL,
    port        INTEGER NOT NULL,
    country     CHAR(2) NOT NULL,        -- ISO 3166-1 alpha-2
    proxy_type  VARCHAR(20) NOT NULL,    -- mobile_4g | residential | datacenter
    asn         VARCHAR(100),            -- ASN org name
    tz_offset   INTEGER NOT NULL,        -- seconds from UTC for initConnection

    -- State: assigned (bound to account) or reserve (available for failover)
    state       VARCHAR(20) NOT NULL DEFAULT 'reserve',  -- assigned | reserve
    account_id  INTEGER REFERENCES accounts(id),         -- NULL if reserve

    -- Health
    is_healthy  BOOLEAN NOT NULL DEFAULT TRUE,
    last_checked_at TIMESTAMPTZ,
    last_failure_at TIMESTAMPTZ,

    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX idx_proxies_account_id ON proxies(account_id)
    WHERE account_id IS NOT NULL;       -- enforces 1:1 mapping
CREATE INDEX idx_proxies_state ON proxies(state);
CREATE INDEX idx_proxies_country ON proxies(country);
```

**Validation rules**:
- `state = 'assigned'` requires `account_id` to be set; partial UNIQUE index enforces 1:1
- A proxy switching from `reserve` → `assigned` MUST pass `GeoMatchValidator` against target account's `phone_country`
- `datacenter` type proxies MUST NOT be assigned to account-facing operations (only for scraping/resolution)

---

## 4. Task

```sql
CREATE TABLE tasks (
    id              BIGSERIAL PRIMARY KEY,
    external_id     UUID NOT NULL UNIQUE DEFAULT gen_random_uuid(),  -- returned to n8n
    account_id      BIGINT NOT NULL REFERENCES accounts(id),
    task_type       VARCHAR(30) NOT NULL,
                    -- send_message | join_group | react | resolve_username | invite_to_group | warmup_action
                    -- NOTE: warmup_action is generated internally only; POST /v1/action rejects this type.
    payload         JSONB NOT NULL,            -- action-specific parameters
    status          VARCHAR(20) NOT NULL DEFAULT 'queued',
                    -- queued | executing | complete | failed | deferred
    priority        SMALLINT NOT NULL DEFAULT 5,  -- 1=high, 10=low

    -- Scheduling
    deferred_until  TIMESTAMPTZ,               -- set when outside working hours or FloodWait
    retry_count     SMALLINT NOT NULL DEFAULT 0,
    max_retries     SMALLINT NOT NULL DEFAULT 3,

    -- Result
    result          JSONB,                     -- success payload
    error_code      VARCHAR(100),
    error_message   TEXT,

    -- Webhook delivery
    webhook_url     TEXT NOT NULL,
    webhook_delivered BOOLEAN NOT NULL DEFAULT FALSE,

    -- Timestamps
    queued_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    started_at      TIMESTAMPTZ,
    completed_at    TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_tasks_account_status ON tasks(account_id, status);
CREATE INDEX idx_tasks_status ON tasks(status);
CREATE INDEX idx_tasks_deferred ON tasks(deferred_until) WHERE status = 'deferred';
```

**Task lifecycle**:
```
queued ──worker claims──▶ executing ──success──▶ complete
                │                  └──failure──▶ failed (retry → queued)
                │                  └──geo/ban──▶ failed (no retry)
                │                  └──outside hours──▶ deferred
                └──FloodWait──▶ deferred (deferred_until = now + flood_seconds)
```

**Payload schemas** (JSONB — validated by Pydantic at gateway):

```python
# send_message
{"recipient_username": "str", "text": "str", "reply_to_msg_id": "int|null"}

# join_group
{"target": "str"}  # username or invite link

# react
{"peer": "str", "message_id": "int", "reaction": "str"}

# resolve_username
{"username": "str", "requester_task_id": "int"}

# invite_to_group
{"group": "str", "user_username": "str"}
```

---

## 5. WebhookDelivery

```sql
CREATE TABLE webhook_deliveries (
    id              BIGSERIAL PRIMARY KEY,
    task_id         BIGINT REFERENCES tasks(id),
    event_type      VARCHAR(50) NOT NULL,
                    -- task_complete | task_failed | ban_alert | geo_reject
                    -- proxy_fail | proxy_swap | flood_wait | warmup_transition
                    -- incoming_message
    payload         JSONB NOT NULL,
    webhook_url     TEXT NOT NULL,

    -- Retry state
    attempts        SMALLINT NOT NULL DEFAULT 0,
    max_attempts    SMALLINT NOT NULL DEFAULT 5,
    status          VARCHAR(20) NOT NULL DEFAULT 'pending',
                    -- pending | delivered | failed
    next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_error      TEXT,

    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    delivered_at    TIMESTAMPTZ
);

CREATE INDEX idx_webhook_pending ON webhook_deliveries(next_attempt_at)
    WHERE status = 'pending';
```

**Retry schedule** (FR-024): 30 s → 60 s → 120 s → 240 s → 480 s (≈15.5 min total)

---

## 6. GlobalPeer

```sql
CREATE TABLE global_peers (
    peer_id         BIGINT PRIMARY KEY,
    peer_type       SMALLINT NOT NULL,   -- 1=user, 2=chat, 3=channel
    username        VARCHAR(64) UNIQUE,
    display_name    VARCHAR(256),
    last_updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_global_peers_username ON global_peers(username);
```

**Notes**:
- Stores the global `username → peer_id` mapping only
- Does NOT store `access_hash` — that lives exclusively in `PeerAccessHash`
- Mirrored in Redis as `u2p:{username}` (TTL 24h) for fast gateway lookup

---

## 7. PeerAccessHash (partitioned)

```sql
CREATE TABLE peer_access_hashes (
    account_id      BIGINT NOT NULL REFERENCES accounts(id),
    peer_id         BIGINT NOT NULL,
    access_hash     BIGINT NOT NULL,
    is_min          BOOLEAN NOT NULL DEFAULT FALSE,   -- min-constructor (limited ops)
    obtained_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (account_id, peer_id)
) PARTITION BY RANGE (account_id);

-- 10 partitions of 1,000 accounts each
CREATE TABLE pah_0k  PARTITION OF peer_access_hashes FOR VALUES FROM (0)     TO (1000);
CREATE TABLE pah_1k  PARTITION OF peer_access_hashes FOR VALUES FROM (1000)  TO (2000);
CREATE TABLE pah_2k  PARTITION OF peer_access_hashes FOR VALUES FROM (2000)  TO (3000);
CREATE TABLE pah_3k  PARTITION OF peer_access_hashes FOR VALUES FROM (3000)  TO (4000);
CREATE TABLE pah_4k  PARTITION OF peer_access_hashes FOR VALUES FROM (4000)  TO (5000);
CREATE TABLE pah_5k  PARTITION OF peer_access_hashes FOR VALUES FROM (5000)  TO (6000);
CREATE TABLE pah_6k  PARTITION OF peer_access_hashes FOR VALUES FROM (6000)  TO (7000);
CREATE TABLE pah_7k  PARTITION OF peer_access_hashes FOR VALUES FROM (7000)  TO (8000);
CREATE TABLE pah_8k  PARTITION OF peer_access_hashes FOR VALUES FROM (8000)  TO (9000);
CREATE TABLE pah_9k  PARTITION OF peer_access_hashes FOR VALUES FROM (9000)  TO (10000);
```

**Validation rules**:
- `(account_id, peer_id)` is the composite primary key — unique per account
- `access_hash` MUST NOT be shared across account_ids (enforced structurally by partition key)
- On `PEER_ID_INVALID` error: DELETE the row and enqueue a `resolve_username` task
- `is_min = TRUE` rows can only be used for read operations (not write/invite)

---

## 8. WarmupCrossPair

```sql
CREATE TABLE warmup_cross_pairs (
    id              BIGSERIAL PRIMARY KEY,
    source_id       BIGINT NOT NULL REFERENCES accounts(id),
    target_id       BIGINT NOT NULL REFERENCES accounts(id),
    communicated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CONSTRAINT no_self_message CHECK (source_id != target_id)
);

CREATE INDEX idx_wcp_source ON warmup_cross_pairs(source_id, communicated_at);
CREATE INDEX idx_wcp_target ON warmup_cross_pairs(target_id, communicated_at);
```

**Usage**: Before scheduling a warmup cross-message from A to B, the system:
1. Checks if any `(A, B)` or `(B, A)` pair exists with `communicated_at > NOW() - INTERVAL '2 days'` (per-pair cooldown)
2. Performs cycle detection: BFS from B in `warmup_cross_pairs` (last 7 days) to check if a path back to A exists (anti-ring rule)

---

## 9. WarmupSchedule (code constant, not a DB table)

> **Authoritative source**: The `WARMUP_SCHEDULES` constant below takes precedence over
> the summary tier-table in `fleet_orchestrator_v2.md`. The v2.md table omits the `ready`
> phase day-count and uses slightly different per-phase breakdowns. The totals (7/14/30/45 days)
> are identical; only the per-tier distribution differs. Implement from this file.

```python
WARMUP_SCHEDULES = {
    "reactions": {
        "total_days": 7,
        "tiers": {
            "fresh":        {"days": 1, "actions": ["profile_setup", "subscribe_channels", "read"]},
            "basic":        {"days": 2, "actions": ["react", "read", "subscribe_channels"]},
            "intermediate": {"days": 2, "actions": ["react", "forward", "read"]},
            "ready":        {"days": 2, "actions": ["react", "send_message"]},
        }
    },
    "join_groups": {
        "total_days": 14,
        "tiers": {
            "fresh":        {"days": 2, "actions": ["profile_setup", "read"]},
            "basic":        {"days": 4, "actions": ["react", "read", "subscribe_channels"]},
            "intermediate": {"days": 4, "actions": ["join_group", "react", "read"]},
            "ready":        {"days": 4, "actions": ["join_group", "send_message"]},
        }
    },
    "cold_dm": {
        "total_days": 30,
        "tiers": {
            "fresh":        {"days": 5, "actions": ["profile_setup", "read", "subscribe_channels"]},
            "basic":        {"days": 8, "actions": ["react", "read", "cross_message_reply"]},
            "intermediate": {"days": 10, "actions": ["cross_message_reply", "react", "read"]},
            "ready":        {"days": 7, "actions": ["send_message", "react"]},
        }
    },
    "inviting": {
        "total_days": 45,  # 30-60 day range; default midpoint
        "tiers": {
            "fresh":        {"days": 7, "actions": ["profile_setup", "read", "subscribe_channels"]},
            "basic":        {"days": 12, "actions": ["react", "cross_message_reply", "read"]},
            "intermediate": {"days": 14, "actions": ["join_group", "react", "cross_message_reply"]},
            "ready":        {"days": 12, "actions": ["invite_to_group", "send_message"]},
        }
    }
}
```

---

## Redis Schema

| Key pattern | Value type | TTL | Purpose |
|-------------|-----------|-----|---------|
| `u2p:{username}` | Integer (peer_id) | 24 h | Global username→peer_id cache |
| `rate:resolve:{account_id}` | Integer (counter) | 1 h | Per-account resolve rate limit |
| `rate:msg:{account_id}` | Integer (counter) | 24 h | Per-account daily message count |
| `rate:invite:{account_id}` | Integer (counter) | 24 h | Per-account daily invite count |
| `proxy:health:{proxy_id}` | String (OK/FAIL) | 6 min | Proxy health check result |
| `watcher:shard:{process_id}` | JSON (account_ids list) | No TTL | Active watcher shard registry |
| `arq:queue` | Redis List | No TTL | ARQ task queue |

**What is NOT in Redis**: `access_hash`, `session_string`, account records. These require PostgreSQL durability.

---

## Referential Integrity Summary

```
accounts ──FK──▶ api_credentials (api_credential_id)
accounts ──FK──▶ proxies (proxy_id)
proxies ──FK──▶ accounts (account_id, 1:1 partial unique index)
tasks ──FK──▶ accounts (account_id)
webhook_deliveries ──FK──▶ tasks (task_id)
peer_access_hashes ──FK──▶ accounts (account_id)
warmup_cross_pairs ──FK──▶ accounts (source_id, target_id)
```

All foreign keys enforce referential integrity at the PostgreSQL level. Row-level locking (`SELECT FOR UPDATE SKIP LOCKED`) is used in task claim and warmup pair assignment to support concurrent worker access without corruption.
