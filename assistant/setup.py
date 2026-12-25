"""Interactive first-time setup: checks the keys, finds the owner's ID and writes the .env file."""

import asyncio
import os
import re
import sys
from getpass import getpass

import anthropic
from telegram import Bot
from telegram.error import TelegramError


def clean(pasted: str) -> str:
    """Drop the invisible codes some terminals, mostly on phones, wrap around pasted text."""
    pasted = re.sub(r"\x1b(?:\[[0-9;?]*[~A-Za-z]|O.)", "", pasted)
    return "".join(c for c in pasted if "!" <= c <= "~")


async def ask_token() -> tuple[str, Bot]:
    while True:
        token = clean(getpass("Bot token from @BotFather (hidden as you paste): "))
        try:
            bot = Bot(token)
            await bot.initialize()
            print(f"  OK: @{bot.username}")
            return token, bot
        except TelegramError as error:
            reason = error.message.replace(token, "[hidden]") if token else "nothing was pasted"
            print(f"  Telegram did not accept it: {reason}")


def ask_key(model: str) -> str:
    while True:
        key = clean(getpass("Claude API key from platform.claude.com (hidden as you paste): "))
        if not key:
            continue
        try:
            anthropic.Anthropic(api_key=key).models.retrieve(model)
            print("  OK")
            return key
        except anthropic.APIError as error:
            print(f"  Claude did not accept it: {error}")


async def check_privacy(bot: Bot) -> None:
    while not (await bot.get_me()).can_read_all_group_messages:
        print("\nYour bot can't read normal group messages yet.")
        print("In @BotFather: send /setprivacy, choose your bot, then Disable.")
        if input("Press Enter when done, or type skip: ").strip().lower() == "skip":
            return


async def find_owner(bot: Bot) -> int:
    print(f"\nNow open https://t.me/{bot.username} from your own account and send it any message.")
    offset = None
    while True:
        for update in await bot.get_updates(offset=offset, timeout=20, allowed_updates=["message"]):
            offset = update.update_id + 1
            msg = update.message
            if not msg or msg.chat.type != "private":
                continue
            user = msg.from_user
            handle = f" (@{user.username})" if user.username else ""
            if input(f"  Message from {user.full_name}{handle}. Is this you? [y/n] ").lower().startswith("y"):
                await bot.get_updates(offset=offset, timeout=0)  # mark it as read
                return user.id


def fill(template: str, values: dict[str, str]) -> str:
    for name, value in values.items():
        template = re.sub(rf"^{name}=.*$", lambda _, n=name, v=value: f"{n}={v}", template, flags=re.M)
    return template


async def main(folder: str) -> None:
    target = os.path.join(folder, ".env")
    if os.path.exists(target) and not input(".env exists. Replace it? [y/n] ").lower().startswith("y"):
        return
    token, bot = await ask_token()
    key = ask_key("claude-opus-5-6")
    await check_privacy(bot)
    owner = await find_owner(bot)
    digest = input("\nDaily digest time, such as 08:00 (Enter for none): ").strip()
    if digest and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", digest):
        print("  Not a 24-hour HH:MM time, so the daily digest is off. You can set it in .env later.")
        digest = ""
    with open(os.path.join(folder, ".env.example")) as file:
        values = {"TELEGRAM_BOT_TOKEN": token, "ANTHROPIC_API_KEY": key}
        text = fill(file.read(), {**values, "OWNER_ID": str(owner), "DAILY_DIGEST": digest})
    with open(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as file:
        file.write(text)
    print("Settings saved.")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "."))
