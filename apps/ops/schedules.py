"""Report schedules: next-run calculation. Delivery (rendering the report and
emailing PDF/CSV) needs the report definitions, which this backend doesn't
have yet; `due_schedules()` is the hook a sender task will use."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.utils import timezone

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def zone(name):
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return None


def next_run(schedule, after=None):
    """Next run strictly after `after` (default now), as an aware UTC datetime."""
    tz = zone(schedule.timezone) or ZoneInfo("UTC")
    now = (after or timezone.now()).astimezone(tz)
    at = schedule.time

    def at_day(d):
        return datetime(d.year, d.month, d.day, at.hour, at.minute, tzinfo=tz)

    if schedule.frequency == "daily":
        cand = at_day(now.date())
        if cand <= now:
            cand = at_day(now.date() + timedelta(days=1))
    elif schedule.frequency == "weekly":
        target = WEEKDAYS.index(schedule.weekday)
        d = now.date() + timedelta(days=(target - now.weekday()) % 7)
        cand = at_day(d)
        if cand <= now:
            cand = at_day(d + timedelta(days=7))
    else:  # monthly, day 1-28 so every month has it
        dom = schedule.day_of_month
        cand = at_day(now.date().replace(day=dom))
        if cand <= now:
            y, m = (now.year + 1, 1) if now.month == 12 else (now.year, now.month + 1)
            cand = datetime(y, m, dom, at.hour, at.minute, tzinfo=tz)
    return cand.astimezone(ZoneInfo("UTC"))


def due_schedules(now=None):
    from apps.platform.models import ReportSchedule
    return ReportSchedule.objects.filter(is_active=True, next_run_at__lte=now or timezone.now())
