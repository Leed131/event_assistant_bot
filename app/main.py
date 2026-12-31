import logging
import time

from sqlalchemy import text
from telegram.ext import Application

from app.bot import register_handlers
from app.config import settings
from app.db import engine, init_db
from app.services import refresh_ai_discovery, refresh_curated_sources, send_due_reminders

POLLING_LOCK_ID = 918273645
LOCK_RETRY_SECONDS = 5


async def scrape_job(context):
    # Cheap deterministic parsers can run frequently.
    await refresh_curated_sources(context.bot)


async def ai_discovery_job(context):
    # The scheduler wakes up on the lightweight scrape cadence, but the service
    # uses a persistent PostgreSQL timestamp and only runs Brave-based discovery
    # once per AI_DISCOVERY_INTERVAL_DAYS (default: 7). OpenAI is only a parsing
    # fallback for a small fetched evidence set; it does not browse the web.
    await refresh_ai_discovery(context.bot)


async def reminder_job(context):
    await send_due_reminders(context.bot)


def wait_for_polling_lock(logger):
    """Hold a PostgreSQL advisory lock for the lifetime of this process.

    Render may briefly overlap the old and new worker during a deploy. Instead
    of exiting and getting restarted in a loop, the new worker stays alive and
    waits until the old worker releases the lock. This prevents Telegram
    getUpdates 409 conflicts while still allowing a clean handover.
    """
    connection = engine.connect()
    while True:
        acquired = connection.execute(
            text("SELECT pg_try_advisory_lock(:lock_id)"),
            {"lock_id": POLLING_LOCK_ID},
        ).scalar()
        if acquired:
            return connection
        logger.info(
            "Another Event Assistant instance still owns the Telegram polling lock; "
            "waiting %s seconds for deploy handover.",
            LOCK_RETRY_SECONDS,
        )
        time.sleep(LOCK_RETRY_SECONDS)


def set_up_logging(level: str) -> None:
    """Write what the bot does, but never its key.

    Telegram takes the key as a part of the address, and httpx writes the
    address of every request. The bot asks every ten seconds, so the key stood
    in the log thousands of times a day.
    """
    logging.basicConfig(level=getattr(logging, level.upper(), logging.INFO))
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)


def main() -> None:
    set_up_logging(settings.log_level)
    logger = logging.getLogger(__name__)

    if not settings.telegram_bot_token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is required for the Telegram worker")

    init_db()
    lock_connection = wait_for_polling_lock(logger)
    logger.info("Telegram polling lock acquired; starting bot.")

    app = Application.builder().token(settings.telegram_bot_token).build()
    register_handlers(app)
    app.job_queue.run_repeating(
        scrape_job,
        interval=settings.scrape_interval_hours * 3600,
        first=10,
    )
    app.job_queue.run_repeating(
        ai_discovery_job,
        interval=settings.scrape_interval_hours * 3600,
        first=60,
    )
    app.job_queue.run_repeating(reminder_job, interval=3600, first=30)

    try:
        app.run_polling(drop_pending_updates=False)
    finally:
        try:
            lock_connection.execute(
                text("SELECT pg_advisory_unlock(:lock_id)"),
                {"lock_id": POLLING_LOCK_ID},
            )
        finally:
            lock_connection.close()


if __name__ == "__main__":
    main()
