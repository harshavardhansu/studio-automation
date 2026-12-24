"""Documents: files, readings and decisions. Implements ``DocumentDirectory`` for the engine."""

import base64
import binascii
import difflib
import hashlib
from collections.abc import Callable
from datetime import datetime
from typing import Any
from uuid import UUID

from studio.documents.api import Decision, MachineReading
from studio.documents.internal.checks import Problem, corrected, merge, problems, same
from studio.identity import AccessControl, CurrentUserProvider, Permission
from studio.shared.audit import Actor, AuditPublisher
from studio.shared.context import TenantContext
from studio.shared.db import Database, Row
from studio.shared.errors import bad_request, conflict, not_found
from studio.shared.models import ApiModel, Page, Timestamp, safe_paging
from studio.workflow import json_safe, to_json

MAX_BYTES = 20 * 1024 * 1024
_SIGNATURES = {b"%PDF-": "application/pdf", b"\x89PNG\r\n\x1a\n": "image/png", b"\xff\xd8\xff": "image/jpeg",
               b"II*\x00": "image/tiff", b"MM\x00*": "image/tiff"}
_ENGINE = Actor(None, "engine")


class DocumentView(ApiModel):
    id: UUID
    workspace_id: UUID
    name: str
    media_type: str
    size_bytes: int
    sha256: str
    status: str
    type_key: str | None
    execution_id: UUID | None
    created_by: str
    created_at: Timestamp
    updated_at: Timestamp


class ReadingView(ApiModel):
    """``source``: MACHINE or PERSON. ``decision`` is empty while a person has not decided yet."""

    number: int
    source: str
    execution_id: UUID
    worker_task_id: UUID | None
    type_key: str
    type_version: int
    data: dict[str, Any]
    problems: list[Problem]
    changes: list[dict[str, Any]]
    decision: str | None
    comment: str
    created_by: str
    created_at: Timestamp


class DocumentDetail(ApiModel):
    """``kind``: the document type as it was for the newest reading."""

    document: DocumentView
    kind: dict[str, Any] | None
    readings: list[ReadingView]


class FieldComparison(ApiModel):
    name: str
    left: Any
    right: Any
    same: bool


class LineComparison(ApiModel):
    """``side``: LEFT for a line only in the first document, RIGHT for one only in the second."""

    side: str
    text: str


class DocumentComparison(ApiModel):
    left: DocumentView
    right: DocumentView
    fields: list[FieldComparison]
    lines: list[LineComparison]
    more: bool


_COLUMNS = ", ".join(DocumentView.model_fields)


class DocumentService:
    def __init__(self, db: Database, clock: Callable[[], datetime], access: AccessControl,
                 current_user: CurrentUserProvider, audit: AuditPublisher) -> None:
        self._db = db
        self._now = clock
        self._access = access
        self._current_user = current_user
        self._audit = audit

    # Members

    def upload(self, workspace_id: UUID, name: str, content: bytes) -> DocumentView:
        with self._db.tx():
            self._access.require(Permission.DOCUMENT_MANAGE, workspace_id)
            if not self._db.scalar("select exists (select 1 from workspace where tenant_id = :t and id = :w "
                                   "and status = 'ACTIVE')", t=TenantContext.require(), w=workspace_id):
                raise bad_request("The workspace does not exist or is archived.")
            user = self._current_user.get()
            try:
                document = self._store(workspace_id, name, content, user.email)
            except ValueError as e:
                raise bad_request(f"{e}.") from None
            self._audit.record(user.actor, "DOCUMENT_ADDED", "document", document["id"], {
                "name": document["name"], "sha256": document["sha256"], "sizeBytes": len(content)})
            return self.get(document["id"]).document

    def documents(self, workspace_id: UUID | None, status: str | None, type_key: str | None, page: int, size: int
                  ) -> Page[DocumentView]:
        scope, (page, size) = self._access.scope(Permission.DOCUMENT_READ), safe_paging(page, size)
        if scope.is_empty or (workspace_id is not None and not scope.includes(workspace_id)):
            self._access.require(Permission.DOCUMENT_READ, workspace_id)
        where = ("from document where tenant_id = :t and (:all or workspace_id = any(:scope))"
                 " and (cast(:w as uuid) is null or workspace_id = :w) and (cast(:s as text) is null or status = :s)"
                 " and (cast(:k as text) is null or type_key = :k)")
        given = {"t": TenantContext.require(), "all": scope.all_workspaces, "scope": list(scope.workspace_ids),
                 "w": workspace_id, "s": status or None, "k": type_key or None}
        rows = self._db.all(f"select {_COLUMNS} {where} order by created_at desc, id desc limit :limit offset :offset",
                            limit=size, offset=page * size, **given)
        return Page(items=[DocumentView(**r) for r in rows], page=page, size=size,
                    total_items=self._db.scalar(f"select count(*) {where}", **given))

    def get(self, document_id: UUID) -> DocumentDetail:
        self._readable(document_id)
        return self.detail(document_id)

    def file(self, document_id: UUID) -> Row:
        """``name``, ``media_type`` and ``content``. Every look at the original is audited."""
        with self._db.tx():
            row = self._readable(document_id)
            self._audit.record(self._current_user.get().actor, "DOCUMENT_OPENED", "document", document_id,
                               {"name": row["name"]})
            return {**row, "content": self.content(document_id)}

    def delete(self, document_id: UUID) -> None:
        with self._db.tx():
            row = self._row(document_id)
            self._access.require(Permission.DOCUMENT_MANAGE, row["workspace_id"])
            if row["status"] == "NEEDS_REVIEW":
                raise conflict("The document waits for a review. Decide it or cancel its execution first.")
            self._db.execute("delete from document where tenant_id = :t and id = :id", t=TenantContext.require(),
                             id=document_id)
            self._audit.record(self._current_user.get().actor, "DOCUMENT_DELETED", "document", document_id, {
                "name": row["name"], "sha256": row["sha256"]})

    def compare(self, left_id: UUID, right_id: UUID) -> DocumentComparison:
        left, right = self.get(left_id), self.get(right_id)
        data = [d.readings[0].data if d.readings else {"fields": {}} for d in (left, right)]
        names = dict.fromkeys([*data[0]["fields"], *data[1]["fields"]])
        fields = []
        for name in names:
            a, b = ((d["fields"].get(name) or {}).get("value") for d in data)
            fields.append(FieldComparison(name=name, left=a, right=b, same=a is b or (
                a is not None and b is not None and same(a, b))))
        first, second = self._text(left), self._text(right)
        lines = [LineComparison(side="LEFT" if line[0] == "-" else "RIGHT", text=line[2:])
                 for line in difflib.ndiff(first, second) if line[0] in "-+"]
        return DocumentComparison(left=left.document, right=right.document, fields=fields, lines=lines[:500],
                                  more=len(lines) > 500 or 2000 in (len(first), len(second)))

    @staticmethod
    def _text(d: DocumentDetail) -> list[str]:
        text = next((r.data["text"] for r in d.readings if r.data.get("text")), "")
        return [" ".join(line.split()) for line in text.splitlines() if line.strip()][:2000]

    # DocumentDirectory

    def register(self, reference: Any, workspace_id: UUID, execution_id: UUID) -> dict[str, Any]:
        if isinstance(reference, dict):
            encoded = reference.get("contentBase64") or reference.get("content")
            try:
                content = base64.b64decode(str(encoded or ""), validate=True)
            except (binascii.Error, ValueError):
                raise ValueError("The file has no Base64 content. When reading it with a connector, choose Base64 "
                                 "instead of text") from None
            row = self._store(workspace_id, str(reference.get("name") or "document"), content, "engine")
            self._audit.record(_ENGINE, "DOCUMENT_ADDED", "document", row["id"], {
                "name": row["name"], "sha256": row["sha256"], "sizeBytes": len(content),
                "executionId": str(execution_id)})
        else:
            try:
                found = self._db.optional(f"select {_COLUMNS} from document where tenant_id = :t and id = :id "
                                          "and workspace_id = :w", t=TenantContext.require(), id=UUID(str(reference)),
                                          w=workspace_id)
            except ValueError:
                found = None
            if found is None:
                raise ValueError("There is no such document in the automation's workspace")
            row = found
        return {"id": str(row["id"]), "name": row["name"], "mediaType": row["media_type"], "sha256": row["sha256"]}

    def kinds(self, key: str | None) -> list[dict[str, Any]]:
        return self._db.all("""
            select key, name, version, definition from document_type
             where tenant_id = :t and (cast(:k as text) is null or key = :k) order by key limit 50""",
                            t=TenantContext.require(), k=key)

    def content(self, document_id: UUID) -> bytes:
        content = self._db.scalar("select content from document where tenant_id = :t and id = :id",
                                  t=TenantContext.require(), id=document_id)
        if content is None:
            raise not_found("Document")
        return bytes(content)

    def record(self, r: MachineReading) -> dict[str, Any] | None:
        definition = r.kind["definition"]
        fields = merge(definition, r.read, r.ai)
        data = {"fields": fields, "tables": r.read["tables"], "pages": r.read["pages"], "text": r.read["text"],
                "definition": definition, "reference": r.reference}
        found = problems(definition, fields, data["tables"], r.reference)
        found += [Problem(code="NOTE", field=None, message=note) for note in r.notes]
        if r.ai and r.ai.get("suspicious"):
            found.append(Problem(code="NOTE", field=None, message="The document contains text that gives instructions "
                                 "to an AI. Check the values the language model found."))
        if r.review == "always" or (found and r.review == "whenNeeded"):
            status, decision = "NEEDS_REVIEW", None
        else:
            status, decision = ("UNRELIABLE", None) if found else ("ACCEPTED", "ACCEPTED")
        number = self._add(r.document_id, r.execution_id, r.worker_task_id, r.kind["key"], r.kind["version"], data,
                           found, [], "MACHINE", decision, "", "engine")
        self._status(r.document_id, status, r.kind["key"], r.execution_id)
        self._audit.record(_ENGINE, "DOCUMENT_READ", "document", r.document_id, {
            "executionId": str(r.execution_id), "type": r.kind["key"], "status": status, "problems": len(found),
            "aiFields": sorted(n for n, f in fields.items() if f["found"] == "AI")})
        if status == "NEEDS_REVIEW":
            return None
        return self._result(status, False, number, data, found, "", "")

    def decide(self, document_id: UUID, execution_id: UUID, d: Decision) -> dict[str, Any]:
        latest = self._db.optional("""
            select number, worker_task_id, type_key, type_version, data from document_reading
             where tenant_id = :t and document_id = :d and execution_id = :e order by number desc limit 1""",
                                   t=TenantContext.require(), d=document_id, e=execution_id)
        if latest is None:
            raise conflict("The document has nothing to review.")
        definition, reference = latest["data"]["definition"], latest["data"]["reference"]
        try:
            # A rejection confirms nothing: the values stay as they were read.
            data, changes = corrected(definition, latest["data"], d.fields, d.tables) if d.outcome == "ACCEPTED" \
                else (latest["data"], [])
        except ValueError as e:
            raise bad_request(f"{e}.") from None
        found = problems(definition, data["fields"], data["tables"], reference)
        if d.outcome == "ACCEPTED" and found and not d.comment.strip():
            raise bad_request(f"There are still problems: {found[0].message} Correct the values, or explain in a "
                              "comment why they are right.")
        if d.outcome == "REJECTED" and not d.comment.strip():
            raise bad_request("Say in a comment why the document is rejected.")
        number = self._add(document_id, execution_id, latest["worker_task_id"], latest["type_key"],
                           latest["type_version"], {**data, "text": ""}, found, changes, "PERSON", d.outcome,
                           d.comment.strip(), d.decided_by)
        self._status(document_id, d.outcome, latest["type_key"], execution_id)
        return self._result(d.outcome, True, number, data, found, d.comment.strip(), d.decided_by)

    @staticmethod
    def _result(status: str, reviewed: bool, number: int, data: dict[str, Any], found: list[Problem], comment: str,
                decided_by: str) -> dict[str, Any]:
        entries = [*data["fields"].values(), *data["tables"].values()]
        return {"status": status, "reviewed": reviewed, "reading": number,
                "fields": {n: f["value"] for n, f in data["fields"].items()},
                "tables": {n: t["rows"] for n, t in data["tables"].items()},
                "problems": [p.message for p in found], "comment": comment, "decidedBy": decided_by,
                "confidence": min((e["confidence"] for e in entries if e.get("value") is not None or e.get("rows")),
                                  default=0)}

    def detail(self, document_id: UUID) -> DocumentDetail:
        row = self._row(document_id)
        readings = [ReadingView(**r) for r in self._db.all(
            f"select {', '.join(ReadingView.model_fields)} from document_reading where tenant_id = :t "
            "and document_id = :d order by number desc limit 100", t=TenantContext.require(), d=document_id)]
        return DocumentDetail(document=DocumentView(**row),
                              kind=readings[0].data["definition"] if readings else None, readings=readings)

    # Helpers

    def _store(self, workspace_id: UUID, name: str, content: bytes, by: str) -> Row:
        if not 0 < len(content) <= MAX_BYTES:
            raise ValueError(f"A document must have 1 byte to {MAX_BYTES // 1024 // 1024} MB")
        media_type = next((m for start, m in _SIGNATURES.items() if content.startswith(start)), None)
        if media_type is None:
            raise ValueError("Only PDF, PNG, JPEG and TIFF files can be read")
        name = "".join(c for c in name.replace("\\", "/").rsplit("/", 1)[-1] if c.isprintable()).strip()[-200:]
        return self._db.one(f"""
            insert into document (tenant_id, workspace_id, name, media_type, size_bytes, sha256, content, created_by,
                                  created_at, updated_at)
            values (:t, :w, :n, :m, :size, :hash, :content, :by, :now, :now) returning {_COLUMNS}""",
                            t=TenantContext.require(), w=workspace_id, n=name or "document", m=media_type,
                            size=len(content), hash=hashlib.sha256(content).hexdigest(), content=content, by=by,
                            now=self._now())

    def _add(self, document_id: UUID, execution_id: UUID, task_id: UUID | None, key: str, version: int,
             data: dict[str, Any], found: list[Problem], changes: list[dict[str, Any]], source: str,
             decision: str | None, comment: str, by: str) -> int:
        self._db.scalar("select id from document where tenant_id = :t and id = :d for update", d=document_id,
                        t=TenantContext.require())
        number: int = self._db.scalar("""
            insert into document_reading (tenant_id, document_id, number, source, execution_id, worker_task_id,
                                          type_key, type_version, data, problems, changes, decision, comment,
                                          created_by, created_at)
            values (:t, :d, (select coalesce(max(number), 0) + 1 from document_reading
                              where tenant_id = :t and document_id = :d), :source, :e, :task, :k, :v,
                    cast(:data as jsonb), cast(:problems as jsonb), cast(:changes as jsonb), :decision, :comment, :by,
                    :now) returning number""",
                                      t=TenantContext.require(), d=document_id, source=source, e=execution_id,
                                      task=task_id, k=key, v=version, data=to_json(json_safe(data)),
                                      problems=to_json([p.model_dump() for p in found]),
                                      changes=to_json(json_safe(changes)), decision=decision, comment=comment, by=by,
                                      now=self._now())
        return number

    def _status(self, document_id: UUID, status: str, key: str, execution_id: UUID) -> None:
        self._db.execute("""
            update document set status = :s, type_key = :k, execution_id = :e, updated_at = :now
             where tenant_id = :t and id = :id""", s=status, k=key, e=execution_id, now=self._now(),
                         t=TenantContext.require(), id=document_id)

    def _row(self, document_id: UUID) -> Row:
        row = self._db.optional(f"select {_COLUMNS} from document where tenant_id = :t and id = :id",
                                t=TenantContext.require(), id=document_id)
        if row is None:
            raise not_found("Document")
        return row

    def _readable(self, document_id: UUID) -> Row:
        row = self._row(document_id)
        self._access.require(Permission.DOCUMENT_READ, row["workspace_id"])
        return row
