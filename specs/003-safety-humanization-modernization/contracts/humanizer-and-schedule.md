# Contract: Humanizer & Schedule (internal)

**Feature**: `003-safety-humanization-modernization`

## HumanizerConfig (`app/core/humanizer_config.py`) — FR-330/331/332

Pydantic model with **defaults for every field** (missing config never crashes; FR-332). Hot-reloadable via the existing `safety_config` loader. Defaults are the ported values in `data-model.md` §4.

```python
class HumanizerConfig(BaseModel):
    wpm: int = 200
    cpm: int = 300
    reading_min_s: float = 1.5
    reading_max_s: float = 8.0
    typing_min_s: float = 2.0
    typing_max_s: float = 10.0
    typo_rate: float = 0.02            # 1–3% band; default 2%
    burst_every_n: int = 12
    burst_min_s: float = 300.0
    burst_max_s: float = 900.0
    reaction_min_s: float = 1.0
    reaction_max_s: float = 5.0
    inter_action_base_s: float = 300.0
    inter_action_jitter: float = 0.40  # ±40%
    inter_action_floor_s: float = 60.0
    random_pause_weights: dict = {"micro":0.50,"short":0.30,"medium":0.15,"long":0.05}
```

## Humanizer (`app/services/humanizer.py`) — FR-330/331/333

All methods async, all sleeps via `Clock.sleep` (scaled). The linear `0.1 s/char` model is **removed**.

```python
class Humanizer:
    def __init__(self, cfg: HumanizerConfig, clock: Clock): ...
    async def reading_delay(self, word_count: int) -> None      # [1.5, 8.0] virtual s
    async def typing_delay(self, text: str) -> TypingTrace       # [2.0,10.0]; injects 1–3% typos+backspace; non-constant inter-key
    async def scroll_delay(self, message_count: int) -> None
    def poisson_delay(self, mean, lo, hi) -> float
    async def burst_delay(self, action_counter: int) -> None     # every N → [300,900]; else short
    async def random_pause(self) -> None                         # weighted micro/short/medium/long
    async def reaction_delay(self) -> None                       # [1.0, 5.0]
    async def inter_action_delay(self) -> None                   # 300 ±40%, floor 60
```

`TypingTrace` (for test assertions): `{total_s, char_count, typo_count, inter_key_intervals: list[float]}` — lets `test_humanizer` assert the 1–3% typo band and non-constant intervals without touching real Telegram.

## ScheduleService (`app/services/schedule_service.py`) — FR-320/321/322/323

```python
class ScheduleService:
    def __init__(self, cfg: ScheduleConfig, clock: Clock): ...
    def generate_weekly(self, account) -> WeeklySchedule        # 1 mandatory + 30% second rest day; windows in bounds @15-min
    def should_be_active(self, account, now=None) -> bool        # off-hours/rest → False; local time via proxy_tz_offset; TTL-bounded cache
    def next_open(self, account, now=None) -> datetime           # for defer path
    def open_dm_override(self, account, now=None) -> None        # 20 virtual-min active window
    def presence(self, account, now=None) -> Literal["online","offline"]
```

**ScheduleConfig defaults** = `data-model.md` §3: `work_start_bounds=(9,10)`, `work_end_bounds=(19,21)`, `minute_granularity=[0,15,30,45]`, `mandatory_rest_days=1`, `second_rest_day_prob=0.30`, `regenerate_every=7d (virtual)`, `schedule_cache_ttl=300s (virtual)`, `dm_override_window=20min (virtual)`.

**Integration with `working_hours`/`base_task`**: `WorkingHoursGuard.check()` delegates to `should_be_active` + `next_open`; the existing defer path in `base_task.run_task` is reused (no new defer mechanism).
