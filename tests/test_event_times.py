"""One event, three places where a person reads its time: the card, Apple Calendar and Google Calendar."""
import hashlib
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

import pytest

from app.calendar_web import _event_ics, _google_calendar_url
from app.event_display import format_event_when
from app.sources import GenericJsonLdSource
from tests.sites import jsonld, open_only

PAGE = "https://example.org/events"
STUDIO = {"name": "Studio", "address": {"addressLocality": "København"}}


async def read(monkeypatch, *events):
    open_only(monkeypatch, {PAGE: jsonld(*events)})
    found = await GenericJsonLdSource().fetch(PAGE)
    for number, event in enumerate(found, start=1):
        event.id = number
        for name in ("start_datetime", "end_datetime"):
            value = getattr(event, name)
            if value is not None:
                assert value.tzinfo, "a time without a zone would be stored as UTC"
                setattr(event, name, value.astimezone(timezone.utc))  # the way PostgreSQL returns it
    return found


def on_the_phone(stamp: str) -> str:
    """With a Z a calendar takes the moment, without one the clock of its owner, and a day alone has no hour."""
    if "T" not in stamp:
        return f"{datetime.strptime(stamp, '%Y%m%d'):%d %b %Y}"
    value = datetime.strptime(stamp.rstrip("Z"), "%Y%m%dT%H%M%S")
    if stamp.endswith("Z"):
        value = value.replace(tzinfo=timezone.utc).astimezone(ZoneInfo("Europe/Copenhagen"))
    return f"{value:%d %b %Y, %H:%M}"


def apple(event) -> list[str]:
    lines = _event_ics(event).decode("utf-8").splitlines()
    return [on_the_phone(line.split(":", 1)[1]) for line in lines if line.startswith(("DTSTART", "DTEND"))]


def google(event) -> list[str]:
    dates = parse_qs(urlparse(_google_calendar_url(event)).query)["dates"][0]
    return [on_the_phone(stamp) for stamp in dates.split("/")]


@pytest.mark.parametrize(
    ("start", "end", "card", "calendar"),
    [
        ("2027-01-15T19:00:00+01:00", "2027-01-15T21:30:00+01:00", "15 Jan 2027, 19:00", ["15 Jan 2027, 19:00", "15 Jan 2027, 21:30"]),
        ("2027-06-15T19:00:00+02:00", None, "15 Jun 2027, 19:00", ["15 Jun 2027, 19:00", "15 Jun 2027, 21:00"]),
        ("2027-01-15T19:00:00", "2027-01-15T21:30:00", "15 Jan 2027, 19:00", ["15 Jan 2027, 19:00", "15 Jan 2027, 21:30"]),
        ("2027-06-15T17:00:00Z", None, "15 Jun 2027, 19:00", ["15 Jun 2027, 19:00", "15 Jun 2027, 21:00"]),
        # a whole day ends for a calendar where the next one begins
        ("2027-03-05", None, "05 Mar 2027", ["05 Mar 2027", "06 Mar 2027"]),
        ("2027-03-05", "2027-03-07", "05.03.2027 – 07.03.2027", ["05 Mar 2027", "08 Mar 2027"]),
        ("2027-03-05T00:00:00+01:00", "2027-03-07T23:59:59+01:00", "05.03.2027 – 07.03.2027", ["05 Mar 2027", "08 Mar 2027"]),
        ("2027-03-05T22:00:00+01:00", "2027-03-06T00:00:00+01:00", "05 Mar 2027, 22:00", ["05 Mar 2027, 22:00", "06 Mar 2027, 00:00"]),
        # an end before the start is a mistake of the page
        ("2027-03-05T19:00:00+01:00", "2027-03-05T17:00:00+01:00", "05 Mar 2027, 19:00", ["05 Mar 2027, 19:00", "05 Mar 2027, 21:00"]),
    ],
)
async def test_card_and_calendars_say_what_the_page_says(monkeypatch, start, end, card, calendar):
    event = {"name": "Talk", "startDate": start, "location": STUDIO, **({"endDate": end} if end else {})}
    [found] = await read(monkeypatch, event)
    assert format_event_when(found) == card
    assert apple(found) == calendar
    assert google(found) == calendar


async def test_a_whole_day_is_written_as_a_date(monkeypatch):
    [found] = await read(monkeypatch, {"name": "Talk", "startDate": "2027-03-05", "location": STUDIO})
    assert b"DTSTART;VALUE=DATE:20270305\r\nDTEND;VALUE=DATE:20270306\r\n" in _event_ics(found)


async def test_a_strange_date_does_not_take_the_other_events_with_it(monkeypatch):
    found = await read(
        monkeypatch,
        {"name": "Someday", "startDate": "next spring"},
        {"name": "Odd end", "startDate": "2027-03-05T19:00", "endDate": "late"},
        {"name": "Talk", "startDate": "2027-03-05T19:00"},
    )
    assert [event.title for event in found] == ["Talk"]


@pytest.mark.parametrize("start", ["2027-01-15T19:00:00", "2027-01-15T19:00:00+01:00", "2027-03-05"])
@pytest.mark.parametrize("location", [STUDIO, {"@type": "VirtualLocation", "url": "https://example.org/live"}, "Studio", [STUDIO]])
async def test_a_stored_event_is_recognised_after_the_time_and_the_place_are_read_better(monkeypatch, start, location):
    """Its key is the one it was stored with in 2026. With another key every event would come again as new."""
    [found] = await read(monkeypatch, {"name": "Talk", "startDate": start, "location": location})
    as_written = datetime.fromisoformat(start).isoformat()
    venue = location.get("name") if isinstance(location, dict) else None
    assert found.dedup_key == hashlib.sha256(f"Talk|{as_written}|{venue or ''}".casefold().encode()).hexdigest()
