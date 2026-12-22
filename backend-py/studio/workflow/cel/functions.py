"""The CEL standard library: every operator and function, its accepted types and its implementation."""

import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import re2

from studio.workflow.cel.syntax import INT_MAX, INT_MIN, UINT_MAX, Uint
from studio.workflow.cel.types import (
    BOOL,
    BYTES,
    DOUBLE,
    DURATION,
    DYN,
    INT,
    STRING,
    TIMESTAMP,
    UINT,
    Type,
    list_of,
    map_of,
    param,
    type_of,
)
from studio.workflow.cel.values import (
    NANOS,
    BoolKey,
    Duration,
    EvaluationError,
    Timestamp,
    TypeValue,
    checked,
    double_text,
    equal,
    kind_of,
)

A, B = param("A"), param("B")


@dataclass(frozen=True, slots=True)
class Overload:
    id: str
    args: tuple[Type, ...]
    result: Type
    apply: Callable[..., Any]
    member: bool = False

    def accepts(self, kinds: list[str]) -> bool:
        return len(kinds) == len(self.args) and all(
            wanted.kind in ("param", "dyn", kind) for wanted, kind in zip(self.args, kinds, strict=True))


FUNCTIONS: dict[str, list[Overload]] = {}


def _add(function: str, name: str, args: tuple[Type, ...], result: Type, apply: Callable[..., Any],
         member: bool = False) -> None:
    FUNCTIONS.setdefault(function, []).append(Overload(name, args, result, apply, member))


def signature(overloads: list[Overload]) -> str:
    """The accepted argument types, as shown in error messages: ``(int, int),(list(%A0), list(%A0))``."""
    numbers: dict[str, int] = {}

    def show(t: Type, overload: str) -> str:
        if t.kind == "param":
            return f"%{t.name}{numbers.setdefault(f'{overload}/{t.name}', len(numbers))}"
        return f"{t.kind}({', '.join(show(p, overload) for p in t.params)})" if t.params else str(t)

    return ",".join(call_text([show(t, o.id) for t in o.args], o.member) for o in overloads)


def call_text(types: list[str], member: bool) -> str:
    return f"{types[0]}.({', '.join(types[1:])})" if member else f"({', '.join(types)})"


# Arithmetic

def _divide(a: float, b: float) -> float:
    if b:
        return a / b
    if a == 0 or a != a or b != b:
        return math.nan
    return math.copysign(math.inf, a) * math.copysign(1.0, b)


def _multiply(a: float, b: float) -> float:
    return a * b


def _quotient(a: int, b: int) -> int:
    if not b:
        raise EvaluationError("/ by zero")
    q = abs(a) // abs(b)
    return -q if (a < 0) != (b < 0) else q


def _remainder(a: int, b: int) -> int:
    return a - b * _quotient(a, b)


def _whole(op: Callable[[int, int], int], unsigned: bool) -> Callable[[int, int], int]:
    return lambda a, b: checked(op(int(a), int(b)), unsigned)


_ARITHMETIC: list[tuple[str, str, Callable[[int, int], int], Callable[[float, float], float] | None]] = [
    ("_+_", "add", lambda a, b: a + b, lambda a, b: a + b),
    ("_-_", "subtract", lambda a, b: a - b, lambda a, b: a - b),
    ("_*_", "multiply", lambda a, b: a * b, _multiply),
    ("_/_", "divide", _quotient, _divide),
    ("_%_", "modulo", _remainder, None),
]
for _name, _id, _int, _double in _ARITHMETIC:
    _add(_name, f"{_id}_int64", (INT, INT), INT, _whole(_int, False))
    _add(_name, f"{_id}_uint64", (UINT, UINT), UINT, _whole(_int, True))
    if _double:
        _add(_name, f"{_id}_double", (DOUBLE, DOUBLE), DOUBLE, _double)
_add("_+_", "add_string", (STRING, STRING), STRING, lambda a, b: a + b)
_add("_+_", "add_bytes", (BYTES, BYTES), BYTES, lambda a, b: a + b)
_add("_+_", "add_list", (list_of(A), list_of(A)), list_of(A), lambda a, b: a + b)
_add("_+_", "add_timestamp_duration", (TIMESTAMP, DURATION), TIMESTAMP, lambda a, b: Timestamp(a.nanos + b.nanos))
_add("_+_", "add_duration_timestamp", (DURATION, TIMESTAMP), TIMESTAMP, lambda a, b: Timestamp(a.nanos + b.nanos))
_add("_+_", "add_duration_duration", (DURATION, DURATION), DURATION, lambda a, b: Duration(a.nanos + b.nanos))
_add("_-_", "subtract_timestamp_timestamp", (TIMESTAMP, TIMESTAMP), DURATION, lambda a, b: Duration(a.nanos - b.nanos))
_add("_-_", "subtract_timestamp_duration", (TIMESTAMP, DURATION), TIMESTAMP, lambda a, b: Timestamp(a.nanos - b.nanos))
_add("_-_", "subtract_duration_duration", (DURATION, DURATION), DURATION, lambda a, b: Duration(a.nanos - b.nanos))
_add("-_", "negate_int64", (INT,), INT, lambda a: checked(-a, False))
_add("-_", "negate_double", (DOUBLE,), DOUBLE, lambda a: -a)
_add("!_", "logical_not", (BOOL,), BOOL, lambda a: not a)

# Comparison

_add("_==_", "equals", (A, A), BOOL, equal)
_add("_!=_", "not_equals", (A, A), BOOL, lambda a, b: not equal(a, b))
_COMPARABLE = [(BOOL, BOOL), (INT, INT), (UINT, UINT), (DOUBLE, DOUBLE), (STRING, STRING), (BYTES, BYTES),
               (TIMESTAMP, TIMESTAMP), (DURATION, DURATION), (INT, UINT), (UINT, INT), (INT, DOUBLE), (DOUBLE, INT),
               (UINT, DOUBLE), (DOUBLE, UINT)]
_ORDER: dict[str, tuple[str, Callable[[Any, Any], bool]]] = {
    "_<_": ("less", lambda a, b: a < b), "_<=_": ("less_equals", lambda a, b: a <= b),
    "_>_": ("greater", lambda a, b: a > b), "_>=_": ("greater_equals", lambda a, b: a >= b)}
for _name, (_id, _compare) in _ORDER.items():
    for _left, _right in _COMPARABLE:
        _add(_name, f"{_id}_{_left.kind}_{_right.kind}", (_left, _right), BOOL, _compare)

# Collections


def map_key(value: Any) -> Any:
    """The form in which a value is used as a key of a Python dict."""
    if isinstance(value, bool):
        return BoolKey(value)
    if isinstance(value, list | dict) or value is None:
        raise EvaluationError("Map keys must be text, numbers or booleans")
    return value


def key_value(key: Any) -> Any:
    return key.value if isinstance(key, BoolKey) else key


def field(target: Any, name: str) -> Any:
    if not isinstance(target, dict):
        raise EvaluationError(f"Error resolving field '{name}'. "
                              "Field selections must be performed on messages or maps.")
    if name not in target:
        raise EvaluationError(f"key '{name}' is not present in map.")
    return target[name]


def _in_map(value: Any, entries: dict[Any, Any]) -> bool:
    return kind_of(value) not in ("null_type", "list", "map") and map_key(value) in entries


def _item(items: list[Any], index: int) -> Any:
    if not 0 <= index < len(items):
        raise EvaluationError(f"Index out of bounds: {index}")
    return items[index]


def _entry(entries: dict[Any, Any], key: Any) -> Any:
    found = map_key(key)
    if found not in entries:
        raise EvaluationError(f"key '{key}' is not present in map.")
    return entries[found]


_add("_[_]", "index_list", (list_of(A), INT), A, _item)
_add("_[_]", "index_map", (map_of(A, B), A), B, _entry)
_add("@in", "in_list", (A, list_of(A)), BOOL, lambda a, items: any(equal(a, item) for item in items))
_add("@in", "in_map", (A, map_of(A, B)), BOOL, _in_map)
for _member in (False, True):
    for _type, _id in ((STRING, "string"), (BYTES, "bytes"), (list_of(A), "list"), (map_of(A, B), "map")):
        _add("size", f"{_id}_size" if _member else f"size_{_id}", (_type,), INT, len, _member)

# Conversions


def _to_int(value: float) -> int:
    if not -(2.0**63) <= value < 2.0**63:
        raise EvaluationError("double is out of range for int")
    return int(value)


def _to_uint(value: float) -> int:
    if not 0 <= value < 2.0**64:
        raise EvaluationError("double out of uint range")
    return Uint(int(value))


def _int_to_uint(value: int) -> int:
    if value < 0:
        raise EvaluationError("int out of uint range")
    return Uint(value)


def _parse_whole(text: str, unsigned: bool) -> int:
    low, high = (0, UINT_MAX) if unsigned else (INT_MIN, INT_MAX)
    if not re.fullmatch(r"[+-]?[0-9]{1,40}", text) or not low <= int(text) <= high:
        raise EvaluationError(f'For input string: "{text}"')
    return Uint(int(text)) if unsigned else int(text)


def _parse_double(text: str) -> float:
    stripped = text.strip()
    if re.fullmatch(r"[+-]?(NaN|Infinity|(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)", stripped):
        return float(stripped)
    raise EvaluationError(f'For input string: "{text}"')


def _parse_bool(text: str) -> bool:
    if text in ("true", "TRUE", "True", "t", "1"):
        return True
    if text in ("false", "FALSE", "False", "f", "0"):
        return False
    raise EvaluationError(f"Type conversion error from 'string' to 'bool': [{text}]")


def _decode(value: bytes) -> str:
    try:
        return value.decode()
    except UnicodeDecodeError as e:
        raise EvaluationError("invalid UTF-8 in bytes, cannot convert to string") from e


def _encode(text: str) -> bytes:
    return text.encode("utf-8", "surrogatepass")


_CONVERSIONS: dict[Type, list[tuple[Type, Callable[[Any], Any]]]] = {
    INT: [(INT, int), (UINT, lambda v: checked(int(v), False)), (DOUBLE, _to_int),
          (STRING, lambda v: _parse_whole(v, False)), (TIMESTAMP, lambda v: v.nanos // NANOS)],
    UINT: [(UINT, Uint), (INT, _int_to_uint), (DOUBLE, _to_uint), (STRING, lambda v: _parse_whole(v, True))],
    DOUBLE: [(DOUBLE, float), (INT, float), (UINT, float), (STRING, _parse_double)],
    STRING: [(STRING, str), (INT, str), (UINT, lambda v: str(int(v))), (DOUBLE, double_text),
             (BOOL, lambda v: "true" if v else "false"), (BYTES, _decode), (TIMESTAMP, str), (DURATION, str)],
    BOOL: [(BOOL, bool), (STRING, _parse_bool)],
    BYTES: [(BYTES, bytes), (STRING, _encode)],
    TIMESTAMP: [(STRING, Timestamp.parse), (TIMESTAMP, lambda v: v), (INT, lambda v: Timestamp(v * NANOS))],
    DURATION: [(STRING, Duration.parse), (DURATION, lambda v: v)],
}
for _target, _sources in _CONVERSIONS.items():
    _function = _target.kind.removeprefix("google.protobuf.").lower()
    for _source, _apply in _sources:
        _add(_function, f"{_source.kind}_to_{_function}", (_source,), _target, _apply)
_add("dyn", "to_dyn", (A,), DYN, lambda v: v)
_add("type", "type", (A,), type_of(A), lambda v: TypeValue(kind_of(v)))

# Text


def _matches(text: str, pattern: str) -> bool:
    # RE2 runs in linear time, so no pattern can hang the server.
    options = re2.Options()
    options.log_errors = False
    try:
        return re2.search(pattern, text, options) is not None
    except re2.error as e:
        reason = e.args[0].decode("utf-8", "replace") if e.args and isinstance(e.args[0], bytes) else str(e)
        raise EvaluationError(f"error parsing regexp: {reason}") from e


_add("matches", "matches", (STRING, STRING), BOOL, _matches)
_add("matches", "matches_string", (STRING, STRING), BOOL, _matches, member=True)
_add("contains", "contains_string", (STRING, STRING), BOOL, lambda s, part: part in s, member=True)
_add("startsWith", "starts_with_string", (STRING, STRING), BOOL, lambda s, start: s.startswith(start), member=True)
_add("endsWith", "ends_with_string", (STRING, STRING), BOOL, lambda s, end: s.endswith(end), member=True)

# Dates and times

_PARTS: dict[str, Callable[[Any], int]] = {
    "getFullYear": lambda t: t.year,
    "getMonth": lambda t: t.month - 1,
    "getDayOfYear": lambda t: t.timetuple().tm_yday - 1,
    "getDayOfMonth": lambda t: t.day - 1,
    "getDate": lambda t: t.day,
    "getDayOfWeek": lambda t: t.isoweekday() % 7,
    "getHours": lambda t: t.hour,
    "getMinutes": lambda t: t.minute,
    "getSeconds": lambda t: t.second,
}


def _part(read: Callable[[Any], int]) -> Callable[..., int]:
    return lambda t, zone=None: read(t.local(zone))


for _name, _read in _PARTS.items():
    _add(_name, f"timestamp_{_name}", (TIMESTAMP,), INT, _part(_read), member=True)
    _add(_name, f"timestamp_{_name}_with_tz", (TIMESTAMP, STRING), INT, _part(_read), member=True)


def _milliseconds(t: Timestamp, zone: str | None = None) -> int:
    t.local(zone)
    return t.nanos % NANOS // 1_000_000


_add("getMilliseconds", "timestamp_milliseconds", (TIMESTAMP,), INT, _milliseconds, member=True)
_add("getMilliseconds", "timestamp_milliseconds_tz", (TIMESTAMP, STRING), INT, _milliseconds, member=True)
_add("getHours", "duration_hours", (DURATION,), INT, lambda d: d.whole(3600 * NANOS), member=True)
_add("getMinutes", "duration_minutes", (DURATION,), INT, lambda d: d.whole(60 * NANOS), member=True)
_add("getSeconds", "duration_seconds", (DURATION,), INT, lambda d: d.whole(NANOS), member=True)
# The fraction of the second only, as in the Java engine.
_add("getMilliseconds", "duration_milliseconds", (DURATION,), INT,
     lambda d: int(math.fmod(d.whole(1_000_000), 1000)), member=True)
