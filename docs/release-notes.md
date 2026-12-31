# Release notes

## 0.1.0 (not released yet)

The first version. Everything in the nine phases of the [specification](product/master-specification.md), with the limits named in the [Phase 9 report](reports/phase-9-report.md).

**For existing test installations:**

- The database changes to version 15 at the first start.
- In the production images, a job of its own changes the database (`studio.migrate`). The servers no longer need the owner's password; without it they only check the version.
- New: `STUDIO_MAX_OPEN_EXECUTIONS`, `STUDIO_EXTENSIONS_DIR`, `STUDIO_OIDC_DISCOVERY_URI`, and `..._FILE` for secrets.
- **Update the workers together with the platform.** The template "Report from a database by mail" needs a worker that knows the setting *Columns* of "Write a table".
- Start the server with `--timeout-keep-alive 75`. Otherwise a worker may now and then use a connection that is just being closed.
- **New workers also run on Linux**, for everything except Windows programs.
- After 5 failures in a row a connection rests, and its tasks wait instead of failing ([ADR-0020](adr/0020-resilience.md)).
- A tenant can have at most 10,000 open executions.
- Lists of executions count up to 10,000 entries. Use the filters to find older ones.
- A production installation uses Vault 2.2.3 and Keycloak 26.8.4.
- Update a production installation with `deploy/update.sh`, which starts the new servers beside the old ones.

**Corrected after the tests of 2026-12-29:**

- The Studio works without a mouse: Enter adds an activity or opens its properties, and the properties say where each output leads ("Goes on to"). Pages are readable for people with weak eyes and for screen readers, and fit on a phone.
- In the windows "Run", "Add item" and "Add trigger" the first click could miss the button.
- A time zone such as "Europe", a workflow with an activity that has no id, and an identity provider that answers with an error page led to an internal error. Now the message says what is wrong.
- An item of an archived queue can no longer be put back; it would have waited for ever.
- A damaged Excel file is refused with a clear message. Before, writing to one could count as an unclear outcome. A damaged page of a PDF is named.
- The description of the API names the tenant in the addresses, and describes refusals as they are: `application/problem+json` with status 400, 403, 404 or 409, not 422.

**Corrected after using every page by hand, and after the test of the whole product, on 2026-12-29** ([report](reports/test-report-2026-12-29.md)):

- **Suspending a tenant stops it.** Before, only its members lost access; schedules, queues and workers went on. Now nothing new starts, and what runs is finished.
- **A moment without connection costs nothing.** If the page could not renew its sign-in, "Sign-in failed" took its place, and unsaved work in the Studio was gone.
- **What is archived holds nothing active.** A workspace or project with active automations could be archived, and their schedules went on unseen.
- Schedules and queues whose inputs the workflow refuses are not saved any more. They would have failed every time.
- Somebody with two devices was recorded as signing in with nearly every request.
- "Waiting for your decision" counts as read for everybody as soon as somebody has decided. The message leads to the decision.
- **Inputs have fields** instead of JSON, in "Run", "Add item", schedules and the configuration. Missing and wrong ones are marked.
- **Schedules in words** ("Monday to Friday at 09:00") instead of cron, and they can be changed. Cron remains possible.
- **Undo and redo** in the Studio. Changes that are not saved stay in the browser's tab, also after a reload or a new sign-in, for example when the computer slept over lunch. If somebody saved the draft meanwhile, the Studio asks which one goes on.
- The page of an execution could go on showing a step as waiting although all was done.
- The Studio showed the default value of another argument after one was removed.
- New: "Run with other inputs", "Process" for a document that was only added, and explanations where a robot waits in vain ("the list has no entry 'Atlantis'").
- Windows start in their first field, choose what has only one choice, suggest technical names, and no message covers their buttons.

**Going back to an earlier version** is possible as long as nothing uses packages.
