"""Set up the Agile topics in a Telegram group and connect the group to the assistant.

Runs inside the bot's container, next to the running bot:
  sudo docker compose exec -T assistant python - CHAT_ID [options] < tools/make_topics.py
  --reuse 3=25          turn existing topic 25 into new topic number 3, keeping its messages
  --old '10=Site:523'   an earlier topic, its name and icon id; put back if it was deleted
  --delete-old          delete the topics given with --old, and all their messages
Safe to run again: topics that are still there are kept. Messages in a deleted topic cannot be restored.
"""

import argparse
import asyncio
import json
import os

from telegram import Bot
from telegram.error import BadRequest, TelegramError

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


def is_gone(error: TelegramError) -> bool:
    reason = error.message.lower().replace("_", " ")
    return any(sign in reason for sign in ("id invalid", "thread not found", "topic not found", "topic deleted"))


async def ensure(bot: Bot, chat_id: int, thread: int | None, name: str, icon: str = "") -> tuple[int, str]:
    """Give the topic this name, or create it if it is new or was deleted."""
    if thread:
        try:
            await bot.edit_forum_topic(chat_id, thread, name=name)
            return thread, "Kept"
        except TelegramError as error:
            if "not modified" in error.message.lower().replace("_", " "):
                return thread, "Kept"
            if not is_gone(error):
                raise
    try:
        topic = await bot.create_forum_topic(chat_id, name, icon_custom_emoji_id=icon or None)
    except BadRequest:
        if not icon:
            raise
        topic = await bot.create_forum_topic(chat_id, name)  # bots may not use every icon
    return topic.message_thread_id, "Created"


async def make(
    bot: Bot,
    store: Store,
    record: str,
    chat_id: int,
    reuse: dict[int, int],
    old: dict[int, tuple[str, str]],
    delete_old: bool,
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
    for thread, (name, icon) in () if delete_old else old.items():
        key = f"old {thread}"
        current = finished.get(key, thread)
        current, verb = await ensure(bot, chat_id, current, name, icon)
        note(key, current)
        store.save_topic(str(chat_id), current, name)
        print(f"  {'Put back' if verb == 'Created' else verb}: {name}")
    # Telegram lists the latest topic first, so go backwards to end with number 1 on top.
    for number, name in reversed(list(enumerate(TOPICS, 1))):
        thread, verb = await ensure(bot, chat_id, finished.get(name) or reuse.get(number), name)
        note(name, thread)
        store.save_topic(str(chat_id), thread, name)
        print(f"  {verb}: {name}")
    # Only once the new set is complete.
    for thread, (name, _) in old.items() if delete_old else ():
        try:
            await bot.delete_forum_topic(chat_id, finished.get(f"old {thread}", thread))
            print(f"  Deleted: {name}")
        except TelegramError as error:
            if is_gone(error):
                print(f"  Already deleted: {name}")
            else:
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
    old = {}
    for pair in args.old:
        thread, _, rest = pair.partition("=")
        name, _, icon = rest.partition(":")
        old[int(thread)] = (name, icon)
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
