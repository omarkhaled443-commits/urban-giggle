from types import SimpleNamespace as Obj

from assistant.store import Store
from tools.make_topics import TOPICS, make

CHAT, REUSE, OLD = -100, {3: 25, 4: 14}, {10: "Site", 11: "HSE"}


class FakeBot:
    id, username = 9, "b"

    def __init__(self, rights):
        self.rights, self.calls = rights, []

    async def get_chat(self, chat_id):
        return Obj(title="G")

    async def get_chat_member(self, chat_id, user_id):
        return Obj(**dict.fromkeys(self.rights, True))

    async def create_forum_topic(self, chat_id, name):
        self.calls.append(name)
        return Obj(message_thread_id=100 + len(self.calls))

    async def edit_forum_topic(self, chat_id, thread, name):
        self.calls.append(name)

    async def delete_forum_topic(self, chat_id, thread):
        self.calls.append(thread)


async def test_topics_are_made_once_with_the_first_on_top(tmp_path):
    record, store = str(tmp_path / "t.json"), Store(":memory:")
    assert not await make(FakeBot([]), store, record, CHAT, REUSE, OLD, False)
    assert store.is_active(str(CHAT))
    bot = FakeBot(["can_manage_topics"])
    for _ in range(2):
        assert await make(bot, store, record, CHAT, REUSE, OLD, False)
    assert bot.calls == TOPICS[::-1]
    assert store.topic(str(CHAT), 25) == "3. Impediments Log" and store.topic(str(CHAT), 11) == "HSE"
    assert not await make(bot, store, record, CHAT, REUSE, OLD, True)  # needs the right to delete
    bot = FakeBot(["can_manage_topics", "can_delete_messages"])
    assert await make(bot, store, record, CHAT, REUSE, OLD, True)
    assert bot.calls == list(OLD)
