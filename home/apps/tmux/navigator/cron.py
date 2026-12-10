"""When a cron expression next matches, read as Claude Code's CronCreate reads one:
five fields in local time (minute, hour, day of the month, month, day of the week), each a *, a number or a range,
with an optional /step, or a comma-separated list of those; Sunday is 0 or 7.
When both day fields are restricted, a day matching either one matches, as in every cron.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta

LIMITS = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))
# The furthest ahead a match is looked for: 29 February on a given weekday can be years away.
SEARCH_DAYS = 366 * 8


@dataclass
class Schedule:
    minutes: list[int]
    hours: list[int]
    days: set[int]
    months: set[int]
    weekdays: set[int]  # 0 is Sunday
    any_day: bool  # the day of the month is *
    any_weekday: bool  # the day of the week is *

    def on(self, day: date) -> bool:
        if day.month not in self.months:
            return False
        in_month = day.day in self.days
        in_week = day.isoweekday() % 7 in self.weekdays
        if self.any_day or self.any_weekday:
            return in_month and in_week
        return in_month or in_week


def values(field: str, low: int, high: int) -> set[int] | None:
    found: set[int] = set()
    for part in field.split(","):
        spec, slash, step_text = part.partition("/")
        try:
            step = int(step_text) if slash else 1
            if spec == "*":
                start, end = low, high
            elif "-" in spec:
                first, _, last = spec.partition("-")
                start, end = int(first), int(last)
            else:
                start = int(spec)
                end = high if slash else start
        except ValueError:
            return None
        if step < 1 or start < low or end > high or start > end:
            return None
        found.update(range(start, end + 1, step))
    return found


def parse(expression: str) -> Schedule | None:
    fields = expression.split()
    if len(fields) != len(LIMITS):
        return None
    sets = [values(field, *limits) for field, limits in zip(fields, LIMITS)]
    if any(found is None for found in sets):
        return None
    minutes, hours, days, months, weekdays = sets
    return Schedule(
        sorted(minutes),
        sorted(hours),
        days,
        months,
        {weekday % 7 for weekday in weekdays},
        fields[2] == "*",
        fields[4] == "*",
    )


def next_after(expression: str, after: float) -> float:
    """The first minute after a moment (seconds since the epoch) that the expression matches, in local time;
    0 when it cannot be read or never matches."""
    schedule = parse(expression)
    if schedule is None:
        return 0.0
    start = datetime.fromtimestamp(after).replace(second=0, microsecond=0)
    start += timedelta(minutes=1)
    for offset in range(SEARCH_DAYS):
        day = start.date() + timedelta(days=offset)
        if not schedule.on(day):
            continue
        for hour in schedule.hours:
            if offset == 0 and hour < start.hour:
                continue
            for minute in schedule.minutes:
                if offset == 0 and hour == start.hour and minute < start.minute:
                    continue
                return datetime(day.year, day.month, day.day, hour, minute).timestamp()
    return 0.0
