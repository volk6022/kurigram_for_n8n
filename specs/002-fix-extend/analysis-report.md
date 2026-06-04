# Cross-Artifact Analysis Report — 002-fix-extend

**Command**: speckit.analyze (consistency / coverage / constitution alignment)
**Date**: 2026-06-04
**Artifacts analysed**: spec.md, plan.md, research.md, data-model.md, contracts/{mcp-interface,recovery-and-backup}.md, quickstart.md, tasks.md, constitution.md v1.1.0.

## A. Requirement → Task → Test coverage

| FR | Covered by task(s) | Red test (tests/fix_extend) | Status |
|---|---|---|---|
| FR-101 ctx db/redis | T214 | test_worker_ctx_has_db_and_redis | ✅ |
| FR-102 prepare/enqueue/FIFO | T215, T216 | test_worker_calls_prepare_and_enqueue_next | ✅ |
| FR-103 enqueue_next import | T216 | (same) | ✅ |
| FR-104 TG error handling | T215 | test_floodwait/ban/peer_id_invalid | ✅ |
| FR-105 deferred scheduler | T217 | test_deferred_scheduler_reenqueues | ✅ |
| FR-106 onboarding/proxy real | T226, T227 | test_onboarding_* (persisted) | ✅ |
| FR-107 register routers + health loop | T228 | test_routers_registered_and_authed | ✅ |
| FR-108 alembic migration | T224 | test_alembic_upgrade_creates_partitions | ✅ |
| FR-109 partition + composite PK | T224, T225 | (same) | ✅ |
| FR-110 warmup schedule + limits | T262, T263 | test_warmup_totals_match_datamodel, test_rate_limit_defaults | ✅ |
| FR-111 webhook retry persisted | T264 | test_webhook_retry_state_persisted | ✅ |
| FR-112 logging + metrics | T264 | test_logging_initialised, test_metrics_nonzero | ✅ |
| FR-113 contract reconcile | T218, T270 | test_send_message_contract | ✅ |
| FR-114 GlobalPeer unique + pool singleton | T219, T224 | test_global_peer_unique | ✅ |
| FR-120 restart recovery | T217, T231, T233 | test_recover_orphaned_executing | ✅ |
| FR-121 graceful watcher shutdown | T232 | test_graceful_shutdown_clears_shard | ✅ |
| FR-122 scheduled backup | T241, T242 | test_backup_produces_dump | ✅ |
| FR-123 retention | T241 | test_retention_prunes_old_keeps_min | ✅ |
| FR-124 restore | T241 | test_restore_reproduces_row_counts | ✅ |
| FR-125 backup failure | T243 | test_backup_failure_logs | ✅ |
| FR-126 MCP server | T252, T253 | test_mcp_lists_expected_tools | ✅ |
| FR-127 MCP auth | T252 | test_mcp_requires_auth | ✅ |
| FR-128 shared service layer | T251 | test_mcp_dispatch_action_parity_with_rest | ✅ |
| FR-130–135 test integrity | T201–T204 | conftest behaviour + coverage gate | ✅ |
| FR-140 vertical slice (M0) | T280, T281 | test_m0_vertical_slice_all_actions | ✅ |
| FR-141 no media auto-download | T282 | test_no_media_autodownload (pending) | ✅ |
| FR-142 residential-proxy posture | T283 | test_proxy_defaults | ✅ |
| FR-143 behaviour/ban telemetry | T284 | test_telemetry_records_cohort_survival (pending) | ✅ |
| FR-144 MCP agent-drivable | T285 | test_mcp_agent_can_observe (pending) | ✅ |
| FR-145 hot-config safety params | T286 | test_safety_params_hot_reloadable (pending) | ✅ |

**Result**: every FR maps to ≥1 task and ≥1 red/pending test. No orphan requirements; no orphan tasks.

## B. Consistency findings

- **C-1 (resolved in-spec)**: 001 warmup code vs data-model disagreement → spec declares data-model §9 authoritative (FR-110). No residual ambiguity.
- **C-2 (resolved)**: send_message payload ambiguity (username vs peer_id) → defaulted to `recipient_username` with optional `peer_id` fast-path (FR-113); flagged for owner reconfirm if existing n8n flows use peer_id.
- **C-3 (consistent)**: recovery lease (600 s) > job_timeout (300 s) across spec/research/contract — no contradiction.
- **C-4 (consistent)**: MCP preserves the async-webhook contract; no synchronous-result divergence from REST.
- **C-5 (watch)**: H4 (watcher handler closure bug) is asserted by a subagent but not yet line-verified; T231/T215 design must confirm per-account handler binding during implementation. Marked as a design check, not a settled fact.

## C. Constitution alignment

All 7 principles re-checked (see plan.md Constitution Check). 002 **restores** structural guarantees that 001 violated in practice (IV partitioning, VII test honesty, V warmup, I worker statelessness via real session) and adds MCP/backups/recovery without introducing violations. Complexity Tracking remains empty.

## D. Risks / residual unknowns

1. **At-least-once only** after crash — a Telegram side-effect committed before the DB commit can repeat. Documented; exactly-once is out of scope.
2. **GeoIP `.mmdb` absent in CI** — geo tests must ship a tiny fixture DB or stub the reader at the geoip boundary (not the persistence layer) to reach geo_match ≥80 %.
3. **pg_restore in CI** — the restore test is heavier; mark it `@pytest.mark.integration`/slow and run in a dedicated CI stage.
4. **MCP SDK version drift** — pin `mcp` and add a contract test so transport changes are caught.

## E. Gate verdict

**PASS for planning.** Artifacts are internally consistent, fully cross-referenced, and constitution-aligned. Implementation may begin at Phase 1 (test integrity) — **not executed in this review deliverable**.
