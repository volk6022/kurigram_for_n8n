<!--
SYNC IMPACT REPORT
==================
Version change:       1.0.0 → 1.1.0
Bump type:            MINOR — Principle VII added; Principle II corrected (tz_offset claim removed).

Principles added:
  VII. Test-First Development (TDD)         (new — 2026-05-04)

Principles modified:
  II.  Geo-Coherence Enforcement            (corrected: removed invalid `tz_offset` in initConnection claim;
                                             kurigram does not expose this parameter. Replaced with correct
                                             guidance: proxy_tz_offset used only by WorkingHoursGuard.)

Deferred TODOs:
  None.

---

Previous entry (1.0.0):
Version change:       N/A (initial fill from template) → 1.0.0
Bump type:            MINOR — first concrete content; all sections filled, 6 principles defined.
Principles added:     I–VI (all new at 1.0.0)
-->

# Kurigram for n8n Constitution

## Core Principles

### I. Stateless Worker Execution

Workers MUST create a Kurigram client per task, execute the operation, and immediately
close the connection. No persistent Telegram sessions are permitted inside workers.

All persistent state (session_string, device fingerprint, access_hash) MUST be loaded
from PostgreSQL at task start via `StatelessManager` and written back before the
connection is closed. Peerdata collected passively during the operation (from MTProto
update objects) MUST be flushed to the database within the same task context.

**Rationale**: Stateless workers eliminate session-leak bugs, enable horizontal scaling
within hardware constraints, and prevent cross-task state contamination that could
trigger Telegram anti-fraud signals.

### II. Geo-Coherence Enforcement

Every account action MUST pass `GeoMatchValidator` before execution is attempted.

- Phone country (ISO 3166-1 alpha-2) MUST match proxy IP country → **CRITICAL** check.
- Datacenter ASN proxy assignments MUST be rated **HIGH** risk.
- A **CRITICAL** result MUST reject the task, transition the account to `sleeping`,
  and emit an alert webhook to n8n immediately.
- **HIGH** and **WARNING** results MUST be logged; execution may proceed at reduced
  priority with monitoring.

`proxy_tz_offset` derived from GeoIP MUST be stored on the account record and used by
`WorkingHoursGuard` to compute the account's local time for task scheduling. It is NOT
passed to kurigram's `Client` constructor (kurigram handles `initConnection` internally).
Timezone coherence for Telegram's fingerprint is achieved via `lang_code` and
`system_lang_code` fields, which MUST match the proxy's geographic region.

**Rationale**: Geographic inconsistency between phone number origin and proxy location
is among the highest-probability Telegram ban triggers. Enforcement at the gateway
prevents any worker from executing a geo-unsafe action.

### III. Device Fingerprint Immutability

Device fingerprint fields (`device_model`, `system_version`, `app_version`,
`lang_code`, `system_lang_code`) MUST be set exactly once at account creation using
`DeviceFingerprintGenerator` with valid combos sourced from `device_combos.json`.

These fields MUST NEVER be modified after initial assignment for any existing account.
A single `api_id` MUST NOT be shared across more than 200 accounts. The preferred
`api_id` is the official Android client ID (6); a pool of 50–100 registered api_ids
MUST be maintained for diversification across 10,000 accounts.

**Rationale**: Telegram's anti-fraud system links device parameters to session identity.
Any post-creation modification of fingerprint fields is a confirmed ban trigger.
api_id concentration (>200 accounts) creates a single point of failure for cascading
bans if the api_id is flagged.

### IV. Access Hash Isolation

`access_hash` values are per-account and MUST be stored in the partitioned PostgreSQL
table `peer_access_hashes` (partitioned by `account_id`, 10 partitions of 1,000
accounts each).

`access_hash` MUST NEVER be shared or reused between accounts under any circumstances.
`access_hash` MUST NOT be stored in Redis.

Any `PEER_ID_INVALID` error MUST trigger immediate invalidation of the affected
`(account_id, peer_id)` row and schedule a re-resolution task.

**Rationale**: Telegram's MTProto protocol issues account-scoped `access_hash` values.
Cross-account reuse is a protocol violation that produces `PEER_ID_INVALID` errors
and may trigger anti-fraud signals. Per-account partitioning ensures query performance
at scale (10,000 accounts × N peers).

### V. Rate Limit Compliance & Adaptive Warmup

All account actions MUST comply with Telegram API rate limits for the account's age
tier. Limits MUST be enforced at the Worker and Watcher level using per-account Redis
rate-limit counters.

The adaptive warmup pipeline (`fresh → basic → intermediate → ready`) MUST be
completed according to the use_case schedule before any account transitions to full
workload:

| use_case    | Total warmup |
|-------------|-------------|
| reactions   | 7 days      |
| join_groups | 14 days     |
| cold_dm     | 30 days     |
| inviting    | 30–60 days  |

`FloodWait(X)` responses MUST be honored exactly — no retry attempt before the
specified wait time expires. Escalating FloodWait MUST trigger account status
transition to `flood` (until `flood_until`) and a notification to n8n.

Anti-ring rule: warmup cross-account messaging MUST follow a tree pattern
(A→B→C→D), never a ring (A→B→A). Each account pair MUST communicate no more than
once every 2 days, with random delays of 30–120 seconds between messages.

**Rationale**: Exceeding rate limits triggers escalating FloodWait bans and permanent
account bans. The warmup pipeline builds account CQS (Channel Quality Score)
progressively to reduce ban probability. Honoring FloodWait is non-negotiable —
retrying early causes exponential escalation.

### VI. Proxy Isolation (1:1 Rule)

Each Telegram account MUST be assigned exactly one proxy. One proxy MUST serve
exactly one account. This mapping MUST NOT change without full geo-revalidation
via `GeoMatchValidator`.

`ProxyManager` MUST perform a health check for every proxy every 5 minutes. A proxy
that fails a health check MUST transition its account to `sleeping` and emit an alert
to n8n for manual review or automated reassignment.

Proxy type priority for sensitive operations (registration, cold DM, inviting):
1. Mobile 4G/5G (highest trust)
2. Static residential (ISP)
3. Rotating residential
4. Datacenter — permitted ONLY for non-account tasks (scraping, resolution checks)

**Rationale**: Shared proxies create correlated ban events. If one account is flagged
by Telegram, all accounts on the same IP face elevated risk. The 1:1 rule contains
the blast radius of any single ban to one account. Datacenter IPs are detectably
non-residential and MUST NOT be used for account-facing operations.

## Infrastructure & Capacity Constraints

Current hardware (6 CPU / 10 GB RAM) imposes the following hard limits that MUST NOT
be exceeded without documented capacity review:

- Watcher processes MUST NOT exceed **300 simultaneous sessions** (≈3 GB RAM at
  ~10 MB/session). The remaining accounts in the active pool of up to 1,000 MUST
  rotate every 2–4 hours.
- ARQ Workers are limited to **2 processes** on current hardware. Expansion to 4
  requires verified CPU headroom (12+ cores).
- `peer_access_hashes` MUST use `PARTITION BY RANGE (account_id)` with 10 partitions
  of 1,000 accounts each to maintain query performance.
- Redis MUST be used for: ARQ task queues, `u2p:{username}` peer cache (TTL 24h),
  per-account rate-limit counters, and proxy health flags (TTL 5 min).
- `access_hash` and session strings MUST reside exclusively in PostgreSQL.

Any architectural change that affects memory or CPU allocation MUST include a revised
RAM/CPU budget in the associated plan document.

## n8n Integration Contract

n8n is the sole orchestration controller. The following integration rules are
non-negotiable:

- All task dispatch MUST enter the system via `POST /v1/action` on the FastAPI Gateway.
- The Gateway MUST respond with `202 Accepted` and a Task ID synchronously. Actual
  results MUST be delivered asynchronously via HTTP webhook back to n8n.
- Workers MUST send result webhooks to n8n upon task completion (success or failure).
- Watchers MUST send incoming-message webhooks to n8n for every qualifying update.
- Ban events, geo-mismatch rejections, proxy failures, and FloodWait transitions MUST
  each trigger a distinct, structured webhook notification to n8n immediately for
  workflow-level handling (no silent failures).

### VII. Test-First Development (TDD)

Every feature implementation MUST follow the red-green-refactor TDD cycle.

- A failing automated test MUST exist for each acceptance scenario in `spec.md`
  BEFORE any corresponding implementation code is written.
- Integration tests MUST use real PostgreSQL and Redis instances. Mocking the
  persistence layer (SQLAlchemy session, Redis client) is PROHIBITED — use the
  test-profile Docker services instead.
- Minimum line coverage for `services/`, `workers/`, `watchers/`, and `api/`
  modules MUST be 80%. The CI pipeline MUST fail if coverage drops below this threshold.
- Test functions MUST follow the naming convention:
  `test_s<story_number>_sc<scenario_number>_<brief_name>` for user-story tests,
  or `test_<module>_<behaviour>` for unit tests.
- Outbound HTTP calls (webhook delivery) are the only permitted mock target;
  use `respx` to intercept `httpx` requests in tests.

**Rationale**: TDD prevents specification drift — the tests are the machine-readable
form of the acceptance criteria. When a test exists before the code, the spec is
continuously verified and cannot silently diverge from the implementation.

## Governance

This constitution supersedes all other development practices, verbal agreements, and
prior documentation for the Kurigram for n8n project.

**Amendment procedure**: Any change to a Core Principle requires: (1) documented
rationale citing a specific incident, new Telegram API behavior, or empirical
warmup data; (2) a migration plan for affected accounts and code; (3) an update to
this constitution with an appropriate version bump per the versioning policy below.

**Versioning policy**:
- MAJOR: Removal or redefinition of an existing Core Principle.
- MINOR: Addition of a new principle or materially expanded guidance.
- PATCH: Clarifications, wording fixes, non-semantic refinements.

**Compliance review**: All PRs modifying `app/services/`, `app/workers/`,
`app/watchers/`, or `app/api/` MUST include a Constitution Check section in the
associated plan document, verifying compliance with all seven Core Principles.
Exceptions (intentional principle violations justified by necessity) MUST be
documented in the Complexity Tracking table of the relevant plan.

**Version**: 1.1.0 | **Ratified**: 2026-04-08 | **Last Amended**: 2026-05-04
