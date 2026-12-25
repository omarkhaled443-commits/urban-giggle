"""Set up the Agile topics in a Telegram group and connect the group to the assistant.

Runs inside the bot's container, next to the running bot:
  sudo docker compose exec -T assistant python - CHAT_ID [options] < tools/make_topics.py
  --reuse 3=25          turn existing topic 25 into new topic number 3, keeping its messages
  --old 10=Site_Works   an existing topic and its name, so the assistant knows it
  --delete-old          delete the topics given with --old, and all their messages
Safe to run again: finished steps are skipped.
"""

import argparse
import asyncio
import json
import os

from telegram import Bot
from telegram.error import TelegramError

from assistant.store import Store

TOPICS = [
    "1. Sprint Goal & Look-ahead",
    "2. Daily Stand-up",
    "3. Impediments Log",
    "4. Done / Inspections (IR - WIR)",
    "5. Backlog (RFIs - MIRs - Materials)",
    "6. Review & Retro",
    "7. Decisions Log",
]


async def make(
    bot: Bot, store: Store, record: str, chat_id: int, reuse: dict[int, int], old: dict[int, str], delete_old: bool
) -> bool:
    chat = await bot.get_chat(chat_id)
    print(f"Group: {chat.title}")
    store.save_chat(str(chat_id), "telegram", chat.title)
    print("  Connected to the assistant")
    me = await bot.get_chat_member(chat_id, bot.id)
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
    for number, name in reversed(list(enumerate(TOPICS, 1))):
        existing = reuse.get(number)
        if name in finished:
            print(f"  Already done: {name}")
            continue
        if existing:
            try:
                await bot.edit_forum_topic(chat_id, existing, name=name)
                thread, verb = existing, "Renamed to"
            except TelegramError:  # deleted since
                thread, verb = (await bot.create_forum_topic(chat_id, name)).message_thread_id, "Created"
        else:
            thread, verb = (await bot.create_forum_topic(chat_id, name)).message_thread_id, "Created"
        note(name, thread)
        store.save_topic(str(chat_id), thread, name)
        print(f"  {verb}: {name}")
    for thread, name in old.items():
        if not delete_old:
            store.save_topic(str(chat_id), thread, name)
        elif f"deleted {thread}" not in finished:
            try:
                await bot.delete_forum_topic(chat_id, thread)
                note(f"deleted {thread}", thread)
                print(f"  Deleted: {name}")
            except TelegramError as error:
                ok = False
                print(f"  Could not delete {name}: {error.message}")
    return ok


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("chat_id", type=int)
    parser.add_argument("--reuse", nargs="*", default=[])
    parser.add_argument("--old", nargs="*", default=[])
    parser.add_argument("--delete-old", action="store_true")
    args = parser.parse_args()
    reuse = {int(number): int(thread) for number, thread in (pair.split("=") for pair in args.reuse)}
    old = {int(thread): name.replace("_", " ") for thread, name in (pair.split("=") for pair in args.old)}
    store = Store(os.environ.get("DB_PATH") or "data/assistant.db")
    async with Bot(os.environ["TELEGRAM_BOT_TOKEN"]) as bot:
        done = await make(bot, store, "data/topics.json", args.chat_id, reuse, old, args.delete_old)
        if (await bot.get_webhook_info()).url:
            print("Warning: another service is still receiving this bot's messages.")
            done = False
    print("DONE" if done else "NOT DONE")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except TelegramError as error:
        raise SystemExit(f"Telegram said: {error.message}") from None
