"""The compatibility registry: for every feature of Automation Anywhere, whether and how it exists here.

``compatibility.json`` is the single source. A feature is an action (``String.assign``), a condition
(``condition:String.stringVariable``), a loop's source (``iterator:...``) or a trigger; ``Python.*``
stands for the rest of a package. Features nobody has assessed need a manual review.
"""

import json
from pathlib import Path
from typing import Literal

from studio.shared.models import ApiModel

Compatibility = Literal["DIRECTLY_SUPPORTED", "CONVERTIBLE", "REQUIRES_RECONSTRUCTION", "REQUIRES_MANUAL_REVIEW",
                        "NOT_SUPPORTED"]
# From best to worst.
CLASSES: tuple[Compatibility, ...] = ("DIRECTLY_SUPPORTED", "CONVERTIBLE", "REQUIRES_MANUAL_REVIEW",
                                      "REQUIRES_RECONSTRUCTION", "NOT_SUPPORTED")


class Entry(ApiModel):
    """``target``: what is used here instead; empty when nothing is needed or nothing exists."""

    feature: str
    compatibility: Compatibility
    target: str
    reason: str


REGISTRY: dict[str, Entry] = {e["feature"]: Entry(**e) for e in json.loads(
    Path(__file__).with_name("compatibility.json").read_text(encoding="utf-8"))}


def assess(feature: str) -> Entry:
    """The entry of a feature, of its package, or that nobody knows it."""
    prefix = feature.partition(":")[0] + ":" if ":" in feature.partition(".")[0] else ""
    for name in (feature, feature.partition(".")[0] + ".*", prefix + "*" if prefix else feature):
        if name in REGISTRY:
            return REGISTRY[name].model_copy(update={"feature": feature})
    return Entry(feature=feature, compatibility="REQUIRES_MANUAL_REVIEW", target="",
                 reason="This package is not in the registry; it may be your company's own. Somebody who knows it has "
                        "to decide what replaces it.")
