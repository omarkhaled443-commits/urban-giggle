"""First-time setup: takes the two keys, checks them and writes the .env file."""

import asyncio
import os
import re
import secrets
import sys
import termios
from contextlib import contextmanager

import anthropic
from telegram import Bot
from telegram.error import TelegramError

TOKEN = re.compile(r"\d{6,}:[\w-]{35}", re.A)
KEY = re.compile(r"sk-ant-[\w-]+", re.A)


def clean(pasted: str) -> str:
    """Drop the invisible codes some terminals, mostly on phones, wrap around pasted text."""
    pasted = re.sub(r"\x1b(?:\[[0-9;?]*[~A-Za-z]|O.)", "", pasted)
    return "".join(c for c in pasted if " " <= c <= "~").strip()


def find_keys(line: str) -> tuple[str, str]:
    """The bot token and the Claude key in a line, each empty if it isn't there."""
    key = KEY.search(line)
    token = TOKEN.search(line)
    return token[0] if token else "", key[0] if key else ""


@contextmanager
def hidden_input():
    """Stop the terminal showing input. Unlike getpass, keeps lines that were pasted together."""
    if not sys.stdin.isatty():
        yield
        return
    old = termios.tcgetattr(sys.stdin)
    new = termios.tcgetattr(sys.stdin)
    new[3] &= ~termios.ECHO
    termios.tcsetattr(sys.stdin, termios.TCSADRAIN, new)
    try:
        yield
    finally:
        termios.tcsetattr(sys.stdin, termios.TCSADRAIN, old)


async def token_works(token: str) -> bool:
    try:
        bot = Bot(token)
        await bot.initialize()
    except TelegramError as error:
        print(f"  Bot token: not accepted. {error.message.replace(token, '[hidden]')}")
        return False
    print(f"  Bot token: OK, @{bot.username}")
    return True


def key_works(key: str) -> bool:
    try:
        anthropic.Anthropic(api_key=key).models.retrieve("claude-opus-5-6")
    except anthropic.APIError as error:
        print(f"  Claude key: not accepted. {error}")
        return False
    print("  Claude key: OK")
    return True


async def ask_keys() -> tuple[str, str]:
    token = key = ""
    if sys.stdin.isatty():
        print("\nPaste the bot token and the Claude API key, together or one by one, then press Enter.")
        print("Nothing shows on the screen as you paste.")
    with hidden_input():
        while not (token and key):
            line = sys.stdin.readline()
            if not line:
                raise SystemExit("Setup needs a working bot token and Claude API key.")
            if not (line := clean(line)):
                continue
            new_token, new_key = find_keys(line)
            if new_token and await token_works(new_token):
                token = new_token
            if new_key and key_works(new_key):
                key = new_key
            if not (new_token or new_key):
                print("  That line has no complete bot token or Claude key in it.")
            elif sys.stdin.isatty() and not (token and key):
                print(f"  Now paste the {'Claude API key' if token else 'bot token'}.")
    return token, key


def fill(template: str, values: dict[str, str]) -> str:
    for name, value in values.items():
        template = re.sub(rf"^{name}=.*$", lambda _, n=name, v=value: f"{n}={v}", template, flags=re.M)
    return template


async def main(folder: str) -> None:
    target = os.path.join(folder, ".env")
    interactive = sys.stdin.isatty()
    if interactive and os.path.exists(target) and not input(".env exists. Replace it? [y/n] ").lower().startswith("y"):
        return
    token, key = await ask_keys()
    code = str(100000 + secrets.randbelow(900000))
    with open(os.path.join(folder, ".env.example")) as file:
        values = {"TELEGRAM_BOT_TOKEN": token, "ANTHROPIC_API_KEY": key, "PAIR_CODE": code}
        text = fill(file.read(), values)
    with open(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as file:
        file.write(text)
    print("Both keys saved. Starting the bot...")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "."))
