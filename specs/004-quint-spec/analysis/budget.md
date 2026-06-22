# Budget & Rate-Limit System Analysis

**File:** `/fleet_manager/app/services/budget.py`  
**Scope:** Per-account, per-api_id, per-/24-subnet daily budgets with profile caps, premium multipliers, and atomic Redis increment.

---

## 1. Public API: `check_and_consume` Signature & Return Contract

**Full signature (from `app/services/budget.py:78–92`):**

```python
async def check_and_consume(
    redis,
    clock,
    *,
    account_id: int,
    api_id: int,
    proxy_subnet: str,
    action: str,
    use_case: str,
    cap_profile: str = "conservative",
    is_premium: bool = False,
    api_id_member_count: int = 1,
    subnet_member_count: int = 1,
    ttl_base: int = 86400,
) -> BudgetDecision:
```

**Return type: `BudgetDecision` dataclass** (lines 44–49):

```python
@dataclass
class BudgetDecision:
    allowed: bool
    binding: Optional[str] = None       # "per_account" | "aggregate" | None
    reason: Optional[str] = None
    retry_after_s: Optional[int] = None
```

**Return contract:**

- **Allowed state:** `allowed=True`, `binding` in `{"per_account", "aggregate"}` (whichever is the stricter constraint), `reason=None`, `retry_after_s=None`.
- **Denied state (per-account exhausted):** `allowed=False`, `binding="per_account"`, `reason="account_cap"`, `retry_after_s=None`.
- **Denied state (aggregate exhausted):** `allowed=False`, `binding="aggregate"`, `reason="aggregate_cap"`, `retry_after_s=None`.
- **Denied state (action not in profile):** `allowed=False`, `binding="per_account"`, `reason="action_not_allowed"`, `retry_after_s=None`.

**Docstring (lines 93–96):**

> "Atomically consume one unit of an action's budget if allowed. Checks per-account first, then the api_id and /24 aggregate budgets for sensitive actions; consumes from every applicable counter only when ALL have headroom."

---

## 2. Redis Key Naming Patterns

**Per-account counter** (line 105):

```python
acct_key = f"budget:acct:{account_id}:{action}"
```

Full Redis key: `rate:budget:acct:{account_id}:{action}` (prefixed by `rate_limit_increment`, line 57 in `redis_client.py`).

**Per-api_id aggregate counter** (line 114):

```python
api_key = f"budget:api:{api_id}:{action}"
```

Full Redis key: `rate:budget:api:{api_id}:{action}`.

**Per-/24-subnet aggregate counter** (line 115):

```python
subnet_key = f"budget:net:{proxy_subnet}:{action}"
```

Full Redis key: `rate:budget:net:{proxy_subnet}:{action}`.

**Sensitive actions that trigger aggregate budgeting** (lines 24–26):

```python
SENSITIVE_ACTIONS = frozenset(
    {"messages_per_day", "joins_per_day", "invites_per_day"}
)
```

Non-sensitive actions (e.g., `reactions_per_day`, `resolves_per_day`, `read` actions) only have per-account budgets; no api_id or subnet aggregates.

---

## 3. TTL / Reset Mechanism

**Base TTL parameter (line 92):**

```python
ttl_base: int = 86400,  # 24 hours in seconds (default)
```

**Virtual time scaling** (`app/core/clock.py:63–69`):

```python
def scaled_ttl(self, base_seconds: int) -> int:
    """Compress a virtual TTL into real seconds, floored at 1 s.

    A 24 h (86400 s) virtual budget expires in ~1800 real s at 48×. The floor
    keeps even the shortest TTL ≥ 1 s so Redis can still expire it reliably.
    """
    return max(1, round(base_seconds / self.time_scale))
```

**How reset works:**

- Each counter is a Redis key `rate:budget:{scope}:{...}:{action}` with an INCR operation.
- The INCR is atomic with a first-write EXPIRE via Lua script (`_RATE_LIMIT_LUA`); see §4.
- When the key expires (real or virtual TTL), Redis auto-deletes it → next INCR starts from 0 → new budget window.
- At `TIME_SCALE=48` (48× compression), a virtual 24h (86400 s) resets in ~1800 real seconds (30 real min).
- At `TIME_SCALE=1.0` (production), TTL is exactly 86400 s = 24 real hours.

**No date-keyed keys:** the mechanism is a fixed TTL, not day-of-the-year based.

---

## 4. Atomic INCR+EXPIRE Lua Script & Invocation

**Lua script** (`app/db/redis_client.py:39–45`):

```lua
local c = redis.call('INCR', KEYS[1])
if c == 1 then
  redis.call('EXPIRE', KEYS[1], ARGV[1])
end
return c
```

**Invocation** (`app/db/redis_client.py:48–59`):

```python
async def rate_limit_increment(
    redis_client: redis.Redis, key: str, ttl: int = 86400, clock=None
) -> int:
    """Atomically increment ``rate:{key}`` and set its TTL on first write.

    A counter can NEVER exist without an expiry. When a ``clock`` is supplied the TTL
    is compressed by ``TIME_SCALE`` so a 24 h virtual budget resets in ~30 real min at
    48× (FR-301).
    """
    full_key = f"rate:{key}"
    effective_ttl = clock.scaled_ttl(ttl) if clock is not None else ttl
    return int(await redis_client.eval(_RATE_LIMIT_LUA, 1, full_key, effective_ttl))
```

**Semantics:**

- `redis.call('INCR', KEYS[1])` increments `rate:{key}` and returns the new count.
- On first write (count == 1), `redis.call('EXPIRE', KEYS[1], ARGV[1])` sets the TTL.
- The Lua script is atomic: no crash window between INCR and EXPIRE.
- `clock.scaled_ttl(ttl)` compresses the TTL by `TIME_SCALE`; if `clock is None`, uses the base TTL unscaled.

---

## 5. Cap Tables: Conservative & Mature Profiles

**Source:** `app/core/safety_defaults.py`

### Conservative Profile (default)

**Lines 57–62:**

```python
RATE_LIMITS = {
    "reactions":   {"reactions_per_day": 50, "messages_per_day": 0,  "joins_per_day": 0, "invites_per_day": 0,  "resolves_per_day": 100},
    "join_groups": {"reactions_per_day": 30, "messages_per_day": 0,  "joins_per_day": 5, "invites_per_day": 0,  "resolves_per_day": 100},
    "cold_dm":     {"reactions_per_day": 30, "messages_per_day": 20, "joins_per_day": 0, "invites_per_day": 0,  "resolves_per_day": 100},
    "inviting":    {"reactions_per_day": 30, "messages_per_day": 10, "joins_per_day": 3, "invites_per_day": 20, "resolves_per_day": 100},
}
```

### Mature Profile

**Lines 70–75:**

```python
"mature": {
    "reactions":   {"reactions_per_day": 200, "messages_per_day": 0,  "joins_per_day": 0,  "invites_per_day": 0,  "resolves_per_day": 150},
    "join_groups": {"reactions_per_day": 200, "messages_per_day": 0,  "joins_per_day": 30, "invites_per_day": 0,  "resolves_per_day": 150},
    "cold_dm":     {"reactions_per_day": 150, "messages_per_day": 30, "joins_per_day": 0,  "invites_per_day": 0,  "resolves_per_day": 150},
    "inviting":    {"reactions_per_day": 150, "messages_per_day": 15, "joins_per_day": 20, "invites_per_day": 40, "resolves_per_day": 150},
},
```

### Profile Lookup

**From `app/core/safety_config.py:122–126`:**

```python
def rate_limit_for_profile(profile: str, use_case: str) -> dict:
    """Per-use-case caps for a profile, falling back to `conservative` then {}."""
    profiles = _ensure_loaded()["rate_limit_profiles"]
    table = profiles.get(profile) or profiles.get("conservative") or {}
    return table.get(use_case, {})
```

Fallback chain: requested profile → `conservative` → `{}`.

---

## 6. Premium Multiplier & Ceilings

**Premium multiplier: ×2** (lines 29–35 in `budget.py`):

```python
def apply_premium(action: str, base_cap: int, is_premium: bool) -> int:
    """Double a cap for premium accounts, clamped to the action's KB ceiling."""
    if not is_premium:
        return base_cap
    ceiling = safety_config.get_premium_ceilings().get(action)
    doubled = base_cap * 2
    return min(doubled, ceiling) if ceiling is not None else doubled
```

**Premium ceilings (KB-derived)** (`app/core/safety_defaults.py:80–86`):

```python
PREMIUM_CEILINGS = {
    "messages_per_day": 100,   # DM to non-contacts
    "invites_per_day": 70,
    "joins_per_day": 200,
    "reactions_per_day": 1000,
    "resolves_per_day": 200,   # resolveUsername, 2y+ account
}
```

**Clamping logic:**

- If `is_premium=True` and an action has a ceiling: `effective_cap = min(doubled, ceiling)`.
- If `is_premium=True` and the action has no ceiling: `effective_cap = doubled` (unbounded).
- Example: conservative "messages_per_day" = 20 → premium = 40, but clamped to ceiling 100 → effective = 40.
- Example: conservative "reactions_per_day" = 50 → premium = 100, clamped to ceiling 1000 → effective = 100.

---

## 7. Aggregate Cap Formula & Floor-at-Per-Account Rule

**`_aggregate_cap` function** (`budget.py:67–75`):

```python
def _aggregate_cap(profile: str, use_case: str, action: str, member_count: int) -> int:
    """Aggregate cap = fraction × (per-account cap × members), but never stricter than
    a single member's own per-account cap. The aggregate exists to stop the *fleet*
    from cascading — it must not throttle a lone account below the individual budget it
    is already entitled to (FR-342). So for one member it equals the per-account cap;
    the 0.6 fraction only bites once ≥2 members share an api_id/subnet."""
    per_account = safety_config.rate_limit_for_profile(profile, use_case).get(action, 0)
    scaled = round(AGGREGATE_FRACTION * per_account * max(1, member_count))
    return max(per_account, scaled)
```

**Aggregate fraction constant** (`budget.py:21`):

```python
AGGREGATE_FRACTION = 0.6
```

**Formula:**

```
aggregate_cap = max(per_account, round(0.6 × per_account × max(1, member_count)))
```

**Examples:**

- 1 member: `aggregate = max(per_account, 0.6 × per_account × 1) = per_account`.
- 5 members, per_account=50: `aggregate = max(50, 0.6 × 50 × 5) = max(50, 150) = 150`.
- 10 members, per_account=30: `aggregate = max(30, 0.6 × 30 × 10) = max(30, 180) = 180`.

**Interpretation:**

- A single account on an api_id/subnet is NOT throttled below its own per-account cap.
- The aggregate floor ensures solo operators retain full individual rate-limits.
- The 0.6× fraction prevents a fleet from cascading (fleet-wide DoS risk mitigation) while respecting individual entitlements.

---

## 8. "Stricter Wins" Logic: Effective Cap = min(per_account, aggregate)

**Per-account cap** (`budget.py:38–41`):

```python
def effective_cap(profile: str, use_case: str, action: str, is_premium: bool) -> int:
    """Per-account daily cap for (profile, use_case, action), premium-adjusted."""
    base = safety_config.rate_limit_for_profile(profile, use_case).get(action, 0)
    return apply_premium(action, base, is_premium)
```

**Decision logic** (`budget.py:52–64`):

```python
def decide(per_account_remaining: int, aggregate_remaining: Optional[int]) -> BudgetDecision:
    """Stricter-of: an action is allowed only if BOTH the per-account budget and any
    applicable aggregate budget have headroom; the binding constraint is reported."""
    if per_account_remaining <= 0:
        return BudgetDecision(allowed=False, binding="per_account", reason="account_cap")
    if aggregate_remaining is not None and aggregate_remaining <= 0:
        return BudgetDecision(allowed=False, binding="aggregate", reason="aggregate_cap")
    binding = (
        "aggregate"
        if aggregate_remaining is not None and aggregate_remaining < per_account_remaining
        else "per_account"
    )
    return BudgetDecision(allowed=True, binding=binding)
```

**Stricter-wins computation:**

- **Check both:** if either `per_account_remaining ≤ 0` OR (aggregate applies AND `aggregate_remaining ≤ 0`), deny.
- **Report binding:** if action is allowed, report which constraint is tighter:
  - `binding = "aggregate"` if aggregate applies and `aggregate_remaining < per_account_remaining`.
  - `binding = "per_account"` otherwise (or aggregate does not apply).

**Runtime flow** (`budget.py:78–130`):

```python
async def check_and_consume(...) -> BudgetDecision:
    from app.db import redis_client as rc

    cap = effective_cap(cap_profile, use_case, action, is_premium)          # Line 100
    if cap <= 0:
        return BudgetDecision(allowed=False, binding="per_account", reason="action_not_allowed")

    # Per-account (peek without committing by computing remaining from current count).
    acct_key = f"budget:acct:{account_id}:{action}"
    acct_count = await rc.rate_limit_peek(redis, acct_key)                  # Line 106
    per_account_remaining = cap - acct_count                                # Line 107

    aggregate_remaining: Optional[int] = None
    agg_keys: list[tuple[str, int]] = []
    if action in SENSITIVE_ACTIONS:                                          # Line 111
        api_cap = _aggregate_cap(cap_profile, use_case, action, api_id_member_count)
        subnet_cap = _aggregate_cap(cap_profile, use_case, action, subnet_member_count)
        api_key = f"budget:api:{api_id}:{action}"
        subnet_key = f"budget:net:{proxy_subnet}:{action}"
        api_rem = api_cap - await rc.rate_limit_peek(redis, api_key)        # Line 116
        subnet_rem = subnet_cap - await rc.rate_limit_peek(redis, subnet_key)  # Line 117
        aggregate_remaining = min(api_rem, subnet_rem)                       # Line 118: stricter of api/subnet
        agg_keys = [(api_key, api_cap), (subnet_key, subnet_cap)]            # Line 119

    decision = decide(per_account_remaining, aggregate_remaining)            # Line 121: stricter of acct/aggregate
    if not decision.allowed:
        return decision

    # Consume from the per-account counter and every applicable aggregate counter.
    # Each increment is atomic (INCR+EXPIRE) and Clock-scaled (FR-350/301).
    await rc.rate_limit_increment(redis, acct_key, ttl=ttl_base, clock=clock)  # Line 127
    for key, _cap in agg_keys:
        await rc.rate_limit_increment(redis, key, ttl=ttl_base, clock=clock)    # Line 129
    return decision
```

**Effective cap (what is consumed/enforced):**

- **Non-sensitive actions:** per-account cap only (aggregate doesn't apply).
- **Sensitive actions:** `min(per_account_cap, min(api_aggregate_cap, subnet_aggregate_cap))`.
  - The aggregate caps are each floored at the per-account cap (line 75: `max(per_account, scaled)`).
  - The two aggregates compete; the stricter wins (line 118: `min(api_rem, subnet_rem)`).
  - The per-account cap and its aggregate compete; the stricter wins (line 121: the `decide` function).

---

## Summary: Constraint Hierarchy

For a given (account_id, api_id, proxy_subnet, action, use_case, profile, is_premium):

1. **Compute per-account cap:** `cap = effective_cap(profile, use_case, action, is_premium)`.
   - Includes premium ×2 multiplier, clamped by `PREMIUM_CEILINGS` if applicable.
   - If cap ≤ 0, deny immediately with reason "action_not_allowed".

2. **Peek per-account counter:** `per_account_remaining = cap - current_count`.

3. **If action is sensitive (in SENSITIVE_ACTIONS):**
   - Compute api_id aggregate cap: `max(per_account_cap, 0.6 × per_account_cap × api_id_member_count)`.
   - Compute subnet aggregate cap: `max(per_account_cap, 0.6 × per_account_cap × subnet_member_count)`.
   - Peek both aggregate counters; take `min` as the aggregate constraint.
   - `aggregate_remaining = min(api_remaining, subnet_remaining)`.

4. **Decide:** Allow only if BOTH per_account_remaining > 0 AND (aggregate_remaining is None OR aggregate_remaining > 0).
   - Report which constraint is binding (tighter).

5. **On allow:** Atomically consume from per-account counter and all applicable aggregate counters (via Clock-scaled `rate_limit_increment` with Lua INCR+EXPIRE).

---

## Constants & Configuration

| Variable | Value | Source |
|----------|-------|--------|
| `AGGREGATE_FRACTION` | `0.6` | `budget.py:21` |
| `SENSITIVE_ACTIONS` | `{"messages_per_day", "joins_per_day", "invites_per_day"}` | `budget.py:24–26` |
| `DEFAULT_TTL_BASE` | `86400` (24 h) | `budget.py:92` |
| `DEFAULT_CAP_PROFILE` | `"conservative"` | `budget.py:87` |
| `RATE_LIMITS` (conservative) | See §5 | `safety_defaults.py:57–62` |
| `RATE_LIMIT_PROFILES` | `{"conservative": RATE_LIMITS, "mature": ...}` | `safety_defaults.py:68–76` |
| `PREMIUM_CEILINGS` | See §6 | `safety_defaults.py:80–86` |

---

## References

- **FR-340:** Cap profiles (conservative/mature).
- **FR-341:** Premium multiplier (×2) and premium ceilings.
- **FR-342:** Aggregate floor: never stricter than a single member's per-account cap.
- **FR-300/301/302:** Clock and time-scale (scaled_ttl).
- **FR-350:** Atomic INCR+EXPIRE Lua script (rate_limit_increment).
- **Data model (§9):** Warmup schedule definitions (WARMUP_SCHEDULES, reflected in RATE_LIMITS).
