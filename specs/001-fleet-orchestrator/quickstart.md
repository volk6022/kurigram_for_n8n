# Quickstart: Telegram Fleet Orchestrator v2.0

**Branch**: `001-fleet-orchestrator`
**Date**: 2026-04-08

This guide gets the fleet running locally via Docker Compose and walks through onboarding your first account and submitting a task from n8n.

---

## Prerequisites

- Docker + Docker Compose v2
- MaxMind GeoLite2 databases: `GeoLite2-City.mmdb` and `GeoLite2-ASN.mmdb` (free account at maxmind.com)
- At least one Telegram session string — generate with:
  ```bash
  python scripts/gen_session.py
  ```
  (Runs an interactive kurigram client and calls `await client.export_session_string()`; prints the string to copy into your account record.)
- A SOCKS5 proxy with known country

---

## 1. Clone and Configure

```bash
git clone <repo-url>
cd kurigram_for_n8n/fleet_manager

# Copy the GeoLite2 databases into the project root
cp /path/to/GeoLite2-City.mmdb ./GeoLite2-City.mmdb
cp /path/to/GeoLite2-ASN.mmdb  ./GeoLite2-ASN.mmdb

# Create environment file
cp .env.example .env
```

Edit `.env`:

```env
# Database
POSTGRES_USER=fleet
POSTGRES_PASSWORD=changeme
POSTGRES_DB=fleet_db
DATABASE_URL=postgresql+asyncpg://fleet:changeme@postgres:5432/fleet_db

# Redis
REDIS_URL=redis://redis:6379/0

# Gateway
API_KEY=your-secret-api-key-here

# n8n system-wide webhook (REQUIRED — receives ban/proxy/warmup system events)
N8N_SYSTEM_WEBHOOK_URL=https://your-n8n.example.com/webhook/fleet-system-events

# GeoIP
GEOIP_CITY_DB_PATH=/app/GeoLite2-City.mmdb
GEOIP_ASN_DB_PATH=/app/GeoLite2-ASN.mmdb
```

---

## 1b. Connect to n8n Docker Network

If n8n runs in its own Docker Compose stack, the fleet gateway must share a Docker
network with it for webhook delivery to work locally. Add to `docker-compose.yml`:

```yaml
networks:
  n8n_default:
    external: true

services:
  gateway:
    networks:
      - default
      - n8n_default
```

Then set `N8N_SYSTEM_WEBHOOK_URL` (and per-task `webhook_url` values) to
`http://n8n:5678/webhook/...` using the internal Docker hostname instead of `localhost`.

---

## 2. Start All Services

```bash
docker compose up -d
```

Services started:
| Service | Port | Role |
|---------|------|------|
| `gateway` | 8000 | FastAPI gateway (n8n entry point) |
| `worker_1` | — | ARQ worker (task executor) |
| `worker_2` | — | ARQ worker (task executor) |
| `watcher_1..4` | — | Watcher processes (75 accounts each) |
| `postgres` | 5432 | PostgreSQL 15 |
| `redis` | 6379 | Redis 7 |

Check health:
```bash
curl http://localhost:8000/health
# {"status":"ok","postgres":"connected","redis":"connected"}
```

---

## 3. Run Database Migrations

```bash
docker compose exec gateway alembic upgrade head
```

---

## 4. Add an api_id to the Pool

Before onboarding accounts, add at least one api_id:

```bash
curl -X POST http://localhost:8000/v1/api-credentials \
  -H "X-API-Key: your-secret-api-key-here" \
  -H "Content-Type: application/json" \
  -d '{"api_id": 6, "api_hash": "your-api-hash-here"}'
```

---

## 5. Onboard Your First Account

```bash
curl -X POST http://localhost:8000/v1/accounts \
  -H "X-API-Key: your-secret-api-key-here" \
  -H "Content-Type: application/json" \
  -d '{
    "phone": "+79001234567",
    "session_string": "BQABAAEAv...",
    "proxy_url": "socks5://user:pass@1.2.3.4:1080",
    "use_case": "reactions"
  }'
```

Expected response (201 Created):
```json
{
  "account_id": 1,
  "phone_country": "RU",
  "proxy_country": "RU",
  "geo_status": "OK",
  "device_fingerprint": {
    "device_model": "Samsung SM-A556B",
    "system_version": "SDK 34",
    "app_version": "12.6.1 (6653)"
  },
  "warmup_tier": "fresh",
  "status": "warmup"
}
```

The account enters the warmup pipeline automatically. For `use_case=reactions`, it will be `ready` after 7 days.

---

## 6. Add Reserve Proxies

```bash
curl -X POST http://localhost:8000/v1/proxies \
  -H "X-API-Key: your-secret-api-key-here" \
  -H "Content-Type: application/json" \
  -d '{
    "url": "socks5://user:pass@5.6.7.8:1080",
    "proxy_type": "residential"
  }'
```

Reserve proxies are health-checked every 5 minutes and used for automatic failover.

---

## 7. Submit a Task from n8n

Once the account reaches `warmup_tier=ready` and `status=active`, submit tasks:

```bash
curl -X POST http://localhost:8000/v1/action \
  -H "X-API-Key: your-secret-api-key-here" \
  -H "Content-Type: application/json" \
  -d '{
    "account_id": 1,
    "action": "send_message",
    "payload": {
      "recipient_username": "someuser",
      "text": "Hello!",
      "reply_to_msg_id": null
    },
    "webhook_url": "https://your-n8n.example.com/webhook/task-result"
  }'
```

Response (202 Accepted):
```json
{
  "task_id": "f47ac10b-58cc-4372-a567-0e02b2c3d479",
  "status": "queued",
  "account_id": 1
}
```

n8n will receive a `task_complete` or `task_failed` webhook at the provided URL.

---

## 8. Check Fleet Status

```bash
curl http://localhost:8000/v1/fleet/status \
  -H "X-API-Key: your-secret-api-key-here"
```

---

## 9. Migrate Existing .session Files

If you have existing Pyrogram `.session` files:

```bash
docker compose exec gateway python scripts/migrate_sessions.py \
  --sessions-dir /path/to/sessions \
  --proxy-csv /path/to/proxies.csv \
  --use-case cold_dm
```

The script reads each `.session` file, extracts the session string, matches it to a phone number and proxy from the CSV, runs geo-validation, assigns a device fingerprint, and inserts the account record.

---

## 10. Monitoring

Prometheus metrics:
```bash
curl http://localhost:8000/metrics
```

Key metrics to watch:
- `fleet_accounts_total{status="active"}` — healthy active accounts
- `fleet_tasks_completed_total{result="success"}` — task success rate
- `fleet_watcher_sessions_active` — current watcher load
- `fleet_proxy_health_failures_total` — proxy issues

---

## 11. Running Tests

### Start test-profile services (dedicated test DB)

```bash
docker compose --profile test up -d postgres_test redis
docker compose exec gateway alembic -x db=test upgrade head
```

### Unit tests (no external services required)

```bash
docker compose exec gateway pytest tests/unit/ -v
```

### Integration tests (requires PostgreSQL + Redis)

```bash
docker compose exec gateway pytest tests/integration/ -v
```

### Contract tests (schema validation only)

```bash
docker compose exec gateway pytest tests/contracts/ -v
```

### Full suite with coverage gate

```bash
docker compose exec gateway pytest \
  --cov=fleet_manager/app \
  --cov-report=term-missing \
  --cov-fail-under=80
```

### TDD workflow (red → green → refactor)

1. Write a failing test for the acceptance scenario (`test_s<N>_sc<M>_<name>`)
2. Run `pytest tests/unit/test_<module>.py::test_<name> -x` — confirm it fails (red)
3. Write minimum implementation to pass (green)
4. Refactor, keeping the test green
5. Commit test + implementation together

---

## Common Admin Operations

```bash
# Reactivate a sleeping account (after assigning a new healthy proxy)
curl -X POST http://localhost:8000/v1/accounts/1/reactivate \
  -H "X-API-Key: your-secret-api-key-here" \
  -H "Content-Type: application/json" \
  -d '{"proxy_url": "socks5://user:pass@9.10.11.12:1080"}'

# Un-ban an account (manual admin decision)
curl -X POST http://localhost:8000/v1/accounts/1/unban \
  -H "X-API-Key: your-secret-api-key-here"

# Reassign a proxy to an account (triggers geo-revalidation)
curl -X PUT http://localhost:8000/v1/accounts/1/proxy \
  -H "X-API-Key: your-secret-api-key-here" \
  -H "Content-Type: application/json" \
  -d '{"proxy_url": "socks5://user:pass@2.3.4.5:1080"}'
```
