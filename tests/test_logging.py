import logging

import httpx
import pytest

from app.main import set_up_logging

KEY = "123456:not-a-real-key"


@pytest.fixture(autouse=True)
def fresh_loggers():
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.NOTSET)
    yield
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.NOTSET)


def ask_telegram() -> None:
    answer = httpx.MockTransport(lambda request: httpx.Response(200, json={"ok": True}))
    with httpx.Client(transport=answer) as client:
        client.post(f"https://api.telegram.org/bot{KEY}/getUpdates")


@pytest.mark.parametrize("level", ["INFO", "DEBUG"])
def test_the_key_of_the_bot_is_not_in_the_log(level, caplog):
    caplog.set_level(level)

    ask_telegram()
    assert KEY in caplog.text  # this is what httpx does when nobody stops it

    caplog.clear()
    set_up_logging(level)
    ask_telegram()
    assert KEY not in caplog.text


def test_the_bot_still_writes_what_it_does(caplog):
    caplog.set_level("INFO")
    set_up_logging("INFO")

    logging.getLogger("app.services").info("Found 3 events")

    assert "Found 3 events" in caplog.text
