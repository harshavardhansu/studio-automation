"""Schedules compared with the results recorded from Spring, whose expressions tenants already use."""

import json
from datetime import datetime
from pathlib import Path

import pytest

from studio.orchestration.internal.cron import Cron, zone_of
from studio.shared.models import iso_instant

DATA = Path(__file__).parent / "data"
CASES = json.loads((DATA / "cron_cases.json").read_text(encoding="utf-8"))
RECORDED = json.loads((DATA / "cron_java_results.json").read_text(encoding="utf-8"))


# Spring's faults, which are not copied: it returns the same time over and over (L-30, L-31, and hourly
# schedules where the clock goes back by 30 minutes), skips some 31W days and minutes after a change
# of 30 minutes, and accepts a sixth weekday of the month, which never comes.
HALF_HOUR_CHANGE = {"0 * * * *", "@hourly", "*/70 * * * *", "30 1 * * *", "5/20 * * * *"}
REFUSED_NOW = {"0 0 L-31 * *", "0 0 * * 5#6", "+5 * * * *"}
CORRECTED = {"0 0 L-30 * *": ["2027-01-01T00:00:00Z", "2027-03-01T00:00:00Z", "2027-05-01T00:00:00Z"],
             "0 0 31W * *": ["2026-12-31T00:00:00Z", "2027-01-29T00:00:00Z", "2027-03-31T00:00:00Z"]}


def fires(text: str, start: str, zone: str, count: int) -> list[str]:
    at: datetime | None = datetime.fromisoformat(start)
    times = []
    while len(times) < count and (at := Cron(text).next(at, zone_of(zone)) if at else None):
        times.append(iso_instant(at))
    return times


@pytest.mark.parametrize("text", CASES["expressions"])
def test_same_fire_times_as_java(text: str) -> None:
    recorded = RECORDED[text]
    if text in CORRECTED:
        assert fires(text, CASES["starts"][0], "UTC", 3) == CORRECTED[text]
        return
    if recorded is None or text in REFUSED_NOW:
        with pytest.raises(ValueError):
            Cron(text)
        return
    for zone, runs in recorded.items():
        if zone == "Australia/Lord_Howe" and text in HALF_HOUR_CHANGE:
            continue
        for start, expected in zip(CASES["starts"], runs, strict=True):
            assert fires(text, start, zone, 5) == expected, f"{text} in {zone} after {start}"


def test_clock_changes_of_half_an_hour() -> None:
    assert fires("0 * * * *", "2026-04-04T13:20:00Z", "Australia/Lord_Howe", 3) == [
        "2026-04-04T14:00:00Z", "2026-04-04T15:30:00Z", "2026-04-04T16:30:00Z"]


def test_time_zones() -> None:
    noon = datetime.fromisoformat("2026-06-01T12:00:00Z")
    offsets = {name: str(noon.astimezone(zone_of(name)).utcoffset())
               for name in ("UTC", "Z", "+05:30", "GMT+2", "Asia/Kolkata", "Europe/Berlin")}
    assert offsets == {"UTC": "0:00:00", "Z": "0:00:00", "+05:30": "5:30:00", "GMT+2": "2:00:00",
                       "Asia/Kolkata": "5:30:00", "Europe/Berlin": "2:00:00"}
    for name in ("asia/kolkata", "Mars/Base", "", "+19", "../UTC"):
        with pytest.raises(ValueError, match="Unknown time zone"):
            zone_of(name)


@pytest.mark.parametrize("name", ["Asia/Calcutta", "Asia/Saigon", "Europe/Kiev", "US/Eastern"])
def test_old_names_that_browsers_still_send_are_known_on_every_system(name: str) -> None:
    assert zone_of(name)
