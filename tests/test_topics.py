from types import SimpleNamespace as Obj

from telegram.error import BadRequest

from assistant.store import Store
from tools.make_topics import TOPICS, make

CHAT, REUSE = -100, {3: 25, 4: 14}
OLD = {10: ("Site", "523"), 11: ("HSE", ""), 12: ("Stores", "999")}


class FakeBot:
    id, username = 9, "b"

    def __init__(self, *rights):
        self.rights, self.topics, self.made = rights, {10: "Site", 14: "IR", 25: "Impediments"}, []

    async def get_chat(self, chat_id):
        return Obj(title="G")

    async def get_chat_member(self, chat_id, user_id):
        return Obj(**dict.fromkeys(self.rights, True))

    async def create_forum_topic(self, chat_id, name, icon_custom_emoji_id=None):
        if icon_custom_emoji_id == "999":
            raise BadRequest("Invalid custom emoji")
        self.made.append(name)
        self.topics[100 + len(self.made)] = name
        return Obj(message_thread_id=100 + len(self.made))

    async def edit_forum_topic(self, chat_id, thread, name):
        if thread not in self.topics:
            raise BadRequest("TOPIC_ID_INVALID")
        if self.topics[thread] == name:
            raise BadRequest("TOPIC_NOT_MODIFIED")
        self.topics[thread] = name

    async def delete_forum_topic(self, chat_id, thread):
        if thread not in self.topics:
            raise BadRequest("TOPIC_ID_INVALID")
        del self.topics[thread]


async def test_missing_topics_are_put_back_and_nothing_is_duplicated(tmp_path):
    record, store = str(tmp_path / "t.json"), Store(":memory:")
    assert not await make(FakeBot(), store, record, CHAT, REUSE, OLD, False)
    assert store.is_active(str(CHAT))
    bot = FakeBot("can_manage_topics", "can_delete_messages")
    for _ in range(2):
        assert await make(bot, store, record, CHAT, REUSE, OLD, False)
    # The deleted ones first, then the new set backwards, without the two that were renamed.
    new = [name for name in TOPICS[::-1] if name[0] not in "34"]
    assert bot.made == ["HSE", "Stores", *new]
    assert bot.topics[25] == "3. Impediments Log" and bot.topics[10] == "Site"
    assert store.topic(str(CHAT), 101) == "HSE"
    del bot.topics[25]
    assert await make(bot, store, record, CHAT, REUSE, OLD, False)
    assert bot.made[-1] == "3. Impediments Log"
    for _ in range(2):
        assert await make(bot, store, record, CHAT, REUSE, OLD, True)
    assert sorted(bot.topics.values()) == TOPICS


async def test_replacing_the_old_set_directly(tmp_path):
    bot = FakeBot("can_manage_topics", "can_delete_messages")
    assert await make(bot, Store(":memory:"), str(tmp_path / "t.json"), CHAT, REUSE, OLD, True)
    assert sorted(bot.topics.values()) == TOPICS and "HSE" not in bot.made
