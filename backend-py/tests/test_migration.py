"""A migration project from the export to the rollback (ADR-0016), over the real API and database."""

import json
from pathlib import Path
from typing import Any

import pytest

from tests.aa import act, attempt, b, bot, export, n, s, v, var, when
from tests.conftest import TENANT_ADMINISTRATOR, VIEWER, Api, Studio, Tenant, bearer
from tests.test_workforce import new_worker

DEVELOPER = "00000000-0000-7000-8000-000000000002"
SAMPLES = Path(__file__).parent / "data" / "automation_anywhere"
MAIN, SUB = "Automation Anywhere/Bots/Sales/Offer", "Automation Anywhere/Bots/Sales/Discount"


def discount() -> dict[str, Any]:
    """10 % from 100 on; negative amounts are an error."""
    amount = n("$amount$")
    return bot([
        act("If.if", condition=when("Number.numberVariable", amount, "LT", n(0)), inside=[
            act("ErrorHandler.throw", message=s("Amount must not be negative"), exceptionType={"type": "EXCEPTION"})]),
        act("If.if", condition=when("Number.numberVariable", amount, "GTE", n(100)), inside=[
            act("Number.assignToNumber", to="net", input=n("$amount$ * 0.9"))], branches=[
            act("If.else", inside=[act("Number.assignToNumber", to="net", input=amount)])])],
        var("amount", "NUMBER", n(0), input=True), var("net", "NUMBER", output=True))


def offer() -> dict[str, Any]:
    call = act(
        "TaskBot.runTask",
        to={"type": "DICTIONARY", "dictionary": [{"key": "net", "value": v("net")}]},
        taskbot={
            "type": "TASKBOT",
            "taskbotFile": {"type": "FILE", "string": "repository:///" + SUB.replace(" ", "%20")},
            "taskbotInput": {"type": "DICTIONARY", "dictionary": [{"key": "amount", "value": n("$price$")}]},
        },
        repeatOption=s("DO_NOT_REPEAT"),
        continueOnError=b(False),
    )
    return bot([attempt([call, act("String.assign", to="letter", sourceString=s(
        "Dear $customer$, your price is $net.Number:toString$."))],
        [act("String.assign", to="letter", sourceString=s("Failed"))])],
        var("customer", default=s("Ann"), input=True), var("price", "NUMBER", n(100), input=True),
        var("net", "NUMBER"), var("letter", output=True))


class Migration:
    """A migration project with an export of two bots, one of which calls the other."""

    def __init__(self, studio: Studio) -> None:
        self.studio = studio
        self.id = studio.post("/migration-projects", {"name": "Sales bots", "targetProjectId": studio.project})["id"]
        self.environments = {kind: studio.post("/environments", {"name": kind.title(), "type": kind,
                                                                  "releaseRequired": False})["id"]
                             for kind in ("TEST", "PRODUCTION")}

    def upload(self, content: bytes, name: str = "export.zip", expected: int = 201, project: str | None = None) -> Any:
        r = self.studio.api.client.post(
            self.studio.path(f"/migration-projects/{project or self.id}/exports?name={name}"), content=content,
            headers={**bearer(self.studio.admin), "Content-Type": "application/octet-stream"})
        assert r.status_code == expected, r.text
        return r.json()

    def detail(self) -> Any:
        return self.studio.get(f"/migration-projects/{self.id}")

    def bot(self, path: str) -> str:
        found: str = next(x["id"] for x in self.detail()["bots"] if x["path"] == path)
        return found

    def convert(self, bot_id: str, expected: int = 200, replace: bool = False) -> Any:
        return self.studio.post(f"/migration-bots/{bot_id}/conversion", {"replaceChanges": replace}, expected)

    def publish(self, automation: str) -> int:
        draft = self.studio.get(f"/automations/{automation}/workflow")
        assert [i for i in draft["issues"] if i["severity"] == "ERROR"] == []
        version: int = self.studio.post(f"/automations/{automation}/versions",
                                        {"draftVersion": draft["version"]})["versionNumber"]
        return version

    def test(self, bot_id: str, name: str, inputs: dict[str, Any], expected: dict[str, Any] | None = None) -> str:
        assert self.studio.post(f"/migration-bots/{bot_id}/tests", {
            "name": name, "inputs": inputs, "expected": expected})["added"] == 1
        found: str = next(c["id"] for c in self.tests(bot_id) if c["name"] == name)
        return found

    def tests(self, bot_id: str) -> Any:
        return self.studio.get(f"/migration-bots/{bot_id}/tests")

    def agree(self, *cases: str, expected: int = 204, user: str | None = None, agreed: bool = True) -> Any:
        return self.studio.put("/migration-tests/agreement", {"caseIds": cases, "agreed": agreed}, expected, user)

    def run(self, bot_id: str) -> dict[str, Any]:
        """Runs the tests; the newest result of each by its name."""
        self.studio.post(f"/migration-bots/{bot_id}/test-runs", {"environmentId": self.environments["TEST"]})
        self.studio.run()
        return {c["name"]: c["lastRun"] for c in self.tests(bot_id)}

    def accept(self, bot_id: str, version: int, expected: int = 200) -> Any:
        return self.studio.post(f"/migration-bots/{bot_id}/acceptance", {"versionNumber": version}, expected)

    def start(self, automation: str, environment: str | None, **inputs: Any) -> Any:
        started = self.studio.post("/executions", {
            "automationId": automation, "environmentId": self.environments[environment] if environment else None,
            "inputs": inputs})
        self.studio.run()
        return self.studio.execution(started["id"])


@pytest.fixture
def migration(studio: Studio) -> Migration:
    return Migration(studio)


def test_from_the_export_to_production_and_back(migration: Migration) -> None:
    studio, m = migration.studio, migration
    imported = m.upload(export({MAIN: offer(), SUB: discount()}, dependencies={MAIN: [SUB]}))
    assert (imported["added"], imported["changed"], imported["problems"]) == (2, 0, [])
    main, sub = m.bot(MAIN), m.bot(SUB)
    listed = {x["name"]: x for x in m.detail()["bots"]}
    assert listed["Discount"]["risk"] == {"level": "LOW", "reasons": ["has no error handling"]}
    assert listed["Offer"]["lines"] == {"converted": 4, "check": 0, "open": 1, "leftOut": 0}

    # The called bot has to come first.
    waiting = m.convert(main)
    assert (
        waiting["openPoints"] == 1
        and "not part of" in next(r for r in waiting["report"] if r["result"] == "OPEN")["note"]
    )
    child = m.convert(sub)
    assert (child["openPoints"], child["draftErrors"], child["bot"]["status"]) == (0, [], "CONVERTED")
    automation = child["bot"]["automationId"]
    assert studio.get(f"/automations/{automation}")["tags"] == ["migrated"]
    assert m.publish(automation) == 1
    parent = m.convert(main)
    assert parent["openPoints"] == 0 and [(x["kind"], x["exists"]) for x in parent["needs"]] == [("BOT", True)]
    assert m.publish(parent["bot"]["automationId"]) == 1

    # Expected results come from people. Nothing can be accepted before somebody has agreed and the tests pass.
    small = m.test(sub, "Small amount", {"amount": 50}, {"status": "SUCCEEDED", "outputs": {"net": 50}})
    large = m.test(sub, "Large amount", {"amount": 200}, {"status": "SUCCEEDED", "outputs": {"net": 170}})
    refused = m.test(sub, "Negative", {"amount": -1}, {"status": "FAILED", "error": "must not be negative"})
    results = m.run(sub)
    assert [results[k]["passed"] for k in ("Small amount", "Large amount", "Negative")] == [True, False, True]
    assert results["Large amount"]["differences"] == [{"what": "output net", "expected": 170, "actual": 180.0}]
    assert "No test has an expected result" in m.accept(sub, 1, 409)["detail"]
    studio.patch(f"/migration-tests/{large}", {
        "name": "Large amount", "inputs": {"amount": 200}, "expected": {"status": "SUCCEEDED", "outputs": {"net": 180}},
        "version": next(c["version"] for c in m.tests(sub) if c["id"] == large)}, 204)
    m.agree(small, large, refused)
    assert "'Large amount' has not run with version 1" in m.accept(sub, 1, 409)["detail"]
    assert all(r["passed"] and r["agreed"] for r in m.run(sub).values())

    # Until it is accepted, a migrated automation does not run in production, and neither does one that calls it.
    blocked = m.start(automation, "PRODUCTION", amount=5)
    assert blocked["status"] == "FAILED" and "version 1 has not been accepted" in blocked["error"]["message"]
    assert "has not been accepted" in m.start(automation, None, amount=5)["error"]["message"]
    assert m.start(automation, "TEST", amount=5)["status"] == "SUCCEEDED"
    assert m.accept(sub, 1)["bot"]["status"] == "ACCEPTED"
    assert m.start(automation, "PRODUCTION", amount=5)["outputs"] == {"net": 5.0}
    letter = m.test(main, "Default", {}, {"status": "SUCCEEDED", "outputs": {"letter": "Dear Ann, your price is 90."}})
    part = m.test(main, "Bob", {"customer": "Bob"}, {"status": "SUCCEEDED", "contains": {"letter": "Dear Bob"}})
    wrong = m.test(main, "Cid", {"customer": "Cid"}, {"status": "SUCCEEDED", "contains": {"letter": "Dear Bob"}})
    m.agree(letter, part)
    results = m.run(main)
    assert [results[k]["passed"] for k in ("Default", "Bob", "Cid")] == [True, True, False] and wrong
    assert results["Cid"]["differences"] == [
        {"what": "output letter", "expected": "… Dear Bob …", "actual": "Dear Cid, your price is 90."}]
    m.accept(main, 1)
    offer_automation = parent["bot"]["automationId"]
    assert m.start(offer_automation, "PRODUCTION")["outputs"] == {"letter": "Dear Ann, your price is 90."}

    # Cutover needs the confirmation that the original has stopped.
    assert "no longer runs" in studio.post(f"/migration-bots/{sub}/cutover", {"originalStopped": False}, 400)["detail"]
    assert studio.post(f"/migration-bots/{sub}/cutover", {"originalStopped": True, "comment": "Monday"}, 200)["bot"][
        "status"] == "LIVE"
    studio.post(f"/migration-bots/{sub}/rollback", {"reason": " "}, 400)
    back = studio.post(f"/migration-bots/{sub}/rollback", {"reason": "Wrong rounding"}, 200)
    assert (back["bot"]["status"], back["bot"]["acceptedVersion"]) == ("ROLLED_BACK", None)
    assert m.start(automation, "PRODUCTION", amount=5)["status"] == "FAILED"
    called = m.start(offer_automation, "PRODUCTION")
    assert called["status"] == "FAILED" and "'Discount' was migrated" in called["error"]["message"]

    events = [e["event"] for e in studio.get(f"/migration-projects/{m.id}/history?botId={sub}")]
    assert events[:3] == ["BOT_ROLLED_BACK", "BOT_LIVE", "BOT_ACCEPTED"] and events[-1] == "BOT_IMPORTED"
    assert {"MIGRATION_BOT_ACCEPTED", "MIGRATION_BOT_LIVE", "MIGRATION_BOT_ROLLED_BACK"} <= set(studio.audited())


def test_a_new_version_needs_a_new_acceptance(migration: Migration) -> None:
    m = migration
    m.upload(export({SUB: discount()}))
    sub = m.bot(SUB)
    automation = m.convert(sub)["bot"]["automationId"]
    m.publish(automation)
    m.agree(m.test(sub, "Five", {"amount": 5}, {"status": "SUCCEEDED", "outputs": {"net": 5}}))
    m.run(sub)
    m.accept(sub, 1)
    draft = m.studio.get(f"/automations/{automation}/workflow")
    changed = {**draft["definition"], "description": "Changed by hand"}
    m.studio.put(f"/automations/{automation}/workflow", {"definition": changed, "version": draft["version"]})
    # Converting again would throw the change away.
    assert "discard these changes" in m.convert(sub, 409)["detail"]
    assert m.studio.get(f"/migration-bots/{sub}")["changedSinceConversion"] is True
    m.publish(automation)
    assert m.start(automation, "PRODUCTION", amount=5)["status"] == "FAILED"
    assert "not run with version 2" in m.accept(sub, 2, 409)["detail"]
    assert "that is version 2" in m.accept(sub, 1, 409)["detail"]
    m.run(sub)
    assert m.accept(sub, 2)["bot"]["acceptedVersion"] == 2
    assert m.convert(sub, replace=True)["changedSinceConversion"] is False


def test_agreed_results_cannot_be_changed_unnoticed(migration: Migration) -> None:
    m = migration
    m.upload(export({SUB: discount()}))
    sub = m.bot(SUB)
    case = m.test(sub, "Open", {"amount": 5})
    assert "no expected result" in m.agree(case, expected=409)["detail"]
    known = {"name": "Open", "inputs": {"amount": 5}, "expected": {"status": "SUCCEEDED", "outputs": {"net": 5}}}

    def save(**change: Any) -> Any:
        current = next(c for c in m.tests(sub) if c["id"] == case)
        m.studio.patch(f"/migration-tests/{case}", {**known, "version": current["version"], **change}, 204)
        return next(c for c in m.tests(sub) if c["id"] == case)

    save()
    m.agree(case)
    assert save(name="Renamed")["agreedBy"] == m.studio.admin
    assert save(expected={"status": "SUCCEEDED", "outputs": {"net": 6}})["agreedBy"] is None
    m.agree(case)
    m.agree(case, agreed=False)
    assert m.tests(sub)[0]["agreedBy"] is None
    # What was run is kept.
    m.publish(m.convert(sub)["bot"]["automationId"])
    assert m.run(sub)["Open"]["passed"] is False
    m.studio.delete(f"/migration-tests/{case}", 409)
    unused = m.test(sub, "Unused", {"amount": 6})
    m.studio.delete(f"/migration-tests/{unused}")
    for wrong, message in (({"inputs": {"other": 1}}, "no input 'other'"), ({"inputs": {"amount": "x"}}, "a number"),
                           ({"expected": {"status": "SUCCEEDED", "outputs": {"amount": 1}}}, "no output 'amount'"),
                           ({"expected": {"status": "FAILED", "outputs": {"net": 1}}}, "has no outputs")):
        assert message in m.studio.post(f"/migration-bots/{sub}/tests", {"name": "x", **wrong}, 400)["detail"]


def test_recorded_runs_and_generated_inputs_become_tests(migration: Migration) -> None:
    m = migration
    m.upload(export({SUB: discount()}))
    sub = m.bot(SUB)
    assert m.studio.post(f"/migration-bots/{sub}/tests/generated")["added"] == 7
    tried = {c["name"]: (c["inputs"], c["expected"], c["origin"]) for c in m.tests(sub)}
    assert tried["Default values"] == ({}, None, "GENERATED") and tried["amount = 100"][0] == {"amount": 100}
    assert {"amount = -1", "amount = 99", "amount = 101", "amount = 1"} <= set(tried)
    assert m.studio.post(f"/migration-bots/{sub}/tests/generated")["added"] == 0

    def record(text: str, expected: int = 201) -> Any:
        r = m.studio.api.client.post(
            m.studio.path(f"/migration-bots/{sub}/tests/recorded"),
            content=text.encode("utf-8-sig"),
            headers={**bearer(m.studio.admin), "Content-Type": "text/csv"},
        )
        assert r.status_code == expected, r.text
        return r.json()

    assert record("name;in.amount;out.net;error\nMon;40;40;\nTue;400;360;\nWed;-3;;negative\n")["added"] == 3
    assert "Unknown: in.x" in record("in.x\n1\n", 400)["detail"]
    assert "Line 1, in.amount: 'abc' is not a number" in record("in.amount\nabc\n", 400)["detail"]
    m.publish(m.convert(sub)["bot"]["automationId"])
    results = m.run(sub)
    assert [results[day]["passed"] for day in ("Mon", "Tue", "Wed")] == [True, True, True]
    # Without an expected result there is nothing that could pass.
    assert results["Default values"]["passed"] is False and results["Default values"]["outcome"]["outputs"] == {
        "net": 0.0
    }
    assert m.studio.post(f"/migration-bots/{sub}/test-runs", {"environmentId": m.environments["PRODUCTION"]}, 409)[
        "detail"] == "Migration tests do not run in production."


def test_exports_can_be_imported_again_and_bots_left_out(migration: Migration) -> None:
    m = migration
    m.upload(
        export({MAIN: offer(), SUB: discount()}, {"Automation Anywhere/Bots/F": ("application/vnd.aa.form", b"{}")})
    )
    again = m.upload(export({MAIN: offer(), SUB: bot([], var("amount", "NUMBER", input=True))}))
    assert (again["added"], again["changed"], again["unchanged"]) == (0, 1, 1)
    assert "neither an export" in m.upload(b"hello", "x.txt", 400)["detail"]
    main = m.bot(MAIN)
    m.studio.put(f"/migration-bots/{main}/exclusion", {"excluded": True}, 400)
    m.studio.put(f"/migration-bots/{main}/exclusion", {"excluded": True, "reason": "Nobody uses it"}, 204)
    m.convert(main, 409)
    assert [f["feature"] for f in m.studio.get(f"/migration-projects/{m.id}/features")] == []
    m.studio.put(f"/migration-bots/{main}/exclusion", {"excluded": False}, 204)
    batch = m.studio.post(
        f"/migration-projects/{m.id}/batches",
        {
            "name": "First",
            "plannedFor": "2027-01-15",
            "cutoverPlan": "Stop the schedule",
            "rollbackPlan": "Start it again",
        },
    )["id"]
    m.studio.put(f"/migration-bots/{main}/batch", {"batchId": batch}, 204)
    detail = m.detail()
    assert [(x["name"], x["bots"], x["live"]) for x in detail["batches"]] == [("First", 1, 0)]
    assert detail["sources"][1]["otherFiles"] == [
        {"path": "Automation Anywhere/Bots/F", "type": "application/vnd.aa.form"}
    ]
    m.studio.patch(f"/migration-projects/{m.id}/batches/{batch}", {"name": "Second", "version": 0}, 204)
    m.studio.delete(f"/migration-projects/{m.id}/batches/{batch}")
    assert next(x for x in m.detail()["bots"] if x["id"] == main)["batchId"] is None


def test_names_for_connections_and_the_time_zone_belong_to_the_project(migration: Migration) -> None:
    m = migration
    path = "RPAChallenge_Recorder"
    m.upload((SAMPLES / f"{path}.json").read_bytes(), f"{path}.json")
    found = m.bot(path)
    first = m.convert(found)
    assert first["openPoints"] == 1 and first["draftErrors"] == []
    assert [(x["key"], x["name"], x["exists"]) for x in first["needs"]] == [("files", "files", False)]
    project = m.detail()["project"]
    m.studio.patch(f"/migration-projects/{m.id}", {
        "name": "Forms", "timeZone": "Asia/Kolkata", "mappings": {"files": "downloads", "x": " "}, "status": "ACTIVE",
        "version": project["version"]})
    m.studio.post("/connections", {"name": "downloads", "connector": "files", "config": {"folder": "downloads"}})
    second = m.convert(found)
    assert [(x["name"], x["exists"]) for x in second["needs"]] == [("downloads", True)]
    workflow = m.studio.get(f"/automations/{second['bot']['automationId']}/workflow")["definition"]
    assert {x["config"]["connection"] for x in workflow["nodes"] if x["type"] == "connectorOperation"} == {"downloads"}
    m.studio.patch(f"/migration-projects/{m.id}", {
        "name": "Forms", "timeZone": "Mars/Base", "mappings": {}, "status": "ACTIVE", "version": 1}, 400)


def test_the_report_quotes_bots_harmlessly(migration: Migration) -> None:
    m = migration
    evil = "Automation Anywhere/Bots/<img src=x onerror=alert(1)>|[click](http:x)"
    m.upload(export({evil: bot([act("Python.python.commands.openScript", script=s("print('| **hi**')"))])}))
    r = m.studio.api.client.get(m.studio.path(f"/migration-projects/{m.id}/report"), headers=bearer(m.studio.admin))
    assert r.status_code == 200 and r.headers["content-disposition"].startswith("attachment")
    assert "\\<img" in r.text and "<img" not in r.text.replace("\\<img", "")
    assert "\\](http" in r.text and "](http" not in r.text.replace("\\](http", "")
    for part in ("# Migration report: Sales bots", "not supported", "to be built", "neither schedules"):
        assert part in r.text


def test_who_may_do_what(migration: Migration, api: Api) -> None:
    m, studio = migration, migration.studio
    m.upload(export({SUB: discount()}))
    sub = m.bot(SUB)
    developer, viewer = studio.with_role(DEVELOPER), studio.with_role(VIEWER)
    studio.get(f"/migration-bots/{sub}", 403, viewer)
    assert studio.get("/migration-projects", user=viewer) == []
    studio.post(f"/migration-bots/{sub}/conversion", {}, 200, developer)
    case = m.test(sub, "Five", {"amount": 5}, {"status": "SUCCEEDED", "outputs": {"net": 5}})
    # Those who build do not decide whether it is right.
    m.agree(case, expected=403, user=developer)
    studio.post(f"/migration-bots/{sub}/acceptance", {"versionNumber": 1}, 403, developer)
    studio.post(f"/migration-bots/{sub}/rollback", {"reason": "x"}, 403, developer)
    stranger = Tenant(api)
    for path in (f"/migration-projects/{m.id}", f"/migration-bots/{sub}", f"/migration-bots/{sub}/tests"):
        stranger.get(path, 404)
    assert stranger.get("/migration-projects") == []
    stranger.post(f"/migration-bots/{sub}/conversion", {}, 404)
    stranger.patch(f"/migration-tests/{case}", {"name": "x", "version": 0}, 404)
    assert TENANT_ADMINISTRATOR != DEVELOPER


def test_a_migrated_form_bot_runs_on_a_worker(migration: Migration) -> None:
    """The published bot of another author, with the test acting as the worker that has the browser and the files."""
    m, studio = migration, migration.studio
    m.upload((SAMPLES / "RPAChallenge_Recorder.json").read_bytes(), "RPAChallenge_Recorder.json")
    found = m.bot("RPAChallenge_Recorder")
    studio.post("/connections", {"name": "files", "connector": "files", "config": {"folder": "downloads"}})
    automation = m.convert(found)["bot"]["automationId"]
    draft = studio.get(f"/automations/{automation}/workflow")
    point = next(x for x in draft["definition"]["nodes"] if x["type"] == "openPoint")
    assert "USERPROFILE" in point["config"]["original"]
    point |= {"type": "assign", "config": {"assignments": [{"variable": "sUserProfile", "value": "'C:/Users/robot'"}]}}
    studio.put(f"/automations/{automation}/workflow", {"definition": draft["definition"], "version": draft["version"]})
    m.publish(automation)
    text = "Congratulations! Your success rate is 100% ( 70 out of 70 fields)"
    m.agree(m.test(found, "Whole form", {}, {"status": "SUCCEEDED", "outputs": {
        "bSuccess": True, "sErrorMessage": "", "sResultMessage": text}}))
    worker = new_worker(studio, "Robot", capabilities=["browser", "connector:files:1"])
    studio.post(f"/migration-bots/{found}/test-runs", {"environmentId": m.environments["TEST"]})
    cells = {f"{column}{row}": f"{column}{row}" for row in range(1, 12) for column in "ABCDEFG"}
    kinds = []
    for _ in range(40):
        studio.run()
        task = worker.claim()
        if task is None:
            break
        worker.post(f"/tasks/{task['taskId']}/start")
        payload = task["payload"]
        kinds.append(payload.get("operation") or len(payload["steps"]))
        worker.result(task["taskId"], outputs={"cells": cells, "rows": []} if payload.get("operation") == "readSheet"
                      else {"extracted": {"r_sResultMessage": text}})
    assert kinds == [0, "download", 1, "readSheet", *[15] * 10, 1]
    run = m.tests(found)[0]["lastRun"]
    assert run["passed"] is True, json.dumps(run)
    m.accept(found, 1)
