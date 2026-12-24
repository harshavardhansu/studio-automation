"""Builds bots the way Automation Anywhere writes them. The shapes are those of bots the vendor publishes."""

import io
import json
import zipfile
from typing import Any

Json = dict[str, Any]


def s(text: str) -> Json:
    """Text; with variables between dollar signs it is computed."""
    return {"type": "STRING", "expression" if "$" in text else "string": text}


def n(value: Any) -> Json:
    return {"type": "NUMBER", "expression" if "$" in str(value) else "number": str(value)}


def b(value: bool) -> Json:
    return {"type": "BOOLEAN", "boolean": value}


def v(name: str) -> Json:
    return {"type": "VARIABLE", "variableName": name}


def file(path: str) -> Json:
    return {"type": "FILE", "expression" if "$" in path else "string": f"file://{path}"}


def credential(locker: str, name: str, attribute: str) -> Json:
    return {"type": "CREDENTIAL", "credential": {"name": name, "lockerName": locker, "attributeName": attribute}}


def session(name: str = "Default") -> Json:
    return {"type": "SESSION", "sessionName": s(name)}


def act(name: str, /, to: str | Json | None = None, inside: list[Json] | None = None,
        branches: list[Json] | None = None, disabled: bool = False, returns: Json | None = None,
        **attributes: Any) -> Json:
    """An action such as ``String.assign``. ``to``: the variable for its result."""
    package, _, command = name.partition(".")
    return {"uid": "u", "packageName": package, "commandName": command, "disabled": disabled,
            "attributes": [x if isinstance(x, dict) and "name" in x else {"name": k, "value": x}
                           for k, x in attributes.items()],
            **({"returnTo": v(to) if isinstance(to, str) else to} if to else {}),
            **({"returns": returns} if returns else {}),
            **({"children": inside} if inside is not None else {}), **({"branches": branches} if branches else {})}


def when(kind: str, variable: Json, operator: str, value: Json, **more: Any) -> Json:
    """The condition of an If or loop, for example ``String.stringVariable``."""
    package, _, name = kind.partition(".")
    return {"name": "condition", "value": {"type": "CONDITIONAL", "packageName": package, "conditionalName": name},
            "attributes": [{"name": "variable", "value": variable}, {"name": "operator", "value": s(operator)},
                           {"name": "value", "value": value}, *({"name": k, "value": x} for k, x in more.items())]}


def loop(kind: str, inside: list[Json], to: str | None = None, **attributes: Any) -> Json:
    package, _, name = kind.partition(".")
    iterator = {"name": "iterator", "value": {"type": "ITERATOR", "packageName": package, "iteratorName": name},
                "attributes": [{"name": k, "value": x} for k, x in attributes.items()],
                **({"returnTo": v(to)} if to else {})}
    return act("Loop.loop.commands.start", inside=inside, loopType=s("ITERATOR"), iterator=iterator)


def attempt(inside: list[Json], caught: list[Json], message: str | None = None, finally_: list[Json] | None = None,
            **catch: Any) -> Json:
    returns = {"errorMessage": v(message)} if message else None
    kind = {"type": "EXCEPTION", "exceptionName": "BotException", "packageName": "ErrorHandler"}
    return act("ErrorHandler.try", inside=inside, branches=[
        act("ErrorHandler.catch", inside=caught, returns=returns, exceptionType=kind, **catch),
        *([act("ErrorHandler.finally", inside=finally_)] if finally_ else [])])


def web(selector: str, kind: str = "TEXTBOX", window: str = "Browser1") -> Json:
    """An element recorded in a browser."""
    return {"type": "UIOBJECT", "uiObjectWindow": {"type": "WINDOW", "expression": f"${window}$"}, "uiObject": {
        "blob": "A" * 50, "controlType": kind, "technologyType": "HTML", "browserType": "CHROME",
        "criteria": {"CSS Selector": {"enabled": True, "value": s(selector)},
                     "HTML ID": {"enabled": False, "value": s("other")}}}}


def var(
    name: str, type_: str = "STRING", default: Json | None = None, input: bool = False, output: bool = False
) -> Json:
    return {"name": name, "description": "", "type": type_, "readOnly": False, "input": input, "output": output,
            **({"defaultValue": default} if default else {})}


def bot(nodes: list[Json], *variables: Json, triggers: list[Json] | None = None) -> Json:
    packages = sorted({p["packageName"] for p in nodes})
    return {"triggers": triggers or [], "nodes": nodes, "variables": list(variables), "breakpoints": [],
            "packages": [{"name": p, "version": "1.0.0", "settingsAttributes": []} for p in packages],
            "properties": {"botCodeVersion": "7", "timeout": "0s", "automationPriority": "PRIORITY_MEDIUM"}}


def export(bots: dict[str, Json], others: dict[str, tuple[str, bytes]] | None = None,
           dependencies: dict[str, list[str]] | None = None, missing: tuple[str, ...] = ()) -> bytes:
    """A zip as the Control Room exports it. The manifest writes paths with backslashes."""
    def entry(path: str, kind: str) -> Json:
        return {"path": path.replace("/", "\\"), "newPath": None, "contentType": kind, "metadataForFile": None,
                "manualDependencies": [], "scannedDependencies": [
                    d.replace("/", "\\") for d in (dependencies or {}).get(path, [])], "excluded": False}

    target = io.BytesIO()
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, content in bots.items():
            archive.writestr(path, json.dumps(content))
            archive.writestr(f"{path}Metadata/picture.png", b"\x89PNG")
        for path, (_, data) in (others or {}).items():
            archive.writestr(path, data)
        archive.writestr("bot-command-string-1.0.0.jar", b"PK\x03\x04")
        archive.writestr("manifest.json", json.dumps({
            "files": [*(entry(p, "application/vnd.aa.taskbot") for p in (*bots, *missing)),
                      *(entry(p, kind) for p, (kind, _) in (others or {}).items())],
            "packages": [{"name": "String", "version": "1.0.0", "path": "bot-command-string-1.0.0.jar"}]}))
    return target.getvalue()
