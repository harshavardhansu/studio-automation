"""STUDIO AUTOMATION platform backend (ADR-0009)."""

import zoneinfo

# Time zones come from the package tzdata on every operating system. Linux distributions leave out names that
# browsers still send, such as Asia/Calcutta.
zoneinfo.reset_tzpath(to=())

__version__ = "0.1.0"
