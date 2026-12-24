"""The report about a migration project, as text in Markdown."""

from datetime import UTC, datetime

from studio.migration.internal.projects import BotDetail, FeatureView, ProjectDetail

_CLASS = {"DIRECTLY_SUPPORTED": "directly supported", "CONVERTIBLE": "convertible",
          "REQUIRES_MANUAL_REVIEW": "requires manual review", "REQUIRES_RECONSTRUCTION": "requires reconstruction",
          "NOT_SUPPORTED": "not supported"}


def cell(text: object) -> str:
    """Text from a bot inside a table: it can neither end the cell nor become markup."""
    cleaned = " ".join(str(text).split())
    for character in "\\|<>[]*_`":
        cleaned = cleaned.replace(character, f"\\{character}")
    return cleaned


def table(head: list[str], rows: list[list[object]]) -> list[str]:
    if not rows:
        return ["None.", ""]
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head),
            *("| " + " | ".join(map(cell, r)) + " |" for r in rows), ""]


def write_report(detail: ProjectDetail, features: list[FeatureView], bots: list[BotDetail]) -> str:
    p, included = detail.project, [b for b in detail.bots if b.status != "EXCLUDED"]
    total = {k: sum(getattr(b.lines, k) for b in included) for k in ("converted", "check", "open", "left_out")}
    lines = [
        f"# Migration report: {cell(p.name)}",
        "",
        f"Created on {datetime.now(UTC):%Y-%m-%d %H:%M} UTC. Source: Automation Anywhere Automation 360.",
        "",
        "This report says what was converted and what was not. A converted action is not yet a proven one: only the "
        "tests with agreed results show that a workflow does what the bot did.",
        "",
        "## Overview",
        "",
        *table(
            ["Bots", "Lines", "Converted", "To be checked", "To be built", "Not needed"],
            [
                [
                    len(included),
                    sum(total.values()),
                    total["converted"],
                    total["check"],
                    total["open"],
                    total["left_out"],
                ]
            ],
        ),
        *table(
            ["Bot", "State", "Risk", "Converted", "Check", "To build", "Agreed tests passed", "Accepted version"],
            [
                [
                    b.name,
                    b.status.replace("_", " ").lower(),
                    b.risk.level.lower(),
                    b.lines.converted,
                    b.lines.check,
                    b.lines.open,
                    f"{b.tests.passed} of {b.tests.agreed}",
                    b.accepted_version or "-",
                ]
                for b in detail.bots
            ],
        ),
        "## Compatibility",
        "",
        *table(
            ["Feature", "Class", "Used instead", "Bots", "Uses", "To build", "Reason"],
            [
                [
                    f.feature,
                    _CLASS[f.compatibility],
                    f.target or "-",
                    f.bots,
                    sum(f.lines.model_dump().values()),
                    f.lines.open,
                    f.reason,
                ]
                for f in features
            ],
        ),
        "## What the bots need here",
        "",
        *table(
            ["Kind", "Used by the bots", "Name here", "Exists"],
            [[n.kind.lower(), n.key, n.name, "yes" if n.exists else "no"] for n in detail.needs],
        ),
    ]
    if detail.batches:
        lines += ["## Batches", "", *table(["Batch", "Planned for", "Bots", "Live", "Cutover plan", "Rollback plan"], [
            [b.name, b.planned_for or "-", b.bots, b.live, b.cutover_plan or "-", b.rollback_plan or "-"]
            for b in detail.batches])]
    for source in detail.sources:
        left_out: list[list[object]] = [
            [f["path"], f"{f['type']}: only task bots are converted"] for f in source.other_files
        ]
        left_out += [["", problem] for problem in source.problems]
        if left_out:
            lines += [f"## Not imported from {cell(source.file_name)}", "", *table(["File", "Reason"], left_out)]
    for b in bots:
        i = b.inventory
        lines += [
            f"## Bot: {cell(b.bot.name)}",
            "",
            f"Path: {cell(b.bot.path)}. SHA-256 of the original: `{b.sha256}`.",
            "",
        ]
        if b.bot.risk.reasons:
            lines += [f"Risk: **{b.bot.risk.level.lower()}**. " + "; ".join(map(cell, b.bot.risk.reasons)) + ".", ""]
        facts = {
            "Inputs": ", ".join(b.inputs),
            "Outputs": ", ".join(b.outputs),
            "Called bots": ", ".join(i.called_bots),
            "Triggers": ", ".join(i.triggers),
            "Applications": ", ".join(i.applications),
            "Servers": ", ".join(i.servers),
            "Databases": ", ".join(i.databases),
            "Files": ", ".join(i.files[:20]),
            "Credentials": ", ".join(f"{c.locker}/{c.name}" for c in i.credentials),
            "Code": "; ".join(i.code),
            "Secrets in plain text (removed)": "; ".join(i.secrets),
            "Packages": ", ".join(f"{x.name} {x.version}".strip() for x in i.packages if x.uses),
        }
        lines += table(["", ""], [[k, v] for k, v in facts.items() if v])
        rows: list[list[object]] = [
            [
                r.line,
                r.title,
                {"OPEN": "to be built", "CHECK": "to be checked"}[r.result],
                _CLASS[r.compatibility],
                r.note,
            ]
            for r in b.report
            if r.result in ("OPEN", "CHECK")
        ]
        lines += (
            table(["Line", "Action", "Result", "Class", "Note"], rows) if rows else ["Every action was converted.", ""]
        )
    lines += ["## Limits of this report", "",
              "- An export contains neither schedules, queues, user rights nor credential values.",
              "- The classes and the risk follow fixed rules. They are no estimate of time or cost.",
              "- Line numbers count every action, else, catch and finally from top to bottom.", ""]
    return "\n".join(lines)
