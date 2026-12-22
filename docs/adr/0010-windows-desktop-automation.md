# ADR-0010: Windows desktop automation

- **Status:** Accepted
- **Date:** 2026-12-22
- **Builds on:** [ADR-0007](0007-workers-and-browser-runtime.md) (workers, worker tasks, evidence), [ADR-0009](0009-migration-to-python.md) (Python worker)
- **Replaces:** the PowerShell/.NET bridge that ADR-0007 planned for desktop automation

## Context

Phase 4 section B asks for desktop interaction, application launching, keyboard and mouse, windows, element detection, state validation, screenshots and session handling, "securely attended and unattended". It also says not to claim unattended desktop automation without testing the actual Windows session requirements.

A desktop task runs on somebody's computer, in their session, next to their own programs. That makes three things more important than convenience: what may be started, what may be touched, and when.

## Decision

### 1. Library: pywinauto with Windows UI Automation

pywinauto (BSD licence) is a thin layer over Microsoft's UI Automation, the interface that screen readers use. It finds elements by id, name and type instead of by picture or position. Picture matching was not chosen: it breaks with every change of theme, scaling or resolution.

### 2. The worker's owner decides what may be started

- `studio-worker allow-app <name> <path> [arguments]` on the worker machine stores the permission in `applications.json`.
- A workflow only gives the **name**. It cannot pass a path or arguments, so designing workflows does not give anyone the right to run programs of their choice.
- The worker reports each allowed application as the capability `desktop:<name>`. Tasks go only to workers that allow it.

### 3. Only the application's own windows are touched

- The application is started inside a Windows job object, which also holds every program it starts. Only windows of processes in that job belong to the task. Programs the user opens meanwhile are not touched, even with the same title. If the worker dies, Windows ends the application.
- Before every input the window must be in front, and before every click the point must belong to the application. Otherwise the step fails and **nothing is sent**.
- If Windows refuses to bring the window to the front, for example while a notification holds the focus, the worker clicks its title bar, provided nothing lies on top of it.
- Screenshots show the application's window only.
- At the end the application is closed, and ended by force if it does not close by itself. The user's own windows are never closed.

### 4. Attended sessions only

- Desktop capabilities are reported only while the session is signed in and unlocked. On a locked screen the tasks **wait in the queue** instead of failing.
- One desktop task runs at a time, because a session has one keyboard and one mouse.
- **Unattended desktop automation is not offered.** It would need a machine that signs in by itself and stays unlocked, and that setup has not been tested. Browser (headless) and API tasks do not need a session.

### 5. The activity

`desktopActions` has an application, the title of its first window, up to 100 steps and an optional result variable `{extracted, window}`. Steps: `click`, `fill`, `select`, `check`, `press` (for example `Control+S`), `waitFor`, `expectText`, `extractText`, `screenshot` and `window` (continue in another window of the application). Selectors look like `id=txtName` or `name=Save; type=Button`.

Failures are `DesktopActionFailed`, `ExpectationFailed` and `ApplicationNotAllowed`; a worker that disappears during a task makes it `UNKNOWN`, as for browser tasks.

## Consequences

- **The person at the computer is interrupted** while a desktop task runs: the application comes to the front and the mouse moves.
- **Not supported:** programs that hand over to a process outside the job, for example Store apps started by a Windows service; programs running as administrator (Windows blocks input from normal programs), Store apps whose window belongs to a Windows system process (for example Calculator), programs that open their window in an already running copy, and applications that draw their own controls without supporting UI Automation.
- **Credentials cannot be typed into desktop applications yet.** Their protection is a list of allowed hosts, which does not fit a desktop program.
- The desktop tests need an unlocked Windows session. GitHub's Windows runners have one, so CI runs them there.
