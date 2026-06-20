# Research: Telegram Fleet Orchestrator v2.0

**Phase**: 0 — Research & Unknowns Resolution
**Branch**: `001-fleet-orchestrator`
**Date**: 2026-04-08

---

## 1. Task Queue: ARQ vs Celery vs RQ

**Decision**: ARQ (async Redis Queue)
**Rationale**: ARQ is natively asyncio-first, which is mandatory since kurigram is async-only. Celery requires synchronous wrappers or celery-aio-pool for asyncio tasks — extra complexity with no benefit. RQ is also synchronous. ARQ integrates directly with Redis (already in stack), has a built-in health check, job result storage, and retry logic. Startup overhead is minimal (<50 ms).
**Alternatives considered**:
- Celery + celery-aio-pool: More mature ecosystem, but synchronous core adds wrapping overhead. Overkill for 2-worker constraint.
- Dramatiq: asyncio support via dramatiq-aio, but smaller community, less documentation for Telegram-scale use cases.
- Direct Redis Streams: Would require building job lifecycle, retries, and result tracking from scratch.

---

## 2. MTProto Library: kurigram vs Pyrogram vs Telethon

**Decision**: kurigram >= 2.2.19 + TgCrypto
**Rationale**: kurigram is an actively maintained Pyrogram fork addressing bugs in the upstream that affect session stability and flood-wait handling. The codebase is familiar (Pyrogram API surface), supports session-string-based stateless initialization (critical for Principle I), and TgCrypto provides C-extension crypto acceleration. The `StatelessManager` pattern (load session_string from DB, pass to `Client(session_string=...)`, close after task) works out-of-box with kurigram.
**Alternatives considered**:
- Pyrogram: Upstream maintenance reduced; some fork-fixed bugs remain. Same API surface.
- Telethon: Different API surface, asyncio-native, but `StringSession` stateless pattern is possible. Switching cost is high; kurigram is already validated in the v1 codebase.
- gram.js / tdlib: Node.js / C++ — wrong language for the stack.

**Python error class names** (import from `pyrogram.errors`):
- `FloodWait` — `e.value` holds wait seconds (`e.x` was deprecated in older Pyrogram versions)
- `Unauthorized` — session revoked or invalid auth key
- `UserDeactivated` — account permanently deleted/banned by Telegram
- `ChatWriteForbidden` — account cannot post in this chat
- `PeerIdInvalid` — Python class name for `PEER_ID_INVALID` Telegram error code (the string form is used only in webhook `error_code` payloads)

```python
from pyrogram.errors import (
    FloodWait, Unauthorized, UserDeactivated,
    PeerIdInvalid, ChatWriteForbidden,
)
```

---

## 3. GeoIP Resolution: MaxMind GeoLite2 vs ip-api.com

**Decision**: MaxMind GeoLite2 offline (primary) + ip-api.com online (secondary/verification)
**Rationale**: Offline lookup via GeoLite2 has zero latency and no API rate limits — critical for gateway request path where geo-validation blocks task enqueue. ip-api.com is used for secondary verification when GeoLite2 returns ambiguous results (e.g., new IP ranges not yet in the database). The GeoLite2 database is updated weekly externally (per Assumption in spec).
**Required databases**: `GeoLite2-City.mmdb` (country, timezone, coordinates) + `GeoLite2-ASN.mmdb` (ASN, org name for datacenter detection).
**Datacenter detection**: ASN org name matched against known datacenter patterns (AWS, GCP, Azure, DO, Hetzner, OVH, etc.) + is_anonymous_proxy flag from GeoLite2.
**Alternatives considered**:
- ip-api.com only: Rate limited (45 req/min free tier); unacceptable for 10k account validation.
- ipinfo.io: Paid for datacenter detection. MaxMind covers this in the ASN database.

---

## 4. Watcher Architecture: Process Model

**Decision**: 4 Watcher processes × 75 accounts each = 300 simultaneous sessions
**Rationale**: Python GIL prevents true CPU parallelism within a single process. Separate OS processes avoid GIL contention. 4 processes utilize 4 of the 6 available cores (leaving 2 for Workers + Gateway). Each process runs an asyncio event loop managing 75 kurigram clients. At ~10 MB/session × 300 = 3 GB for watchers — within the RAM budget.
**Rotation**: WatcherRotationManager cycles accounts every 2–4 hours. Accounts not in the active 300 slot wait. With 1,000 active accounts, each account gets ~6–12 hours of monitoring coverage per 24-hour period at 300-slot capacity.
**Crash recovery**: Each watcher process registers a PID + account shard in Redis. On startup, `rotation_manager.py` checks for dead shards and redistributes without duplication.
**Alternatives considered**:
- Threads: GIL prevents CPU parallelism; asyncio within a thread still bottlenecks on compute.
- Single process 300 asyncio tasks: Possible but any uncaught exception in the event loop could take down all 300 sessions. Process isolation limits blast radius to 75 sessions per crash.

---

## 5. Warmup Cross-Messaging: Tree vs Ring Detection

**Decision**: Tree communication pattern enforced via `warmup_cross_pairs` table with anti-ring constraint
**Rationale**: A ring (A→B→A or A→B→C→A) is detectable by Telegram's anti-spam heuristics because it produces symmetric, periodic message patterns. A tree (A→B, A→C, B→D, C→E) mimics organic group dynamics. Enforcement: before scheduling a cross-message between accounts X and Y, the system checks `warmup_cross_pairs` for any path from Y back to X (cycle detection via BFS on last-7-days edges). Additionally, per-pair cooldown of 48 hours prevents high-frequency repetition.
**Implementation**: `warmup_cross_pairs(source_account_id, target_account_id, communicated_at)` table. The WarmupPipeline queries this table before assigning a pair and rejects any assignment that would form a cycle.
**Random delays**: 30–120 seconds implemented via `asyncio.sleep(random.uniform(30, 120))` in the warmup worker.

---

## 6. Webhook Retry: Exponential Backoff Strategy

**Decision**: 5 attempts, exponential backoff, base delay 30 s → 1 min → 2 min → 4 min → 8 min (~15 min total)
**Rationale**: FR-024 specifies "5 attempts over approximately 15 minutes." Exponential backoff from 30 s gives: 30 s + 60 s + 120 s + 240 s + 480 s = 930 s ≈ 15.5 min. This matches the requirement. After 5 failures, `webhook_deliveries` row is marked `failed`, full payload is logged as JSON to stdout, and no further retries occur.
**Implementation**: `WebhookSender` uses `httpx.AsyncClient` for outbound calls. Retry state tracked in `webhook_deliveries` table (not in-memory) so delivery survives gateway restarts.
**Alternatives considered**:
- Fixed interval retry: Less robust for transient n8n downtime.
- Immediate fail with dead-letter queue: Overkill for 5-attempt scenario; PostgreSQL-backed retry is sufficient.

---

## 7. Per-Account Task Serialization (FR-021)

**Decision**: Per-account FIFO queue implemented as filtered ARQ queue with database-level lock
**Rationale**: ARQ does not natively support per-account serialization. Solution: when a task is submitted for account X, the gateway checks `tasks` table for any `executing` task for that account. If found, the new task is inserted with status `queued` and not immediately pushed to ARQ. A post-completion hook in the worker fetches the next `queued` task for the same account and enqueues it. Row-level locking (`SELECT FOR UPDATE SKIP LOCKED`) ensures only one worker claims the "next task" for a given account.
**Alternatives considered**:
- One ARQ queue per account: 10,000 queues in Redis → memory overhead, management complexity.
- Account-level Redis lock: Simpler but doesn't survive Redis restart without persistence (Redis persistence adds latency). PostgreSQL-backed queue is more durable.

---

## 8. Proxy Health Check Implementation

**Decision**: Background asyncio task in each service that runs every 5 minutes, checking TCP connect to proxy host:port + optional HTTPS GET via the proxy
**Rationale**: Health check must run for both assigned and reserve proxies (FR-008, FR-026). The 5-minute cycle is a fixed requirement. Implementation: ProxyManager runs a periodic `asyncio.sleep(300)` loop in the gateway process. Each check attempts `asyncio.open_connection(host, port)` with a 10-second timeout. Result cached in Redis as `proxy:health:{proxy_id}` with 6-minute TTL (slightly longer than the cycle to avoid false negatives at boundary).
**On failure**: ProxyManager triggers the failover sequence — attempt reserve pool assignment (with geo-revalidation), then if none available, transition account to `sleeping` and fire webhook.

---

## 9. api_id Pool Management

**Decision**: Pool of 50–100 registered api_ids stored in a separate `api_credentials` table; assignment algorithm ensures ≤200 accounts per api_id
**Rationale**: Constitution Principle III requires ≤200 accounts per api_id. With 10,000 accounts and 50 api_ids, average load is 200 accounts/api_id — at the limit. 100 api_ids gives comfortable headroom (100 accounts/api_id). The api_id is selected at account creation and stored immutably on the account record. No rotation after creation (changing api_id is equivalent to a new client registration).
**api_id 6** (official Android client): Used as the primary api_id for highest-trust operations. Reserved for ≤200 accounts with highest geo-risk scores.

---

## 10. Working Hours Enforcement (FR-014)

**Decision**: Per-account `work_start` / `work_end` (UTC time columns) stored as integers (hour 0–23). Proxy timezone offset (`proxy_tz_offset` in seconds) used to compute local time. Tasks submitted outside the window are deferred — kept in `queued` state with `deferred_until` set to next window open.
**Rationale**: Using UTC storage + tz_offset at check time avoids storing local times that change with DST. The check runs in `base_task.py` (BaseTask) before any action. If `deferred_until` is set and not yet expired, the task stays in the queue.
**Default window**: 08:00–22:00 local proxy time (28,800 – 79,200 seconds from midnight in proxy tz). Stored as system config; per-account override replaces the default.

**Important kurigram constraint**: `proxy_tz_offset` is used ONLY by `WorkingHoursGuard` for task scheduling. It is NOT passed to kurigram's `initConnection` — kurigram (Pyrogram fork) does not expose a `tz_offset` parameter on the `Client` constructor. The `initConnection` TL call is handled internally by the library. Timezone coherence for Telegram's anti-fraud system is achieved via `lang_code` + `system_lang_code` fingerprint fields, not a timezone parameter.

---

## 11. Access Hash Extraction from kurigram Session

**Decision**: Extract peer `access_hash` values from kurigram's in-memory storage before closing the client connection, using `await client.resolve_peer(peer_id)` per encountered peer.

**Rationale**: In kurigram/Pyrogram, `access_hash` values are NOT exposed as attributes on `Message`, `User`, or `Chat` response objects. They are stored internally in `Client.storage` (in-memory session). When `StatelessManager` closes the client via `async with client: ...`, the in-memory storage is discarded unless explicitly flushed first.

**Implementation approach** in `StatelessManager.execute()`:
1. After the task action completes (while `async with client` block is still active):
2. For each `peer_id` encountered in the response (`msg.from_user.id`, `msg.chat.id`), call `peer = await client.resolve_peer(peer_id)` — returns an `InputPeer` object containing `access_hash`.
3. Upsert each `(account_id, peer_id, access_hash)` into `peer_access_hashes` table.
4. `PeerCollector.collect_from_response(account_id, message)` extracts all peer_ids from the response, calls `resolve_peer()` for each, and writes to PostgreSQL.

**Watcher passive collection**: Watcher sessions are long-lived. The update handler calls `client.resolve_peer()` for every `from_user.id` and `chat.id` seen in incoming updates and upserts to DB immediately.

**On `PeerIdInvalid`**: Delete the `(account_id, peer_id)` row from `peer_access_hashes` and enqueue a `resolve_username` task (FR-010).

**Alternatives considered**:
- Direct `client.storage` dict access: Undocumented internal API; breaks across kurigram versions. `resolve_peer()` is the stable public interface.
- Collect from raw `update` objects only: Updates don't always include the full `InputPeer` with `access_hash`; `resolve_peer()` ensures the in-memory storage is queried correctly.

---

## 12. Testing Framework & TDD Strategy

**Decision**: pytest + pytest-asyncio (`asyncio_mode="auto"`) as the sole test runner; TDD (test-first) as the mandatory development discipline per FR-027 and Constitution Principle VII.

**Rationale**: pytest-asyncio is the de-facto standard for testing asyncio Python code. `asyncio_mode="auto"` removes the need for `@pytest.mark.asyncio` on every test function. Set in `pyproject.toml` under `[tool.pytest.ini_options]`.

**No mocks for persistence**: Integration tests use real PostgreSQL 15 and Redis 7 instances via Docker Compose `--profile test`. This validates actual query behaviour, partition routing, and Redis TTL semantics — things mocks hide. Only outbound HTTP calls (webhook delivery) are intercepted using `respx`.

**Test data factories**: `factory-boy` generates consistent, realistic test fixtures. `AccountFactory` produces accounts with valid fingerprints and geo-matched proxies using the same production validators, ensuring test data is always internally consistent.

**Coverage gate**: `pytest --cov=fleet_manager/app --cov-fail-under=80`. Excluded: `db/models.py` (schema declarations), `migrations/`, `scripts/`. New business logic should target 90%+.

**TDD cycle enforced via task ordering**: In `tasks.md`, test tasks appear before implementation tasks in each user story phase. Test naming convention: `test_s<story>_sc<scenario>_<brief_name>` for acceptance scenarios; `test_<module>_<behaviour>` for unit tests.

**Alternatives considered**:
- unittest: Verbose, no native async support. pytest is the ecosystem standard.
- pytest-mock + SQLite in-memory: SQLite lacks PostgreSQL partitioning, `SKIP LOCKED`, and JSONB — mock persistence violates constitution.
- hypothesis: Property-based testing is valuable but out of scope for v2.0 initial build.

---

## All NEEDS CLARIFICATION items resolved

All technical unknowns identified during the Technical Context phase have been resolved above. No open questions remain for Phase 1 design.
