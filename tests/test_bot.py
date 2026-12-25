"""Runs real Telegram updates through the bot, with Telegram and Claude faked at the HTTP level."""

import asyncio
import json
import time
from dataclasses import replace
from zoneinfo import ZoneInfo

import anthropic
import httpx
import httpx2
import pytest
from telegram import Update
from telegram.ext import Application
from telegram.request import BaseRequest

from assistant.bot import Assistant, Pairing, split_text
from assistant.brain import Brain
from assistant.config import Config
from assistant.store import FORWARDED, Store

OWNER = {"id": 1, "is_bot": False, "first_name": "Owner"}
OTHER = {"id": 2, "is_bot": False, "first_name": "Ahmed"}
BOT = {
    "id": 99,
    "is_bot": True,
    "first_name": "Bot",
    "username": "test_bot",
    "can_read_all_group_messages": True,
}
GROUP = {"id": -100, "type": "supergroup", "title": "Site Team"}
PRIVATE = {"id": 1, "type": "private", "first_name": "Owner"}


class FakeTelegram(BaseRequest):
    read_timeout = 1

    def __init__(self):
        self.calls, self.files, self.next_id = [], {}, 1000

    async def initialize(self): ...
    async def shutdown(self): ...

    async def do_request(self, url, method, request_data=None, **_):
        name = url.rsplit("/", 1)[-1]
        if "/file/" in url:
            return 200, self.files[name]
        params = request_data.parameters if request_data else {}
        self.calls.append((name, params))
        self.next_id += 1
        result = True
        if name == "getMe":
            result = BOT
        elif name == "getFile":
            result = {"file_id": params["file_id"], "file_unique_id": "u", "file_path": params["file_id"]}
        elif name in ("sendMessage", "editMessageText"):
            result = {
                "message_id": self.next_id,
                "date": int(time.time()),
                "chat": PRIVATE,
                "text": params["text"],
            }
        return 200, json.dumps({"ok": True, "result": result}).encode()

    def sent(self, chat=1):
        return [p["text"] for n, p in self.calls if n == "sendMessage" and p["chat_id"] == chat]


class FakeClaude:
    """Replies with each scripted list of content blocks in turn."""

    def __init__(self):
        self.script, self.requests = [], []

    def __call__(self, request):
        self.requests.append((json.loads(request.content), dict(request.headers)))
        content = self.script.pop(0)
        stop = "tool_use" if any(b["type"] == "tool_use" for b in content) else "end_turn"
        return httpx2.Response(200, json={
            "id": "msg", "type": "message", "role": "assistant", "model": "claude-opus-5-6",
            "content": content, "stop_reason": stop, "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1},
        })  # fmt: skip


def say(text):
    return [{"type": "text", "text": text}]


def call(name, **tool_input):
    return [{"type": "tool_use", "id": f"toolu_{name}", "name": name, "input": tool_input}]


class Harness:
    def __init__(self, app, telegram, claude, store, assistant):
        self.app, self.telegram, self.claude = app, telegram, claude
        self.store, self.assistant, self.update_id = store, assistant, 0

    async def update(self, **data):
        self.update_id += 1
        await self.app.process_update(Update.de_json({"update_id": self.update_id, **data}, self.app.bot))
        others = asyncio.all_tasks() - {asyncio.current_task()}
        handlers = [t for t in others if "process_update" in t.get_name()]
        await asyncio.gather(*handlers)

    async def message(self, text=None, chat=PRIVATE, sender=OWNER, kind="message", **extra):
        self.telegram.next_id += 1
        msg = {
            "message_id": self.telegram.next_id,
            "date": int(time.time()),
            "chat": chat,
            "from": sender,
            **extra,
        }
        if text is not None:
            msg["text"] = text
            if text.startswith("/"):
                msg["entities"] = [{"type": "bot_command", "offset": 0, "length": len(text.split()[0])}]
        await self.update(**{kind: msg})
        return msg

    async def join(self, by, chat=GROUP):
        member = lambda status: {"user": BOT, "status": status}
        await self.update(my_chat_member={
            "chat": chat, "from": by, "date": int(time.time()),
            "old_chat_member": {**member("left")}, "new_chat_member": member("member"),
        })  # fmt: skip


@pytest.fixture
async def bot(tmp_path):
    config = Config("1:x", 1, ZoneInfo("Africa/Cairo"), str(tmp_path / "t.db"), "claude-opus-5-6", "", None)
    store, telegram, claude = Store(config.db_path), FakeTelegram(), FakeClaude()
    client = anthropic.AsyncAnthropic(
        api_key="test", max_retries=0,
        http_client=anthropic.DefaultAsyncHttpxClient(transport=httpx2.MockTransport(claude)),
    )  # fmt: skip
    assistant = Assistant(config, store, Brain(config, store, client))
    app = Application.builder().token("1:x").request(telegram).get_updates_request(FakeTelegram()).build()
    assistant.register(app)
    async with app:
        yield Harness(app, telegram, claude, store, assistant)


async def test_group_is_recorded_and_searchable(bot):
    await bot.join(OWNER)
    msg = await bot.message("استلام الأعمال يوم الخميس", GROUP, OTHER)
    await bot.update(
        edited_message={**msg, "edit_date": int(time.time()), "text": "استلام الأعمال يوم الأحد"}
    )
    rows, total = bot.store.find_messages(query="الاعمال الاحد", sender="ahm")
    assert total == 1 and rows[0]["title"] == "Site Team"

    bot.claude.script = [call("read_messages", query="استلام", since="2020-01-01"), say("Sunday, per Ahmed.")]
    await bot.message("When is the handover?")
    assert bot.telegram.sent()[-1] == "Sunday, per Ahmed."
    first, second = (body for body, _ in bot.claude.requests)
    assert "يوم الأحد" in json.dumps(second["messages"][-1], ensure_ascii=False)
    assert first["fallbacks"] == "default" and "thread" not in first
    assert "server-side-fallback-2026-07-01" in bot.claude.requests[0][1]["anthropic-beta"]
    assert [turn["role"] for turn in bot.store.history()] == ["user", "assistant"]


async def test_strangers_get_nothing(bot):
    await bot.message("hello", {**PRIVATE, "id": 2}, OTHER)
    await bot.message("/chats", {**PRIVATE, "id": 2}, OTHER)
    await bot.join(OTHER)
    await bot.message("secret", GROUP, OTHER)
    assert bot.store.find_messages()[1] == 0
    assert not bot.telegram.sent(1) and not bot.telegram.sent(2) and not bot.claude.requests


async def test_draft_needs_the_owner_to_tap_send(bot):
    await bot.join(OWNER)
    bot.claude.script = [call("draft_message", chat_id="-100", text="Please confirm."), say("Here it is.")]
    await bot.message("Ask the group to confirm")
    assert not bot.telegram.sent(-100)
    assert bot.telegram.sent()[-1] == "Draft to Site Team:\n\nPlease confirm."

    async def tap(user):
        await bot.update(callback_query={"id": "1", "from": user, "chat_instance": "x", "data": "send:1",
                         "message": {"message_id": 5, "date": 1, "chat": PRIVATE, "text": "x"}})  # fmt: skip

    await tap(OTHER)
    assert not bot.telegram.sent(-100)
    await tap(OWNER)
    await tap(OWNER)
    assert bot.telegram.sent(-100) == ["Please confirm."]


async def test_whatsapp_import_adds_only_new_messages(bot):
    document = {"file_id": "f", "file_unique_id": "u", "file_name": "WhatsApp Chat with Villa 7.txt"}
    text = "25/12/2026, 10:06 - Sara: tiles arrived"
    bot.telegram.files["f"] = text.encode()
    await bot.message(document=document)
    bot.telegram.files["f"] = (text + "\n26/12/2026, 09:00 - Sara: 3 boxes broken").encode()
    await bot.message(document=document)
    assert 'WhatsApp chat "Villa 7": 1 new messages added, 2 in the file.' in bot.telegram.sent()[-1]
    assert bot.store.find_messages("whatsapp:villa 7")[1] == 2


async def test_forwards_are_stored_without_calling_claude(bot):
    await bot.message(
        "site is closed", forward_origin={"type": "user", "date": 1700000000, "sender_user": OTHER}
    )
    await bot.message(
        "noted", forward_origin={"type": "hidden_user", "date": 1700000001, "sender_user_name": "H"}
    )
    rows, _ = bot.store.find_messages(FORWARDED)
    assert [(r["sender"], r["text"]) for r in rows] == [("Ahmed", "site is closed"), ("H", "noted")]
    assert not bot.claude.requests


async def test_pdf_goes_to_claude_but_not_into_history(bot):
    bot.telegram.files["p"] = b"%PDF"
    bot.claude.script = [say("A submittal.")]
    await bot.message(caption="What is it?", document={
        "file_id": "p", "file_unique_id": "u", "file_name": "MS-01.pdf", "mime_type": "application/pdf"})  # fmt: skip
    block = bot.claude.requests[0][0]["messages"][0]["content"][0]
    assert block["type"] == "document" and block["source"]["data"] == "JVBERg=="
    assert "MS-01.pdf" in bot.store.history()[0]["content"]


async def test_reminder_is_sent_once(bot):
    bot.store.add_task("call the consultant", int(time.time()) - 1)

    class Context:
        bot = None

    Context.bot = bot.app.bot
    await bot.assistant.send_reminders(Context)
    await bot.assistant.send_reminders(Context)
    assert bot.telegram.sent() == ["Reminder: call the consultant"]


async def test_group_upgrade_keeps_messages(bot):
    old = {"id": -5, "type": "group", "title": "Site Team"}
    await bot.join(OWNER, old)
    await bot.message("before", old, OTHER)
    await bot.message(chat=old, sender=OTHER, migrate_to_chat_id=-100)
    await bot.message(chat=GROUP, sender=OTHER, migrate_from_chat_id=-5)
    await bot.message("after", GROUP, OTHER)
    assert [r["text"] for r in bot.store.find_messages("-100")[0]] == ["before", "after"]
    assert not bot.store.chat("-5")


async def test_topics_are_named_and_messages_relayed(bot, monkeypatch):
    sent = []

    async def post(self, url, json):
        sent.append((url, json))
        return httpx.Response(200, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    bot.assistant.config = replace(bot.assistant.config, relay_url="https://hook.test/x")
    await bot.join(OWNER)
    topic = {"message_thread_id": 7, "is_topic_message": True}
    await bot.message(chat=GROUP, sender=OTHER, forum_topic_created={"name": "Old", "icon_color": 1}, **topic)
    await bot.message(chat=GROUP, sender=OTHER, forum_topic_edited={"name": "3. Impediments"}, **topic)
    msg = await bot.message("no concrete today", GROUP, OTHER, **topic)
    await bot.update(edited_message={**msg, "edit_date": int(time.time()), "text": "no concrete"})
    await asyncio.sleep(0)
    assert [r["text"] for r in bot.store.find_messages()[0]] == ["[topic: 3. Impediments] no concrete"]
    [(url, body)] = sent
    assert url == "https://hook.test/x" and body["text"] == "[topic: 3. Impediments] no concrete today"
    assert body["from"]["first_name"] == "Ahmed" and body["chat"]["title"] == "Site Team"


async def test_paging_and_history_trim(bot):
    bot.store.save_chat("x", "whatsapp", "X")
    bot.store.add_messages("x", [(str(i), 1000, "A", str(i)) for i in range(5)])
    rows, total = bot.store.find_messages("x", limit=2)
    assert ([r["text"] for r in rows], total) == (["3", "4"], 5)
    rows, total = bot.store.find_messages("x", limit=2, before_id=rows[0]["id"])
    assert ([r["text"] for r in rows], total) == (["1", "2"], 3)
    for i in range(21):
        bot.store.add_turn(f"q{i}", f"a{i}")
    history = bot.store.history()
    assert len(history) == 20 and history[0] == {"role": "user", "content": "q11"}


async def test_forget_and_split(bot):
    await bot.join(OWNER)
    await bot.message("x", GROUP, OTHER)
    await bot.message("/forget site team")
    assert bot.store.find_messages()[1] == 0 and bot.store.is_active("-100")
    parts = split_text("line\n" * 3000)
    assert all(len(p) <= 4000 for p in parts) and "".join(parts).count("line") == 3000


async def test_pairing_needs_the_code(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    config = Config("1:x", None, ZoneInfo("UTC"), str(tmp_path / "p.db"), "m", "", None, "123456")
    store, telegram = Store(config.db_path), FakeTelegram()
    app = Application.builder().token("1:x").request(telegram).get_updates_request(FakeTelegram()).build()
    Pairing(config, store, app)
    async with app:
        bot = Harness(app, telegram, None, store, None)
        stranger = {**PRIVATE, "id": 2}
        for _ in range(5):
            await bot.message("111111", stranger, OTHER)
        await bot.message("123456", stranger, OTHER)  # too many wrong tries
        assert store.owner() is None
        await bot.message("/start")
        await bot.message("١٢٣٤٥٦")
        assert store.owner() == 1 and "You're my owner now" in telegram.sent()[-1]
        await bot.message("/tasks")
        assert telegram.sent()[-1] == "No open tasks."
        count = len(telegram.calls)
        await bot.message("123456", {**PRIVATE, "id": 3}, {**OTHER, "id": 3})
        assert store.owner() == 1 and len(telegram.calls) == count


async def test_owner_gets_answers_inside_a_topic_from_that_group_only(bot):
    await bot.join(OWNER)
    bot.store.save_chat("whatsapp:x", "whatsapp", "Private")
    bot.store.add_messages("whatsapp:x", [("1", int(time.time()), "Someone", "private secret")])
    bot.store.save_topic("-100", 7, "Log")
    topic = {"is_topic_message": True, "message_thread_id": 7}
    await bot.message("concrete is late", chat=GROUP, sender=OTHER, **topic)

    async def ask(sender):
        mention = [{"type": "mention", "offset": 0, "length": 9}]
        await bot.message("@Test_bot what is late?", chat=GROUP, sender=sender, entities=mention, **topic)
        for _ in range(100):
            await asyncio.sleep(0.01)
            if bot.telegram.sent(-100):
                return

    bot.claude.script = [call("read_messages", chat_id="whatsapp:x"), say("Concrete.")]
    await ask(OTHER)
    assert not bot.claude.requests
    await ask(OWNER)
    first, second = (request for request, _ in bot.claude.requests)
    assert [tool["name"] for tool in first["tools"]] == ["read_messages"]
    assert "concrete is late" in json.dumps(second)
    assert "private secret" not in json.dumps(second)
    sent = [p for n, p in bot.telegram.calls if n == "sendMessage" and p["chat_id"] == -100]
    assert [(p["text"], p["message_thread_id"]) for p in sent] == [("Concrete.", 7)]
    assert bot.store.history() == []


async def test_owner_mention_connects_a_group_the_bot_missed_joining(bot):
    await bot.message("hello", chat=GROUP, sender=OTHER)
    assert not bot.store.is_active("-100")
    bot.claude.script = [say("Hi.")]
    mention = [{"type": "mention", "offset": 0, "length": 9}]
    await bot.message("@test_bot hi", chat=GROUP, entities=mention)
    assert bot.store.is_active("-100")
    for _ in range(100):
        await asyncio.sleep(0.01)
        if bot.telegram.sent(-100):
            break
    assert bot.telegram.sent(-100) == ["Hi."]


async def test_owner_sets_the_relay_from_telegram(bot):
    await bot.message("/relay nonsense")
    assert not bot.assistant.relay_url
    await bot.message("/relay https://hook.test/x", sender=OTHER, chat={**PRIVATE, "id": 2})
    assert not bot.assistant.relay_url
    await bot.message("/relay https://hook.test/x")
    assert bot.assistant.relay_url == bot.store.relay_url() == "https://hook.test/x"

    hook = "https://hooks.zapier.com/hooks/catch/1/a/"
    for text in (f"/relay {hook}", hook):  # pasted as code: Telegram marks no command
        bot.store.set_relay_url("")
        code = [{"type": "pre", "offset": 0, "length": len(text)}]
        await bot.update(message={
            "message_id": 5, "date": int(time.time()), "chat": PRIVATE, "from": OWNER,
            "text": text, "entities": code,
        })  # fmt: skip
        assert bot.assistant.relay_url == hook
    assert not bot.claude.requests


async def test_google_script_must_confirm(bot, monkeypatch):
    link, answers = "https://script.google.com/macros/s/x/exec", ["<html>Error</html>", "ok"]

    def google(request):
        if request.url.host == "script.google.com":
            return httpx.Response(302, headers={"location": "https://script.googleusercontent.com/r"})
        return httpx.Response(200, text=answers.pop(0))

    real = httpx.AsyncClient
    transport = httpx.MockTransport(google)
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(**kw, transport=transport))
    await bot.message(link)
    assert not bot.assistant.relay_url
    await bot.message(link)
    assert bot.assistant.relay_url == link
