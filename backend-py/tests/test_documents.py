"""Documents (ADR-0015): kinds, files, readings, reviews and history, with the test acting as the worker."""

import base64
import hashlib
import uuid
from typing import Any

import pytest

from studio.documents.internal.checks import corrected, merge, problems, typed
from studio.shared.context import TenantContext
from studio.workflow import Options, run, validate
from tests.conftest import AUDITOR, TENANT_ADMINISTRATOR, VIEWER, Studio, bearer
from tests.test_credentials import store, vault  # noqa: F401 - fixtures
from tests.test_interpreter import FakeHost
from tests.test_models import AI, model_connection, report, usage
from tests.test_workforce import PNG, Worker, new_worker
from tests.wf import StubEnvironment, Wf

READER = "document:1"
PDF = b"%PDF-1.7 a made file"
INVOICE: dict[str, Any] = {
    "keywords": ["invoice"], "acceptAt": 0.8,
    "fields": [{"name": "number", "label": "Invoice number", "required": True, "captions": ["Invoice number"]},
               {"name": "due", "label": "Due date", "type": "DATE", "captions": ["Due"]},
               {"name": "net", "label": "Net", "type": "NUMBER", "required": True, "captions": ["Net"]},
               {"name": "total", "label": "Total", "type": "NUMBER", "required": True, "captions": ["Total"]}],
    "tables": [{"name": "items", "label": "Items", "columns": [
        {"name": "text", "heading": "Description"}, {"name": "amount", "heading": "Amount", "type": "NUMBER"}]}],
    "rules": [{"check": "fields.net <= fields.total", "message": "The net amount is above the total."}]}


def kind(studio: Studio, key: str = "invoice", **changes: Any) -> dict[str, Any]:
    created: dict[str, Any] = studio.post("/document-types", {
        "key": key, "name": key.capitalize(), "definition": {**INVOICE, **changes}})
    return created


def upload(studio: Studio, name: str = "invoice 7.pdf", content: bytes = PDF, expected: int = 201,
           user: str | None = None) -> Any:
    r = studio.api.client.post(studio.path("/documents"), params={"workspaceId": studio.workspace, "name": name},
                               content=content, headers=bearer(user or studio.admin))
    assert r.status_code == expected, r.text
    return r.json()


def value(v: Any, confidence: float = 1.0, **more: Any) -> dict[str, Any]:
    return {"value": v, "written": str(v or ""), "page": 1 if v is not None else None, "box": None,
            "confidence": confidence if v is not None else 0, "found": "CAPTION" if v is not None else "",
            "reasons": [], **more}


def reading(type_: str | None = "invoice", scanned: bool = False, **fields: Any) -> dict[str, Any]:
    found = {"number": value("A-7"), "due": value(None), "net": value(100.0), "total": value(119.0), **fields}
    return {"type": type_, "scores": {}, "text": "Invoice number A-7 Net 100.00 Total 119.00",
            "pages": [{"number": 1, "width": 595, "height": 842, "scanned": scanned}], "fields": found if type_ else {},
            "tables": {"items": {"rows": [{"text": "Paper", "amount": 100.0}], "page": 1, "confidence": 1.0,
                                 "reasons": []}} if type_ else {}}


def workflow(**config: Any) -> Wf:
    settings = {"document": "file", "documentType": "invoice", "reviewerRoleId": TENANT_ADMINISTRATOR,
                "resultVariable": "r", **config}
    return (Wf().arg("file", "ANY").out("total", "ANY").out("result", "ANY").var("r", "OBJECT", "{}")
            .node("start", "start").node("read", "processDocument", **settings)
            .node("yes", "end", outputs={"total": "r.fields.total", "result": "r"})
            .node("no", "end", outputs={"total": "r.fields.total", "result": "r"})
            .link("start>read", "read:accepted>yes", "read:rejected>no"))


class Case:
    """A document in a workflow, with a worker that reads it."""

    def __init__(self, studio: Studio, file: Any = None, worker: Worker | None = None, **config: Any) -> None:
        self.studio = studio
        self.w = worker or new_worker(studio, capabilities=[READER, AI])
        self.document = None if file else upload(studio)["id"]
        self.execution = studio.start(studio.published(f"Read {uuid.uuid4()}", workflow(**config).as_map()),
                                      file=file or self.document)["id"]
        studio.run()

    def read(self, outputs: dict[str, Any], picture: bool = False) -> dict[str, Any]:
        task: dict[str, Any] = self.w.claim()
        self.w.post(f"/tasks/{task['taskId']}/start")
        if picture:
            assert self.w.evidence(task["taskId"], PNG) == 200
        assert report(self.w, task["taskId"], outputs=outputs)["accepted"]
        self.studio.run()
        return task

    @property
    def state(self) -> dict[str, Any]:
        return self.studio.execution(self.execution)

    def review(self) -> dict[str, Any]:
        [waiting] = self.studio.get("/approvals")
        assert (waiting["kind"], waiting["documentId"]) == ("REVIEW", self.document)
        found: dict[str, Any] = self.studio.get(f"/reviews/{waiting['id']}")
        return found


# Kinds of documents

def test_kinds_are_managed(studio: Studio) -> None:
    created = kind(studio)
    assert (created["version"], created["definition"]["dateOrder"]) == (1, "DMY")
    path = f"/document-types/{created['id']}"
    changed = {"key": "invoice", "name": "Supplier invoice", "definition": INVOICE}
    assert studio.patch(path, {"version": 1, "kind": changed})["version"] == 2
    studio.patch(path, {"version": 1, "kind": changed}, 409)
    studio.patch(path, {"version": 2, "kind": {**changed, "key": "bill"}}, 400)
    studio.post("/document-types", changed, 409)
    viewer = studio.with_role(VIEWER)
    assert [k["name"] for k in studio.get("/document-types", user=viewer)] == ["Supplier invoice"]
    studio.patch(path, {"version": 2, "kind": changed}, 403, viewer)
    studio.delete(path, 403, viewer)
    other = Studio(studio.api, studio.platform, studio.clock, studio.owner_url)
    other.get(path, 404)
    studio.delete(path)
    assert {"DOCUMENT_TYPE_CREATED", "DOCUMENT_TYPE_UPDATED", "DOCUMENT_TYPE_DELETED"} <= set(studio.audited())


@pytest.mark.parametrize(("change", "message"), [
    ({"fields": [], "tables": []}, "at least one field"), ({"rules": [{"check": "fields.net >", "message": "m"}]}, "m"),
    ({"rules": [{"check": "1 + 1", "message": "sum"}]}, "true or false"),
    ({"rules": [{"check": "total > 1", "message": "scope"}]}, "scope"),
    ({"fields": [{"name": "a", "label": "A"}]}, "can never be found"),
    ({"fields": [{"name": "a", "label": "A", "pattern": "("}]}, "pattern of 'A'"),
    ({"fields": [INVOICE["fields"][0], INVOICE["fields"][0]]}, "used twice"),
    ({"fields": [{"name": "a b", "label": "A", "captions": ["A"]}]}, ""), ({"acceptAt": 2}, "")])
def test_kinds_that_cannot_work_are_refused(studio: Studio, change: dict[str, Any], message: str) -> None:
    refused = studio.post("/document-types", {"key": "x", "name": "X", "definition": {**INVOICE, **change}}, 400)
    assert message in refused["detail"]


# Files

def test_files_are_checked_kept_and_audited(studio: Studio) -> None:
    kept = upload(studio, "C:\\in\\invoice 7.pdf")
    assert (kept["name"], kept["mediaType"], kept["status"]) == ("invoice 7.pdf", "application/pdf", "NEW")
    assert kept["sha256"] == hashlib.sha256(PDF).hexdigest()
    for content in (b"MZ a program", b"<html>", b""):
        upload(studio, "invoice.pdf", content, 400)
    upload(studio, "big.pdf", b"%PDF-" + bytes(20 * 1024 * 1024), 400)
    viewer, auditor = studio.with_role(VIEWER), studio.with_role(AUDITOR)
    upload(studio, expected=403, user=auditor)
    studio.get("/documents", 403, viewer)
    listed = studio.get("/documents?status=NEW", user=auditor)
    assert (listed["totalItems"], listed["items"][0]["id"]) == (1, kept["id"])
    file = studio.api.client.get(studio.path(f"/documents/{kept['id']}/file"), headers=bearer(auditor))
    assert file.content == PDF and file.headers["content-disposition"].startswith("attachment")
    assert (file.headers["content-type"], file.headers["x-content-type-options"]) == (
        "application/octet-stream", "nosniff")
    other = Studio(studio.api, studio.platform, studio.clock, studio.owner_url)
    other.get(f"/documents/{kept['id']}", 404)
    with TenantContext.run_as(uuid.UUID(other.id)):
        for table in ("document", "document_type", "document_reading"):
            assert studio.platform.db.scalar(f"select count(*) from {table}") == 0
    studio.delete(f"/documents/{kept['id']}", 403, auditor)
    studio.delete(f"/documents/{kept['id']}")
    assert {"DOCUMENT_ADDED", "DOCUMENT_OPENED", "DOCUMENT_DELETED"} <= set(studio.audited())


# Checks

def definition(**changes: Any) -> dict[str, Any]:
    from studio.documents.internal.kinds import KindDefinition
    return KindDefinition.model_validate({**INVOICE, **changes}).model_dump(by_alias=True)


def test_two_ways_to_a_value_are_compared() -> None:
    read = reading(number=value(None), due=value("2026-01-02", 0.6), net=value(100.0, 0.6))
    read["words"] = [[1, "A", 0, 0, 0.1, 0.1], [1, "Ref:", 0.1, 0.1, 0.2, 0.2], [1, "A-", 0.2, 0.1, 0.3, 0.2],
                     [1, "7,", 0.3, 0.11, 0.4, 0.21]]
    ai = {"values": {"number": "A-7", "due": "2026-01-02", "net": 90.0, "total": None}, "model": "m",
          "written": {"number": "A-7", "net": "90.00"}}
    merged = merge(definition(), read, ai)
    assert (merged["number"]["value"], merged["number"]["found"], merged["number"]["confidence"]) == ("A-7", "AI", 0.75)
    assert (merged["number"]["page"], merged["number"]["box"]) == (1, [0.2, 0.1, 0.4, 0.21]), "shown on its page"
    assert merged["due"]["confidence"] == 0.9 and "same value" in merged["due"]["reasons"][-1]
    assert (merged["net"]["value"], merged["net"]["confidence"]) == (100.0, 0.6)
    assert "'90.00' instead" in merged["net"]["reasons"][-1] and read["fields"]["number"]["value"] is None
    codes = [(p.code, p.field) for p in problems(definition(), merged, read["tables"], {})]
    assert codes == [("DOUBTFUL", "number"), ("DOUBTFUL", "net")]


def test_rules_and_expected_values() -> None:
    read = reading(net=value(200.0))
    expected = {"total": 119.0, "number": "A-8", "due": "2026-01-02"}
    found = problems(definition(), read["fields"], read["tables"], expected)
    assert [(p.code, p.field) for p in found] == [("RULE", None), ("DIFFERENT", "number"), ("DIFFERENT", "due")]
    assert found[1].message == "Invoice number is A-7 but A-8 was expected."
    assert found[2].message == "Due date is missing but 2026-01-02 was expected."
    incomplete = problems(definition(), reading(net=value(None))["fields"], {}, {})
    assert [p.code for p in incomplete] == ["MISSING", "RULE"] and "could not be checked" in incomplete[1].message


def test_what_people_enter_has_the_right_type() -> None:
    assert (typed("NUMBER", 5, "N"), typed("DATE", " 2026-02-28 ", "D"), typed("STRING", " ", "S")) == (
        5, "2026-02-28", None)
    for wrong in (("NUMBER", "5"), ("NUMBER", True), ("DATE", "28.02.2026"), ("DATE", "2026-02-30"), ("STRING", 5)):
        with pytest.raises(ValueError):
            typed(*wrong, "X")
    data, changes = corrected(definition(), reading(), {"number": "A-7", "net": 100, "total": 120.0},
                              {"items": [{"text": "Paper", "amount": 100}]})
    assert changes == [{"field": "total", "from": 119.0, "to": 120.0}]
    assert (data["fields"]["total"]["found"], data["fields"]["number"]["found"]) == ("PERSON", "CAPTION")


# Workflows

def test_the_activity_is_checked() -> None:
    def codes(**config: Any) -> list[str]:
        environment = StubEnvironment(roles=(TENANT_ADMINISTRATOR,))
        return [i.code for i in validate(workflow(**config).build(), environment).errors]

    assert codes() == codes(documentType="") == codes(review="never", reviewerRoleId="") == []
    assert codes(reviewerRoleId="") == ["required"] and codes(documentType="Not A Key") == ["invalid-reference"]
    assert codes(review="sometimes") == ["invalid-option"]
    trace = run(workflow().build(), {"file": "x"}, StubEnvironment(roles=(TENANT_ADMINISTRATOR,)))
    assert trace.error and trace.error.code == "NotAvailableInDebugRun"


def test_a_clear_document_needs_no_person(studio: Studio) -> None:
    kind(studio)
    case = Case(studio)
    assert new_worker(studio, "No reader", capabilities=["http"]).claim() is None
    task = case.w.claim()
    payload = task["payload"]
    assert (payload["decided"], payload["types"][0]["key"], payload["sha256"]) == (
        True, "invoice", hashlib.sha256(PDF).hexdigest())
    path = f"/api/v1/worker/tasks/{task['taskId']}/document"
    assert studio.api.client.get(path, headers=case.w.headers).status_code == 409, "not before it is started"
    case.w.post(f"/tasks/{task['taskId']}/start")
    file = studio.api.client.get(path, headers=case.w.headers)
    assert (file.status_code, file.content) == (200, PDF)
    assert studio.api.client.get(path, headers=new_worker(studio, "Other").headers).status_code == 404
    report(case.w, task["taskId"], outputs=reading())
    studio.run()
    done = case.state
    assert (done["status"], done["outputs"]["total"]) == ("SUCCEEDED", 119.0)
    result = done["outputs"]["result"]
    assert (result["accepted"], result["reviewed"], result["confidence"], result["problems"]) == (True, False, 1, [])
    assert result["tables"] == {"items": [{"text": "Paper", "amount": 100.0}]}
    detail = studio.get(f"/documents/{case.document}")
    assert (detail["document"]["status"], detail["document"]["typeKey"]) == ("ACCEPTED", "invoice")
    [only] = detail["readings"]
    assert (only["source"], only["decision"], only["typeVersion"]) == ("MACHINE", "ACCEPTED", 1)
    assert studio.api.client.get(path, headers=case.w.headers).status_code == 409, "not after it has ended"


def test_a_person_corrects_what_is_doubtful(studio: Studio) -> None:
    created = kind(studio)
    case = Case(studio, reference="{'total': 121}")
    case.read(reading(total=value(119.0, 0.6)), picture=True)
    assert case.state["status"] == "WAITING_FOR_APPROVAL"
    assert "APPROVAL" in studio.owner("select category from notification where tenant_id = %s", studio.id)
    seen = case.review()
    [first] = seen["document"]["readings"]
    assert [p["code"] for p in first["problems"]] == ["DOUBTFUL", "DIFFERENT"] and first["decision"] is None
    review = f"/reviews/{seen['review']['id']}"
    picture = studio.api.client.get(studio.path(f"{review}/pages/{seen['pages'][0]}"), headers=bearer(studio.admin))
    assert picture.content == PNG
    # Only the reviewer role decides, and an approval's decision does not fit here.
    viewer = studio.with_role(VIEWER)
    assert studio.get("/approvals", user=viewer) == []
    studio.get(review, 403, viewer)
    studio.post(f"{review}/decision", {"decision": "ACCEPTED", "fields": {}}, 403, viewer)
    studio.post(f"/approvals/{seen['review']['id']}/decision", {"decision": "APPROVED"}, 404)
    studio.delete(f"/documents/{case.document}", 409)
    fields = {"number": "A-7", "due": None, "net": 100.0, "total": 121.0}
    tables = {"items": [{"text": "Paper", "amount": 100.0}]}
    # Values that still break a rule need a reason; wrong types are refused.
    refused = studio.post(f"{review}/decision", {"decision": "ACCEPTED", "fields": {**fields, "net": 500.0}}, 400)
    assert "still problems" in refused["detail"]
    studio.post(f"{review}/decision", {"decision": "ACCEPTED", "fields": {**fields, "total": "121"}}, 400)
    decided = studio.post(f"{review}/decision", {"decision": "ACCEPTED", "fields": fields, "tables": tables}, 200)
    assert decided["status"] == "RESOLVED"
    studio.post(f"{review}/decision", {"decision": "REJECTED", "fields": fields, "comment": "x"}, 409)
    studio.run()
    done = case.state
    assert (done["status"], done["outputs"]["total"]) == ("SUCCEEDED", 121.0)
    assert (done["outputs"]["result"]["reviewed"], done["outputs"]["result"]["decidedBy"]) == (True, studio.admin)
    second, first = studio.get(f"/documents/{case.document}")["readings"]
    assert (second["number"], second["source"], second["createdBy"]) == (2, "PERSON", studio.admin)
    assert second["changes"] == [{"field": "total", "from": 119.0, "to": 121.0}]
    assert first["data"]["fields"]["total"]["value"] == 119.0, "what the machine read stays as it was"
    accuracy = studio.get(f"/document-types/{created['id']}/accuracy")
    assert (accuracy["checked"], accuracy["acceptedWithoutReview"]) == (1, 0)
    assert {f["name"]: f["unchanged"] for f in accuracy["fields"]} == {"number": 1, "due": 1, "net": 1, "total": 0}
    assert {"DOCUMENT_READ", "DOCUMENT_REVIEWED"} <= set(studio.audited())
    with pytest.raises(Exception, match="permission denied"), TenantContext.run_as(uuid.UUID(studio.id)):
        studio.platform.db.execute("update document_reading set comment = 'x'")


def test_a_person_may_reject_and_always_be_asked(studio: Studio) -> None:
    kind(studio)
    case = Case(studio, review="always")
    case.read(reading(net=value(100.0, 0.6)))
    review = f"/reviews/{case.review()['review']['id']}/decision"
    studio.post(review, {"decision": "REJECTED", "fields": {}}, 400)
    studio.post(review, {"decision": "REJECTED", "fields": {}, "comment": "Not our invoice"}, 200)
    studio.run()
    result = case.state["outputs"]["result"]
    assert (result["accepted"], result["comment"]) == (False, "Not our invoice")
    detail = studio.get(f"/documents/{case.document}")
    assert (detail["document"]["status"], detail["readings"][0]["changes"]) == ("REJECTED", [])
    assert detail["readings"][0]["data"]["fields"]["net"]["confidence"] == 0.6, "a rejection confirms nothing"


def test_without_a_reviewer_doubt_is_an_error(studio: Studio) -> None:
    kind(studio)
    case = Case(studio, review="never", reviewerRoleId="")
    case.read(reading(number=value(None)))
    failed = case.state
    assert (failed["status"], failed["error"]["code"]) == ("FAILED", "DocumentNotReliable")
    assert "Invoice number was not found" in failed["error"]["message"]
    assert studio.get(f"/documents/{case.document}")["document"]["status"] == "UNRELIABLE"


def test_files_from_connectors_and_wrong_references(studio: Studio) -> None:
    kind(studio)
    case = Case(studio, file={"name": "from mail.pdf", "contentBase64": base64.b64encode(PDF).decode()})
    task = case.read(reading())
    [listed] = studio.get("/documents")["items"]
    assert (listed["name"], listed["createdBy"], listed["executionId"]) == ("from mail.pdf", "engine", case.execution)
    assert task["payload"]["document"]["id"] == listed["id"], "one document, although the engine replayed"
    automation = studio.published("Again", workflow().as_map())
    for wrong, message in ((str(uuid.uuid4()), "no such document"), ({"name": "a", "content": "not base64!"}, "Base64"),
                           ({"name": "a.exe", "contentBase64": base64.b64encode(b"MZ").decode()}, "Only PDF")):
        e = studio.start(automation, file=wrong)["id"]
        studio.run()
        failed = studio.execution(e)
        assert failed["error"]["code"] == "DocumentNotFound" and message in failed["error"]["message"]
    missing = studio.start(studio.published("No kind", workflow(documentType="bill").as_map()), file="x")
    assert "no document type 'bill'" in missing["error"]["message"]


def test_a_language_model_fills_gaps_and_a_person_checks_it(studio: Studio, store: Any) -> None:  # noqa: F811
    model_connection(studio)
    kind(studio, aiConnection="model")
    kind(studio, "order", aiConnection="model")
    case = Case(studio, documentType="")
    # The keywords did not settle the kind, so the model is asked; then the document is read as that kind.
    first = case.read(reading(None))
    assert [t["key"] for t in first["payload"]["types"]] == ["invoice", "order"] and not first["payload"]["decided"]
    sort = case.w.claim()
    assert (sort["payload"]["operation"], sort["payload"]["inputs"]["categories"]) == (
        "classify", {"invoice": "Invoice", "order": "Order"})
    case.w.post(f"/tasks/{sort['taskId']}/start")
    report(case.w, sort["taskId"], usage("claude-opus-5-6"), outputs={"category": "invoice"})
    studio.run()
    assert case.read(reading(number=value(None)))["payload"]["decided"]
    ask = case.w.claim()
    assert [f["name"] for f in ask["payload"]["inputs"]["fields"]] == ["number", "due"], "only what is missing"
    case.w.post(f"/tasks/{ask['taskId']}/start")
    report(case.w, ask["taskId"], outputs={"values": {"number": "A-7", "due": None}, "written": {"number": "A-7"},
                                           "model": "m", "suspicious": True})
    studio.run()
    [found] = case.review()["document"]["readings"]
    assert found["data"]["fields"]["number"]["found"] == "AI"
    assert [p["code"] for p in found["problems"]] == ["DOUBTFUL", "NOTE"]
    assert "gives instructions to an AI" in found["problems"][1]["message"]


def test_a_model_that_is_down_does_not_stop_the_work(studio: Studio, store: Any) -> None:  # noqa: F811
    model_connection(studio)
    kind(studio, aiConnection="model")
    case = Case(studio)
    case.read(reading(number=value(None)))
    task = case.w.begin()
    report(case.w, task, status="FAILED", code="ModelUnavailable")
    studio.run()
    [found] = case.review()["document"]["readings"]
    assert [p["code"] for p in found["problems"]] == ["MISSING", "NOTE"]
    assert "could not help" in found["problems"][1]["message"]


def test_an_unknown_kind_without_a_model_is_an_error() -> None:
    host, environment = FakeHost(), StubEnvironment(roles=(TENANT_ADMINISTRATOR,))
    environment.documents["d"] = {"id": "d", "name": "n", "mediaType": "application/pdf", "sha256": "0"}
    environment.kinds = [{"key": "invoice", "name": "Invoice", "version": 1, "definition": definition()}]
    wf = workflow(documentType="").build()
    run(wf, {"file": "d"}, environment, Options(host=host))
    host.resolve("main||read#read@1", status="SUCCEEDED", outputs=reading(None))
    trace = run(wf, {"file": "d"}, environment, Options(host=host))
    assert trace.error and trace.error.code == "DocumentTypeUnknown"


def test_documents_are_compared(studio: Studio) -> None:
    kind(studio)
    a = Case(studio)
    a.read(reading())
    b = Case(studio, worker=a.w)
    b.read({**reading(total=value(130.0)), "text": "Invoice number A-7 Net 100.00\nTotal 130.00"})
    found = studio.get(f"/documents/{a.document}/comparison/{b.document}")
    assert {f["name"]: f["same"] for f in found["fields"]} == {"number": True, "due": True, "net": True, "total": False}
    assert [(line["side"], line["text"]) for line in found["lines"]] == [
        ("LEFT", "Invoice number A-7 Net 100.00 Total 119.00"), ("RIGHT", "Invoice number A-7 Net 100.00"),
        ("RIGHT", "Total 130.00")]


def test_cancelling_ends_a_review(studio: Studio) -> None:
    kind(studio)
    case = Case(studio, review="always")
    case.read(reading())
    review = case.review()["review"]["id"]
    studio.post(f"/executions/{case.execution}/cancel", {"reason": "wrong file"}, 200)
    assert studio.get("/approvals") == []
    studio.post(f"/reviews/{review}/decision", {"decision": "ACCEPTED", "fields": {}, "comment": "x"}, 409)
