# Contract: Restart Recovery & Database Backups

**Branch**: `002-fix-extend` | **Date**: 2026-06-04 | **FR-120–125**

## A. Startup recovery routine (FR-120)

Runs once on worker/gateway startup, before accepting work:

```
recover_orphaned_tasks(db, lease=RECOVERY_LEASE_SECONDS):
    UPDATE tasks
       SET status='queued', started_at=NULL
     WHERE status='executing'
       AND started_at < now() - (lease seconds)
    -- then re-enqueue each affected task respecting per-account FIFO
```

- Lease MUST be > `job_timeout` (300 s); default 600 s.
- Idempotent: safe to run on every boot; a currently-running task (recent `started_at`) is untouched.

## B. Deferred-task scheduler (FR-105)

Periodic (every `DEFERRED_SCHEDULER_INTERVAL_SECONDS`, default 30 s):

```
SELECT id FROM tasks
 WHERE status='deferred' AND deferred_until <= now()
 ORDER BY priority DESC, created_at
 FOR UPDATE SKIP LOCKED;
-- transition deferred → queued, then enqueue if account has no executing task
```

Guarantees: every deferred task is re-enqueued exactly once per due-window (idempotent via locked status transition); combined with §A this yields at-least-once eventual execution after any restart.

## C. Watcher crash recovery (FR-120/121)

- `WatcherRotationManager.crash_recovery(db)` MUST be invoked in `watcher_process.main()` at startup: scan `watcher:shard:*`, drop shards whose PID is dead (validated by PID + stored start-time), redistribute their accounts on the next claim with no duplication.
- Shard key TTL ≈ 120 s, refreshed by the 60 s heartbeat.
- On memory-threshold exit / SIGTERM: `graceful_shutdown()` clears the shard and stops all kurigram clients before `sys.exit`.

## D. Backup job (FR-122/123/125)

Compose service `backup` (shares Postgres network), loop:

```sh
while true; do
  ts=$(date -u +%Y%m%d_%H%M%S)
  pg_dump -Fc "$DATABASE_URL_LIBPQ" > "$BACKUP_DIR/fleet_${ts}.dump" \
    && echo '{"event":"backup_ok","file":"fleet_'$ts'.dump"}' \
    || echo '{"event":"backup_failed","ts":"'$ts'"}'   # structured log; optional backup_failed webhook
  # retention: delete > BACKUP_RETENTION_DAYS old, but always keep newest BACKUP_KEEP_MIN
  find "$BACKUP_DIR" -name 'fleet_*.dump' -mtime +"$BACKUP_RETENTION_DAYS" -delete
  sleep "$BACKUP_INTERVAL_SECONDS"
done
```

- `$BACKUP_DIR` is a host-mounted volume (survives container loss).
- Custom format (`-Fc`) for selective `pg_restore`; MVCC-consistent under concurrent writes.

## E. Restore procedure (FR-124)

```sh
# 1. fresh empty database
createdb fleet_db   # or docker compose up postgres
# 2. restore newest dump
latest=$(ls -t "$BACKUP_DIR"/fleet_*.dump | head -1)
pg_restore --clean --if-exists --no-owner -d "$DATABASE_URL_LIBPQ" "$latest"
# 3. verify schema is current
alembic upgrade head   # expect: no pending migrations
```

Acceptance: row counts for accounts/tasks/proxies/peers/access-hashes/warmup match the dump (SC-104); the fleet starts and serves `/health` ok.
