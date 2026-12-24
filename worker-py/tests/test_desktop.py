"""Drives a real Windows application with real keyboard and mouse input, so these tests need an
attended, unlocked session. They open a small window for a few seconds."""

import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

if sys.platform != "win32":
    pytest.skip("Windows only", allow_module_level=True)

import win32gui
from pywinauto import Desktop

from studio_worker import applications, desktop, main
from studio_worker.applications import Application
from studio_worker.desktop import DesktopRunner, StepFailed, _visible_windows, criteria, key_sequence, session_ready
from studio_worker.results import Context

POWERSHELL = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
ARGUMENTS = ["-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File",
             str(Path(__file__).with_name("form.ps1"))]
APPS = {"form": Application("form", POWERSHELL, ARGUMENTS),
        "stubborn": Application("stubborn", POWERSHELL, [*ARGUMENTS, "-Stubborn"]),
        "missing": Application("missing", r"C:\missing\none.exe")}
CONTEXT = Context(lambda: False, lambda: pytest.fail("no credential"))
needs_desktop = pytest.mark.skipif(not session_ready(), reason="needs an unlocked desktop session")


def step(action: str, selector: str | None = None, value: str | None = None, **more: str) -> dict[str, Any]:
    return {"action": action, "selector": selector, "value": value, **more}


def run(*steps: dict[str, Any], app: str = "form", window: str = "studio test: suppliers", timeout: float = 10,
        context: Context = CONTEXT) -> Any:
    return DesktopRunner(lambda: APPS, timeout).run(
        {"type": "desktop", "application": app, "window": window, "steps": list(steps)}, context)


def open_form(patience: float = 15) -> tuple["subprocess.Popen[bytes]", int]:
    """The same form, opened by the user."""
    before = set(_visible_windows())
    process = subprocess.Popen([POWERSHELL, *ARGUMENTS], stdin=subprocess.DEVNULL)
    deadline = time.monotonic() + patience
    while time.monotonic() < deadline:
        for w in set(_visible_windows()) - before:
            if desktop._process_of(w) == process.pid:
                return process, w
        time.sleep(0.05)
    process.kill()
    raise AssertionError("the form did not open")


@pytest.fixture(scope="module", autouse=True)
def first_start() -> None:
    """On a fresh machine the first start of PowerShell can take longer than a step may."""
    if session_ready():
        open_form(90)[0].kill()


@needs_desktop
def test_fills_a_form_across_windows_and_verifies_the_outcome() -> None:
    before = set(_visible_windows())
    result = run(
        step("fill", "id=txtName", "Acme {Supplies} + Söhne"), step("select", "id=cmbCountry", "Germany"),
        step("click", "name=Save; type=Button"), step("window", value="warning"), step("screenshot", name="warning"),
        step("press", value="Enter"), step("window", value="suppliers"), step("check", "id=chkTerms"),
        step("check", "id=chkTerms"), step("click", "id=btnSave"), step("expectText", "id=lblResult", "SUP-77"),
        step("extractText", "id=lblResult", name="result"), step("extractText", "id=txtName", name="name"),
        step("extractText", "id=cmbCountry", name="country"))
    assert result.succeeded, (result.error_message, result.log)
    assert result.outputs == {"window": "Studio test: suppliers", "extracted": {
        "result": "Saved Acme {Supplies} + Söhne (Germany) as SUP-77",
        "name": "Acme {Supplies} + Söhne", "country": "Germany"}}
    assert [e.name for e in result.evidence] == ["warning", "final"]
    assert all(e.content.startswith(b"\x89PNG") for e in result.evidence)
    # The application is closed and every other window is still there.
    assert not [w for w in _visible_windows() if w not in before]


@needs_desktop
def test_comes_to_the_front_when_another_program_is_in_use() -> None:
    other, window = open_form()
    try:
        desktop._bring_to_front(window)
        result = run(step("click", "id=btnSave"), step("window", value="warning"), step("press", value="Enter"))
        assert result.succeeded, (result.error_message, result.log)
        # Screenshots leave out the invisible border, which shows what lies behind the window.
        frame, window_rect = desktop._visible_frame(window), win32gui.GetWindowRect(window)
        assert frame[0] > window_rect[0] and frame[2] < window_rect[2] and frame[3] < window_rect[3]
        assert win32gui.IsWindow(window), "a window that was there before must stay open"
    finally:
        other.kill()


@needs_desktop
def test_programs_the_user_opens_during_a_task_are_left_alone() -> None:
    opened: list[Any] = []

    def meanwhile() -> bool:  # asked before the first step, when the task's own form is open
        if not opened:
            opened.append(open_form())
        return False

    try:
        result = run(step("fill", "id=txtName", "task"), step("window", value="suppliers"),
                     step("extractText", "id=txtName", name="name"),
                     context=Context(meanwhile, lambda: pytest.fail("no credential")))
        assert result.succeeded, (result.error_message, result.log)
        assert result.outputs["extracted"] == {"name": "task"}
        [(process, window)] = opened
        assert win32gui.IsWindow(window) and process.poll() is None, "the user's program must stay open"
        name = Desktop(backend="uia").window(handle=window).child_window(auto_id="txtName").wrapper_object()
        assert name.get_value() == ""
    finally:
        for process, _ in opened:
            process.kill()


@needs_desktop
def test_the_last_step_may_close_the_application() -> None:
    result = run(step("press", value="Alt+F4"))
    assert result.succeeded, (result.error_message, result.log)
    assert (result.outputs["window"], result.evidence) == ("", [])


@needs_desktop
def test_a_window_that_is_still_closing_does_not_spoil_a_finished_task(monkeypatch: pytest.MonkeyPatch) -> None:
    """The picture is taken while the last step's window disappears, or cannot be taken at all."""
    take, attempts = desktop._visible_frame, []

    def closing(window: int, failures: int) -> tuple[int, int, int, int]:
        attempts.append(window)
        if len(attempts) <= failures:
            raise StepFailed("DesktopActionFailed", "the window was closed.")
        return take(window)

    for failures, evidence in ((2, ["final"]), (99, [])):
        attempts.clear()
        monkeypatch.setattr(desktop, "_visible_frame", lambda w, failures=failures: closing(w, failures))
        result = run(step("fill", "id=txtName", "done"), step("extractText", "id=txtName", name="name"))
        assert result.succeeded and result.outputs["extracted"] == {"name": "done"}, (result.error_message, result.log)
        assert [e.name for e in result.evidence] == evidence
        assert any("no final screenshot: the window was closed." in line for line in result.log) is (not evidence)
        # A picture that was asked for is a step like any other.
        attempts.clear()
        asked = run(step("screenshot", name="proof"))
        assert (asked.succeeded, asked.error_code) == (False, "DesktopActionFailed")


@needs_desktop
def test_failures_are_explained_and_kept_as_screenshots() -> None:
    wrong = run(step("expectText", "id=lblResult", "SUP-"), timeout=2)
    assert wrong.error_code == "ExpectationFailed" and '"Nothing saved"' in wrong.error_message
    assert [e.name for e in wrong.evidence] == ["failure"]


@needs_desktop
def test_missing_elements_choices_and_windows() -> None:
    missing = run(step("click", "id=nothing"), timeout=2)
    assert missing.error_code == "DesktopActionFailed" and "was not found" in missing.error_message
    choice = run(step("select", "id=cmbCountry", "Atlantis"), timeout=2)
    assert choice.error_code == "ExpectationFailed" and "Atlantis" in choice.error_message
    # Windows of other programs do not count, whatever their title.
    window = run(window="Program Manager", timeout=4)
    assert window.error_code == "ExpectationFailed" and "Studio test: suppliers" in window.error_message


@needs_desktop
def test_an_application_that_refuses_to_close_is_ended() -> None:
    before = set(_visible_windows())
    result = run(app="stubborn")
    assert result.succeeded and any("was ended" in line for line in result.log)
    time.sleep(0.3)
    assert not [w for w in _visible_windows() if w not in before]


@needs_desktop
def test_cancellation_and_applications_that_cannot_start() -> None:
    assert run(step("click", "id=btnSave"), context=Context(lambda: True, lambda: pytest.fail("no"))
               ).error_code == "Cancelled"
    broken = run(app="missing")
    assert broken.infrastructure_failure and "could not start" in broken.error_message


def test_only_allowed_applications_can_be_started(tmp_path: Path) -> None:
    assert run(app="cmd").error_code == "ApplicationNotAllowed"
    for name, path in [("Bad Name", POWERSHELL), ("ok", "powershell.exe"), ("ok", r"C:\missing\none.exe")]:
        with pytest.raises(ValueError):
            applications.allow(tmp_path, name, path, [])
    assert applications.load(tmp_path) == {}
    applications.allow(tmp_path, "shell", POWERSHELL, ["-NoProfile"])
    assert applications.load(tmp_path) == {"shell": Application("shell", POWERSHELL, ["-NoProfile"])}
    assert applications.disallow(tmp_path, "shell") and not applications.disallow(tmp_path, "shell")


def test_keys_and_selectors() -> None:
    assert [key_sequence(k) for k in ("Enter", "Control+S", "Alt+F4", "Shift+Tab", "a", "%", "+", "Ctrl+Shift+N")] == [
        "{ENTER}", "^s", "%{F4}", "+{TAB}", "a", "{%}", "{+}", "^+n"]
    for bad in ("Win+R", "Entr", "", "Control+"):
        with pytest.raises(StepFailed):
            key_sequence(bad)
    assert criteria("id=a; type=Edit") == {"auto_id": "a", "control_type": "Edit"}
    with pytest.raises(StepFailed):
        criteria("#a")


def test_a_locked_session_takes_no_desktop_tasks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    applications.allow(tmp_path, "shell", POWERSHELL, [])
    monkeypatch.setattr(main, "interactive", lambda: True)
    for ready in (True, False):
        monkeypatch.setattr(main, "session_ready", lambda ready=ready: ready)
        assert ("desktop:shell" in main.describe(tmp_path, 1, None)["capabilities"]) is ready
    monkeypatch.setattr(main, "session_ready", lambda: True)
    assert "desktop:shell" not in main.describe(tmp_path, 1, "unattended")["capabilities"]
    monkeypatch.setattr(desktop, "session_ready", lambda: False)
    assert run().infrastructure_failure
