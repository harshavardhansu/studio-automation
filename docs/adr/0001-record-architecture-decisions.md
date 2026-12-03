# ADR-0001: Record architecture decisions

- **Status:** Accepted
- **Date:** 2026-12-04

## Context

STUDIO AUTOMATION is built in nine sequential phases. Decisions made early (stack, module boundaries, data model) constrain every later phase, and the people who make them will not always be the people who live with them.

## Decision

Every significant architectural decision is recorded as a numbered Markdown file in `docs/adr/`, using this structure: Status, Date, Context, Decision, Consequences. A decision that is replaced is marked `Superseded by ADR-NNNN`, never deleted.

Decisions marked **Provisional** are working assumptions that must be confirmed (with a spike or benchmark) in the phase named in the ADR before code depends on them.

## Consequences

- Reviewers can see why the system looks the way it does.
- Changing an approved technology requires a new ADR, which prevents silent stack drift.
