"""Set up the Agile topics in the MVG-Engineering group and connect the group to the assistant.

Runs inside the bot's container, next to the running bot:
  sudo docker compose exec -T assistant python - [--delete-old] < tools/make_topics.py
Two existing topics become part of the new set. The others stay unless --delete-old is given.
Safe to run again: finished steps are skipped.
"""

import asyncio
import json
import os
import sys

from telegram import Bot
from telegram.error import TelegramError

from assistant.store import Store

CHAT = -1005740096733
# Name, and the existing topic to rename instead of making a new one.
TOPICS = [
    ("1. Sprint Goal & Look-ahead", None),
    ("2. Daily Stand-up", None),
    ("3. Impediments Log", 25),  # was Impediments
    ("4. Done / Inspections (IR - WIR)", 14),  # was IR / QC
    ("5. Backlog (RFIs - MIRs - Materials)", None),
    ("6. Review & Retro", None),
    ("7. Decisions Log", None),
]
OLD = {
    10: "Manpower & Attendance",
    2: "Technical Office",
    8: "SITE",
    11: "HSE",
    27: "DR Internal",
    29: "Progress Photos",
    31: "Stores & Equipment",
    6: "DC NOTES",
}


async def make(bot: Bot, store: Store, record: str, delete_old: bool) -> bool:
    chat = await bot.get_chat(CHAT)
    print(f"Group: {chat.title}")
    store.save_chat(str(CHAT), "telegram", chat.title)
    print("  Connected to the assistant")
    me = await bot.get_chat_member(CHAT, bot.id)
    needed = {"can_manage_topics": "Manage Topics"}
    if delete_old:
        needed["can_delete_messages"] = "Delete Messages"
    missing = [label for right, label in needed.items() if not getattr(me, right, False)]
    if missing:
        print(f"Make @{bot.username} an admin with {' and '.join(missing)}, then run this again.")
        return False
    finished = {}
    if os.path.exists(record):
        with open(record) as file:
            finished = json.load(file)

    def note(name: str, thread: int) -> None:
        finished[name] = thread
        with open(record, "w") as file:
            json.dump(finished, file)

    ok = True
    # Telegram lists the latest topic first, so go backwards to end with number 1 on top.
    for name, existing in reversed(TOPICS):
        if name in finished:
            print(f"  Already done: {name}")
            continue
        if existing:
            try:
                await bot.edit_forum_topic(CHAT, existing, name=name)
                thread, verb = existing, "Renamed to"
            except TelegramError:  # deleted since
                thread, verb = (await bot.create_forum_topic(CHAT, name)).message_thread_id, "Created"
        else:
            thread, verb = (await bot.create_forum_topic(CHAT, name)).message_thread_id, "Created"
        note(name, thread)
        store.save_topic(str(CHAT), thread, name)
        print(f"  {verb}: {name}")
    for thread, name in OLD.items():
        if not delete_old:
            store.save_topic(str(CHAT), thread, name)
        elif f"deleted {thread}" not in finished:
            try:
                await bot.delete_forum_topic(CHAT, thread)
                note(f"deleted {thread}", thread)
                print(f"  Deleted: {name}")
            except TelegramError as error:
                ok = False
                print(f"  Could not delete {name}: {error.message}")
    return ok


async def main() -> None:
    store = Store(os.environ.get("DB_PATH") or "data/assistant.db")
    async with Bot(os.environ["TELEGRAM_BOT_TOKEN"]) as bot:
        done = await make(bot, store, "data/topics.json", "--delete-old" in sys.argv)
        if (await bot.get_webhook_info()).url:
            print("Warning: another service is still receiving this bot's messages.")
            done = False
    print("DONE" if done else "NOT DONE")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except TelegramError as error:
        raise SystemExit(f"Telegram said: {error.message}") from None
