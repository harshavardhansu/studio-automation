"""Plain workflow values (None, str, int, float, bool, list, dict with text keys), their types and text forms."""

import base64
import math
from enum import StrEnum
from typing import Annotated, Any

from pydantic import ConfigDict, PlainSerializer
from pydantic.alias_generators import to_camel

from studio.workflow.cel.functions import key_value
from studio.workflow.cel.syntax import INT_MAX, INT_MIN
from studio.workflow.cel.types import BOOL, DOUBLE, DYN, INT, STRING, Type, list_of, map_of
from studio.workflow.cel.values import Duration, Timestamp, TypeValue, double_text

# API responses write the fields of result classes in camelCase.
JSON_FIELDS = ConfigDict(alias_generator=to_camel)


def json_safe(value: Any) -> Any:
    """JSON has no NaN or infinity (a division by zero can produce them); they are written as text."""
    match value:
        case float() if not math.isfinite(value):
            return double_text(value)
        case list():
            return [json_safe(item) for item in value]
        case dict():
            return {key: json_safe(item) for key, item in value.items()}
    return value


JsonObject = Annotated[dict[str, Any], PlainSerializer(json_safe)]


def normalize(value: Any) -> Any:
    """A plain copy of a JSON value. Raises ValueError for numbers the platform cannot represent."""
    match value:
        case None | str() | bool():
            return value
        case int():
            if not INT_MIN <= value <= INT_MAX:
                raise ValueError(f"integer {value} is out of range")
            return value
        case float():
            if not math.isfinite(value):
                raise ValueError(f"number {value} is out of range")
            return value
        case list() | tuple():
            return [normalize(item) for item in value]
        case dict():
            return {str(k): normalize(v) for k, v in value.items()}
    raise ValueError(f"{type(value).__name__} is not a workflow value")


def from_cel(value: Any) -> Any:
    """CEL result to plain. Timestamps and durations become ISO-8601 text, bytes Base64."""
    match value:
        case None | str() | bool() | float():
            return value
        case int():
            return int(value)
        case list():
            return [from_cel(item) for item in value]
        case dict():
            return {java_text(from_cel(key_value(k))): from_cel(v) for k, v in value.items()}
        case Timestamp():
            return str(value)
        case Duration():
            return value.iso()
        case bytes():
            return base64.b64encode(value).decode()
        case TypeValue():
            return value.name
    raise TypeError(f"unexpected expression result {value!r}")


def describe_type(value: Any) -> str:
    match value:
        case None:
            return "null"
        case str():
            return "a string"
        case bool():
            return "a boolean"
        case int():
            return "an integer"
        case float():
            return "a number"
        case list():
            return "a list"
        case dict():
            return "an object"
    return type(value).__name__


def java_text(value: Any) -> str:
    """The value as the platform shows it in messages and step details: ``[1, 2.0]``, ``{a=true}``."""
    match value:
        case None:
            return "null"
        case str():
            return str(value)
        case bool():
            return "true" if value else "false"
        case float():
            return double_text(value)
        case list() | tuple():
            return "[" + ", ".join(map(java_text, value)) + "]"
        case dict():
            return "{" + ", ".join(f"{java_text(k)}={java_text(v)}" for k, v in value.items()) + "}"
    return str(value)


class DataType(StrEnum):
    """Data types of workflow arguments, variables and parameters."""

    STRING = "STRING"
    INTEGER = "INTEGER"
    NUMBER = "NUMBER"
    BOOLEAN = "BOOLEAN"
    LIST = "LIST"
    OBJECT = "OBJECT"
    ANY = "ANY"

    @property
    def cel_type(self) -> Type:
        return _CEL_TYPES[self]

    def accepts_static(self, found: Type) -> bool:
        """Whether an expression of this static type can be stored. Dynamic ones are checked at run time."""
        if self is DataType.ANY or found.kind == "dyn":
            return True
        return found.kind == self.cel_type.kind or (self is DataType.NUMBER and found.kind == "int")

    def default_value(self) -> Any:
        """The value a variable of this type holds before anything is assigned to it."""
        match self:
            case DataType.STRING:
                return ""
            case DataType.INTEGER:
                return 0
            case DataType.NUMBER:
                return 0.0
            case DataType.BOOLEAN:
                return False
            case DataType.LIST:
                return []
            case DataType.OBJECT:
                return {}
            case DataType.ANY:
                return None

    def coerce(self, value: Any) -> Any:
        """The value as this type, widening integers to numbers. Raises ValueError with a user-facing message."""
        if self is DataType.ANY:
            return value
        integer = isinstance(value, int) and not isinstance(value, bool)
        if self is DataType.NUMBER and integer:
            return float(value)
        fits = integer if self is DataType.INTEGER else isinstance(value, _PYTHON_TYPES[self])
        if not fits:
            raise ValueError(f"expected {self.describe()} but got {describe_type(value)}")
        return value

    def describe(self) -> str:
        return _DESCRIPTIONS[self]


_CEL_TYPES = {
    DataType.STRING: STRING, DataType.INTEGER: INT, DataType.NUMBER: DOUBLE, DataType.BOOLEAN: BOOL,
    DataType.LIST: list_of(DYN), DataType.OBJECT: map_of(STRING, DYN), DataType.ANY: DYN}
_PYTHON_TYPES: dict[DataType, type] = {
    DataType.STRING: str, DataType.INTEGER: int, DataType.NUMBER: float, DataType.BOOLEAN: bool, DataType.LIST: list,
    DataType.OBJECT: dict}
_DESCRIPTIONS = {
    DataType.STRING: "a string", DataType.INTEGER: "an integer", DataType.NUMBER: "a number",
    DataType.BOOLEAN: "a boolean", DataType.LIST: "a list", DataType.OBJECT: "an object", DataType.ANY: "any value"}
