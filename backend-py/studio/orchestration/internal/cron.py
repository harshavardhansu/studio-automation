"""Cron schedules, with the meaning they had in the Java backend (Spring's ``CronExpression``), without
its faults: on some clock-change days Spring returned the same time forever, and it skipped some ``31W`` days.

Five fields (minute, hour, day of month, month, day of week), or six with leading seconds. Both day
fields must match. Besides lists, ranges, steps and names, days accept ``L`` (last day of the month),
``L-n``, ``LW``, ``nW`` (nearest weekday), ``dL`` (last such weekday of the month) and ``d#n``.

Times are wall-clock times in the schedule's time zone. A time skipped by a daylight-saving change does
not fire that day; a time that occurs twice fires twice.
"""

import calendar
import re
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, time, timedelta, timezone, tzinfo
from functools import lru_cache
from zoneinfo import ZoneInfo, available_timezones

_MACROS = {"@yearly": "0 0 0 1 1 *", "@annually": "0 0 0 1 1 *", "@monthly": "0 0 0 1 * *", "@weekly": "0 0 0 * * 0",
           "@daily": "0 0 0 * * *", "@midnight": "0 0 0 * * *", "@hourly": "0 0 * * * *"}
_MONTHS = "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split()
_DAYS = "MON TUE WED THU FRI SAT SUN".split()
_FAR = 45 * 366  # days; 29 February on a given weekday can be 40 years away

DayRule = Callable[[date], bool]


def _number(text: str, low: int, high: int, field: str) -> int:
    if not re.fullmatch(r"[0-9]{1,4}", text) or not low <= int(text) <= high:
        raise ValueError(f"'{text}' is not valid in the {field} field ({low}-{high})")
    return int(text)


def _values(text: str, low: int, high: int, field: str) -> set[int]:
    """``*``, ``5``, ``1-5``, ``*/10``, ``5/10``, ``1-30/5`` and lists of them."""
    found: set[int] = set()
    for part in text.split(","):
        span, slash, step_text = part.partition("/")
        step = _number(step_text, 1, 9999, field) if slash else 1
        first, dash, last = span.partition("-")
        if span == "*":
            start, end = low, high
        elif dash:
            start, end = _number(first, low, high, field), _number(last, low, high, field)
            if field == "day-of-week" and start == 7:
                start = 0
            if start > end:
                raise ValueError(f"'{part}' is not a valid range in the {field} field")
        else:
            start = _number(span, low, high, field)
            end = high if slash else start
        found.update(range(start, end + 1, step))
    return found


def _names(text: str, names: list[str]) -> str:
    text = text.upper()
    for number, name in enumerate(names, 1):
        text = text.replace(name, str(number))
    return text


def _last_day(day: date) -> int:
    return calendar.monthrange(day.year, day.month)[1]


def _nearest_weekday(year: int, month: int, day: int) -> int:
    """The weekday nearest to a day, within its month."""
    weekday = date(year, month, day).weekday()
    if weekday == 5:
        return day - 1 if day > 1 else 3
    if weekday == 6:
        return day + 1 if day < calendar.monthrange(year, month)[1] else day - 2
    return day


def _day_of_month(part: str) -> DayRule:
    if part == "L":
        return lambda d: d.day == _last_day(d)
    if part == "LW":
        return lambda d: d.day == _nearest_weekday(d.year, d.month, _last_day(d))
    if match := re.fullmatch(r"L-(\d{1,2})", part):
        offset = _number(match[1], 1, 30, "day-of-month")
        return lambda d: d.day == _last_day(d) - offset
    if match := re.fullmatch(r"(\d{1,2})W", part):
        wanted = _number(match[1], 1, 31, "day-of-month")
        return lambda d: wanted <= _last_day(d) and d.day == _nearest_weekday(d.year, d.month, wanted)
    days = _values(part, 1, 31, "day-of-month")
    return lambda d: d.day in days


def _day_of_week(part: str) -> DayRule:
    if match := re.fullmatch(r"(\d)L", part):
        last = _number(match[1], 0, 7, "day-of-week") % 7
        return lambda d: d.isoweekday() % 7 == last and d.day + 7 > _last_day(d)
    if match := re.fullmatch(r"(\d)#(\d)", part):
        weekday = _number(match[1], 0, 7, "day-of-week") % 7
        nth = _number(match[2], 1, 5, "day-of-week")
        return lambda d: d.isoweekday() % 7 == weekday and (d.day + 6) // 7 == nth
    days = {v % 7 for v in _values(part, 0, 7, "day-of-week")}
    return lambda d: d.isoweekday() % 7 in days


def _any(text: str, rule: Callable[[str], DayRule]) -> DayRule:
    rules = [rule(part) for part in ("*" if text == "?" else text).split(",")]
    return lambda d: any(matches(d) for matches in rules)


class Cron:
    """A parsed expression. Raises ValueError, with a message for people, when it is not valid."""

    def __init__(self, text: str) -> None:
        text = text.strip()
        fields = _MACROS.get(text.lower(), text).split()
        if len(fields) == 5:
            fields.insert(0, "0")
        if len(fields) != 6:
            raise ValueError(f"expected 5 fields (minute hour day month weekday) but found {len(fields)}")
        seconds, minutes, hours, day, month, weekday = fields
        self.seconds = _values(seconds, 0, 59, "second")
        minute_values = sorted(_values(minutes, 0, 59, "minute"))
        hour_values = sorted(_values(hours, 0, 23, "hour"))
        self._times = [time(h, m, s) for h in hour_values for m in minute_values for s in sorted(self.seconds)]
        self._months = _values(_names(month, _MONTHS), 1, 12, "month")
        self._day = _any(day.upper(), _day_of_month)
        self._weekday = _any(_names(weekday, _DAYS), _day_of_week)

    def next(self, after: datetime, zone: tzinfo) -> datetime | None:
        """The first time after ``after``, in UTC, or None if there is none."""
        first = after.astimezone(zone).date()
        for offset in range(_FAR):
            day = first + timedelta(days=offset)
            if day.month in self._months and self._day(day) and self._weekday(day):
                for at in self._instants(day, zone):
                    if at > after:
                        return at
        return None

    def _instants(self, day: date, zone: tzinfo) -> Iterator[datetime]:
        def offset(at: time) -> timedelta | None:
            return datetime.combine(day, at, zone).utcoffset()

        if offset(time.min) == offset(time.max.replace(fold=1)):  # no clock change today
            yield from (datetime.combine(day, at, zone).astimezone(UTC) for at in self._times)
            return
        found = set()
        for at in self._times:
            for fold in (0, 1):
                local = datetime.combine(day, at.replace(fold=fold), zone)
                instant = local.astimezone(UTC)
                if instant.astimezone(zone).replace(tzinfo=None) == local.replace(tzinfo=None):
                    found.add(instant)
        yield from sorted(found)


@lru_cache(maxsize=1)
def _zone_names() -> frozenset[str]:
    return frozenset(available_timezones())


def zone_of(name: str) -> tzinfo:
    """A time zone by IANA name (``Europe/Berlin``) or offset (``+05:30``, ``UTC+2``). Raises ValueError."""
    if name in ("Z", "UTC", "GMT", "UT"):
        return UTC
    if match := re.fullmatch(r"(?:UTC|GMT|UT)?([+-])(\d{1,2})(?::?(\d{2}))?", name):
        offset = timedelta(hours=int(match[2]), minutes=int(match[3] or 0))
        if offset <= timedelta(hours=18):
            return timezone(-offset if match[1] == "-" else offset)
    if name in _zone_names():  # ZoneInfo itself ignores upper and lower case on Windows
        return ZoneInfo(name)
    raise ValueError(f"Unknown time zone: {name}")
