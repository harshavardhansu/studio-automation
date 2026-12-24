"""Functions beyond the CEL standard: text, lists, JSON, numbers and dates.

They have no side effects and give the same result every time, so replays stay exact. Results are
limited in size, because a short expression in a loop could otherwise fill the server's memory.
"""

import base64
import json
import math
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from zoneinfo import ZoneInfo

import re2

from studio.workflow.cel.functions import _add, key_value
from studio.workflow.cel.syntax import INT_MAX, INT_MIN
from studio.workflow.cel.types import BYTES, DOUBLE, DYN, INT, STRING, TIMESTAMP, list_of, map_of, param
from studio.workflow.cel.values import NANOS, Duration, EvaluationError, Timestamp, TypeValue, double_text

MAX_TEXT = 5_000_000
MAX_RANGE = 100_000
_A = param("A")
_TEXTS, _OBJECT = list_of(STRING), map_of(STRING, DYN)


def _small(text: str) -> str:
    if len(text) > MAX_TEXT:
        raise EvaluationError(f"the text would be longer than {MAX_TEXT} characters")
    return text


# Any value as text and JSON

def _plain(value: Any) -> Any:
    match value:
        case None | str() | bool():
            return value
        case float():
            if not math.isfinite(value):
                raise EvaluationError(f"{double_text(value)} cannot be written as JSON")
            return value
        case int():
            return int(value)
        case list():
            return [_plain(item) for item in value]
        case dict():
            return {text(key_value(k)): _plain(v) for k, v in value.items()}
        case bytes():
            return base64.b64encode(value).decode()
        case Duration():
            return value.iso()
    return str(value)


def to_json(value: Any) -> str:
    return _small(json.dumps(_plain(value), ensure_ascii=False))


def text(value: Any) -> str:
    """What people expect to read: no '.0' behind whole numbers, nothing for null, JSON for lists and objects."""
    match value:
        case None:
            return ""
        case str():
            return str(value)
        case bool():
            return "true" if value else "false"
        case float():
            return str(int(value)) if value.is_integer() and abs(value) < 1e15 else double_text(value)
        case list() | dict():
            return to_json(value)
        case TypeValue():
            return value.name
        case bytes() | Duration():
            return str(_plain(value))
    return str(value)


def _parse_json(source: str) -> Any:
    def whole(digits: str) -> int:
        number = int(digits) if len(digits) < 25 else INT_MAX + 1
        if not INT_MIN <= number <= INT_MAX:
            raise EvaluationError(f"the JSON number {digits[:40]} is out of range")
        return number

    def refuse(name: str) -> Any:
        raise EvaluationError(f"{name} is not valid JSON")

    try:
        return json.loads(source, parse_int=whole, parse_constant=refuse)
    except EvaluationError:
        raise
    except (ValueError, RecursionError) as e:
        raise EvaluationError(f"the text is not valid JSON: {e}") from None


_add("text", "to_text", (_A,), STRING, text)
_add("toJson", "to_json", (_A,), STRING, to_json)
_add("parseJson", "parse_json", (STRING,), DYN, _parse_json)

# Text


def _replace(source: str, old: str, new: str, count: int = -1) -> str:
    hits = source.count(old)  # for an empty text: before and after every character
    if len(source) + (hits if count < 0 else min(hits, count)) * (len(new) - len(old)) > MAX_TEXT:
        raise EvaluationError(f"the text would be longer than {MAX_TEXT} characters")
    return source.replace(old, new, count)


def _substring(source: str, start: int, end: int | None = None) -> str:
    end = len(source) if end is None else end
    if not 0 <= start <= end <= len(source):
        raise EvaluationError(f"substring {start} to {end} is outside the text, which has {len(source)} characters")
    return source[start:end]


def _split(source: str, separator: str, limit: int = -1) -> list[str]:
    if limit == 0:
        return []
    if not separator:
        return [*source[:limit - 1], source[limit - 1:]] if 0 < limit < len(source) else list(source)
    return source.split(separator, limit - 1 if limit > 0 else -1)


def _regex(pattern: str) -> Any:
    options = re2.Options()
    options.log_errors = False
    try:
        return re2.compile(pattern, options)
    except re2.error as e:
        reason = e.args[0].decode("utf-8", "replace") if e.args and isinstance(e.args[0], bytes) else str(e)
        raise EvaluationError(f"error parsing regexp: {reason}") from e


def _first_match(source: str, pattern: str) -> str:
    """The first match, or its first group if the pattern has one; empty when nothing matches."""
    found = _regex(pattern).search(source)
    return "" if found is None else (found.group(1) if found.re.groups else found.group(0)) or ""


def _replace_matches(source: str, pattern: str, new: str) -> str:
    return _small(_regex(pattern).sub(lambda _: new, source))


def _from(source: str, start: int) -> int:
    if not 0 <= start <= len(source):
        raise EvaluationError(f"position {start} is outside the text, which has {len(source)} characters")
    return start


_add("lower", "text_lower", (STRING,), STRING, lambda s: s.lower(), member=True)
_add("upper", "text_upper", (STRING,), STRING, lambda s: s.upper(), member=True)
_add("trim", "text_trim", (STRING,), STRING, lambda s: s.strip(), member=True)
_add("replace", "text_replace", (STRING, STRING, STRING), STRING, _replace, member=True)
_add("replace", "text_replace_count", (STRING, STRING, STRING, INT), STRING, _replace, member=True)
_add("replaceMatches", "text_replace_matches", (STRING, STRING, STRING), STRING, _replace_matches, member=True)
_add("firstMatch", "text_first_match", (STRING, STRING), STRING, _first_match, member=True)
_add("split", "text_split", (STRING, STRING), _TEXTS, _split, member=True)
_add("split", "text_split_limit", (STRING, STRING, INT), _TEXTS, _split, member=True)
_add("substring", "text_substring", (STRING, INT), STRING, _substring, member=True)
_add("substring", "text_substring_range", (STRING, INT, INT), STRING, _substring, member=True)
_add("indexOf", "text_index_of", (STRING, STRING), INT, lambda s, part: s.find(part), member=True)
_add("indexOf", "text_index_of_from", (STRING, STRING, INT), INT,
     lambda s, part, start: s.find(part, _from(s, start)), member=True)
_add("lastIndexOf", "text_last_index_of", (STRING, STRING), INT, lambda s, part: s.rfind(part), member=True)
_add("join", "list_join", (list_of(_A),), STRING, lambda items: _small("".join(map(text, items))), member=True)
_add("join", "list_join_separator", (list_of(_A), STRING), STRING,
     lambda items, separator: _small(separator.join(map(text, items))), member=True)

# Lists and objects


def _range(first: int, last: int) -> list[int]:
    if last - first >= MAX_RANGE:
        raise EvaluationError(f"a range may have at most {MAX_RANGE} numbers")
    return list(range(first, last + 1))


_add("range", "range_int", (INT, INT), list_of(INT), _range)
_add("merge", "merge_maps", (_OBJECT, _OBJECT), _OBJECT, lambda a, b: {**a, **b})
_add("without", "map_without", (_OBJECT, STRING), _OBJECT, lambda m, key: {k: v for k, v in m.items() if k != key})

# Numbers


def _rounded(value: float, digits: int) -> Decimal:
    if not 0 <= digits <= 15:
        raise EvaluationError("the number of digits must be from 0 to 15")
    if not math.isfinite(value) or abs(value) >= 1e15:
        raise EvaluationError(f"{double_text(float(value))} cannot be rounded")
    # Decimal(repr) rounds 2.675 the way people do; the binary value is slightly smaller.
    return Decimal(repr(value)).quantize(Decimal(1).scaleb(-digits), ROUND_HALF_UP)


def _format_number(value: float, digits: int) -> str:
    rounded = _rounded(value, digits)
    return f"{abs(rounded) if rounded == 0 else rounded:f}"


for _number in (DOUBLE, INT):
    _add("round", f"round_{_number.kind}", (_number, INT), DOUBLE, lambda v, digits: float(_rounded(v, digits)))
    _add("formatNumber", f"format_{_number.kind}", (_number, INT), STRING, _format_number)
    _add("abs", f"abs_{_number.kind}", (_number,), _number, abs)

# Dates and times, with patterns such as yyyy-MM-dd HH:mm

_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
           "November", "December"]
_DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
_TOKEN = re.compile(r"'((?:[^']|'')*)'|([A-Za-z])\2*|[^A-Za-z']+")


def _offset(moment: datetime, separator: str = ":") -> str:
    minutes = int((moment.utcoffset() or timedelta()).total_seconds()) // 60
    return f"{'-' if minutes < 0 else '+'}{abs(minutes) // 60:02}{separator}{abs(minutes) % 60:02}" if minutes else "Z"


_WRITE: dict[str, Callable[[datetime], str]] = {
    "yyyy": lambda t: f"{t.year:04}", "yy": lambda t: f"{t.year % 100:02}",
    "MMMM": lambda t: _MONTHS[t.month - 1], "MMM": lambda t: _MONTHS[t.month - 1][:3],
    "MM": lambda t: f"{t.month:02}", "M": lambda t: str(t.month), "dd": lambda t: f"{t.day:02}",
    "d": lambda t: str(t.day), "EEEE": lambda t: _DAYS[t.weekday()], "EEE": lambda t: _DAYS[t.weekday()][:3],
    "HH": lambda t: f"{t.hour:02}", "H": lambda t: str(t.hour), "hh": lambda t: f"{t.hour % 12 or 12:02}",
    "h": lambda t: str(t.hour % 12 or 12), "mm": lambda t: f"{t.minute:02}", "ss": lambda t: f"{t.second:02}",
    "SSS": lambda t: f"{t.microsecond // 1000:03}", "a": lambda t: "AM" if t.hour < 12 else "PM", "XXX": _offset,
    "XX": lambda t: _offset(t, "")}
_READ = {"yyyy": r"(?P<year>\d{4})", "yy": r"(?P<short>\d{2})", "MMMM": f"(?P<name>{'|'.join(_MONTHS)})",
         "MMM": f"(?P<name>{'|'.join(m[:3] for m in _MONTHS)})", "MM": r"(?P<month>\d{2})", "M": r"(?P<month>\d{1,2})",
         "dd": r"(?P<day>\d{2})", "d": r"(?P<day>\d{1,2})", "EEEE": f"(?:{'|'.join(_DAYS)})",
         "EEE": f"(?:{'|'.join(d[:3] for d in _DAYS)})", "HH": r"(?P<hour>\d{2})", "H": r"(?P<hour>\d{1,2})",
         "hh": r"(?P<half>\d{2})", "h": r"(?P<half>\d{1,2})", "mm": r"(?P<minute>\d{2})", "ss": r"(?P<second>\d{2})",
         "SSS": r"(?P<milli>\d{3})", "a": "(?P<noon>AM|PM)", "XXX": r"(?P<offset>Z|[+-]\d{2}:\d{2})",
         "XX": r"(?P<offset>Z|[+-]\d{4})"}


def date_parts(pattern: str) -> list[tuple[bool, str]]:
    """The parts of a pattern: whether each is a date part, and its text."""
    parts, position = [], 0
    for match in _TOKEN.finditer(pattern):
        if match.start() != position:
            break
        position = match.end()
        part = match.group(0)
        if match.group(2):
            if part not in _WRITE:
                raise EvaluationError(f"'{part}' is not a part of a date; use {', '.join(_WRITE)}, and put other "
                                      "letters in single quotes")
            parts.append((True, part))
        else:
            parts.append((False, (match.group(1).replace("''", "'") or "'") if match.group(1) is not None else part))
    if position != len(pattern) or len(pattern) > 200:
        raise EvaluationError(f"the date pattern '{pattern[:60]}' cannot be used")
    return parts


def format_time(moment: Timestamp, pattern: str, zone: str = "UTC") -> str:
    local = moment.local(zone).replace(microsecond=moment.nanos % NANOS // 1000)
    return "".join(_WRITE[part](local) if is_date else part for is_date, part in date_parts(pattern))


def parse_time(source: str, pattern: str, zone: str = "UTC") -> Timestamp:
    expression = "".join(_READ[part] if is_date else re.escape(part) for is_date, part in date_parts(pattern))
    try:
        match = re.fullmatch(expression, source.strip(), re.IGNORECASE)
    except re.error:
        raise EvaluationError(f"the date pattern '{pattern}' uses a part twice") from None
    if match is None:
        raise EvaluationError(f"'{source[:60]}' is not a date like {pattern}")
    found = match.groupdict()

    def number(name: str, default: int = 0) -> int:
        return int(found[name]) if found.get(name) else default

    month = number("month", 1)
    if found.get("name"):
        month = [m[:3].lower() for m in _MONTHS].index(found["name"][:3].lower()) + 1
    hour = number("hour")
    if found.get("half"):
        hour = number("half") % 12 + (12 if (found.get("noon") or "").upper() == "PM" else 0)
    year = number("year", 2000 + number("short") if found.get("short") else 1970)
    try:
        if offset := found.get("offset"):
            minutes = 0 if offset in "Zz" else int(offset[1:3]) * 60 + int(offset[-2:])
            place: Any = timezone(timedelta(minutes=-minutes if offset[0] == "-" else minutes))
        else:
            place = ZoneInfo(zone)
        moment = datetime(year, month, number("day", 1), hour, number("minute"), number("second"), tzinfo=place)
        seconds = (moment - datetime(1970, 1, 1, tzinfo=UTC)) // timedelta(seconds=1)
    except (ValueError, LookupError, OSError, OverflowError):
        raise EvaluationError(f"'{source[:60]}' is not a valid date, or the time zone '{zone}' is unknown") from None
    return Timestamp(seconds * NANOS + number("milli") * 1_000_000)


_add("formatTime", "format_time", (TIMESTAMP, STRING), STRING, format_time)
_add("formatTime", "format_time_zone", (TIMESTAMP, STRING, STRING), STRING, format_time)
_add("parseTime", "parse_time", (STRING, STRING), TIMESTAMP, parse_time)
_add("parseTime", "parse_time_zone", (STRING, STRING, STRING), TIMESTAMP, parse_time)
_add("base64", "text_to_base64", (STRING,), STRING, lambda s: _small(base64.b64encode(s.encode()).decode()))
_add("fromBase64", "base64_to_bytes", (STRING,), BYTES, lambda s: _decode64(s))


def _decode64(source: str) -> bytes:
    try:
        return base64.b64decode(source, validate=True)
    except ValueError:
        raise EvaluationError("the text is not valid Base64") from None
