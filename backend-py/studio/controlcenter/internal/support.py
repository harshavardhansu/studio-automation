"""Helpers shared by the Control Center's services."""

from typing import Any


def trim(value: str | None) -> str:
    return (value or "").strip()


def changes(before: Any, **after: Any) -> dict[str, Any]:
    """The before/after map recorded in update audit events, holding only fields that changed."""
    changed = {}
    for name, new in after.items():
        old = getattr(before, name)
        if old != new:
            head, *rest = name.split("_")
            changed[head + "".join(p.capitalize() for p in rest)] = {"from": _plain(old), "to": _plain(new)}
    return {"changes": changed}


def _plain(value: Any) -> Any:
    return value if value is None or isinstance(value, list | str) else str(value)


def status_action(resource: str, before: str, after: str) -> str:
    if before != after:
        return resource + ("_ARCHIVED" if after == "ARCHIVED" else "_RESTORED")
    return f"{resource}_UPDATED"
