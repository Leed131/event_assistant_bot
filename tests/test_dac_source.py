"""Cards the way dac.dk writes them on 28 December 2026: the day stands in the link, the hour in words, the title in a heading."""
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.event_display import format_event_when
from app.local_time import local
from app.sources import DACSource
from tests.sites import open_only

CALENDAR, MORNING, EVENING = "https://dac.dk/en/calendar", "https://dac.dk/en/morgendac", "https://dac.dk/en/afterdac"
SOON = local(datetime.now(timezone.utc)) + timedelta(days=3)
LATER = SOON + timedelta(days=38)
MONTHS = "januar februar marts april maj juni juli august september oktober november december".split()
IN_WORDS = f"{LATER.day}. {MONTHS[LATER.month - 1]} {LATER.year}"


def card(title, day, hour="At 19:00", kind="AfterDAC", about="Voices from the world of architecture.", slug=None, sold_out=False):
    slug = slug or title.lower().replace(":", "").replace(" ", "-")
    label = f'<label><time datetime="{day:%Y-%m-%d}T00:00:00.000Z">{day:%a, %b} {day.day}</time></label><label>{hour}</label>' + "<label>Sold out</label>" * sold_out
    return (
        f'<a href="/en/events/{slug}?date={day:%Y-%m-%d}"><div>{label}</div><div><div><label>{kind}</label><div>{label}</div></div>'
        f"<h4>{title}</h4><div><p>{about}</p></div></div></a>"
    )


async def fetch(monkeypatch, calendar="<main></main>", evening="<main></main>", **more):
    asked = open_only(monkeypatch, {CALENDAR: calendar, EVENING: evening, **more})
    return await DACSource().fetch(CALENDAR), asked


async def test_a_talk_announced_weeks_ahead_is_found(monkeypatch):
    """The calendar shows one week. A talk in February stood only on the AfterDAC page, and the bot did not see it."""
    found, asked = await fetch(monkeypatch, evening=card("International Talk: A guest from Oslo", LATER))
    assert [(e.title, format_event_when(e)) for e in found] == [("International Talk: A guest from Oslo", f"{LATER:%d %b %Y}, 19:00")]
    assert found[0].external_id == f"https://dac.dk/en/events/international-talk-a-guest-from-oslo?date={LATER:%Y-%m-%d}"
    assert found[0].description == "AfterDAC. Voices from the world of architecture."
    assert asked == [CALENDAR, MORNING, EVENING], "the card says everything, so the page of the event is not opened"


async def test_the_same_card_on_two_pages_is_one_event(monkeypatch):
    talk = card("Evening Talk", SOON)
    found, _ = await fetch(monkeypatch, calendar=talk, evening=talk)
    assert len(found) == 1


async def test_tours_and_sold_out_evenings_are_left_out(monkeypatch):
    found, asked = await fetch(
        monkeypatch,
        evening=card("Guided Tour in English", LATER, kind="Tours")
        + card("Nordhavn", LATER, kind="Tours")
        + card("New Year Reception", LATER, sold_out=True)
        + card("Evening Talk", LATER, about="After the talk there is a short tour of the house."),
    )
    assert [event.title for event in found] == ["Evening Talk"]
    assert asked == [CALENDAR, MORNING, EVENING], "what was left out is not looked up either"


async def test_what_is_over_is_not_an_event(monkeypatch):
    found, _ = await fetch(monkeypatch, calendar=card("Yesterday", SOON - timedelta(days=4)) + card("Evening Talk", SOON))
    assert [event.title for event in found] == ["Evening Talk"]


async def test_a_card_without_an_hour_shows_none(monkeypatch):
    found, _ = await fetch(monkeypatch, calendar=card("Open House", SOON, hour=""))
    assert format_event_when(found[0]) == f"{SOON:%d %b %Y}"


async def test_a_card_without_a_heading_is_still_read(monkeypatch):
    link = f'<a href="/en/events/talk?date={SOON:%Y-%m-%d}">AfterDAC At 17:30 Evening Talk</a>'
    found, _ = await fetch(monkeypatch, calendar=link)
    assert [(e.title, format_event_when(e)) for e in found] == [("Evening Talk", f"{SOON:%d %b %Y}, 17:30")]


async def test_a_card_may_say_its_day_in_words(monkeypatch):
    link = f'<a href="/en/events/morgen">MorgenDAC {IN_WORDS} kl. 8.30 <h4>Morgenmøde</h4></a>'
    found, asked = await fetch(monkeypatch, calendar=link)
    assert [(e.title, format_event_when(e)) for e in found] == [("Morgenmøde", f"{LATER:%d %b %Y}, 08:30")]
    assert asked == [CALENDAR, MORNING, EVENING]


async def test_a_link_without_a_day_is_looked_up_on_its_own_page(monkeypatch):
    page = f"<h1>Morgenmøde</h1><main>{IN_WORDS} kl. 8.30</main>"
    link = '<a href="/en/events/morgen"><h4>Morgenmøde</h4></a>'
    found, asked = await fetch(monkeypatch, **{MORNING: link, "https://dac.dk/en/events/morgen": page})
    assert [(e.title, format_event_when(e)) for e in found] == [("Morgenmøde", f"{LATER:%d %b %Y}, 08:30")]
    assert asked[-1] == "https://dac.dk/en/events/morgen"


async def test_only_the_calendar_itself_has_to_answer(monkeypatch):
    open_only(monkeypatch, {CALENDAR: card("Evening Talk", SOON)})  # MorgenDAC and AfterDAC do not exist here
    assert len(await DACSource().fetch(CALENDAR)) == 1
    open_only(monkeypatch, {EVENING: card("Evening Talk", SOON)})
    with pytest.raises(httpx.HTTPError):
        await DACSource().fetch(CALENDAR)
