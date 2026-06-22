# Data Model: Safety-Limit & Human-Behaviour Modernization

**Feature**: `003-safety-humanization-modernization` | **Date**: 2026-06-20

This document is the **authoritative source** for every value, range, and weight needed to implement feature 003. **soverein source is NOT required** — all ported parameters are reproduced here (cross-checked against `function-limits-cross-repo.md` and `human-behavior-mechanisms-cross-repo.md`). If a value is missing here, fix this document; do not look it up in soverein.

---

## 1. Clock / time-scale

| Field | Type | Default | Notes |
|---|---|---|---|
| `time_scale` | float | `1.0` | `48.0` for the canonical full-cycle test |
| `t0_real` | datetime | set at start | real wall-clock anchor |
| `t0_virtual` | datetime | set at start | virtual anchor (usually == `t0_real`) |

Derived:
- `now() = t0_virtual + (real_now() - t0_real) * time_scale`
- `scaled_ttl(base_seconds) = max(1, round(base_seconds / time_scale))`
- `scaled_sleep(base_seconds)` sleeps `base_seconds / time_scale` real seconds.

**Invariant**: at `time_scale = 1.0`, `now() == real_now()`, `scaled_ttl == base`, `scaled_sleep == base` (production no-op).

Reference conversions at 48×: virtual 24 h → 1800 s real (30 min); virtual week (7 d) → 12 600 s real (3.5 h); virtual 48 h anti-ring cooldown → 3600 s real (60 min); virtual 300 s inter-action → 6.25 s real.

---

## 2. Cap profiles (FR-340/341) — per-account daily caps

`conservative` == current `safety_defaults.RATE_LIMITS` (unchanged):

| use_case | reactions | messages | joins | invites | resolves |
|---|---|---|---|---|---|
| reactions | 50 | 0 | 0 | 0 | 100 |
| join_groups | 30 | 0 | 5 | 0 | 100 |
| cold_dm | 30 | 20 | 0 | 0 | 100 |
| inviting | 30 | 10 | 3 | 20 | 100 |

`mature` (aged ≥ ~2 mo, clean CQS) — lifts the under-used reaction/join axes toward KB norm:

| use_case | reactions | messages | joins | invites | resolves |
|---|---|---|---|---|---|
| reactions | 200 | 0 | 0 | 0 | 150 |
| join_groups | 200 | 0 | 30 | 0 | 150 |
| cold_dm | 150 | 30 | 0 | 0 | 150 |
| inviting | 150 | 15 | 20 | 40 | 150 |

`is_premium` ⇒ ×2 each cap, **clamped to KB premium ceilings**:

| action | std ceiling | premium ceiling |
|---|---|---|
| DM / messages (non-contact) | 40 | 100 |
| invites | 40 | 70 |
| joins | 100 | 200 |
| reactions | 500 | 1000 |
| resolves (2y+ acct) | 200 | 200 |

Rule (FR-342): effective cap = `min(per_account_profile_cap, applicable_aggregate_remaining)`; the **stricter** wins.

### Aggregate budgets

| Scope | Keyed by | Sensitive actions covered | Default daily aggregate |
|---|---|---|---|
| api_id | `api_id` | messages, invites, joins | 200 acct/api_id ⇒ aggregate set per cohort; default = 0.6 × (sum of member per-account caps) |
| proxy /24 | first 3 octets of proxy IP | messages, invites, joins | default = 0.6 × (sum of member per-account caps) |

> Defaults are conservative starting points (config, hot-reloadable); the point is the *mechanism* exists and is enforced, per audit defect #6.

---

## 3. Weekly schedule (FR-320/321/322) — ported from soverein `schedule_service.py`

| Field | Type | Default | Notes |
|---|---|---|---|
| `work_start_bounds` | (h,h) | `(9, 10)` | start hour sampled in this range |
| `work_end_bounds` | (h,h) | `(19, 21)` | end hour sampled in this range |
| `minute_granularity` | list | `[0,15,30,45]` | window edges snap to these |
| `mandatory_rest_days` | int | `1` | always ≥ 1 rest day/week |
| `second_rest_day_prob` | float | `0.30` | chance of a 2nd rest day |
| `regenerate_every` | duration | `7 virtual days` | weekly regeneration |
| `schedule_cache_ttl` | duration | `300 s` (virtual) | bounded cache |
| `dm_override_window` | duration | `20 virtual min` | active window after inbound DM |

`should_be_active(account, now)` = within active window for the local weekday AND not a rest day; local time via `proxy_tz_offset`. Defaults give the historical kurigram 8–22 a richer, soverein-style 9–21 with rest days.

---

## 4. Humanizer parameters (FR-330/331) — ported from soverein `utils/jitter.py`

All values **virtual seconds**, scaled by `TIME_SCALE`; all are config with these defaults.

| Primitive | Range / rule | Notes |
|---|---|---|
| `reading_delay(words)` | min `1.5`, max `8.0`; base from `wpm` | reading time by word count + jitter |
| `typing_delay(text)` | min `2.0`, max `10.0`; base from `cpm` | per-char + jitter; **inter-key intervals non-constant** |
| `typo_injection` | rate `1–3%` of chars, mistype + backspace + retype | NEW signal (audit 🔴) |
| `scroll_delay(msgs)` | per-message time + `scroll_pause_chance` | reading a feed |
| `poisson_delay(mean,min,max)` | exponential (memoryless) | natural intervals |
| `burst_delay(counter)` | every `N` actions ⇒ `[300, 900]`; else short pause | `burst_every_n` default config |
| `random_pause()` | micro 50% `[0.5,1.5]` · short 30% `[1.5,4.0]` · medium 15% `[4.0,10.0]` · long 5% `[10,30]` | weighted choice |
| `reaction_delay()` | `[1.0, 5.0]` | faster than a comment |
| `inter_action_delay()` | base `300` ± 40% jitter, floor `60` | cooldown between actions |

`wpm`/`cpm` and `burst_every_n` are config with defaults (e.g. `wpm≈200`, `cpm≈300`, `burst_every_n≈?` — tune; defaults must exist so missing config never crashes, FR-332).

---

## 5. Anti-ring (FR-311) — ported/aligned with kurigram `warmup.py` + soverein cluster rules

| Field | Type | Default | Notes |
|---|---|---|---|
| `pair_cooldown` | duration | `48 virtual h` | one A↔B warmup message per 48 h |
| `cycle_detection` | BFS | reject A→B→A and A→B→C→A | tree, never ring |
| `max_accounts_per_post` | int | `2` | cluster anti-correlation (soverein) |
| `account_response_probability` | float | `0.30` | probabilistic engagement |

---

## 6. FloodWait & retry (FR-351/353)

| Field | Type | Default | Notes |
|---|---|---|---|
| `floodwait_fallback` | duration | `300 virtual s` | was 60 s (C-1); raised |
| `floodwait_escalation_window` | duration | `1 virtual h` | repeated FW in window escalates |
| `floodwait_escalation_factor` | float | `2.0` | exponential |
| `retry.attempts` | int | `3` | unified `RetryPolicy` |
| `retry.base` | duration | `10 s` | from soverein client-factory |
| `retry.jitter` | factor | `1.0–3.0×` | from soverein |
| `retry.fatal_classes` | list | ban/auth errors | never retried |

---

## 7. Bounded caches (FR-352)

| Cache | Bound | Default |
|---|---|---|
| schedule cache | TTL | `300 s` virtual |
| chat-info cache (existing) | TTL | `604800 s` (already) |
| dedup / processed structures | LRU size | `1000` entries (soverein `processed_messages` cap) |
| engagement tracker | LRU size | `500` posts (soverein) |
| dm memory | size | `10` (soverein `dm_memory_size`) |

---

## 8. Misc ported timings (for completeness — soverein not needed)

- Startup stagger `1–10 s`; unread-DM between dialogs `2–5 s`.
- Subscriptions: required `60–180 s`, optional `30–120 s` between.
- Proxy reserve: `2` errors → switch after `120 s`.
- Queue check `60 s`; DB busy_timeout `30 s`.
- Comment/inter-message delay `30–120 s` (matches KB warmup norm).

---

## 9. Test entities (US1/US2)

- **VirtualSession**: `{account, proxy(tz_offset, asn, /24), fingerprint, use_case, cap_profile, is_premium, schedule}` bound to the shared scaled `Clock`.
- **Cohort**: a list of `VirtualSession` in distinct timezones (e.g. UTC+3, UTC+0, UTC−5) used by the full-cycle test to prove per-account independence.
