"""Base classes and field types for API requests and responses. JSON uses camelCase names."""

import re
from datetime import UTC, datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, PlainSerializer
from pydantic.alias_generators import to_camel

MAX_PAGE_SIZE = 200


class ApiModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class Page[T](ApiModel):
    """One page of a collection. ``page`` is zero-based."""

    items: list[T]
    page: int
    size: int
    total_items: int


def safe_paging(page: int, size: int) -> tuple[int, int]:
    """Clamps client-supplied paging values to safe bounds."""
    return max(page, 0), min(max(size, 1), MAX_PAGE_SIZE)


def _not_blank(value: str) -> str:
    if not value.strip():
        raise ValueError("must not be blank")
    return value


def _email(value: str) -> str:
    if not re.fullmatch(r"[^@\s]+@[^@\s]+", value):
        raise ValueError("must be a well-formed email address")
    return value


def iso_instant(value: datetime) -> str:
    """ISO-8601 in UTC with 0, 3 or 6 fraction digits, as Java's ``Instant`` prints it."""
    utc = value.astimezone(UTC)
    text = utc.strftime("%Y-%m-%dT%H:%M:%S")
    if utc.microsecond:
        fraction = f"{utc.microsecond:06d}"
        text += "." + (fraction[:3] if fraction.endswith("000") else fraction)
    return text + "Z"


NotBlank = Annotated[str, AfterValidator(_not_blank)]
Email = Annotated[str, AfterValidator(_not_blank), AfterValidator(_email)]
Timestamp = Annotated[datetime, PlainSerializer(iso_instant, return_type=str)]
