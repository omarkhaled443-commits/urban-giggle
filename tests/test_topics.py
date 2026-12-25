from types import SimpleNamespace as Obj

from assistant.store import Store
from tools.make_topics import CHAT, OLD, TOPICS, make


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
    assert not await make(FakeBot([]), store, record, False)
    assert store.is_active(str(CHAT))
    bot = FakeBot(["can_manage_topics"])
    assert await make(bot, store, record, False) and await make(bot, store, record, False)
    assert bot.calls == [name for name, _ in reversed(TOPICS)]
    assert store.topic(str(CHAT), 25) == "3. Impediments Log" and store.topic(str(CHAT), 11) == "HSE"
    assert not await make(bot, store, record, True)  # needs the right to delete
    bot = FakeBot(["can_manage_topics", "can_delete_messages"])
    assert await make(bot, store, record, True)
    assert bot.calls == list(OLD)
