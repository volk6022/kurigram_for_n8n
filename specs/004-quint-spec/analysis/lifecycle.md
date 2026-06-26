# Kurigram Fleet Lifecycle: Precise State Machine & Worker Pipeline

**Specification version**: 003-safety-humanization-modernization (as of 2026-05-08)

**Source files**:
- `app/core/constants.py` — enum definitions
- `app/db/models.py` — Account, Task, TelemetryEvent schema
- `app/core/clock.py` — time-scale abstraction
- `app/workers/base_task.py` — single worker execution path
- `app/workers/_tg_errors.py` — Telegram error classification
- `app/services/telemetry.py` — telemetry event types
- `app/services/working_hours.py` — activity window gate
- `app/core/config.py` — HUMANIZE_ACTIONS setting

---

## 1. Enum Definitions

### AccountStatus (StrEnum)

```python
class AccountStatus(StrEnum):
    WARMUP = "warmup"
    ACTIVE = "active"
    FLOOD = "flood"
    SLEEPING = "sleeping"
    BANNED = "banned"
```

**Notes**:
- Default on creation (models.py line 29): `"warmup"`
- No explicit "new" state; accounts begin in `WARMUP`

### WarmupTier (StrEnum)

```python
class WarmupTier(StrEnum):
    FRESH = "fresh"
    BASIC = "basic"
    INTERMEDIATE = "intermediate"
    READY = "ready"
```

**Notes**:
- Default on creation (models.py line 31): `"fresh"`
- Denormalized on Account; used by telemetry and safety gate decisions

### TaskType (StrEnum)

```python
class TaskType(StrEnum):
    SEND_MESSAGE = "send_message"
    JOIN_GROUP = "join_group"
    REACT = "react"
    RESOLVE_USERNAME = "resolve_username"
    INVITE_TO_GROUP = "invite_to_group"
    WARMUP_ACTION = "warmup_action"
    GET_CHAT_INFO = "get_chat_info"
    GET_CHAT_HISTORY = "get_chat_history"
```

**Notes**:
- `READ_ACTIONS` (constants.py lines 33–39) are warmup-exempt but still read-budget-capped:
  ```python
  READ_ACTIONS = frozenset({
      TaskType.RESOLVE_USERNAME,
      TaskType.GET_CHAT_INFO,
      TaskType.GET_CHAT_HISTORY,
  })
  ```

### TaskStatus (StrEnum)

```python
class TaskStatus(StrEnum):
    QUEUED = "queued"
    EXECUTING = "executing"
    COMPLETE = "complete"
    FAILED = "failed"
    DEFERRED = "deferred"
```

**Notes**:
- Default on creation (models.py line 125): `"queued"`
- `DEFERRED` tasks are re-queued by recovery worker when `deferred_until <= now()`

### TelemetryEvent Types

Canonical event_type values (telemetry.py lines 19–25):

```python
ONBOARDED = "onboarded"
WARMUP_TIER = "warmup_tier"
FLOOD = "flood"
SLEEPING = "sleeping"
BANNED = "banned"
ACTION = "action"
SURVIVAL_TICK = "survival_tick"
```

**Telemetry record structure** (models.py lines 236–267):
- `event_type` (string) — one of the above
- `account_id` (BigInt, nullable) — survives account deletion
- `cohort` (string, nullable) — experimental cohort label
- `cause` (string, nullable) — why the event fired (error class, gate name, etc.)
- `action_type` (string, nullable) — task_type (for ACTION events)
- `target_kind` (string, nullable) — shape only (user/group/peer/message/channel)
- `outcome` (string, nullable) — ok/deferred/flood/banned/etc.
- `warmup_params` (JSONB, nullable) — {use_case, warmup_tier} snapshot at event time

---

## 2. Account State Transitions

**Codified transitions**: No explicit state-machine table in models.py; transitions are enforced by workers and gates.

**Allowed transitions in practice**:

| From | To | Trigger | Code location |
|------|----|---------|----|
| `warmup` | `sleeping` | geo-mismatch → RiskLevel.CRITICAL | base_task.py:67–68 |
| `warmup` | `sleeping` | datacenter-ASN block (account_facing action) | base_task.py:85–86 |
| `warmup` | `flood` | FloodWait on execute | base_task.py:443 |
| `warmup` | `banned` | BAN_ERRORS on execute | base_task.py:471 |
| `active` | `sleeping` | (same gates as warmup) | base_task.py:67–86 |
| `active` | `flood` | FloodWait on execute | base_task.py:443 |
| `active` | `banned` | BAN_ERRORS on execute | base_task.py:471 |
| `flood` | `active` | (implicit: account.flood_until expires, gate allows) | — |
| `flood` | `banned` | BAN_ERRORS if task retries during flood window | base_task.py:471 |
| `sleeping` | `active` | (implicit: same gates; manual reset not supported) | — |
| `banned` | — | (terminal: no recovery path) | — |

**Key observation**: No explicit `new` → `warmup` transition; accounts are created in `warmup`. State changes are **side effects** of gate enforcement or error handling in `run_task()`.

---

## 3. Worker Pipeline: `run_task()` Ordered Execution Path

**Single execution path** shared by all workers (base_task.py:304–523).

### Pipeline Stage 1: Task Load & Status Check
**Code**: base_task.py:320–327

1. Load Task by ID
2. Check Task.status == QUEUED; if not, return error
3. If Task not found, return `{"error": "task_not_found"}`

### Pipeline Stage 2: Prepare Gate
**Code**: base_task.py:329–344
**Method**: `BaseTask.prepare(ctx, account_id, db, account_facing: bool = True) -> Optional[dict]`

The `prepare()` gate runs **five sub-checks in order**. Returns `{"account": account}` if all pass; `None` otherwise. If `None`, caller decides defer vs. block.

#### Substep 2.1: Load Account
**Code**: base_task.py:47–56
- Load Account by id with proxy relationship
- If not found, return `None` (block)

#### Substep 2.2: Check Banned or Sleeping
**Code**: base_task.py:58–60
```python
if account.status in (AccountStatus.BANNED, AccountStatus.SLEEPING):
    logger.info("account_%s_not_runnable status=%s", account_id, account.status)
    return None
```
- Returns `None` (block, no state change)

#### Substep 2.3: Geo-Match Gate
**Code**: base_task.py:62–74
```python
geo_result = geo_match.GeoMatchValidator().validate(
    phone_country=account.phone_country,
    proxy_country=account.proxy.country if account.proxy else "XX",
)
if geo_result.risk == RiskLevel.CRITICAL:
    account.status = AccountStatus.SLEEPING
    await db.commit()
    await WebhookSender().send(
        delivery_id=0,
        url=get_settings().N8N_SYSTEM_WEBHOOK_URL,
        payload={"event": "geo_reject", "account_id": account_id},
    )
    return None
```
- If phone_country != proxy_country → `RiskLevel.CRITICAL`
- **Side effect**: Sets `account.status = "sleeping"` + commits immediately
- **Webhook**: Sends `"geo_reject"` event
- Returns `None` (block)

#### Substep 2.4: Datacenter-ASN Block (Account-Facing Actions Only)
**Code**: base_task.py:80–96
```python
if (
    account_facing
    and account.proxy is not None
    and is_datacenter_asn(account.proxy.asn)
):
    account.status = AccountStatus.SLEEPING
    await db.commit()
    await WebhookSender().send(
        delivery_id=0,
        url=get_settings().N8N_SYSTEM_WEBHOOK_URL,
        payload={
            "event": "asn_block",
            "account_id": account_id,
            "asn": account.proxy.asn,
        },
    )
    return None
```
- Only checked for `account_facing=True` (behavioral actions; skipped for warmup-exempt reads)
- If proxy ASN is datacenter → **Side effect**: `account.status = "sleeping"` + commits
- **Webhook**: Sends `"asn_block"` event
- Returns `None` (block)

#### Substep 2.5: Flood Window Gate
**Code**: base_task.py:98–99
```python
if account.flood_until and account.flood_until > _now():
    return None
```
- If `account.flood_until` is set and in future, return `None` (block, no state change)

#### Substep 2.6: Working Hours Gate
**Code**: base_task.py:101–103
```python
allowed, _ = working_hours.WorkingHoursGuard().check(account, _now())
if not allowed:
    return None
```
- For real (id-bearing) accounts: queries schedule_service (weekly schedule, presence, nightly window, rest days)
- For mock accounts: flat time-of-day check against `account.work_start`/`account.work_end` + proxy tz_offset
- Returns `None` if outside working hours (block, no state change)

**If all six pass**: return `{"account": account}` (proceed)

### Pipeline Stage 3: Defer Decision (if Prepare Returned None)
**Code**: base_task.py:332–344

If `prep is None`:

```python
account = await db.execute(
    select(Account).options(selectinload(Account.proxy)).where(Account.id == task.account_id)
).scalar_one_or_none()
defer_until = BaseTask.compute_defer_until(account) if account else None
if defer_until:
    task.status = TaskStatus.DEFERRED
    task.deferred_until = defer_until
    await db.commit()
    return {"deferred_until": defer_until.isoformat()}
# banned / sleeping / geo-critical: leave queued (blocked); do not run.
return {"blocked": True}
```

**`compute_defer_until(account)`** (base_task.py:107–115):
```python
def compute_defer_until(account) -> Optional[datetime]:
    if account.flood_until and account.flood_until > _now():
        return account.flood_until
    allowed, defer_until = working_hours.WorkingHoursGuard().check(account, _now())
    if not allowed:
        return defer_until
    return None
```

**Decision tree**:
1. If `flood_until` is set and in future → defer until `flood_until` (1-hour+ window set by FloodWait handler)
2. Else if outside working hours → defer until `next_open()` (computed by schedule_service or next work_start)
3. Else → `None` (account is banned/sleeping/geo-critical; leave QUEUED, do not defer or run)

**State change**:
- If defer: `task.status = DEFERRED`, `task.deferred_until = datetime`, commit
- If block: leave `task.status = QUEUED`, no commit, return `{"blocked": True}`

### Pipeline Stage 4: FIFO Lock & Claim
**Code**: base_task.py:353–354
```python
if not await BaseTask._claim_for_execution(db, task):
    return {"queued": True, "reason": "fifo_account_busy"}
```

**`_claim_for_execution(db, task)`** (base_task.py:131–166):

```python
async def _claim_for_execution(db, task) -> bool:
    account_id = task.account_id
    # Held until the transaction ends (commit/rollback below).
    await db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": account_id})

    if await BaseTask._other_executing(db, account_id, task.id):
        await db.rollback()  # release the lock; nothing was written
        return False

    head = (
        await db.execute(
            select(Task.id)
            .where(Task.account_id == account_id, Task.status == TaskStatus.QUEUED)
            .order_by(Task.priority.desc(), Task.created_at, Task.id)
            .limit(1)
        )
    ).scalar_one_or_none()
    if head is not None and head != task.id:
        await db.rollback()
        return False

    task.status = TaskStatus.EXECUTING
    task.started_at = _now()
    await db.commit()  # releases the advisory lock
    return True
```

**FIFO enforcement**:
1. **Advisory lock**: `pg_advisory_xact_lock(account_id)` — per-account, held until transaction end
2. **Check other EXECUTING**: if any other task for this account is EXECUTING, rollback + return `False`
3. **Check FIFO head**: query all QUEUED tasks for this account, sorted by `(priority DESC, created_at ASC, id ASC)`, take first
   - If head exists and is not this task → rollback + return `False` (not queue head)
   - If this task is head or no other QUEUED → proceed
4. **Claim**: `task.status = EXECUTING`, `task.started_at = _now()`, commit (releases lock)
5. Return `True` if claimed; `False` if account is busy or not queue head

**Invariant (FR-021)**: At most one task per account can be EXECUTING at any time; each account runs tasks strictly FIFO.

### Pipeline Stage 5: Read-Budget Gate (Warmup-Exempt Reads)
**Code**: base_task.py:356–367
```python
if read_action is not None and await _read_budget_exceeded(redis, account.id, read_action):
    until = _now() + timedelta(seconds=3600)
    task.status = TaskStatus.DEFERRED
    task.deferred_until = until
    task.error_code = "READ_BUDGET_EXCEEDED"
    await db.commit()
    await BaseTask.enqueue_next(account.id, db, redis)
    return {"rate_limited": True, "deferred_until": until.isoformat()}
```

**When called**: Only for tasks with `read_action` set (resolve_username, get_chat_info, get_chat_history).

**`_read_budget_exceeded(redis, account_id, read_action)`** (base_task.py:194–210):
- Reads the safety config cap for the action (e.g., `read:resolve_username:100_per_day`)
- Calls `rc.rate_limit_increment(redis, f"read:{read_action}:{account_id}")` to consume one unit
- Returns `True` if count after increment exceeds the cap

**On exceeded**: defer 1 hour (Telegram backoff), record no telemetry, hand queue to next task, return

### Pipeline Stage 6: Write-Budget Gate (Behavioral Actions)
**Code**: base_task.py:373–395
```python
if read_action is None:
    decision = await _consume_write_budget(redis, db, account, task.task_type)
    if decision is not None and not decision.allowed:
        until = _now() + timedelta(seconds=3600)
        task.status = TaskStatus.DEFERRED
        task.deferred_until = until
        task.error_code = f"BUDGET_{(decision.binding or 'cap').upper()}"
        await telemetry.record_for_account(
            db, account,
            event_type=telemetry.ACTION,
            action_type=task.task_type,
            target_kind=TARGET_KIND.get(task.task_type),
            cause=f"budget_{decision.binding}",
            outcome="deferred",
            warmup_params=_warmup_snapshot(account),
        )
        await db.commit()
        await BaseTask.enqueue_next(account.id, db, redis)
        return {...}
```

**`_consume_write_budget(redis, db, account, task_type)`** (base_task.py:261–301):
- Maps task_type → daily-budget action name (base_task.py:216–221):
  ```python
  WRITE_BUDGET_ACTION = {
      "send_message": "messages_per_day",
      "join_group": "joins_per_day",
      "invite_to_group": "invites_per_day",
      "react": "reactions_per_day",
  }
  ```
- Checks if action has positive cap for account's use_case; if zero or no cap, returns `None` (no gate applies)
- Calls `budget.check_and_consume(redis, clock, account_id, api_id, proxy_subnet, action, ...)` which enforces three aggregate bindings:
  - Per-account daily limit
  - Per-api_id daily aggregate
  - Per-/24-subnet aggregate
- Returns BudgetDecision with `allowed` (bool) and `binding` (which constraint triggered)

**On denied**: defer 1 hour, record ACTION telemetry with `outcome="deferred"` and `cause=budget_<binding>`, hand queue to next task

### Pipeline Stage 7: Human Pacing
**Code**: base_task.py:399
```python
await _humanize_before(task.task_type, task.payload)
```

**`_humanize_before(task_type, payload)`** (base_task.py:240–258):
- Gated by `get_settings().HUMANIZE_ACTIONS` (default True; tests set False to avoid sleeping real minutes)
- Instantiates `Humanizer(clock=get_clock())` (time-scale aware)
- Applies delays **through the Clock** so they compress under TIME_SCALE:
  - `send_message` → `h.typing_delay(text)` (reading + typing simulation, includes typo injection)
  - `react` → `h.reaction_delay()` (fixed timing)
  - `join_group` / `invite_to_group` → `h.inter_action_delay()` (60–300 virtual seconds)
- **Clock integration**: All sleep calls use `Clock.sleep()` which sleeps real `base_seconds / time_scale`

### Pipeline Stage 8: Execute Kurigram Call
**Code**: base_task.py:401–423 (success path)

```python
try:
    result = await StatelessManager().execute(
        account.id, action_builder(task.payload), db
    )
    if post_process is not None:
        await post_process(db, redis, account, task.payload, result)
    task.status = TaskStatus.COMPLETE
    task.result = result
    await telemetry.record_for_account(
        db, account,
        event_type=telemetry.ACTION,
        action_type=task.task_type,
        target_kind=TARGET_KIND.get(task.task_type),
        outcome="ok",
        warmup_params=_warmup_snapshot(account),
    )
    await db.commit()
    await _webhook(
        task.webhook_url,
        {"event": "task_complete", "task_id": task.external_id, "result": result},
        task.id,
    )
    return result or {}
```

**On success**:
1. `task.status = COMPLETE`
2. `task.result = result` (from kurigram)
3. Record ACTION telemetry with `outcome="ok"`
4. Commit
5. Send webhook `task_complete` event
6. Return result

---

## 4. Exception Paths in `run_task()`

### 4.1 FloodWait (Adaptive Escalation)
**Code**: base_task.py:425–468
```python
except tg.FloodWait as e:
    base_secs = tg.flood_seconds(e)
    prior = 0
    if redis is not None:
        from app.db import redis_client as rc
        count = await rc.rate_limit_increment(
            redis,
            f"flood:{account.id}",
            ttl=fw.ESCALATION_WINDOW_SECONDS,
            clock=get_clock(),
        )
        prior = max(0, count - 1)
    secs = fw.escalated_wait(base_secs, prior)
    until = _now() + timedelta(seconds=secs)
    account.status = AccountStatus.FLOOD
    account.flood_until = until
    task.status = TaskStatus.DEFERRED
    task.deferred_until = until
    task.error_code = "FLOOD_WAIT"
    await telemetry.record_for_account(
        db, account,
        event_type=telemetry.FLOOD,
        action_type=task.task_type,
        target_kind=TARGET_KIND.get(task.task_type),
        cause=type(e).__name__,
        outcome="flood",
        warmup_params=_warmup_snapshot(account),
    )
    await db.commit()
    await _webhook(..., {"event": "flood_wait", ...})
    return {"flood_until": until.isoformat()}
```

**Escalation logic** (floodwait.py:17–30):
```python
def escalated_wait(
    base_wait: float,
    prior_floods_in_window: int,
    *,
    factor: float = ESCALATION_FACTOR,
    cap: int = MAX_WAIT_SECONDS,
) -> int:
    n = max(0, prior_floods_in_window)
    return int(min(cap, base_wait * (factor ** n)))
```
- `ESCALATION_FACTOR = 2.0`
- `ESCALATION_WINDOW_SECONDS = 3600` (1 hour virtual)
- `MAX_WAIT_SECONDS = 86400` (24 h, Telegram documented max)
- Example: base_wait=30s, prior=1 → 30 * 2^1 = 60s; prior=2 → 30 * 2^2 = 120s

**State changes**:
- `account.status = FLOOD`
- `account.flood_until = until` (virtual wait duration from escalation)
- `task.status = DEFERRED`
- `task.deferred_until = until`
- Record FLOOD telemetry with `outcome="flood"`, `cause=FloodWait`
- Webhook `flood_wait` event

### 4.2 Ban (BAN_ERRORS)
**Code**: base_task.py:470–497
```python
except tg.BAN_ERRORS as e:
    account.status = AccountStatus.BANNED
    account.ban_reason = type(e).__name__
    account.flood_until = None
    account.banned_at = _now()  # survival window closes here (FR-143)
    task.status = TaskStatus.FAILED
    task.error_code = "BAN_DETECTED"
    await telemetry.record_for_account(
        db, account,
        event_type=telemetry.BANNED,
        action_type=task.task_type,
        target_kind=TARGET_KIND.get(task.task_type),
        cause=account.ban_reason,
        outcome="banned",
        warmup_params=_warmup_snapshot(account),
    )
    await db.commit()
    await _webhook(
        settings.N8N_SYSTEM_WEBHOOK_URL,
        {"event": "ban_alert", ...},
        task.id,
    )
    return {"banned": True, "reason": account.ban_reason}
```

**BAN_ERRORS tuple** (_tg_errors.py:14–22):
```python
BAN_ERRORS = tuple(
    cls
    for cls in (
        getattr(errors, "Unauthorized", None),
        getattr(errors, "UserDeactivated", None),
        getattr(errors, "UserDeactivatedBan", None),
    )
    if cls is not None
)
```

**State changes**:
- `account.status = BANNED` (terminal)
- `account.ban_reason = type(e).__name__` (Unauthorized | UserDeactivated | UserDeactivatedBan)
- `account.flood_until = None` (clear any flood window)
- `account.banned_at = _now()` (survival window end for research)
- `task.status = FAILED`
- Record BANNED telemetry with `outcome="banned"`, `cause=ban_reason`
- Webhook `ban_alert` event

### 4.3 PeerIdInvalid (Stale Access Hash)
**Code**: base_task.py:499–509
```python
except _peer_id_invalid_types() as e:
    await _handle_peer_id_invalid(db, redis, task, account.id)
    task.status = TaskStatus.FAILED
    task.error_code = "PEER_ID_INVALID"
    await db.commit()
    await _webhook(
        task.webhook_url,
        {"event": "task_failed", "task_id": task.external_id, "error_code": "PEER_ID_INVALID"},
        task.id,
    )
    return {"error": "peer_id_invalid"}
```

**`_handle_peer_id_invalid(db, redis, task, account_id)`** (base_task.py:531–555):
```python
async def _handle_peer_id_invalid(db, redis, task, account_id: int) -> None:
    from app.db.models import PeerAccessHash
    payload = task.payload or {}
    peer_id = payload.get("peer_id")
    if peer_id is not None:
        row = (
            await db.execute(
                select(PeerAccessHash).where(
                    PeerAccessHash.account_id == account_id,
                    PeerAccessHash.peer_id == peer_id,
                )
            )
        ).scalar_one_or_none()
        if row is not None:
            await db.delete(row)
            await db.flush()
    username = payload.get("recipient_username") or payload.get("username")
    if username and redis is not None:
        try:
            await redis.enqueue_job("resolve_username", task_id=task.id)
        except Exception:
            logger.warning("reresolve_enqueue_failed task=%s", task.id)
```

**Behavior**:
1. Delete stale per-account access hash (Principle IV, per-account hash isolation)
2. Re-enqueue a `resolve_username` task if username is available in payload
3. Mark original task as FAILED, no telemetry event (not a behavioral failure)

### 4.4 Generic Exception
**Code**: base_task.py:511–520
```python
except Exception as e:
    task.status = TaskStatus.FAILED
    task.error_code = type(e).__name__
    await db.commit()
    await _webhook(
        task.webhook_url,
        {"event": "task_failed", "task_id": task.external_id, "error_code": task.error_code},
        task.id,
    )
    return {"error": str(e)}
```

**Catch-all path**:
- `task.status = FAILED`
- `task.error_code = exception class name`
- Webhook `task_failed` event
- No telemetry event

### 4.5 Finally: Enqueue Next (All Paths)
**Code**: base_task.py:522–523
```python
finally:
    await BaseTask.enqueue_next(account.id, db, redis)
```

**`enqueue_next(account_id, db, redis)`** (base_task.py:169–185):
```python
@staticmethod
async def enqueue_next(account_id: int, db, redis) -> None:
    if redis is None:
        return
    if await BaseTask._other_executing(db, account_id, task_id=-1):
        return
    next_task = (
        await db.execute(
            select(Task)
            .where(Task.account_id == account_id, Task.status == TaskStatus.QUEUED)
            .order_by(Task.priority.desc(), Task.created_at, Task.id)
            .limit(1)
        )
    ).scalar_one_or_none()
    if next_task:
        await redis.enqueue_job(next_task.task_type, task_id=next_task.id)
```

**Always runs** (unless redis is None):
1. Check if any other task for this account is still EXECUTING
2. If account is still busy, return (do nothing)
3. Else query the next QUEUED task in FIFO order (priority DESC, created_at ASC, id ASC)
4. If found, enqueue it to the worker pool (`redis.enqueue_job(next_task.task_type, task_id=next_task.id)`)

---

## 5. Per-Account FIFO Mechanism

### Advisory Lock Strategy

**Lock key**: Account ID (integer)

**Lock type**: `pg_advisory_xact_lock(account_id)` — transaction-level exclusive lock

**Scope**: Held from claim attempt until transaction commit/rollback (base_task.py:145, 165)

**Isolation guarantee**:
```python
await db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": account_id})
```

The lock is **acquired atomically within the transaction**, so the subsequent checks (other executing, queue head) and the status write are all under the same exclusive lock for that account.

### Queue Head Selection

```python
head = (
    await db.execute(
        select(Task.id)
        .where(Task.account_id == account_id, Task.status == TaskStatus.QUEUED)
        .order_by(Task.priority.desc(), Task.created_at, Task.id)
        .limit(1)
    )
).scalar_one_or_none()
```

**Sort order**:
1. `Task.priority DESC` — higher priority first
2. `Task.created_at ASC` — older tasks first (FIFO within same priority)
3. `Task.id ASC` — lowest ID first (deterministic tiebreaker)

**Selection**: Take the first (head) of this order.

### Invariant Enforcement

**Invariant (FR-021)**: At most one task per account is EXECUTING at any time.

**Enforcement**:
1. On claim attempt: check if any other task for this account is already EXECUTING
2. If yes: rollback (release lock), return False (not claimed)
3. If no and this task is queue head: transition to EXECUTING + commit
4. If no but this task is not queue head: rollback (release lock), return False

**Under concurrent workers**: Only one worker can hold `pg_advisory_xact_lock(account_id)` at a time, so the check-and-write is atomic. Multiple workers dispatching concurrently never both see an empty EXECUTING set; exactly one prevails.

---

## 6. Defer Semantics

### When a Gate Blocks

If `prepare()` returns `None` (banned, sleeping, geo-critical, flooded, off-hours):

1. **Defer calculation** (base_task.py:337):
   ```python
   defer_until = BaseTask.compute_defer_until(account) if account else None
   ```
   - If `account.flood_until > now()` → defer until `flood_until`
   - Else if outside working hours → defer until `next_open()` (from schedule or work_start)
   - Else → `None` (account is permanently blocked: banned/sleeping; leave QUEUED)

2. **If defer_until is set**:
   - `task.status = DEFERRED`
   - `task.deferred_until = defer_until`
   - Commit (removes from active queue)
   - Return `{"deferred_until": defer_until.isoformat()}`

3. **If defer_until is None**:
   - Leave `task.status = QUEUED`
   - Do not commit
   - Return `{"blocked": True}`
   - Task remains in queue but will never run (account is permanently blocked)

### Recovery of Deferred Tasks

**Recovery worker** (recovery.py) polls and re-enqueues:

```python
deferred_tasks = await db.execute(
    select(Task)
    .where(Task.status == TaskStatus.DEFERRED, Task.deferred_until <= _now())
    .order_by(Task.priority.desc(), Task.created_at)
    .limit(limit)
    .with_for_update(skip_locked=True)
).scalars().all()
```

Tasks with `status == DEFERRED` and `deferred_until <= now()` are re-enqueued to the worker pool.

### Defer Triggers in the Pipeline

| Trigger | Gate | Error Code | Defer Duration | Telemetry |
|---------|------|-----------|----------|-----------|
| Prepare returns None (flood/working_hours) | prepare() | — | `compute_defer_until()` output | None |
| Read budget exceeded | read-budget gate | READ_BUDGET_EXCEEDED | 1 hour (3600 s) | None |
| Write budget exceeded | write-budget gate | BUDGET_<binding> | 1 hour (3600 s) | ACTION (outcome=deferred, cause=budget_<binding>) |
| FloodWait during execute | exception handler | FLOOD_WAIT | escalated wait (1h base, up to 24h with escalation) | FLOOD (outcome=flood, cause=FloodWait) |

---

## 7. Clock: Time-Scale Abstraction

**Location**: `app/core/clock.py`

### Clock Class

```python
class Clock:
    """Virtual-time source advancing at ``time_scale`` × real time.
    
    ``now() = t0_virtual + (real_now - t0_real) * time_scale``.
    """
    
    def __init__(
        self,
        time_scale: float = 1.0,
        *,
        t0_virtual: datetime | None = None,
    ) -> None:
        if time_scale <= 0:
            raise ValueError("time_scale must be > 0")
        self.time_scale = float(time_scale)
        self._t0_virtual = (t0_virtual or datetime.now(timezone.utc)).astimezone(timezone.utc)
        self._t0_real_monotonic = time.monotonic()
```

### Method Signatures

#### `now() -> datetime`
**Code** (clock.py:58–61):
```python
def now(self) -> datetime:
    """Current virtual time (tz-aware UTC)."""
    real_elapsed = time.monotonic() - self._t0_real_monotonic
    return self._t0_virtual + timedelta(seconds=real_elapsed * self.time_scale)
```

**Formula**: `now = t0_virtual + (monotonic() - t0_real_monotonic) * time_scale`

**Return type**: `datetime` (timezone-aware UTC)

**Invariant**: At `time_scale == 1.0`, `now()` equals wall-clock time (within monotonic drift).

#### `scaled_ttl(base_seconds: int) -> int`
**Code** (clock.py:63–69):
```python
def scaled_ttl(self, base_seconds: int) -> int:
    """Compress a virtual TTL into real seconds, floored at 1 s."""
    return max(1, round(base_seconds / self.time_scale))
```

**Use case**: Redis TTL values compress under acceleration (24 h virtual = 1800 s real at scale 48×).

**Example**: `scaled_ttl(86400, time_scale=48) = max(1, round(86400 / 48)) = 1800`

#### `scaled_sleep_seconds(base_seconds: float) -> float`
**Code** (clock.py:71–73):
```python
def scaled_sleep_seconds(self, base_seconds: float) -> float:
    """Real seconds to sleep so a *virtual* ``base_seconds`` elapses."""
    return base_seconds / self.time_scale
```

#### `async sleep(base_seconds: float) -> None`
**Code** (clock.py:75–77):
```python
async def sleep(self, base_seconds: float) -> None:
    """Async-sleep for the real duration matching a virtual ``base_seconds``."""
    await asyncio.sleep(self.scaled_sleep_seconds(base_seconds))
```

**Used by**: Humanizer inter-action delays, humanizer typing delays; all sleep operations in the stack.

### Singleton Access

**`get_clock() -> Clock`** (clock.py:83–92):
```python
_clock: Clock | None = None

def get_clock() -> Clock:
    """Process-wide Clock, built once from ``TIME_SCALE``."""
    global _clock
    if _clock is None:
        _clock = Clock.from_env()
    return _clock

def set_clock(clock: Clock) -> None:
    """Override the process-wide Clock (used by the accelerated test harness)."""
    global _clock
    _clock = clock
```

**`Clock.from_env() -> Clock`** (clock.py:48–56):
```python
@classmethod
def from_env(cls) -> "Clock":
    """Build from the ``TIME_SCALE`` env var (default 1.0 — production)."""
    raw = os.environ.get("TIME_SCALE", "1.0")
    try:
        scale = float(raw)
    except (TypeError, ValueError):
        scale = 1.0
    return cls(time_scale=scale)
```

**Production**: `TIME_SCALE` not set or `1.0` → `now()` is wall clock, no acceleration.

**Tests**: Set `TIME_SCALE=48` in environment or call `set_clock(Clock(time_scale=48))` to compress a virtual 24 h into 30 real minutes.

---

## 8. Telemetry Event Firing Points

**Reference**: `app/services/telemetry.py`, `app/workers/base_task.py`

### Event Types & Firing Locations

| Event Type | Fired When | Code Location | Telemetry Fields |
|------------|-----------|----------------|------------------|
| **ACTION** | Task completes successfully (status=COMPLETE) | base_task.py:409–416 | action_type=task.task_type, target_kind, outcome="ok", warmup_params |
| **ACTION** | Write-budget exceeded (deferred) | base_task.py:380–388 | action_type=task.task_type, target_kind, cause=budget_<binding>, outcome="deferred", warmup_params |
| **FLOOD** | FloodWait exception caught | base_task.py:448–456 | action_type=task.task_type, target_kind, cause=FloodWait, outcome="flood", warmup_params |
| **BANNED** | BAN_ERRORS exception caught | base_task.py:477–485 | action_type=task.task_type, target_kind, cause=ban_reason (class name), outcome="banned", warmup_params |

**NOT fired (design decision)**:
- Prepare gate blocks (banned/sleeping/geo/asn/flood/off-hours)
- Read-budget exceeded (warmup-exempt reads, per docs)
- PeerIdInvalid (not a behavioral failure; just cleanup + retry resolve)
- Generic exceptions (non-Telegram failures)

### Account State Capture

**`_warmup_snapshot(account) -> dict`** (base_task.py:235–237):
```python
def _warmup_snapshot(account) -> dict:
    """The safety params in force for this account, captured with each event (FR-143)."""
    return {"use_case": account.use_case, "warmup_tier": account.warmup_tier}
```

**Attached to every telemetry event** as `warmup_params` field (models.py line 258).

### Research Denormalization

**Account fields for survival analysis** (models.py lines 58–66):
```python
cohort: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
first_seen_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
banned_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
```

**Survival window**: `banned_at - first_seen_at` (recorded per cohort to compare ban risk across experimental parameters).

**`banned_at` is set** in FloodWait path (base_task.py:474):
```python
account.banned_at = _now()  # survival window closes here (FR-143)
```

---

## 9. State Transition Enforcement Points

### Automatic State Changes

| State Change | Enforcer | Condition |
|--------------|----------|-----------|
| any → SLEEPING | prepare() geo gate (base_task.py:67–68) | phone_country != proxy_country (RiskLevel.CRITICAL) |
| any → SLEEPING | prepare() ASN gate (base_task.py:85–86) | account_facing=True AND is_datacenter_asn(proxy.asn) |
| any → FLOOD | FloodWait handler (base_task.py:443) | FloodWait exception during execute |
| FLOOD → ? | Implicit (account.flood_until expires) | prepare() flood gate (base_task.py:98–99) no longer blocks |
| any → BANNED | BAN_ERRORS handler (base_task.py:471) | BAN_ERRORS exception during execute |
| any → ? | (manual or external) | No state-machine enforcement; no explicit recovery path |

### No Explicit State Transitions Table

The codebase has **no declarative transition table** (no matrix or validator). State changes are **side effects** of gate enforcement and error handling, scattered across `run_task()` and exception handlers. A Quint spec would benefit from making this explicit.

---

## 10. Summary of Invariants

1. **SC-003** (Clock): At `time_scale == 1.0`, all time operations (now, ttl, sleep) are exact no-ops vs. wall clock.
2. **FR-021** (FIFO): At most one task per account is EXECUTING at any time; strict FIFO within priority.
3. **R2** (Clock enforcement): All ban-safety cycle timing (flood windows, working hours, humanizer delays) flows through Clock.
4. **FR-143** (Telemetry): Record only behavioral SHAPE (lifecycle, cause, outcome, safety params), never PII or message content.
5. **FR-310** (ASN gating): Account-facing actions on datacenter ASNs are rejected and account put to sleep.
6. **FR-114** (Access hash isolation): Per-account access hashes (PeerAccessHash) isolate Telegram peer metadata by account.
7. **Principle IV**: Per-account isolation; sessions are single-use and session state is never shared.

---

**End of lifecycle analysis**
