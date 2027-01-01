"""What /forget removes, who can read the database file, and how much one search returns."""

import os
import time

from test_bot import GROUP, OTHER, OWNER, PRIVATE, bot, call, say  # noqa: F401 (bot is a fixture)

from assistant.brain import RESULT_LIMIT
from assistant.store import Store



async def test_forget_also_removes_drafts_and_the_conversation(bot):  # noqa: F811
    await bot.join(OWNER)
    await bot.message("The budget is 5 million", chat=GROUP, sender=OTHER)
    bot.store.save_chat("-200", "telegram", "Other")
    bot.store.add_draft("-200", "Unrelated")
    bot.claude.script = [
        call("draft_message", chat_id="-100", text="Budget: 5 million"),
        say("The budget is 5 million."),
    ]
    await bot.message("What is the budget?")
    assert bot.store.history()

    entities = [{"type": "bot_command", "offset": 0, "length": 7}]
    await bot.message("/forget Site Team", entities=entities)

    assert bot.store.find_messages()[1] == 0
    assert bot.store.history() == []
    drafts = bot.store.db.execute("SELECT text, status FROM drafts ORDER BY id").fetchall()
    assert [tuple(d) for d in drafts] == [("Unrelated", "pending"), ("", "deleted")]
    assert "conversation" in bot.telegram.sent()[-1]
    assert bot.store.is_active("-100")  # the live group stays connected

    # The deleted draft's Send button, still on screen, sends nothing, even after a newer draft.
    bot.store.add_draft("-200", "Newer")
    button = {"message_id": 5, "date": int(time.time()), "chat": PRIVATE}
    query = {"id": "q", "from": OWNER, "chat_instance": "c", "data": "send:2", "message": button}
    await bot.update(callback_query=query)
    assert not bot.telegram.sent(-100) and not bot.telegram.sent(-200)


def test_forgotten_text_leaves_no_trace_in_the_files(tmp_path):
    store = Store(str(tmp_path / "a.db"))
    store.save_chat("1", "whatsapp", "Chat")
    store.add_messages("1", [("m", 1, "Ahmed", "zebra-secret")])
    store.forget_chat("1")
    assert not any(b"zebra-secret" in file.read_bytes() for file in tmp_path.iterdir())


def test_only_the_owner_of_the_files_can_read_them(tmp_path):
    old = tmp_path / "old.db"
    old.touch()
    old.chmod(0o644)  # made by an earlier version
    new = tmp_path / "data" / "new.db"
    mask = os.umask(0o022)
    try:
        stores = [Store(str(old)), Store(str(new))]
        for store in stores:
            store.save_chat("1", "whatsapp", "Chat")
    finally:
        os.umask(mask)
    files = [*tmp_path.glob("old.db*"), *new.parent.iterdir()]
    assert len(files) == 6  # each database with its -wal and -shm
    assert {file.stat().st_mode & 0o777 for file in files} == {0o600}
    assert new.parent.stat().st_mode & 0o777 == 0o700


async def test_long_results_are_cut_and_can_be_continued(bot):  # noqa: F811
    bot.store.save_chat("1", "whatsapp", "Chat")
    now = int(time.time())
    bot.store.add_messages("1", [(str(i), now + i, "Ahmed", "x" * 3000) for i in range(300)])
    brain, seen, before = bot.assistant.brain, [], None
    while True:
        rows, total = bot.store.find_messages(before_id=before, limit=300)
        text = brain._format(rows, total)
        assert len(text) < RESULT_LIMIT + 500
        ids = [int(line[1:].split()[0]) for line in text.splitlines() if line.startswith("#") and line[1] != "#"]
        seen = ids + seen
        if "before_message_id=" not in text:
            break
        before = int(text.split("before_message_id=")[1].split(".")[0])
    assert seen == sorted(set(seen)) and len(seen) == 300
