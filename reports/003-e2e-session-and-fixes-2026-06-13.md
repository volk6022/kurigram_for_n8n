# Fleet Orchestrator — Live E2E Session, Bug Fixes & Cross-Project Work (2026-06-13)

**Branch**: `001-fleet-orchestrator`
**Operator machine**: Windows 10, home network behind an unstable Happ VPN tunnel + puls-proxy residential pool.
**Scope of this session**: first-ever *live* end-to-end run of the Telegram fleet against the real Telegram network, classification of every result, fixes for the blocking bugs found, plus the surrounding cross-project work (atomic-scraper infra, research-analysis review, knowledge-base articles).

---

## 1. Executive summary

- The **core outbound loop (US1) works end-to-end against real Telegram**: API gateway → Postgres → ARQ worker → guards → StatelessManager → kurigram → puls RU residential proxy → Telegram (real message delivered) → task `complete` → webhook. Verified with real `telegram_message_id`s (8, 9, 10).
- A **real Telegram session** (imported tdata) was confirmed alive via a zero-risk `get_me()` through the proxy pool.
- **Five bugs found and fixed** (all verified): three blocking bugs in the watcher (US2 never ran at all), a proxy login-country parser bug, a `resolve_username` robustness bug, and the C9 warmup-schedule defect (FR-110).
- **Test baseline after fixes: 124 passed / 1 failed / 7 skipped** — the remaining red items are *unimplemented 002 features*, not bugs.
- **Two findings left for a design decision**: a FIFO (FR-021) race and an un-enforced warmup gate (G4).
- Surrounding work: atomic-scraper full stack brought up (docker + pm2), the 300-org research analysis reviewed, and **two detailed knowledge-base articles** produced via the research agent.

---

## 2. Infrastructure brought up

### 2.1 atomic-scraper-service (docker + pm2)
- **Docker**: `redis` (16379) + `searxng` (8080, was already up).
- **pm2 `ecosystem.config.js`**: `llama-server` (Qwen3.5-9B-Claude-4.6-Opus-Reasoning-Distilled, GGUF Q4_K_S, port 20022), `scraper-api` (FastAPI, 8000), `taskiq-worker`.
- Research-agent endpoint validated: `POST /api/v1/research/run` (header `X-API-Key: default_internal_key`, body `{query, mode, language}`) → poll `GET /api/v1/research/status/{id}`. Tasks accepted and processed.
- **Caveat discovered**: `/healthz` reports `browser_pool: degraded`; `quality`-mode research runs stalled at 0% for 30–40 min (Playwright/proxy path), while `balanced` mode completed reliably (2.5–10 min/query). Use `balanced`.

### 2.2 Fleet manager (run on the HOST, not the docker image)
- The fleet `docker-compose` builds a gateway image, but `docker build` **fails through the VPN** — `TLS handshake timeout` pulling `python:3.11-slim` from Docker Hub. Docker Hub is unreachable on the tunnel.
- Pivoted to **host execution via `uv`** (PyPI is reachable when the VPN is up; Docker Hub is not):
  - `docker compose up -d postgres redis` (postgres on 5434, redis on 6379).
  - gateway: `PYTHONPATH=. uv run uvicorn app.main:app --port 8010` (8000 is taken by atomic-scraper-api).
  - worker: `PYTHONPATH=. uv run python -m arq app.workers.arq_settings.WorkerSettings`.
  - a local webhook sink on :9099 (`scripts/_webhook_catcher.py`).
- **Gotchas fixed during bring-up**:
  - The persisted Postgres volume held a **stale schema** (`tasks.started_at` missing); `Base.metadata.create_all` does not ALTER existing tables. Fixed with `DROP SCHEMA public CASCADE; CREATE SCHEMA` + gateway restart (lifespan re-creates the schema).
  - `uv run pytest` picks up the **system Python 3.14** (no `arq`); the project venv is correct — install dev deps with `uv sync --extra dev`, then `uv run` resolves the venv.
  - `GeoLite2-City.mmdb` / `GeoLite2-ASN.mmdb` are **empty directories** (Docker auto-created them on a missing bind-mount). `GeoMatchValidator` tolerates their absence; proxy country falls back to the login hint / explicit field.

---

## 3. Network / proxy / VPN diagnosis (the key blocker)

The recurring "proxies unreachable" problem was root-caused:

- The home machine routes **all traffic through the Happ VPN tunnel** (`happ-tun`, default route metric 0). Egress IPs observed: a Dutch datacenter (`141.98.6.107`, AS213702 QWINS), then rotating others.
- `np.puls-proxy.com` resolves to `74.81.81.81` consistently via Google + Cloudflare DNS — a real gateway, **not** a DNS hijack.
- The gateway **accepts the TCP connection but silently drops the proxy request** (CONNECT → 0 bytes, timeout) when the source IP is not whitelisted. puls authorizes by **client-IP whitelist**.
- Therefore proxies fail whenever traffic exits from a non-whitelisted VPN IP. Once the operator switched the VPN to a whitelisted exit, proxies returned real **RU residential** exits (Intersvyaz, etc.).

**Key insight (corrects the "don't dirty the IP" concern):** when traffic goes *through* the puls proxy, scraping/Telegram targets see the **puls RU exit IP**, not the VPN IP. Whitelisting the VPN IP at puls therefore does **not** expose/"dirty" it. Only proxy-less direct egress dirties the VPN IP.

**Operational fragility found**: `sessttl.10` rotates each port's residential exit every ~10 min, so any single port is intermittently dead. Clients must **iterate ports**; the fleet stores ONE proxy per account and does not iterate, so a dead rotation hangs a task until `job_timeout` (300 s) unless a reserve proxy + failover is configured.

---

## 4. Telegram session smoke (imported tdata)

- `fleet_manager/tdata/` held a converted `234647880_pyrogram.session` + metadata JSON (US account, +1 346…, "Brittany Frost", Telegram-Desktop fingerprint, api_id 2040).
- A copy-on-write smoke (preserving the original `.session` and the Desktop fingerprint, iterating proxy ports) connected via port 11001 and `get_me()` returned the real identity → **session is ALIVE**.
- Geo note: account is US but only RU puls exits are provisioned. Read-only `get_me` through a RU IP is low-risk; the operator accepted the geo mismatch for this throwaway. Outbound on a wrong-geo account is a ban trigger — a clean full e2e needs geo-coherent RU burners.

---

## 5. Live E2E results (against real Telegram)

| Plan § | Capability | Result |
|---|---|---|
| §4 | `send_message` (US1) | ✅ delivered to Saved Messages; real `telegram_message_id` 8/9/10; `task_complete` webhook with the real id. kurigram auto-recovered from a transient proxy-rotation timeout mid-send. |
| §4 | `resolve_username` (FR-009/010) | ✅ `@BotFather` → `global_peers` row + `peer_access_hashes` row (per-account access-hash isolation). |
| §4 | FIFO (FR-021) | ⚠️ **violated under concurrent dispatch** — see §7. |
| §3 | Onboard happy-path | ✅ via a declared `proxy_country` (test override); fingerprint preserved (FR-146). |
| §3/§6 | Geo gates | ✅ explicit `geo_mismatch` (US vs RU) → 422, nothing persisted; datacenter proxy → 422; **runtime** drift (proxy.country flipped to RU) → dispatch 409 + account → `sleeping` + `geo_reject` webhook. |
| §9 | Fault tolerance (US3) | ✅ killed the worker mid-task → orphaned `executing`; on restart `recover_orphaned_tasks count=1` reset it → `queued` → re-enqueued (at-least-once). The re-send then failed on a dead proxy rotation (`TimeoutError`) — the *recovery mechanism* itself is proven. |
| §11 | Observability | ✅ `/v1/fleet/status`, `/v1/fleet/metrics` (Prometheus) respond. |
| §5 | Watcher inbound (US2) | ⚠️ was 100% broken (3 bugs); after fixes the watcher claims its shard, builds the client and connects to a Telegram DC via the proxy. Full inbound-delivery test still needs a 2nd account + stable proxy. |
| §6 | FloodWait | ⏭️ not triggered (would burn the account). |
| §7 | MCP parity (US5) | ❌ not implemented (specs only). |
| §10 | Backups/restore (US4) | ❌ not implemented (specs only). |

---

## 6. Bugs found and FIXED (verified; uncommitted → committed in this change)

### 6.1 `app/watchers/watcher_process.py` — watcher (US2) never ran (3 blocking bugs)
1. `async with clients:` on a **plain list** → `TypeError: 'list' object does not support the asynchronous context manager protocol`. Replaced with: start each client (guarded so one bad proxy doesn't abort the shard), keep the process alive (`asyncio.Event().wait()`), stop all clients on shutdown.
2. `Client(...)` was missing the **required `name`** positional → every client creation raised. Added `name=f"watch_{account_id}"`, `in_memory=True`.
3. Wrong decorator `@client.on(filters.incoming_message)` (`Client` has no `.on`, and there is no `filters.incoming_message`) → fixed to `@client.on_message(filters.incoming)`.
4. (H4) The handler captured the loop variable `account_id`; bound it as a default arg so each handler attributes messages to its own account.

### 6.2 `app/services/proxy_manager.py` — `country_from_login_hint`
- Split the puls login `…__cr.ru;sessttl.10` only on `.`, yielding `"ru;sessttl"` (len ≠ 2) → country could not be auto-detected, forcing an explicit `proxy_country` on every onboard. Now splits on `;` too. Verified: onboarding auto-detects `RU` and the geo gate returns `geo_mismatch` instead of "cannot determine".

### 6.3 `app/workers/resolve_username.py`
- `users[0]` raised `IndexError` when `get_users()` returned an empty list (e.g. a channel/non-user username). Guarded to return `None` gracefully.

### 6.4 `app/services/warmup.py` — defect C9 / FR-110 (warmup schedule)
- The 001 schedule used cumulative `days_min` thresholds `3/7/14/21` for *every* use-case and the wrong action names (`profile_view`, `channel_subscribe`).
- Replaced `WARMUP_SCHEDULES` with the authoritative **data-model §9** structure: per-tier `days` summing to totals **reactions 7 / join_groups 14 / cold_dm 30 / inviting 45**, with the correct action names (`profile_setup`, `subscribe_channels`, `read`, `react`, `forward`, `cross_message_reply`, `join_group`, `send_message`, `invite_to_group`).
- Rewrote `advance_tier_if_due` to advance on the **cumulative** day budget (sum of `days` fresh..current).
- Updated the two legacy unit tests that encoded the old buggy semantics (`profile_view`→`profile_setup`; reactions-basic "not enough days" 5→2). `test_c9_warmup_schedule_totals_match_data_model` now passes.

---

## 7. Bugs found, NOT fixed (need a design decision)

- **FIFO (FR-021) race.** The gateway (`actions.py`) enqueues every task straight to ARQ; the worker's `_other_executing` FIFO check is a read-then-write with no account lock, and `WorkerSettings.max_jobs=10`. Two same-account tasks dispatched back-to-back **both** went `executing` simultaneously. FIFO is only honoured for *subsequent* tasks via `enqueue_next`. Fix needs an account-level lock (Postgres advisory lock or a partial unique index on one `executing` row per account).
- **Warmup gate (G4) not enforced at dispatch.** `BaseTask.prepare` checks banned/sleeping/geo/flood/working-hours but never consults `warmup_tier` / `get_allowed_actions`. A `fresh` account sent cold `send_message`s freely. (This is separate from the C9 *schedule* fix; it is the *enforcement* gap.)

---

## 8. Not implemented (002 specs exist; code does not)

- **MCP server (US5)** — `app/mcp/server.py` absent; `specs/002-fix-extend/contracts/mcp-interface.md` only.
- **Scheduled backups + restore (US4)** — no `scripts/backup.sh` / `scripts/restore.sh`, no backup service in compose; `recovery-and-backup.md` only.
- **TelemetryEvent model (FR-143)** — research instrument table; absent.
- **Hot-reloadable `config/safety.yaml` (FR-145)** — warmup/limits still in code, not externalised.

These are the source of the remaining failing/skipped tests and are genuine feature work, not regressions.

---

## 9. Test baseline (after fixes)

Run on a **clean** `fleet_db` schema, `API_KEY=change_me_in_production` (the value the tests hardcode), via the project venv:

```
124 passed, 1 failed, 7 skipped
```

- **1 failed**: `test_telemetry_event_model_present` (FR-143, unimplemented).
- **7 skipped**: MCP server (×2), `backup.sh`, `restore.sh`, backup compose service, `config/safety.yaml`.
- Pitfalls for re-running: the fix_extend suite hits the **same DB** as `DATABASE_URL`, so run on a clean schema (else onboarding tests collide with leftover rows). Tests authenticate with `change_me_in_production`. `uv sync --extra dev` is required so the venv has `pytest` (otherwise `uv run pytest` falls back to system Python without `arq`).

---

## 10. Research-analysis review (300-org, 2nd iteration)

Reviewed `Atomic-Scraper-Service/research_analysis/REPORT_3zones.md`. The 300-org run (3 zones × 100, new service-agent) vs the rejected 517 baseline:

| Metric | 517 (old) | 300 (new) | Δ |
|---|---|---|---|
| email found | 15.5% | 40.3% | ×2.6 |
| problems_signals filled | 15.9% | 81.3% | ×5.1 |
| INN found | ~4% | 26.0% | ×6.5 |
| socials | 80.9% | 86.7% | +6pp |
| government flag | 0 | 29 orgs | works now |
| tokens/org (mean) | 60.4k | 102.0k | +69% |

**Outreach takeaway**: the dominant channel is **social networks (87%, VK for almost every live business)** + email up to 40%; **Telegram is under-filled (49 handles)** because the run was `NO_TELEGRAM` — a Telegram backfill via the fleet is the planned next step (directly motivating the kurigram work).

---

## 11. Knowledge-base articles produced (via the research agent)

Two detailed articles written into the Obsidian vault (`own_knowledge_base/wiki/career/`), matching frontmatter/wikilink conventions:

1. **`cold-email-deliverability-ru-2026.md`** (275 lines) — SPF/DKIM/DMARC mechanics with ready-to-paste DNS records (Gmail/Mail.ru/Yandex 360), domain-warmup schedule, RU provider comparison, anti-spam content/behaviour signals, launch checklist. Backed by 2 completed research tasks.
2. **`multichannel-outreach-email-telegram-ru-smb.md`** (210 lines) — reply-rate benchmarks (TG 8–15% vs cold email 0.2–0.8% in RU), Telegram-first sequencing, contact-discovery tactics, integrated pipeline. Backed by 1 completed research task.

Gaps flagged in the articles where research stalled (RU SMTP-relay limits; automated TG phone→username lookup) — `quality` mode timed out, only `balanced` completed.

---

## 12. Files changed / artifacts

**Committed in this change** (code + tests + this report):
- `fleet_manager/app/watchers/watcher_process.py`
- `fleet_manager/app/services/proxy_manager.py`
- `fleet_manager/app/services/warmup.py`
- `fleet_manager/app/workers/resolve_username.py`
- `fleet_manager/tests/unit/test_warmup_schedule.py`
- `fleet_manager/tests/unit/test_warmup_extra.py`
- `reports/003-e2e-session-and-fixes-2026-06-13.md`

**Deliberately NOT committed (secrets / local-only)**:
- `fleet_manager/tdata/` — real Telegram session + metadata.
- `fleet_manager/proxies.txt`, `fleet_manager/.env` — proxy/API credentials.
- `fleet_manager/scripts/_smoke_tdata.py`, `_export_session.py`, `_webhook_catcher.py` — local e2e helpers that embed proxy credentials (kept untracked).

---

## 13. Recommendations / next steps

1. **Geo-coherent burners** — onboard RU-phone accounts for the RU proxy pool to run a clean full e2e (outbound, watcher inbound, FloodWait, proxy failover) without geo overrides.
2. **Proxy resilience** — add reserve proxies per account (FR-008) and/or client-side port iteration so a 10-min rotation doesn't hang tasks; consider whitelisting a stable VPN exit at puls.
3. **Fix FIFO race** (account-level lock) and **enforce the warmup gate** at dispatch (`prepare` should consult `get_allowed_actions`).
4. **Implement the 002 gaps** by priority: TelemetryEvent (FR-143), MCP server (US5), backups+restore (US4), hot `safety.yaml` (FR-145).
5. **Docker image** — build the fleet image off-VPN (Docker Hub is blocked through the tunnel) or pre-pull `python:3.11-slim`.
6. **Email module** — `repos/email-sanding/` scaffolded; start from the new `cold-email-deliverability-ru-2026.md` KB article (SPF/DKIM/DMARC + warmup before any sending).
