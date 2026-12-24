"""Whether what was read from a document can be relied on. Pure functions, used for what the machine read
and again for what a person corrected."""

import math
import re
from collections.abc import Mapping
from datetime import date
from typing import Any

from studio.documents.internal.kinds import RULE_SCOPE
from studio.shared.models import ApiModel
from studio.workflow import ExpressionError, compile_expression, evaluate_expression

AI_FOUND, AI_CONFIRMED, SCAN = 0.75, 0.9, 0.9


class Problem(ApiModel):
    """``code``: MISSING, DOUBTFUL, RULE, DIFFERENT, or NOTE for something that happened on the way."""

    code: str
    field: str | None
    message: str


def same(a: Any, b: Any) -> bool:
    if isinstance(a, int | float) and isinstance(b, int | float):
        return math.isclose(a, b, abs_tol=0.005)
    return _plain(a) == _plain(b)


def _plain(value: Any) -> str:
    return re.sub(r"\s+", "", str(value)).casefold()


def _place(words: list[list[Any]], written: str) -> tuple[int, list[float]] | None:
    """The page and box of words that together read like the text."""
    wanted = _plain(written)
    for start in range(len(words)):
        joined, boxes = "", []
        for page, text, *box in words[start:start + 30]:
            joined += _plain(text)
            boxes.append(box)
            if page != words[start][0] or not wanted.startswith(joined.strip(":;,")):
                break
            if joined.strip(":;,") == wanted:
                return page, [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes),
                              max(b[3] for b in boxes)]
    return None


def merge(definition: dict[str, Any], read: dict[str, Any], ai: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """The fields with what the language model added. Two independent ways to the same value make it more
    reliable; a contradiction makes it doubtful."""
    fields = {name: dict(found) for name, found in read["fields"].items()}
    scanned = any(p["scanned"] for p in read["pages"])
    for name, value in (ai or {}).get("values", {}).items():
        if value is None or name not in fields:
            continue
        written = str((ai or {}).get("written", {}).get(name, value))
        mine = fields[name]
        if mine["value"] is None:
            page, box = _place(read.get("words") or [], written) or (None, None)
            mine |= {"value": value, "written": written, "found": "AI", "page": page, "box": box,
                     "confidence": round(AI_FOUND * (SCAN if scanned else 1), 2),
                     "reasons": [f"Found by the language model {(ai or {}).get('model')}, not by a rule."]}
        elif same(mine["value"], value):
            mine["confidence"] = max(mine["confidence"], AI_CONFIRMED)
            mine["reasons"] = [*mine["reasons"], "A language model found the same value."]
        else:
            mine["confidence"] = min(mine["confidence"], AI_FOUND)
            mine["reasons"] = [*mine["reasons"], f"A language model found '{written[:60]}' instead."]
    return fields


def problems(definition: dict[str, Any], fields: Mapping[str, dict[str, Any]], tables: Mapping[str, dict[str, Any]],
             reference: Mapping[str, Any]) -> list[Problem]:
    accept_at = definition.get("acceptAt", 0.8)
    found = []
    labels = {f["name"]: f["label"] for f in [*definition["fields"], *definition["tables"]]}
    for spec in definition["fields"]:
        name, entry = spec["name"], fields.get(spec["name"], {})
        if entry.get("value") is None:
            if spec["required"]:
                found.append(Problem(code="MISSING", field=name, message=f"{spec['label']} was not found."))
        elif entry["confidence"] < accept_at:
            found.append(Problem(code="DOUBTFUL", field=name, message=f"{spec['label']} is uncertain "
                                 f"({entry['confidence']:.2f}). {' '.join(entry['reasons'])}".strip()))
    for spec in definition["tables"]:
        entry = tables.get(spec["name"], {})
        if not entry.get("rows"):
            if spec["required"]:
                found.append(Problem(code="MISSING", field=spec["name"], message=f"{spec['label']} has no rows."))
        elif entry["confidence"] < accept_at:
            found.append(Problem(code="DOUBTFUL", field=spec["name"], message=f"{spec['label']} is uncertain "
                                 f"({entry['confidence']:.2f}). {' '.join(entry['reasons'][:5])}"))
    given = {"fields": {n: f.get("value") for n, f in fields.items()},
             "tables": {n: t.get("rows") or [] for n, t in tables.items()}, "reference": dict(reference)}
    for rule in definition["rules"]:
        try:
            holds = evaluate_expression(compile_expression(rule["check"], RULE_SCOPE), given)
        except ExpressionError as e:
            found.append(Problem(code="RULE", field=None,
                                 message=f"{rule['message']} (This could not be checked: {e})"))
            continue
        if holds is not True:
            found.append(Problem(code="RULE", field=None, message=rule["message"]))
    for name, expected in reference.items():
        if name in given["fields"] and expected is not None and not same(given["fields"][name], expected):
            value = given["fields"][name]
            found.append(Problem(code="DIFFERENT", field=name, message=f"{labels[name]} is "
                                 f"{'missing' if value is None else value} but {expected} was expected."))
    return found


def typed(kind: str, value: Any, label: str) -> Any:
    """A value a person entered. ValueError when it does not have the field's type."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if kind == "NUMBER":
        if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
            raise ValueError(f"{label} must be a number")
        return value
    if not isinstance(value, str) or len(value) > 2000:
        raise ValueError(f"{label} must be text of at most 2000 characters")
    if kind == "DATE":
        try:
            return date.fromisoformat(value.strip()).isoformat()
        except ValueError:
            raise ValueError(f"{label} must be a date such as 2026-12-31") from None
    return value.strip()


def corrected(definition: dict[str, Any], before: dict[str, Any], fields: Mapping[str, Any],
              tables: Mapping[str, list[dict[str, Any]]]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """The reading as a person left it, and what they changed. Values they left alone keep their origin,
    but count as confirmed."""
    data: dict[str, Any] = {**before, "fields": {}, "tables": {}}
    changes = []
    for spec in definition["fields"]:
        name = spec["name"]
        old = before["fields"].get(name) or {"value": None, "written": "", "page": None, "box": None, "found": ""}
        value = typed(spec["type"], fields.get(name), spec["label"])
        if (value is None) != (old["value"] is None) or (value is not None and value != old["value"]):
            changes.append({"field": name, "from": old["value"], "to": value})
            data["fields"][name] = {**old, "value": value, "written": "", "found": "PERSON", "confidence": 1,
                                    "reasons": ["Entered by a person."]}
        else:
            data["fields"][name] = {**old, "confidence": 1 if value is not None else 0,
                                    "reasons": ["Confirmed by a person."]}
    for spec in definition["tables"]:
        name = spec["name"]
        old = before["tables"].get(name) or {"rows": [], "page": None}
        rows = [{c["name"]: typed(c["type"], row.get(c["name"]), f"{spec['label']}, row {i}, {c['heading']}")
                 for c in spec["columns"]} for i, row in enumerate(tables.get(name, []), 1)]
        if rows != old["rows"]:
            changes.append({"field": name, "from": old["rows"], "to": rows})
        data["tables"][name] = {**old, "rows": rows, "confidence": 1, "reasons": ["Confirmed by a person."]}
    return data, changes
