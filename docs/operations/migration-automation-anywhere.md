# Moving bots from Automation Anywhere

For administrators and developers. Design: [ADR-0016](../adr/0016-automation-anywhere-migration.md).

## 1. Export

In the Control Room of Automation 360, select the bots, including those they call, and export them. Leave the packages out if possible; the file may have 100 MB.

Write down what an export does not contain: schedules, triggers of the Control Room, queues, global values and who may run what.

## 2. Import and look

**Migration** page: create a project and import the zip file. The project shows for each bot a risk with its reasons, and for each action whether it exists here.

If a bot held passwords or keys as plain text, they are listed. **Change them,** because everybody who can open the bot can read them.

Bots nobody needs any more: *Do not migrate*, with the reason.

## 3. Connections and credentials

The tab *Connections and credentials* lists what the bots used. Create each of them here, or enter the name of an existing one:

- **Files and Excel:** on the worker's machine, its owner allows the folder first:

  ```powershell
  studio-worker allow-folder invoices "D:\Invoices"
  ```

  The connection then names the folder `invoices`. Full paths from the bots keep working as long as they lie in this folder.
- **Credentials:** an export never contains their values. Enter them on the Credentials page.

## 4. Convert

Start with the bots that others call, and publish them. Then convert the others.

Open each workflow in the Studio, replace every *open point*, look at the lines marked *check*, and publish.

## 5. Compare

1. *Suggest inputs* proposes tests. Run the **original** bot with these inputs and enter what it does. Or fill the template for recorded runs from the bot's history and import it.
2. Somebody responsible agrees to the results.
3. Run the tests in an environment that is not for production.

## 6. Change over

1. Accept the version. Only now can it run in production.
2. Stop the original and its schedules in the Control Room.
3. Create the triggers here.
4. *Take over*.

If something goes wrong: *Roll back*, then start the original again. Plan both ways per batch, with names and times.
