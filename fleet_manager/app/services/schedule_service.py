"""Weekly schedule, presence, and DM-override (feature 003, FR-320-323).

Ported from soverein ``schedule_service.py`` (values in data-model.md §3): per-account
working hours (default 09:00-21:00 local at 15-min granularity), 1 mandatory rest day
plus a second at ~30% probability, weekly regeneration, a 20-minute active override
after an inbound DM, and online/offline presence tied to the window.

All time reads go through the injected :class:`Clock`, and the schedule cache is
bounded (TTL + size) so a long-running 300-session process never grows unbounded
(FR-352).
"""
from __future__ import annotations

import random
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from app.core.clock import Clock
from app.core.humanizer_config import ScheduleConfig


@dataclass
class WeeklySchedule:
    start_hour: int
    start_minute: int
    end_hour: int
    end_minute: int
    rest_days: set[int]              # weekday ints (0=Mon .. 6=Sun)
    generated_at: datetime
    dm_override_until: datetime | None = field(default=None)

    @property
    def start_minutes(self) -> int:
        return self.start_hour * 60 + self.start_minute

    @property
    def end_minutes(self) -> int:
        return self.end_hour * 60 + self.end_minute


def _proxy_tz_offset(account) -> int:
    proxy = getattr(account, "proxy", None)
    return getattr(proxy, "tz_offset", 0) or 0


class ScheduleService:
    MAX_CACHE = 500  # bounded LRU of per-account schedules (FR-352)

    def __init__(self, cfg: ScheduleConfig | None = None, clock: Clock | None = None):
        self.cfg = cfg or ScheduleConfig()
        self.clock = clock or Clock()
        self._schedules: "OrderedDict[int, WeeklySchedule]" = OrderedDict()

    # ---- generation --------------------------------------------------------------
    def generate_weekly(self, account) -> WeeklySchedule:
        cfg = self.cfg
        start_hour = random.randint(cfg.work_start_min_h, cfg.work_start_max_h)
        end_hour = random.randint(cfg.work_end_min_h, cfg.work_end_max_h)
        rest_days = {random.randint(0, 6)}
        if random.random() < cfg.second_rest_day_prob:
            candidates = [d for d in range(7) if d not in rest_days]
            rest_days.add(random.choice(candidates))

        sched = WeeklySchedule(
            start_hour=start_hour,
            start_minute=random.choice(cfg.minute_granularity),
            end_hour=end_hour,
            end_minute=random.choice(cfg.minute_granularity),
            rest_days=rest_days,
            generated_at=self.clock.now(),
        )
        self._store(account, sched)
        return sched

    def _store(self, account, sched: WeeklySchedule) -> None:
        self._schedules[account.id] = sched
        self._schedules.move_to_end(account.id)
        while len(self._schedules) > self.MAX_CACHE:
            self._schedules.popitem(last=False)  # evict oldest (LRU)

    def _get(self, account) -> WeeklySchedule:
        """Return the cached schedule, regenerating if absent or stale (>1 week)."""
        sched = self._schedules.get(account.id)
        now = self.clock.now()
        if sched is None:
            return self.generate_weekly(account)
        age = (now - sched.generated_at).total_seconds()
        if age >= self.cfg.regenerate_every_days * 86400:
            preserved = sched.dm_override_until
            sched = self.generate_weekly(account)
            sched.dm_override_until = preserved
            return sched
        self._schedules.move_to_end(account.id)
        return sched

    # ---- queries -----------------------------------------------------------------
    def _local(self, account, now: datetime | None) -> datetime:
        now = now or self.clock.now()
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        return now + timedelta(seconds=_proxy_tz_offset(account))

    def should_be_active(self, account, now: datetime | None = None) -> bool:
        now = now or self.clock.now()
        sched = self._get(account)
        if sched.dm_override_until is not None and now < sched.dm_override_until:
            return True
        local = self._local(account, now)
        if local.weekday() in sched.rest_days:
            return False
        cur = local.hour * 60 + local.minute
        return sched.start_minutes <= cur < sched.end_minutes

    def next_open(self, account, now: datetime | None = None) -> datetime | None:
        """Next instant (virtual UTC) the account becomes active, or None if active."""
        now = now or self.clock.now()
        if self.should_be_active(account, now):
            return None
        sched = self._get(account)
        # Step forward day by day to the next working day's window open.
        for day_ahead in range(0, 8):
            probe_local = self._local(account, now) + timedelta(days=day_ahead)
            if probe_local.weekday() in sched.rest_days:
                continue
            open_local = probe_local.replace(
                hour=sched.start_hour, minute=sched.start_minute, second=0, microsecond=0
            )
            if day_ahead == 0 and open_local <= probe_local:
                # window already passed today; try later days
                if (probe_local.hour * 60 + probe_local.minute) >= sched.end_minutes:
                    continue
                open_local = probe_local  # currently before close but flagged inactive
            open_utc = open_local - timedelta(seconds=_proxy_tz_offset(account))
            if open_utc > now:
                return open_utc
        return now + timedelta(days=1)

    def open_dm_override(self, account, now: datetime | None = None) -> None:
        now = now or self.clock.now()
        sched = self._get(account)
        sched.dm_override_until = now + timedelta(seconds=self.cfg.dm_override_window_s)
        self._store(account, sched)

    def presence(self, account, now: datetime | None = None) -> str:
        return "online" if self.should_be_active(account, now) else "offline"
