"""Create the Agile topics in a Telegram forum group. Existing topics are not touched.

Runs inside the bot's container, next to the running bot:
  sudo docker compose exec -T assistant python - CHAT_ID < tools/make_topics.py
Safe to run again: topics it already made are skipped.
"""

import asyncio
import json
import os
import sys

from telegram import Bot
from telegram.error import TelegramError

TOPICS = [
    "1. Sprint Goal & Look-ahead",
    "2. Daily Stand-up",
    "3. Impediments Log",
    "4. Done / Inspections (IR - WIR)",
    "5. Backlog (RFIs - MIRs - Materials)",
    "6. Review & Retro",
    "7. Decisions Log",
]


async def make(bot: Bot, chat_id: int, record: str) -> bool:
    chat = await bot.get_chat(chat_id)
    print(f"Group: {chat.title}")
    if not chat.is_forum:
        print("Topics are turned off in this group. Turn them on in the group settings.")
        return False
    me = await bot.get_chat_member(chat_id, bot.id)
    if not getattr(me, "can_manage_topics", False):
        print(f"@{bot.username} needs permission: make it an admin with Manage Topics, then run this again.")
        return False
    made = {}
    if os.path.exists(record):
        with open(record) as file:
            made = json.load(file)
    mine = made.setdefault(str(chat_id), {})
    # Telegram lists the newest topic first, so go backwards to end with number 1 on top.
    for name in reversed(TOPICS):
        if name in mine:
            print(f"  Already there: {name}")
            continue
        mine[name] = (await bot.create_forum_topic(chat_id, name)).message_thread_id
        with open(record, "w") as file:
            json.dump(made, file)
        print(f"  Created: {name}")
    return True


async def main() -> None:
    async with Bot(os.environ["TELEGRAM_BOT_TOKEN"]) as bot:
        done = await make(bot, int(sys.argv[1]), "data/topics.json")
        other = (await bot.get_webhook_info()).url
        print(f"Another service is receiving this bot's messages: {'yes' if other else 'no'}")
    print("DONE" if done else "NOT DONE")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except TelegramError as error:
        raise SystemExit(f"Telegram said: {error.message}") from None
