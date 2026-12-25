#!/bin/sh
# First-time setup. Run it on the machine that will host the bot.
set -e
cd "$(dirname "$0")"
if ! docker compose version >/dev/null 2>&1; then
  echo "Docker is needed. Install it from https://docs.docker.com/get-docker/ and run this again."
  exit 1
fi
echo "Building the bot. On a small server this can take several minutes..."
docker build -t telegram-assistant .
docker run --rm -it -v "$PWD:/host" --user "$(id -u):$(id -g)" telegram-assistant python -m assistant.setup /host
docker compose up -d --build
code=$(sed -n 's/^PAIR_CODE=//p' .env)
echo
echo "Your assistant is running."
if [ -n "$code" ]; then echo "LAST STEP: send this code to your bot on Telegram:  $code"; fi
