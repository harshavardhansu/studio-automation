"""What the converter builds: activities in order, with nested bodies. ``emit`` turns them into the nodes,
connections and positions of a workflow definition."""

import re
from dataclasses import dataclass, field
from typing import Any

from studio.workflow.validator import RESERVED

TERMINAL = frozenset(["throw", "end", "exitLoop", "nextItem"])
_BODIES = {"if": ("true", "false"), "forEach": ("body",), "while": ("body",), "tryCatch": ("try", "catch")}
_AFTER = {"forEach": "done", "while": "done", "tryCatch": "next"}


@dataclass(eq=False)
class Item:
    """An activity. ``line`` is the line of the bot it comes from."""

    line: int
    type: str
    label: str
    config: dict[str, Any]
    bodies: dict[str, list["Item"]] = field(default_factory=dict)
    title: str = ""  # of the step it belongs to
    id: str = ""


def goes_on(items: list[Item]) -> bool:
    """Whether anything can follow these activities."""
    if not items:
        return True
    last = items[-1]
    if last.type == "if":
        return any(goes_on(last.bodies.get(port, [])) for port in _BODIES["if"])
    return last.type not in TERMINAL


class Names:
    """Different names that the platform accepts, close to those of the bot."""

    def __init__(self, *used: str) -> None:
        self._used = set(used)

    def new(self, wanted: str) -> str:
        name = re.sub(r"[^A-Za-z0-9_]", "_", wanted.strip())[:56] or "value"
        name = f"_{name}" if name[0].isdigit() else name
        candidate, number = name, 2
        while candidate in self._used or candidate in RESERVED:
            candidate, number = f"{name}_{number}", number + 1
        self._used.add(candidate)
        return candidate


def emit(items: list[Item], end: dict[str, str]) -> dict[str, Any]:
    """``end``: the outputs of the workflow."""
    nodes: list[dict[str, Any]] = [{"id": "start", "type": "start", "label": "Start", "config": {}}]
    connections: list[dict[str, str]] = []
    layout: dict[str, dict[str, int]] = {"start": {"x": 80, "y": 120}}
    used: dict[str, int] = {}

    def connect(sources: list[tuple[str, str]], target: str) -> None:
        connections.extend({"source": s, "sourcePort": port, "target": target} for s, port in sources)

    def path(body: list[Item], x: int, y: int, sources: list[tuple[str, str]]
             ) -> tuple[list[tuple[str, str]], int, int]:
        """Places activities one after the other. Returns the open ends, and how far right and down they reach."""
        bottom = y
        for item in body:
            base = f"line{item.line}"
            used[base] = used.get(base, 0) + 1
            item.id = base if used[base] == 1 else f"{base}-{used[base]}"
            nodes.append({"id": item.id, "type": item.type, "label": item.label[:100], "config": item.config})
            layout[item.id] = {"x": x, "y": y}
            connect(sources, item.id)
            x, below, ends = x + 280, y, []
            for port in _BODIES.get(item.type, ()):
                inner = item.bodies.get(port, [])
                if not inner:
                    ends.append((item.id, port))
                    continue
                open_ends, right, below = path(inner, layout[item.id]["x"] + 280, below + 160, [(item.id, port)])
                x = max(x, right)
                ends += open_ends
            sources = ends if item.type == "if" else [] if item.type in TERMINAL else [
                (item.id, _AFTER.get(item.type, "next"))]
            bottom = max(bottom, below)
        return sources, x, bottom

    open_ends, right, _ = path(items, 360, 120, [("start", "next")])
    if open_ends:
        nodes.append({"id": "end", "type": "end", "label": "End", "config": {"outputs": end}})
        layout["end"] = {"x": right, "y": 120}
        connect(open_ends, "end")
    return {"nodes": nodes, "connections": connections, "layout": layout}
