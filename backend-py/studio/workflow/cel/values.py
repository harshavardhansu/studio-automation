"""Runtime values of CEL that Python has no exact equivalent for, and their text forms."""

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from studio.workflow.cel.syntax import INT_MAX, INT_MIN, Uint

NANOS = 1_000_000_000
_MIN_SECONDS, _MAX_SECONDS = -62_135_596_800, 253_402_300_799  # years 1 to 9999
_MAX_DURATION = 315_576_000_000 * NANOS
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_TIMESTAMP = re.compile(r"(\d{4}-\d\d-\d\d)[Tt](\d\d:\d\d:\d\d)(?:\.(\d{1,9}))?([Zz]|[+-]\d\d:\d\d)", re.ASCII)
_DURATION = re.compile(r"([+-]?)((?:(?:\d+\.?\d*|\.\d+)(?:h|ms|m|s|us|µs|ns))+|0)", re.ASCII)
_DURATION_PART = re.compile(r"(\d+\.?\d*|\.\d+)(h|ms|m|s|us|µs|ns)", re.ASCII)
_UNITS = {"h": 3600 * NANOS, "m": 60 * NANOS, "s": NANOS, "ms": 1_000_000, "us": 1000, "µs": 1000, "ns": 1}
_OFFSET = re.compile(r"([+-]?)(\d\d):(\d\d)", re.ASCII)


class EvaluationError(Exception):
    """An expression failed on the values it was given."""


@dataclass(frozen=True, order=True, slots=True)
class Timestamp:
    nanos: int

    def __post_init__(self) -> None:
        if not _MIN_SECONDS <= self.nanos // NANOS <= _MAX_SECONDS:
            raise EvaluationError("timestamp is out of range")

    @staticmethod
    def parse(text: str) -> "Timestamp":
        match = _TIMESTAMP.fullmatch(text)
        try:
            if not match:
                raise ValueError
            day, time, fraction, zone = match.groups()
            moment = datetime.fromisoformat(f"{day}T{time}{'+00:00' if zone in 'Zz' else zone}")
            seconds = (moment - _EPOCH) // timedelta(seconds=1)
        except (ValueError, OverflowError) as e:
            raise EvaluationError(f"Text '{text}' could not be parsed as a timestamp such as "
                                  "2026-01-31T08:00:00Z") from e
        return Timestamp(seconds * NANOS + int((fraction or "").ljust(9, "0")))

    def local(self, zone: str | None) -> datetime:
        moment = _EPOCH + timedelta(seconds=self.nanos // NANOS)
        try:
            if zone is None:
                return moment
            if match := _OFFSET.fullmatch(zone):
                offset = timedelta(hours=int(match[2]), minutes=int(match[3]))
                return moment.astimezone(timezone(-offset if match[1] == "-" else offset))
            return moment.astimezone(ZoneInfo(zone))
        except (LookupError, ValueError, OSError, OverflowError) as e:
            raise EvaluationError(f"Unknown time-zone ID: {zone}") from e

    def __str__(self) -> str:
        moment = _EPOCH + timedelta(seconds=self.nanos // NANOS)
        day = date.isoformat(moment.date())
        return f"{day}T{moment:%H:%M:%S}{_fraction(self.nanos % NANOS)}Z"


@dataclass(frozen=True, order=True, slots=True)
class Duration:
    nanos: int

    def __post_init__(self) -> None:
        if abs(self.nanos) > _MAX_DURATION:
            raise EvaluationError("duration is out of range")

    @staticmethod
    def parse(text: str) -> "Duration":
        match = _DURATION.fullmatch(text)
        if not match:
            raise EvaluationError("invalid duration format")
        total = sum((Decimal(n) * _UNITS[unit] for n, unit in _DURATION_PART.findall(match[2])), Decimal(0))
        return Duration(-int(total) if match[1] == "-" else int(total))

    def whole(self, unit_nanos: int) -> int:
        """The number of whole units, rounded towards zero."""
        return -(-self.nanos // unit_nanos) if self.nanos < 0 else self.nanos // unit_nanos

    def __str__(self) -> str:
        seconds, nanos = divmod(abs(self.nanos), NANOS)
        return f"{'-' if self.nanos < 0 else ''}{seconds}{_fraction(nanos)}s"

    def iso(self) -> str:
        """ISO-8601, as Java prints durations: PT1H30M."""
        if not self.nanos:
            return "PT0S"
        sign = "-" if self.nanos < 0 else ""
        seconds, nanos = divmod(abs(self.nanos), NANOS)
        hours, minutes, seconds = seconds // 3600, seconds % 3600 // 60, seconds % 60
        text = "PT" + (f"{sign}{hours}H" if hours else "") + (f"{sign}{minutes}M" if minutes else "")
        if seconds or nanos:
            fraction = f".{nanos:09d}".rstrip("0") if nanos else ""
            text += f"{sign}{seconds}{fraction}S"
        return text


@dataclass(frozen=True, slots=True)
class TypeValue:
    """The result of ``type(x)`` and of type names such as ``int``."""

    name: str


@dataclass(frozen=True, slots=True)
class BoolKey:
    """A boolean map key. Python would otherwise treat ``true`` and ``1`` as the same key."""

    value: bool


def _fraction(nanos: int) -> str:
    if not nanos:
        return ""
    digits = f"{nanos:09d}"
    return "." + (digits[:3] if digits.endswith("000000") else digits[:6] if digits.endswith("000") else digits)


def double_text(value: float) -> str:
    """Shortest text that reads back to the same number, in Java's notation: 2.0, 1.0E10, 1.0E-4."""
    if value != value:
        return "NaN"
    if value in (float("inf"), float("-inf")):
        return "Infinity" if value > 0 else "-Infinity"
    if value == 0 or 1e-3 <= abs(value) < 1e7:
        return format(Decimal(repr(value)), "f")
    sign, digits, exponent = Decimal(repr(value)).as_tuple()
    assert isinstance(exponent, int)
    text = "".join(map(str, digits))
    power = exponent + len(text) - 1
    return f"{'-' if sign else ''}{text[0]}.{text[1:].rstrip('0') or '0'}E{power}"


def kind_of(value: Any) -> str:
    """The CEL type name of a runtime value."""
    match value:
        case None:
            return "null_type"
        case bool():
            return "bool"
        case Uint():
            return "uint"
        case int():
            return "int"
        case float():
            return "double"
        case str():
            return "string"
        case list():
            return "list"
        case dict():
            return "map"
        case bytes():
            return "bytes"
        case Timestamp():
            return "google.protobuf.Timestamp"
        case Duration():
            return "google.protobuf.Duration"
    return "type"


_NUMBERS = ("int", "uint", "double")


def equal(a: Any, b: Any) -> bool:
    """CEL equality: numbers compare by value across types; values of different types are not equal."""
    left, right = kind_of(a), kind_of(b)
    if left != right:
        return left in _NUMBERS and right in _NUMBERS and bool(a == b)
    if left == "list":
        return len(a) == len(b) and all(map(equal, a, b))
    if left == "map":
        return len(a) == len(b) and all(k in b and equal(v, b[k]) for k, v in a.items())
    return bool(a == b)


def checked(value: int, unsigned: bool) -> int:
    if unsigned:
        if not 0 <= value <= 2**64 - 1:
            raise EvaluationError("ulong overflow")
        return Uint(value)
    if not INT_MIN <= value <= INT_MAX:
        raise EvaluationError("long overflow")
    return value
