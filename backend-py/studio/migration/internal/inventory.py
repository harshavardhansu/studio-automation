"""What a bot consists of and depends on, and how risky its migration is. Read from the bot itself; an
export contains neither schedules nor the settings of the Control Room."""

import re
from collections import Counter
from typing import Any, Literal
from urllib.parse import unquote, urlsplit

from studio.migration.internal.a360 import Action, Bot, actions
from studio.migration.internal.converter import ActionReport, literal_or_expression, plain, title
from studio.shared.models import ApiModel
from studio.shared.words import many

_CODE = ("Python", "PythonAPITask", "DLL", "JavaScript", "VBScript", "Java", "PowerShell")
_GROUPS = ("Step.step", "Comment.Comment")
_URL = re.compile(r"https?://[^\s'\"<>\\]+")


class PackageUse(ApiModel):
    name: str
    version: str
    uses: int


class VariableInfo(ApiModel):
    name: str
    type: str
    input: bool
    output: bool
    description: str


class CredentialUse(ApiModel):
    """A credential of the Control Room by name; an export never contains its value."""

    locker: str
    name: str
    attributes: list[str]


class Inventory(ApiModel):
    lines: int
    actions: int
    disabled: int
    packages: list[PackageUse]
    variables: list[VariableInfo]
    credentials: list[CredentialUse]
    called_bots: list[str]
    triggers: list[str]
    applications: list[str]
    servers: list[str]
    files: list[str]
    databases: list[str]
    code: list[str]
    secrets: list[str]
    try_blocks: int
    unprotected: int
    settings: dict[str, str]


class Risk(ApiModel):
    level: Literal["LOW", "MEDIUM", "HIGH"]
    reasons: list[str]


def take_inventory(bot: Bot) -> Inventory:
    found = [a for top in actions(bot.content) for a in top.every()]
    real = [a for a in found if a.key not in _GROUPS]
    uses = Counter(a.package for a in found)
    declared = {str(p.get("name")): str(p.get("version") or "") for p in bot.content.get("packages") or []
                if isinstance(p, dict)}
    texts = [t for a in found if a.key != "Comment.Comment" for t in _texts(a.node.get("attributes"))]
    variables = [v for v in bot.content.get("variables") or [] if isinstance(v, dict)]
    texts += [t for v in variables for t in _texts(v.get("defaultValue"))]
    credentials: dict[tuple[str, str], set[str]] = {}
    for c in _credentials(bot.content):
        credentials.setdefault((str(c.get("lockerName") or ""), str(c["name"])), set()).add(
            str(c.get("attributeName") or ""))
    settings = bot.content.get("properties") or {}
    return Inventory(
        lines=len(found),
        actions=len(real),
        disabled=sum(a.disabled for a in found),
        packages=[
            PackageUse(name=n, version=declared.get(n, ""), uses=uses[n]) for n in sorted(set(uses) | set(declared))
        ],
        variables=[
            VariableInfo(
                name=str(v.get("name")),
                type=str(v.get("type")),
                input=v.get("input") is True,
                output=v.get("output") is True,
                description=str(v.get("description") or "")[:500],
            )
            for v in variables
        ],
        credentials=[
            CredentialUse(locker=k[0], name=k[1], attributes=sorted(a)) for k, a in sorted(credentials.items())
        ],
        called_bots=sorted({*bot.declared, *(p for a in found if (p := called_bot(a)))}),
        triggers=[_trigger(t) for t in bot.content.get("triggers") or [] if isinstance(t, dict)],
        applications=sorted(_applications(found, variables)),
        servers=sorted(
            {h for t in texts for u in _URL.findall(t) if (h := _host(u))}
            | {h for a in found if (h := literal_or_expression(a.value("emailServerHost")))}
        ),
        files=sorted({p for a in found for p in _files(a)})[:200],
        databases=sorted(
            {
                "/".join(filter(None, (literal_or_expression(a.value(n)) for n in ("server", "instance", "database"))))
                or a.text("databaseProvider")
                for a in found
                if a.key == "Database.connect"
            }
        ),
        code=[
            f"line {a.line}: {title(a)}"
            for a in found
            if a.package in _CODE or a.command in ("executejs", "RunJavaScript", "CallJavaScript", "RunMacro")
        ],
        secrets=bot.secrets,
        try_blocks=sum(a.key == "ErrorHandler.try" for a in found),
        unprotected=_unprotected(actions(bot.content)),
        settings={k: str(settings[k]) for k in ("botCodeVersion", "timeout", "automationPriority") if k in settings},
    )


def called_bot(action: Action) -> str:
    """The path of the bot a line calls; empty if it calls none or the path is computed."""
    file = (action.value("taskbot").get("taskbotFile") or {}).get("string")
    return unquote(re.sub(r"^repository:/*", "", str(file))).replace("\\", "/") if file else ""


def _texts(value: Any) -> list[str]:
    match value:
        case str():
            return [value]
        case list():
            return [t for v in value for t in _texts(v)]
        case dict():
            return [t for k, v in value.items() if k != "uiObject" for t in _texts(v)]
    return []


def _credentials(value: Any) -> list[dict[str, Any]]:
    match value:
        case list():
            return [c for v in value for c in _credentials(v)]
        case dict():
            own = value.get("credential")
            found = [own] if isinstance(own, dict) and own.get("name") else []
            return found + [c for v in value.values() for c in _credentials(v)]
    return []


def _host(url: str) -> str:
    try:
        return urlsplit(re.sub(r"\$[^$]*\$", "x", url)).hostname or ""
    except ValueError:
        return ""


def _files(action: Action) -> list[str]:
    return [str(plain(v)) if v.get("expression") is None else re.sub(r"^file://", "", str(v["expression"]))
            for x in action.node.get("attributes") or [] if (v := x.get("value") or {}).get("type") == "FILE"
            and literal_or_expression(v) and not str(v.get("string")).startswith("repository:")]


def _applications(found: list[Action], variables: list[dict[str, Any]]) -> set[str]:
    windows = {
        str(w.get("name")) for v in variables if (w := (v.get("defaultValue") or {}).get("window") or {}).get("name")
    }
    programs = {literal_or_expression(a.value("filePath")) for a in found if a.key == "Application.runApp"}
    return {re.sub(r"^file://", "", p) for p in windows | programs if p}


def _trigger(trigger: dict[str, Any]) -> str:
    name = str(trigger.get("triggerName") or trigger.get("commandName") or trigger.get("name") or "trigger")
    return f"{trigger.get('packageName') or ''}: {name}".strip(": ")


def _unprotected(top: list[Action]) -> int:
    """Lines whose errors no Try block catches."""
    return sum(sum(1 for each in a.every() if each.key not in _GROUPS) for a in top
               if a.key != "ErrorHandler.try" and not any(e.key == "ErrorHandler.try" for e in a.every()))


def assess_risk(inventory: Inventory, report: list[ActionReport], unknown_bots: list[str]) -> Risk:
    """Rules, not an estimate of effort. Every reason can be looked up in the bot."""
    opened = [r for r in report if r.result == "OPEN"]
    checks = sum(r.result == "CHECK" for r in report)
    unsupported = sorted({r.title for r in opened if r.compatibility == "NOT_SUPPORTED"})
    reasons, high = [], False
    if opened:
        share = len(opened) / max(inventory.actions, 1)
        high = share > 0.2
        reasons.append(f"{len(opened)} of {inventory.actions} actions have to be built by a person")
    if unsupported:
        high = True
        reasons.append("the platform has no counterpart for: " + ", ".join(unsupported[:8]))
    if inventory.code:
        reasons.append(f"runs program code in {many(len(inventory.code), 'line')}")
    if unknown_bots:
        reasons.append(
            "calls bots that are not in this project: " + ", ".join(b.rsplit("/", 1)[-1] for b in unknown_bots[:8])
        )
    if checks:
        reasons.append(f"{many(checks, 'converted action')} to be checked")
    if inventory.secrets:
        reasons.append(f"held secrets as plain text in {many(len(inventory.secrets), 'place')}")
    if inventory.unprotected and inventory.actions and not inventory.try_blocks:
        reasons.append("has no error handling")
    if inventory.triggers:
        reasons.append("is started by a trigger that has to be created here")
    level: Literal["LOW", "MEDIUM", "HIGH"] = (
        "HIGH" if high else "MEDIUM" if opened or unknown_bots or checks > 5 else "LOW"
    )
    return Risk(level=level, reasons=reasons)
