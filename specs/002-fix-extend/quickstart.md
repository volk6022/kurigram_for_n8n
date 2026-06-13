# Quickstart: Fix & Extend (v2.1)

> Extends the 001 quickstart. Only the v2.1 deltas are shown.

## 1. Bring up the stack (now with mcp + backup)

```bash
cd fleet_manager
cp .env.example .env   # set API_KEY, N8N_SYSTEM_WEBHOOK_URL, BACKUP_*, MCP_*
docker compose up -d postgres redis
alembic upgrade head            # creates partitioned peer_access_hashes (pah_0k…pah_9k)
docker compose up -d gateway worker_1 worker_2 watcher_1 mcp backup
```

Verify partitions:
```bash
docker compose exec postgres psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
  -c "select relname from pg_class where relname like 'pah_%' order by 1;"
# expect pah_0k … pah_9k
```

## 2. End-to-end dispatch (now actually executes)

```bash
curl -s -X POST localhost:8000/v1/action -H "X-API-Key: $API_KEY" -H 'Content-Type: application/json' \
  -d '{"account_id":1,"action":"send_message",
       "payload":{"recipient_username":"someuser","text":"hi"},
       "webhook_url":"https://n8n.example/webhook/r"}'
# → 202 {"task_id":"…","status":"queued","account_id":1}
# worker claims → executing → complete → task_complete webhook to n8n
```

## 3. MCP

```bash
# HTTP transport on MCP_HTTP_PORT (default 8001); or stdio for local agents
# list tools, then dispatch_action with the same payload as REST → same task_id semantics
```

## 4. Restart durability test

```bash
docker compose kill worker_1      # simulate hard crash mid-task
docker compose up -d worker_1     # startup recovery resets stale 'executing' → 'queued'
# affected account resumes; deferred scheduler re-enqueues due deferred tasks
```

## 5. Backups & restore

```bash
ls backups/                       # fleet_YYYYmmdd_HHMMSS.dump appears on schedule
# restore into a fresh DB:
bash scripts/restore.sh           # pg_restore newest dump, then alembic upgrade head (no pending)
```

## 6. Tests (honest)

```bash
# with infra down → tests SKIP (never silently pass)
pytest fleet_manager/tests -q
# with infra up → real migrated schema, faked kurigram, webhooks via respx
docker compose up -d postgres redis
pytest fleet_manager/tests --cov=app --cov-report=term-missing --cov-fail-under=80
```
