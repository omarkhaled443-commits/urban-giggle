"""Telegram side: who may talk to the bot, what gets stored, and sending approved drafts."""

import asyncio
import base64
import contextlib
import logging
from collections import Counter
from dataclasses import replace

import anthropic
import httpx
from telegram import (
    BotCommand,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    MessageOriginChannel,
    MessageOriginChat,
    MessageOriginHiddenUser,
    ReplyParameters,
    Update,
)
from telegram.constants import ChatAction, ChatMemberStatus
from telegram.error import TelegramError, TimedOut
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    ChatMemberHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from . import whatsapp
from .brain import DIGEST, WEEKLY, Brain, Reply
from .config import Config, load
from .store import FORWARDED, Store, normalise

log = logging.getLogger(__name__)

GOOGLE_SCRIPT = "https://script.google.com/macros/"
WEBHOOKS = (GOOGLE_SCRIPT, "https://hooks.zapier.com/hooks/catch/")
MAX_DOWNLOAD = 20 * 1024 * 1024  # Telegram's limit for bots

HELP = """\
I'm your personal assistant. Ask me anything in plain words, in Arabic or English.

Connect chats:
- Telegram group: add me to it. I read messages from then on. Mention me there and I answer you \
in the group, using that group's messages only.
- WhatsApp: open the chat, choose Export chat, Without media, and send me the file. \
Send a newer export any time; only new messages are added.
- Anything else: forward messages to me.

Send me a photo or a PDF with a question about it, or reply to one with your question.

/chats - connected chats
/digest - what needs you from the last 24 hours
/weekly - project follow-up report; add a chat name for that chat only
/tasks - open tasks and reminders
/new - start a fresh conversation
/forget - delete a chat's stored messages, and our conversation"""


def sender_name(msg: Message) -> str:
    if msg.sender_chat:  # anonymous admin or linked channel
        return msg.sender_chat.title or "Unknown"
    return msg.from_user.full_name if msg.from_user else "Unknown"


def describe(msg: Message) -> str:
    """A message as text, with a label for anything that isn't text."""
    parts = []
    if msg.reply_to_message and (quoted := msg.reply_to_message.text or msg.reply_to_message.caption):
        parts.append(f'[reply to {sender_name(msg.reply_to_message)}: "{quoted[:100]}"]')
    if msg.document:
        parts.append(f"[file: {msg.document.file_name or 'unnamed'}]")
    for kind in ("photo", "video", "voice", "audio", "video_note", "sticker", "location", "contact"):
        if getattr(msg, kind):
            parts.append(f"[{kind.replace('_', ' ')}]")
    if msg.poll:
        options = ", ".join(option.text for option in msg.poll.options)
        parts.append(f"[poll: {msg.poll.question} ({options})]")
    if body := msg.text or msg.caption:
        parts.append(body)
    return " ".join(parts)


def split_text(text: str, size: int = 4000) -> list[str]:
    """Cut a long reply into Telegram-sized messages, at line breaks where possible."""
    parts = []
    while len(text) > size:
        cut = text.rfind("\n", size // 2, size)
        cut = cut if cut > 0 else size
        parts.append(text[:cut])
        text = text[cut:].lstrip("\n")
    return [*parts, text] if text.strip() else parts


class Assistant:
    def __init__(self, config: Config, store: Store, brain: Brain):
        self.config = config
        self.store = store
        self.brain = brain
        self.lock = asyncio.Lock()  # one question at a time, so the conversation stays in order

    @property
    def relay_url(self) -> str:
        return self.store.relay_url() or self.config.relay_url

    # --- talking to the owner ---

    async def say(self, bot, text: str, **kwargs) -> None:
        for part in split_text(text):
            await bot.send_message(self.config.owner_id, part, **kwargs)

    async def think(self, bot, question, chat_id: int, thread_id: int | None = None) -> Reply:
        """Wait for Claude's reply, showing "typing" in the chat, and put any failure in words."""

        async def typing():
            while True:
                with contextlib.suppress(TelegramError):
                    await bot.send_chat_action(chat_id, ChatAction.TYPING, message_thread_id=thread_id)
                await asyncio.sleep(4)

        indicator = asyncio.create_task(typing())
        try:
            return await question
        except anthropic.AuthenticationError:
            return Reply("The Claude API key is missing or wrong. Check ANTHROPIC_API_KEY.")
        except anthropic.RateLimitError:
            return Reply("Claude is rate limited right now. Try again in a minute.")
        except anthropic.APIStatusError as error:
            log.exception("Claude API error")
            return Reply(f"Claude returned an error ({error.status_code}): {error.message}")
        except anthropic.APIConnectionError:
            return Reply("I couldn't reach Claude. Check the server's internet connection.")
        except Exception:
            log.exception("Could not answer")
            return Reply("Something went wrong on my side. The server log has the details.")
        finally:
            indicator.cancel()

    async def answer(self, bot, text: str, attachment: dict | None = None, name: str = "") -> None:
        async with self.lock:
            question = self.brain.ask(text, attachment, name)
            reply = await self.think(bot, question, self.config.owner_id)
            await self.say(bot, reply.text)
            for draft_id in reply.drafts:
                await self.show_draft(bot, draft_id)

    async def show_draft(self, bot, draft_id: int) -> None:
        draft = self.store.draft(draft_id)
        title = self.store.chat(draft["chat_id"])["title"]
        buttons = InlineKeyboardMarkup.from_row(
            [
                InlineKeyboardButton("Send", callback_data=f"send:{draft_id}"),
                InlineKeyboardButton("Discard", callback_data=f"discard:{draft_id}"),
            ]
        )
        await bot.send_message(
            self.config.owner_id, f"Draft to {title}:\n\n{draft['text']}", reply_markup=buttons
        )

    async def on_draft_button(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        if query.from_user.id != self.config.owner_id:
            await query.answer()
            return
        action, _, number = query.data.partition(":")
        draft = self.store.draft(int(number))
        if not draft or not self.store.move_draft(
            draft["id"], "pending", "sent" if action == "send" else "discarded"
        ):
            await query.answer("Already handled.")
            return
        await query.answer()
        chat = self.store.chat(draft["chat_id"])
        title = chat["title"] if chat else "a removed chat"
        if action == "discard":
            await query.edit_message_text(f"Discarded draft to {title}:\n\n{draft['text']}")
            return
        try:
            sent = await context.bot.send_message(int(draft["chat_id"]), draft["text"])
        except TimedOut:  # it may have arrived, so don't offer a second Send
            await query.edit_message_text(
                f"No confirmation from Telegram. Check {title} before resending:\n\n{draft['text']}"
            )
            return
        except TelegramError as error:
            self.store.move_draft(draft["id"], "sent", "pending")
            await self.say(context.bot, f"Not sent to {title}: {error.message}. You can tap Send again.")
            return
        self.store.add_messages(
            draft["chat_id"],
            [(str(sent.message_id), int(sent.date.timestamp()), "Owner (via assistant)", draft["text"])],
        )
        await query.edit_message_text(f"Sent to {title}:\n\n{draft['text']}")

    # --- messages from the owner ---

    async def on_owner_message(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        msg = update.message
        text = msg.text or msg.caption or ""
        # Text pasted as code isn't a command to Telegram, so accept /relay, or just a webhook, as text.
        words = text.split()
        if words and words[0] == "/relay":
            await self.set_relay(context.bot, words[1:])
            return
        if len(words) == 1 and words[0].startswith(WEBHOOKS):
            await self.set_relay(context.bot, words)
            return
        document = msg.document
        if document and (document.file_name or "").lower().endswith((".txt", ".zip")):
            await self.import_whatsapp(msg, context)
            return
        # Comments typed while forwarding arrive before the forwarded messages do.
        await asyncio.sleep(1)

        quoted = msg.reply_to_message
        source = next((m for m in (msg, quoted) if m and (m.photo or m.document)), None)
        attachment, name = None, ""
        if source:
            try:
                attachment, name = await self.load_attachment(source)
            except ValueError as error:
                await self.say(context.bot, str(error))
                return
            except TelegramError as error:
                await self.say(context.bot, f"I couldn't download that file: {error.message}")
                return
        elif not text:
            await self.say(
                context.bot,
                "I can read text, photos and PDFs. I can't listen to voice notes or watch videos.",
            )
            return
        if quoted and (body := quoted.text or quoted.caption):
            text = f'(Replying to: "{body[:3000]}")\n{text}'
        await self.answer(context.bot, text or "What is this, and what matters in it?", attachment, name)

    async def load_attachment(self, msg: Message) -> tuple[dict, str]:
        """The photo or PDF in a message, as a content block for Claude."""
        if msg.photo:
            item, kind, media, name = msg.photo[-1], "image", "image/jpeg", "a photo"
        else:
            item, media = msg.document, msg.document.mime_type or ""
            name = msg.document.file_name or "a file"
            if media == "application/pdf":
                kind = "document"
            elif media in ("image/jpeg", "image/png", "image/webp", "image/gif"):
                kind = "image"
            else:
                raise ValueError("I can read photos, PDFs and WhatsApp exports (.txt or .zip) only.")
        if (item.file_size or 0) > MAX_DOWNLOAD:
            raise ValueError("That file is over 20 MB, the most Telegram lets a bot download.")
        data = await (await item.get_file()).download_as_bytearray()
        encoded = base64.standard_b64encode(bytes(data)).decode()
        return {"type": kind, "source": {"type": "base64", "media_type": media, "data": encoded}}, name

    async def import_whatsapp(self, msg: Message, context: ContextTypes.DEFAULT_TYPE) -> None:
        document = msg.document
        if (document.file_size or 0) > MAX_DOWNLOAD:
            await self.say(context.bot, "That file is over 20 MB. Export the chat again without media.")
            return
        try:
            data = bytes(await (await document.get_file()).download_as_bytearray())
            rows = await asyncio.to_thread(lambda: whatsapp.parse(whatsapp.read_file(data), self.config.tz))
        except whatsapp.NotAnExport as error:
            await self.say(context.bot, str(error))
            return
        except TelegramError as error:
            await self.say(context.bot, f"I couldn't download that file: {error.message}")
            return
        # A caption names the chat, for files that lost their original name.
        title = (msg.caption or "").strip() or whatsapp.chat_title(document.file_name)
        chat_id = f"whatsapp:{title.casefold()}"
        self.store.save_chat(chat_id, "whatsapp", title)
        added = self.store.add_messages(chat_id, rows)
        times = [row[1] for row in rows]
        await self.say(
            context.bot,
            f'WhatsApp chat "{title}": {added} new messages added, {len(rows)} in the file.\n'
            f"It covers {self.brain.local(min(times))} to {self.brain.local(max(times))} "
            "(day/month order is worked out from the file, so check these dates).",
        )

    async def on_forward(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        msg = update.message
        origin = msg.forward_origin
        if isinstance(origin, MessageOriginHiddenUser):
            sender = origin.sender_user_name
        elif isinstance(origin, MessageOriginChat):
            sender = origin.sender_chat.effective_name
        elif isinstance(origin, MessageOriginChannel):
            sender = origin.chat.effective_name
        else:
            sender = origin.sender_user.full_name
        self.store.save_chat(FORWARDED, "forwarded", "Forwarded to assistant")
        self.store.add_messages(
            FORWARDED,
            [(str(msg.message_id), int(origin.date.timestamp()), sender or "Unknown", describe(msg))],
        )
        # Several forwards arrive one by one: confirm once, after the last.
        for job in context.job_queue.get_jobs_by_name("forwarded"):
            job.schedule_removal()
        count = context.bot_data["forwarded"] = context.bot_data.get("forwarded", 0) + 1
        context.job_queue.run_once(self.confirm_forwards, 3, name="forwarded", data=count)

    async def confirm_forwards(self, context: ContextTypes.DEFAULT_TYPE) -> None:
        context.bot_data["forwarded"] = 0
        await self.say(context.bot, f"Saved {context.job.data} forwarded. Ask me about them any time.")

    # --- commands ---

    async def on_start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self.say(context.bot, HELP)

    async def on_chats(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        lines = [
            f"- {c['title']} ({c['source']}, {c['count']} messages"
            + (f", last {self.brain.local(c['last'])}" if c["count"] else "")
            + ("" if c["active"] else ", disconnected")
            + ")"
            for c in self.store.chats()
        ]
        await self.say(context.bot, "\n".join(lines) or "No chats yet. See /help for how to connect one.")

    async def on_digest(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self.answer(context.bot, DIGEST)

    async def on_weekly(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        only = f"\n\nCover only this chat or project: {' '.join(context.args)}" if context.args else ""
        await self.answer(context.bot, WEEKLY + only)

    async def on_tasks(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self.say(context.bot, self.brain.task_list() or "No open tasks.")

    async def on_new(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        async with self.lock:
            self.store.clear_history()
        await self.say(context.bot, "Fresh start. Your chats and tasks are still here.")

    async def on_forget(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        title = " ".join(context.args).casefold()
        matches = [c for c in self.store.chats() if c["title"].casefold() == title]
        if len(matches) != 1:
            problem = "Several chats have that name." if matches else "Send /forget and the exact chat name."
            names = "\n".join(f"- {c['title']}" for c in self.store.chats())
            await self.say(context.bot, f"{problem}\n{names}")
            return
        chat = matches[0]
        async with self.lock:  # an answer in progress could save what it read afterwards
            count = self.store.forget_chat(chat["id"])
        note = ""
        if chat["source"] == "telegram" and chat["active"]:
            note = " I'm still in the group and will keep reading. Remove me from it to stop."
        await self.say(
            context.bot,
            f"Deleted {count} messages from {chat['title']}, its drafts and our conversation so far. "
            f"Tasks are kept.{note}",
        )

    async def on_relay(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Set the webhook that gets a copy of group messages, for when .env is hard to reach."""
        await self.set_relay(context.bot, context.args)

    async def set_relay(self, bot, words: list[str]) -> None:
        url = words[0] if len(words) == 1 else ""
        if url != "off" and not url.startswith("https://"):
            await self.say(bot, "Send /relay and the webhook's https:// address, or /relay off.")
            return
        url = "" if url == "off" else url
        if url.startswith(GOOGLE_SCRIPT):
            try:
                await self.post(url, {"ping": True})
            except httpx.HTTPError:
                await self.say(
                    bot,
                    "That Google script didn't answer as expected, so nothing was changed. Check that the "
                    "link ends in /exec and that the script is deployed with access for Anyone.",
                )
                return
        self.store.set_relay_url(url)
        state = "on" if self.relay_url else "off"
        await self.say(bot, f"Copying group messages to the webhook is {state}.")

    # --- groups ---

    async def on_membership(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        change = update.my_chat_member
        chat_id = str(change.chat.id)
        present = (ChatMemberStatus.MEMBER, ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.RESTRICTED)
        if change.new_chat_member.status not in present:
            if self.store.is_active(chat_id):
                self.store.deactivate_chat(chat_id)
                await self.say(context.bot, f"I'm no longer in {change.chat.title}. Its messages are kept.")
        elif change.old_chat_member.status in present:
            return  # only my permissions changed
        elif change.from_user.id == self.config.owner_id:
            self.store.save_chat(chat_id, "telegram", change.chat.title)
            warning = ""
            if not (
                context.bot.can_read_all_group_messages
                or change.new_chat_member.status == ChatMemberStatus.ADMINISTRATOR
            ):
                warning = (
                    "\n\nI can't see normal messages there yet. In BotFather send /setprivacy, choose me, "
                    "then Disable. Then restart me, remove me from the group and add me again."
                )
            await self.say(context.bot, f"Connected to {change.chat.title}.{warning}")
        else:
            # Someone else added me. Wait before leaving, because a group being upgraded
            # to a supergroup can look the same until its migration message arrives.
            context.job_queue.run_once(self.leave_if_unapproved, 15, data=change.chat.id)

    async def leave_if_unapproved(self, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self.store.is_active(str(context.job.data)):
            with contextlib.suppress(TelegramError):
                await context.bot.leave_chat(context.job.data)

    async def on_group_message(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        msg = update.effective_message
        chat_id = str(msg.chat.id)
        if msg.migrate_to_chat_id:
            self.store.migrate_chat(chat_id, str(msg.migrate_to_chat_id), msg.chat.title)
            return
        if msg.migrate_from_chat_id:
            self.store.migrate_chat(str(msg.migrate_from_chat_id), chat_id, msg.chat.title)
            return
        for_me = bool(update.message) and self.is_for_me(msg, context.bot)
        if for_me:  # the owner calling me connects the group, in case I missed being added
            self.store.save_chat(chat_id, "telegram", msg.chat.title)
        if not self.store.is_active(chat_id):
            return
        topic = self.topic_name(msg)
        if text := describe(msg):
            if topic:
                text = f"[topic: {topic}] {text}"
            self.store.save_chat(chat_id, "telegram", msg.chat.title)  # follows renames
            row = (str(msg.message_id), int(msg.date.timestamp()), sender_name(msg), text)
            self.store.add_messages(chat_id, [row])
            if self.relay_url and update.message:  # new messages only, not edits
                context.application.create_task(self.relay(msg, text))
        if for_me:
            context.application.create_task(self.answer_in_group(msg, topic, context.bot))

    def is_for_me(self, msg: Message, bot) -> bool:
        """Whether the owner mentioned the bot in a group, or replied to it."""
        if not msg.from_user or msg.from_user.id != self.config.owner_id or msg.sender_chat:
            return False
        mentions = msg.parse_entities(["mention"]) | msg.parse_caption_entities(["mention"])
        if any(name.casefold() == f"@{bot.username}".casefold() for name in mentions.values()):
            return True
        quoted = msg.reply_to_message
        return bool(quoted and quoted.from_user and quoted.from_user.id == bot.id)

    async def answer_in_group(self, msg: Message, topic: str, bot) -> None:
        chat_id = str(msg.chat.id)
        question = describe(msg)
        if topic:
            question = f"(Asked in the topic {topic})\n{question}"
        thread_id = msg.message_thread_id if msg.is_topic_message else None
        reply = await self.think(bot, self.brain.ask_in_group(chat_id, question), msg.chat.id, thread_id)
        for part in split_text(reply.text):
            sent = await bot.send_message(
                msg.chat.id,
                part,
                message_thread_id=thread_id,
                reply_parameters=ReplyParameters(msg.message_id, allow_sending_without_reply=True),
            )
            text = f"[topic: {topic}] {part}" if topic else part
            self.store.add_messages(
                chat_id, [(str(sent.message_id), int(sent.date.timestamp()), "Assistant", text)]
            )

    def topic_name(self, msg: Message) -> str:
        """The forum topic a message is in, learned from Telegram's own topic notices."""
        if not msg.is_topic_message:
            return ""
        chat_id, thread = str(msg.chat.id), msg.message_thread_id
        change = msg.forum_topic_created or msg.forum_topic_edited
        if change and change.name:
            self.store.save_topic(chat_id, thread, change.name)
        if name := self.store.topic(chat_id, thread):
            return name
        root = msg.reply_to_message  # an ordinary message in a topic carries the topic's notice
        if not root or not root.forum_topic_created:
            return ""
        self.store.save_topic(chat_id, thread, root.forum_topic_created.name)
        return root.forum_topic_created.name

    @staticmethod
    async def post(url: str, body: dict) -> None:
        async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
            answer = (await client.post(url, json=body)).raise_for_status()
        # Google reports a script's errors as ordinary pages, so only its own "ok" counts.
        if url.startswith(GOOGLE_SCRIPT) and answer.text != "ok":
            raise httpx.HTTPError("The Google script did not confirm")

    async def relay(self, msg: Message, text: str) -> None:
        """Send a copy of a group message to another service, in Telegram's own field names."""
        body = {**msg.to_dict(), "text": text, "date": msg.date.isoformat()}
        for wait in (2, 10, 60, 0):
            try:
                await self.post(self.relay_url, body)
                return
            except httpx.HTTPError as error:
                log.warning("Relay failed: %s", type(error).__name__)  # the URL is private
                await asyncio.sleep(wait)
        log.error("Gave up relaying message %s", msg.message_id)

    # --- scheduled ---

    async def send_reminders(self, context: ContextTypes.DEFAULT_TYPE) -> None:
        for task in self.store.due_tasks():
            await self.say(context.bot, f"Reminder: {task['text']}")
            self.store.mark_reminded(task["id"])

    async def daily_digest(self, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self.answer(context.bot, DIGEST)

    async def weekly_report(self, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self.answer(context.bot, WEEKLY)

    async def on_error(self, update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
        log.error("Unhandled error", exc_info=context.error)

    def register(self, app: Application) -> None:
        owner = filters.ChatType.PRIVATE & filters.User(self.config.owner_id) & filters.UpdateType.MESSAGE
        commands = {
            "start": self.on_start, "help": self.on_start, "chats": self.on_chats,
            "digest": self.on_digest, "weekly": self.on_weekly, "tasks": self.on_tasks, "new": self.on_new,
            "forget": self.on_forget, "relay": self.on_relay,
        }  # fmt: skip
        # block=False: a slow answer must not hold up recording the groups.
        for name, handler in commands.items():
            app.add_handler(CommandHandler(name, handler, filters=owner, block=False))
        app.add_handler(MessageHandler(owner & filters.FORWARDED, self.on_forward))
        app.add_handler(MessageHandler(owner & ~filters.COMMAND, self.on_owner_message, block=False))
        app.add_handler(MessageHandler(filters.ChatType.GROUPS, self.on_group_message))
        app.add_handler(CallbackQueryHandler(self.on_draft_button, pattern=r"^(send|discard):\d+$"))
        app.add_handler(ChatMemberHandler(self.on_membership, ChatMemberHandler.MY_CHAT_MEMBER))
        app.add_error_handler(self.on_error)
        app.job_queue.run_repeating(self.send_reminders, 30, first=5)
        if self.config.digest_time:
            app.job_queue.run_daily(self.daily_digest, self.config.digest_time)
        if self.config.weekly_time:
            day, moment = self.config.weekly_time
            app.job_queue.run_daily(self.weekly_report, moment, days=(day,))


class Pairing:
    """Before the bot has an owner: the first person to send the setup code becomes it."""

    TRIES = 5

    def __init__(self, config: Config, store: Store, app: Application):
        self.config, self.store, self.app = config, store, app
        self.wrong: Counter = Counter()
        self.handler = MessageHandler(filters.ChatType.PRIVATE & filters.UpdateType.MESSAGE, self.on_message)
        app.add_handler(self.handler)

    async def on_message(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user = update.effective_user
        text = normalise(update.message.text or "").strip()
        if self.wrong[user.id] >= self.TRIES:
            return
        if not self.config.pair_code or text != self.config.pair_code:
            if text.isdecimal():
                self.wrong[user.id] += 1
            await update.message.reply_text("Send me the 6-digit code shown at the end of setup.")
            return
        self.store.set_owner(user.id)
        config = replace(self.config, owner_id=user.id)
        assistant = Assistant(config, self.store, Brain(config, self.store))
        assistant.register(self.app)
        self.app.remove_handler(self.handler)
        await assistant.say(context.bot, "You're my owner now. I'll answer only you.\n\n" + HELP)


async def set_commands(app: Application) -> None:
    await app.bot.set_my_commands(
        [
            BotCommand("digest", "What needs you from the last 24 hours"),
            BotCommand("weekly", "Project follow-up report"),
            BotCommand("chats", "Connected chats"),
            BotCommand("tasks", "Open tasks and reminders"),
            BotCommand("new", "Start a fresh conversation"),
            BotCommand("forget", "Delete a chat's stored messages"),
            BotCommand("help", "How to use me"),
        ]
    )


def main() -> None:
    logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)  # its request lines contain the bot token
    config = load()
    app = Application.builder().token(config.telegram_token).post_init(set_commands).build()
    store = Store(config.db_path)
    owner = config.owner_id or store.owner()
    if owner is None:
        log.info("No owner yet. Waiting for the pairing code.")
        Pairing(config, store, app)
    else:
        config = replace(config, owner_id=owner)
        Assistant(config, store, Brain(config, store)).register(app)
    app.run_polling(allowed_updates=Update.ALL_TYPES)
