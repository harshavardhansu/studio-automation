"""Time zones by name."""

from zoneinfo import ZoneInfo

from studio.shared.errors import bad_request


def time_zone(name: str) -> ZoneInfo:
    """The time zone with this IANA name, such as Europe/Berlin. For a name such as "Europe", which is only a folder
    of the time zone database, ZoneInfo fails with an OSError."""
    try:
        return ZoneInfo(name)
    except (LookupError, ValueError, OSError):
        raise bad_request(f"Unknown time zone: {name[:60]}") from None
