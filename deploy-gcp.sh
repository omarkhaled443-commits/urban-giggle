#!/bin/bash
# Creates a small Google Cloud server and sets up the bot on it. Run it in Google Cloud Shell:
#   ./deploy-gcp.sh PROJECT_ID
# Safe to run again: it reuses the server, and rejoins a setup that is still running.
# Add --restart to drop that setup and begin it again with the latest code.
set -euo pipefail
PROJECT=${1:?Usage: ./deploy-gcp.sh PROJECT_ID [--restart]}
ZONE=${ZONE:-us-central1-a}
NAME=telegram-assistant
REPO=https://github.com/omarkhaled443-commits/urban-giggle.git
target=("$NAME" --project="$PROJECT" --zone="$ZONE")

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

if [ "${2:-}" = --restart ]; then
  gcloud compute ssh "${target[@]}" --quiet --command="tmux kill-session -t setup 2>/dev/null || true"
fi

gcloud compute ssh "${target[@]}" --quiet \
  --command="tmux new-session -A -s setup ./urban-giggle/server-setup.sh" -- -t
