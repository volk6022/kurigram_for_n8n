from datetime import datetime
from typing import Optional


class WorkingHoursGuard:
    def check(self, account, now_utc: datetime) -> tuple[bool, Optional[datetime]]:
        proxy_tz_offset = account.proxy.tz_offset if hasattr(account, "proxy") else 0
        local_hour = (
            now_utc.hour * 3600 + now_utc.minute * 60 + now_utc.second + proxy_tz_offset
        ) // 3600
        local_hour = local_hour % 24

        if account.work_start <= local_hour < account.work_end:
            return True, None

        next_day = now_utc.replace(hour=0, minute=0, second=0)
        next_day = next_day.replace(hour=account.work_start)

        if local_hour >= account.work_end:
            from datetime import timedelta

            next_day = next_day + timedelta(days=1)

        return False, next_day
