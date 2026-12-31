"""The time of an event, on its way in and on its way out.

A page writes what the clock in Copenhagen shows. The database keeps the moment, in UTC.
On the card and in a calendar a person reads the clock in Copenhagen again.
"""
from datetime import datetime
from zoneinfo import ZoneInfo

from dateutil import parser as date_parser

COPENHAGEN_TZ = ZoneInfo("Europe/Copenhagen")
# "The page names a day and no hour." The last minute of the day stands for it: the event stays
# in the lists until its day is over, and nobody reads an hour that nobody wrote.
NO_HOUR = (23, 59)


def with_zone(value: datetime) -> datetime:
    """A page that names no time zone means the clock in Copenhagen."""
    return value if value.tzinfo else value.replace(tzinfo=COPENHAGEN_TZ)


def day_only(value: datetime) -> datetime:
    """This day in Copenhagen, the hour is not known."""
    hour, minute = NO_HOUR
    return datetime(value.year, value.month, value.day, hour, minute, tzinfo=COPENHAGEN_TZ)


def local(value: datetime) -> datetime:
    """What the clock in Copenhagen shows. A value without a zone is already that."""
    return value.astimezone(COPENHAGEN_TZ) if value.tzinfo else value


def hour_is_known(value: datetime) -> bool:
    return (local(value).hour, local(value).minute) != NO_HOUR


def _names_no_hour(written: str) -> bool:
    return "T" not in written.upper() and ":" not in written


def read_start(written, *, hour_confirmed: bool = True) -> datetime:
    """The start of an event in ISO form. A start at midnight is a day without an hour too: that is how sites write it."""
    text = str(written or "").strip()
    value = with_zone(date_parser.isoparse(text))
    midnight = (value.hour, value.minute, value.second) == (0, 0, 0)
    return day_only(value) if midnight or not hour_confirmed or _names_no_hour(text) else value


def read_end(written) -> datetime:
    """The end of an event in ISO form. Here midnight can be a real hour: a party ends at 00:00."""
    text = str(written or "").strip()
    value = with_zone(date_parser.isoparse(text))
    return day_only(value) if _names_no_hour(text) else value
