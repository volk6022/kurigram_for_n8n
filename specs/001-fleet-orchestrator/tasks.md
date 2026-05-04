# Tasks: Telegram Fleet Orchestrator v2.0

**Input**: Design documents from `/specs/001-fleet-orchestrator/`
**Prerequisites**: plan.md ✅, spec.md ✅, data-model.md ✅, contracts/ ✅, research.md ✅, quickstart.md ✅

**TDD Mandate** (FR-027, Constitution Principle VII): Tests are written FIRST and must FAIL (red) before
any implementation code is added. Each test task must be confirmed red before its paired implementation
task begins. Test naming: `test_s<story>_sc<scenario>_<brief_name>` for acceptance tests;
`test_<module>_<behaviour>` for unit tests.

**Organization**: Tasks grouped by user story for independent implementation and testing.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no unresolved dependencies)
- **[Story]**: Which user story this task belongs to (US1–US5)
- Exact file paths are given in every task description

---

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: Repository scaffold, Docker configuration, and environment files.
No user story work begins until Phase 2 completes.

- [ ] T001 Create fleet_manager/ directory tree per plan.md: app/api/v1/, app/core/, app/db/, app/services/, app/workers/, app/watchers/, data/, scripts/, migrations/, tests/unit/, tests/integration/, tests/contracts/
- [ ] T002 Initialize fleet_manager/pyproject.toml with all runtime and test dependencies: kurigram>=2.2.19, TgCrypto, fastapi, uvicorn, pydantic>=2.0, arq, sqlalchemy[asyncio]>=2.0, asyncpg, redis[asyncio], geoip2, phonenumbers, alembic, prometheus-client, httpx, pytest>=8.x, pytest-asyncio, pytest-cov, factory-boy, respx
- [ ] T003 [P] Create fleet_manager/Dockerfile: python:3.11-slim base, install deps, copy app, expose 8000
- [ ] T004 [P] Create fleet_manager/docker-compose.yml: gateway (uvicorn, port 8000), worker_1, worker_2 (arq), watcher_1–watcher_4 (python -m app.watchers), postgres (port 5432), redis (port 6379); add --profile test services: postgres_test (port 5433, db fleet_test)
- [ ] T005 [P] Create fleet_manager/.env.example with all required vars: DATABASE_URL, REDIS_URL, API_KEY, N8N_SYSTEM_WEBHOOK_URL (REQUIRED), GEOIP_CITY_DB_PATH, GEOIP_ASN_DB_PATH, POSTGRES_USER, POSTGRES_PASSWORD, POSTGRES_DB
- [ ] T006 [P] Create fleet_manager/data/device_combos.json: ≥20 validated Android device combinations (device_model, system_version, app_version, lang_code, system_lang_code, weight) covering Samsung, Xiaomi, and Pixel devices

**Checkpoint**: Project scaffold complete — foundational development can begin

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: Core infrastructure that ALL user stories depend on. Must complete before any story phase.

**⚠️ CRITICAL**: No user story work can begin until this phase is complete.

- [ ] T007 Implement fleet_manager/app/core/config.py: Pydantic BaseSettings loading DATABASE_URL, REDIS_URL, API_KEY, N8N_SYSTEM_WEBHOOK_URL, GEOIP_CITY_DB_PATH, GEOIP_ASN_DB_PATH; startup validator raises RuntimeError if N8N_SYSTEM_WEBHOOK_URL is absent or empty
- [ ] T008 [P] Implement fleet_manager/app/core/constants.py: AccountStatus enum (warmup/active/flood/sleeping/banned), WarmupTier enum (fresh/basic/intermediate/ready), TaskType enum (send_message/join_group/react/resolve_username/invite_to_group/warmup_action), UseCase enum (reactions/join_groups/cold_dm/inviting), TaskStatus enum (queued/executing/complete/failed/deferred)
- [ ] T009 [P] Implement fleet_manager/app/core/logging.py: structlog or stdlib logging configured for JSON output to stdout with fields: timestamp, level, service, account_id (optional), task_id (optional), message
- [ ] T010 Implement fleet_manager/app/db/models.py: SQLAlchemy ORM mapped classes for Account (all columns per data-model.md §1), ApiCredential (§2), Proxy (§3), Task (§4), WebhookDelivery (§5), GlobalPeer (§6), PeerAccessHash with PARTITION BY RANGE (account_id) declaration (§7), WarmupCrossPair (§8); all indexes and the partial UNIQUE index on proxies.account_id
- [ ] T011 Initialize Alembic in fleet_manager/migrations/: create env.py with async SQLAlchemy engine target, generate initial migration creating all 8 tables with partitions (pah_0k through pah_9k) and indexes; verify `alembic upgrade head` runs cleanly
- [ ] T012 [P] Implement fleet_manager/app/db/session.py: async_sessionmaker factory using DATABASE_URL from config; get_db() FastAPI dependency yielding AsyncSession; get_test_db() variant for test profile pointing at fleet_test
- [ ] T013 [P] Implement fleet_manager/app/db/redis_client.py: get_redis() returning connected redis.asyncio.Redis client; helpers: peer_cache_get/set(username) for u2p:{username} (TTL 24h), rate_limit_increment(key, ttl) for rate:resolve/rate:msg/rate:invite counters, proxy_health_set/get(proxy_id) for proxy:health:{proxy_id} (TTL 360s), watcher_shard_set/get(process_id) for watcher:shard:{pid}
- [ ] T014 Create fleet_manager/tests/conftest.py: session-scoped fixture running alembic migrations once against fleet_test DB; function-scoped db_session fixture yielding AsyncSession with rollback teardown; function-scoped redis_client fixture with FLUSHDB teardown; async_client fixture yielding httpx.AsyncClient pointed at FastAPI app; test_account fixture via AccountFactory bound to db_session; test_proxy fixture via ProxyFactory
- [ ] T015 [P] Create fleet_manager/tests/factories.py: AccountFactory (factory_boy AsyncSqlalchemyModelFactory) producing Account rows with valid fingerprints from device_combos.json, valid phone/phone_country, status=active by default; ProxyFactory producing Proxy rows with state=assigned, is_healthy=True; TaskFactory producing Task rows with status=queued, valid payload per task_type; ApiCredentialFactory

**Checkpoint**: Foundation complete — user story phases can now proceed

---

## Phase 3: User Story 1 — Dispatch Telegram Actions via n8n (Priority: P1) 🎯 MVP

**Goal**: n8n can submit outbound Telegram actions (send_message, join_group, react, resolve_username,
invite_to_group), receive 202 Accepted with a Task ID, and get the async result via webhook. Geo
validation, FloodWait handling, and per-account FIFO queue are all enforced.

**Independent Test**: Submit a send_message action via `POST /v1/action`, receive 202 with task_id,
worker executes via kurigram, success webhook delivered to n8n with telegram_message_id — all without
requiring watcher or warmup subsystems.

> **TDD**: All test tasks (T016–T022) MUST be written and confirmed FAILING before any implementation
> task (T023+) in this phase begins.

### Tests for User Story 1 ⚠️ WRITE FIRST — CONFIRM RED BEFORE IMPLEMENTING

- [ ] T016 [P] [US1] Write failing unit tests for GeoMatchValidator in fleet_manager/tests/unit/test_geo_match.py: test_geo_match_critical_country_mismatch, test_geo_match_high_datacenter_asn, test_geo_match_warning_residential_foreign, test_geo_match_ok_matching_country, test_geo_match_phone_country_extraction_e164
- [ ] T017 [P] [US1] Write failing unit tests for WebhookSender in fleet_manager/tests/unit/test_webhook_sender.py: test_webhook_sender_success_on_first_attempt, test_webhook_sender_retries_on_non2xx, test_webhook_sender_exponential_backoff_schedule (30s→60s→120s→240s→480s), test_webhook_sender_marks_failed_after_5_attempts, test_webhook_sender_logs_payload_on_exhaustion; use respx to mock httpx
- [ ] T018 [P] [US1] Write failing unit tests for WorkingHoursGuard in fleet_manager/tests/unit/test_working_hours.py: test_working_hours_inside_window_allows, test_working_hours_outside_window_defers, test_working_hours_tz_offset_applied_correctly, test_working_hours_midnight_boundary, test_working_hours_deferred_until_is_next_window_open
- [ ] T019 [P] [US1] Write failing unit tests for PeerResolver in fleet_manager/tests/unit/test_peer_resolver.py: test_peer_resolver_round_robin_distribution, test_peer_resolver_skips_account_at_rate_limit, test_peer_resolver_returns_cached_peer_id_from_redis, test_peer_resolver_enqueues_resolve_when_cache_miss, test_peer_resolver_upserts_access_hash_to_db
- [ ] T020 [P] [US1] Write failing contract tests for all inbound action payload schemas in fleet_manager/tests/contracts/test_gateway_request_schemas.py: valid/invalid send_message payload, valid/invalid join_group, react, resolve_username, invite_to_group; warmup_action returns 400; missing required fields return 422; unknown action type returns 422
- [ ] T021 [P] [US1] Write failing contract tests for all outbound webhook event schemas in fleet_manager/tests/contracts/test_webhook_event_schemas.py: task_complete (with result.telegram_message_id), task_failed (with error_code, retry_count), ban_alert, geo_reject, flood_wait (with flood_until), proxy_fail_sleeping, proxy_swap, warmup_transition, warmup_complete, incoming_message — validate all required fields and types via Pydantic models
- [ ] T022 [US1] Write failing integration tests for Story 1 acceptance scenarios in fleet_manager/tests/integration/test_task_dispatch.py: test_s1_sc1_send_message_success (active account, 202 + task_id, success webhook with telegram_message_id), test_s1_sc2_geo_mismatch_reject (phone/proxy country mismatch → 409 + account sleeping + alert webhook), test_s1_sc3_username_resolution_round_robin (unknown username → resolve dispatched across accounts within rate limits), test_s1_sc4_flood_wait_handling (FloodWait received → account→flood, task deferred, flood_wait webhook delivered)

### Implementation for User Story 1 (begin only after T016–T022 are confirmed red)

- [ ] T023 [P] [US1] Implement fleet_manager/app/services/geo_match.py: GeoMatchValidator class; __init__ loads GeoLite2-City.mmdb + GeoLite2-ASN.mmdb via geoip2.database.Reader; validate(phone_country, proxy_url) → GeoMatchResult(risk=CRITICAL|HIGH|WARNING|OK, proxy_country, asn_org, tz_offset_seconds); CRITICAL when phone_country != proxy_country; HIGH when ASN org matches datacenter pattern list (AWS/GCP/Azure/DO/Hetzner/OVH/etc.)
- [ ] T024 [P] [US1] Implement fleet_manager/app/services/working_hours.py: WorkingHoursGuard.check(account, now_utc) → (allowed: bool, deferred_until: datetime|None); converts now_utc to local time via account.proxy.tz_offset (seconds); checks account.work_start ≤ local_hour < account.work_end; if outside window, deferred_until = next work_start in proxy tz
- [ ] T025 [US1] Implement fleet_manager/app/services/webhook_sender.py: WebhookSender with async send(delivery_id, url, payload); uses httpx.AsyncClient (timeout=10s); on non-2xx or network error increments attempts in webhook_deliveries row, schedules next_attempt_at with backoff [30,60,120,240,480] seconds; after 5 failures sets status=failed and logs full payload as JSON to stdout; delivered_at set on first 2xx
- [ ] T026 [US1] Implement fleet_manager/app/services/peer_resolver.py: PeerResolver; resolve(username, db, redis) → peer_id; check Redis u2p:{username} first (TTL 24h); if miss, select account for resolution via round-robin with rate:resolve:{account_id} guard (daily limit by warmup tier); return peer_id; upsert GlobalPeer and PeerAccessHash after resolve_peer() call; PeerCollector.flush(client, account_id, peer_ids, db) calls client.resolve_peer() for each peer_id and upserts (account_id, peer_id, access_hash) to peer_access_hashes
- [ ] T027 [US1] Implement fleet_manager/app/services/stateless_manager.py: StatelessManager.execute(account_id, action_fn, db); loads Account + ApiCredential + Proxy from DB; creates kurigram Client(session_string=account.session_string, api_id=cred.api_id, api_hash=cred.api_hash, proxy=parse_proxy(account.proxy.url), device_model=..., system_version=..., app_version=..., lang_code=..., system_lang_code=...); runs async with client: result = await action_fn(client); calls PeerCollector.flush() before exiting async with block; returns result
- [ ] T028 [P] [US1] Implement fleet_manager/app/services/humanizer.py: HumanBehaviorSimulator with async random_delay(min_s=0.5, max_s=3.0) using asyncio.sleep(random.uniform()); async typing_simulation(text_length) computing delay proportional to text length; async inter_action_pause(min_s=30, max_s=120) for warmup cross-message delays
- [ ] T029 [US1] Implement fleet_manager/app/workers/arq_settings.py: WorkerSettings with redis_settings from REDIS_URL, functions list referencing all task functions, max_jobs=10, job_timeout=300, keep_result=3600; on_startup and on_shutdown hooks for DB + Redis connection lifecycle
- [ ] T030 [US1] Implement fleet_manager/app/workers/base_task.py: BaseTask.prepare(ctx, account_id, db) performing: (1) geo-check via GeoMatchValidator — CRITICAL → reject, account→sleeping, alert webhook; (2) flood-check — if account.flood_until > now → defer task; (3) working-hours check via WorkingHoursGuard — outside window → defer with deferred_until; (4) per-account FIFO enforcement: SELECT FOR UPDATE SKIP LOCKED on tasks where account_id=X and status=executing; if found, set new task queued (do not push to ARQ yet); BaseTask.enqueue_next(account_id, db) called by workers on completion to fetch next queued task for same account
- [ ] T031 [P] [US1] Implement fleet_manager/app/workers/send_message.py: ARQ task send_message(ctx, task_id); calls BaseTask.prepare(); uses StatelessManager to run client.send_message(peer, text, reply_to_message_id=reply_to); on FloodWait(e): account→flood, task→deferred(deferred_until=now+e.value), fire flood_wait webhook; on PeerIdInvalid: delete peer_access_hashes row, enqueue resolve_username, task→failed; on Unauthorized/UserDeactivated: account→banned, fire ban_alert webhook; on success: task→complete, result={telegram_message_id, peer_id}, fire task_complete webhook
- [ ] T032 [P] [US1] Implement fleet_manager/app/workers/join_group.py: ARQ task join_group(ctx, task_id); calls BaseTask.prepare(); StatelessManager runs client.join_chat(target); handles FloodWait, ChatWriteForbidden, Unauthorized/UserDeactivated per same pattern as send_message; fires task_complete or task_failed webhook
- [ ] T033 [P] [US1] Implement fleet_manager/app/workers/react.py: ARQ task react(ctx, task_id); calls BaseTask.prepare(); StatelessManager runs client.send_reaction(peer, message_id, [reaction]); handles FloodWait, PeerIdInvalid, Unauthorized/UserDeactivated; fires task_complete or task_failed webhook
- [ ] T034 [P] [US1] Implement fleet_manager/app/workers/invite_to_group.py: ARQ task invite_to_group(ctx, task_id); calls BaseTask.prepare(); StatelessManager resolves group and user_username via PeerResolver; runs client.add_chat_members(group, user_ids=[user_peer_id]); handles FloodWait, PeerIdInvalid, Unauthorized/UserDeactivated; fires task_complete or task_failed webhook
- [ ] T035 [P] [US1] Implement fleet_manager/app/workers/resolve_username.py: ARQ task resolve_username(ctx, task_id); calls BaseTask.prepare(); StatelessManager runs client.get_users(username); upserts GlobalPeer + Redis u2p:{username} (TTL 24h); increments rate:resolve:{account_id}; if requester_task_id set, re-enqueues the requesting task; fires task_complete webhook with peer_id result
- [ ] T036 [US1] Implement fleet_manager/app/api/deps.py: verify_api_key FastAPI dependency (reads X-API-Key or Authorization: Bearer header, compares with settings.API_KEY, raises HTTPException 401 on mismatch); get_db dependency (yields AsyncSession from get_db()); get_redis dependency (yields Redis client from get_redis())
- [ ] T037 [US1] Implement fleet_manager/app/api/v1/actions.py: POST /v1/action router; Pydantic ActionRequest model (account_id, action: str validated against TaskType enum excluding warmup_action, payload: dict, webhook_url: HttpUrl, priority: int=5); validate action-specific payload via discriminated union Pydantic models; call GeoMatchValidator — CRITICAL → 409 with geo_reject body + fire geo_reject webhook; validate account status (banned/sleeping → 409); create Task row, push to ARQ, return 202 ActionResponse(task_id=task.external_id, status="queued", account_id)
- [ ] T038 [US1] Create fleet_manager/app/main.py: FastAPI app factory; include router from actions.py, accounts.py, proxies.py, fleet.py, api_credentials.py; lifespan context manager for startup (validate N8N_SYSTEM_WEBHOOK_URL, connect DB + Redis, start ProxyManager health-check background task) and shutdown (close connections)

**Checkpoint**: US1 complete — POST /v1/action → ARQ → kurigram → webhook cycle fully functional

---

## Phase 4: User Story 2 — Real-Time Incoming Message Monitoring (Priority: P2)

**Goal**: Watcher processes maintain persistent kurigram sessions for a rotating pool of accounts
(max 300 simultaneous, 4 processes × 75 accounts). Every qualifying incoming message fires an
`incoming_message` webhook to n8n within 5 seconds.

**Independent Test**: Start watcher_1 process monitoring one account. Send a Telegram DM to that
account. n8n receives an `incoming_message` webhook within 5 seconds with correct account_id,
sender peer_id, and message text.

> **TDD**: T039 must be written and confirmed FAILING before T040–T042 begin.

### Tests for User Story 2 ⚠️ WRITE FIRST — CONFIRM RED BEFORE IMPLEMENTING

- [ ] T039 [US2] Write failing integration tests for Story 2 acceptance scenarios in fleet_manager/tests/integration/test_watcher_webhook.py: test_s2_sc1_incoming_message_webhook_within_5s (watcher session active, mock incoming update, assert webhook delivered <5s), test_s2_sc2_rotation_cycle_accounts (1000 accounts configured, assert only 300 active at one time, assert all cycle within 2-4h window), test_s2_sc3_memory_threshold_graceful_restart (mock psutil memory >85%, assert process restarts without losing queued updates)

### Implementation for User Story 2 (begin only after T039 is confirmed red)

- [ ] T040 [P] [US2] Implement fleet_manager/app/watchers/update_handler.py: UpdateHandler class; async handle_new_message(client, account_id, message, db, redis, webhook_sender); extracts from_user.id, chat.id, message_id, text, date from Message; calls client.resolve_peer() for from_user.id and chat.id → upserts PeerAccessHash; constructs incoming_message webhook payload per contract; calls WebhookSender.send() to N8N_SYSTEM_WEBHOOK_URL; target: <5s from message receipt to webhook delivery
- [ ] T041 [US2] Implement fleet_manager/app/watchers/rotation_manager.py: WatcherRotationManager; on startup: claim shard of 75 account_ids from DB ordered by last_activity_at ASC (least recently watched first); register shard in Redis watcher:shard:{pid}; schedule rotation every random(7200, 14400) seconds (2–4h); on rotation: release shard, claim next 75; crash recovery: on startup scan all watcher:shard keys, remove dead PIDs (no heartbeat), redistribute their accounts; heartbeat: update Redis watcher:shard:{pid} every 60s
- [ ] T042 [US2] Implement fleet_manager/app/watchers/watcher_process.py: process entry point (python -m fleet_manager.app.watchers.watcher_process); initialise asyncio event loop; call RotationManager to get account shard; for each account_id create kurigram Client (session_string, fingerprint, proxy from DB) and register @client.on(filters.incoming & filters.message) handler → UpdateHandler.handle_new_message(); monitor psutil.virtual_memory().percent every 30s — if >85% log warning and sys.exit(1) (Docker restart policy handles restart); run async_main() until signal

**Checkpoint**: US1 + US2 complete — outbound actions AND inbound message monitoring functional

---

## Phase 5: User Story 3 — Account Onboarding with Geo-Coherent Proxy Assignment (Priority: P3)

**Goal**: POST /v1/accounts accepts session_string + phone + proxy_url + use_case, runs geo-validation,
assigns an immutable device fingerprint from approved combos, assigns an api_credential (≤200 accounts
per api_id), and enrols the account in the appropriate warmup pipeline.

**Independent Test**: POST /v1/accounts with a Russian phone (+7) and a Russian residential proxy
returns 201 with geo_status=OK, a valid device_fingerprint, warmup_tier=fresh, status=warmup.
POST with a mismatched proxy returns 422 with no account created.

> **TDD**: T043–T044 must be written and confirmed FAILING before T045–T050 begin.

### Tests for User Story 3 ⚠️ WRITE FIRST — CONFIRM RED BEFORE IMPLEMENTING

- [ ] T043 [P] [US3] Write failing unit tests for DeviceFingerprintGenerator in fleet_manager/tests/unit/test_fingerprint.py: test_fingerprint_returns_valid_combo_from_json, test_fingerprint_uniqueness_across_100_calls (no duplicates in small pool — probabilistic), test_fingerprint_immutability_guard_raises_on_modify_attempt, test_fingerprint_weighted_selection (higher-weight combos selected more often), test_fingerprint_all_required_fields_present (device_model, system_version, app_version, lang_code, system_lang_code)
- [ ] T044 [US3] Write failing integration tests for Story 3 acceptance scenarios in fleet_manager/tests/integration/test_onboarding.py: test_s3_sc1_geo_pass_onboarding (RU phone + RU residential proxy → 201, geo_status=OK, warmup_tier=fresh, fingerprint present), test_s3_sc2_geo_mismatch_rejected (RU phone + US datacenter proxy → 422, no account row created), test_s3_sc3_batch_100_unique_fingerprints (insert 100 accounts, assert all fingerprints distinct, no two accounts share same proxy, all device_model values in device_combos.json)

### Implementation for User Story 3 (begin only after T043–T044 are confirmed red)

- [ ] T045 [P] [US3] Implement fleet_manager/app/services/fingerprint.py: DeviceFingerprintGenerator; __init__ loads fleet_manager/data/device_combos.json; generate(excluded_combos: list[dict]) → DeviceFingerprint; uses random.choices() with weights; retries until a combo not in excluded_combos is found; DeviceFingerprint dataclass (device_model, system_version, app_version, lang_code, system_lang_code); immutability_guard(account, proposed_changes) raises ValueError if any fingerprint field differs from account's stored values
- [ ] T046 [US3] Implement fleet_manager/app/services/proxy_manager.py: ProxyManager; parse_proxy_url(url) → (host, port, username, password); geo_validate(url, phone_country, db) → GeoMatchResult using GeoMatchValidator; health_check(proxy, timeout=10) → bool using asyncio.open_connection(host, port); assign_reserve(account, db, redis) → Proxy|None: queries proxies WHERE state=reserve AND country=account.phone_country AND is_healthy=TRUE LIMIT 1 FOR UPDATE SKIP LOCKED, runs geo_validate, updates state=assigned; run_health_check_loop(db, redis): asyncio background task sleeping 300s between cycles, checks all proxies, sets proxy:health:{proxy_id} in Redis (TTL 360s), on failure triggers failover sequence (assign_reserve or account→sleeping + N8N_SYSTEM_WEBHOOK_URL alert)
- [ ] T047 [US3] Implement fleet_manager/app/api/v1/accounts.py: POST /v1/accounts (onboarding: geo-validate, fingerprint-assign, api_credential-assign enforcing ≤200 limit with SELECT FOR UPDATE, create Account+Proxy rows, return 201 AccountOnboardResponse); GET /v1/accounts/{account_id} (return AccountDetailResponse with proxy, daily_stats, warmup fields); PUT /v1/accounts/{account_id}/proxy (reassign proxy: geo-validate, update proxy rows, return 200 or 422); POST /v1/accounts/{account_id}/reactivate (validate account is sleeping, health-check new proxy, geo-validate, update proxy + account status→active, return 200 or 409 proxy_unhealthy); POST /v1/accounts/{account_id}/unban (validate account is banned, set status→active, clear ban_reason, return 200)
- [ ] T048 [P] [US3] Implement fleet_manager/app/api/v1/proxies.py: POST /v1/proxies router; ProxyCreateRequest(url: str, proxy_type: Literal["mobile_4g","residential","datacenter"]); run GeoMatchValidator to get country + tz_offset + asn; run health_check; create Proxy row with state=reserve; return 201 ProxyResponse(proxy_id, host, country, proxy_type, state, is_healthy)
- [ ] T049 [P] [US3] Implement fleet_manager/app/api/v1/fleet.py: GET /v1/fleet/status (query accounts grouped by status, query active watcher shard count from Redis watcher:shard:* keys, return FleetStatusResponse); GET /health (check DB with simple SELECT 1, check Redis with PING, return 200 ok or 503 degraded); GET /metrics (return prometheus_client.generate_latest() with Content-Type text/plain)
- [ ] T050 [US3] Implement fleet_manager/app/api/v1/api_credentials.py: POST /v1/api-credentials router; ApiCredentialRequest(api_id: int, api_hash: str); check uniqueness (409 on duplicate api_id); check pool ≤100 (422 capacity_exceeded); create ApiCredential row with account_count=0; return 201 ApiCredentialResponse(credential_id, api_id, account_count=0)

**Checkpoint**: US1 + US2 + US3 complete — accounts can be onboarded, monitored, and dispatch tasks

---

## Phase 6: User Story 4 — Adaptive Account Warmup Progression (Priority: P4)

**Goal**: The fleet autonomously progresses accounts through warmup tiers (fresh→basic→intermediate→ready)
per WARMUP_SCHEDULES, fires n8n webhooks at each transition, enforces the anti-ring tree pattern for
cross-messaging, and enforces 2-day per-pair cooldown with 30–120s random message delays.

**Independent Test**: Create an account with use_case=reactions. After 7 simulated warmup days,
assert warmup_tier=ready, status=active, and that n8n received warmup_transition webhooks at each
tier boundary. Assert no ring patterns exist in warmup_cross_pairs for the test cohort.

> **TDD**: T051–T052 must be written and confirmed FAILING before T053–T054 begin.

### Tests for User Story 4 ⚠️ WRITE FIRST — CONFIRM RED BEFORE IMPLEMENTING

- [ ] T051 [P] [US4] Write failing unit tests for WarmupPipeline in fleet_manager/tests/unit/test_warmup_schedule.py: test_warmup_schedule_tier_progression_reactions_7days, test_warmup_schedule_tier_progression_cold_dm_30days, test_warmup_schedule_advance_tier_fires_webhook, test_warmup_schedule_ready_transitions_account_to_active, test_warmup_anti_ring_bfs_detects_cycle, test_warmup_anti_ring_bfs_allows_tree, test_warmup_pair_cooldown_48h_enforced, test_warmup_random_delay_within_30_120s
- [ ] T052 [US4] Write failing integration tests for Story 4 acceptance scenarios in fleet_manager/tests/integration/test_warmup_pipeline.py: test_s4_sc1_fresh_tier_actions_only_no_cold_messages (fresh tier account → only profile_setup/subscribe_channels/read actions scheduled, assert no send_message tasks created), test_s4_sc2_basic_to_intermediate_transition_webhook (advance account from basic to intermediate, assert warmup_transition webhook delivered to N8N_SYSTEM_WEBHOOK_URL with correct tier fields), test_s4_sc3_tree_pattern_anti_ring (schedule 5 accounts for cross-messaging, assert warmup_cross_pairs forms tree not ring, assert no pair communicates twice within 2 days)

### Implementation for User Story 4 (begin only after T051–T052 are confirmed red)

- [ ] T053 [US4] Implement fleet_manager/app/services/warmup.py: WarmupPipeline with WARMUP_SCHEDULES constant (exact structure from data-model.md §9); get_allowed_actions(account) → list[str] based on account.use_case + account.warmup_tier; advance_tier_if_due(account, db, webhook_sender): check account.warmup_day >= tier_days threshold, advance warmup_tier, fire warmup_transition or warmup_complete webhook to N8N_SYSTEM_WEBHOOK_URL, set status=active when ready reached; select_cross_pair(source_account_id, db) → target_account_id|None: query warmup_cross_pairs for last-7-days edges, run BFS cycle detection (rejects if path from target back to source exists), check 48h cooldown on (source,target) pair, return valid target or None; schedule_cross_message(source_id, target_id, db): insert WarmupCrossPair row, create warmup_action Task for cross_message_reply with HumanBehaviorSimulator.inter_action_pause() delay
- [ ] T054 [US4] Implement fleet_manager/app/workers/warmup_action.py: ARQ task warmup_action(ctx, task_id); calls BaseTask.prepare(); retrieves allowed actions from WarmupPipeline.get_allowed_actions(account); uses StatelessManager to execute the warmup action (profile view, channel subscribe, react, etc.); on completion increments account.warmup_day; calls WarmupPipeline.advance_tier_if_due(account); calls BaseTask.enqueue_next(); fires task_complete webhook

**Checkpoint**: US1–US4 complete — full warmup lifecycle operational; accounts can reach ready tier

---

## Phase 7: User Story 5 — Fleet Health Monitoring and Ban Management (Priority: P5)

**Goal**: Ban detection (Unauthorized/UserDeactivated) marks accounts banned immediately with n8n alert.
Proxy health-check loop detects failures within 5 minutes, attempts reserve failover, transitions to
sleeping if no reserve. GET /v1/fleet/status returns real-time account counts by status.

**Independent Test**: Inject an Unauthorized error into a worker. Assert account.status=banned within
the current task cycle and a ban_alert webhook delivered to N8N_SYSTEM_WEBHOOK_URL before the worker
processes the next task. Assert no further tasks are dispatched to that account.

> **TDD**: T055 must be written and confirmed FAILING before T056–T058 begin.

### Tests for User Story 5 ⚠️ WRITE FIRST — CONFIRM RED BEFORE IMPLEMENTING

- [ ] T055 [US5] Write failing integration tests for Story 5 acceptance scenarios in fleet_manager/tests/integration/test_proxy_failover.py: test_s5_sc1_ban_detection_unauthorized_marks_banned (worker receives Unauthorized → account.status=banned, ban_alert webhook fired, no further tasks dispatched), test_s5_sc2_proxy_fail_triggers_sleeping_alert (mark proxy is_healthy=False, trigger health check cycle, assert account→sleeping within one check interval, assert proxy_fail_sleeping webhook delivered), test_s5_sc3_fleet_status_counts_accurate (create accounts with mixed statuses, GET /v1/fleet/status, assert by_status counts match DB actuals)

### Implementation for User Story 5 (begin only after T055 is confirmed red)

- [ ] T056 [US5] Integrate ban detection into fleet_manager/app/workers/base_task.py: in error handler for Unauthorized and UserDeactivated, atomically set account.status=banned, account.ban_reason=error_class_name, clear flood_until; create WebhookDelivery row targeting N8N_SYSTEM_WEBHOOK_URL with ban_alert payload; enqueue WebhookSender delivery; set task.status=failed with error_code=BAN_DETECTED; call BaseTask.enqueue_next() to skip this account's queue (future tasks remain queued but will be blocked at prepare() stage by status=banned check)
- [ ] T057 [US5] Complete fleet_manager/app/services/proxy_manager.py health-check loop integration: in run_health_check_loop, on proxy failure: (1) call assign_reserve() for the affected account — if reserve found and geo-validates: update old proxy state=reserve, new proxy state=assigned, create WebhookDelivery for proxy_swap event to N8N_SYSTEM_WEBHOOK_URL; (2) if no reserve: set account.status=sleeping, create WebhookDelivery for proxy_fail_sleeping event to N8N_SYSTEM_WEBHOOK_URL with reserve_available=false and failed proxy details; ensure 5-min loop runs as asyncio background task started in app lifespan
- [ ] T058 [P] [US5] Add Prometheus metrics instrumentation across fleet_manager/app/: in accounts.py/actions.py/workers/base_task.py: increment fleet_accounts_total{status} gauge on status changes; fleet_tasks_dispatched_total{action} counter in actions.py; fleet_tasks_completed_total{result} counter in each worker; fleet_webhook_deliveries_total{status} counter in webhook_sender.py; fleet_watcher_sessions_active gauge updated by watcher_process.py on shard claim/release; fleet_proxy_health_failures_total counter in proxy_manager.py; fleet_geo_rejections_total counter in actions.py and accounts.py

**Checkpoint**: All 5 user stories complete — full fleet lifecycle operational end-to-end

---

## Phase 8: Polish & Cross-Cutting Concerns

**Purpose**: Scripts, test profile validation, coverage gate, and quickstart verification.

- [ ] T059 [P] Implement fleet_manager/scripts/gen_session.py: interactive script that creates a kurigram Client with user-provided api_id/api_hash/phone, runs authentication flow interactively (send_code, sign_in), prints await client.export_session_string() result to stdout; add shebang and __main__ guard
- [ ] T060 [P] Implement fleet_manager/scripts/migrate_sessions.py: CLI (argparse) with --sessions-dir, --proxy-csv, --use-case; reads each *.session file and extracts session_string; loads phone+proxy from CSV by matching filename; runs GeoMatchValidator; assigns DeviceFingerprintGenerator combo; selects api_credential from pool; inserts Account row; prints import summary (success/skipped/failed counts)
- [ ] T061 Verify docker-compose.yml --profile test: confirm postgres_test service starts on port 5433 with POSTGRES_DB=fleet_test; confirm `alembic -x db=test upgrade head` targets fleet_test DB; document in quickstart.md §11 (already specced)
- [ ] T062 Run full test suite with coverage gate and fix any failures: `pytest fleet_manager/tests/ --cov=fleet_manager/app --cov-report=term-missing --cov-fail-under=80`; resolve any coverage gaps in services/, workers/, watchers/, api/ until gate passes; excluded from coverage: db/models.py, migrations/, scripts/
- [ ] T063 [P] End-to-end quickstart validation per quickstart.md: bring up docker-compose, run migrations, add api_credential, onboard one account, add reserve proxy, submit send_message action, verify 202 response + task_id; check GET /health returns {"status":"ok"}; check GET /v1/fleet/status; check GET /metrics returns fleet_ metric lines

---

## Dependencies & Execution Order

### Phase Dependencies

```
Phase 1 (Setup)         → no deps; start immediately
Phase 2 (Foundational)  → depends on Phase 1 complete; BLOCKS all story phases
Phase 3 (US1 P1)        → depends on Phase 2 complete; HIGHEST PRIORITY
Phase 4 (US2 P2)        → depends on Phase 2; StatelessManager from Phase 3 reused (T027)
Phase 5 (US3 P3)        → depends on Phase 2; GeoMatchValidator from Phase 3 reused (T023)
Phase 6 (US4 P4)        → depends on Phase 2 + workers from Phase 3 (base_task.py T030)
Phase 7 (US5 P5)        → depends on Phase 2 + ban detection from Phase 3 (base_task.py T030)
Phase 8 (Polish)        → depends on all story phases complete
```

### User Story Dependencies

| Story | Depends On | Notes |
|-------|-----------|-------|
| US1 (P1) | Phase 2 | Core — other stories build on its services |
| US2 (P2) | Phase 2, StatelessManager (T027) | Can start in parallel with US1 once T027 exists |
| US3 (P3) | Phase 2, GeoMatchValidator (T023) | Can start in parallel with US1 once T023 exists |
| US4 (P4) | Phase 2, BaseTask (T030), ARQ settings (T029) | Needs worker infrastructure from US1 |
| US5 (P5) | Phase 2, BaseTask ban handling (T030, T056), ProxyManager loop (T046) | Mostly integrates existing components |

### Within Each Story Phase

- **Test tasks** (`T016–T022`, `T039`, `T043–T044`, `T051–T052`, `T055`) MUST be written and FAILING before implementation begins
- Within implementation: services before workers before API endpoints
- Workers marked [P] (T031–T035) can run in parallel once BaseTask (T030) is complete
- API endpoints marked [P] within a story can run in parallel once the underlying services exist

### Parallel Opportunities Per Story

```bash
# Phase 3 (US1) — after T022 confirmed red, these can run in parallel:
Agent: "Implement GeoMatchValidator T023"          # fleet_manager/app/services/geo_match.py
Agent: "Implement WorkingHoursGuard T024"          # fleet_manager/app/services/working_hours.py
Agent: "Implement HumanBehaviorSimulator T028"     # fleet_manager/app/services/humanizer.py

# After T023–T028 complete, these workers run in parallel:
Agent: "Implement send_message worker T031"        # fleet_manager/app/workers/send_message.py
Agent: "Implement join_group worker T032"          # fleet_manager/app/workers/join_group.py
Agent: "Implement react worker T033"               # fleet_manager/app/workers/react.py
Agent: "Implement invite_to_group worker T034"     # fleet_manager/app/workers/invite_to_group.py
Agent: "Implement resolve_username worker T035"    # fleet_manager/app/workers/resolve_username.py

# Phase 5 (US3) — after T044 confirmed red:
Agent: "Implement DeviceFingerprintGenerator T045" # fleet_manager/app/services/fingerprint.py
Agent: "Implement POST /v1/proxies T048"           # fleet_manager/app/api/v1/proxies.py
Agent: "Implement GET /v1/fleet/status T049"       # fleet_manager/app/api/v1/fleet.py
```

---

## Implementation Strategy

### MVP First (User Story 1 Only)

1. Complete Phase 1: Setup
2. Complete Phase 2: Foundational (CRITICAL — blocks all stories)
3. Write and confirm red: T016–T022 (US1 tests)
4. Complete Phase 3: US1 implementation (T023–T038)
5. **STOP and VALIDATE**: Run `pytest tests/integration/test_task_dispatch.py -v`
6. Demo: n8n → POST /v1/action → kurigram → webhook round-trip

### Incremental Delivery

1. Setup + Foundational → Foundation ready
2. US1 → Task dispatch works → MVP demo
3. US2 → Inbound message monitoring → Conversational automation possible
4. US3 → Onboarding API → Self-service account import
5. US4 → Warmup pipeline → Fully automated account maturation
6. US5 → Health monitoring → Production-grade fleet visibility

### TDD Cycle (mandatory per FR-027)

For each story phase:
```
1. Write test file → confirm ALL tests FAIL (red)
2. Implement minimum service/worker/endpoint to pass first test
3. Run pytest — confirm first test passes (green)
4. Refactor while keeping green
5. Repeat for next test in file
6. Commit test + implementation together
```

---

## Summary

| Phase | Tasks | Story | Priority |
|-------|-------|-------|----------|
| Phase 1: Setup | T001–T006 | — | P0 |
| Phase 2: Foundational | T007–T015 | — | P0 |
| Phase 3: Task Dispatch | T016–T038 | US1 | **P1 MVP** |
| Phase 4: Watcher | T039–T042 | US2 | P2 |
| Phase 5: Onboarding | T043–T050 | US3 | P3 |
| Phase 6: Warmup | T051–T054 | US4 | P4 |
| Phase 7: Fleet Health | T055–T058 | US5 | P5 |
| Phase 8: Polish | T059–T063 | — | Post-MVP |
| **Total** | **63 tasks** | 5 stories | |

**Test tasks**: 15 (T016–T022, T039, T043–T044, T051–T052, T055 + unit test files T016–T019)
**Implementation tasks**: 43
**Setup/infrastructure**: 5

**Coverage target**: ≥80% on fleet_manager/app/services/, workers/, watchers/, api/
**Acceptance test count**: 15 scenarios (4 + 3 + 3 + 3 + 3) mapping to `test_s<N>_sc<M>_<brief>` functions

---

## Notes

- `[P]` tasks have different target files and no dependency on incomplete siblings — safe to parallelize
- Story labels `[US1]–[US5]` map directly to user stories in spec.md
- Each user story phase is independently completable and testable
- TDD cycle: confirm red → implement → confirm green → refactor → commit
- Outbound HTTP (webhook delivery) is the ONLY permitted mock target — use `respx` in tests
- PostgreSQL and Redis MUST be real services in integration tests (no mocks per Constitution Principle VII)
- `warmup_action` task type is INTERNAL ONLY — never accepted via `POST /v1/action`
- `proxy_tz_offset` is used ONLY by WorkingHoursGuard — NOT passed to kurigram Client constructor
- `access_hash` extraction: use `await client.resolve_peer(peer_id)` while `async with client:` is active
