"""Runs one desktop task (ADR-0010): starts an application the worker's owner allowed, runs the
declared steps in its windows with real keyboard and mouse input, and takes screenshots.

Only windows of the started application, and of programs it starts itself, are touched. The user's
own windows are never clicked, typed into or closed, even if they open while the task runs. Works
only in an attended session: signed in and unlocked.
"""

import subprocess
import sys
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from typing import Any

from studio_worker.applications import Application
from studio_worker.results import Context, Evidence, Result

if sys.platform == "win32":
    import ctypes
    import warnings
    from ctypes import wintypes

    sys.coinit_flags = 0  # type: ignore[attr-defined]  # COM objects are shared between the slots' threads
    import comtypes
    import pywintypes
    import win32api
    import win32con
    import win32gui
    import win32job
    import win32process
    import win32service
    import win32ts
    from PIL import ImageGrab
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # it reports the setting above
        from pywinauto import Desktop, keyboard
    from pywinauto.findwindows import ElementNotFoundError
    from pywinauto.timings import TimeoutError as ElementTimeout

MAX_STEPS = 100
MAX_SCREENSHOTS = 15
_KEYS = {"enter": "{ENTER}", "tab": "{TAB}", "escape": "{ESC}", "backspace": "{BACKSPACE}", "delete": "{DELETE}",
         "insert": "{INSERT}", "home": "{HOME}", "end": "{END}", "pageup": "{PGUP}", "pagedown": "{PGDN}",
         "arrowup": "{UP}", "arrowdown": "{DOWN}", "arrowleft": "{LEFT}", "arrowright": "{RIGHT}", "space": "{SPACE}",
         **{f"f{n}": f"{{F{n}}}" for n in range(1, 13)}}
_MODIFIERS = {"control": "^", "ctrl": "^", "alt": "%", "shift": "+"}


class StepFailed(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def session_ready() -> bool:
    """Whether this process may use the desktop now: a user's session, not locked."""
    if sys.platform != "win32":
        return False
    if win32ts.ProcessIdToSessionId(win32api.GetCurrentProcessId()) == 0:
        return False  # services have no desktop
    try:
        desktop = win32service.OpenInputDesktop(0, False, win32con.DESKTOP_READOBJECTS)
    except pywintypes.error:
        return False  # the lock screen and permission prompts have their own desktop
    try:
        return bool(win32service.GetUserObjectInformation(desktop, win32con.UOI_NAME) == "Default")
    finally:
        desktop.CloseDesktop()


def key_sequence(keys: str) -> str:
    """Keys written like ``Enter`` or ``Control+S``, in pywinauto's notation."""
    *modifiers, key = keys.split("+") if keys != "+" else ["+"]
    if any(m.strip().lower() not in _MODIFIERS for m in modifiers):
        raise StepFailed("InvalidTask", f"Unknown keys '{keys}'. Use for example Enter, Tab, F5 or Control+S.")
    name = key.strip() or key
    pressed = _KEYS.get(name.lower())
    if pressed is None:
        if len(name) != 1 or not name.isprintable():
            raise StepFailed("InvalidTask", f"Unknown keys '{keys}'. Use for example Enter, Tab, F5 or Control+S.")
        pressed = f"{{{name}}}" if name in "+^%~(){}[]" else name.lower() if modifiers else name
    return "".join(_MODIFIERS[m.strip().lower()] for m in modifiers) + pressed


def criteria(selector: str) -> dict[str, str]:
    """``id=txtName; type=Edit`` as search criteria."""
    names = {"id": "auto_id", "name": "title", "type": "control_type"}
    found = {}
    for part in selector.split(";"):
        key, _, value = part.strip().partition("=")
        if key not in names or not value:
            raise StepFailed("InvalidTask", f"The selector '{selector}' is not valid.")
        found[names[key]] = value.strip()
    return found


class DesktopRunner:
    # The session has one keyboard and one mouse.
    _exclusive = threading.Lock()

    def __init__(self, applications: Callable[[], dict[str, Application]], step_timeout: float = 15) -> None:
        self._applications = applications
        self._step_timeout = step_timeout

    def run(self, payload: dict[str, Any], context: Context) -> Result:
        steps = payload.get("steps") or []
        if len(steps) > MAX_STEPS:
            return Result(error_code="InvalidTask", error_message=f"A task may have at most {MAX_STEPS} steps.")
        name = str(payload.get("application"))
        application = self._applications().get(name)
        if application is None:
            return Result(error_code="ApplicationNotAllowed",
                          error_message=f"The application '{name}' is not allowed on this worker.")
        with self._exclusive:
            if not session_ready():
                return Result(error_code="WorkerInfrastructureFailure", infrastructure_failure=True,
                              error_message="The Windows session is locked or has no desktop.")
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
            try:
                return _Task(application, self._step_timeout, context).run(str(payload.get("window")), steps)
            finally:
                comtypes.CoUninitialize()


class _Program:
    """A started application together with every process it starts, held in a Windows job object. This
    is what tells the task's windows from those of programs the user opens meanwhile."""

    def __init__(self, application: Application) -> None:
        self._job = win32job.CreateJobObject(None, "")
        limits = win32job.QueryInformationJobObject(self._job, win32job.JobObjectExtendedLimitInformation)
        # If the worker itself dies, Windows ends the application, too.
        limits["BasicLimitInformation"]["LimitFlags"] = win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        win32job.SetInformationJobObject(self._job, win32job.JobObjectExtendedLimitInformation, limits)
        # Suspended until it is in the job, so it cannot start anything outside.
        process, thread, _, _ = win32process.CreateProcess(
            application.path, subprocess.list2cmdline([application.path, *application.arguments]), None, None, False,
            win32con.CREATE_SUSPENDED, None, str(Path(application.path).parent), win32process.STARTUPINFO())
        try:
            win32job.AssignProcessToJobObject(self._job, process)
        except pywintypes.error:
            win32api.TerminateProcess(process, 1)
            raise
        win32process.ResumeThread(thread)

    def processes(self) -> set[int]:
        return set(win32job.QueryInformationJobObject(self._job, win32job.JobObjectBasicProcessIdList))

    def end(self) -> None:
        with suppress(pywintypes.error):
            win32job.TerminateJobObject(self._job, 1)
        self._job.Close()


class _Task:
    def __init__(self, application: Application, timeout: float, context: Context) -> None:
        self._application = application
        self._timeout = timeout
        self._context = context
        self._window: int = 0
        self._shown = 0.0
        self._extracted: dict[str, str] = {}
        self._evidence: list[Evidence] = []
        self._log: list[str] = []

    def run(self, title: str, steps: list[dict[str, Any]]) -> Result:
        current = f"start {self._application.name}"
        self._note(current)
        try:
            self._program = _Program(self._application)
        except pywintypes.error as e:
            return Result(error_code="WorkerInfrastructureFailure", infrastructure_failure=True, log=self._log,
                          error_message=f"{self._application.name} could not start: {e.strerror}")
        try:
            self._switch(title)
            for index, step in enumerate(steps, 1):
                if self._context.cancelled():
                    self._note(f"cancelled before step {index}")
                    return self._failure("Cancelled", "The task was cancelled.")
                current = f"step {index} ({' '.join(str(step[k]) for k in ('action', 'selector') if step.get(k))})"
                self._note(current)
                self._perform(step)
            self._note(f"finished {len(steps)} steps")
            self._final_screenshot(wanted=not steps or steps[-1].get("action") != "screenshot")
            return Result({"extracted": self._extracted,
                           "window": win32gui.GetWindowText(self._window) if self._window else ""},
                          evidence=self._evidence, log=self._log)
        except StepFailed as e:
            return self._failure(e.code, f"{current}: {e}", screenshot=True)
        except (ElementTimeout, ElementNotFoundError):
            return self._failure("DesktopActionFailed", f"{current}: the element was not found, or was not visible and "
                                 f"enabled, within {self._timeout:g} s.", screenshot=True)
        except Exception as e:  # UI automation raises many kinds of errors when a window changes or closes
            return self._failure("DesktopActionFailed", f"{current} failed: {type(e).__name__}: {str(e)[:300]}",
                                 screenshot=True)
        finally:
            self._close()

    # Windows

    def _own_windows(self) -> list[int]:
        """Windows of the program and of the programs it started. Everything else is the user's."""
        own = self._program.processes()
        return [w for w in _visible_windows() if _process_of(w) in own]

    def _switch(self, title: str) -> None:
        deadline = time.monotonic() + self._timeout
        while True:
            for window in self._own_windows():
                if title.casefold() in win32gui.GetWindowText(window).casefold():
                    self._window, self._shown = window, time.monotonic()
                    self._note(f"window '{win32gui.GetWindowText(window)}'")
                    return
            if time.monotonic() > deadline:
                titles = ", ".join(f"'{win32gui.GetWindowText(w)}'" for w in self._own_windows()) or "none"
                raise StepFailed("ExpectationFailed", f"no window of the application has '{title}' in its title "
                                 f"(its windows: {titles}).")
            if self._context.cancelled():
                raise StepFailed("Cancelled", "The task was cancelled.")
            time.sleep(0.1)

    def _activate(self) -> None:
        """Brings the window to the front, and refuses to send input anywhere else."""
        deadline = time.monotonic() + 3
        while not (self._front() and win32gui.IsWindow(self._window)):
            if not win32gui.IsWindow(self._window):
                raise StepFailed("DesktopActionFailed", "the window was closed.")
            _bring_to_front(self._window)
            if time.monotonic() > deadline:
                raise StepFailed("DesktopActionFailed", "the window could not be brought to the front, so no input was "
                                 "sent.")
            time.sleep(0.1)

    def _front(self) -> bool:
        return bool(win32gui.GetForegroundWindow() == self._window)

    def _element(self, selector: str, state: str = "exists visible enabled") -> Any:
        found = Desktop(backend="uia").window(handle=self._window).child_window(**criteria(selector), found_index=0)
        return found.wait(state, timeout=self._timeout, retry_interval=0.1)

    # Steps

    def _perform(self, step: dict[str, Any]) -> None:
        action, selector = step.get("action"), str(step.get("selector") or "")
        text = "" if step.get("value") is None else str(step["value"])
        match action:
            case "window":
                self._switch(text)
            case "screenshot":
                self._screenshot(str(step.get("name") or "").strip() or "step")
            case "press":
                keys = key_sequence(text)
                self._activate()
                keyboard.send_keys(keys, pause=0.02)
            case "click":
                self._click(self._element(selector))
            case "fill":
                element = self._element(selector)
                self._activate()
                element.set_edit_text(text)
            case "select":
                self._activate()
                self._select(self._element(selector), text)
            case "check":
                element = self._element(selector)
                self._activate()
                if element.element_info.control_type == "RadioButton":
                    element.select()
                elif element.get_toggle_state() != 1:
                    element.toggle()
            case "waitFor":
                self._element(selector, "exists visible")
            case "expectText":
                self._expect_text(selector, text)
            case "extractText":
                self._extracted[str(step.get("name"))] = _text(self._element(selector, "exists visible"))[:10_000]
            case _:
                raise StepFailed("InvalidTask", f"Unknown action '{action}'.")

    def _click(self, element: Any) -> None:
        self._activate()
        point = element.rectangle().mid_point()
        # Something else may lie on top; it must not receive the click.
        if _process_of(win32gui.WindowFromPoint((point.x, point.y))) not in self._program.processes():
            raise StepFailed("DesktopActionFailed", "another program covers the element, so it was not clicked.")
        element.click_input()

    @staticmethod
    def _select(element: Any, text: str) -> None:
        missing = StepFailed("ExpectationFailed", f'there is no choice "{text}".')
        native = Desktop(backend="win32").window(handle=element.handle).wrapper_object() if element.handle else None
        if native and hasattr(native, "item_texts"):
            # Classic list and combo boxes take the choice directly. Opening them instead makes some
            # toolkits report a broken element tree.
            if text not in native.item_texts():
                raise missing
            native.select(text)
            return
        combo = element.element_info.control_type == "ComboBox"
        if combo:
            element.expand()
        try:
            deadline = time.monotonic() + 2  # the list of a combo box appears a moment after it opens
            while not (found := [i for i in element.descendants(control_type="ListItem") if i.window_text() == text]):
                if time.monotonic() > deadline:
                    raise missing
                time.sleep(0.1)
            found[0].iface_selection_item.Select()
        finally:
            if combo:
                element.collapse()  # an open list would swallow the next click

    def _expect_text(self, selector: str, expected: str) -> None:
        deadline = time.monotonic() + self._timeout
        element = self._element(selector, "exists visible")
        while expected not in (text := _text(element)):
            if time.monotonic() > deadline or self._context.cancelled():
                raise StepFailed("ExpectationFailed", f'expected {selector} to contain "{expected}" but it was '
                                 f'"{text[:200]}".')
            time.sleep(0.1)

    def _screenshot(self, name: str) -> None:
        if len(self._evidence) >= MAX_SCREENSHOTS:
            return
        self._activate()  # only this window's area is captured, and it must be on top
        # Windows fades a new window in; until then the picture would show what lies behind it.
        time.sleep(max(0.15, self._shown + 0.5 - time.monotonic()))
        image = BytesIO()
        ImageGrab.grab(_visible_frame(self._window), all_screens=True).save(image, "PNG")
        self._evidence.append(Evidence("SCREENSHOT", name, image.getvalue()))

    # End

    def _final_screenshot(self, wanted: bool) -> None:
        """Every step is done, so a missing picture is only noted: reporting a failure here could make
        the work happen twice. The last step often closes a window, which takes a moment."""
        problem = ""
        for _ in range(4):
            if not win32gui.IsWindow(self._window):
                self._window, self._shown = next(iter(self._own_windows()), 0), time.monotonic()
            if not self._window or not wanted:
                return
            try:
                return self._screenshot("final")
            except (StepFailed, pywintypes.error, OSError) as e:
                problem = str(e)
                time.sleep(0.25)
        self._note(f"no final screenshot: {problem}")

    def _failure(self, code: str, message: str, screenshot: bool = False) -> Result:
        self._note(f"failed: {message}")
        if screenshot and self._window:
            with suppress(Exception):  # the window may be gone; the failure is still reported
                self._screenshot("failure")
        return Result(error_code=code, error_message=message, evidence=self._evidence, log=self._log)

    def _close(self) -> None:
        """Closes the program, by force if it does not close itself (for example to ask about saving)."""
        try:
            deadline = time.monotonic() + 3
            while self._program.processes() and time.monotonic() < deadline:
                for window in self._own_windows():
                    with suppress(pywintypes.error):
                        win32gui.PostMessage(window, win32con.WM_CLOSE, 0, 0)
                time.sleep(0.3)
            if self._program.processes():
                self._note("the application did not close itself and was ended")
        finally:
            self._program.end()

    def _note(self, message: str) -> None:
        self._log.append(f"{datetime.now(UTC):%Y-%m-%dT%H:%M:%S.%fZ} {message}")


def _text(element: Any) -> str:
    kind = element.element_info.control_type
    with suppress(Exception):
        if kind == "Edit":
            return str(element.get_value())
        if kind == "ComboBox":
            return str(element.selected_text())
        if kind == "Document":
            return str(element.iface_text.DocumentRange.GetText(-1))
    return str(element.window_text())


def _visible_windows() -> list[int]:
    found: list[int] = []
    win32gui.EnumWindows(lambda w, _: found.append(w) if win32gui.IsWindowVisible(w) and win32gui.GetWindowText(w)
                         else None, None)
    return found


def _bring_to_front(window: int) -> None:
    """Windows refuses this to a background program while the user works in another one. Joining the
    input of the program in front for a moment is the documented way for its request to count."""
    if win32gui.IsIconic(window):
        win32gui.ShowWindow(window, win32con.SW_RESTORE)
    with suppress(pywintypes.error):
        win32gui.SetForegroundWindow(window)
    front = win32gui.GetForegroundWindow()
    if front == window or not front:
        return
    own, other = win32api.GetCurrentThreadId(), win32process.GetWindowThreadProcessId(front)[0]
    with suppress(pywintypes.error):
        win32process.AttachThreadInput(own, other, True)
        try:
            win32gui.BringWindowToTop(window)
            win32gui.SetForegroundWindow(window)
        finally:
            win32process.AttachThreadInput(own, other, False)
    if win32gui.GetForegroundWindow() != window:
        _click_title_bar(window)


def _click_title_bar(window: int) -> None:
    """What a person would do. Needed when a system window, such as a notification, keeps the focus."""
    with suppress(pywintypes.error, StepFailed):
        left, top, right, _ = _visible_frame(window)
        point = (left + (right - left) // 2, top + 8)
        if win32gui.GetAncestor(win32gui.WindowFromPoint(point), win32con.GA_ROOT) != window:
            return  # something lies on top; it must not receive the click
        before = win32api.GetCursorPos()
        win32api.SetCursorPos(point)
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0)
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0)
        time.sleep(0.1)
        win32api.SetCursorPos(before)


def _visible_frame(window: int) -> tuple[int, int, int, int]:
    """The window as it is seen. GetWindowRect adds an invisible border, through which a screenshot
    would show what lies behind the window."""
    frame = wintypes.RECT()
    extended_frame_bounds = 9
    if ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(window), extended_frame_bounds, ctypes.byref(frame),
                                                  ctypes.sizeof(frame)):
        raise StepFailed("DesktopActionFailed", "Windows did not report where the window is, so no screenshot was "
                         "taken.")
    return frame.left + 1, frame.top + 1, frame.right - 1, frame.bottom - 1  # the edge line is translucent


def _process_of(window: int) -> int:
    return int(win32process.GetWindowThreadProcessId(window)[1])
