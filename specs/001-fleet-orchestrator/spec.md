# Feature Specification: Telegram Fleet Orchestrator v2.0

**Feature Branch**: `001-fleet-orchestrator`
**Created**: 2026-04-08
**Status**: Draft
**Input**: User description: "specify all from fleet_orchestrator_v2.md"

## User Scenarios & Testing *(mandatory)*

### User Story 1 — Dispatch Telegram Actions via n8n (Priority: P1)

An n8n operator constructs a workflow that sends outbound Telegram actions
(direct messages, group invites, reactions, username resolutions) through
the fleet. The operator provides the target account identifier, recipient,
and action payload. The system validates the request, queues it for the
appropriate account, and returns an async result to n8n via webhook.

**Why this priority**: This is the core value of the fleet — reliably
executing outbound Telegram actions at scale without manual intervention.
Everything else depends on this working correctly.

**Independent Test**: An n8n workflow can submit a send-message action and
receive a success webhook with a Telegram message ID within a defined SLA,
independently of watcher or warmup subsystems.

> **TDD Note**: Each scenario below is a test specification. Implementation of this story
> MUST NOT begin until the corresponding test functions exist and are failing (red phase).
> Test naming: `test_s1_sc<N>_<brief_name>` in `tests/integration/test_task_dispatch.py`.

**Acceptance Scenarios**:

1. **Given** an active account with matching geo-proxy and completed warmup,
   **When** n8n submits a send-message action,
   **Then** the system returns 202 Accepted with a Task ID, executes the
   message, and delivers a success webhook to n8n containing the message ID.

2. **Given** an account whose phone country does not match its proxy country,
   **When** n8n submits any action for that account,
   **Then** the system rejects the task immediately (no execution), returns
   an error webhook to n8n, and transitions the account to sleeping status.

3. **Given** a target username that has not been previously resolved,
   **When** n8n submits an action requiring that username,
   **Then** the system resolves the username via round-robin across available
   accounts (within per-account daily resolve limits) and retries the action.

4. **Given** the target account receives a FloodWait error from Telegram,
   **When** the worker encounters this error,
   **Then** the account is paused for exactly the specified wait duration,
   the task is rescheduled, and n8n receives a flood-status webhook.

---

### User Story 2 — Real-Time Incoming Message Monitoring (Priority: P2)

An n8n operator configures workflows that respond to incoming Telegram
messages (replies, DMs, group mentions). The fleet maintains persistent
listening sessions for a rotating pool of active accounts. When a qualifying
message arrives, the system fires a structured webhook to n8n so the
operator's workflow can decide how to respond.

**Why this priority**: Inbound message handling enables conversational
automation — the fleet is useless for lead generation if it can only send
but not receive.

**Independent Test**: With watcher processes running for at least one
account, an incoming Telegram message triggers a webhook to n8n containing
sender info, message text, and account identifier, within 5 seconds of
receipt.

> **TDD Note**: Each scenario below is a test specification. Implementation of this story
> MUST NOT begin until the corresponding test functions exist and are failing (red phase).
> Test naming: `test_s2_sc<N>_<brief_name>` in `tests/integration/test_watcher_webhook.py`.

**Acceptance Scenarios**:

1. **Given** an active account enrolled in watcher rotation,
   **When** that account receives a Telegram direct message,
   **Then** n8n receives a webhook within 5 seconds containing the full
   message context (sender, text, timestamp, account ID).

2. **Given** the fleet has 1,000 accounts but hardware supports only 300
   simultaneous watcher sessions,
   **When** the watcher rotation cycle runs,
   **Then** accounts cycle in and out of active monitoring every 2–4 hours,
   ensuring all 1,000 accounts receive monitoring coverage over time.

3. **Given** a watcher process consumes more than 85% of available system
   memory,
   **When** the memory threshold is exceeded,
   **Then** the watcher process restarts gracefully without losing queued
   messages, and monitoring resumes automatically.

---

### User Story 3 — Account Onboarding with Geo-Coherent Proxy Assignment (Priority: P3)

A system administrator imports a new Telegram account (via session string
and phone number) and assigns a proxy. The system validates geographic
coherence between the phone number's country of origin and the proxy's
IP location, generates a unique immutable device fingerprint, and enrols
the account in the warmup pipeline appropriate for its intended use case.

**Why this priority**: Without correct onboarding, every downstream action
risks account bans. Geo validation and fingerprint assignment are the
first line of defence.

**Independent Test**: After submitting a valid session string, phone number,
proxy URL, and use case, the account appears in the system with validated
geo status, a unique device fingerprint, and warmup_tier set to `fresh`.

> **TDD Note**: Each scenario below is a test specification. Implementation of this story
> MUST NOT begin until the corresponding test functions exist and are failing (red phase).
> Test naming: `test_s3_sc<N>_<brief_name>` in `tests/integration/test_onboarding.py`.

**Acceptance Scenarios**:

1. **Given** a session with a Russian phone number (+7) and a Russian
   residential proxy,
   **When** the administrator submits the onboarding request,
   **Then** geo validation passes, a device fingerprint is generated from
   validated device combinations, and the account enters warmup at `fresh`.

2. **Given** a session with a Russian phone number (+7) and a datacenter
   proxy with a US IP address,
   **When** the administrator submits the onboarding request,
   **Then** the system rejects onboarding with a geo-mismatch error, and
   no account record is created.

3. **Given** a batch of 100 new accounts,
   **When** all are onboarded,
   **Then** each account receives a unique device fingerprint, no two
   accounts share the same proxy, and each fingerprint references a valid
   device model from the approved combinations list.

---

### User Story 4 — Adaptive Account Warmup Progression (Priority: P4)

The fleet autonomously progresses accounts through warmup phases
(`fresh → basic → intermediate → ready`) at a rate appropriate for each
account's intended use case. At each phase boundary, the system unlocks
higher-intensity actions. Operators receive webhooks at each transition and
can query warmup status at any time.

**Why this priority**: Skipping or rushing warmup is the primary cause of
early account bans. Automated progression removes human error from this
critical process.

**Independent Test**: An account with use_case=`reactions` (7-day warmup)
reaches warmup_tier=`ready` after 7 days of correctly scheduled warmup
actions, with n8n receiving a webhook at each phase transition.

> **TDD Note**: Each scenario below is a test specification. Implementation of this story
> MUST NOT begin until the corresponding test functions exist and are failing (red phase).
> Test naming: `test_s4_sc<N>_<brief_name>` in `tests/integration/test_warmup_pipeline.py`.

**Acceptance Scenarios**:

1. **Given** an account at warmup_tier=`fresh`,
   **When** the system schedules warmup actions,
   **Then** only non-outbound actions are performed (profile setup, channel
   subscriptions, reading, reactions) and zero cold messages are sent.

2. **Given** an account that has completed the `basic` phase for
   use_case=`cold_dm`,
   **When** the system transitions it to `intermediate`,
   **Then** n8n receives a phase-change webhook and the daily message limit
   increases to 5–10 messages (reply-only style).

3. **Given** two accounts in the same fleet performing warmup cross-messaging,
   **When** the warmup scheduler assigns them to communicate,
   **Then** the communication follows a tree structure (not a ring), with
   random delays of 30–120 seconds between messages, and no pair communicates
   more than once every 2 days.

---

### User Story 5 — Fleet Health Monitoring and Ban Management (Priority: P5)

An n8n operator needs visibility into fleet health: which accounts are
active, flooded, banned, sleeping, or in warmup. When an account is banned
or a proxy fails, the system detects it automatically, marks it correctly,
and sends an alert webhook to n8n. Operators can query fleet status at any
time.

**Why this priority**: Without automated health detection, banned accounts
can go unnoticed, consuming resources and polluting workflow results.

**Independent Test**: When an account receives a ban-equivalent error from
Telegram, the system marks it `banned` within the current task cycle and
delivers a structured alert webhook to n8n before the worker processes the
next task.

> **TDD Note**: Each scenario below is a test specification. Implementation of this story
> MUST NOT begin until the corresponding test functions exist and are failing (red phase).
> Test naming: `test_s5_sc<N>_<brief_name>` in `tests/integration/test_proxy_failover.py`.

**Acceptance Scenarios**:

1. **Given** a worker executes an action and receives an Unauthorized or
   UserDeactivated error,
   **When** the error is caught,
   **Then** the account is immediately marked `banned`, a webhook is sent
   to n8n with the ban reason and account ID, and no further tasks are
   dispatched to that account.

2. **Given** a proxy assigned to an account fails its health check,
   **When** the failure is detected (within 5 minutes),
   **Then** the account transitions to `sleeping`, a webhook alerts n8n,
   and no tasks are dispatched to that account until restored.

3. **Given** a fleet operator queries the status endpoint,
   **When** the request is made,
   **Then** the response includes account counts grouped by status
   (active / warmup / flood / sleeping / banned).

---

### Edge Cases

- What happens when username resolution fails for all accounts due to rate
  limits? The task MUST be retried after the shortest applicable cooldown
  across all eligible accounts expires.
- How does the system handle a task submitted outside an account's working
  hours? The task MUST be deferred to the next working-hours window
  (in the account's proxy timezone), not dropped.
- What if a watcher process crashes mid-rotation? It MUST restart
  automatically; its accounts MUST be redistributed on the next cycle
  without duplication.
- What if an administrator changes an account's proxy? Geo validation MUST
  re-run before the account returns to active status.
- What if a FloodWait exceeds 24 hours? The account MUST remain in `flood`
  status for the full duration; n8n MUST receive the exact expiry timestamp.
- What if the reserve proxy pool is empty when a proxy fails? The account
  MUST transition to `sleeping` immediately with an n8n alert indicating no
  reserve was available; the alert MUST include the failed proxy details to
  help the administrator procure a replacement.
- What if a reserve proxy passes health check but fails geo-validation for
  the affected account? It MUST remain in the reserve pool (available for
  other accounts) and the next geo-compatible reserve MUST be tried; if none
  exist, the account transitions to `sleeping`.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The system MUST accept outbound Telegram action requests from
  n8n via a gateway and return a Task ID synchronously (202 Accepted).
- **FR-002**: The system MUST deliver task results asynchronously to n8n
  via HTTP webhook (success, failure, flood, ban, geo-reject events);
  delivery MUST follow the retry policy defined in FR-024.
- **FR-003**: The system MUST validate geographic coherence (phone country
  vs. proxy country) before executing any action; CRITICAL mismatches MUST
  reject the task without execution and alert n8n.
- **FR-004**: The system MUST maintain persistent listening sessions for a
  rotating pool of accounts and forward all incoming Telegram messages to
  n8n via webhook.
- **FR-005**: The system MUST manage up to 10,000 account records and support
  up to 300 simultaneous watcher sessions within current hardware constraints
  (6 CPU / 10 GB RAM).
- **FR-006**: The system MUST assign an immutable device fingerprint to each
  account at creation from a validated list of approved device combinations;
  fingerprints MUST NOT be modified after assignment.
- **FR-007**: The system MUST enforce a strict 1-proxy-to-1-account mapping
  with geo-validation on every proxy assignment or reassignment.
- **FR-008**: The system MUST perform proxy health checks on a 5-minute cycle
  for all assigned proxies AND all proxies in the reserve pool. When an
  assigned proxy fails, the system MUST first attempt to assign a healthy
  reserve proxy to the affected account (geo-validation MUST re-run per
  FR-003/FR-007). If a healthy geo-compatible reserve proxy is available, the
  account retains `active` status and n8n receives a proxy-swap webhook. If
  no healthy reserve proxy is available, the account transitions to `sleeping`
  and n8n receives a sleeping-alert webhook. A `sleeping` account MUST NOT
  automatically return to `active`; an administrator MUST explicitly call a
  reactivate endpoint (see FR-026).
- **FR-009**: The system MUST resolve Telegram usernames via round-robin
  distribution across available accounts, subject to per-account daily
  limits scaled by account age tier.
- **FR-010**: The system MUST store peer access hashes per-account and MUST
  NOT share access hashes between accounts.
- **FR-011**: The system MUST execute the adaptive warmup pipeline per
  account based on its assigned use case, progressing through tiers
  (fresh → basic → intermediate → ready) and notifying n8n at each
  transition.
- **FR-012**: The system MUST detect account bans (Unauthorized,
  UserDeactivated) and SMS re-verification requests during task execution
  and alert n8n immediately.
- **FR-013**: The system MUST honor all FloodWait durations exactly,
  deferring affected accounts for the specified period without early retry.
- **FR-014**: The system MUST respect per-account working-hour windows using
  the proxy's timezone offset (not server time) when scheduling tasks. The
  system-wide default window is 08:00–22:00 local proxy time. Each account
  MAY override this window (start hour, end hour) at onboarding or via the
  admin API. Tasks submitted outside an account's active window MUST be
  deferred to the next window open, not dropped.
- **FR-015**: The system MUST expose a fleet status endpoint returning account
  counts grouped by status (active / warmup / flood / sleeping / banned).
- **FR-016**: The system MUST support migration of existing `.session` files
  into the account database with automatic fingerprint assignment.
- **FR-017**: Warmup cross-messaging between fleet accounts MUST follow a
  tree communication pattern (not ring), with a minimum 2-day per-pair
  cooldown and randomized 30–120 second message delays.
- **FR-018**: The system MUST collect peer access hashes passively from
  incoming Telegram update objects during watcher and worker sessions.
- **FR-019**: The system MUST support at least 4 outbound use cases with
  distinct warmup schedules: reactions (7 days), join_groups (14 days),
  cold_dm (30 days), inviting (30–60 days).
- **FR-020**: The gateway API MUST require a static API key on all inbound
  requests (Bearer token or `X-API-Key` header); requests without a valid
  key MUST be rejected with HTTP 401 before any processing occurs.
- **FR-021**: Each account MUST have at most one actively executing task at
  a time; additional submitted tasks for that account MUST be held in a
  per-account FIFO queue and executed sequentially after the current task
  completes, is deferred, or fails.
- **FR-022**: The system MUST emit structured logs (JSON, stdout) from all
  components and expose a Prometheus-compatible `/metrics` endpoint and a
  `/health` liveness probe on the gateway service.
- **FR-023**: A `banned` account MUST NOT be automatically restored; an
  administrator MUST explicitly call an un-ban endpoint to transition the
  account back to `active` status. No further tasks MUST be dispatched to
  a `banned` account until this endpoint is called.
- **FR-026**: The system MUST maintain a reserve proxy pool. Reserve proxies
  MUST be health-checked on the same 5-minute cycle as assigned proxies
  (FR-008). A reserve proxy MUST NOT be assigned to an account unless it
  passes geo-validation against that account's phone country. Once a reserve
  proxy is assigned to an account, it is removed from the reserve pool.
  Administrators can add proxies to the reserve pool via the admin API.
  A `sleeping` account (exhausted failover) MUST only return to `active`
  via an explicit administrator reactivate call, at which point the system
  MUST validate that the newly assigned proxy is healthy before completing
  reactivation.
- **FR-025**: All persistent system state (accounts, tasks, proxies, peers,
  warmup progress, access hashes) MUST be stored in PostgreSQL. The schema
  MUST enforce referential integrity via foreign keys and use row-level
  locking to support concurrent writes from multiple workers without
  data corruption.
- **FR-024**: When an outbound webhook delivery to n8n fails (non-2xx response
  or network unreachable), the system MUST retry with exponential backoff for
  a maximum of 5 attempts over approximately 15 minutes. After all retries are
  exhausted, the system MUST mark the webhook delivery as permanently failed,
  emit a structured log entry with the full payload, and cease further retries
  for that event. System-initiated events (ban alerts, geo-mismatch rejections,
  proxy failures, warmup transitions) not tied to a specific task submission
  MUST be delivered to the URL configured in `N8N_SYSTEM_WEBHOOK_URL`. This
  environment variable MUST be set and non-empty; the system MUST refuse to
  start if it is absent.
- **FR-027**: The implementation MUST follow Test-Driven Development (TDD)
  discipline. Automated tests covering each acceptance scenario defined in
  this specification MUST be written and failing (red) before the corresponding
  implementation code is added. Each Given/When/Then acceptance scenario maps
  to exactly one test function named `test_s<story>_sc<scenario>_<brief_name>`.
  Integration tests MUST use real PostgreSQL and Redis instances; mocking the
  persistence layer is prohibited. Minimum test coverage for `services/`,
  `workers/`, `watchers/`, and `api/` modules is 80%.

### Key Entities

- **Account**: A Telegram account record including session credentials,
  immutable device fingerprint, assigned proxy, warmup state (tier + use
  case + progress), working hours, and current status
  (active / warmup / flood / sleeping / banned).
- **Task**: A unit of work (send message, join group, react, resolve
  username) dispatched by n8n, associated with a specific account, with a
  lifecycle of queued → executing → complete / failed / deferred.
- **Proxy**: A network proxy record with type (mobile 4G / residential /
  datacenter), country, ASN, timezone offset, and health status. May be
  in one of two states: *assigned* (bound 1:1 to an account) or *reserve*
  (unassigned, available for automatic failover). Health is checked every
  5 minutes regardless of state.
- **Reserve Proxy Pool**: The set of unassigned, health-checked proxies
  available for automatic failover when an account's assigned proxy fails.
  Proxies are added to this pool by administrators and consumed by the
  failover mechanism.
- **Peer**: A Telegram entity (user, group, channel). Usernames map globally
  to peer IDs; access hashes are per-account and stored separately.
- **Warmup Schedule**: The per-use-case progression plan defining allowed
  actions and daily limits at each tier.
- **Fleet Status**: An aggregate view of the current distribution of all
  accounts across status categories.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: 95% of dispatched actions complete successfully for accounts
  in `active` status with valid geo-proxy assignments and completed warmup.
- **SC-002**: Incoming Telegram messages reach n8n via webhook within 5
  seconds of receipt by the watcher session.
- **SC-003**: Zero accounts are onboarded with a phone-country / proxy-country
  mismatch (enforced by gateway validation).
- **SC-004**: Zero peer access hash values are shared between accounts
  (enforceable via database uniqueness constraints per account).
- **SC-005**: Ban rate during warmup phases remains below 5% per cohort of
  100 accounts completing a full warmup pipeline.
- **SC-006**: Proxy failures are detected and affected accounts transitioned
  to `sleeping` within 5 minutes of the proxy going offline.
- **SC-007**: The fleet status endpoint reflects account-status changes
  within 30 seconds of the change occurring.
- **SC-008**: No single account exceeds its daily username-resolve limit for
  its age tier across any 24-hour observation window.
- **SC-009**: 300 simultaneous watcher sessions operate within 10 GB RAM
  without triggering OOM restarts under normal load.
- **SC-010**: Warmup cross-messaging logs show no ring patterns and no
  account pair communicating more than once per 2-day window.
- **SC-011**: The fleet gateway and worker processes achieve 99% monthly
  uptime (~7 hours maximum unplanned downtime per month) on the single-node
  Docker Compose deployment.

## Assumptions

- n8n is the sole orchestration controller; no other system dispatches
  tasks directly to workers.
- Account phone numbers are valid, registered Telegram numbers with active
  sessions; this system does not handle account registration or phone
  verification.
- Each account is assigned a use case at onboarding time; this does not
  change during warmup.
- Proxy supply is managed externally; this system manages assignment and
  health-checking but not procurement.
- The GeoIP database is updated externally on a weekly schedule; the
  system uses whatever version is available on disk.
- Current hardware is fixed at 6 CPU / 10 GB RAM; Phase 5 scaling requires
  hardware upgrades and is out of scope for this feature specification.
- Existing `.session` files to be migrated have known phone numbers at
  migration time.
- The deployment environment is a single Docker Compose setup; multi-node
  orchestration is out of scope for v2.0.
- api_id pool management (registration on my.telegram.org) is handled
  externally; this system consumes the pool but does not register new api_ids.
- Telegram session strings are stored as plaintext in the database; no
  application-level encryption is applied. Access control relies on
  OS-level filesystem permissions and Docker secrets/env var hygiene.
  This is a deliberate simplicity tradeoff; encryption-at-rest is out of
  scope for v2.0.
- The system-wide default task scheduling window is 08:00–22:00 local proxy
  time. Individual accounts may override start/end hours; any account without
  an explicit override inherits the system-wide default.
- The primary datastore is PostgreSQL. All persistent entities (accounts,
  tasks, proxies, peers, warmup schedules) are stored in a single
  PostgreSQL instance deployed as a Docker Compose service.
- The `N8N_SYSTEM_WEBHOOK_URL` environment variable is configured at
  deployment time and points to a valid n8n webhook endpoint capable of
  receiving system-event payloads (ban alerts, proxy failures, warmup
  transitions). The system will not start without this variable set.

## Clarifications

### Session 2026-04-08

- Q: How should the gateway API be secured? → A: Static API key — n8n sends a secret header; gateway validates it (FR-020 added).
- Q: What is the minimum acceptable availability target for the fleet? → A: 99% monthly uptime (~7 h downtime/month acceptable) (SC-011 added).
- Q: How should the system handle multiple tasks queued for the same account? → A: One active task per account; subsequent submissions wait in FIFO queue (FR-021 added).
- Q: What internal observability is required beyond n8n webhooks? → A: Structured logs + Prometheus `/metrics` endpoint + `/health` probe (FR-022 added).
- Q: Can a `banned` account be restored to active status? → A: Manual only — admin calls an explicit un-ban endpoint to restore the account (FR-023 added).
- Q: What should the system do when an n8n webhook delivery fails (non-2xx or unreachable)? → A: Retry with exponential backoff, up to a fixed maximum (e.g., 5 attempts over ~15 min), then mark delivery failed and log (FR-024 added).
- Q: How should Telegram session strings be stored in the database? → A: Plaintext — no application-level encryption; access control is delegated to OS/filesystem and Docker secrets (Assumption added).
- Q: Which database should back the system? → A: PostgreSQL — full ACID, row-level locking, JSON columns (Assumption + FR-025 added).
- Q: How does a `sleeping` account (proxy failure) return to `active`? → A: Manual only — admin calls a reactivate endpoint. Additionally, before transitioning to `sleeping`, the system MUST attempt automatic failover to a reserve proxy pool; only if no healthy reserve is available does the account become `sleeping` (FR-008 updated, FR-026 added).
- Q: What is the default working-hour window for task scheduling, and can it be overridden? → A: System-wide default of 08:00–22:00 local proxy time, overridable per account at onboarding or via admin API (FR-014 updated, Assumption added).
