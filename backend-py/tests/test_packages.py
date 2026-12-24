"""Signed packages, templates and connectors from others (ADR-0019)."""

import io
import json
import uuid
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from studio import extensions
from studio.connectors import CONNECTORS, MANIFESTS
from studio.connectors.extensions import load, manifest_of
from studio.packages.internal.contents import REFERENCE, effects, fitted, needs, ordered, secrets, unknown_parts
from studio.packages.internal.service import built_in, definitions
from studio.secrets.internal.vault import VaultSecretStore
from studio.shared.packages import (
    Package,
    PackageError,
    check_manifest,
    fingerprint,
    pack,
    public_key,
    satisfies,
    unpack,
)
from studio.workflow import Options, Trace, read_definition, run, validate
from tests.conftest import AUTOMATION_DEVELOPER, TENANT_ADMINISTRATOR, VIEWER, Api, Studio, Tenant, bearer
from tests.test_credentials import store, vault  # noqa: F401 - fixtures
from tests.test_interpreter import FakeHost
from tests.test_workforce import new_worker
from tests.wf import StubEnvironment, Wf, assign

EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "extensions" / "format-checks"
KEY, OTHER_KEY = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()


def double() -> Wf:
    return (Wf().arg("n", "INTEGER").out("twice", "INTEGER").node("start", "start")
            .node("end", "end", outputs={"twice": "n * 2"}).link("start>end"))


def manifest(version: str = "1.0.0", **changes: Any) -> dict[str, Any]:
    return {"id": "acme/double", "version": version, "kind": "WORKFLOWS", "name": "Double", "summary": "Doubles",
            "publisher": "Acme", "license": "MIT", "workflows": [{"key": "double", "name": "Double"}], **changes}


def package(version: str = "1.0.0", key: Ed25519PrivateKey = KEY, workflow: Wf | None = None, **changes: Any) -> bytes:
    content = json.dumps((workflow or double()).as_map()).encode()
    return pack(manifest(version, **changes), {"workflows/double.json": content, "README.md": b"# Hello"}, key)


def rewritten(content: bytes, change: Callable[[dict[str, bytes]], None]) -> bytes:
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    change(files)
    target = io.BytesIO()
    with zipfile.ZipFile(target, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return target.getvalue()


# The format

def test_a_package_keeps_its_content_and_names_its_publisher() -> None:
    p = unpack(package())
    assert (p.id, p.version, p.kind, p.files["README.md"]) == ("acme/double", "1.0.0", "WORKFLOWS", b"# Hello")
    assert p.fingerprint == fingerprint(public_key(KEY)) != fingerprint(public_key(OTHER_KEY))
    assert package() == package()  # the same content gives the same file


@pytest.mark.parametrize("change, message", [
    (lambda f: f.update({"README.md": b"# Other"}), "checksums"),
    (lambda f: f.update({"extra.py": b"x"}), "checksums"),
    (lambda f: f.pop("README.md"), "checksums"),
    (lambda f: f.update({"package.json": f["package.json"].replace(b"Acme", b"Evil")}), "signature does not match"),
    (lambda f: f.pop("signature.json"), "no readable description or signature"),
    (lambda f: f.update({"signature.json": b"[]"}), "no readable description or signature"),
    (lambda f: f.update({"../evil.py": b"x"}), "not allowed"), (lambda f: f.update({"/evil.py": b"x"}), "not allowed"),
    (lambda f: f.update({"C:/evil.py": b"x"}), "not allowed"), (lambda f: f.update({"a/.hidden": b"x"}), "not allowed"),
    (lambda f: f.update({"big.bin": b"\0" * (5 * 1024**2 + 1)}), "too much data"),
    (lambda f: f.update({f"f{i}": b"" for i in range(200)}), "at most 200 files")])
def test_a_changed_or_harmful_package_is_refused(change: Callable[[dict[str, bytes]], None], message: str) -> None:
    with pytest.raises(PackageError, match=message):
        unpack(rewritten(package(), change))


def test_damage_anywhere_is_refused_or_harmless() -> None:
    """A changed date in the archive, for example, changes nothing that the signature covers."""
    good = package()
    refused = 0
    for position in range(0, len(good), 11):
        content = bytearray(good)
        content[position] ^= 0x55
        try:
            assert unpack(bytes(content)) == unpack(good)
        except PackageError:
            refused += 1
    assert refused > len(good) // 11 // 2


def test_only_the_key_that_signed_fits() -> None:
    def swap(files: dict[str, bytes]) -> None:
        signature = json.loads(files["signature.json"])
        files["signature.json"] = json.dumps({**signature, "publicKey": public_key(OTHER_KEY)}).encode()

    with pytest.raises(PackageError, match="signature does not match"):
        unpack(rewritten(package(), swap))
    for content in (b"", b"PK", b"no zip" * 100):
        with pytest.raises(PackageError, match="not a package"):
            unpack(content)


@pytest.mark.parametrize(
    "change",
    [
        {"id": "Acme"},
        {"id": "acme/double/x"},
        {"version": "1.0"},
        {"version": "01.0.0"},
        {"kind": "THEME"},
        {"name": " "},
        {"license": ""},
        {"publisher": 7},
        {"workflows": []},
        {"workflows": [{"key": "missing", "name": "x"}]},
        {"workflows": [{"key": "double", "name": "x", "calls": ["other"]}]},
        {"requires": {"platform": "~1"}},
        {"requires": []},
    ],
)
def test_a_description_has_to_be_complete(change: dict[str, Any]) -> None:
    with pytest.raises(PackageError):
        package(**change)


@pytest.mark.parametrize("version, requirement, fits", [
    ("0.1.0", "", True), ("0.1.0", ">=0.1", True), ("0.1.0", ">=0.1 <1", True), ("1.0.0", ">=0.1 <1", False),
    ("0.10.0", ">0.9.5", True), ("0.1.0", "0.1", True), ("0.1.1", "=0.1.0", False), ("2.0.0", "<=2", True)])
def test_version_requirements(version: str, requirement: str, fits: bool) -> None:
    assert satisfies(version, requirement) is fits


# Templates of the platform

ANSWERS: dict[str, Any] = {
    "email.send": {"recipients": 2}, "files.moveFile": {"path": "x"}, "sftp.moveFile": {"path": "x"},
    "files.writeSheet": {"path": "x", "count": 1}, "files.writeFile": {"path": "x", "sizeBytes": 3},
    "files.readFile": {"name": "a.pdf", "content": "QUJD", "sizeBytes": 3},
    "sftp.readFile": {"name": "a.csv", "content": "QUJD", "sizeBytes": 3}}


class Play:
    """Runs a template with made-up answers of the other systems and notes what it asked for."""

    def __init__(self, name: str, inputs: dict[str, Any] | None = None, decision: str = "APPROVED",
                 **answers: Any) -> None:
        [definition] = definitions(built_in()[f"studio/{name}"]).values()
        for node in definition["nodes"]:  # what the guide tells people to choose
            if node["type"] == "humanApproval":
                node["config"]["assigneeRoleId"] = TENANT_ADMINISTRATOR
            if node["type"] == "processDocument":
                node["config"]["reviewerRoleId"] = TENANT_ADMINISTRATOR
        self.environment = StubEnvironment(
            {"alerts.recipients": "a@x.test, b@x.test", "report.recipients": "a@x.test", "approval.limit": 100},
            roles=(TENANT_ADMINISTRATOR,))
        for need in needs({"x": definition}):
            if need.kind == "CONNECTION":
                self.environment.connections[need.name] = {
                    "id": need.name, "name": need.name, "connector": need.detail, "version": 1, "config": {},
                    "pool": "default", "operationsPerMinute": None, "credential": None}
        self.environment.kinds = [{"key": "invoice", "name": "Invoice", "version": 1, "definition": {
            "fields": [{"key": "total", "label": "Total", "type": "NUMBER", "required": True, "find": ["total"]}],
            "tables": [], "rules": [], "minConfidence": 0.8}}]
        workflow, host = read_definition(definition), FakeHost()
        assert validate(workflow, self.environment).errors == []
        self.asked: list[tuple[str, dict[str, Any]]] = []
        options = Options(host=host, about={"id": "#1", "startedAt": "2026-12-24T07:00:00Z"})
        self.trace: Trace = run(workflow, inputs or {}, self.environment, options)
        while host.pending:
            for key, request in list(host.pending.items()):
                task = request.details.get("task", {})
                if request.kind == "APPROVAL":
                    self.asked.append(("approval", request.details))
                    host.resolve(key, decision=decision, comment="fine", decidedBy="boss")
                elif task["type"] == "connector":
                    name = f"{task['connector']}.{task['operation']}"
                    self.asked.append((name, task["inputs"]))
                    host.resolve(key, status="SUCCEEDED", outputs={**ANSWERS, **answers}[name], workerName="w")
                else:
                    raise AssertionError(request)
            self.trace = run(workflow, inputs or {}, self.environment, options)
        assert self.trace.error is None, self.trace.error

    def names(self) -> list[str]:
        return [name for name, _ in self.asked]


def test_templates_are_complete() -> None:
    assert len(built_in()) == 5
    for p in built_in().values():
        check_manifest(p.manifest)
        workflows = definitions(p)
        assert p.manifest["files"].keys() == p.files.keys() and p.files["README.md"].startswith(b"# ")
        assert unknown_parts(workflows) == [] and secrets(workflows) == [] and ordered(workflows)
        used = {n.detail: CONNECTORS[n.detail].major for n in needs(workflows) if n.kind == "CONNECTION"}
        assert p.manifest["requires"]["connectors"] == used


def test_template_alert_by_mail() -> None:
    p = Play("alert-by-mail", {"alert": {"rule": "Failed executions", "severity": "HIGH", "subject": "Invoices",
                                         "message": "3 failed", "openedAt": "2026-12-24T07:00:00Z"}})
    [(name, mail)] = p.asked
    assert name == "email.send" and mail["to"] == ["a@x.test", "b@x.test"]
    assert mail["subject"] == "[HIGH] Failed executions: Invoices" and "3 failed" in mail["text"]
    assert p.trace.outputs == {"recipients": 2}


def test_template_report_by_mail() -> None:
    p = Play("report-by-mail", {"title": "Open: items/../x"}, **{
        "sql.query": {"rows": [{"n": 1}], "columns": ["n"], "rowCount": 1}})
    assert p.names() == ["sql.query", "files.writeSheet", "files.readFile", "email.send"]
    path = p.asked[1][1]["path"]
    assert p.asked[1][1]["columns"] == ["n"]
    assert path.startswith("reports/Open itemsx 2") and path.endswith(".xlsx")
    assert p.asked[3][1]["attachments"] == [{"name": "a.pdf", "content": "QUJD", "isBase64": True}]
    assert p.trace.outputs == {"rows": 1}
    nothing = Play("report-by-mail", {}, **{"sql.query": {"rows": [], "columns": ["n"], "rowCount": 0}})
    assert nothing.names() == ["sql.query"] and nothing.trace.outputs == {"rows": 0}


def test_template_sftp_to_folder() -> None:
    items = [{"name": n, "path": f"out/{n}", "isFolder": n == "sub", "sizeBytes": 3} for n in ("a.csv", "sub", "b.csv")]
    p = Play("sftp-to-folder", {"pattern": "*"}, **{"sftp.listFiles": {"items": items, "more": False}})
    assert p.names() == ["sftp.listFiles", *["sftp.readFile", "files.writeFile", "sftp.moveFile"] * 2]
    assert p.asked[3][1] == {"path": "out/a.csv", "target": "done/a.csv", "overwrite": True}
    assert p.trace.outputs == {"files": ["a.csv", "b.csv"]}


@pytest.mark.parametrize("amount, decision, expected", [
    (99.5, "APPROVED", {"approved": True, "decidedBy": "limit", "comment": ""}),
    (100.01, "APPROVED", {"approved": True, "decidedBy": "person", "comment": "fine"}),
    (5000, "REJECTED", {"approved": False, "decidedBy": "person", "comment": "fine"})])
def test_template_approval_by_amount(amount: float, decision: str, expected: dict[str, Any]) -> None:
    p = Play("approval-by-amount", {"amount": amount, "subject": "Invoice 7"}, decision)
    assert p.trace.outputs == expected
    assert len(p.asked) == (amount > 100)


def test_template_documents_from_folder(studio: Studio) -> None:
    """Over the real engine, because documents are kept by the platform."""
    from tests.test_documents import READER, kind, reading, value

    kind(studio)
    listed = studio.post("/packages/studio/documents-from-folder/1.0.0/installations", {
        "projectId": studio.project, "names": {"connections": {"folder": "inbox"}}})
    [item] = listed["items"]
    assert any("Reviewer role" in e for e in item["errors"]) and item["publishedVersion"] is None
    studio.post("/connections", {"name": "inbox", "connector": "files", "config": {"folder": "inbox"}})
    draft = studio.get(f"/automations/{item['automationId']}/workflow")
    for node in draft["definition"]["nodes"]:
        if node["type"] == "processDocument":
            node["config"] |= {"reviewerRoleId": TENANT_ADMINISTRATOR, "documentType": "invoice"}
    saved = studio.put(f"/automations/{item['automationId']}/workflow", {
        "definition": draft["definition"], "version": draft["version"]})
    studio.post(f"/automations/{item['automationId']}/versions", {"draftVersion": saved["version"]})
    w = new_worker(studio, capabilities=[READER, "connector:files:1"])
    e = studio.start(item["automationId"])["id"]
    pdf = {"name": "a.pdf", "path": "in/a.pdf", "isFolder": False, "sizeBytes": 3}
    seen = []
    for _ in range(4):
        studio.run()
        task = w.claim()
        w.post(f"/tasks/{task['taskId']}/start")
        payload = task["payload"]
        operation = payload.get("operation", "document")
        seen.append(operation)
        w.result(task["taskId"], outputs={
            "listFiles": {"items": [pdf], "more": False}, "moveFile": {"path": "done/a.pdf"},
            "readFile": {"name": "a.pdf", "content": "JVBERi0xLjQKJSVFT0YK", "sizeBytes": 15},
            "document": reading(total=value(119, 1.0), number=value("7"), date=value("2026-12-01"))}[operation])
    studio.run()
    done = studio.execution(e)
    assert seen == ["listFiles", "readFile", "document", "moveFile"], done
    assert done["status"] == "SUCCEEDED" and done["outputs"]["accepted"][0]["file"] == "a.pdf"


# Contents

def test_needs_and_effects_are_named() -> None:
    wf = (Wf().param("limit", "NUMBER", "limit").credential("shop").node("start", "start")
          .node("ask", "httpRequest", method="POST", url="'https://api.example.com/x'", credential="shop")
          .node("other", "httpRequest", method="GET", url="address")
          .node("sql", "connectorOperation", connector="sql", connectorVersion=1, operation="execute", connection="erp")
          .node("sap", "connectorOperation", connector="sap", connectorVersion=1, operation="x", connection="sap")
          .node("desk", "desktopActions", application="client").node("new", "teleport")
          .node("boss", "humanApproval").as_map())
    assert [(n.kind, n.name, n.detail) for n in needs({"x": wf})] == [
        ("CONNECTION", "erp", "sql"), ("CONNECTION", "sap", "sap"), ("CREDENTIAL", "shop", ""),
        ("SETTING", "limit", "NUMBER"), ("APPLICATION", "client", ""), ("ROLE", "boss", "")]
    assert effects({"x": wf}) == [
        "Changes something with SQL database: Change data", "Sends a GET request to an address that is computed",
        "Sends a POST request to api.example.com", "Works in the Windows application 'client'"]
    assert unknown_parts({"x": wf}) == ["the connector 'sap' version 1", "the activity 'teleport'"]


def test_calls_are_fitted_and_circles_refused() -> None:
    def calls(key: str) -> dict[str, Any]:
        return (Wf().node("start", "start").node("call", "invokeWorkflow", automationId=REFERENCE + key, version=0)
                .as_map())

    assert ordered({"a": calls("b"), "b": double().as_map()}) == ["b", "a"]
    with pytest.raises(ValueError, match="circle: a > b > a"):
        ordered({"a": calls("b"), "b": calls("a")})
    target = uuid.uuid4()
    assert fitted(calls("b"), {}, lambda _: (target, 4))["nodes"][1]["config"] == {
        "automationId": str(target), "version": 4}
    waiting = fitted(calls("b"), {}, lambda _: None)["nodes"][1]
    assert waiting["type"] == "openPoint" and "Publish the workflow 'b'" in waiting["config"]["note"]


@pytest.mark.parametrize("text, found", [
    ("password = 'Sommer2026!'", True), ("{'api_key': 'abcdef123456'}", True), ("Bearer abcdefghijklmnop123", True),
    ("-----BEGIN PRIVATE KEY-----", True), ("Enter the password", False), ("credential.password", False),
    ("'password=' + params.x", False)])
def test_plain_secrets_are_noticed(text: str, found: bool) -> None:
    assert bool(secrets({"nodes": [{"config": {"x": text}}]})) is found


# Packages of a tenant

def upload(tenant: Tenant, content: bytes, expected: int = 201, user: str | None = None) -> Any:
    r = tenant.api.client.post(tenant.path("/packages"), content=content, headers={
        **bearer(user or tenant.admin), "Content-Type": "application/octet-stream"})
    assert r.status_code == expected, r.text
    return r.json()


def trust(tenant: Tenant, key: Ed25519PrivateKey = KEY, name: str = "Acme") -> None:
    tenant.post("/trusted-publishers", {"name": name, "fingerprint": fingerprint(public_key(key))})


def install(studio: Studio, version: str = "1.0.0", expected: int = 201, **body: Any) -> Any:
    return studio.post(
        f"/packages/acme/double/{version}/installations", {"projectId": studio.project, **body}, expected
    )


def test_only_packages_of_trusted_publishers_come_in(studio: Studio) -> None:
    refused = upload(studio, package(), 409)
    assert refused["type"].endswith(":publisher-not-trusted") and refused["publisher"] == "Acme"
    assert refused["fingerprint"] == fingerprint(public_key(KEY))
    trust(studio)
    detail = upload(studio, package())
    assert detail["package"]["publisher"] == "Acme" and detail["readme"] == "# Hello" and detail["problems"] == []
    assert "already here" in upload(studio, package(summary="Changed"), 409)["detail"]
    assert "with a connector" not in upload(studio, b"nothing", 400)["detail"]
    # Another trusted publisher cannot take over the name.
    trust(studio, OTHER_KEY, "Other")
    assert "signed with another key" in upload(studio, package("9.0.0", OTHER_KEY), 409)["detail"]
    upload(studio, package(id="studio/double"), 400)
    # Withdrawing the trust stops installations, not what is there.
    done = install(studio, publish=True)["items"][0]
    for p in studio.get("/trusted-publishers"):
        studio.delete(f"/trusted-publishers/{p['id']}")
    assert "not trusted any more" in install(studio, expected=409, prefix="Again")["detail"]
    assert studio.start(done["automationId"], n=4)["id"]
    studio.delete("/packages/acme/double/1.0.0")
    studio.delete("/packages/acme/double/1.0.0", 404)
    assert {"PACKAGE_PUBLISHER_TRUSTED", "PACKAGE_UPLOADED", "PACKAGE_INSTALLED", "PACKAGE_PUBLISHER_REMOVED",
            "PACKAGE_DELETED"} <= set(studio.audited())


def test_permissions_and_isolation(studio: Studio, api: Api) -> None:
    developer, viewer = studio.with_role(AUTOMATION_DEVELOPER), studio.with_role(VIEWER)
    trust(studio)
    upload(studio, package(), 403, developer)
    upload(studio, package())
    assert "acme/double" in [p["packageId"] for p in studio.get("/packages", user=developer)]
    studio.get("/packages", 403, viewer)
    studio.post("/packages/acme/double/1.0.0/installations", {"projectId": studio.project}, 403, developer)
    studio.post("/trusted-publishers", {"name": "x", "fingerprint": fingerprint(public_key(KEY))}, 403, developer)
    other = Tenant(api)
    assert {p["packageId"].split("/")[0] for p in other.get("/packages")} == {"studio"}
    assert other.get("/trusted-publishers") == [] and other.get("/package-installations") == []
    other.get("/packages/acme/double/1.0.0", 404)
    other.post("/packages/studio/approval-by-amount/1.0.0/installations", {"projectId": studio.project}, 400)


def test_an_update_does_not_overwrite_changes_unasked(studio: Studio) -> None:
    trust(studio)
    upload(studio, package())
    installed = install(studio, publish=True, prefix="Test")
    [item] = installed["items"]
    assert (item["automationName"], item["publishedVersion"], item["changed"]) == ("Test Double", 1, False)
    upload(studio, package("1.1.0", workflow=double().var("x", "INTEGER", "1")))
    [listed] = studio.get("/package-installations")
    assert (listed["version"], listed["newest"]) == ("1.0.0", "1.1.0")

    path = f"/package-installations/{installed['id']}/update"
    updated = studio.post(path, {"version": "1.1.0"}, 200)
    assert (updated["version"], updated["items"][0]["publishedVersion"]) == ("1.1.0", 1)  # only the draft changed
    draft = studio.get(f"/automations/{item['automationId']}/workflow")
    assert [v["name"] for v in draft["definition"]["variables"]] == ["x"]

    changed = {**draft["definition"], "variables": [{"name": "mine", "type": "INTEGER", "initialValue": "2"}]}
    studio.put(f"/automations/{item['automationId']}/workflow", {"definition": changed,
                                                                "version": draft["version"]})
    refused = studio.post(path, {"version": "1.0.0"}, 409)
    assert refused["changed"] == ["Test Double"] and "Somebody changed" in refused["detail"]
    kept = studio.post(path, {"version": "1.0.0", "changed": "keep"}, 200)
    assert (kept["version"], kept["items"][0]["changed"]) == ("1.0.0", True)
    replaced = studio.post(path, {"version": "1.1.0", "changed": "replace", "publish": True}, 200)
    assert (replaced["items"][0]["changed"], replaced["items"][0]["publishedVersion"]) == (False, 2)


def test_a_platform_that_does_not_fit_is_named(studio: Studio) -> None:
    trust(studio)
    sap = Wf().node("start", "start").node("x", "connectorOperation", connector="sap", connectorVersion=1,
                                           operation="x", connection="c", inputs={}).link("start>x")
    problems = upload(studio, package(workflow=sap, requires={"platform": ">=7"}))["problems"]
    assert problems == ["It needs a platform with version >=7; this is 0.1.0.",
                        "The platform does not have the connector 'sap' version 1."]
    assert "needs a platform" in install(studio, expected=409)["detail"]


def test_a_package_travels_from_one_tenant_to_another(
    studio: Studio, api: Api, platform: Any, clock: Any, postgres: str, store: VaultSecretStore,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(platform.packages, "_store", store)
    child = studio.published("Double it", double().as_map())
    parent = (Wf().arg("n", "INTEGER").out("result", "INTEGER").var("r", "INTEGER", "0").var("note", "STRING", "''")
              .node("start", "start")
              .node("call", "invokeWorkflow", automationId=child, version=1, inputs={"n": "n"}, outputs={"r": "twice"})
              .node("ask", "humanApproval", title="'Is ' + string(r) + ' right?'", commentVariable="note",
                    assigneeRoleId=TENANT_ADMINISTRATOR)
              .node("end", "end", outputs={"result": "r"}).node("no", "end", outputs={"result": "0"})
              .link("start>call", "call>ask", "ask:approved>end", "ask:rejected>no"))
    main = studio.published("Ask for double", parent.as_map())
    body = {"automationId": main, "packageId": "tenant-a/ask", "version": "1.0.0", "name": "Ask", "summary": "Asks",
            "publisher": "Tenant A", "license": "Internal", "readme": "# Ask"}
    assert studio.get("/packages/own-key") == {"fingerprint": None}
    r = api.client.post(studio.path("/packages/create"), json=body, headers=bearer(studio.admin))
    assert r.status_code == 200 and 'filename="tenant-a-ask-1.0.0.studiopkg"' in r.headers["content-disposition"]
    p = unpack(r.content)
    mark = studio.get("/packages/own-key")["fingerprint"]
    assert p.fingerprint == mark and [w["key"] for w in p.manifest["workflows"]] == ["ask-for-double", "double-it"]
    everything = b"".join(p.files.values()).decode()
    assert child not in everything and TENANT_ADMINISTRATOR not in everything  # nothing of this tenant travels
    # The private key is only in the secret store.
    assert "seed" not in str(studio.owner("select row_to_json(k)::text from signing_key k where tenant_id = %s",
                                          studio.id))

    # Its own packages need no extra trust; others have to decide.
    upload(studio, r.content)
    other = Studio(api, platform, clock, postgres)
    upload(other, r.content, 409)
    other.post("/trusted-publishers", {"name": "Tenant A", "fingerprint": mark})
    upload(other, r.content)
    installed = other.post("/packages/tenant-a/ask/1.0.0/installations", {"projectId": other.project})
    items = {i["key"]: i for i in installed["items"]}
    assert items["double-it"]["publishedVersion"] == 1  # others call it, so it is published
    assert ["Approver role is required" in e for e in items["ask-for-double"]["errors"]] == [True]
    path = f"/automations/{items['ask-for-double']['automationId']}"
    draft = other.get(f"{path}/workflow")
    for node in draft["definition"]["nodes"]:
        if node["type"] == "humanApproval":
            node["config"]["assigneeRoleId"] = TENANT_ADMINISTRATOR
    saved = other.put(f"{path}/workflow", {"definition": draft["definition"], "version": draft["version"]})
    other.post(f"{path}/versions", {"draftVersion": saved["version"]})
    e = other.start(items["ask-for-double"]["automationId"], n=21)["id"]
    other.run()
    [approval] = other.get("/approvals")
    assert approval["title"] == "Is 42 right?"
    other.post(f"/approvals/{approval['id']}/decision", {"decision": "APPROVED"}, 200)
    other.run()
    assert other.execution(e)["outputs"] == {"result": 42}


def test_secrets_do_not_travel(studio: Studio, store: VaultSecretStore) -> None:  # noqa: F811
    leaky = (Wf().var("x", "STRING", "''").node("start", "start")
             .node("set", "assign", assignments=assign(x="'password=Sommer2026!'")).node("end", "end")
             .link("start>set", "set>end"))
    body = {"automationId": studio.published("Leaky", leaky.as_map()), "packageId": "a/leaky", "version": "1.0.0",
            "name": "x", "summary": "x", "publisher": "x", "license": "x"}
    refused = studio.post("/packages/create", body, 409)
    assert "password or key in plain text" in refused["detail"] and "Sommer" not in str(refused)
    unpublished = studio.post(f"/projects/{studio.project}/automations", {"name": "New", "criticality": "LOW"})["id"]
    assert "Publish" in studio.post("/packages/create", {**body, "automationId": unpublished}, 409)["detail"]


# Connectors from others

@pytest.fixture
def built(tmp_path: Path) -> Path:
    key = tmp_path / "key.pem"
    extensions.main(["keygen", str(key)])
    extensions.main(["build", str(EXAMPLE), "--key", str(key), "--out", str(tmp_path)])
    return tmp_path / "example-format-checks-1.0.0.studiopkg"


@pytest.fixture
def loaded(built: Path) -> Iterator[list[str]]:
    folder = built.parent / "extensions"
    extensions.main(
        ["add", str(built), "--folder", str(folder), "--trust", str(unpack(built.read_bytes()).fingerprint)]
    )
    added = load(folder, "0.1.0")
    yield added
    for key in added:
        del CONNECTORS[key]
        MANIFESTS[:] = [m for m in MANIFESTS if m["key"] != key]


def test_the_operator_decides_whom_to_trust(built: Path, capsys: pytest.CaptureFixture[str]) -> None:
    folder = built.parent / "extensions"
    with pytest.raises(SystemExit, match="Nobody trusts this publisher"):
        extensions.main(["add", str(built), "--folder", str(folder)])
    assert not list(folder.glob("*.studiopkg"))
    extensions.main(["inspect", str(built)])
    said = capsys.readouterr().out
    assert "iban: Check an IBAN" in said and "connector/worker/connector.py" in said
    with pytest.raises(SystemExit, match="exists already"):
        extensions.main(["keygen", str(built.parent / "key.pem")])
    # A package that nobody trusts, or that was changed, does not stop the platform from starting.
    folder.mkdir(exist_ok=True)
    (folder / "a.studiopkg").write_bytes(built.read_bytes())
    (folder / "trusted.json").write_text("not JSON")
    assert load(folder, "0.1.0") == []
    (folder / "trusted.json").unlink()
    (folder / "b.studiopkg").write_bytes(b"broken")
    assert load(folder, "0.1.0") == []


def test_an_extension_is_used_like_any_connector(studio: Studio, loaded: list[str]) -> None:
    assert loaded == ["format-checks"]
    offered = {m["key"]: m for m in studio.get("/connectors")}
    assert offered["format-checks"]["extension"]["package"] == "example/format-checks"
    assert "extension" not in offered["sql"]
    studio.post("/connections", {"name": "checks", "connector": "format-checks", "config": {"countries": "DE FR"}})
    wf = (Wf().arg("number", "STRING").out("valid", "BOOLEAN").var("r", "OBJECT", "{}").node("start", "start")
          .node("check", "connectorOperation", connector="format-checks", connectorVersion=1, operation="iban",
                connection="checks", inputs={"number": "number"}, resultVariable="r")
          .node("end", "end", outputs={"valid": "bool(r.valid)"}).link("start>check", "check>end"))
    e = studio.start(studio.published("Check", wf.as_map()), number="DE89 3704 0044 0532 0130 00")["id"]
    studio.run()
    assert new_worker(studio, "Without", capabilities=["connector:sql:1"]).claim() is None
    w = new_worker(studio, "With", capabilities=["connector:format-checks:1"])
    task = w.claim()
    assert task["payload"]["config"] == {"countries": "DE FR"}
    w.post(f"/tasks/{task['taskId']}/start")
    w.result(task["taskId"], outputs={"valid": True, "country": "DE", "formatted": "DE89"})
    studio.run()
    assert studio.execution(e)["outputs"] == {"valid": True}


def test_an_extension_cannot_replace_a_connector(built: Path) -> None:
    example = unpack(built.read_bytes())
    m = json.loads(example.files["connector/manifest.json"])

    def with_manifest(**changes: Any) -> Package:
        files = {**example.files, "connector/manifest.json": json.dumps({**m, **changes}).encode()}
        return Package(example.manifest, files, example.public_key)

    folder = built.parent / "taken"
    folder.mkdir()
    (folder / "trusted.json").write_text(json.dumps({str(example.fingerprint): "Example"}))
    key = extensions.read_key(built.parent / "key.pem")
    (folder / "x.studiopkg").write_bytes(pack(example.manifest, with_manifest(key="sql").files, key))
    assert load(folder, "0.1.0") == [] and CONNECTORS["sql"].name == "SQL database"
    for wrong in ({"key": "A B"}, {"version": "1"}, {"operations": []}, {"credentialTypes": ["PASSWORD"]},
                  {"config": [{"name": "x", "label": "X", "type": "FILE"}]}, {"errors": {"bad code": "x"}},
                  {"operations": [{**m["operations"][0], "repeatable": "yes"}]},
                  {"operations": [{**m["operations"][0], "internal": True}]}):
        with pytest.raises(PackageError, match="manifest is not usable"):
            manifest_of(with_manifest(**wrong))
