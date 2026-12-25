#!/bin/bash
# Creates a small Google Cloud server and sets up the bot on it. Run it in Google Cloud Shell:
#   ./deploy-gcp.sh PROJECT_ID
# Safe to run again: it reuses the server, and rejoins a setup that is still running.
# With "keys", the bot token and Claude API key are read from standard input, so nothing is asked.
# Add --restart to drop that setup and begin it again with the latest code.
set -euo pipefail
PROJECT=${1:?Usage: ./deploy-gcp.sh PROJECT_ID [--restart | keys]}
ZONE=${ZONE:-us-central1-a}
NAME=telegram-assistant
REPO=https://github.com/omarkhaled443-commits/urban-giggle.git
target=("$NAME" --project="$PROJECT" --zone="$ZONE")

keys=
if [ "${2:-}" = keys ]; then
  keys=$(cat)
  if ! grep -Eq '[0-9]{6,}:[A-Za-z0-9_-]{35}' <<<"$keys" || ! grep -q 'sk-ant-[A-Za-z0-9_-]' <<<"$keys"; then
    echo "The bot token or the Claude API key is missing or incomplete. Nothing was changed."
    exit 1
  fi
  exec </dev/tty
fi

echo "Turning on Compute Engine (can take a minute)..."
gcloud services enable compute.googleapis.com --project="$PROJECT"

if [ -z "$(gcloud compute instances list --project="$PROJECT" --filter="name=$NAME" --format='value(name)')" ]; then
  echo "Creating the server..."
  gcloud compute instances create "${target[@]}" \
    --machine-type=e2-micro \
    --image-family=ubuntu-2404-lts-amd64 --image-project=ubuntu-os-cloud \
    --boot-disk-size=30GB --boot-disk-type=pd-standard \
    --no-service-account --no-scopes
fi

echo "Waiting for the server to accept connections..."
for try in $(seq 20); do
  if gcloud compute ssh "${target[@]}" --quiet --command=true 2>/dev/null; then break; fi
  if [ "$try" = 20 ]; then
    echo "Could not connect. Wait a minute and run this again."
    exit 1
  fi
  sleep 6
done

# The setup runs in tmux on the server, so it carries on if this connection drops.
# Running this script again rejoins it where it is.
gcloud compute ssh "${target[@]}" --quiet --command="set -e
command -v tmux >/dev/null || { sudo apt-get update -q && sudo apt-get install -qy -o DPkg::Lock::Timeout=600 tmux; }
[ -d urban-giggle ] || git clone -q $REPO
git -C urban-giggle pull -q"

if [ -n "${2:-}" ]; then
  gcloud compute ssh "${target[@]}" --quiet --command="tmux kill-session -t setup 2>/dev/null || true"
fi

if [ -n "$keys" ]; then
  gcloud compute ssh "${target[@]}" --quiet --command="umask 077; cat >urban-giggle/keys.txt" <<<"$keys"
fi

gcloud compute ssh "${target[@]}" --quiet \
  --command="tmux new-session -A -s setup ./urban-giggle/server-setup.sh" -- -t
