"""Kinds of documents: what to look for, and when a reading is good enough."""

import re
from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field

from studio.identity import AccessControl, CurrentUserProvider, Permission
from studio.shared.audit import AuditPublisher
from studio.shared.context import TenantContext
from studio.shared.db import Database, Row
from studio.shared.errors import bad_request, conflict, not_found, stale_version
from studio.shared.models import ApiModel, NotBlank, Timestamp
from studio.workflow import DataType, ExpressionError, compile_expression, to_json

Name = Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")]
Label = Annotated[NotBlank, Field(max_length=100)]
Caption = Annotated[NotBlank, Field(max_length=100)]
ValueType = Literal["STRING", "NUMBER", "DATE"]
RULE_SCOPE = {"fields": DataType.OBJECT, "tables": DataType.OBJECT, "reference": DataType.OBJECT}


class ValueSpec(ApiModel):
    """``captions``: the words beside or above the value. ``pattern``: a regular expression for the value;
    its first group is taken if it has one. ``description``: for the language model."""

    name: Name
    label: Label
    type: ValueType = "STRING"
    required: bool = False
    captions: Annotated[list[Caption], Field(max_length=20)] = Field(default_factory=list)
    pattern: Annotated[str, Field(max_length=200)] = ""
    description: Annotated[str, Field(max_length=500)] = ""


class ColumnSpec(ApiModel):
    name: Name
    heading: Caption
    type: ValueType = "STRING"


class TableSpec(ApiModel):
    """``until``: captions of the line after the last row, for example Total."""

    name: Name
    label: Label
    required: bool = False
    columns: Annotated[list[ColumnSpec], Field(min_length=1, max_length=20)]
    until: Annotated[list[Caption], Field(max_length=20)] = Field(default_factory=list)


class RuleSpec(ApiModel):
    """``check``: an expression over ``fields``, ``tables`` and ``reference`` that must be true."""

    check: Annotated[NotBlank, Field(max_length=2000)]
    message: Annotated[NotBlank, Field(max_length=300)]


class KindDefinition(ApiModel):
    """``acceptAt``: the lowest confidence that needs no person. ``aiConnection``: the language model to
    ask for values the rules do not find; empty for none."""

    keywords: Annotated[list[Caption], Field(max_length=50)] = Field(default_factory=list)
    decimal_separator: Literal[".", ","] = "."
    date_order: Literal["DMY", "MDY", "YMD"] = "DMY"
    fields: Annotated[list[ValueSpec], Field(max_length=60)] = Field(default_factory=list)
    tables: Annotated[list[TableSpec], Field(max_length=5)] = Field(default_factory=list)
    rules: Annotated[list[RuleSpec], Field(max_length=30)] = Field(default_factory=list)
    ai_connection: Annotated[str, Field(pattern=r"^([A-Za-z_][A-Za-z0-9_]{0,63})?$")] = ""
    accept_at: Annotated[float, Field(ge=0, le=1)] = 0.8


class KindInput(ApiModel):
    """``key`` cannot change later: workflows use it."""

    key: Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{0,39}$")]
    name: Label
    definition: KindDefinition


class KindUpdate(ApiModel):
    kind: KindInput
    version: int


class KindView(ApiModel):
    id: UUID
    key: str
    name: str
    definition: KindDefinition
    created_at: Timestamp
    updated_at: Timestamp
    version: int


class FieldAccuracy(ApiModel):
    """How often reviewers left the machine's value as it was."""

    name: str
    checked: int
    unchanged: int


class KindAccuracy(ApiModel):
    """Measured on documents that a person checked and accepted, newest 500. ``acceptedWithoutReview``
    counts documents nobody looked at: nothing is known about their accuracy."""

    checked: int
    accepted_without_review: int
    fields: list[FieldAccuracy]


_SELECT = "select id, key, name, definition, created_at, updated_at, version from document_type where tenant_id = :t"


class KindService:
    def __init__(self, db: Database, clock: Callable[[], datetime], access: AccessControl,
                 current_user: CurrentUserProvider, audit: AuditPublisher) -> None:
        self._db = db
        self._now = clock
        self._access = access
        self._current_user = current_user
        self._audit = audit

    def all(self) -> list[KindView]:
        """Every member may see the kinds: they describe forms, not contents."""
        self._current_user.get()
        return [KindView(**r) for r in self._db.all(_SELECT + " order by name, key", t=TenantContext.require())]

    def get(self, kind_id: UUID) -> KindView:
        self._current_user.get()
        return KindView(**self._row(kind_id))

    def create(self, r: KindInput) -> KindView:
        with self._db.tx():
            self._access.require(Permission.DOCUMENT_DESIGN)
            user, t = self._current_user.get(), TenantContext.require()
            _check(r.definition)
            if self._db.scalar("select exists (select 1 from document_type where tenant_id = :t and key = :k)", t=t,
                               k=r.key):
                raise conflict(f"A document type '{r.key}' already exists.")
            kind_id = self._db.scalar("""
                insert into document_type (tenant_id, key, name, definition, updated_by, created_at, updated_at)
                values (:t, :k, :n, cast(:d as jsonb), :u, :now, :now) returning id""", t=t, k=r.key,
                                      n=r.name.strip(), d=_stored(r.definition), u=user.id, now=self._now())
            self._audit.record(user.actor, "DOCUMENT_TYPE_CREATED", "documentType", kind_id, {"key": r.key})
            return self.get(kind_id)

    def update(self, kind_id: UUID, r: KindInput, version: int) -> KindView:
        with self._db.tx():
            self._access.require(Permission.DOCUMENT_DESIGN)
            user, before = self._current_user.get(), self._row(kind_id)
            if r.key != before["key"]:
                raise bad_request("The key of a document type cannot change, because workflows use it.")
            _check(r.definition)
            if not self._db.execute("""
                    update document_type set name = :n, definition = cast(:d as jsonb), updated_by = :u,
                           updated_at = :now, version = version + 1
                     where tenant_id = :t and id = :id and version = :v""", n=r.name.strip(), d=_stored(r.definition),
                                    u=user.id, now=self._now(), t=TenantContext.require(), id=kind_id, v=version):
                raise stale_version("The document type")
            self._audit.record(user.actor, "DOCUMENT_TYPE_UPDATED", "documentType", kind_id, {"key": r.key})
            return self.get(kind_id)

    def delete(self, kind_id: UUID) -> None:
        with self._db.tx():
            self._access.require(Permission.DOCUMENT_DESIGN)
            user, row = self._current_user.get(), self._row(kind_id)
            self._db.execute("delete from document_type where tenant_id = :t and id = :id", t=TenantContext.require(),
                             id=kind_id)
            self._audit.record(user.actor, "DOCUMENT_TYPE_DELETED", "documentType", kind_id, {"key": row["key"]})

    def accuracy(self, kind_id: UUID) -> KindAccuracy:
        self._access.require(Permission.DOCUMENT_DESIGN)
        t, row = TenantContext.require(), self._row(kind_id)
        checked = self._db.all("""
            select data, changes from document_reading
             where tenant_id = :t and type_key = :k and source = 'PERSON' and decision = 'ACCEPTED'
             order by created_at desc limit 500""", t=t, k=row["key"])
        alone = self._db.scalar("""
            select count(*) from document_reading
             where tenant_id = :t and type_key = :k and source = 'MACHINE' and decision = 'ACCEPTED'""", t=t,
                                k=row["key"])
        fields = []
        for spec in row["definition"]["fields"]:
            name = spec["name"]
            seen = [r for r in checked if name in r["data"]["fields"]]
            changed = sum(any(c["field"] == name for c in r["changes"]) for r in seen)
            fields.append(FieldAccuracy(name=name, checked=len(seen), unchanged=len(seen) - changed))
        return KindAccuracy(checked=len(checked), accepted_without_review=alone, fields=fields)

    def _row(self, kind_id: UUID) -> Row:
        row = self._db.optional(_SELECT + " and id = :id", t=TenantContext.require(), id=kind_id)
        if row is None:
            raise not_found("Document type")
        return row


def _stored(definition: KindDefinition) -> str:
    return to_json(definition.model_dump(by_alias=True))


def _check(d: KindDefinition) -> None:
    names = [f.name for f in d.fields] + [t.name for t in d.tables]
    if not names:
        raise bad_request("A document type needs at least one field or table.")
    if repeated := {n for n in names if names.count(n) > 1}:
        raise bad_request(f"The name '{sorted(repeated)[0]}' is used twice.")
    for table in d.tables:
        columns = [c.name for c in table.columns]
        if len(set(columns)) < len(columns):
            raise bad_request(f"Two columns of '{table.label}' have the same name.")
    for f in d.fields:
        if not f.captions and not f.pattern and not d.ai_connection:
            raise bad_request(f"'{f.label}' needs captions, a pattern or a language model, or it can never be found.")
        try:
            re.compile(f.pattern)
        except re.error as e:
            raise bad_request(f"The pattern of '{f.label}' is not valid: {e}.") from None
    for rule in d.rules:
        try:
            result = compile_expression(rule.check, RULE_SCOPE).result_type
        except ExpressionError as e:
            raise bad_request(f"The rule '{rule.message}' is not valid: {e}") from None
        if not DataType.BOOLEAN.accepts_static(result):
            raise bad_request(f"The rule '{rule.message}' must be a condition that is true or false.")
