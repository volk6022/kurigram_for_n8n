# Implementation Plan: Fleet Orchestrator — Fix & Extend (v2.1)

**Branch**: `002-fix-extend` | **Date**: 2026-06-04 | **Spec**: [spec.md](spec.md)
**Input**: `reports/002-fleet-orchestrator-review.md` + spec.md

> **Implementation is intentionally OUT OF SCOPE for this deliverable** (review only). This plan exists so the SpecKit pipeline is complete and an implementer can pick it up directly.

## Summary

Repair `001-fleet-orchestrator` to its specified, working state (worker runtime, FIFO, error handling, deferred scheduler, real onboarding/proxy endpoints, Alembic migrations + partitioning, correct warmup schedule, working observability, honest tests), and extend it with three owner-required capabilities: **restart durability** (lease-based recovery + watcher crash recovery + at-least-once), **scheduled Postgres backups** with documented restore, and an **MCP server** that shares one service layer with the REST gateway. Ban-safety is hardened with KB-derived numeric limits. No framework or architecture change.

## Technical Context

**Language/Version**: Python 3.11+ (asyncio) — unchanged
**Primary Dependencies**: existing stack + `mcp>=1.x` (MCP server). No others.
**Storage**: PostgreSQL 15 (now Alembic-migrated, `peer_access_hashes` partitioned) + Redis 7 (queues, counters, peer cache, watcher shards) — unchanged topology; **+ host-mounted `./backups` volume**.
**Testing**: pytest + pytest-asyncio; real Postgres+Redis via Alembic-migrated `fleet_test`; kurigram faked at the `StatelessManager` boundary; webhooks via `respx`; per-module coverage ≥80 % enforced.
**Target Platform**: single-node Docker Compose (gateway, worker×2, watcher×4, postgres, redis, **mcp**, **backup**).
**Performance/Constraints**: unchanged 6 CPU / 10 GB RAM; 300 watcher sessions; recovery lease > job_timeout.
**Scale/Scope**: 10,000 accounts; repair + 3 new stories + test rebuild.

## Constitution Check

*GATE: re-checked against `.specify/memory/constitution.md` v1.1.0.*

| Principle | Status | Evidence |
|---|---|---|
| I. Stateless Worker Execution | ✅ Strengthened | FR-101 gives workers a real per-job session; FR-102 restores prepare/enqueue_next; no persistent client. |
| II. Geo-Coherence | ✅ Preserved | onboarding/reactivate re-validate (FR-106); worker `prepare()` geo-check re-enabled (FR-102). |
| III. Fingerprint Immutability | ✅ Preserved | onboarding assigns once (FR-106); KB adds quarterly combo-freshness review (research R5) without mutating existing accounts. |
| IV. Access-Hash Isolation | ✅ Restored structurally | FR-109 partitions `peer_access_hashes` with composite PK; never in Redis. |
| V. Rate Limits & Warmup | ✅ Corrected | FR-110 fixes the schedule; KB-derived limits (research R5) enforced. |
| VI. Proxy Isolation 1:1 | ✅ Restored | FR-106/107 implement proxy lifecycle + start the 5-min health loop + reserve failover. |
| VII. Test-First | ✅ Restored | FR-130–135 make tests honest, migrated, complete, and gated; this feature is delivered test-first (red tests already added). |

**New capabilities vs constitution**: MCP (FR-126/128) routes through the same service layer, so all principles apply unchanged via REST; backups (FR-122) and recovery (FR-120) are operational and consistent with FR-025 durability. **No violations → Complexity Tracking empty.**

## Project Structure (changes only)

```text
fleet_manager/
├── app/
│   ├── services/
│   │   └── fleet_service.py        # NEW — shared application service (REST + MCP call this)
│   ├── workers/
│   │   ├── arq_settings.py         # FIX — on_startup mutates ctx (db+redis); startup recovery
│   │   ├── base_task.py            # FIX — enqueue_next config import; prepare() stop-on-defer
│   │   └── recovery.py             # NEW — recover_orphaned_tasks(); deferred scheduler entry
│   ├── api/v1/
│   │   ├── accounts.py             # IMPLEMENT (was stub)
│   │   ├── proxies.py              # IMPLEMENT (was stub)
│   │   └── api_credentials.py      # WIRE + validate
│   ├── mcp/
│   │   └── server.py               # NEW — MCP adapter over fleet_service
│   └── main.py                     # FIX — register all routers; start health loop, scheduler, recovery, logging
├── migrations/versions/
│   └── 0001_initial.py             # NEW — all tables + 10 partitions + indexes (raw SQL for partitioning)
├── scripts/
│   ├── backup.sh                   # NEW — pg_dump loop + retention
│   └── restore.sh                  # NEW — documented pg_restore
├── docker-compose.yml              # ADD services: mcp, backup; backups volume; restart: unless-stopped
└── tests/
    ├── conftest.py                 # FIX — honest fixtures, alembic-migrated, deterministic env
    └── fix_extend/                 # NEW — red TDD tests for every FR-1xx (added in this review)
```

Additional v2.1 research-framing files:
```text
fleet_manager/
├── config/safety.yaml              # NEW — hot-reloadable warmup schedules + rate limits (FR-145)
├── app/db/models.py                # ADD TelemetryEvent + accounts.cohort/first_seen_at/banned_at (FR-143)
├── app/watchers/update_handler.py  # FIX — metadata-only, no implicit download_media (FR-141)
└── app/services/telemetry.py       # NEW — record lifecycle/action/ban events for cohort analysis (FR-143)
```

**Structure Decision**: keep 001's single-codebase / multi-container model; add `fleet_service` as the parity seam and two new compose services (`mcp`, `backup`). No restructuring of existing packages.

**Research-framing impact on ordering**: this is a research harness (LLM-as-human), not outreach. **Milestone M0 (single real account, US0/FR-140) is the headline** and depends only on Phase 1 (honest tests) + US1 (dispatch) + US2 (onboarding/migrations). M1 (no-media/cost) and M2 (10–50-account telemetry) follow; all M3-scale work (10k partition routing under load, 300-watcher rotation, api_id-pool churn) is **deferred and must not block M0–M2**. The async/ARQ/Postgres/Redis foundation is preserved by owner intent.

## Phasing

- **Phase 0** Research → `research.md` (done).
- **Phase 1** Design → `data-model.md` (delta), `contracts/` (mcp, recovery-and-backup), `quickstart.md` (done).
- **Phase 2** Tasks → `tasks.md` (done; implementation not executed).
- **Gate** Analyze + Checklist → `analysis-report.md`, `checklists/requirements.md` (done).

## Complexity Tracking

> No constitution violations. Table intentionally empty.

| Violation | Why Needed | Simpler Alternative Rejected Because |
|---|---|---|
| — | — | — |
