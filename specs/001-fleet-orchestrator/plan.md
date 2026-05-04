# Implementation Plan: Telegram Fleet Orchestrator v2.0

**Branch**: `001-fleet-orchestrator` | **Date**: 2026-04-08 | **Spec**: [spec.md](spec.md)
**Input**: Feature specification from `/specs/001-fleet-orchestrator/spec.md`

## Summary

Build a stateless Telegram fleet orchestration system for up to 10,000 accounts, exposing a FastAPI gateway that accepts task commands from n8n (202 + Task ID), queues them via ARQ/Redis to stateless workers that execute via kurigram, and delivers results back to n8n via HTTP webhooks. Subsystems include: watcher processes (up to 300 simultaneous persistent sessions) for inbound message forwarding, adaptive warmup pipeline per account use case, geo-coherence validation on every action, 1:1 proxy isolation with automatic reserve failover, and ban/flood detection. All persistent state lives in PostgreSQL 15; Redis handles queues, rate-limit counters, and the peer-id cache. The entire system ships as a single-node Docker Compose deployment.

## Technical Context

**Language/Version**: Python 3.11+ (asyncio throughout)
**Primary Dependencies**:
- `kurigram >= 2.2.19` + `TgCrypto` — MTProto client (active Pyrogram fork)
- `fastapi`, `uvicorn` — HTTP gateway
- `pydantic >= 2.0` — request/response validation
- `arq` — async Redis-backed task queue
- `sqlalchemy[asyncio] >= 2.x` + `asyncpg` — async ORM + PostgreSQL driver
- `redis[asyncio]` — Redis client
- `geoip2` — MaxMind GeoLite2 offline lookup
- `phonenumbers` — phone country extraction
- `alembic` — database migrations
- `prometheus-client` — `/metrics` endpoint
- `httpx` — outbound webhook delivery with retry; async HTTP client in tests
- `pytest >= 8.x` + `pytest-asyncio` + `pytest-cov` — TDD test runner + coverage
- `factory-boy` — Account, Proxy, Task test fixtures using production validators
- `respx` — mock outbound `httpx` calls (webhook delivery tests only)

**Storage**: PostgreSQL 15 (accounts, tasks, peers, access hashes, proxies, webhook deliveries) + Redis 7 (ARQ queues, peer cache u2p:{username}, rate-limit counters, proxy health flags)
**Testing**: pytest + pytest-asyncio (`asyncio_mode="auto"`); TDD (test-first) per FR-027 and Principle VII; integration tests hit real PostgreSQL + Redis (no mocks for persistence layer per constitution); coverage gate ≥80% on services/workers/watchers/api
**Target Platform**: Linux server, single-node Docker Compose
**Project Type**: Multi-container web-service (gateway + workers + watchers + postgres + redis)
**Performance Goals**: 95% action success rate (SC-001); <5 s inbound webhook delivery (SC-002); 300 simultaneous watcher sessions ≤ 10 GB RAM (SC-009)
**Constraints**: 6 CPU / 10 GB RAM hard limit (no overrun without capacity review); max 2 ARQ workers; max 300 watcher sessions (4 processes × 75 accounts); per-account FIFO queue (one active task at a time)
**Scale/Scope**: 10,000 account records; 1,000 active watcher pool rotating in 2–4 h cycles; 50–100 api_id pool; 10-partition peer_access_hashes table

## Testing Strategy

**Approach**: Test-Driven Development — tests written first (failing/red), then implementation to make them pass (green), then refactor. Mandated by FR-027 and Principle VII.

| Layer | Scope | Isolation | Key tools |
|-------|-------|-----------|-----------|
| Unit | Single class/function | No I/O; pure logic | pytest, pytest-asyncio |
| Integration | Full request cycle | Real PostgreSQL + Redis (Docker) | pytest, httpx.AsyncClient |
| Contract | Pydantic schema validation | In-memory only | pytest |

**TDD cycle per task**: (1) Write failing test → (2) confirm red → (3) implement minimum code → (4) confirm green → (5) refactor → (6) commit test + implementation together.

**Coverage gate**: `pytest --cov=fleet_manager/app --cov-fail-under=80` must pass in CI. Excluded from coverage: `db/models.py`, `migrations/`, `scripts/`.

**Acceptance test naming**: `test_s<story>_sc<scenario>_<brief_name>` maps each Given/When/Then block in spec.md to one test function.

**Outbound HTTP mocking**: Only `httpx` calls (webhook delivery) are intercepted via `respx`. All persistence (PostgreSQL, Redis) uses real services.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Principle | Status | Evidence |
|-----------|--------|----------|
| I. Stateless Worker Execution | ✅ PASS | Workers are ARQ tasks: load session_string + fingerprint from PostgreSQL at start, create kurigram client, execute, flush collected peer data, close connection. No persistent Telegram sessions in workers. `StatelessManager` loads and saves state within each task context. |
| II. Geo-Coherence Enforcement | ✅ PASS | `GeoMatchValidator` is called in the gateway before any task is enqueued (FR-003). CRITICAL result (country mismatch) rejects task, sets account to `sleeping`, fires alert webhook. FR-007 and FR-008 require geo-revalidation on every proxy (re)assignment. |
| III. Device Fingerprint Immutability | ✅ PASS | `DeviceFingerprintGenerator` assigns fingerprint once at account creation from `device_combos.json`. FR-006 explicitly forbids post-creation modification. Database column immutability enforced via application-layer guard + DB trigger. |
| IV. Access Hash Isolation | ✅ PASS | `peer_access_hashes` is per-account, partitioned by `account_id` (10 partitions). FR-010 forbids sharing across accounts. `access_hash` never stored in Redis. `PeerIdInvalid` error triggers immediate invalidation of `(account_id, peer_id)` row and re-resolution task. Extraction via `client.resolve_peer()` before connection close (see research.md item 11). |
| V. Rate Limit Compliance & Adaptive Warmup | ✅ PASS | FR-011 through FR-014 mandate warmup pipeline completion before full workload. FR-013 requires exact FloodWait honoring. Redis rate-limit counters (`rate:resolve:{account_id}`, `rate:msg:{account_id}`) enforced at worker level. Anti-ring rule enforced in warmup scheduler (FR-017). |
| VI. Proxy Isolation (1:1 Rule) | ✅ PASS | FR-007 mandates strict 1-proxy-1-account mapping. FR-008 mandates 5-min health checks on all assigned + reserve proxies. FR-026 defines reserve pool with geo-revalidation before assignment. `sleeping` accounts require explicit admin reactivation. |

| VII. Test-First Development | ✅ PASS | FR-027 mandates TDD. `tasks.md` organises test tasks before implementation tasks in every user story phase. Coverage gate ≥80% enforced in CI via `pytest --cov-fail-under=80`. |

**Constitution Check Result**: ALL 7 PRINCIPLES PASS. No violations. No Complexity Tracking entries required.

**Post-Phase 1 re-check**: See end of Phase 1 section.

## Project Structure

### Documentation (this feature)

```text
specs/001-fleet-orchestrator/
├── plan.md              # This file (/speckit.plan command output)
├── research.md          # Phase 0 output (/speckit.plan command)
├── data-model.md        # Phase 1 output (/speckit.plan command)
├── quickstart.md        # Phase 1 output (/speckit.plan command)
├── contracts/           # Phase 1 output (/speckit.plan command)
│   ├── gateway-api.md       # Inbound REST API (n8n → fleet)
│   └── webhook-events.md    # Outbound webhooks (fleet → n8n)
└── tasks.md             # Phase 2 output (/speckit.tasks command - NOT created by /speckit.plan)
```

### Source Code (repository root)

```text
fleet_manager/
├── app/
│   ├── api/                    # FastAPI routers
│   │   ├── v1/
│   │   │   ├── actions.py      # POST /v1/action
│   │   │   ├── accounts.py     # Account CRUD + onboarding + admin ops
│   │   │   ├── proxies.py      # Proxy management + reserve pool
│   │   │   └── fleet.py        # GET /v1/fleet/status, /health, /metrics
│   │   └── deps.py             # FastAPI dependency injection (DB, auth)
│   ├── core/
│   │   ├── config.py           # Pydantic Settings (env vars)
│   │   ├── constants.py        # Status enums, warmup tiers, use cases
│   │   └── logging.py          # Structured JSON logger (stdout)
│   ├── db/
│   │   ├── models.py           # SQLAlchemy ORM: Account, Task, Proxy, GlobalPeer, PeerAccessHash, WebhookDelivery, WarmupCrossPair
│   │   ├── session.py          # AsyncSession factory
│   │   └── redis_client.py     # Redis connection + helpers (peer cache, rate limits, proxy health)
│   ├── services/
│   │   ├── geo_match.py        # GeoMatchValidator (MaxMind + phonenumbers)
│   │   ├── fingerprint.py      # DeviceFingerprintGenerator (device_combos.json)
│   │   ├── proxy_manager.py    # ProxyManager: health check, assignment, reserve failover
│   │   ├── warmup.py           # WarmupPipeline: scheduler, tier progression, phase webhooks
│   │   ├── peer_resolver.py    # PeerResolver: round-robin resolve, cache lookup, hash collection
│   │   ├── webhook_sender.py   # WebhookSender: delivery with exponential backoff (FR-024)
│   │   ├── stateless_manager.py # StatelessManager: load/save account state per task; PeerCollector flush via client.resolve_peer() before close
│   │   └── humanizer.py        # HumanBehaviorSimulator: random delays, typing simulation
│   ├── workers/
│   │   ├── arq_settings.py     # ARQ worker configuration
│   │   ├── send_message.py     # Task: send direct message
│   │   ├── join_group.py       # Task: join group/channel
│   │   ├── react.py            # Task: send reaction
│   │   ├── resolve_username.py # Task: resolve username (round-robin dispatch)
│   │   ├── invite_to_group.py  # Task: invite user to group/channel
│   │   └── base_task.py        # Base: geo-check, working-hours check, flood check
│   └── watchers/
│       ├── watcher_process.py  # Process entry point: 75 accounts per process
│       ├── rotation_manager.py # WatcherRotationManager: cycle accounts every 2-4h
│       └── update_handler.py   # Handle incoming updates: fire webhook, collect access_hash
├── data/
│   └── device_combos.json      # Validated device combinations + weights
├── scripts/
│   ├── migrate_sessions.py     # Import .session files → accounts table
│   └── gen_session.py          # Interactive helper: export kurigram session_string via client.export_session_string()
├── migrations/                 # Alembic migration scripts
│   └── env.py
├── tests/
│   ├── conftest.py                         # Fixtures: db_session, redis_client, test account factory, async_client
│   ├── factories.py                        # factory-boy: AccountFactory, ProxyFactory, TaskFactory
│   ├── unit/                               # Pure-logic, no I/O
│   │   ├── test_geo_match.py               # GeoMatchValidator risk levels
│   │   ├── test_fingerprint.py             # DeviceFingerprintGenerator uniqueness + immutability
│   │   ├── test_peer_resolver.py           # Round-robin logic, rate-limit enforcement
│   │   ├── test_working_hours.py           # WorkingHoursGuard tz-offset scheduling
│   │   ├── test_warmup_schedule.py         # Tier progression, anti-ring BFS, pair cooldown
│   │   └── test_webhook_sender.py          # Retry schedule, backoff timing, failure logging
│   ├── integration/                        # Real PostgreSQL + Redis; naming: test_s<N>_sc<M>_*
│   │   ├── test_onboarding.py              # Story 3 acceptance scenarios
│   │   ├── test_task_dispatch.py           # Story 1 acceptance scenarios
│   │   ├── test_proxy_failover.py          # Story 5 acceptance scenarios
│   │   ├── test_warmup_pipeline.py         # Story 4 acceptance scenarios
│   │   └── test_watcher_webhook.py         # Story 2 acceptance scenarios
│   └── contracts/                          # Pydantic schema validation only
│       ├── test_gateway_request_schemas.py
│       └── test_webhook_event_schemas.py
├── docker-compose.yml          # Services: gateway, worker×2, watcher×4, postgres, redis
├── Dockerfile
├── pyproject.toml
└── GeoLite2-City.mmdb          # MaxMind offline database (updated weekly)
```

**Structure Decision**: Single project, multi-container. All Python services share one codebase (`fleet_manager/app/`) and are differentiated by their Docker Compose entry points (uvicorn for gateway, arq for workers, python -m app.watchers for watcher processes). This avoids code duplication while keeping process boundaries clear.

## Complexity Tracking

> No constitution violations. Table intentionally empty.

| Violation | Why Needed | Simpler Alternative Rejected Because |
|-----------|------------|-------------------------------------|
| — | — | — |
