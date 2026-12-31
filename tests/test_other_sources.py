"""The other sources: an hour stands in an event only when the page names one, and a place says whether it is online."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app import academy_search, dac_search, eventbrite_search, services, thoravej_search
from app.bloxhub_source import BloxhubSource
from app.brave_discovery import _jsonld_events
from app.cfu_source import CFUSource
from app.event_display import format_event_when
from app.local_time import local, with_zone
from app.source_overrides import DagensByggeriAccurateSource, RoyalDanishAcademyCalendarSource
from tests.sites import jsonld, open_only

DAY = local(datetime.now(timezone.utc)) + timedelta(days=40)
LAST = DAY + timedelta(days=20)
MONTHS = "januar februar marts april maj juni juli august september oktober november december".split()


async def test_cfu_course_without_an_hour_keeps_its_stored_name(monkeypatch):
    page = f'<div><h3><a href="/k/1">Kursus</a></h3><p>Dato {DAY:%d.%m.%Y} - {LAST:%d.%m.%Y} København</p></div>'
    open_only(monkeypatch, {"https://cfu.kp.dk/find-kurser/": page})
    [found] = await CFUSource().fetch("https://cfu.kp.dk")
    assert format_event_when(found) == f"{DAY:%d.%m.%Y} – {LAST:%d.%m.%Y}"
    noon = with_zone(datetime(DAY.year, DAY.month, DAY.day, 12))
    assert found.external_id == f"cfu:kursus|{noon.isoformat()}"


def test_bloxhub_page_without_an_hour():
    start, end = BloxhubSource._fallback_datetime("February 18, 2027 BLOXHUB")
    assert format_event_when(SimpleNamespace(source_url="", start_datetime=start, end_datetime=end)) == "18 Feb 2027"


@pytest.mark.parametrize(
    ("text", "title", "when", "city"),
    [
        ("{first}.-{last}. {month} i København", "Konference", "{start:%d.%m.%Y} – {end:%d.%m.%Y}", "Copenhagen"),
        ("Den {first}. {month} i Odense", "Konference", "{start:%d %b %Y}", "Denmark"),
        ("Den {first}. {month}, København", "Webinar om byggeri", "{start:%d %b %Y}", "Online"),
    ],
)
async def test_dagens_byggeri_names_days_and_no_hours(monkeypatch, text, title, when, city):
    start = datetime(DAY.year, DAY.month, 16) if DAY.day < 28 else datetime(LAST.year, LAST.month, 16)
    end = start + timedelta(days=1)
    words = text.format(first=16, last=17, month=f"{MONTHS[start.month - 1]} {start.year}")
    published = datetime.now(timezone.utc) - timedelta(days=5)
    listing = "https://dagensbyggeri.dk/arrangementer/"
    page = f'<meta property="article:published_time" content="{published.isoformat()}"><h1>{title}</h1><main>{words}</main>'
    open_only(monkeypatch, {listing: '<a href="/arrangementer/konference/">k</a>', listing + "konference/": page})
    [found] = await DagensByggeriAccurateSource().fetch(listing)
    assert (format_event_when(found), found.city) == (when.format(start=start, end=end), city)


async def test_a_webinar_of_the_academy_is_online(monkeypatch):
    calendar = "https://kglakademi.dk/da/kalender"
    cards = "".join(
        f'<a href="/da/kalender/{n}"><span>{kind}</span><span>{DAY:%d.%m.%Y} 13.00 - 16.00</span><h3>Om glas {n}</h3></a>'
        for n, kind in enumerate(("WEBINAR", "ARRANGEMENT"))
    )
    open_only(monkeypatch, {calendar: cards})
    found = await RoyalDanishAcademyCalendarSource().fetch(calendar)
    assert [(e.city, e.venue_name, bool(e.address)) for e in found] == [
        ("Online", "The Royal Danish Academy / online", False),
        ("Copenhagen", "The Royal Danish Academy", True),
    ]
    assert {format_event_when(e) for e in found} == {f"{DAY:%d %b %Y}, 13:00"}


def test_a_page_says_whether_one_can_come_or_watch():
    page = jsonld(*({"name": mode, "startDate": "2027-02-02T16:00", "eventAttendanceMode": f"https://schema.org/{mode}"} for mode in (
        "OnlineEventAttendanceMode", "MixedEventAttendanceMode", "OfflineEventAttendanceMode")))
    assert [event["format"] for event in _jsonld_events(page, "https://example.org")] == ["online", "hybrid", "in_person"]


@pytest.mark.parametrize(
    ("module", "search", "url"),
    [
        (dac_search, dac_search.search_dac_talks, "https://dac.dk/en/events/talk"),
        (academy_search, academy_search.search_royal_danish_academy_events, "https://kglakademi.dk/da/kalender/talk"),
        (eventbrite_search, eventbrite_search.search_eventbrite_events, "https://www.eventbrite.com/e/talk"),
        (thoravej_search, thoravej_search.search_thoravej29_events, "https://thoravej29.dk/da/events/talk"),
    ],
)
async def test_the_weekly_search_reads_copenhagen_time_too(monkeypatch, module, search, url):
    def event(n, start, **more):
        return {"title": f"Talk {n}", "start_datetime": start, "source_url": f"{url}-{n}", "registration_url": f"{url}-{n}", **more}

    day = f"{DAY:%Y-%m-%d}"
    events = [
        event(1, f"{day}T17:00:00", end_datetime=f"{day}T18:30:00"),
        event(2, f"{day}T17:00:00", time_confirmed=False),
        event(3, day),
        event(4, "soon"),
    ]

    async def payload(**_kw):
        return {"events": events}

    monkeypatch.setattr(module, "discover_event_payload", payload)
    monkeypatch.setattr(services.settings, "brave_search_api_key", "test")
    found = {event.title: event for event in await search()}
    assert {title: format_event_when(e) for title, e in found.items()} == {
        "Talk 1": f"{DAY:%d %b %Y}, 17:00", "Talk 2": f"{DAY:%d %b %Y}", "Talk 3": f"{DAY:%d %b %Y}"}
    assert local(found["Talk 1"].end_datetime).strftime("%H:%M") == "18:30"


async def test_eventbrite_event_in_the_house_and_online(monkeypatch):
    async def payload(**_kw):
        return {"events": [{"title": "Talk", "start_datetime": f"{DAY:%Y-%m-%d}T17:00", "source_url": "https://www.eventbrite.com/e/1", "venue_name": "BLOX", "format": "hybrid"}]}

    monkeypatch.setattr(eventbrite_search, "discover_event_payload", payload)
    monkeypatch.setattr(services.settings, "brave_search_api_key", "test")
    [found] = await eventbrite_search.search_eventbrite_events()
    assert (found.city, found.venue_name) == ("Copenhagen", "BLOX / online")


async def test_a_reminder_is_sent_when_its_day_has_come(monkeypatch):
    now = datetime.now(timezone.utc)
    user = SimpleNamespace(telegram_user_id=7, reminder_days=7)

    def item(days):
        event = SimpleNamespace(title=f"In {days} days", source_url="", start_datetime=now + timedelta(days=days), end_datetime=None, venue_name="BLOX", city="Copenhagen")
        return SimpleNamespace(user_id=1, event=event, note=None, reminder_sent_at=None)

    items, sent = [item(3), item(12), item(-1)], []

    class Session:
        def __enter__(self):
            return self

        def __exit__(self, *_error):
            return False

        def scalars(self, _query):
            return SimpleNamespace(all=lambda: items)

        def get(self, _model, _id):
            return user

        def commit(self):
            pass

    async def send_message(_who, text, **_kw):
        sent.append(text.splitlines()[1])

    monkeypatch.setattr(services, "SessionLocal", Session)
    assert await services.send_due_reminders(SimpleNamespace(send_message=send_message)) == 1
    assert sent == ["<b>In 3 days</b>"]
