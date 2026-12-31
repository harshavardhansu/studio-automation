"""Runs browser tasks (ADR-0007): the declared steps, with screenshots as evidence. The payload
contains only concrete values; nothing is evaluated here.

A task gets a fresh browser with its own download folder, deleted afterwards. If the task names a
session, the browser stays open and later tasks of the same execution go on in the same page.
"""

import hashlib
import mimetypes
import queue
import re
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import AbstractContextManager, contextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Locator, Page, Playwright, sync_playwright
from playwright.sync_api import TimeoutError as PlaywrightTimeout

from studio_worker.hosts import LOCAL_HOSTS, host_allowed
from studio_worker.results import Context, CredentialUnavailable, Evidence, Result

MAX_STEPS = 100
MAX_SCREENSHOTS = 15
MAX_SESSIONS = 20
_URL = re.compile(r"https?://\S+")


class ExpectationFailed(Exception):
    pass


class _Broken(Exception):
    """The browser could not be used at all."""


@dataclass
class _Open:
    """An open page. Fields that were filled with secrets stay hidden in every later screenshot."""

    page: Page
    secret_fields: list[Locator] = field(default_factory=list)


@dataclass
class _Job:
    payload: dict[str, Any]
    context: Context
    done: threading.Event = field(default_factory=threading.Event)
    result: Result | None = None


class BrowserRunner:
    def __init__(self, step_timeout: float = 15,
                 start_playwright: Callable[[], AbstractContextManager[Playwright]] = sync_playwright,
                 idle_seconds: float = 600) -> None:
        self._step_timeout = step_timeout
        self._start_playwright = start_playwright
        self._idle = idle_seconds
        self._sessions: dict[str, _Session] = {}
        self._lock = threading.Lock()

    def run(self, payload: dict[str, Any], context: Context) -> Result:
        """Asks before every step whether the task was cancelled."""
        start_url, steps = str(payload.get("startUrl") or ""), payload.get("steps") or []
        name = str(payload.get("session") or "")
        if not _URL.fullmatch(start_url) and (start_url or not name):
            return Result(error_code="InvalidTask", error_message="The start URL must be an http or https URL.")
        if len(steps) > MAX_STEPS:
            return Result(error_code="InvalidTask", error_message=f"A task may have at most {MAX_STEPS} steps.")
        try:
            if name:
                return self._in_session(f"{context.execution_id}:{name}", name, payload, context)
            with self.open(payload) as opened:
                return self.perform(opened, payload, context)
        except _Broken as e:
            return Result(error_code="WorkerInfrastructureFailure", error_message=str(e), infrastructure_failure=True)

    # Sessions

    def sessions(self) -> list[str]:
        """The browsers that are kept open, as ``execution id:name``."""
        with self._lock:
            return [key for key, session in self._sessions.items() if session.is_alive()]

    def end_sessions(self, keys: Iterable[str] | None = None) -> None:
        """Closes browsers, all of them when no keys are given."""
        with self._lock:
            ending = [self._sessions.pop(k) for k in list(self._sessions if keys is None else keys)
                      if k in self._sessions]
        for session in ending:
            session.end()

    def _in_session(self, key: str, name: str, payload: dict[str, Any], context: Context) -> Result:
        with self._lock:
            self._sessions = {k: s for k, s in self._sessions.items() if s.is_alive()}
            session = self._sessions.get(key)
            if session is None:
                if not payload.get("startUrl"):
                    return Result(error_code="SessionLost", error_message=f"The browser '{name}' is not open here. It "
                                  f"was closed after {self._idle / 60:g} minutes without use, by an earlier step, or "
                                  "because the worker was restarted.")
                if len(self._sessions) >= MAX_SESSIONS:
                    raise _Broken(f"This worker already keeps {MAX_SESSIONS} browsers open.")
                session = self._sessions[key] = _Session(self, payload, self._idle)
                session.start()
        result = session.run_job(_Job(payload, context))
        steps = payload.get("steps") or []
        if result.infrastructure_failure or (steps and steps[-1].get("action") == "close" and result.succeeded):
            self.end_sessions([key])
        return result

    # One browser

    @contextmanager
    def open(self, payload: dict[str, Any]) -> Iterator[_Open]:
        channel = "msedge" if payload.get("browser") == "msedge" else "chrome"
        try:
            manager = self._start_playwright()
            playwright = manager.__enter__()
        except Exception as e:
            raise _Broken(f"Playwright could not start: {_first_line(e)}") from None
        try:
            with tempfile.TemporaryDirectory(prefix="studio-worker-", ignore_cleanup_errors=True) as downloads:
                try:
                    # The browser installed on this machine; nothing is downloaded.
                    browser = playwright.chromium.launch(
                        channel=channel, headless=payload.get("headless") is not False, downloads_path=downloads)
                except PlaywrightError as e:
                    raise _Broken(f"The {channel} browser could not start: {_first_line(e)}") from None
                try:
                    context = browser.new_context(accept_downloads=True, viewport={"width": 1280, "height": 800})
                    context.set_default_timeout(self._step_timeout * 1000)
                    context.set_default_navigation_timeout(self._step_timeout * 2000)
                    yield _Open(context.new_page())
                except PlaywrightError as e:
                    raise _Broken(f"The {channel} browser stopped working: {_first_line(e)}") from None
                finally:
                    with suppress(PlaywrightError):
                        browser.close()
        finally:
            manager.__exit__(None, None, None)

    def perform(self, opened: _Open, payload: dict[str, Any], context: Context) -> Result:
        return _Task(opened, self._step_timeout, context).run(str(payload.get("startUrl") or ""),
                                                              payload.get("steps") or [])


class _Session(threading.Thread):
    """Keeps one browser open. Playwright allows only the thread that opened a browser to use it, so
    the tasks are handed to this thread."""

    def __init__(self, runner: BrowserRunner, payload: dict[str, Any], idle: float) -> None:
        super().__init__(name="browser-session", daemon=True)
        self._runner = runner
        self._payload = payload
        self._idle = idle
        self._jobs: queue.Queue[_Job | None] = queue.Queue()
        self._problem = "The browser stopped working."

    def run_job(self, job: _Job) -> Result:
        self._jobs.put(job)
        while not job.done.wait(0.5):
            if not self.is_alive() and not job.done.is_set():
                return Result(error_code="WorkerInfrastructureFailure", error_message=self._problem,
                              infrastructure_failure=True)
        assert job.result
        return job.result

    def end(self) -> None:
        self._jobs.put(None)

    def run(self) -> None:
        try:
            with self._runner.open(self._payload) as opened:
                while job := self._next():
                    job.result = self._runner.perform(opened, job.payload, job.context)
                    job.done.set()
        except _Broken as e:
            self._problem = str(e)
        except Exception as e:
            self._problem = f"The browser session failed: {type(e).__name__}: {_first_line(e)}"

    def _next(self) -> _Job | None:
        try:
            return self._jobs.get(timeout=self._idle)
        except queue.Empty:
            return None


class _Task:
    def __init__(self, opened: _Open, timeout: float, context: Context) -> None:
        self._page = opened.page
        self._timeout = timeout
        self._context = context
        self._extracted: dict[str, str] = {}
        self._downloads: dict[str, dict[str, Any]] = {}
        self._secret_fields = opened.secret_fields
        self._evidence: list[Evidence] = []
        self._log: list[str] = []

    def run(self, start_url: str, steps: list[dict[str, Any]]) -> Result:
        page, current = self._page, f"open {start_url}" if start_url else "go on in the open browser"
        waiting: dict[str, Any] = {}
        try:
            self._note(current)
            if start_url:
                page.goto(start_url)
            for index, step in enumerate(steps, 1):
                waiting = step
                if self._context.cancelled():
                    self._note(f"cancelled before step {index}")
                    return self._failure("Cancelled", "The task was cancelled.")
                current = f"step {index} ({' '.join(str(step[k]) for k in ('action', 'selector') if step.get(k))})"
                self._note(current)
                self._perform(step)
            # Every task leaves evidence of where it ended, unless its last step captured exactly that.
            if not steps or steps[-1].get("action") != "screenshot":
                self._screenshot("final")
            outputs = {"extracted": self._extracted, "downloads": self._downloads,
                       "url": page.url, "title": page.title()}
            self._note(f"finished {len(steps)} steps")
            return Result(outputs, evidence=self._evidence, log=self._log)
        except ExpectationFailed as e:
            self._note(f"expectation failed: {e}")
            return self._failure("ExpectationFailed", f"{current}: {e}", screenshot=True)
        except CredentialUnavailable as e:
            return self._failure("CredentialUnavailable", f"{current}: {e}")
        except PlaywrightTimeout as e:
            self._note(f"timeout: {_first_line(e)}")
            return self._failure("BrowserActionFailed", f"{current} timed out after {self._timeout:g} s: "
                                 f"{self._why_in_vain(waiting) or _first_line(e)}", screenshot=True)
        except PlaywrightError as e:
            self._note(f"failed: {_first_line(e)}")
            return self._failure("BrowserActionFailed", f"{current} failed: {_first_line(e)}", screenshot=True)

    def _why_in_vain(self, step: dict[str, Any]) -> str | None:
        """What a person would say about a step that has waited until its time was up."""
        selector = str(step.get("selector") or "")
        if not selector:
            return None
        element = self._page.locator(selector).first
        try:
            if not self._page.locator(selector).count():
                return "nothing on the page matches it."
            if not element.is_visible():
                return "it is on the page, but not visible."
            if not element.is_enabled():
                return "it is on the page, but disabled."
            if step.get("action") == "select":
                wanted = str(step.get("value") or "")
                entries = element.evaluate("e => [...(e.options ?? [])].map(o => [o.value, o.label.trim()])")
                if not any(wanted in entry for entry in entries):
                    names = ", ".join(label for _, label in entries if label)
                    return (f"the list has no entry '{_abbreviate(wanted, 100)}'. "
                            f"Its entries: {_abbreviate(names, 300) or 'none'}.")
        except PlaywrightError:
            pass
        return None

    def _perform(self, step: dict[str, Any]) -> None:
        action, value = step.get("action"), step.get("value")
        text = "" if value is None else str(value)
        if action == "goto":
            if not _URL.fullmatch(text):
                raise ExpectationFailed("goto needs an http or https URL.")
            self._page.goto(text)
            return
        if action == "screenshot":
            self._screenshot(str(step.get("name") or "").strip() or "step")
            return
        if action == "type":
            self._page.keyboard.type(text)  # into whatever has the focus
            return
        if action == "close":
            return  # the last step: the browser closes after the final screenshot
        selector = str(step.get("selector") or "")
        element = self._page.locator(selector).first
        match action:
            case "click":
                element.click()
            case "fill":
                element.fill(text)
            case "select":
                element.select_option(text)
            case "check":
                element.check()
            case "press":
                element.press(text)
            case "waitFor":
                element.wait_for()
            case "expectVisible":
                try:
                    element.wait_for(state="visible")
                except PlaywrightTimeout:
                    raise ExpectationFailed(f"{selector} is not visible.") from None
            case "expectText":
                self._expect_text(selector, text)
            case "isVisible":  # within the given seconds
                self._extracted[str(step.get("name"))] = "true" if self._is_visible(element, text) else "false"
            case "extractText":
                self._extracted[str(step.get("name"))] = _abbreviate(_content(element).strip(), 10_000)
            case "fillSecret":
                self._fill_secret(element, str(step.get("name")))
            case "upload":
                name = str(step.get("name"))
                element.set_input_files({"name": name, "mimeType": mimetypes.guess_type(name)[0] or "text/plain",
                                         "buffer": text.encode()})
            case "download":
                with self._page.expect_download() as started:
                    element.click()
                content = Path(started.value.path()).read_bytes()
                self._downloads[str(step.get("name"))] = {
                    "fileName": started.value.suggested_filename, "sizeBytes": len(content),
                    "sha256": hashlib.sha256(content).hexdigest()}
            case _:
                raise ExpectationFailed(f"Unknown action '{action}'.")

    @staticmethod
    def _is_visible(element: Locator, seconds: str) -> bool:
        try:
            limit = min(max(float(seconds), 0.0), 60.0)
        except ValueError:
            raise ExpectationFailed(f"'{seconds}' is not a number of seconds.") from None
        try:
            element.wait_for(state="visible", timeout=max(limit * 1000, 1))
        except PlaywrightTimeout:
            return False
        return True

    def _expect_text(self, selector: str, expected: str) -> None:
        element = self._page.locator(selector).first
        try:
            element.wait_for()
            text = element.inner_text()
        except PlaywrightTimeout:
            raise ExpectationFailed(f"{selector} was not found.") from None
        # Pages often show interim text ("Processing...") before the outcome, so keep re-reading
        # until the text matches or the step's time is up.
        deadline = time.monotonic() + self._timeout
        while expected not in text and time.monotonic() < deadline:
            self._page.wait_for_timeout(100)
            try:
                text = element.inner_text(timeout=1000)
            except PlaywrightTimeout:
                text = ""
        if expected not in text:
            raise ExpectationFailed(f'expected {selector} to contain "{expected}" but it was '
                                    f'"{_abbreviate(text, 200)}".')

    def _fill_secret(self, element: Locator, name: str) -> None:
        """Types a part of the credential, but only into pages of its allowed hosts."""
        credential = self._context.credential()
        url = urlsplit(self._page.url)
        if not host_allowed(credential.allowed_hosts, url.hostname or "") or (
                url.scheme != "https" and url.hostname not in LOCAL_HOSTS):
            raise ExpectationFailed(f"the credential may not be used on {url.scheme}://{url.hostname}.")
        if name not in credential.values:
            raise ExpectationFailed(f"the credential has no '{name}'.")
        self._secret_fields.append(element)  # hidden in screenshots, whatever kind of field it is
        try:
            element.fill(credential.values[name])
        except PlaywrightTimeout:
            raise ExpectationFailed("the field was not found or cannot be filled.") from None
        except PlaywrightError:
            # Playwright's message may repeat the value.
            raise ExpectationFailed("the field cannot be filled.") from None

    def _screenshot(self, name: str) -> None:
        if len(self._evidence) < MAX_SCREENSHOTS:
            self._evidence.append(Evidence("SCREENSHOT", name, self._page.screenshot(mask=self._secret_fields)))

    def _failure(self, code: str, message: str, screenshot: bool = False) -> Result:
        if screenshot:
            with suppress(PlaywrightError):  # the page may be gone; the failure is still reported
                self._screenshot("failure")
        return Result(error_code=code, error_message=message, evidence=self._evidence, log=self._log)

    def _note(self, message: str) -> None:
        self._log.append(f"{datetime.now(UTC):%Y-%m-%dT%H:%M:%S.%fZ} {message}")


def _content(element: Locator) -> str:
    """The text of an element; for fields, what is entered."""
    field = element.evaluate("e => ['INPUT', 'TEXTAREA', 'SELECT'].includes(e.tagName)")
    return element.input_value() if field else element.inner_text()


def _first_line(e: Exception) -> str:
    return _abbreviate((str(e) or type(e).__name__).splitlines()[0], 500)


def _abbreviate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + "…"
