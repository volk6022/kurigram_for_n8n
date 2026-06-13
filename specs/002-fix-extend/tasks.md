# Tasks: Fleet Orchestrator — Fix & Extend (v2.1)

**Input**: design docs in `/specs/002-fix-extend/`
**Prerequisites**: spec.md ✅, plan.md ✅, research.md ✅, data-model.md ✅, contracts/ ✅, quickstart.md ✅

> **TDD mandate (Principle VII / FR-130–135)**: the red tests under `fleet_manager/tests/fix_extend/` are written FIRST (already added during review). Each implementation task below turns its paired red test green. **This review does NOT execute implementation tasks.**
>
> Format: `[ID] [P?] [Story] Description` — [P] = parallelisable (different files).

---

## Phase 1: Test integrity foundation (BLOCKS everything) — Story 7 (P1)

- [x] T201 Rewrite `tests/conftest.py`: remove `except Exception: yield None`; on infra-absent `pytest.skip(reason)`; run `alembic upgrade head` against `fleet_test` once per session; set env (`N8N_SYSTEM_WEBHOOK_URL`, `REDIS_URL`, `API_KEY`) via monkeypatch; override `verify_api_key` only where a test asserts authorized behaviour. (FR-130/131/134)
- [x] T202 [P] Add `tests/conftest_fakes.py`: a fake kurigram `Client`/`StatelessManager` boundary (send_message/join_chat/send_reaction/get_users/resolve_peer) so worker task functions run without MTProto. (FR-135)
- [x] T203 Add `test_s1_sc3_username_resolution_round_robin` and rename flood test → `test_s1_sc4_flood_wait_handling`; restore 1:1 scenario↔test mapping. (FR-132)
- [ ] T204 Configure per-module coverage gate (`--cov-fail-under=80` + per-package assertion in CI). (FR-135)

**Checkpoint**: running the suite with no DB yields skips (0 silent passes); with DB it exercises migrated schema.

---

## Phase 2: US1 — Outbound dispatch executes end-to-end (P1) 🎯

### Tests first (red — already authored in tests/fix_extend/)
- [x] T210 [P] [US1] `test_worker_ctx_has_db_and_redis` — on_startup populates ctx. (FR-101)
- [x] T211 [P] [US1] `test_worker_calls_prepare_and_enqueue_next` + FIFO holds 2nd task queued. (FR-102)
- [x] T212 [P] [US1] `test_floodwait_defers_no_early_retry`, `test_ban_marks_banned`, `test_peer_id_invalid_deletes_and_reresolves`. (FR-104)
- [x] T213 [P] [US1] `test_deferred_scheduler_reenqueues_due_tasks_idempotent`. (FR-105)

### Implementation
- [x] T214 [US1] Fix `arq_settings.on_startup` to mutate `ctx` (`ctx['session_maker']`, `ctx['redis']`); add `on_startup` recovery call. (FR-101/120)
- [x] T215 [US1] Refactor each worker (`send_message/join_group/react/resolve_username/invite_to_group/warmup_action`) to: open own session, call `BaseTask.prepare()`, set `executing` only after prepare, handle FloodWait/Ban/PeerIdInvalid, call `enqueue_next()` on terminal state. (FR-102/104)
- [x] T216 [US1] Fix `BaseTask.enqueue_next` config import; fix `prepare()` to return None when outside working hours. (FR-103/H3)
- [x] T217 [US1] Implement `app/workers/recovery.py`: `recover_orphaned_tasks(lease)` + deferred scheduler loop; wire scheduler into a worker/cron. (FR-105/120)
- [ ] T218 [US1] Reconcile `send_message` contract (recipient_username → resolve → peer_id; optional peer_id fast-path); update `actions.py`, worker, `gateway-api.md`. (FR-113)
- [ ] T219 [US1] Make gateway ARQ pool a lifespan-managed singleton (no per-request create_pool). (FR-114)

**Checkpoint**: SC-101 passes — REST submit → worker (faked client) → complete → webhook; FIFO enforced.

---

## Phase 3: US2 — Account & proxy lifecycle, migrations, partitioning (P1)

### Tests first
- [x] T220 [P] [US2] `test_alembic_upgrade_creates_partitions` (pg_class shows pah_0k…pah_9k) + `downgrade base` clean. (FR-108)
- [x] T221 [P] [US2] `test_routers_registered_and_authed` (accounts/proxies/api-credentials reachable, 401 without key). (FR-107)
- [x] T222 [P] [US2] onboarding sc1–sc4 with **real persistence** (201 persists; 422 persists nothing). (FR-106)
- [x] T223 [P] [US2] reactivate/unban/proxy-swap acceptance with DB assertions. (FR-106/107)

### Implementation
- [x] T224 [US2] Author `migrations/versions/0001_initial.py`: all 8 entities, raw-SQL partitioned `peer_access_hashes` (composite PK + 10 partitions), partial unique index on `proxies.account_id`, GlobalPeer.peer_id UNIQUE. (FR-108/109/114)
- [x] T225 [US2] Update ORM `PeerAccessHash` to composite PK `(account_id, peer_id)` mapping the partitioned parent; add GlobalPeer unique. (FR-109/114)
- [x] T226 [US2] Implement `accounts.py` (onboarding, get, proxy reassign, reactivate, unban) per gateway-api.md, persisted. Onboarding MUST preserve an imported session's original fingerprint + api_id/api_hash (FR-146); only generate a fingerprint when none is supplied. (FR-106/146)
- [x] T227 [US2] Implement `proxies.py` (reserve add w/ GeoIP+health) and validate `api_credentials.py` (uniqueness, ≤100). (FR-106)
- [x] T228 [US2] Register all routers in `main.py`; start ProxyManager 5-min health loop + failover in lifespan. (FR-107)

**Checkpoint**: SC-102 passes; onboarding/proxy lifecycle real.

---

## Phase 4: US3 — Restart durability (P2)

- [ ] T230 [P] [US3] Tests: `test_recover_orphaned_executing_resets_to_queued` (lease respected, running task untouched); `test_watcher_crash_recovery_redistributes_dead_shard`; `test_graceful_shutdown_clears_shard`. (FR-120/121)
- [ ] T231 [US3] Wire `crash_recovery()` into `watcher_process.main()`; reduce shard TTL ~120 s; add start-time PID disambiguation. (FR-120)
- [ ] T232 [US3] Implement `graceful_shutdown()` for SIGTERM + memory-threshold path (clear shard, stop clients). (FR-121)
- [ ] T233 [US3] `restart: unless-stopped` on all compose services; document the at-least-once guarantee. (FR-120)

**Checkpoint**: SC-103 passes.

---

## Phase 5: US4 — Backups & restore (P2)

- [ ] T240 [P] [US4] Tests: `test_backup_produces_timestamped_dump`, `test_retention_prunes_old_keeps_min`, `test_restore_reproduces_row_counts` (uses a small real DB + pg_restore in CI or marked integration). (FR-122/123/124)
- [ ] T241 [US4] `scripts/backup.sh` (pg_dump -Fc loop + retention) and `scripts/restore.sh`. (FR-122/123/124)
- [ ] T242 [US4] Compose `backup` service + `./backups` volume; env (BACKUP_*). (FR-122)
- [ ] T243 [US4] Backup-failure structured log + optional `backup_failed` webhook. (FR-125)

**Checkpoint**: SC-104 passes; restore documented in quickstart.md + e2e-plan.md.

---

## Phase 6: US5 — MCP server (P3)

- [ ] T250 [P] [US5] Tests: `test_mcp_lists_expected_tools`, `test_mcp_dispatch_action_parity_with_rest` (byte-identical Task), `test_mcp_requires_auth`. (FR-126/127, SC-105)
- [ ] T251 [US5] Implement `app/services/fleet_service.py` (shared service: dispatch_action, onboard_account, get_fleet_status, get_account, add_reserve_proxy, get_task_status); refactor REST routers to call it. (FR-128)
- [ ] T252 [US5] Implement `app/mcp/server.py` (mcp SDK; stdio + HTTP; auth) delegating to fleet_service. (FR-126/127)
- [ ] T253 [US5] Add `mcp` dependency + compose `mcp` service (port 8001). (FR-126)

**Checkpoint**: SC-105 passes.

---

## Phase 7: US6 — Warmup correctness, limits, observability (P2)

- [ ] T260 [P] [US6] Tests: `test_warmup_totals_match_datamodel` (7/14/30/45, actions), `test_fresh_tier_no_cold_messages`, `test_rate_limit_defaults_enforced_defer_on_exceed`. (FR-110)
- [ ] T261 [P] [US6] Tests: `test_logging_initialised_json`, `test_metrics_nonzero_after_dispatch`. (FR-112)
- [ ] T262 [US6] Replace `WARMUP_SCHEDULES` with data-model §9 values; fix tier advancement to cumulative totals. (FR-110)
- [ ] T263 [US6] Move rate-limit defaults to config (D6); enforce in `PeerResolver`/workers (defer on exceed). (FR-110)
- [ ] T264 [US6] Call `setup_logging()` in lifespan; increment all `fleet_*` metrics at the T058 points; persist WebhookSender retry state in `webhook_deliveries`. (FR-111/112)

**Checkpoint**: SC-106/108 pass.

---

## Phase 8b: Research framing — vertical slice, cost, telemetry, hot-config (M0–M2)

> These realise the Purpose & Research Framing. M0 is the headline milestone; it depends on
> Phase 1 (honest tests) + US1 (dispatch) + US2 (onboarding/migrations), NOT on any M3-scale feature.

- [ ] T280 [US0/M0] Vertical-slice acceptance harness: drive all 5 actions + inbound on ONE faked-kurigram account; assert every returned field maps into the data model with no schema-mismatch (FR-140, SC-110). Manual real-session equivalent in `e2e-plan.md`.
- [ ] T281 [US0/M0] Data-model fit review: run M0 against a real session (manual), capture any field the agent needs that the model lacks; amend models/migration if gaps found (SC-110).
- [ ] T282 [US7-cost/M1] Disable media auto-download in `update_handler`/workers; extract metadata only; add explicit opt-in `download_media` action; verify byte-accounting (FR-141, SC-111).
- [ ] T283 [US7-cost/M1] Residential-proxy defaults + configurable timeouts/retries tolerant of cheap-proxy latency (FR-142).
- [ ] T284 [telemetry/M2] Implement behaviour & ban telemetry: per-account survival, ban/flood/sleep events w/ cause, active warmup params, per-action log; queryable/exportable for cohort comparison (FR-143, SC-112).
- [ ] T285 [telemetry] Ensure MCP exposes dispatch/observe/query/status so an autonomous agent drives an account with no per-action human (FR-144).
- [ ] T286 [hot-config] Externalise warmup schedules + rate limits to reloadable config (file/env/DB); no hardcoded safety constants; reload without rebuild (FR-145, SC-113).

**Checkpoint**: M0 demonstrable on one real account; M1 traffic-minimised; M2 cohort telemetry comparable.

---

## Phase 8: Polish

- [ ] T270 Update `gateway-api.md`/`webhook-events.md` for contract reconciliation (FR-113) and any new system events (`backup_failed`).
- [ ] T271 Update `quickstart.md` + `e2e-plan.md` cross-references; CI workflow runs migrated suite + per-module coverage gate.
- [ ] T272 Run full suite green with ≥80 % per-module coverage; confirm 0 silent passes with DB down. (SC-107)

---

## Dependencies

```
Phase 1 (tests honest)      → blocks all (can't trust green otherwise)
Phase 2 (US1 dispatch)      → core; depends on Phase 1
Phase 3 (US2 lifecycle)     → depends on Phase 1; migrations block US1 integration tests too
Phase 4 (US3 recovery)      → depends on US1 (deferred scheduler) + US2 (migrations)
Phase 5 (US4 backups)       → independent infra; depends on migrations for restore test
Phase 6 (US5 MCP)           → depends on fleet_service seam (can start after US1/US2 endpoints)
Phase 7 (US6 warmup/obs)    → depends on Phase 1; warmup independent of US3/4/5
Phase 8 (polish)            → last
```

## Summary

| Phase | Story | Priority | Tasks |
|---|---|---|---|
| 1 | US7 tests | P1 | T201–T204 |
| 2 | US1 dispatch | P1 | T210–T219 |
| 3 | US2 lifecycle | P1 | T220–T228 |
| 4 | US3 recovery | P2 | T230–T233 |
| 5 | US4 backups | P2 | T240–T243 |
| 6 | US5 MCP | P3 | T250–T253 |
| 7 | US6 warmup/obs | P2 | T260–T264 |
| 8 | polish | — | T270–T272 |

**Coverage target**: ≥80 % per module (services/workers/watchers/api), gate enforced.
**Acceptance scenarios**: 16 (US1×6, US2×7, US3×4, US4×4, US5×4, US6×3) + repair FRs, each mapped to a red test in `tests/fix_extend/`.
