"""Drives the real, installed Chrome against a page served locally. Ports BrowserRunnerTest."""

import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from studio_worker.browser import BrowserRunner
from studio_worker.main import installed_browsers
from studio_worker.results import Context, Credential

needs_chrome = pytest.mark.skipif("chrome" not in installed_browsers(), reason="Chrome is not installed")

SECRET = "correct horse battery"

FORM = """<!doctype html><html><head><title>Vendor portal</title></head><body>
<h1>Register vendor</h1>
<form id="f"><label>Name <input id="name"></label>
<label>Country <select id="country"><option value="IN">India</option>
<option value="DE">Germany</option></select></label>
<label><input type="checkbox" id="terms"> I accept</label>
<button id="submit" type="button">Submit</button></form>
<input id="user"><input id="pass"><input id="file" type="file"><a id="get" href="/report.csv" download>Report</a>
<p id="result" hidden></p><p id="copy"></p><input id="locked" disabled>
<script>
document.getElementById('pass').addEventListener('input', e => { document.getElementById('copy').textContent =
  e.target.value === 'correct horse battery' ? 'password ok' : 'wrong'; });
document.getElementById('file').addEventListener('change', async e => {
  document.getElementById('copy').textContent = e.target.files[0].name + ': ' + await e.target.files[0].text(); });
document.getElementById('submit').addEventListener('click', () => {
  const r = document.getElementById('result');
  r.hidden = false;
  if (!document.getElementById('terms').checked) { r.textContent = 'Please accept the terms'; return; }
  r.textContent = 'Processing...';
  setTimeout(() => { r.textContent = 'Registered ' + document.getElementById('name').value + ' ('
      + document.getElementById('country').value + ') as VEN-1042'; }, 300);
});
</script></body></html>"""


class Portal(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        body = FORM.encode() if self.path == "/" else b"a;b\n1;2\n"
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_: Any) -> None:
        pass


@pytest.fixture(scope="module")
def portal() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Portal)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/"
    server.shutdown()


def step(action: str, selector: str | None = None, value: str | None = None, **more: str) -> dict[str, Any]:
    return {"action": action, "selector": selector, "value": value, **more}


def task(url: str, *steps: dict[str, Any]) -> dict[str, Any]:
    return {"type": "browser", "startUrl": url, "browser": "chrome", "headless": True, "steps": list(steps)}


def credential() -> Credential:
    return Credential("BASIC", None, ["127.0.0.1"], {"username": "ann", "password": SECRET})


never = Context(lambda: False, credential)


@needs_chrome
def test_fills_a_form_verifies_the_outcome_and_keeps_screenshots(portal: str) -> None:
    result = BrowserRunner(10).run(task(
        portal, step("fill", "#name", "Acme Supplies"), step("select", "#country", "DE"), step("check", "#terms"),
        step("screenshot", name="filled"), step("click", "#submit"), step("expectVisible", "#result"),
        step("expectText", "#result", "VEN-1042"), step("extractText", "#result", name="confirmation")), never)
    assert result.succeeded, result.error_message
    assert result.outputs["extracted"] == {"confirmation": "Registered Acme Supplies (DE) as VEN-1042"}
    assert (result.outputs["title"], result.outputs["url"]) == ("Vendor portal", portal)
    assert [e.name for e in result.evidence] == ["filled", "final"]
    assert all(e.content.startswith(b"\x89PNG") for e in result.evidence)
    assert len(result.log) == 10


@needs_chrome
def test_a_failed_expectation_is_reported_with_a_screenshot(portal: str) -> None:
    result = BrowserRunner(2).run(task(portal, step("fill", "#name", "Acme"), step("click", "#submit"),
                                       step("expectText", "#result", "VEN-")), never)
    assert result.error_code == "ExpectationFailed" and not result.infrastructure_failure
    assert "step 3" in str(result.error_message) and "Please accept the terms" in str(result.error_message)
    assert [e.name for e in result.evidence] == ["failure"]


@needs_chrome
def test_browser_problems_are_reported_as_action_failures(portal: str) -> None:
    missing = BrowserRunner(1).run(task(portal, step("click", "#does-not-exist")), never)
    assert missing.error_code == "BrowserActionFailed" and "timed out" in str(missing.error_message)
    refused = BrowserRunner(5).run(task("http://127.0.0.1:9/"), never)
    assert refused.error_code == "BrowserActionFailed" and str(refused.error_message).startswith("open http")
    unknown = BrowserRunner(1).run(task(portal, step("dance", "#name")), never)
    assert (unknown.error_code, unknown.error_message) == ("ExpectationFailed", "step 1 (dance #name): Unknown action "
                                                           "'dance'.")


@needs_chrome
def test_a_step_that_waits_in_vain_says_why(portal: str) -> None:
    def said(*steps: dict[str, Any]) -> str:
        result = BrowserRunner(1).run(task(portal, *steps), never)
        assert result.error_code == "BrowserActionFailed"
        return str(result.error_message)

    assert said(step("select", "#country", "Atlantis")) == (
        "step 1 (select #country) timed out after 1 s: the list has no entry 'Atlantis'. Its entries: India, Germany.")
    assert said(step("click", "#nowhere")).endswith("timed out after 1 s: nothing on the page matches it.")
    assert said(step("click", "#result")).endswith("timed out after 1 s: it is on the page, but not visible.")
    assert said(step("fill", "#locked", "x")).endswith("timed out after 1 s: it is on the page, but disabled.")


@needs_chrome
def test_cancellation_stops_before_the_next_step(portal: str) -> None:
    result = BrowserRunner(5).run(task(portal, step("fill", "#name", "Acme")), Context(lambda: True, credential))
    assert result.error_code == "Cancelled"


def test_a_browser_that_cannot_start_is_an_infrastructure_failure() -> None:
    def broken() -> Any:
        raise RuntimeError("driver missing")

    result = BrowserRunner(5, broken).run(task("http://localhost/"), never)
    assert result.infrastructure_failure and result.error_code == "WorkerInfrastructureFailure"


def test_invalid_tasks_are_refused_without_starting_a_browser() -> None:
    def unexpected() -> Any:
        raise AssertionError("must not start")

    runner = BrowserRunner(5, unexpected)
    assert runner.run(task("file:///etc/passwd"), never).error_code == "InvalidTask"
    assert runner.run(task("http://localhost/", *[step("click", "#a")] * 101), never).error_code == "InvalidTask"


@needs_chrome
def test_credentials_are_typed_only_on_allowed_hosts_and_never_recorded(portal: str) -> None:
    steps = [step("fillSecret", "#user", name="username"), step("fillSecret", "#pass", name="password"),
             step("expectText", "#copy", "password ok")]
    done = BrowserRunner(5).run(task(portal, *steps), never)
    assert done.succeeded, done.error_message
    assert SECRET not in repr(done)
    elsewhere = Context(lambda: False, lambda: Credential("BASIC", None, ["bank.example"], {"password": SECRET}))
    refused = BrowserRunner(5).run(task(portal, steps[1]), elsewhere)
    assert refused.error_code == "ExpectationFailed" and "may not be used on http://127.0.0.1" in str(
        refused.error_message)
    # A field that cannot be filled must not reveal the value either.
    broken = BrowserRunner(1).run(task(portal, step("fillSecret", "#submit", name="password")), never)
    assert not broken.succeeded and SECRET not in repr(broken)


@needs_chrome
def test_uploads_generated_files_and_records_downloads(portal: str) -> None:
    result = BrowserRunner(5).run(task(
        portal, step("upload", "#file", "x;y", name="invoices.csv"), step("expectText", "#copy", "invoices.csv: x;y"),
        step("download", "#get", name="report")), never)
    assert result.succeeded, result.error_message
    report = result.outputs["downloads"]["report"]
    assert (report["fileName"], report["sizeBytes"], len(report["sha256"])) == ("report.csv", 8, 64)


@needs_chrome
def test_visibility_is_an_answer_and_fields_give_what_is_entered(portal: str) -> None:
    result = BrowserRunner(step_timeout=3).run(task(
        portal, step("isVisible", "#name", "1", name="there"), step("isVisible", "#result", "0", name="hidden"),
        step("isVisible", "#nowhere", "0.2", name="missing"), step("fill", "#name", "Ann"),
        step("extractText", "#name", name="entered")), never)
    assert result.outputs["extracted"] == {"there": "true", "hidden": "false", "missing": "false", "entered": "Ann"}


def in_session(portal: str, *steps: dict[str, Any], name: str = "main") -> dict[str, Any]:
    return {**task(portal, *steps), "session": name}


@needs_chrome
def test_a_kept_browser_goes_on_where_the_last_task_stopped(portal: str) -> None:
    runner = BrowserRunner(step_timeout=3)
    first, second = (Context(lambda: False, credential, execution_id=e) for e in ("e1", "e2"))
    try:
        assert runner.run(in_session(portal, step("fill", "#name", "Ann")), first).succeeded
        assert runner.run(in_session(portal, step("fill", "#name", "Bob")), second).succeeded
        assert sorted(runner.sessions()) == ["e1:main", "e2:main"]
        going_on = in_session("", step("click", "#name"), step("type", value="a Lee"), step("check", "#terms"),
                              step("click", "#submit"), step("expectText", "#result", "VEN-1042"),
                              step("extractText", "#result", name="outcome"))
        result = runner.run(going_on, first)
        assert result.outputs["extracted"] == {"outcome": "Registered Anna Lee (IN) as VEN-1042"}, result
        assert [e.name for e in result.evidence] == ["final"]
        # A failed step leaves the browser open, so a workflow can react to what it sees.
        failed = runner.run(in_session("", step("expectText", "#result", "nothing")), first)
        assert failed.error_code == "ExpectationFailed"
        assert runner.run(in_session("", step("extractText", "h1", name="h")), first).succeeded
        assert runner.run(in_session("", step("close")), first).succeeded
        lost = runner.run(in_session("", step("click", "#name")), first)
        assert lost.error_code == "SessionLost" and "'main' is not open here" in str(lost.error_message)
        runner.end_sessions(["e2:main", "unknown"])
        assert runner.sessions() == []
    finally:
        runner.end_sessions()


@needs_chrome
def test_secrets_stay_hidden_in_a_kept_browser_and_unused_browsers_close(portal: str) -> None:
    runner = BrowserRunner(step_timeout=3, idle_seconds=4)
    context = Context(lambda: False, credential, execution_id="e1")
    secret = in_session(portal, step("fillSecret", "#user", name="password"))
    plain = in_session(portal, step("fill", "#user", "someone else"), name="other")
    hidden, again = runner.run(secret, context), runner.run(in_session("", step("screenshot")), context)
    shown = runner.run(plain, context)
    assert hidden.succeeded and shown.succeeded and again.succeeded
    # The later screenshot masks the field too, so it is the same picture and not that of a readable text.
    assert again.evidence[0].content == hidden.evidence[0].content != shown.evidence[0].content
    deadline = time.monotonic() + 15
    while runner.sessions() and time.monotonic() < deadline:
        time.sleep(0.1)
    assert runner.sessions() == []


def test_a_kept_browser_that_cannot_start_is_reported_once_and_forgotten() -> None:
    def broken() -> Any:
        raise RuntimeError("no driver")

    runner = BrowserRunner(start_playwright=broken)
    result = runner.run(in_session("http://127.0.0.1/"), Context(lambda: False, credential, execution_id="e1"))
    assert result.infrastructure_failure and "no driver" in str(result.error_message)
    assert runner.sessions() == []
