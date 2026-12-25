from types import SimpleNamespace as Obj

from tools.make_topics import TOPICS, make


class FakeBot:
    id, username = 9, "b"

    def __init__(self, allowed):
        self.allowed, self.made = allowed, []

    async def get_chat(self, chat_id):
        return Obj(title="G", is_forum=True)

    async def get_chat_member(self, chat_id, user_id):
        return Obj(can_manage_topics=self.allowed)

    async def create_forum_topic(self, chat_id, name):
        self.made.append(name)
        return Obj(message_thread_id=len(self.made))


async def test_topics_are_made_once_with_the_first_on_top(tmp_path):
    record = str(tmp_path / "t.json")
    assert not await make(FakeBot(False), -1, record)
    bot = FakeBot(True)
    assert await make(bot, -1, record) and await make(bot, -1, record)
    assert bot.made == TOPICS[::-1]
