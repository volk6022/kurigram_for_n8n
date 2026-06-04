# Requirements Quality Checklist: 002-fix-extend

**Purpose**: Validate that the spec is implementation-ready and that every owner goal + verified defect is captured.
**Created**: 2026-06-04
**Feature**: [spec.md](../spec.md)

## Owner goals captured

- [x] CHK001 Callable from n8n (existing REST) — preserved (US1/US2)
- [x] CHK002 Callable from MCP — new US5 + contract (FR-126/127/128)
- [x] CHK003 Callable from generic API — REST gateway repaired (US1/US2)
- [x] CHK004 Max ban-safety — warmup fix + KB-derived limits + geo/proxy rules (US6, research R5)
- [x] CHK005 Parallel load of many accounts — FIFO restored, recovery, 300 watchers (US1/US3)
- [x] CHK006 Survive sudden machine power-off / restart — US3 (FR-120/121), at-least-once documented
- [x] CHK007 Periodic DB backups — US4 (FR-122–125) + restore procedure

## Verified 001 defects turned into requirements

- [x] CHK010 Worker ctx db/redis (C1 → FR-101)
- [x] CHK011 FIFO prepare/enqueue_next (C2 → FR-102)
- [x] CHK012 enqueue_next import bug (C3 → FR-103)
- [x] CHK013 Onboarding/proxy stubs (C4/C5 → FR-106)
- [x] CHK014 Routers unregistered + health loop not started (C6/M5 → FR-107)
- [x] CHK015 No Alembic migrations (C7 → FR-108)
- [x] CHK016 peer_access_hashes not partitioned (C8 → FR-109)
- [x] CHK017 Warmup schedule wrong (C9 → FR-110)
- [x] CHK018 Deferred tasks never re-run (C11 → FR-105)
- [x] CHK019 Webhook retry not persisted (H1 → FR-111)
- [x] CHK020 Logging not initialised / metrics empty (M2/M3 → FR-112)
- [x] CHK021 send_message contract drift (H6 → FR-113)
- [x] CHK022 GlobalPeer not unique / ARQ pool per-request (M1/H5 → FR-114)

## Research framing (purpose-driven — added 2026-06-04)

- [x] CHK060 Purpose captured: research harness for LLM-as-human on Telegram, not outreach
- [x] CHK061 Vertical-slice M0 (1 real account) is the top priority (US0 / FR-140)
- [x] CHK062 Phased rollout 1 → 10–50 → 100+ documented; M3-scale deferred
- [x] CHK063 Throwaway-account posture + operator OPSEC as accepted compensating controls
- [x] CHK064 Cost/traffic reduction: no media auto-download + residential defaults (FR-141/142)
- [x] CHK065 Ban/behaviour telemetry as the experiment's primary output (FR-143)
- [x] CHK066 MCP usable by an autonomous agent (LLM is the user) (FR-144)
- [x] CHK067 Safety params are hot config, not hardcoded constants (FR-145)
- [x] CHK068 Async/ARQ/Postgres/Redis foundation preserved (intentional, not over-engineering)

## Test integrity (Principle VII)

- [x] CHK030 Fixtures never silently pass without infra (T1 → FR-130)
- [x] CHK031 Tests run on Alembic-migrated schema (T2 → FR-131)
- [x] CHK032 Missing username-resolution scenario added + renumber (T3 → FR-132)
- [x] CHK033 Hollow tests replaced with asserting tests (T5 → FR-133)
- [x] CHK034 Deterministic auth/env in fixtures (test-agent 5–7 → FR-134)
- [x] CHK035 Per-module ≥80 % coverage gate; workers exercised (T4 → FR-135)

## Spec quality

- [x] CHK040 Every FR is testable and has an acceptance scenario or success criterion
- [x] CHK041 Every user story has an Independent Test
- [x] CHK042 Success criteria are measurable (SC-101…108)
- [x] CHK043 Ambiguities resolved or explicitly flagged (send_message payload — reconfirm with owner)
- [x] CHK044 No constitution violations (plan Constitution Check all ✅)
- [x] CHK045 Out-of-scope items stated (PITR, exactly-once, multi-node)

## Open items for owner

- [x] CHK050 Confirm `send_message` uses `recipient_username` — **CONFIRMED 2026-06-04 (no n8n flows exist yet)** — FR-113
- [ ] CHK051 Confirm backup destination is host volume only, or also off-host copy (v3 candidate)
- [ ] CHK052 Confirm MCP auth: shared `API_KEY` vs dedicated `MCP_API_KEY`

## Notes

- This checklist is a quality gate for the spec, not an implementation tracker. Implementation (`tasks.md` T2xx) is intentionally **not executed** in this review.
