"""Runs one browser task (ADR-0007): a fresh browser and context, the declared steps, and
screenshots as evidence. The payload contains only concrete values; nothing is evaluated here.
Every task gets its own download folder, deleted afterwards."""

import hashlib
import mimetypes
import re
import tempfile
import time
from collections.abc import Callable
from contextlib import AbstractContextManager, suppress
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
_URL = re.compile(r"https?://\S+")


class ExpectationFailed(Exception):
    pass


class BrowserRunner:
    def __init__(self, step_timeout: float = 15,
                 start_playwright: Callable[[], AbstractContextManager[Playwright]] = sync_playwright) -> None:
        self._step_timeout = step_timeout
        self._start_playwright = start_playwright

    def run(self, payload: dict[str, Any], context: Context) -> Result:
        """Asks before every step whether the task was cancelled."""
        start_url, steps = str(payload.get("startUrl")), payload.get("steps") or []
        if not _URL.fullmatch(start_url):
            return Result(error_code="InvalidTask", error_message="The start URL must be an http or https URL.")
        if len(steps) > MAX_STEPS:
            return Result(error_code="InvalidTask", error_message=f"A task may have at most {MAX_STEPS} steps.")
        try:
            manager = self._start_playwright()
            playwright = manager.__enter__()
        except Exception as e:
            return _broken(f"Playwright could not start: {_first_line(e)}")
        try:
            with tempfile.TemporaryDirectory(prefix="studio-worker-", ignore_cleanup_errors=True) as downloads:
                return self._run(playwright, payload, start_url, steps, downloads, context)
        finally:
            manager.__exit__(None, None, None)

    def _run(self, playwright: Playwright, payload: dict[str, Any], start_url: str, steps: list[dict[str, Any]],
             downloads: str, task: Context) -> Result:
        channel = "msedge" if payload.get("browser") == "msedge" else "chrome"
        try:
            # The browser installed on this machine; nothing is downloaded.
            browser = playwright.chromium.launch(channel=channel, headless=payload.get("headless") is not False,
                                                 downloads_path=downloads)
        except PlaywrightError as e:
            return _broken(f"The {channel} browser could not start: {_first_line(e)}")
        try:
            context = browser.new_context(accept_downloads=True, viewport={"width": 1280, "height": 800})
            context.set_default_timeout(self._step_timeout * 1000)
            context.set_default_navigation_timeout(self._step_timeout * 2000)
            return _Task(context.new_page(), self._step_timeout, task).run(start_url, steps)
        except PlaywrightError as e:
            return _broken(f"The {channel} browser stopped working: {_first_line(e)}")
        finally:
            with suppress(PlaywrightError):
                browser.close()


class _Task:
    def __init__(self, page: Page, timeout: float, context: Context) -> None:
        self._page = page
        self._timeout = timeout
        self._context = context
        self._extracted: dict[str, str] = {}
        self._downloads: dict[str, dict[str, Any]] = {}
        self._secret_fields: list[Locator] = []
        self._evidence: list[Evidence] = []
        self._log: list[str] = []

    def run(self, start_url: str, steps: list[dict[str, Any]]) -> Result:
        page, current = self._page, f"open {start_url}"
        try:
            self._note(f"goto {start_url}")
            page.goto(start_url)
            for index, step in enumerate(steps, 1):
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
                                 f"{_first_line(e)}", screenshot=True)
        except PlaywrightError as e:
            self._note(f"failed: {_first_line(e)}")
            return self._failure("BrowserActionFailed", f"{current} failed: {_first_line(e)}", screenshot=True)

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
            case "extractText":
                self._extracted[str(step.get("name"))] = _abbreviate(element.inner_text().strip(), 10_000)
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


def _broken(message: str) -> Result:
    return Result(error_code="WorkerInfrastructureFailure", error_message=message, infrastructure_failure=True)


def _first_line(e: Exception) -> str:
    return _abbreviate((str(e) or type(e).__name__).splitlines()[0], 500)


def _abbreviate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + "…"
