"""The assistants (ADR-0014): what they are shown, how their answers are checked, and what they may not do."""

import re
import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from studio.assistants.internal.helpers import ASSISTANTS, Draft, Unusable, WorkflowDesigner, assemble
from studio.assistants.known import _KNOWN, known_cause
from studio.shared.context import TenantContext
from studio.workflow import advise, read_definition
from tests.conftest import AUTOMATION_DEVELOPER, TENANT_ADMINISTRATOR, VIEWER, Studio
from tests.test_credentials import store, vault  # noqa: F401 - fixtures
from tests.test_models import AI, model_connection, usage
from tests.test_workforce import Worker, new_worker
from tests.wf import Wf, assign


def failing() -> Wf:
    return (Wf().arg("customer", "STRING").var("secret", "STRING", "'very private'").node("start", "start")
            .node("note", "log", level="INFO", message="'Checking ' + customer")
            .node("stop", "throw", code="CustomerBlocked", message="'Customer ' + customer + ' is blocked'")
            .link("start>note", "note>stop"))


class Asked:
    """A question on its way to a worker and back."""

    def __init__(self, studio: Studio, assistant: str, user: str | None = None, **body: Any) -> None:
        self.studio, self.user = studio, user
        known = [c for c in studio.get("/connections") if c["connector"] == "ai"]
        self.connection = known[0]["id"] if known else model_connection(studio, inputPrice="4", outputPrice="20")["id"]
        self.id = studio.post(f"/assistants/{assistant}/questions", {"connectionId": self.connection, **body},
                              user=user)["id"]
        self.w: Worker | None = None

    def handed_out(self) -> dict[str, Any]:
        self.w = self.w or new_worker(self.studio, f"Robot {uuid.uuid4()}", capabilities=["http"])
        assert self.w.heartbeat(capabilities=["http"])["questions"] == []
        [question] = self.w.heartbeat(capabilities=[AI])["questions"]
        assert question["id"] == self.id and "secret-model-key" not in str(question)
        payload: dict[str, Any] = question["payload"]
        return payload

    def answer(self, answer: Any = None, expected: int = 204, **more: Any) -> dict[str, Any]:
        assert self.w
        message = {"role": "assistant", "text": "", "calls": [], "native": ["as sent"]}
        self.w.post(f"/questions/{self.id}/result", {
            "status": "SUCCEEDED", "usage": [usage("claude-opus-5-6")],
            "outputs": {"answer": answer, "message": message, "model": "m-1"}, **more}, expected)
        return self.view()

    def view(self) -> dict[str, Any]:
        found: dict[str, Any] = self.studio.get(f"/assistant-questions/{self.id}", user=self.user)
        return found


def test_a_failure_is_explained_with_passages_that_exist(studio: Studio, store: Any) -> None:  # noqa: F811
    e = studio.start(studio.published("Check customer", failing().as_map()), customer="Lee <b>")["id"]
    studio.run()
    asked = Asked(studio, "failure-analyst", executionId=e)
    assert asked.view()["status"] == "QUEUED"
    payload = asked.handed_out()
    assert (payload["connector"], payload["operation"]) == ("ai", "converse")
    told = payload["inputs"]["messages"][0]["text"]
    assert "Customer Lee \\u003cb> is blocked" in told and '"secret"' in told
    assert "very private" not in told, "values of variables stay here"
    assert asked.w and asked.w.post(f"/questions/{asked.id}/credential")["values"] == {"key": "secret-model-key"}
    new_worker(studio, "Other").post(f"/questions/{asked.id}/credential", expected=404)
    done = asked.answer({
        "summary": "The customer is blocked.", "likelyCause": "Blocked in the CRM.", "area": "DATA",
        "evidence": ["Customer Lee <b> is blocked", "The CRM says so"],
        "suggestions": [{"action": "Unblock the customer.", "reason": "Then it works."}] * 9})
    assert (done["status"], done["model"], done["answer"]["supported"]) == ("DONE", "m-1", True)
    assert done["answer"]["evidence"] == ["Customer Lee <b> is blocked"], "an invented passage is left out"
    assert len(done["answer"]["suggestions"]) == 5
    asked.answer({}, expected=409)
    [row] = studio.get("/model-usage")
    assert (row["purpose"], row["answers"]) == ("assistant failure-analyst", 1)
    assert "ASSISTANT_ASKED" in studio.audited()
    assert [q["id"] for q in studio.get(f"/assistant-questions?subjectId={e}")] == [asked.id]


def test_an_answer_without_support_is_marked(studio: Studio, store: Any) -> None:  # noqa: F811
    e = studio.start(studio.published("Check customer", failing().as_map()), customer="Lee")["id"]
    studio.run()
    asked = Asked(studio, "failure-analyst", executionId=e)
    asked.handed_out()
    done = asked.answer({"summary": "s", "likelyCause": "The network is down.", "area": "OTHER_SYSTEM",
                         "evidence": ["Connection refused by 10.0.0.1"], "suggestions": []})
    assert (done["answer"]["evidence"], done["answer"]["supported"]) == ([], False)


def test_who_may_ask_and_read(studio: Studio, store: Any) -> None:  # noqa: F811
    automation = studio.published("Check customer", failing().as_map())
    e = studio.start(automation, customer="Lee")["id"]
    developer, viewer = studio.with_role(AUTOMATION_DEVELOPER), studio.with_role(VIEWER)
    connection = model_connection(studio)["id"]
    body = {"connectionId": connection, "executionId": e}
    studio.post("/assistants/failure-analyst/questions", body, 409)  # it has not ended
    studio.run()
    studio.post("/assistants/failure-analyst/questions", body, 403, viewer)
    studio.post("/assistants/unknown/questions", body, 404)
    studio.post("/assistants/failure-analyst/questions", {**body, "connectionId": str(uuid.uuid4())}, 400)
    question = studio.post("/assistants/failure-analyst/questions", body, user=developer)["id"]
    studio.get(f"/assistant-questions/{question}", 404)  # another member's question, even for an administrator
    other = Studio(studio.api, studio.platform, studio.clock, studio.owner_url)
    other.post("/assistants/failure-analyst/questions", body, 404)
    with TenantContext.run_as(uuid.UUID(other.id)):
        assert studio.platform.db.scalar("select count(*) from assistant_request") == 0
    described = studio.get("/assistants", user=viewer)
    assert [a["key"] for a in described] == ["failure-analyst", "workflow-reviewer", "workflow-designer"]
    assert all(a["tools"].startswith("None.") and all(a.values()) for a in described)


def test_questions_nobody_answers_end(studio: Studio, store: Any) -> None:  # noqa: F811
    a = studio.published("Check customer", failing().as_map())
    first = Asked(studio, "workflow-reviewer", automationId=a, definition=failing().as_map())
    studio.clock.advance(timedelta(seconds=61))
    assert "No online worker" in first.view()["error"]
    second = Asked(studio, "workflow-reviewer", automationId=a, definition=failing().as_map())
    second.handed_out()
    studio.clock.advance(timedelta(seconds=401))
    assert "did not answer in time" in second.view()["error"]
    third = Asked(studio, "workflow-reviewer", automationId=a, definition=failing().as_map())
    third.handed_out()
    failed = third.answer(status="FAILED", errorMessage="The model declined to answer.")
    assert (failed["status"], failed["error"]) == ("FAILED", "The model declined to answer.")


def test_the_budget_holds_for_assistants(studio: Studio, store: Any) -> None:  # noqa: F811
    connection = model_connection(studio, inputPrice="4", outputPrice="20", monthlyBudget="0")["id"]
    a = studio.published("Check customer", failing().as_map())
    refused = studio.post("/assistants/workflow-reviewer/questions", {
        "connectionId": connection, "automationId": a, "definition": failing().as_map()}, 409)
    assert "budget" in refused["detail"]


def test_a_review_names_activities_that_exist(studio: Studio, store: Any) -> None:  # noqa: F811
    a = studio.published("Check customer", failing().as_map())
    asked = Asked(studio, "workflow-reviewer", automationId=a, definition=failing().as_map())
    asked.handed_out()
    advice = {"advice": "Say why.", "reason": "Others must understand it."}
    done = asked.answer({"recommendations": [{"activity": "stop", **advice}, {"activity": "gone", **advice},
                                             {"activity": None, **advice}]})
    assert [r["activity"] for r in done["answer"]["recommendations"]] == ["stop", None]


# Drafting workflows

def drafted(**changes: Any) -> dict[str, Any]:
    """What a model answers for: check an amount, and ask a person above a limit."""
    def settings(**values: str) -> list[dict[str, str]]:
        return [{"name": k, "value": v} for k, v in values.items()]

    return {
        "note": "Decide who approves.",
        "arguments": [{"name": "amount", "direction": "IN", "type": "NUMBER", "description": "Amount in euro"},
                      {"name": "ok", "direction": "OUT", "type": "BOOLEAN", "description": ""}],
        "variables": [{"name": "result", "type": "BOOLEAN", "initialValue": "true"}],
        "activities": [
            {"id": "start", "type": "start", "label": "Start", "settings": []},
            {"id": "high", "type": "if", "label": "High?", "settings": settings(condition="amount > 1000.0")},
            {"id": "ask", "type": "humanApproval", "label": "Ask", "settings": settings(
                title="'Pay ' + string(amount) + '?'", assigneeRoleId="Tenant Administrator")},
            {"id": "no", "type": "assign", "label": "Not paid", "settings": settings(
                assignments='[{"variable": "result", "value": "false"}]')},
            {"id": "end", "type": "end", "label": "End", "settings": settings(outputs='{"ok": "result"}')}],
        "links": [{"source": s, "port": p, "target": t} for s, p, t in (
            ("start", "next", "high"), ("high", "true", "ask"), ("high", "false", "end"), ("ask", "approved", "end"),
            ("ask", "rejected", "no"), ("no", "next", "end"))], **changes}


def test_a_draft_is_checked_like_any_workflow() -> None:
    roles = {"Tenant Administrator": TENANT_ADMINISTRATOR}
    designer = ASSISTANTS["workflow-designer"]
    good = designer.check(drafted(), {"roles": roles}, lambda _: True)
    assert good["problems"] == [] and good["note"] == "Decide who approves."
    places = good["definition"]["layout"]
    assert places["start"]["x"] < places["high"]["x"] < places["ask"]["x"] < places["no"]["x"] < places["end"]["x"]
    wrong = drafted()
    wrong["activities"][1]["settings"][0]["value"] = "amount > limit"
    with pytest.raises(Draft, match="limit") as found:
        designer.check(wrong, {"roles": roles}, lambda _: True)
    assert found.value.result["problems"] and found.value.result["definition"]["nodes"]
    for value, message in (("Nobody", "no role 'Nobody'"),):
        unknown = drafted()
        unknown["activities"][2]["settings"][1]["value"] = value
        with pytest.raises(Unusable, match=message):
            designer.check(unknown, {"roles": roles}, lambda _: True)
    broken = drafted()
    broken["activities"][3]["settings"][0]["value"] = "result = false"
    with pytest.raises(Unusable, match="must be JSON"):
        designer.check(broken, {"roles": roles}, lambda _: True)


def test_the_designer_is_told_what_exists_but_no_secrets() -> None:
    designer = ASSISTANTS["workflow-designer"]
    assert isinstance(designer, WorkflowDesigner)
    task = designer.task("Send a mail", [{"name": "office", "connector": "email", "version": 1}], {"Boss": "id-1"},
                         [{"key": "invoice", "name": "Invoice", "fields": ["total"]}])
    for expected in ("office", "Boss", "invoice", "humanApproval", "assignments (ASSIGNMENTS, required)", "send"):
        assert expected in task.rules
    assert "id-1" not in task.rules and "converse" not in task.rules
    assert assemble(drafted(), {"Tenant Administrator": "r"})["nodes"][2]["config"]["assigneeRoleId"] == "r"


def test_the_designer_may_correct_itself(studio: Studio, store: Any) -> None:  # noqa: F811
    a = studio.published("New", failing().as_map())
    asked = Asked(studio, "workflow-designer", automationId=a, wish="Ask a person for amounts above 1000 euro.")
    first = asked.handed_out()
    assert "Tenant Administrator" in first["inputs"]["system"]
    wrong = drafted(links=[])
    again = asked.answer(wrong)
    assert (again["status"], again["round"]) == ("QUEUED", 2)
    second = asked.handed_out()
    messages = second["inputs"]["messages"]
    assert messages[0] == first["inputs"]["messages"][0] and messages[1]["native"] == ["as sent"]
    assert "The platform found problems" in messages[2]["text"]
    done = asked.answer(drafted())
    assert (done["status"], done["answer"]["problems"]) == ("DONE", [])
    # The draft is an ordinary definition that the author can save.
    saved = studio.put(f"/automations/{a}/workflow", {"definition": done["answer"]["definition"], "version": 0})
    assert not [i for i in saved["issues"] if i["severity"] == "ERROR"]
    assert studio.get("/model-usage")[0]["answers"] == 2
    # After three rounds the author gets the draft as it is, with its problems.
    stubborn = Asked(studio, "workflow-designer", automationId=a, wish="Ask a person for amounts above 1000 euro.")
    stubborn.w = asked.w
    for _ in range(3):
        stubborn.handed_out()
        last = stubborn.answer(wrong)
    assert last["status"] == "DONE" and last["answer"]["problems"]


# Without a model

def test_known_causes_exist_in_the_code() -> None:
    root = Path(__file__).parents[2]
    code = "".join(f.read_text(encoding="utf-8") for folder in ("backend-py/studio", "worker-py/studio_worker")
                   for f in (root / folder).rglob("*.py") if f.name != "known.py")
    for name in _KNOWN:
        assert re.search(rf'"{name}"', code), f"{name} is explained but never happens"
    assert known_cause("Nonsense") is None and known_cause(None) is None


def test_the_platform_explains_its_own_errors(studio: Studio) -> None:
    wf = failing()
    wf.nodes[2]["config"]["code"] = "SqlError"
    e = studio.start(studio.published("Check customer", wf.as_map()), customer="Lee")["id"]
    studio.run()
    known = studio.get(f"/executions/{e}/known-cause")
    assert "database refused" in known["meaning"] and known["advice"]


def test_advice_by_rules(studio: Studio) -> None:
    def said(wf: Wf) -> list[tuple[str, str | None]]:
        return [(a.severity, a.node_id) for a in advise(read_definition(wf.as_map()))]

    post = {"method": "POST", "url": "'https://a.example.com'", "body": "'x'"}
    ask = {"connector": "ai", "connectorVersion": 1, "operation": "classify", "connection": "m",
           "inputs": {"text": "'x'", "categories": "{'a': 'b'}"}}
    unchecked = (Wf().node("start", "start").node("ask", "connectorOperation", **ask)
                 .node("send", "httpRequest", **post).node("end", "end").link("start>ask", "ask>send", "send>end"))
    assert ("WARNING", "send") in said(unchecked)
    checked = (Wf().node("start", "start").node("ask", "connectorOperation", **ask)
               .node("ok", "humanApproval", title="'x'", assigneeRoleId=TENANT_ADMINISTRATOR)
               .node("send", "httpRequest", **post).node("end", "end")
               .link("start>ask", "ask>ok", "ok:approved>send", "ok:rejected>end", "send>end"))
    assert [n for s, n in said(checked) if s == "WARNING"] == [] and ("INFO", "ok") in said(checked)
    # What follows a loop can be reached from inside it, and the other way round.
    loop = (Wf().node("start", "start").node("each", "forEach", items="[1]", itemVariable="i", itemType="INTEGER")
            .node("ask", "connectorOperation", **ask).node("send", "httpRequest", **post).node("end", "end")
            .link("start>each", "each:body>ask", "each:done>send", "send>end"))
    assert ("WARNING", "send") in said(loop)
    retried = (Wf().node("start", "start").node("web", "browserActions", {"retry": {
        "maxAttempts": 3, "initialIntervalSeconds": 1, "backoffCoefficient": 2}}, startUrl="'https://a.example.com'",
        steps=[{"action": "click", "selector": "#a"}]).node("end", "end").link("start>web", "web>end"))
    assert said(retried) == [("WARNING", "web"), ("INFO", None)]
    quiet = Wf().var("a", "INTEGER", "1").node("start", "start").node("set", "assign", assignments=assign(a="2")).node(
        "end", "end").link("start>set", "set>end")
    assert said(quiet) == [] and said(Wf().node("end", "end")) == []
    a = studio.published("Advice", quiet.as_map())
    assert [x["nodeId"] for x in studio.post(f"/automations/{a}/workflow/advice", {
        "definition": unchecked.as_map()}, 200) if x["severity"] == "WARNING"] == ["send"]
    studio.post(f"/automations/{uuid.uuid4()}/workflow/advice", {"definition": quiet.as_map()}, 404)
