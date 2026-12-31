from types import SimpleNamespace

import pytest

from app.bloxhub_source import BloxhubSource
from app.services import matches
from app.sources import GenericJsonLdSource
from tests.sites import jsonld, open_only

PAGE = "https://example.org/events"
BLOX = {"@type": "Place", "name": "BLOX", "address": {"streetAddress": "Bryghuspladsen 8", "addressLocality": "København K"}}
LIVE = {"@type": "VirtualLocation", "url": "https://example.org/live"}


def user(city):
    return SimpleNamespace(city=city)


def event(city, venue=None, description=None):
    return SimpleNamespace(city=city, venue_name=venue, description=description)


@pytest.mark.parametrize(
    ("person", "place", "seen"),
    [
        ("Copenhagen", "Copenhagen", True),
        ("Copenhagen", "København", True),
        ("Copenhagen", "1473 København K", True),
        ("København", "Copenhagen", True),
        (" KØBENHAVN ", "copenhagen n", True),
        ("Kbh", "København", True),
        ("Århus", "Aarhus C", True),
        ("Aalborg", "Ålborg", True),
        ("Aarhus", "Copenhagen", False),
        ("Aarhus", "København", False),
        ("Copenhagen", "Aarhus", False),
        ("Aarhus", "Denmark", True),
        ("Aarhus", "Danmark", True),
        ("Aarhus", "Online", True),
        ("Aarhus", None, True),
        (None, "Copenhagen", True),
    ],
)
def test_a_city_is_the_same_in_danish_and_in_english(person, place, seen):
    assert matches(user(person), event(place)) is seen


def test_only_the_place_says_that_an_event_is_online():
    assert not matches(user("Aarhus"), event("Copenhagen", "BLOX", "Tickets can be bought online."))
    assert matches(user("Aarhus"), event("Copenhagen", "BLOX / online", "A talk."))


@pytest.mark.parametrize(
    ("page", "city", "venue", "address", "seen_in_aarhus"),
    [
        ({"location": BLOX, "description": "Sign up online."}, "København K", "BLOX", "Bryghuspladsen 8, København K", False),
        ({"location": BLOX, "eventAttendanceMode": "https://schema.org/OfflineEventAttendanceMode"}, "København K", "BLOX", "Bryghuspladsen 8, København K", False),
        ({"location": LIVE}, "Online", "Online", None, True),
        ({"location": {**LIVE, "name": "Zoom"}}, "Online", "Zoom", None, True),
        ({"eventAttendanceMode": "https://schema.org/OnlineEventAttendanceMode"}, "Online", "Online", None, True),
        ({"location": [LIVE, BLOX]}, "København K", "BLOX / online", "Bryghuspladsen 8, København K", True),
        ({"location": BLOX, "eventAttendanceMode": "MixedEventAttendanceMode"}, "København K", "BLOX / online", "Bryghuspladsen 8, København K", True),
        ({"location": {"name": "BLOX"}, "eventAttendanceMode": "MixedEventAttendanceMode"}, "Copenhagen", "BLOX / online", None, True),
        ({"location": "Online"}, "Copenhagen", "Online", None, True),
        ({"location": "BLOX"}, "Copenhagen", "BLOX", None, False),
        ({"location": {"address": "Bryghuspladsen 8"}}, "Copenhagen", None, "Bryghuspladsen 8", False),
        ({}, "Copenhagen", None, None, False),
    ],
)
async def test_the_place_of_an_event(monkeypatch, page, city, venue, address, seen_in_aarhus):
    open_only(monkeypatch, {PAGE: jsonld({"name": "Talk", "startDate": "2027-03-05T19:00", **page})})
    [found] = await GenericJsonLdSource().fetch(PAGE)
    assert (found.city, found.venue_name, found.address) == (city, venue, address)
    assert matches(user("Aarhus"), found) is seen_in_aarhus
    assert matches(user("Copenhagen"), found)


@pytest.mark.parametrize(
    ("text", "city"),
    [
        ("BLOXHUB, Bryghuspladsen 8. Please sign up online.", "Copenhagen"),
        ("Webinar with colleagues at Bryghuspladsen 8", "Online"),
        ("We meet online", "Online"),
        ("Form/Design Center, Malmö. Tickets online.", "Malmö"),
        ("An evening for members", "Copenhagen"),
    ],
)
def test_bloxhub_sign_up_online_is_not_an_online_event(text, city):
    assert BloxhubSource._city_from_text(text) == city


async def test_bloxhub_keeps_the_place_of_its_own_page(monkeypatch):
    listing, detail = "https://bloxhub.org/upcoming-events/", "https://bloxhub.org/event/meet/"
    talk = {"name": "Speed Meet", "startDate": "2027-02-11T15:00:00+01:00", "location": BLOX, "description": "Sign up online."}
    open_only(monkeypatch, {listing: f'<a href="{detail}">Speed Meet</a>', detail: jsonld(talk)})
    [found] = await BloxhubSource().fetch(listing)
    assert (found.city, found.venue_name, found.external_id) == ("København K", "BLOX", detail)
