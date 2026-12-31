"""The final acceptance of the specification (Phase 9, G), one step after the other in one installation.

The numbers in the names are those of the twelve points. Steps build on each other, so they run in this order.
"""

import base64
import contextlib
import hashlib
import io
import itertools
import json
import os
import subprocess
import sys
import threading
import time
import uuid
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from playwright.sync_api import Browser, expect

from conftest import (
    ADMIN,
    AUTH,
    BASH,
    FAILED,
    PICTURES,
    ROOT,
    STATE,
    STUDIO,
    Installation,
    Orders,
    Person,
    one_time_code,
    run,
    write,
)

BOSS, DEVELOPER, VIEWER, STRANGER = (f"{n}@example.test" for n in ("boss", "developer", "viewer", "stranger"))
PASSWORD = STATE.setdefault("password", "Test-Only-" + uuid.uuid4().hex[:12])
SAMPLES = ROOT / "backend-py" / "tests" / "data" / "automation_anywhere"


class World:
    """What the steps leave for those after them."""

    def __init__(self) -> None:
        self.people: dict[str, Person] = {}
        self.ids: dict[str, str] = STATE.setdefault("ids", {})

    @property
    def tenant(self) -> str:
        return self.ids["tenant"]

    def path(self, suffix: str) -> str:
        return f"/tenants/{self.tenant}{suffix}"


@pytest.fixture(scope="module")
def world() -> World:
    return World()


@pytest.fixture(autouse=True)
def remembered(installation: Installation, world: World, request: pytest.FixtureRequest) -> Iterator[None]:
    """After every step, so that a later run can go on from here (E2E_ATTACH). After a failure also what everybody
    has on the screen."""
    yield
    write(installation.folder / "state.json", STATE)
    if request.node.stash.get(FAILED, False):
        PICTURES.mkdir(exist_ok=True)
        for name, someone in world.people.items():
            someone.page.screenshot(path=PICTURES / f"{request.node.name[:40]}-{name.split('@')[0]}.png")


@pytest.fixture(scope="module")
def person(installation: Installation, browser: Browser, world: World) -> Any:
    def find(email: str) -> Person:
        if email not in world.people:
            if email not in STATE.setdefault("known", []):
                installation.person(email, PASSWORD)
                STATE["known"].append(email)
            world.people[email] = Person(browser, email, PASSWORD).sign_in()
            world.people[email].page.wait_for_url(f"https://{STUDIO}/**")
            expect(world.people[email].page.get_by_text("STUDIO AUTOMATION").first).to_be_visible()
        return world.people[email]

    return find


# Installation and people

def test_the_first_administrator_signs_in_with_a_second_factor(installation: Installation, browser: Browser,
                                                               world: World) -> None:
    said = installation.script("first-admin.sh")
    first = said.split("Password: ")[1].split()[0]
    admin = Person(browser, ADMIN, first).sign_in()
    page = admin.page
    chosen = "Much-Longer-" + uuid.uuid4().hex
    for _ in range(3):  # Keycloak decides about the order of its questions
        page.wait_for_load_state()
        if page.locator("#password-new").is_visible():
            page.locator("#password-new").fill(chosen)
            page.locator("#password-confirm").fill(chosen)
            page.locator("[type=submit]").first.click()
        elif page.locator("#mode-manual").is_visible():
            page.locator("#mode-manual").click()
            page.locator("#totp").fill(one_time_code(page.locator("#kc-totp-secret-key").inner_text()))
            page.locator("[type=submit]").first.click()
        elif page.locator("#firstName").is_visible():
            page.locator("#firstName").fill("First")
            page.locator("#lastName").fill("Administrator")
            page.locator("[type=submit]").first.click()
        else:
            break
    page.wait_for_url(f"https://{STUDIO}/**")
    admin.sees("Platform administration")
    world.people[ADMIN] = admin


def test_a_platform_administrator_creates_a_tenant(world: World, person: Any) -> None:
    admin = world.people[ADMIN]
    organization = admin.api("POST", "/platform/organizations", {"name": "Example Ltd", "slug": "example"}, 201)
    tenant = admin.api("POST", "/platform/tenants", {
        "organizationId": organization["id"], "name": "Finance", "slug": "finance", "initialAdminEmail": BOSS,
        "initialAdminDisplayName": "Boss"}, 201)
    world.ids["tenant"] = tenant["id"]
    boss = person(BOSS)
    boss.sees("Dashboard")
    roles = {r["name"]: r["id"] for r in boss.api("GET", world.path("/roles"))}
    for email, role in ((DEVELOPER, "Automation Developer"), (VIEWER, "Viewer")):
        member = boss.api("POST", world.path("/members"), {"email": email, "displayName": email.split("@")[0]}, 201)
        boss.api("POST", world.path("/role-assignments"), {"roleId": roles[role], "userId": member["userId"]}, 201)
    workspace = boss.api("POST", world.path("/workspaces"), {"name": "Accounting"}, 201)["id"]
    world.ids["workspace"] = workspace
    world.ids["project"] = boss.api("POST", world.path(f"/workspaces/{workspace}/projects"), {"name": "Orders"}, 201)[
        "id"
    ]
    for name, kind in (("Test", "TEST"), ("Production", "PRODUCTION")):
        world.ids[name] = boss.api("POST", world.path("/environments"), {"name": name, "type": kind}, 201)["id"]


# 3. An authenticated worker

@pytest.fixture(scope="module")
def worker(
    installation: Installation, world: World, person: Any, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[Any]:
    """The real worker program, which checks the certificate of the platform."""
    boss, home = person(BOSS), tmp_path_factory.mktemp("worker")
    boss.go(f"/t/{world.tenant}/workers")
    boss.click("New worker")
    boss.page.get_by_role("textbox", name="Name", exact=True).fill(f"Robot {uuid.uuid4().hex[:6]}")
    boss.click("Create and show key")
    key = boss.page.locator("text=/^wrk_reg_/").first.inner_text()
    env = {**os.environ, "SSL_CERT_FILE": str(installation.certificate())}  # it trusts nobody else
    program = [sys.executable, "-m", "studio_worker.main"]
    folder = ROOT / "worker-py"
    subprocess.run([*program, "register", "--home", str(home), "--server", f"https://{STUDIO}", "--key", "-"],
                   input=key.encode(), cwd=folder, env=env, check=True, capture_output=True)
    log = (home / "worker-output.log").open("wb")

    def start() -> subprocess.Popen[bytes]:
        env["SSL_CERT_FILE"] = str(installation.certificate())  # another one after the restore
        return subprocess.Popen([*program, "run", "--home", str(home), "--slots", "2", "--session", "unattended"],
                                cwd=folder, env=env, stdout=log, stderr=log)

    class Running:
        process = start()

        def kill(self) -> None:
            for p in _family(self.process.pid):
                p.kill()

        def again(self) -> None:
            self.process = start()

    running = Running()
    yield running
    running.kill()
    log.close()


def _family(pid: int) -> list[Any]:
    import psutil
    try:
        parent = psutil.Process(pid)
        return [*parent.children(recursive=True), parent]
    except psutil.NoSuchProcess:
        return []


def order(shop: str) -> dict[str, Any]:
    """Registers a supplier on a website and writes the order into a database."""
    steps = [{"action": "fill", "selector": "#name", "value": "vendor"},
             {"action": "select", "selector": "#country", "value": "'DE'"},
             {"action": "fill", "selector": "#email", "value": "'orders@example.test'"},
             {"action": "check", "selector": "#terms"}, {"action": "click", "selector": "#submit"},
             {"action": "expectText", "selector": "#result", "value": "'Registered'"},
             {"action": "extractText", "selector": "#reference", "name": "reference"}]
    return {
        "schemaVersion": "1.0",
        "description": "Registers a supplier and stores the order",
        "arguments": [
            {"name": "vendor", "direction": "IN", "type": "STRING", "required": True},
            {"name": "amount", "direction": "IN", "type": "NUMBER", "required": True, "constraint": "value > 0.0"},
            {"name": "reference", "direction": "OUT", "type": "STRING", "required": True},
        ],
        "variables": [{"name": "page", "type": "OBJECT", "initialValue": "{}"}],
        "parameters": [],
        "nodes": [
            {"id": "start", "type": "start", "label": "Start", "config": {}},
            {
                "id": "register",
                "type": "browserActions",
                "label": "Register the supplier",
                "config": {
                    "startUrl": f"'{shop}'",
                    "steps": steps,
                    "browser": "chrome",
                    "display": "headless",
                    "resultVariable": "page",
                },
            },
            {
                "id": "store",
                "type": "connectorOperation",
                "label": "Store the order",
                "config": {
                    "connector": "sql",
                    "connectorVersion": 1,
                    "operation": "execute",
                    "connection": "orders",
                    "inputs": {
                        "statement": "insert into orders values (:reference, :amount, :vendor)",
                        "expectedRows": "1",
                        "parameters": "{'reference': page.extracted.reference, 'amount': amount, 'vendor': vendor}",
                    },
                },
            },
            {
                "id": "end",
                "type": "end",
                "label": "End",
                "config": {"outputs": {"reference": "string(page.extracted.reference)"}},
            },
        ],
        "connections": [
            {"source": a, "sourcePort": "next", "target": b}
            for a, b in (("start", "register"), ("register", "store"), ("store", "end"))
        ],
        "layout": {
            "start": {"x": 0, "y": 0},
            "register": {"x": 260, "y": 0},
            "store": {"x": 520, "y": 0},
            "end": {"x": 780, "y": 0},
        },
    }


def test_1_a_user_creates_and_publishes_a_workflow(world: World, person: Any, shop: str, orders: Orders,
                                                   tmp_path: Path) -> None:
    boss, developer = person(BOSS), person(DEVELOPER)
    if ids := [c["id"] for c in boss.api("GET", world.path("/connections"))]:  # an earlier attempt got this far
        boss.api("DELETE", world.path(f"/connections/{ids[0]}"), expected=204)
    for known in boss.api("GET", world.path("/credentials")):
        boss.api("DELETE", world.path(f"/credentials/{known['id']}"), expected=204)
    credential = boss.api("POST", world.path("/credentials"), {
        "name": "orders", "type": "BASIC", "allowedHosts": ["127.0.0.1"],
        "values": {"username": "postgres", "password": Orders.PASSWORD}}, 201)["id"]
    boss.api("POST", world.path("/connections"), {
        "name": "orders", "connector": "sql", "credentialId": credential, "config": {
            "database": "postgresql", "host": "127.0.0.1", "port": orders.port, "name": "postgres", "tls": "off"}}, 201)

    page = developer.page
    developer.go(f"/t/{world.tenant}/automations")
    developer.click("Register automation")
    developer.choose("Workspace", "Accounting")
    developer.choose("Project", "Orders")
    name = f"Order to supplier {uuid.uuid4().hex[:4]}"
    page.get_by_role("textbox", name="Name", exact=True).fill(name)
    page.get_by_role("dialog").get_by_role("button", name="Save").click()
    developer.click("Open in Studio", role="link")
    page.get_by_test_id("palette-log").wait_for()
    # First by hand: an activity from the list, which has to be connected before it can be published.
    page.get_by_test_id("palette-log").dblclick()
    added = page.locator("[data-testid^=node-log]")
    expect(added).to_have_count(1)
    developer.click("Undo")
    expect(added).to_have_count(0)
    page.keyboard.press("Control+y")
    expect(added).to_have_count(1)
    page.get_by_role("button", name="Publish").wait_for()
    expect(page.get_by_role("button", name="Publish")).to_be_disabled()
    # Then the whole workflow from a file.
    page.once("dialog", lambda d: d.accept())
    page.get_by_test_id("import-file").set_input_files(write(tmp_path / "order.json", order(shop)))
    expect(page.get_by_test_id("node-register")).to_be_visible()
    developer.click("Save")
    expect(page.get_by_role("button", name="Publish")).to_be_enabled()
    developer.click("Publish")
    page.get_by_role("dialog").get_by_role("button", name="Publish").click()
    developer.sees("v1")
    world.ids["order"] = page.url.split("/automations/")[1].split("/")[0]


def company(name: str) -> str:
    """A new one every time: the portal gives the same company the same reference."""
    return f"{name} {uuid.uuid4().hex[:4]} Ltd"


def run_it(
    someone: Person, world: World, environment: str, inputs: dict[str, Any], automation: str = "order"
) -> dict[str, Any]:
    e = someone.api("POST", world.path("/executions"), {
        "automationId": world.ids[automation], "environmentId": world.ids.get(environment), "inputs": inputs}, 201)
    return ended(someone, world, e["id"])


def started(someone: Person, world: World, name: str, definition: dict[str, Any]) -> dict[str, Any]:
    """Publishes a new workflow without inputs and starts it."""
    made = someone.api("POST", world.path(f"/projects/{world.ids['project']}/automations"),
                       {"name": company(name), "criticality": "LOW"}, 201)
    saved = someone.api("PUT", world.path(f"/automations/{made['id']}/workflow"), {"definition": definition})
    someone.api("POST", world.path(f"/automations/{made['id']}/versions"), {"draftVersion": saved["version"]}, 201)
    e: dict[str, Any] = someone.api("POST", world.path("/executions"), {
        "automationId": made["id"], "environmentId": world.ids["Test"], "inputs": {}}, 201)
    return e


def ended(someone: Person, world: World, execution: str, seconds: float = 90) -> dict[str, Any]:
    limit = time.monotonic() + seconds
    while time.monotonic() < limit:
        found: dict[str, Any] = someone.api("GET", world.path(f"/executions/{execution}"))["execution"]
        if found["endedAt"]:
            return found
        time.sleep(0.5)
    raise AssertionError(someone.api("GET", world.path(f"/executions/{execution}")))


def test_2_to_5_a_worker_does_the_work_and_the_result_is_right(
    world: World, person: Any, worker: Any, shop: str, orders: Orders
) -> None:
    """Started in the browser; the result is looked up in the company's database, not in the platform."""
    developer = person(DEVELOPER)
    page = developer.page
    developer.go(f"/t/{world.tenant}/automations/{world.ids['order']}")
    developer.click("Run")
    developer.choose("Environment", "Test")
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("vendor").fill("Müller & Söhne")
    dialog.get_by_label("amount").fill("119.5")
    dialog.get_by_role("button", name="Run").click()
    page.wait_for_url("**/executions/*")
    world.ids["first"] = page.url.rsplit("/", 1)[1].split("?")[0]
    developer.sees("SUCCEEDED", 90)
    [(reference, amount, vendor)] = orders.sql("select reference, amount, vendor from orders")
    assert (float(amount), vendor) == (119.5, "Müller & Söhne") and reference.startswith("VEN-")
    found = developer.api("GET", world.path(f"/executions/{world.ids['first']}"))
    assert found["execution"]["outputs"] == {"reference": reference}
    assert [t["toStatus"] for t in found["transitions"]][-1] == "SUCCEEDED"


def test_6_errors_are_handled_safely(world: World, person: Any, worker: Any, shop: str, orders: Orders) -> None:
    developer = person(DEVELOPER)
    refused = run_it(developer, world, "Test", {"vendor": "X", "amount": -5})
    assert refused["status"] == "FAILED" and "amount" in refused["error"]["message"]
    # The same reference again: the database refuses it, nothing is changed, and the reason is told.
    failed = run_it(developer, world, "Test", {"vendor": "Müller & Söhne", "amount": 7})
    assert (failed["status"], failed["error"]["code"]) == ("FAILED", "SqlError")
    assert len(orders.sql("select 1 from orders")) == 1
    developer.go(f"/t/{world.tenant}/executions/{failed['id']}")
    developer.sees("SqlError")


def test_7_nothing_is_done_twice(
    world: World, person: Any, worker: Any, shop: str, installation: Installation, orders: Orders
) -> None:
    developer, twice = person(DEVELOPER), company("Twice")
    body = {
        "automationId": world.ids["order"],
        "environmentId": world.ids["Test"],
        "inputs": {"vendor": twice, "amount": 1},
    }
    key = str(uuid.uuid4())
    once = developer.api("POST", world.path("/executions"), body, 201, **{"Idempotency-Key": key})
    again = developer.api("POST", world.path("/executions"), body, 200, **{"Idempotency-Key": key})
    assert once["id"] == again["id"] and ended(developer, world, once["id"])["status"] == "SUCCEEDED"
    assert len(orders.sql(f"select 1 from orders where vendor = '{twice}'")) == 1

    # A worker that dies in the middle: nobody knows what it did, so nobody repeats it.
    slow = {
        "schemaVersion": "1.0",
        "arguments": [],
        "variables": [],
        "parameters": [],
        "nodes": [
            {"id": "start", "type": "start", "label": "Start", "config": {}},
            {
                "id": "slow",
                "type": "connectorOperation",
                "label": "Slow work",
                "config": {
                    "connector": "sql",
                    "connectorVersion": 1,
                    "operation": "execute",
                    "connection": "orders",
                    "operationTimeoutSeconds": 60,
                    "inputs": {"statement": "insert into orders select 'SLOW', 1, pg_sleep(20)::text"},
                },
            },
            {"id": "end", "type": "end", "label": "End", "config": {"outputs": {}}},
        ],
        "connections": [
            {"source": "start", "sourcePort": "next", "target": "slow"},
            {"source": "slow", "sourcePort": "next", "target": "end"},
        ],
        "layout": {},
    }
    e = started(developer, world, "Slow", slow)
    for _ in range(60):
        tasks = developer.api("GET", world.path(f"/executions/{e['id']}/worker-tasks"))
        if tasks and tasks[0]["status"] == "RUNNING":
            break
        time.sleep(0.5)
    time.sleep(2)
    worker.kill()
    worker.again()
    unclear = ended(developer, world, e["id"], 120)
    assert unclear["status"] == "UNKNOWN" and "stopped reporting" in unclear["error"]["message"], unclear["error"]
    assert len(developer.api("GET", world.path(f"/executions/{e['id']}/worker-tasks"))) == 1


def test_8_only_who_may_can(world: World, person: Any, worker: Any, shop: str, orders: Orders) -> None:
    developer, boss, viewer = person(DEVELOPER), person(BOSS), person(VIEWER)
    # Production wants a release, and the developer cannot approve it.
    early = run_it(developer, world, "Production", {"vendor": "Early", "amount": 1})
    assert early["status"] == "FAILED" and "not released" in early["error"]["message"]
    asked = developer.api("GET", world.path("/releases?status=REQUESTED"))["items"]
    release = asked[0] if asked else developer.api("POST", world.path("/releases"), {
        "automationId": world.ids["order"], "versionNumber": 1, "environmentId": world.ids["Production"],
        "notes": "Tested with three orders", "moveTriggers": True}, 201)
    developer.api("POST", world.path(f"/releases/{release['id']}/decision"), {"approved": True, "comment": ""}, 403)
    boss.go(f"/t/{world.tenant}/releases")
    boss.sees("Order to supplier")
    boss.click("Decide")
    boss.click("Approve")
    boss.page.get_by_role("dialog").get_by_role("textbox", name="Comment").fill("Looks right")
    boss.click("Approve")
    boss.sees("Nothing waits for an approval.")
    real = world.ids["real"] = company("Real")
    done = run_it(developer, world, "Production", {"vendor": real, "amount": 42})
    assert done["status"] == "SUCCEEDED", done["error"]
    world.ids["production"] = done["id"]
    # Somebody who may only look.
    viewer.go(f"/t/{world.tenant}/automations/{world.ids['order']}")
    viewer.sees("View workflow")
    assert viewer.page.get_by_role("button", name="Run").count() == 0
    viewer.api("POST", world.path("/executions"), {"automationId": world.ids["order"], "inputs": {}}, 403)
    # Somebody from outside, with a valid account of the company but without access.
    stranger = person(STRANGER)
    stranger.sees("has not been provisioned")
    stranger.api("GET", world.path("/automations"), expected=403)


def test_9_administrators_see_audit_and_evidence(world: World, person: Any) -> None:
    boss = person(BOSS)
    boss.go(f"/t/{world.tenant}/executions/{world.ids['production']}")
    boss.sees(world.ids["real"])
    boss.page.get_by_role("tab", name="Evidence").click()
    expect(boss.page.locator("img[src^='blob:']").first).to_be_visible()
    with boss.page.expect_download() as download:
        boss.click("More")
        boss.page.get_by_role("menuitem", name="Download everything as evidence").click()
    package = zipfile.ZipFile(io.BytesIO(Path(download.value.path()).read_bytes()))
    sums = json.loads(package.read("manifest.json"))["sha256"]
    assert len(sums) >= 4 and all(hashlib.sha256(package.read(n)).hexdigest() == s for n, s in sums.items())
    boss.go(f"/t/{world.tenant}/audit")
    boss.click("Verify integrity")
    boss.sees("every hash matches")


def test_10_a_bot_is_migrated_and_compared(world: World, person: Any) -> None:
    """A bot that the vendor of Automation Anywhere publishes as an example, unchanged."""
    boss = person(BOSS)
    # What Java's rules for this format say, on which the bot was built.
    given, right = {"sDate": "2026-02-03"}, {"sResolvedDate": "Tue, 3 Feb 2026 00:00:00 GMT"}
    project = boss.api("POST", world.path("/migration-projects"), {
        "name": company("First bots"), "targetProjectId": world.ids["project"], "timeZone": "UTC"}, 201)["id"]
    r = boss.context.request.post(
        f"https://{STUDIO}/api/v1{world.path(f'/migration-projects/{project}/exports?name=DateResolver')}",
        data=(SAMPLES / "DateResolver.json").read_bytes(),
        headers={"Authorization": f"Bearer {boss.token}", "Content-Type": "application/octet-stream"},
    )
    assert r.status == 201, r.text()
    [bot] = boss.api("GET", world.path(f"/migration-projects/{project}"))["bots"]
    converted = boss.api("POST", world.path(f"/migration-bots/{bot['id']}/conversion"), {"replaceChanges": False})
    assert converted["openPoints"] == 0 and converted["draftErrors"] == []
    automation = converted["bot"]["automationId"]
    draft = boss.api("GET", world.path(f"/automations/{automation}/workflow"))
    boss.api("POST", world.path(f"/automations/{automation}/versions"), {"draftVersion": draft["version"]}, 201)
    world.ids["migrated"] = automation
    first = run_it(boss, world, "Test", given, "migrated")
    assert first["status"] == "SUCCEEDED", first["error"]
    boss.api(
        "POST",
        world.path(f"/migration-bots/{bot['id']}/tests"),
        {"name": "a date", "inputs": given, "expected": {"status": "SUCCEEDED", "outputs": right}},
        201,
    )
    [case] = boss.api("GET", world.path(f"/migration-bots/{bot['id']}/tests"))
    boss.api("PUT", world.path("/migration-tests/agreement"), {"caseIds": [case["id"]], "agreed": True}, 204)
    boss.api("POST", world.path(f"/migration-bots/{bot['id']}/test-runs"), {"environmentId": world.ids["Test"]}, 201)
    for _ in range(60):
        [case] = boss.api("GET", world.path(f"/migration-bots/{bot['id']}/tests"))
        if case["lastRun"] and case["lastRun"]["finishedAt"]:
            break
        time.sleep(0.5)
    assert case["lastRun"]["passed"] is True and case["lastRun"]["differences"] == [], case


def packaged(key: Ed25519PrivateKey, publisher: str, added: bytes = b"") -> bytes:
    """A workflow from another company, packed as ADR-0019 describes it, without the platform's own program.
    ``added``: what somebody writes into it after the signature."""
    workflow = {
        "schemaVersion": "1.0", "variables": [], "parameters": [], "layout": {},
        "arguments": [{"name": "n", "direction": "IN", "type": "INTEGER", "required": True},
                      {"name": "twice", "direction": "OUT", "type": "INTEGER", "required": True}],
        "nodes": [{"id": "start", "type": "start", "label": "Start", "config": {}},
                  {"id": "end", "type": "end", "label": "End", "config": {"outputs": {"twice": "n * 2"}}}],
        "connections": [{"source": "start", "sourcePort": "next", "target": "end"}]}
    files = {"README.md": b"# Doubles a number\n\n1. Run it.", "workflows/double.json": json.dumps(workflow).encode()}
    description = json.dumps({
        "format": 1, "id": f"{publisher}/double", "version": "1.0.0", "kind": "WORKFLOWS",
        "name": f"Double by {publisher}", "summary": "Doubles a number.", "publisher": publisher, "license": "MIT",
        "requires": {"platform": ">=0.1"},
        "workflows": [{"key": "double", "name": f"Double by {publisher}", "description": "n * 2", "calls": []}],
        "files": {name: hashlib.sha256(content).hexdigest() for name, content in files.items()}}).encode()
    signature = json.dumps({
        "algorithm": "Ed25519", "publicKey": base64.b64encode(key.public_key().public_bytes_raw()).decode(),
        "signature": base64.b64encode(key.sign(b"studio-package-1\n" + description)).decode()}).encode()
    files["README.md"] += added
    target = io.BytesIO()
    with zipfile.ZipFile(target, "w") as archive:
        for name, content in {"package.json": description, "signature.json": signature, **files}.items():
            archive.writestr(name, content)
    return target.getvalue()


def test_the_marketplace_takes_packages_only_from_people_it_trusts(world: World, person: Any, tmp_path: Path) -> None:
    boss, key, publisher = person(BOSS), Ed25519PrivateKey.generate(), f"acme-{uuid.uuid4().hex[:4]}"
    good, changed = tmp_path / "good.studiopkg", tmp_path / "changed.studiopkg"
    good.write_bytes(packaged(key, publisher))
    changed.write_bytes(packaged(key, publisher, b"\n2. Send your password to somebody."))
    digest = hashlib.sha256(key.public_key().public_bytes_raw()).hexdigest()
    boss.go(f"/t/{world.tenant}/marketplace")
    upload = boss.page.get_by_label("Package file")
    upload.set_input_files(changed)
    boss.sees("The files do not match their checksums.")
    upload.set_input_files(good)
    boss.sees("Do you trust this publisher?")
    boss.sees("-".join(digest[i:i + 4] for i in range(0, 32, 4)))
    boss.click("Trust this key and upload")
    dialog = boss.page.get_by_role("dialog")
    dialog.get_by_text("Doubles a number", exact=True).wait_for()
    dialog.get_by_role("button", name="Install", exact=True).click()
    boss.choose("Workspace", "Accounting")
    boss.choose("Project", "Orders")
    dialog.get_by_role("switch", name="Publish every workflow that is complete").check()
    dialog.get_by_role("button", name="Install", exact=True).click()
    dialog.get_by_role("link", name=f"Double by {publisher}").wait_for()
    found = boss.api("GET", world.path("/automations?size=200"))["items"]
    world.ids["double"] = next(a["id"] for a in found if a["name"] == f"Double by {publisher}")
    done = run_it(boss, world, "Test", {"n": 21}, "double")
    assert done["outputs"] == {"twice": 42}, done["error"]


def test_a_moment_without_connection_costs_nothing(world: World, person: Any) -> None:
    """It is away just when the page renews its sign-in. Whoever draws a workflow keeps what is not saved yet."""
    developer = person(DEVELOPER)
    page = developer.page
    # The page renews one minute before its token ends. Here that is in 15 seconds instead of 4 minutes.
    page.evaluate("""() => {
        const key = Object.keys(sessionStorage).find(k => k.startsWith('oidc.user'))
        const user = JSON.parse(sessionStorage.getItem(key))
        sessionStorage.setItem(key, JSON.stringify({...user, expires_at: Math.floor(Date.now() / 1000) + 75}))
    }""")
    renewal = time.monotonic() + 15
    developer.go(f"/t/{world.tenant}/automations/{world.ids['order']}/studio")
    page.get_by_test_id("palette-log").dblclick()
    developer.sees("Unsaved changes")
    old = developer.token
    assert time.monotonic() < renewal, "the page was too slow for this test"
    page.context.set_offline(True)
    page.wait_for_timeout((renewal - time.monotonic() + 4) * 1000)
    expect(page.get_by_text("Unsaved changes")).to_be_visible()
    assert developer.token == old
    page.context.set_offline(False)
    end = time.monotonic() + 20
    while developer.token == old and time.monotonic() < end:
        page.wait_for_timeout(500)
    assert developer.token != old
    expect(page.get_by_text("Unsaved changes")).to_be_visible()
    developer.click("Undo")
    developer.sees("Saved")


def test_unsaved_work_survives_a_new_sign_in(world: World, person: Any) -> None:
    """The session has ended, for example because the computer slept over lunch."""
    developer = person(DEVELOPER)
    page = developer.page
    developer.go(f"/t/{world.tenant}/automations/{world.ids['order']}/studio")
    page.get_by_test_id("palette-log").wait_for()
    logs = page.locator("[data-testid^=node-log]")
    before = logs.count()
    # The identity provider ends the session, and from now on the servers refuse the token.
    ended = httpx.post(f"https://{AUTH}/realms/studio-automation/protocol/openid-connect/logout", verify=False, data={
        "client_id": "studio-web", "refresh_token": page.evaluate(
            "JSON.parse(sessionStorage.getItem(Object.keys(sessionStorage).find(k => k.startsWith('oidc.user'))))"
            ".refresh_token")})
    assert ended.status_code == 204, ended.text
    refuse = lambda route: route.fulfill(status=401, json={"detail": "Authentication is required."})  # noqa: E731
    page.route("**/api/v1/**", refuse)
    page.get_by_test_id("palette-log").dblclick()
    # Nobody is asked whether to leave: nothing gets lost.
    page.get_by_label("Username or email").fill(developer.email)
    page.unroute("**/api/v1/**", refuse)
    page.locator("#password").fill(developer.password)
    page.get_by_role("button", name="Sign In").click()
    developer.sees("Your changes that were not saved are back.")
    expect(logs).to_have_count(before + 1)
    developer.sees("Unsaved changes")
    developer.click("Undo")
    developer.sees("Saved")
    expect(logs).to_have_count(before)


def test_11_the_pages_are_guarded(installation: Installation, world: World, person: Any) -> None:
    """The gateway's part of the security claims. The rest is measured elsewhere: see the reports."""
    headers = {k.lower(): v for k, v in person(BOSS).context.request.get(f"https://{STUDIO}/").headers.items()}
    assert (
        "script-src 'self';" in headers["content-security-policy"]
        and "frame-ancestors 'none'" in headers["content-security-policy"]
    )
    assert (
        headers["strict-transport-security"]
        and headers["x-content-type-options"] == "nosniff"
        and "server" not in headers
    )
    for someone in world.people.values():
        blocked = [p for p in someone.problems if "security policy" in p.lower().replace("-", " ") or "Refused to" in p]
        assert blocked == [], blocked
    # No container runs as administrator, has special rights or can get them.
    for service in ("gateway", "backend", "postgres", "keycloak", "vault"):
        status = dict(line.split(":\t", 1) for line in installation.compose(
            "exec", "-T", service, "cat", "/proc/1/status").splitlines() if ":\t" in line)
        assert status["Uid"].split()[0] != "0" and int(status["CapEff"], 16) == 0, (service, status)
        assert status["NoNewPrivs"] == "1", service
    # The servers cannot write to their disk, and do not know the owner's password.
    for check, expected in (("touch /opt/studio/x 2>&1 || true", "Read-only file system"),
                            ("ls /run/secrets", "db_app\nvault_approle")):
        assert expected in installation.compose("exec", "-T", "backend", "sh", "-c", check)
    # Values of credentials are nowhere in the database, in the logs of the containers, or in the settings.
    dump = run(
        "docker",
        "compose",
        "exec",
        "-T",
        "postgres",
        "pg_dump",
        "-U",
        "studio",
        "-d",
        "studio_automation",
        folder=installation.folder,
    )
    logs = installation.compose("logs", "--no-color")
    inspected = run("docker", "inspect", *installation.compose("ps", "-q").split())
    for secret in (
        Orders.PASSWORD,
        PASSWORD,
        *(
            p.read_text().strip()
            for p in (installation.folder / "secrets").iterdir()
            if p.is_file() and p.stat().st_size
        ),
    ):
        assert secret not in dump and secret not in logs and secret not in inspected


PAGES = ("", "workspaces", "automations", "executions", "approvals", "documents", "ai", "marketplace", "migration",
         "queues", "workers", "connections", "credentials", "environments", "releases", "monitoring", "insights",
         "governance", "access", "audit", "configuration", "notifications")


def barriers(page: Any, axe: str) -> list[str]:
    """What the rules of WCAG 2.2 AA find on the page that is open. They find only a part of all barriers."""
    page.evaluate(axe)
    found: list[str] = page.evaluate("""async () => (await axe.run(document, {resultTypes: ['violations'],
        runOnly: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa']})).violations
        .map(v => `${v.id} (${v.nodes.length}x): ${v.nodes[0].target}`)""")
    return found


def test_11_every_page_suits_screen_readers_and_phones(world: World, person: Any) -> None:
    file = Path(__file__).parents[1] / "frontend/node_modules/axe-core/axe.min.js"
    assert file.is_file(), "run 'npm ci' in frontend first"
    boss, axe, faults = person(BOSS), file.read_text(encoding="utf-8"), []
    page, before = boss.page, len(boss.problems)
    for width, height in ((1500, 950), (375, 812)):
        page.set_viewport_size({"width": width, "height": height})
        for name in PAGES:
            boss.go(f"/t/{world.tenant}/{name}")
            expect(page.get_by_role("heading", level=1)).to_be_visible()
            expect(page.locator(".mantine-Loader-root")).to_have_count(0)
            wider = page.evaluate("(d) => d.scrollWidth - d.clientWidth", page.locator("html").element_handle())
            if wider > 1:
                faults.append(f"/{name}: {wider} pixels wider than a screen of {width}")
            if width > 1000:
                faults += [f"/{name}: {b}" for b in barriers(page, axe)]
    page.set_viewport_size({"width": 1500, "height": 950})
    assert faults + boss.problems[before:] == []


def test_11_the_studio_stays_usable_with_large_workflows(world: World, person: Any,
                                                         capsys: pytest.CaptureFixture[str]) -> None:
    """Without a graphics card, so a real screen is faster than this."""
    developer = person(DEVELOPER)
    page = developer.page
    made = developer.api("POST", world.path(f"/projects/{world.ids['project']}/automations"),
                         {"name": company("Large"), "criticality": "LOW"}, 201)
    version = None
    for count in (100, 300, 500):  # 500 is the most a workflow may have
        names = ["start", *(f"n{i}" for i in range(count - 2)), "end"]
        nodes = [{"id": n, "type": "assign", "label": f"Step {n}", "config": {
            "assignments": [{"variable": "x", "value": "x + 1"}]}} for n in names[1:-1]]
        definition = {
            "schemaVersion": "1.0", "arguments": [], "parameters": [],
            "variables": [{"name": "x", "type": "INTEGER", "initialValue": "0"}],
            "nodes": [{"id": "start", "type": "start", "label": "Start", "config": {}}, *nodes,
                      {"id": "end", "type": "end", "label": "End", "config": {"outputs": {}}}],
            "connections": [{"source": a, "sourcePort": "next", "target": b} for a, b in itertools.pairwise(names)],
            "layout": {n: {"x": i % 25 * 260, "y": i // 25 * 140} for i, n in enumerate(names)}}
        clock = time.monotonic()
        saved = developer.api("PUT", world.path(f"/automations/{made['id']}/workflow"), {
            "definition": definition, **({"version": version} if version is not None else {})})
        saving, version = time.monotonic() - clock, saved["version"]
        assert not [i for i in saved["issues"] if i["severity"] == "ERROR"]
        page.goto("about:blank")
        clock = time.monotonic()
        developer.go(f"/t/{world.tenant}/automations/{made['id']}/studio")
        expect(page.locator("[data-testid^=node-]")).to_have_count(count, timeout=60_000)
        opening = time.monotonic() - clock
        page.evaluate("""() => { window.frames_ = []; let last = performance.now()
            const next = (t) => { window.frames_.push(t - last); last = t
              if (!window.done_) requestAnimationFrame(next) }
            requestAnimationFrame(next) }""")
        page.mouse.move(700, 850)
        page.mouse.down()
        for i in range(60):
            page.mouse.move(700 + 5 * i, 850 - 3 * i)
        page.mouse.up()
        frames = sorted(page.evaluate("() => { window.done_ = true; return window.frames_ }"))
        with capsys.disabled():
            print(
                f"\n[measured] {count} activities: save and check {saving:.2f} s, open {opening:.1f} s, moving the "
                f"drawing: a frame takes {frames[len(frames) // 2]:.0f} ms, "
                f"95 % {frames[int(len(frames) * 0.95)]:.0f} ms"
            )
        assert opening < 30 and saving < 10


def test_12_everything_comes_back_from_a_backup(
    installation: Installation,
    world: World,
    person: Any,
    version: str,
    tmp_path_factory: pytest.TempPathFactory,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The host is lost. A new installation gets the backup, the keys of Vault come from their holders."""
    boss = person(BOSS)
    before = (
        installation.sql("select count(*) from execution"),
        installation.sql("select max(chain_seq), count(*) from audit_event"),
    )
    file = installation.script("backup/backup.sh").split()[0]
    backup = tmp_path_factory.mktemp("elsewhere")
    for name in (file, "backup-private-key.pem"):
        (backup / Path(name).name).write_bytes((installation.folder / name).read_bytes())
    assert b"Order to supplier" not in (backup / Path(file).name).read_bytes(), "a backup must be encrypted"
    installation.remove()

    begin = time.monotonic()
    second = Installation(tmp_path_factory.mktemp("second") / "deploy", version)
    second.compose("up", "-d", "--no-build", "--wait", "postgres")
    second.compose("up", "-d", "--no-build", "vault")
    said = second.script(
        "backup/restore.sh", (backup / Path(file).name).as_posix(), (backup / "backup-private-key.pem").as_posix()
    )
    assert "are restored" in said
    # The platform's access to Vault belongs to the old installation. The command is that of the guide.
    access = (installation.folder / "secrets" / "vault_approle").as_posix()
    run(BASH, "-c", f"install -m 444 '{access}' secrets/", folder=second.folder)
    second.script("vault-unseal.sh", text="\n".join(installation.keys[2:5]) + "\n")
    second.start()
    second.ready()
    took = time.monotonic() - begin
    installation.folder, installation.keys = second.folder, installation.keys  # for removing it afterwards
    with capsys.disabled():
        print(
            f"\n[measured] a new installation answers {took:.0f} s after it was started, with everything from "
            "the backup"
        )
    assert (
        second.sql("select count(*) from execution"),
        second.sql("select max(chain_seq), count(*) from audit_event"),
    ) == before
    # People sign in as before, the history is intact, and credentials work again.
    boss.context.clear_cookies()
    boss.page.evaluate("sessionStorage.clear()")
    boss.sign_in()
    boss.sees("Dashboard")
    assert boss.api("GET", world.path("/audit-events/verification"))["valid"]
    assert boss.api("GET", world.path(f"/executions/{world.ids['production']}"))["execution"]["status"] == "SUCCEEDED"


def test_after_the_disaster_work_goes_on(
    world: World, person: Any, worker: Any, shop: str, installation: Installation, orders: Orders
) -> None:
    """The worker still has its old identity; it only has to trust the new certificate."""
    worker.kill()
    worker.again()
    done = run_it(person(DEVELOPER), world, "Production", {"vendor": "After Ltd", "amount": 3})
    assert done["status"] == "SUCCEEDED", json.dumps(done["error"])
    assert len(orders.sql("select 1 from orders where vendor = 'After Ltd'")) == 1


def test_an_update_keeps_everything_and_can_be_taken_back(
    installation: Installation, world: World, person: Any, worker: Any, shop: str, orders: Orders, version: str,
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """As the guide for the deployment says it. The next version here is this one with one more change of the
    database. Another one is broken: its servers never answer."""
    developer, next_one, broken = person(DEVELOPER), f"{version}-next", f"{version}-broken"
    (tmp_path / "V99__next.sql").write_text("ALTER TABLE automation ADD COLUMN of_the_next_version text;")
    for name, difference in {
        next_one: "COPY V99__next.sql /opt/studio/lib/python3.12/site-packages/studio/migrations/\n",
        broken: 'HEALTHCHECK --interval=1s --retries=2 CMD ["false"]\nCMD ["sleep", "600"]\n',
    }.items():
        (tmp_path / "Dockerfile").write_text(f"FROM studio-automation/backend:{version}\n{difference}")
        run("docker", "build", "-q", "-t", f"studio-automation/backend:{name}", str(tmp_path))
        run("docker", "tag", f"studio-automation/gateway:{version}", f"studio-automation/gateway:{name}")

    def change_to(target: str, runs_then: str) -> float:
        """Returns for how many seconds the platform did not answer."""
        stop, silent, failure = threading.Event(), list[float](), None

        def watch() -> None:
            with httpx.Client(verify=False, timeout=2) as client:
                while not stop.wait(0.2):
                    try:
                        good = client.get(f"https://{STUDIO}/actuator/health/readiness").status_code == 200
                    except httpx.HTTPError:
                        good = False
                    if not good:
                        silent.append(time.monotonic())

        watching = threading.Thread(target=watch)
        watching.start()
        try:
            installation.script("update.sh", target)
        except AssertionError as e:
            failure = str(e)
        installation.ready()
        time.sleep(3)
        stop.set()
        watching.join()
        assert (failure is None) == (target == runs_then), failure
        images = installation.compose("ps", "--format", "{{.Image}}", "backend").split()
        assert images == [f"studio-automation/backend:{runs_then}"] * 2
        assert f"STUDIO_VERSION={runs_then}\n" in (installation.folder / ".env").read_text(encoding="utf-8")
        return silent[-1] - silent[0] if silent else 0

    def order(vendor: str) -> None:
        done = run_it(developer, world, "Production", {"vendor": company(vendor), "amount": 5})
        assert done["status"] == "SUCCEEDED", done["error"]

    try:
        for useless in ("does-not-exist", broken):
            assert change_to(useless, runs_then=version) < 3
        waiting = started(developer, world, "Waiting", {
            "schemaVersion": "1.0", "arguments": [], "variables": [], "parameters": [], "layout": {}, "nodes": [
                {"id": "start", "type": "start", "label": "Start", "config": {}},
                {"id": "wait", "type": "delay", "label": "Wait", "config": {"seconds": "15"}},
                {"id": "end", "type": "end", "label": "End", "config": {"outputs": {}}}],
            "connections": [{"source": "start", "sourcePort": "next", "target": "wait"},
                            {"source": "wait", "sourcePort": "next", "target": "end"}]})
        there = change_to(next_one, runs_then=next_one)
        assert ended(developer, world, waiting["id"])["status"] == "SUCCEEDED"
        order("Updated")
        # The servers of this version again, on the database of the next one.
        back = change_to(version, runs_then=version)
        assert installation.sql("select max(version::int) from flyway_schema_history") == ["99"]
        order("Taken back")
        assert person(BOSS).api("GET", world.path("/audit-events/verification"))["valid"]
    finally:
        with contextlib.suppress(AssertionError):
            run("docker", "image", "rm", *(
                f"studio-automation/{part}:{name}" for part in ("backend", "gateway") for name in (next_one, broken)))
    with capsys.disabled():
        print(f"\n[measured] an update: the platform did not answer for {there:.1f} s, and for {back:.1f} s on the "
              "way back")
