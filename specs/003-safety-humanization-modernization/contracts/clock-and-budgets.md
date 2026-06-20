# Contract: Clock & Budgets (internal)

**Feature**: `003-safety-humanization-modernization`

Internal Python contracts (not HTTP). These define the call surfaces every safety
module must use so the time-scale and budget invariants hold uniformly.

## Clock (`app/core/clock.py`) — FR-300/301/302

```python
class Clock:
    time_scale: float           # 1.0 prod; 48.0 canonical accelerated test
    def now(self) -> datetime:  # tz-aware UTC virtual time
    def scaled_ttl(self, base_seconds: int) -> int:   # max(1, round(base/scale))
    def scaled_sleep_seconds(self, base_seconds: float) -> float:  # base/scale
    async def sleep(self, base_seconds: float) -> None:            # await asyncio.sleep(scaled)
```

**Invariants**
- At `time_scale == 1.0`: `now() == datetime.now(utc)`, `scaled_ttl(b) == b`, `sleep(b)` sleeps `b` s. (SC-003)
- A single process-wide `Clock` is injected (DI / app state / ARQ ctx); workers, watchers, gateway share it.
- **Forbidden in safety modules**: direct `datetime.now()`, `time.time()`, `setex(base, …)` with an unscaled TTL, `asyncio.sleep(base)`. CI greps for these.

**Wiring points** (must read `Clock.now()`): `working_hours`, `schedule_service`, `warmup` (anti-ring cooldown + day boundaries), `base_task` (`flood_until`, `deferred_until`, FloodWait escalation window), `redis_client` (TTLs via `scaled_ttl`), `humanizer` (sleeps via `Clock.sleep`).

## Budget API (`app/services/budget.py`) — FR-340/341/342

```python
async def check_and_consume(
    redis, clock, *,
    account_id: int, api_id: int, proxy_subnet: str,
    action: str, use_case: str, cap_profile: str, is_premium: bool,
) -> BudgetDecision   # {allowed: bool, reason: str|None, retry_after: datetime|None}
```

**Semantics**
1. Resolve per-account cap = `profile[use_case][action]` (`conservative`/`mature`), then `×2` if `is_premium`, clamped to the action's KB premium ceiling.
2. Resolve aggregate remaining for `api_id` and `proxy_subnet` (sensitive actions only: messages/invites/joins).
3. `allowed` iff **all** of per-account and applicable aggregates have headroom (**stricter wins**).
4. On allow, atomically consume one unit from per-account and each applicable aggregate counter; all counters use `clock.scaled_ttl(86400)` (reset at virtual midnight-equivalent rolling window).
5. On deny, return `retry_after` = next counter expiry.

**Atomicity** (FR-350): each counter consume is one Lua `INCR`+conditional-`EXPIRE`; multi-counter consume must not partially apply (compensate or single multi-key Lua).

## Redis counter (`app/db/redis_client.py`) — FR-350/301

```python
async def rate_limit_increment(redis, key, ttl_base=86400, clock=None) -> int:
    # Lua: local c = redis.call('INCR', k); if c == 1 then redis.call('EXPIRE', k, ttl) end; return c
    # ttl = clock.scaled_ttl(ttl_base) if clock else ttl_base
```

**Invariant**: a counter can never exist without a TTL — verified by SC-004 (crash-injection test).
