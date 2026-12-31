from urllib.parse import urlparse

from app.local_time import hour_is_known, local


def format_event_when(event) -> str:
    """The day and the hour in Copenhagen. An hour that the page did not name is not shown."""
    start = local(event.start_datetime)
    end = local(event.end_datetime) if event.end_datetime is not None else None
    if end is not None and end.date() > start.date() and (_academy(event) or not hour_is_known(start)):
        return f"{start:%d.%m.%Y} – {end:%d.%m.%Y}"
    return f"{start:%d %b %Y, %H:%M}" if hour_is_known(start) else f"{start:%d %b %Y}"


def _academy(event) -> bool:
    """The Academy lists exhibitions: for them the period says more than the opening hour."""
    host = urlparse(event.source_url or "").hostname or ""
    return any(
        host == domain or host.endswith("." + domain)
        for domain in ("kglakademi.dk", "royaldanishacademy.com")
    )


def event_card(event, note: str | None = None, kicker: str | None = None) -> str:
    """Calm, typographic event card (Telegram HTML): title, when, where, optional note."""
    from html import escape

    lines = []
    if kicker:
        lines.append(f"<i>{escape(kicker)}</i>")
    lines.append(f"<b>{escape(event.title or 'Untitled event')}</b>")
    lines.append(escape(format_event_when(event)))
    place = event.venue_name or event.city
    if place:
        lines.append(escape(place))
    if note:
        lines.append("")
        lines.append(f"<i>{escape(note)}</i>")
    return "\n".join(lines)
