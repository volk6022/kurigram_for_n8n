# End-to-End Test Plan — Telegram Fleet Orchestrator (with a REAL Telegram session)

**Audience**: operator/QA running the fleet against the live Telegram network.
**Goal**: validate the full n8n / MCP / API → kurigram → Telegram → webhook loop, ban-safety guards, fault tolerance, and backups with **one or more real Telegram accounts**.
**Scope**: this is a *manual / semi-automated* plan. Automated CI tests fake kurigram at the `StatelessManager` boundary (never touch the real network); this plan is the only place a real MTProto session is used.

> ⚠️ **Safety first.** A misconfigured fleet bans real accounts. Use **throwaway / low-value accounts** for the first full pass. Never point E2E at production accounts until §1–§7 pass on burners. One real account + one matching proxy is enough for most checks.

---

## 0. Pre-requisites & safety gates

| Item | Requirement |
|---|---|
| Accounts | ≥2 burner Telegram accounts, each a real registered number with an active session |
| Proxies | ≥2 proxies whose **IP country matches each account's phone country** (residential/mobile preferred; **never** datacenter for account ops) + ≥1 reserve proxy of the same country |
| api_id/api_hash | A real pair from my.telegram.org (prefer official Android id 6 for the first accounts) |
| GeoIP | `GeoLite2-City.mmdb` + `GeoLite2-ASN.mmdb` present and mounted |
| n8n | A reachable n8n instance with two webhook nodes: one for task results, one for system events (`N8N_SYSTEM_WEBHOOK_URL`) |
| Host | Docker + Docker Compose; a host dir for `./backups` |
| Secrecy | `.env` populated; session strings treated as secrets (plaintext per 001 assumption — restrict FS perms) |

**Hard safety gates (abort E2E if any fails):**
- G1 Geo-coherence: every account's phone country == proxy country (CRITICAL otherwise).
- G2 No datacenter proxy assigned to an account (HIGH/blacklisted).
- G3 Fingerprint coherence: device_model/system_version/app_version/lang_code/system_lang_code consistent with the proxy region; app_version current (Android 12.6.x / SDK 34–35 as of 2026).
- G4 Warmup respected: a `fresh` account must send **zero** cold messages.

---

## 1. Generate a real session string

```bash
cd fleet_manager
python scripts/gen_session.py     # interactive: api_id, api_hash, phone, code, (2FA)
# copies out a kurigram session_string — store it for onboarding
```

**Importing an existing bought session instead of authing:**

```bash
# (a) Telegram Desktop tdata folder -> kurigram session string (no network, no re-login;
#     preserves the original auth key + api_id, so identity is unchanged — FR-146):
pip install opentele kurigram TgCrypto
python scripts/tdata_to_session.py --tdata /path/to/tdata --user-id <id_from_meta_json>
#   verify the packer on any machine first:  python scripts/tdata_to_session.py --self-test

# (b) Validate the session + proxy + fingerprint with a zero-risk get_me() (M0 step 1):
python scripts/smoke_session.py --meta account.json \
  --session-string "<from step (a)>" \
  --proxy "socks5://<login>__cr.<country>:<password>@np.puls-proxy.com:11000"
```

> Run (a)/(b) on a host whose IP the proxy provider has whitelisted (a cloud sandbox is
> rejected by residential providers). The proxy exit country (`__cr.<country>`) MUST match
> the account's phone country. A Desktop session keeps its Desktop fingerprint — never
> re-fingerprint it as Android (ban trigger).

**Expected**: a non-empty session string; `smoke_session.py` prints `OK connected as: id=… username=… phone=…`.
**Record**: session string, phone, phone country, the proxy URL you will pair, use_case.

---

## 2. Bring up the stack & schema

```bash
cp .env.example .env   # fill API_KEY, N8N_SYSTEM_WEBHOOK_URL, POSTGRES_*, BACKUP_*, MCP_*
docker compose up -d postgres redis
alembic upgrade head
docker compose exec postgres psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
  -c "select relname from pg_class where relname like 'pah_%' order by 1;"
```
**Expected**: `pah_0k … pah_9k` partitions exist (validates FR-108/109). Then:
```bash
docker compose up -d gateway worker_1 worker_2 watcher_1 mcp backup
curl -s localhost:8000/health -H "X-API-Key: $API_KEY"
```
**Expected**: `{"status":"ok","postgres":"connected","redis":"connected"}`.

---

## 3. Register credential, onboard the real account, add reserve proxy

```bash
# 3a. api credential
curl -s -X POST localhost:8000/v1/api-credentials -H "X-API-Key: $API_KEY" \
  -d '{"api_id":6,"api_hash":"<hash>"}'
# 3b. onboard (real session + matching proxy)
curl -s -X POST localhost:8000/v1/accounts -H "X-API-Key: $API_KEY" -d '{
  "phone":"+79001234567","session_string":"<from step 1>",
  "proxy_url":"socks5://user:pass@<ru-ip>:1080","use_case":"reactions",
  "work_start":8,"work_end":22}'
# 3c. reserve proxy (same country)
curl -s -X POST localhost:8000/v1/proxies -H "X-API-Key: $API_KEY" \
  -d '{"url":"socks5://user:pass@<ru-ip-2>:1080","proxy_type":"residential"}'
```
**Expected 3b**: `201` with `geo_status":"OK"`, a device_fingerprint, `warmup_tier":"fresh"`, `status":"warmup"`, and a **persisted** row (verify in DB).
**Negative**: repeat 3b with a US datacenter proxy → `422 geo_mismatch`, **no** row created (validates G1/G2, FR-106).

---

## 4. Outbound action → real Telegram → webhook (core loop, US1)

> Use a recipient you control (a second burner or a test group). Respect rate limits (§8).

```bash
curl -s -X POST localhost:8000/v1/action -H "X-API-Key: $API_KEY" -d '{
  "account_id":1,"action":"send_message",
  "payload":{"recipient_username":"<your_other_burner>","text":"e2e ping"},
  "webhook_url":"https://<n8n>/webhook/result"}'
```
**Expected**:
1. `202 {"task_id":…,"status":"queued"}`.
2. A worker logs claim → `executing`; the message **actually arrives** on the recipient (check the other account / Telegram client).
3. n8n result webhook receives `task_complete` with a real `telegram_message_id`.
4. DB: task `complete`; an access-hash row exists for `(account_id, recipient peer_id)` in the right partition.

**FIFO (FR-021/102)**: fire two actions for the same account back-to-back → the second stays `queued` until the first completes (inspect `tasks.status`).

**Other actions**: repeat for `react`, `join_group`, `resolve_username`, `invite_to_group` (each within limits). Verify the corresponding Telegram side-effect and webhook.

---

## 5. Inbound monitoring (US2 / watcher, <5 s)

1. Ensure the account is in the watcher shard (`GET /v1/fleet/status` → `watcher_sessions.active ≥ 1`).
2. From another account, send a DM to the burner.
**Expected**: within **5 s**, n8n system webhook receives `incoming_message` with sender peer_id, chat id, text, timestamp, and the correct `account_id` (validates SC-002; watch for the handler-closure bug H4 — confirm the `account_id` is the *right* account if multiple are monitored).

---

## 6. Ban-safety guards (do NOT skip)

- **Geo CRITICAL at runtime**: temporarily reassign the account to a wrong-country proxy via `PUT /v1/accounts/{id}/proxy` → expect `422`; or force a mismatch and dispatch → expect the task rejected, account → `sleeping`, `geo_reject` system webhook.
- **FloodWait**: drive resolves/messages until Telegram returns `FloodWait(N)` (use a fresh low-trust account, small N) → expect account → `flood` until `flood_until`, task `deferred`, `flood_wait` webhook with exact expiry; **verify no retry before N elapses** (FR-013).
- **Proxy failover (FR-008)**: block the assigned proxy (firewall/kill) → within ~5 min the health loop assigns the reserve (→ `proxy_swap` webhook, account stays `active`); remove the reserve too → account → `sleeping` (→ `proxy_fail_sleeping`).
- **Warmup gate (G4)**: while `warmup_tier=fresh`, attempt a cold `send_message` → expect it blocked/deferred by warmup policy; only reactions/reads/subscribes allowed.

---

## 7. MCP parity (US5)

1. Connect an MCP client to the `mcp` service (stdio or `http://localhost:8001`); list tools → expect `dispatch_action`, `get_task_status`, `onboard_account`, `get_fleet_status`, `get_account`, `add_reserve_proxy`.
2. Call `dispatch_action` with the **same** payload as §4 → expect the same `{task_id,status,account_id}` semantics and a real Telegram side-effect + webhook.
3. Compare the persisted Task row from REST §4 vs MCP — identical `task_type`/`payload`/validation (SC-105).
4. Call any tool without the API key → rejected (FR-127).

---

## 8. Rate-limit / ban-safety budget (reference — keep within these on burners)

From the knowledge base (2026 empirical, per account, scale up only with age/Premium):

| Action | New-account/day | Rate cap |
|---|---|---|
| Cold DM (non-contacts) | 20–40 | 1 msg/s |
| Group invites | 5–40 | — |
| Join groups/channels | 50–100 | 5–10/h before FloodWait |
| Reactions | 250–500 | — |
| resolveUsername | n/a | 2–5 /min (rapid → 38 s→~6 min→~46 min FloodWait) |

Cold-message ramp: start 5/day, +2–3/week. Cross-warmup messages: 30–120 s delays, no pair < 48 h apart.

---

## 9. Fault tolerance (US3) — the hard-restart drill

1. Start a long action (or many), then **hard-kill** a worker mid-flight: `docker compose kill worker_1`.
2. Inspect DB: a task may be left `executing`.
3. `docker compose up -d worker_1`.
**Expected**: startup recovery resets stale `executing` (older than the recovery lease) → `queued`; the account's FIFO queue unblocks; the deferred scheduler re-enqueues due `deferred` tasks. The task eventually completes (**at-least-once** — a duplicate Telegram side-effect is possible if the crash happened after send but before commit; confirm and note).
4. **Full power-off drill**: `docker compose down` (without `-v`) then `docker compose up -d`; confirm accounts, tasks, proxies, peers, access-hashes all survive (Postgres volume) and processing resumes. Watcher shards re-claim within ~2 min (TTL), `crash_recovery()` redistributes dead shards with no duplication.

---

## 10. Backups & restore (US4)

1. Wait for / trigger a backup; confirm `./backups/fleet_<UTC>.dump` appears (FR-122).
2. Let retention run (or set a short `BACKUP_INTERVAL`/`BACKUP_RETENTION_DAYS` for the test) → old dumps pruned, newest `BACKUP_KEEP_MIN` retained (FR-123).
3. **Restore drill** into a fresh DB:
   ```bash
   bash scripts/restore.sh        # pg_restore newest dump
   alembic upgrade head           # expect: no pending migrations
   ```
   **Expected**: row counts for accounts/tasks/proxies/peers/access-hashes match the dump (SC-104); `/health` ok; a dispatched action works post-restore.
4. **Failure path**: fill the backup disk or stop Postgres → expect a `backup_failed` structured log (+ optional webhook); the fleet keeps serving (FR-125).

---

## 11. Observability (US6)

- `GET /metrics` → non-zero `fleet_tasks_dispatched_total`, `fleet_accounts_total{status}`, `fleet_webhook_deliveries_total`, `fleet_watcher_sessions_active` after the above steps.
- Container logs are valid JSON lines with `timestamp/level/service/account_id?/task_id?`.
- `GET /v1/fleet/status` counts match DB within 30 s of a status change (SC-007).

---

## 12. Sign-off checklist

- [ ] G1–G4 safety gates held throughout
- [ ] §4 real message delivered + `task_complete` webhook + access-hash persisted
- [ ] §4 FIFO: second same-account task waited
- [ ] §5 inbound webhook < 5 s, correct account_id
- [ ] §6 geo / FloodWait / proxy-failover / warmup guards all fired correctly
- [ ] §7 MCP parity with REST, auth enforced
- [ ] §9 hard-kill + full power-off recovered with no stuck/lost tasks (at-least-once understood)
- [ ] §10 backup produced, pruned, and **restored** successfully
- [ ] §11 metrics non-zero, logs JSON, status fresh
- [ ] No burner account banned during the run

**Exit criteria**: every box checked on burner accounts before any production account is onboarded.
