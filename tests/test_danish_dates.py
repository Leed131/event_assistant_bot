from datetime import datetime, timezone

import pytest

from app.local_time import NO_HOUR, local
from app.sources import _parse_danish_date, _time_from_text

NOW = datetime(2026, 12, 28, 13, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Torsdag den 14. januar 2027", "2027-01-14"),
        ("Foredrag 3. marts", "2027-03-03"),
        ("Udstilling 12.–14. januar 2027", "2027-01-12"),
        ("Udstilling 12.-14. januar 2027", "2027-01-12"),
        ("Udstilling 12. - 14. januar 2027", "2027-01-12"),
        ("Udstilling 12-14. januar 2027", "2027-01-12"),
        ("Udstilling 12 - 14 januar 2027", "2027-01-12"),
        ("Den 12. og 14. januar 2027", "2027-01-12"),
        ("Fra den 12. til den 14. januar 2027", "2027-01-12"),
        ("12 til 14 januar 2027", "2027-01-12"),
        ("Fra 30. januar til 2. februar 2027", "2027-01-30"),
        ("Lokale 5 - 12. januar 2027", "2027-01-12"),  # a room and a date
        ("Kl. 17.30–3. marts 2027", "2027-03-03"),  # an hour and a date
        ("Foredrag 28. december kl. 19", "2026-12-28"),  # this evening, not next year
        ("Foredrag 27. december", "2027-12-27"),
        ("Ny bog 8. december 2026", "2026-12-08"),
        ("Ingen dato", None),
        ("Den 31. februar 2027", None),
    ],
)
def test_the_day_in_a_danish_text(text, expected):
    found = _parse_danish_date(text, NOW)
    assert (f"{local(found):%Y-%m-%d}" if found else None) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("kl. 17", (17, 0)),
        ("Kl. 19.30", (19, 30)),
        ("kl 1930", (19, 30)),
        ("klokken 8", (8, 0)),
        ("kl. 10-12", (10, 0)),
        ("At 19:00 International Talk", (19, 0)),
        ("Vi ved, at 50 procent er ny. Kl. 17", (17, 0)),
        ("Look at 3 houses. At 17:00", (17, 0)),
        ("kl. 25", NO_HOUR),
        ("Ingen tid", NO_HOUR),
    ],
)
def test_the_hour_in_a_text(text, expected):
    assert _time_from_text(text) == expected
