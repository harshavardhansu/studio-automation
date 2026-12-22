"""The Microsoft 365 connector against a STAND-IN (see graph_stand_in.py), not the real service."""

import base64
from collections.abc import Iterator
from typing import Any

import pytest

from studio_worker.connectors.microsoft365 import Microsoft365Connector
from studio_worker.connectors.runner import ConnectorRunner
from studio_worker.results import Context, Credential, Result
from tests.graph_stand_in import CLIENT, SCOPE, SECRET, StandIn


class Tenant:
    def __init__(self) -> None:
        self.service = StandIn()
        self.waited: list[float] = []
        connector = Microsoft365Connector(lambda host: f"{self.service.url}/v1.0", self.waited.append)
        self.runner = ConnectorRunner({"microsoft365": connector})

    def payload(self, operation: str, config: dict[str, Any], inputs: dict[str, Any]) -> dict[str, Any]:
        return {"connector": "microsoft365", "version": 1, "operation": operation, "timeoutSeconds": 100,
                "credential": {}, "connection": {"name": "m365"}, "inputs": inputs, "config": {
                    "graphHost": "localhost", "mailbox": "robot@contoso.example",
                    "site": "https://contoso.sharepoint.com/sites/Finance", **config}}

    def credential(self) -> Credential:
        return Credential("OAUTH2_SECRET", None, ["localhost", "127.0.0.1"],
                          {"clientId": CLIENT, "clientSecret": SECRET},
                          self.service.token_url, SCOPE)

    def run(self, operation: str, config: dict[str, Any] | None = None, **inputs: Any) -> Result:
        return self.runner.run(self.payload(operation, config or {}, inputs),
                               Context(lambda: False, self.credential))

    def ok(self, operation: str, **inputs: Any) -> dict[str, Any]:
        result = self.run(operation, **inputs)
        assert result.succeeded, result.error_message
        return result.outputs

    def check(self, **config: Any) -> tuple[bool, str]:
        return self.runner.check(self.payload("", config, {}), self.credential)


@pytest.fixture
def tenant() -> Iterator[Tenant]:
    t = Tenant()
    yield t
    t.service.server.shutdown()


SEND: dict[str, Any] = {"to": ["a@example.com"], "subject": "Hello", "text": "Hi"}


def test_mail_is_sent(tenant: Tenant) -> None:
    result = tenant.run("sendMail", **{**SEND, "html": "<b>Hi</b>"}, bcc=["b@example.com"], attachments=[
        {"name": "a.csv", "content": "ü"}, {"name": "b.bin", "contentBase64": "/wA="}])
    assert result.outputs == {"recipients": 2}
    [sent] = tenant.service.sent
    assert sent["saveToSentItems"] is True
    assert sent["message"]["body"] == {"contentType": "HTML", "content": "<b>Hi</b>"}
    assert sent["message"]["bccRecipients"] == [{"emailAddress": {"address": "b@example.com"}}]
    assert [base64.b64decode(a["contentBytes"]) for a in sent["message"]["attachments"]] == ["ü".encode(), b"\xff\x00"]
    for text in (repr(result), result.evidence[0].content.decode()):
        assert SECRET not in text and "token-value" not in text and "a@example.com" not in text


def test_unsafe_mail_is_refused_before_signing_in(tenant: Tenant) -> None:
    for inputs in ({"to": []}, {"to": ["x"]}, {"subject": "a\nb"}, {"attachments": [{"name": "a"}]},
                   {"attachments": [{"name": "../a", "content": ""}]},
                   {"attachments": [{"name": "a", "contentBase64": "%"}]},
                   {"attachments": [{"name": "a", "content": "x" * 2_200_000}]}):
        assert tenant.run("sendMail", **{**SEND, **inputs}).error_code == "InvalidInput", inputs
    limited = tenant.run("sendMail", {"recipientDomains": "contoso.example"}, **SEND)
    assert limited.error_code == "RecipientRefused"
    assert tenant.run("sendMail", {"mailbox": None}, **SEND).error_code == "InvalidInput"
    assert tenant.service.requests == []


def test_mail_is_found_across_pages(tenant: Tenant) -> None:
    found = tenant.ok("searchMail", subject="invoice", sender="müller")
    assert [m["subject"] for m in found["messages"]] == ["Invoice 5", "Invoice 3", "Invoice 1"] and not found["more"]
    last = found["messages"][2]
    assert last == {"id": "m1==", "unread": True, "from": "Ann Müller <ann1@example.com>",
                    "fromAddress": "ann1@example.com", "to": ["robot@contoso.example"], "subject": "Invoice 1",
                    "date": "2026-12-02T08:00:00Z", "messageId": "<1@example.com>", "text": "Text of Invoice 1\n",
                    "attachments": [{"name": "a.pdf", "contentType": "application/pdf", "sizeBytes": 9}]}
    assert len(tenant.ok("searchMail", unreadOnly=True, since="2026-12-03")["messages"]) == 2
    some = tenant.ok("searchMail", limit=2)
    assert (len(some["messages"]), some["more"]) == (2, True)


def test_mail_is_marked_and_moved(tenant: Tenant) -> None:
    assert tenant.ok("markRead", ids=["m1==", "gone"]) == {"changed": 1}
    assert tenant.service.mail["m1=="]["isRead"] is True
    assert tenant.ok("moveMail", ids=["m1=="], target="Inbox/Done") == {"moved": 1}
    assert [m["id"] for m in tenant.ok("searchMail", folder="inbox/Done")["messages"]] == ["m1=="]
    assert tenant.ok("moveMail", ids=["m2=="], target="It's") == {"moved": 1}
    assert tenant.run("moveMail", ids=["m3=="], target="Inbox/None").error_code == "NotFound"
    part = tenant.run("moveMail", ids=["m3==", "gone"], target="Archive")
    assert part.error_code == "NotFound" and "1 of 2 message(s) had been moved" in str(part.error_message)
    assert tenant.run("markRead", ids=["../users/x"]).error_code in ("InvalidInput", None)
    assert tenant.run("markRead", ids=["a?b"]).error_code == "InvalidInput"


def test_files(tenant: Tenant) -> None:
    assert tenant.ok("listFiles")["items"][0]["isFolder"] is True
    assert [i["name"] for i in tenant.ok("listFiles", folder="/Invoices/")["items"]] == ["a b#1.csv", "raw.bin"]
    assert tenant.ok("readFile", path="Invoices/a b#1.csv")["content"] == "id;ü\n1;2\n"
    assert tenant.run("readFile", path="Invoices/raw.bin").error_code == "InvalidInput"
    assert tenant.ok("readFile", path="Invoices/raw.bin", asText=False)["content"] == "/wA="
    assert tenant.run("readFile", path="Invoices/none").error_code == "NotFound"
    assert tenant.ok("writeFile", path="Out/new.txt", content="1")["sizeBytes"] == 1
    again = tenant.run("writeFile", path="Out/new.txt", content="2")
    assert (again.error_code, again.unknown, tenant.service.files["Out/new.txt"]) == ("AlreadyExists", False, b"1")
    tenant.ok("writeFile", path="Out/new.txt", content="Mg==", isBase64=True, overwrite=True)
    assert tenant.service.files["Out/new.txt"] == b"2"
    for path in ("../a", "a/../b", "a//b", "", "a:b", "a\\b", " a"):
        assert tenant.run("writeFile", path=f"x/{path}", content="").error_code == "InvalidInput", path
    assert tenant.run("listFiles", {"library": "Documents"}).succeeded
    assert tenant.run("listFiles", {"library": "Other"}).error_code == "NotFound"
    assert tenant.run("listFiles", {"site": "http://contoso.sharepoint.com"}).error_code == "InvalidInput"


def test_waiting_when_microsoft_is_busy(tenant: Tenant) -> None:
    tenant.service.answers = [(429, {"Retry-After": "7"}), (503, {})]
    assert tenant.run("sendMail", **SEND).succeeded
    assert tenant.waited == [7.0, 4.0] and len(tenant.service.sent) == 1
    tenant.service.answers = [(429, {"Retry-After": "61"})]
    busy = tenant.run("sendMail", **SEND)
    assert (busy.error_code, busy.unknown, len(tenant.service.sent)) == ("RateLimited", False, 1)
    tenant.service.answers = [(429, {"Retry-After": "0"})] * 4
    assert tenant.run("sendMail", **SEND).error_code == "RateLimited"


@pytest.mark.parametrize("status, code, unknown", [
    (500, "GraphError", True), (504, "GraphError", True), (400, "GraphError", False), (403, "AccessDenied", False)])
def test_errors_after_a_change_was_sent(tenant: Tenant, status: int, code: str, unknown: bool) -> None:
    tenant.service.answers = [(status, {})]
    result = tenant.run("sendMail", **SEND)
    assert (result.error_code, result.unknown) == (code, unknown)
    assert f"HTTP {status} serviceError: as planned" in str(result.error_message)
    tenant.service.answers = [(status, {})]
    assert not tenant.run("searchMail").unknown


def test_a_lost_answer_to_a_change_is_unknown(tenant: Tenant, monkeypatch: pytest.MonkeyPatch) -> None:
    graph = tenant.service.graph

    def vanish(method: str, *rest: Any) -> Any:
        return (0, {}) if method == "POST" else graph(method, *rest)

    monkeypatch.setattr(tenant.service, "graph", vanish)
    lost = tenant.run("sendMail", **SEND)
    assert (lost.error_code, lost.body()["status"]) == ("ConnectionFailed", "UNKNOWN")


def test_a_revoked_token_is_replaced_once(tenant: Tenant) -> None:
    tenant.ok("searchMail")
    tenant.service.tokens.clear()
    tenant.ok("sendMail", **SEND)
    assert tenant.service.signed_in == 2 and len(tenant.service.sent) == 1


def test_tokens_stay_with_microsoft_graph(tenant: Tenant, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tenant.service, "graph",
                        lambda *_: (200, {"value": [], "@odata.nextLink": "https://evil.example/x"}))
    assert "another server" in str(tenant.run("searchMail").error_message)


def test_connection_tests(tenant: Tenant) -> None:
    works, message = tenant.check()
    assert works and message == ("Signed in. Inbox of robot@contoso.example has 7 message(s). Site: Finance.")
    assert "No mailbox or site" in tenant.check(mailbox=None, site=None)[1]
    denied, why = tenant.check(mailbox="boss@contoso.example")
    assert not denied and "did not allow this" in why
