"""The weekly follow-up report: on request, for one chat, and on a schedule."""

import json
from dataclasses import replace
from datetime import datetime, time
from zoneinfo import ZoneInfo

import pytest
from telegram.ext import Application
from test_bot import OTHER, OWNER, bot, say  # noqa: F401 (bot is a fixture)

from assistant.bot import Assistant
from assistant.config import weekly

CAIRO = ZoneInfo("Africa/Cairo")


def command(text):
    return {"text": text, "entities": [{"type": "bot_command", "offset": 0, "length": 7}]}


async def test_weekly_command(bot):  # noqa: F811
    await bot.message(**command("/weekly"), sender=OTHER)
    assert not bot.claude.requests

    bot.claude.script = [say("Report"), say("Site report")]
    await bot.message(**command("/weekly"))
    await bot.message(**command("/weekly Site Team"))
    asked = [json.dumps(body["messages"][-1]) for body, _ in bot.claude.requests]
    assert "weekly project follow-up report" in asked[0] and "Cover only" not in asked[0]
    assert "Cover only this chat or project: Site Team" in asked[1]
    assert bot.telegram.sent() == ["Report", "Site report"]


async def test_weekly_schedule_runs_on_the_chosen_day(bot):  # noqa: F811
    config = replace(bot.assistant.config, weekly_time=weekly("sun-08:00", CAIRO))
    app = Application.builder().token("1:x").build()
    Assistant(config, bot.store, bot.assistant.brain).register(app)
    job = next(j for j in app.job_queue.jobs() if j.name == "weekly_report")
    now = datetime(2027, 1, 2, 12, tzinfo=CAIRO)  # a Saturday
    first = job.job.trigger.get_next_fire_time(None, now)
    assert first == datetime(2027, 1, 3, 8, tzinfo=CAIRO)
    assert job.job.trigger.get_next_fire_time(first, first.replace(minute=1)) == datetime(2027, 1, 10, 8, tzinfo=CAIRO)


def test_weekly_setting():
    assert weekly("", CAIRO) is None
    assert weekly("Saturday-17:30", CAIRO) == (6, time(17, 30, tzinfo=CAIRO))
    for wrong in ("08:00", "sun", "xyz-08:00", "sun-25:00"):
        with pytest.raises(SystemExit):
            weekly(wrong, CAIRO)
