#!/bin/sh
# First-time setup. Run it on the machine that will host the bot.
set -e
cd "$(dirname "$0")"
if ! docker compose version >/dev/null 2>&1; then
  echo "Docker is needed. Install it from https://docs.docker.com/get-docker/ and run this again."
  exit 1
fi
docker build -q -t telegram-assistant .
docker run --rm -it -v "$PWD:/host" --user "$(id -u):$(id -g)" telegram-assistant python -m assistant.setup /host
docker compose up -d --build
echo "Your assistant is running. Send it /help on Telegram."
