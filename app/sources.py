import asyncio
import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable
from urllib.parse import parse_qs, urljoin, urlparse

import httpx
from bs4 import BeautifulSoup
from dateutil import parser as date_parser

from app.local_time import NO_HOUR, day_only, local, read_end, read_start

USER_AGENT = "EventAssistantBot/0.4"

MONTHS_DA = {
    "jan": 1, "januar": 1,
    "feb": 2, "februar": 2,
    "mar": 3, "marts": 3,
    "apr": 4, "april": 4,
    "maj": 5,
    "jun": 6, "juni": 6,
    "jul": 7, "juli": 7,
    "aug": 8, "august": 8,
    "sep": 9, "september": 9,
    "okt": 10, "oktober": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

# A period starts on its first day: "12.–14. januar", "12-14. januar", "12 - 14 januar", "12. til den 14. januar".
# "Lokale 5 - 12. januar" is a room and a date: only one of the two numbers has a dot.
DATE_RE = re.compile(
    r"\b(?:den\s+|d\.?\s*)?(?P<day>\d{1,2})\.?"
    r"(?P<period>(?<=\.)\s*[-–—]\s*\d{1,2}\.?|[-–—]\d{1,2}\.?|\s+[-–—]\s+\d{1,2}(?!\.)"
    r"|\s*(?:og|til)\s+(?:(?:den|d\.)\s+)?\d{1,2}\.?)?\s+"
    r"(?P<month>jan(?:uar)?|feb(?:ruar)?|mar(?:ts)?|apr(?:il)?|maj|jun(?:i)?|jul(?:i)?|aug(?:ust)?|sep(?:tember)?|okt(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    r"(?:\s+(?P<year>20\d{2}))?\b",
    re.IGNORECASE,
)
# "kl. 17", "klokken 17.30", "At 19:00". Danish "at 50 procent" and English "at 3 places" are no hours.
TIME_RE = re.compile(
    r"\b(?:kl(?:okken|\.)?\s*(?P<hour>[01]?\d|2[0-3])(?:[:.]?(?P<minute>[0-5]\d))?"
    r"|at\s+(?P<at_hour>[01]?\d|2[0-3])[:.](?P<at_minute>[0-5]\d))(?!\d)",
    re.IGNORECASE,
)


@dataclass
class EventCandidate:
    title: str
    start_datetime: datetime
    city: str
    registration_url: str
    source_url: str
    source_name: str
    description: str | None = None
    venue_name: str | None = None
    address: str | None = None
    end_datetime: datetime | None = None
    image_url: str | None = None
    price_text: str | None = None
    is_free: bool | None = None
    external_id: str | None = None
    # What an event is recognised by when its page has no id. It stays what it was when we learn
    # to read the time or the place better: otherwise every stored event would arrive again as new.
    key: str | None = None

    @property
    def dedup_key(self) -> str:
        raw = self.external_id or self.key or f"{self.title}|{self.start_datetime.isoformat()}|{self.venue_name or ''}"
        return hashlib.sha256(raw.casefold().encode()).hexdigest()


class BaseEventSource:
    name: str

    async def fetch(self, url: str) -> list[EventCandidate]:
        raise NotImplementedError


def _parse_danish_date(text: str, now: datetime | None = None) -> datetime | None:
    """The day of an event in a Danish text. The hour is not known yet, see `_time_from_text`."""
    now = now or datetime.now(timezone.utc)
    today = local(now).date()
    matches = list(DATE_RE.finditer(text))
    if not matches:
        return None

    candidates: list[datetime] = []
    for match in matches:
        day = int(match.group("day"))
        last = int(re.findall(r"\d+", match.group("period"))[0]) if match.group("period") else day
        if day > last:
            day = last  # "kl. 17.30–3. marts" is no period
        month_name = match.group("month").lower().rstrip(".")
        month = MONTHS_DA.get(month_name)
        if not month:
            continue
        year_text = match.group("year")
        years = [int(year_text)] if year_text else [today.year, today.year + 1]
        for year in years:
            try:
                candidate = day_only(datetime(year, month, day))
            except ValueError:
                continue
            if year_text or candidate.date() >= today:
                candidates.append(candidate)
                break

    future = [value for value in candidates if value.date() >= today]
    return min(future) if future else (max(candidates) if candidates else None)


def _time_from_text(text: str) -> tuple[int, int]:
    match = TIME_RE.search(text)
    if not match:
        return NO_HOUR
    return int(match.group("hour") or match.group("at_hour")), int(match.group("minute") or match.group("at_minute") or 0)


def _place(node: dict) -> tuple[str, str | None, str | None]:
    """City, venue and address of a Schema.org event.

    An event that people can also attend from home has "online" in its place, and only there:
    the word in a description may be about the tickets.
    """
    written = node.get("location") or []
    places = [
        {"name": place.strip()} if isinstance(place, str) else place
        for place in (written if isinstance(written, list) else [written])
        if isinstance(place, (dict, str))
    ]
    virtual = [place for place in places if place.get("@type") == "VirtualLocation"]
    real = next((place for place in places if place not in virtual), {})
    mode = str(node.get("eventAttendanceMode") or "").casefold()
    online = bool(virtual) or "online" in mode or "mixed" in mode

    address = real.get("address")
    venue = real.get("name") or None
    if online and not address and not venue:
        return "Online", next((place["name"] for place in virtual if place.get("name")), "Online"), None
    if isinstance(address, dict):
        city = address.get("addressLocality") or "Copenhagen"
        address = ", ".join(str(v) for v in [address.get("streetAddress"), address.get("postalCode"), city] if v)
    else:
        city, address = "Copenhagen", str(address) if address else None
    return city, f"{venue or city} / online" if online else venue, address


class GenericJsonLdSource(BaseEventSource):
    name = "generic-jsonld"

    async def fetch(self, url: str) -> list[EventCandidate]:
        async with httpx.AsyncClient(
            follow_redirects=True,
            timeout=30,
            headers={"User-Agent": USER_AGENT},
        ) as client:
            response = await client.get(url)
            response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")
        found: list[EventCandidate] = []
        for script in soup.select('script[type="application/ld+json"]'):
            try:
                payload = json.loads(script.string or "{}")
            except json.JSONDecodeError:
                continue
            nodes: Iterable[dict] = payload if isinstance(payload, list) else [payload]
            for node in nodes:
                if isinstance(node, dict) and "@graph" in node:
                    nodes = [*nodes, *[x for x in node.get("@graph", []) if isinstance(x, dict)]]
                if not isinstance(node, dict):
                    continue
                kinds = node.get("@type", [])
                kinds = [kinds] if isinstance(kinds, str) else kinds
                if "Event" not in kinds or not node.get("name") or not node.get("startDate"):
                    continue
                try:
                    start = read_start(node["startDate"])
                    end = read_end(node["endDate"]) if node.get("endDate") else None
                except (TypeError, ValueError):
                    continue  # one event with a strange date does not take the others with it
                location = node.get("location") or {}
                city, venue, address_text = _place(node)
                offers = node.get("offers") or {}
                offer = offers[0] if isinstance(offers, list) and offers else offers if isinstance(offers, dict) else {}
                event_url = node.get("url") or offer.get("url") or url
                found.append(
                    EventCandidate(
                        title=node["name"],
                        description=node.get("description"),
                        start_datetime=start,
                        end_datetime=end,
                        venue_name=venue,
                        address=address_text,
                        city=city,
                        registration_url=urljoin(url, event_url),
                        source_url=urljoin(url, event_url),
                        source_name=self.name,
                        image_url=node.get("image") if isinstance(node.get("image"), str) else None,
                        price_text=str(offer.get("price")) if offer.get("price") is not None else None,
                        is_free=str(offer.get("price", "")).strip() in {"0", "0.0"},
                        external_id=str(node.get("@id")) if node.get("@id") else None,
                        key=f"{node['name']}|{date_parser.isoparse(str(node['startDate']).strip()).isoformat()}|"
                        f"{(location.get('name') if isinstance(location, dict) else None) or ''}",
                    )
                )
        return found


class DACSource(BaseEventSource):
    name = "Danish Architecture Center"
    calendar_url = "https://dac.dk/en/calendar"
    focus_pages = (
        "https://dac.dk/en/morgendac",
        "https://dac.dk/en/afterdac",
    )

    @staticmethod
    def _is_guided_tour(text: str, href: str) -> bool:
        combined = f"{text} {href}".casefold()
        return (
            "guided-tour" in combined
            or "guided tour" in combined
            or re.search(r"\btours?\b", combined) is not None
        )

    async def _event_from_detail(
        self,
        client: httpx.AsyncClient,
        detail_url: str,
        now: datetime,
    ) -> EventCandidate | None:
        if self._is_guided_tour("", detail_url):
            return None
        try:
            response = await client.get(detail_url)
            response.raise_for_status()
        except httpx.HTTPError:
            return None

        page = BeautifulSoup(response.text, "html.parser")
        h1 = page.find("h1")
        title = h1.get_text(" ", strip=True) if h1 else ""
        if not title or self._is_guided_tour(title, detail_url):
            return None

        # Prefer Schema.org Event data on individual event pages when available.
        for script in page.select('script[type="application/ld+json"]'):
            try:
                payload = json.loads(script.string or "{}")
            except json.JSONDecodeError:
                continue
            nodes = payload if isinstance(payload, list) else [payload]
            expanded: list[dict] = []
            for node in nodes:
                if isinstance(node, dict):
                    expanded.append(node)
                    expanded.extend(x for x in node.get("@graph", []) if isinstance(x, dict))
            for node in expanded:
                kinds = node.get("@type", [])
                kinds = [kinds] if isinstance(kinds, str) else kinds
                if "Event" not in kinds or not node.get("startDate"):
                    continue
                try:
                    start = read_start(node["startDate"])
                except (TypeError, ValueError):
                    continue
                if start < now:
                    continue
                location = node.get("location") if isinstance(node.get("location"), dict) else {}
                address_obj = location.get("address") if isinstance(location, dict) else None
                address_text = None
                if isinstance(address_obj, dict):
                    address_text = ", ".join(
                        str(v)
                        for v in [address_obj.get("streetAddress"), address_obj.get("postalCode"), address_obj.get("addressLocality")]
                        if v
                    )
                return EventCandidate(
                    title=node.get("name") or title,
                    description=node.get("description"),
                    start_datetime=start,
                    end_datetime=read_end(node["endDate"]) if node.get("endDate") else None,
                    city="Copenhagen",
                    venue_name=location.get("name") if isinstance(location, dict) else "Danish Architecture Center (DAC)",
                    address=address_text or "Bryghuspladsen 10, 1473 Copenhagen K",
                    registration_url=detail_url,
                    source_url=detail_url,
                    source_name=self.name,
                    external_id=detail_url,
                )

        text = (page.find("main") or page).get_text(" ", strip=True)
        start = _parse_danish_date(text, now=now)
        if not start:
            return None
        hour, minute = _time_from_text(text)
        start = start.replace(hour=hour, minute=minute)
        if start < now:
            return None
        return EventCandidate(
            title=title,
            description=text[:700],
            start_datetime=start,
            city="Copenhagen",
            venue_name="Danish Architecture Center (DAC)",
            address="Bryghuspladsen 10, 1473 Copenhagen K",
            registration_url=detail_url,
            source_url=detail_url,
            source_name=self.name,
            external_id=detail_url,
        )

    def _event_from_card(self, anchor, page_url: str, now: datetime) -> EventCandidate | None:
        """One card of a DAC list: the link carries the day, the card says "AfterDAC Thu, Feb 4 At 19:00" and has a heading."""
        href = urljoin(page_url, anchor["href"]).split("#", 1)[0]
        text = anchor.get_text(" ", strip=True)
        if not text:
            return None
        heading = anchor.find(["h2", "h3", "h4", "h5"])
        if heading:
            title = heading.get_text(" ", strip=True)
            # What stands above the heading is the kind of event ("Tours"). What stands below is a description,
            # and a talk may mention a tour there.
            head = text[: text.find(title) + len(title)] if title in text else title
        else:
            head = text
            title = re.sub(
                r"^(AfterDAC|MorgenDAC|Knowledge Sharing and Networking|Event|Exhibitions?)\s+",
                "",
                text,
                flags=re.IGNORECASE,
            )
            title = re.sub(r"^(?:At|Kl\.?)\s*\d{1,2}[:.]?\d{0,2}\s+", "", title, flags=re.IGNORECASE)
        if self._is_guided_tour(head, href) or "sold out" in head.casefold():
            return None

        date_value = (parse_qs(urlparse(href).query).get("date") or [""])[0]
        try:
            day = day_only(datetime.strptime(date_value, "%Y-%m-%d"))
        except ValueError:
            day = _parse_danish_date(text, now=now)
        if day is None:
            return None
        hour, minute = _time_from_text(text)
        start = day.replace(hour=hour, minute=minute)
        if start < now:
            return None

        kind = next((name for name in ("MorgenDAC", "AfterDAC") if name.casefold() in head.casefold()), None)
        about = anchor.find("p")
        about = about.get_text(" ", strip=True) if about else None
        return EventCandidate(
            title=title[:300].strip() or "DAC event",
            description=(". ".join(part for part in (kind, about) if part) or text)[:700],
            start_datetime=start,
            city="Copenhagen",
            venue_name="Danish Architecture Center (DAC)",
            address="Bryghuspladsen 10, 1473 Copenhagen K",
            registration_url=href,
            source_url=href,
            source_name=self.name,
            external_id=href,
        )

    async def fetch(self, url: str) -> list[EventCandidate]:
        now = datetime.now(timezone.utc)
        found: list[EventCandidate] = []
        seen: set[str] = set()
        undated: list[str] = []

        async with httpx.AsyncClient(
            follow_redirects=True,
            timeout=30,
            headers={"User-Agent": USER_AGENT},
        ) as client:
            # The calendar shows about one week. Talks are announced much earlier on the pages
            # of MorgenDAC and AfterDAC, with the same cards.
            for page_url in (self.calendar_url, *self.focus_pages):
                try:
                    response = await client.get(page_url)
                    response.raise_for_status()
                except httpx.HTTPError:
                    if page_url == self.calendar_url:
                        raise
                    continue
                for anchor in BeautifulSoup(response.text, "html.parser").find_all("a", href=True):
                    href = urljoin(page_url, anchor["href"]).split("#", 1)[0]
                    parsed = urlparse(href)
                    if not parsed.netloc.endswith("dac.dk") or "/events/" not in parsed.path or href in seen:
                        continue
                    event = self._event_from_card(anchor, page_url, now)
                    if event is not None:
                        seen.add(href)
                        found.append(event)
                    elif "date=" not in parsed.query and page_url != self.calendar_url and href not in undated:
                        undated.append(href)

            # A link without a day: the page of the event may name it.
            details = await asyncio.gather(
                *(self._event_from_detail(client, link, now) for link in undated[:40] if not self._is_guided_tour("", link))
            )
            for event in details:
                if event is None or event.source_url in seen:
                    continue
                seen.add(event.source_url)
                found.append(event)

        if not found:
            fallback = await GenericJsonLdSource().fetch(self.calendar_url)
            found = [
                event for event in fallback
                if not self._is_guided_tour(event.title, event.source_url)
            ]

        # Put the knowledge-sharing formats first, then sort chronologically.
        def priority(event: EventCandidate) -> tuple[int, datetime]:
            text = f"{event.title} {event.description or ''}".casefold()
            rank = 0 if ("morgendac" in text or "afterdac" in text or "international talk" in text) else 1
            return rank, event.start_datetime

        found.sort(key=priority)
        return found


class DagensByggeriSource(BaseEventSource):
    name = "Dagens Byggeri"
    listing_url = "https://dagensbyggeri.dk/arrangementer/"

    async def fetch(self, url: str) -> list[EventCandidate]:
        async with httpx.AsyncClient(
            follow_redirects=True,
            timeout=20,
            headers={"User-Agent": USER_AGENT},
        ) as client:
            response = await client.get(self.listing_url)
            response.raise_for_status()
            soup = BeautifulSoup(response.text, "html.parser")
            links: list[str] = []
            for anchor in soup.find_all("a", href=True):
                href = urljoin(self.listing_url, anchor["href"])
                parsed = urlparse(href)
                if parsed.netloc.endswith("dagensbyggeri.dk") and "/arrangementer/" in parsed.path and parsed.path.rstrip("/") != "/arrangementer":
                    clean = href.split("#", 1)[0]
                    if clean not in links:
                        links.append(clean)
            links = links[:30]

            async def parse_detail(detail_url: str) -> EventCandidate | None:
                try:
                    detail = await client.get(detail_url)
                    detail.raise_for_status()
                except httpx.HTTPError:
                    return None
                page = BeautifulSoup(detail.text, "html.parser")
                h1 = page.find("h1")
                if not h1:
                    return None
                title = h1.get_text(" ", strip=True)
                main = page.find("main") or page.find("article") or page
                text = main.get_text(" ", strip=True)
                start = _parse_danish_date(text)
                if not start or start < datetime.now(timezone.utc):
                    return None
                description_tag = page.find("meta", attrs={"name": "description"})
                description = description_tag.get("content") if description_tag else None
                image_tag = page.find("meta", attrs={"property": "og:image"})
                image_url = image_tag.get("content") if image_tag else None
                city = "Copenhagen" if "københavn" in text.casefold() or "copenhagen" in text.casefold() else "Denmark"
                return EventCandidate(
                    title=title,
                    description=description,
                    start_datetime=start,
                    city=city,
                    registration_url=detail_url,
                    source_url=detail_url,
                    source_name=self.name,
                    image_url=image_url,
                    external_id=detail_url,
                )

            results = await asyncio.gather(*(parse_detail(link) for link in links))
        return [item for item in results if item is not None]


class RoyalDanishAcademySource(BaseEventSource):
    name = "The Royal Danish Academy"
    public_lectures_url = (
        "https://adk.elsevierpure.com/da/organisations/"
        "det-kongelige-akademi-arkitektur-design-konservering/activities/"
        "?type=%2Fdk%2Fatira%2Fpure%2Factivity%2Factivitytypes%2Ftalk%2Fpubliclecture"
    )

    async def fetch(self, url: str) -> list[EventCandidate]:
        async with httpx.AsyncClient(
            follow_redirects=True,
            timeout=25,
            headers={"User-Agent": USER_AGENT},
        ) as client:
            response = await client.get(self.public_lectures_url)
            response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")
        now = datetime.now(timezone.utc)
        found: list[EventCandidate] = []
        seen: set[str] = set()

        for container in soup.find_all(["li", "div", "article"]):
            text = container.get_text(" ", strip=True)
            start = _parse_danish_date(text, now=now)
            if not start or start < now:
                continue
            anchor = container.find("a", href=True)
            if not anchor:
                continue
            title = anchor.get_text(" ", strip=True)
            if not title or len(title) < 4:
                continue
            detail_url = urljoin(self.public_lectures_url, anchor["href"])
            if detail_url in seen:
                continue
            seen.add(detail_url)
            found.append(
                EventCandidate(
                    title=title,
                    description=text[:600],
                    start_datetime=start,
                    city="Copenhagen",
                    venue_name="The Royal Danish Academy",
                    address="Philip de Langes Allé 10, 1435 København K",
                    registration_url=detail_url,
                    source_url=detail_url,
                    source_name=self.name,
                    external_id=detail_url,
                )
            )

        found.sort(key=lambda item: item.start_datetime)
        return found[:50]


def parser_for_url(url: str, source_type: str | None = None) -> BaseEventSource:
    host = urlparse(url).netloc.casefold().removeprefix("www.")
    if host.endswith("dagensbyggeri.dk"):
        return DagensByggeriSource()
    if host == "kglakademi.dk" or host.endswith(".kglakademi.dk"):
        return RoyalDanishAcademySource()
    if host.endswith("dac.dk"):
        return DACSource()
    return GenericJsonLdSource()
