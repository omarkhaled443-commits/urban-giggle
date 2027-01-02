"""Settings, read from environment variables (or a .env file)."""

import os
from dataclasses import dataclass
from datetime import time
from zoneinfo import ZoneInfo

from dotenv import load_dotenv


@dataclass(frozen=True)
class Config:
    telegram_token: str
    owner_id: int | None  # None until the owner has paired with the bot
    tz: ZoneInfo
    db_path: str
    model: str
    owner_context: str
    digest_time: time | None
    pair_code: str = ""
    relay_url: str = ""
    weekly_time: tuple[int, time] | None = None  # day of the week, 0 for Sunday, and time


DAYS = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")


def weekly(text: str, tz: ZoneInfo) -> tuple[int, time] | None:
    """Read a day and time such as sun-08:00."""
    if not text:
        return None
    day, _, clock = text.lower().partition("-")
    try:
        return DAYS.index(day[:3]), time.fromisoformat(clock).replace(tzinfo=tz)
    except ValueError:
        raise SystemExit(f"WEEKLY_REPORT is {text}. Write a day and a time, such as sun-08:00.") from None


def load() -> Config:
    load_dotenv()
    env = lambda key, default="": os.environ.get(key, "").strip() or default
    token = env("TELEGRAM_BOT_TOKEN")
    if not token:
        raise SystemExit("TELEGRAM_BOT_TOKEN is not set. See README.md.")
    tz = ZoneInfo(env("TIMEZONE", "Africa/Cairo"))
    owner = env("OWNER_ID")
    digest = env("DAILY_DIGEST")
    return Config(
        telegram_token=token,
        owner_id=int(owner) if owner else None,
        tz=tz,
        db_path=env("DB_PATH", "data/assistant.db"),
        model=env("CLAUDE_MODEL", "claude-opus-5-6"),
        owner_context=env("OWNER_CONTEXT"),
        digest_time=time.fromisoformat(digest).replace(tzinfo=tz) if digest else None,
        pair_code=env("PAIR_CODE"),
        relay_url=env("RELAY_URL"),
        weekly_time=weekly(env("WEEKLY_REPORT"), tz),
    )
