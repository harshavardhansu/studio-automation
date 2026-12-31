# Developer guide

Two kinds of developers: those who **build workflows** in the Studio, and those who **change the platform**.

# Building workflows

## The first one

1. **Automations > Register automation**, then **Open in Studio**.
2. Drag activities from the left, connect them, set them up on the right. **Undo** (Ctrl+Z) takes a step back, **Redo** (Ctrl+Y) does it again. What is not saved stays in the tab, also after a new sign-in. It is gone when you close the tab.
3. **Variables** hold values while it runs. **Arguments** are inputs and results.
4. **Debug** runs it here, without workers and without changing anything outside.
5. **Publish.** A version never changes afterwards.

Templates to start from: **Marketplace**.

## Expressions

Values are expressions in [CEL](https://github.com/google/cel-spec): `invoice.total > 1000.0`, `'Order ' + string(id)`, `rows.filter(r, r.open)`. The editor completes and checks them. **A text needs quotation marks:** `'Hello'`. Without them, `Hello` is the name of a value.

| Often needed | |
|---|---|
| Text of anything | `text(x)` |
| Date | `formatTime(timestamp(run.startedAt), 'yyyy-MM-dd', 'Europe/Berlin')` |
| Setting per environment | a parameter, then `params.name` |
| May be missing | `has(order.note) ? order.note : ''` |

## Schedules

**Add trigger** on the page of the automation: choose how often, on which days and at what time. The window shows the next three times. Days on which nothing should happen, such as holidays, are named there too. For anything else there is *Cron expression*. The pencil changes a schedule later.

The inputs are checked when you save, so that a schedule does not fail every night.

## Rules for good workflows

1. **Decide what may run twice.** A payment may not. Then set no retries for it, and check first whether it was done.
2. Use **references** in queues, so that the same order cannot come in twice.
3. Catch only errors you can handle. Everything else should fail visibly.
4. Credentials by name, addresses as settings. Nothing secret in a text.
5. Small workflows that call each other are easier to test than one large one.
6. In browser steps, select by role, label or test id, not by position. Check the result at the end.

## Before you ask for a release

Run it in *Test* with: a normal case, an empty one, a wrong input, and the other system switched off.

# Changing the platform

Start: [local development](../local-development.md), [conventions](../engineering/conventions.md), [architecture](../architecture/overview.md).

| Task | Where |
|---|---|
| New connector in the platform | [connectors](../engineering/connectors.md) |
| Connector outside the platform | [extensions](../engineering/extensions.md) |
| New activity | `backend-py/studio/workflow/activities.json` (description), `interpreter.py`, `validator.py`; the Studio reads the description |
| New endpoint | the module's `web.py`; then `tests/data/permissions.json` |
| Change to the database | a new file `V<n>__name.sql`. Never change one that was applied. It must let the version before go on |
| New dependency | `pyproject.toml`, then the lock file ([testing](../engineering/testing.md#dependencies)) |

**Before every push:** the checks in [testing](../engineering/testing.md). GitHub runs them again.

## API

`/api/docs` on a development server shows every endpoint. The same description lies in [openapi.json](../api/openapi.json). Errors follow RFC 9457 (Problem Details). How to sign in as a program: a token of the identity provider for the audience `studio-api`.
