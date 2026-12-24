# ADR-0019: Templates, signed packages and connectors from others

- **Status:** Accepted
- **Date:** 2026-12-24
- **Builds on:** [ADR-0005](0005-workflow-definition-and-expressions.md) (workflows), [ADR-0011](0011-connector-framework.md) (connectors)

## Context

Phase 9 asks for a marketplace: templates, a catalogue of connectors, extensions, versions, compatibility, signatures, and control over installations. Workflows can do a lot in other systems, and a connector is a program. So the question "from whom is this?" matters more than a nice shop window.

## Decision

### 1. One file format for both

A package is a zip file (`*.studiopkg`) with a description, the files, and a signature:

- The description lists every file with its SHA-256. The signature (Ed25519) covers the description, and thereby everything.
- Kind `WORKFLOWS`: workflows as data. Kind `CONNECTOR`: a manifest and Python code for workers.
- A package names what it needs: version of the platform, format of workflows, connectors with their version.
- A version never changes. Two files with the same id and version cannot both exist.

### 2. Trust belongs to a key, not to a name

Anybody can write a name into a file. So the platform shows the fingerprint of the key, and somebody has to trust it once. An id belongs to the key that first used it: another trusted publisher cannot take over a package with a newer version.

The signature is checked again every time a package is used, not only when it is uploaded.

### 3. Workflows are installed by a tenant

- An administrator (`package:manage`) installs a package into a project and says how the connections, credentials and settings are called here.
- Before that, the page shows what the workflows can do in other systems, and what they need.
- The workflows become ordinary automations. Nothing runs by itself: whatever is incomplete stays a draft, and triggers are never part of a package.
- An update goes into the drafts. If somebody has changed a workflow since, the platform asks whether to keep or replace it.

### 4. Connectors are installed by whoever runs the machines

A connector's code runs with all rights of the worker's user. A tenant administrator must not be able to put code on other people's machines through a web page. So:

- the operator of the platform puts the package into a folder on the server, which reads only the manifest, never the code,
- the owner of each worker installs the same package there and trusts the key,
- a worker checks the signature at every start, unpacks the files anew, and compares the code with the manifest.

An extension cannot replace a connector of the platform.

### 5. Creating packages

`package:publish` lets a member turn an automation and the workflows it runs into a package. It is signed with a key of the tenant, whose private part is only in the secret store. Connections, credentials, values and roles stay out. A package with something that looks like a password is refused.

## Alternatives

- **A central public marketplace:** needs an operator who checks packages, and a contract. The format allows it later.
- **Python packages (wheels) for connectors:** would bring their dependencies along, and with them code that nobody signed. An extension can use what the worker has.
- **Running connector code in a sandbox:** Python offers none that holds. A container per connector would exclude desktops and local folders.

## Consequences

- Trusting a key for a connector means trusting its owner with the worker's machine. The programs say so.
- An extension that needs another library has to wait until the worker brings it.
- If a publisher loses the key, the packages have to be deleted and uploaded with a new one.
