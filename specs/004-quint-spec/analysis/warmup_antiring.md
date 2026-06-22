# Warmup, Anti-Ring, FloodWait & Schedule Analysis
**For Quint Formal Specification (004)**

Source files analyzed:
- `app/core/safety_defaults.py`
- `app/services/warmup.py`
- `app/services/schedule_service.py`
- `app/core/humanizer_config.py`
- `app/core/humanizer.py`
- `app/core/floodwait.py`
- `app/workers/_tg_errors.py`
- `app/workers/base_task.py` (FloodWait handler)

---

## 1. TIER_ORDER and WARMUP_SCHEDULES

### TIER_ORDER (exact, from `safety_defaults.py:13`)
```python
TIER_ORDER = ["fresh", "basic", "intermediate", "ready"]
```

### WARMUP_SCHEDULES (exact dict from `safety_defaults.py:15-52`)
```python
WARMUP_SCHEDULES = {
    "reactions": {
        "total_days": 7,
        "tiers": {
            "fresh":        {"days": 1, "actions": ["profile_setup", "subscribe_channels", "read"]},
            "basic":        {"days": 2, "actions": ["react", "read", "subscribe_channels"]},
            "intermediate": {"days": 2, "actions": ["react", "forward", "read"]},
            "ready":        {"days": 2, "actions": ["react", "send_message"]},
        },
    },
    "join_groups": {
        "total_days": 14,
        "tiers": {
            "fresh":        {"days": 2, "actions": ["profile_setup", "read"]},
            "basic":        {"days": 4, "actions": ["react", "read", "subscribe_channels"]},
            "intermediate": {"days": 4, "actions": ["join_group", "react", "read"]},
            "ready":        {"days": 4, "actions": ["join_group", "send_message"]},
        },
    },
    "cold_dm": {
        "total_days": 30,
        "tiers": {
            "fresh":        {"days": 5, "actions": ["profile_setup", "read", "subscribe_channels"]},
            "basic":        {"days": 8, "actions": ["react", "read", "cross_message_reply"]},
            "intermediate": {"days": 10, "actions": ["cross_message_reply", "react", "read"]},
            "ready":        {"days": 7, "actions": ["send_message", "react"]},
        },
    },
    "inviting": {
        "total_days": 45,
        "tiers": {
            "fresh":        {"days": 7, "actions": ["profile_setup", "read", "subscribe_channels"]},
            "basic":        {"days": 12, "actions": ["react", "cross_message_reply", "read"]},
            "intermediate": {"days": 14, "actions": ["join_group", "react", "cross_message_reply"]},
            "ready":        {"days": 12, "actions": ["invite_to_group", "send_message"]},
        },
    },
}
```

**Summary:** Four use-cases × four tiers. Total cumulative days per use-case: reactions=7, join_groups=14, cold_dm=30, inviting=45. Each tier defines a `days` duration and a list of allowed actions.

---

## 2. Tier Advancement Logic

### Function: `advance_tier_if_due()` (from `warmup.py:36-99`)

**Promotion rule (exact, from `warmup.py:52-55`):**
```python
# Advance only after the account has spent the full cumulative day budget
# for the current tier (per-tier `days` summed fresh..current) — FR-110.
if account.warmup_day < _cumulative_days(use_case, current_tier):
    return None

new_tier = TIER_ORDER[current_idx + 1]
```

**Cumulative-day calculation (exact, from `warmup.py:17-28`):**
```python
def _cumulative_days(use_case: str, through_tier: str) -> int:
    """Warmup-days required to COMPLETE `through_tier` (sum of every tier's `days`
    from fresh up to and including it)."""
    tiers = _tiers(use_case)
    total = 0
    for t in TIER_ORDER:
        cfg = tiers.get(t)
        if cfg:
            total += cfg["days"]
        if t == through_tier:
            break
    return total
```

**Example:** To complete `basic` in `cold_dm`, cumulative_days = 5 (fresh) + 8 (basic) = 13 days.

### On Promotion

When `account.warmup_day >= _cumulative_days(use_case, current_tier)`:
- Account advances to the next tier in `TIER_ORDER`.
- If advancing to `ready`, account status flips to `ACTIVE` (from `WARMUP`).
- Fires a telemetry event of type `WARMUP_TIER` with `cause=f"{old_tier}->{new_tier}"`.
- Sends a webhook event: `{"event": "warmup_transition"}` or `{"event": "warmup_complete"}` if ready is reached.

---

## 3. Anti-Ring: Cross-Pair Selection & Cycle Detection

### `select_cross_pair()` cooldown filter (from `warmup.py:101-134`)

**Cooldown enforcement (exact, from `warmup.py:108-116`):**
```python
# Enforce the 48h per-pair cooldown (FR-311) by the Clock-written cooldown_until
# (virtual time), NOT a wall-clock created_at window — so the cooldown actually
# compresses under TIME_SCALE in the accelerated harness. A pair is "on cooldown"
# while its cooldown_until is still in the (virtual) future.
now = get_clock().now()
stmt = select(WarmupCrossPair).where(
    WarmupCrossPair.source_account_id == source_account_id,
    WarmupCrossPair.cooldown_until > now,
)
result = await db.execute(stmt)
pairs = result.scalars().all()
```

**Default pair cooldown:** 48 hours (2 days) in virtual time (see `schedule_cross_message()` below).

### `_would_form_ring()` BFS cycle detection (exact, from `warmup.py:136-160`)

```python
async def _would_form_ring(self, source: int, target: int, db) -> bool:
    from sqlalchemy import select
    from app.db.models import WarmupCrossPair
    from collections import deque

    visited: set[int] = set()
    queue: deque[int] = deque([target])

    while queue:
        current = queue.popleft()
        if current == source:
            return True
        if current in visited:
            continue
        visited.add(current)

        stmt = select(WarmupCrossPair.target_account_id).where(
            WarmupCrossPair.source_account_id == current
        )
        result = await db.execute(stmt)
        for (neighbor,) in result.all():
            if neighbor not in visited:
                queue.append(neighbor)

    return False
```

**Algorithm:** BFS from `target` following outbound edges in the directed `WarmupCrossPair` graph. Returns True if any path from `target` leads back to `source`, indicating a cycle.

### Cooldown stamping (from `warmup.py:203-218`)

```python
async def schedule_cross_message(self, source_id: int, target_id: int, db) -> None:
    from app.db.models import WarmupCrossPair
    from app.core.clock import get_clock

    # 48h pair cooldown stamped in virtual time (FR-311) so it compresses under
    # TIME_SCALE and is honoured by select_cross_pair's cooldown_until filter.
    cooldown = get_clock().now() + timedelta(days=2)

    pair = WarmupCrossPair(
        source_account_id=source_id,
        target_account_id=target_id,
        action_type="cross_message_reply",
        cooldown_until=cooldown,
    )
    db.add(pair)
    await db.commit()
```

**Cooldown_until is set to `now + 2 days` in virtual time.**

---

## 4. FloodWait Handling: Fallback, Escalation, and Bounds

### Fallback value (from `_tg_errors.py:40-43`)

```python
# Conservative fallback when a FloodWait carries no parseable duration (feature 003,
# FR-351 / C-1): raised from 60s to 300s — re-flooding after too short a wait escalates
# the ban, so erring long is safer.
FLOODWAIT_FALLBACK_SECONDS = 300
```

**Fallback: 300 seconds (5 minutes)** when the exception carries no parseable `value` or `x` attribute.

### Escalation window and factor (from `floodwait.py:10-14`)

```python
# A second+ FloodWait for the same account inside this many virtual seconds escalates.
ESCALATION_WINDOW_SECONDS = 3600
ESCALATION_FACTOR = 2.0
# Telegram's documented maximum FloodWait (24 h); never wait longer than this.
MAX_WAIT_SECONDS = 86400
```

- **Escalation window:** 3600 virtual seconds (1 virtual hour)
- **Escalation factor:** 2.0 (doubles the wait per prior FloodWait in the window)
- **Absolute cap:** 86400 virtual seconds (24 hours)

### Escalation formula (exact, from `floodwait.py:17-30`)

```python
def escalated_wait(
    base_wait: float,
    prior_floods_in_window: int,
    *,
    factor: float = ESCALATION_FACTOR,
    cap: int = MAX_WAIT_SECONDS,
) -> int:
    """Effective wait given how many FloodWaits already occurred in the window.

    ``prior_floods_in_window == 0`` -> base; ``1`` -> base×factor; ``2`` -> base×factor²,
    clamped to ``cap``.
    """
    n = max(0, prior_floods_in_window)
    return int(min(cap, base_wait * (factor ** n)))
```

**Formula:** `effective_wait = min(cap, base_wait * (2.0 ** prior_floods_in_window))`

Example: If `base_wait = 300s` and `prior_floods_in_window = 2`, then `effective_wait = min(86400, 300 * 4) = 1200s`.

### Worker-side escalation application (from `base_task.py:425-468`)

```python
except tg.FloodWait as e:
    base_secs = tg.flood_seconds(e)
    # Adaptive escalation (FR-351): repeated FloodWaits for this account inside
    # the escalation window multiply the wait. The window counter uses the
    # Clock-scaled TTL so it expires correctly under acceleration too.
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
```

**Workflow:**
1. Extract base seconds from FloodWait exception (or use fallback 300s).
2. Increment a Redis counter keyed by `flood:{account.id}` with TTL = `ESCALATION_WINDOW_SECONDS` (3600s virtual).
3. Calculate `prior = max(0, count - 1)` (the number of prior FloodWaits in the window).
4. Apply escalation: `secs = escalated_wait(base_secs, prior)`.
5. Set `account.status = FLOOD` and `account.flood_until = now + secs` (both in virtual time via Clock).
6. Defer the task until `flood_until`.

---

## 5. Weekly Schedule: Working Hours, Rest Days, and DM Override

### `should_be_active()` signature and core logic (from `schedule_service.py:168-179`)

```python
def should_be_active(self, account, now: datetime | None = None) -> bool:
    now = now or self.clock.now()
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    sched = self._get(account)
    if sched.dm_override_until is not None and now < sched.dm_override_until:
        return True
    local = self._local(account, now)
    if local.weekday() in sched.rest_days:
        return False
    cur = local.hour * 60 + local.minute
    return sched.start_minutes <= cur < sched.end_minutes
```

**Logic (in order):**
1. If DM override is active (`dm_override_until > now`), return `True` (account is active).
2. Convert `now` to account's local time (adding proxy timezone offset).
3. If today (in local time) is a rest day, return `False`.
4. Check if current local time (minutes-of-day) falls within the working window (`start_minutes <= cur < end_minutes`).

### DM Override duration (from `humanizer_config.py:59`)

```python
dm_override_window_s: int = 20 * 60
```

**DM override window:** 1200 virtual seconds (20 minutes). Set via `open_dm_override()` method: `dm_override_until = now + timedelta(seconds=1200)`.

### Rest-day generation (from `schedule_service.py:88-114`)

```python
def _generate(self, rng, account, now: datetime) -> WeeklySchedule:
    """Build a schedule using ``rng``..."""
    cfg = self.cfg
    ws, we = _account_window(account)

    if _is_disabled(ws, we):
        return WeeklySchedule(
            start_hour=0, start_minute=0, end_hour=24, end_minute=0,
            rest_days=set(), generated_at=now, week_index=self._week_index(now),
        )

    start_hour = ws if ws is not None else rng.randint(cfg.work_start_min_h, cfg.work_start_max_h)
    end_hour = we if we is not None else rng.randint(cfg.work_end_min_h, cfg.work_end_max_h)
    start_minute = 0 if ws is not None else rng.choice(cfg.minute_granularity)
    end_minute = 0 if we is not None else rng.choice(cfg.minute_granularity)

    rest_days = {rng.randint(0, 6)}
    if rng.random() < cfg.second_rest_day_prob:
        candidates = [d for d in range(7) if d not in rest_days]
        rest_days.add(rng.choice(candidates))

    return WeeklySchedule(
        start_hour=start_hour, start_minute=start_minute,
        end_hour=end_hour, end_minute=end_minute,
        rest_days=rest_days, generated_at=now, week_index=self._week_index(now),
    )
```

**Rest-day selection:**
- **1 mandatory rest day:** `rest_days = {rng.randint(0, 6)}` (one random day 0-6, Monday-Sunday).
- **~30% second rest day:** If `rng.random() < 0.30`, add a second random day to `rest_days`.

### Deterministic schedule generation (from `schedule_service.py:122-133`)

```python
def deterministic_schedule(self, account, now: datetime | None = None) -> WeeklySchedule:
    """Stateless, reproducible schedule seeded by (account.id, virtual week).

    Any worker, any process, any restart derives the identical schedule for an
    account within a given week — no DB needed.
    """
    now = now or self.clock.now()
    week = self._week_index(now)
    seed = (int(getattr(account, "id", 0)) * 1_000_003 + week) & 0x7FFFFFFF
    sched = self._generate(random.Random(seed), account, now)
    self._store(account, sched)
    return sched
```

**Seed formula:** `seed = (account.id * 1_000_003 + week_index) & 0x7FFFFFFF`

This ensures **deterministic derivation** of the same schedule for an account within a given virtual week, regardless of which worker process queries it (no DB persistence needed).

### Working window defaults (from `humanizer_config.py:47-59`)

```python
class ScheduleConfig(BaseModel):
    """Weekly schedule bounds (data-model.md §3, FR-320)."""

    work_start_min_h: int = 9
    work_start_max_h: int = 10
    work_end_min_h: int = 19
    work_end_max_h: int = 21
    minute_granularity: list[int] = Field(default_factory=lambda: [0, 15, 30, 45])
    mandatory_rest_days: int = 1
    second_rest_day_prob: float = 0.30
    regenerate_every_days: int = 7
    schedule_cache_ttl_s: int = 300
    dm_override_window_s: int = 20 * 60
```

- **Default working hours:** 09:00–21:00 (randomly selected within [09-10] start, [19-21] end).
- **Minute granularity:** [0, 15, 30, 45] (start/end times are on quarter-hours).

### Weekly regeneration (from `schedule_service.py:144-159`)

```python
def _get(self, account) -> WeeklySchedule:
    """Cached schedule for the current virtual week, regenerating on a new week or
    when absent. Deterministic for id-bearing accounts; random for id-less mocks."""
    now = self.clock.now()
    week = self._week_index(now)
    key = getattr(account, "id", None)
    sched = self._schedules.get(key) if key is not None else None
    if sched is not None and sched.week_index == week:
        self._schedules.move_to_end(key)
        return sched
    if key is not None:
        preserved = sched.dm_override_until if sched is not None else None
        sched = self.deterministic_schedule(account, now)
        sched.dm_override_until = preserved
        return sched
    return self.generate_weekly(account)
```

**Weekly boundary:** Schedules regenerate when `week_index` changes (once per calendar week, Monday-aligned). The DM override window is **preserved** across regenerations.

### Cache bounds (from `schedule_service.py:74`)

```python
MAX_CACHE = 500  # bounded LRU of per-account schedules (FR-352)
```

**LRU cache:** Up to 500 accounts per process. Prevents unbounded memory growth in long-running workers.

---

## 6. Humanizer Primitives & Virtual-Second Ranges

All time ranges are **virtual seconds** and get compressed by the `Clock` under `TIME_SCALE` at sleep time.

### Methods and ranges (from `humanizer.py` and `humanizer_config.py`)

| Primitive | Method | Virtual-Second Range | Config Default |
|-----------|--------|----------------------|-----------------|
| **Reading** | `reading_delay(word_count)` | 1.5 – 8.0s | `reading_min_s=1.5, reading_max_s=8.0` |
| **Typing** | `typing_delay(text)` | 2.0 – 10.0s | `typing_min_s=2.0, typing_max_s=10.0` |
| **Scroll** | `scroll_delay(message_count)` | 0.4s per msg + 0–4.0s pause | `scroll_per_message_s=0.4, scroll_pause_chance=0.15` |
| **Burst** | `burst_delay(action_counter)` | 300 – 900s every 12 actions | `burst_every_n=12, burst_min_s=300, burst_max_s=900` |
| **Reaction** | `reaction_delay()` | 1.0 – 5.0s | `reaction_min_s=1.0, reaction_max_s=5.0` |
| **Inter-action** | `inter_action_delay()` | floor 60s, base 300s ±40% | `inter_action_base_s=300, inter_action_jitter=0.40, inter_action_floor_s=60` |
| **Random pause** | `random_pause()` | Weighted bands: micro (0.5–1.5s), short (1.5–4s), medium (4–10s), long (10–30s) | `random_pause_micro=(0.50, 0.5, 1.5)`, etc. |
| **Poisson** | `poisson_delay(mean, lo, hi)` | User-specified bounds, exponential mean | – |

### Typo injection (from `humanizer.py:51-76`)

- **Typo rate:** 2% (`typo_rate=0.02`, configurable 0–5%).
- **Typo sequence:** mistype → notice → backspace → correct (4 keystrokes per typo).
- **Inter-key intervals:** Random uniform per-keystroke delays (0.5–1.8× base, 0.8–2.0× for backspace).

---

## Notes for Quint Spec

1. **Virtual time throughout:** All delays, cooldowns, and windows flow through `Clock.now()` so `TIME_SCALE` compresses them uniformly.
2. **Deterministic schedule derivation:** No DB required; `seed = (account.id * 1_000_003 + week) & 0x7FFFFFFF` ensures reproducibility.
3. **Bounded caches:** Schedule LRU (500 entries), warmup action dedup (Redis TTL), escalation window (Redis TTL = 3600s).
4. **Atomic promotion:** Tier advancement fires only once per cumulative-day boundary; the state machine is strict (from `run_warmup_tick()` in `warmup.py:233-286`).
5. **BFS ring detection:** Cycle check is async and queries the persistent `WarmupCrossPair` graph; no candidate is returned if it would close a cycle.
6. **Dual-trigger FloodWait escalation:** Both the base seconds (from exception) and the escalation factor (2.0 per prior in window) apply; fallback 300s is conservative (was 60s pre-003).

---

**End of analysis. All code excerpts are exact copies from source.**
