from datetime import datetime, timedelta, timezone

import pytest

from app.local_time import day_only, hour_is_known, local, read_end, read_start, with_zone
from app.services import _reminder_due


def shown(value: datetime) -> str:
    return f"{local(value):%Y-%m-%d %H:%M}" if hour_is_known(value) else f"{local(value):%Y-%m-%d}"


@pytest.mark.parametrize(
    ("written", "expected"),
    [
        ("2027-01-15T19:00:00", "2027-01-15 19:00"),  # a page that names no zone means Copenhagen
        ("2027-06-15T19:00:00", "2027-06-15 19:00"),
        ("2027-01-15T19:00:00+01:00", "2027-01-15 19:00"),
        ("2027-06-15T17:00:00Z", "2027-06-15 19:00"),
        ("2027-01-15T19:00:00-05:00", "2027-01-16 01:00"),  # a talk in New York
        (" 2027-01-15T19:00 ", "2027-01-15 19:00"),
        ("2027-03-05", "2027-03-05"),
        ("20270305", "2027-03-05"),
        ("2027-03-05T00:00:00", "2027-03-05"),  # the way calendars write a whole day
        ("2027-03-05T00:00:00+01:00", "2027-03-05"),
        ("2027-03-05T00:00:00.000Z", "2027-03-05"),
    ],
)
def test_start_is_read_as_the_clock_in_copenhagen(written, expected):
    value = read_start(written)
    assert value.tzinfo is not None
    assert shown(value) == expected
    # PostgreSQL gives the same moment back in UTC.
    assert shown(value.astimezone(timezone.utc)) == expected


def test_a_value_without_a_zone_is_already_the_clock_in_copenhagen():
    assert local(datetime(2027, 1, 15, 19)) == datetime(2027, 1, 15, 19)


def test_an_hour_that_nobody_confirmed_is_not_an_hour():
    assert shown(read_start("2027-03-05T18:00:00+01:00", hour_confirmed=False)) == "2027-03-05"


def test_midnight_is_an_hour_at_the_end():
    assert shown(read_end("2027-03-06T00:00:00+01:00")) == "2027-03-06 00:00"
    assert shown(read_end("2027-03-07")) == "2027-03-07"


@pytest.mark.parametrize("written", [None, "", "next spring", 5])
def test_what_is_no_date_is_refused(written):
    with pytest.raises(ValueError):
        read_start(written)


def test_a_day_without_an_hour_lasts_until_its_end():
    day = day_only(datetime(2027, 3, 5))
    assert day > with_zone(datetime(2027, 3, 5, 21))
    assert day < with_zone(datetime(2027, 3, 6))


def test_a_reminder_comes_by_day():
    assert _reminder_due(with_zone(datetime(2027, 3, 5, 19)), 7) == with_zone(datetime(2027, 2, 26, 19))
    stored = day_only(datetime(2027, 3, 5)).astimezone(timezone.utc)
    assert _reminder_due(stored, 7) == with_zone(datetime(2027, 2, 26, 12))
    assert _reminder_due(stored, 7) - datetime(2027, 2, 26, tzinfo=timezone.utc) == timedelta(hours=11)
