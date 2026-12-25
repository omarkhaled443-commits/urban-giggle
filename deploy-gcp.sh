#!/bin/bash
# Creates a small Google Cloud server and sets up the bot on it. Run it in Google Cloud Shell:
#   ./deploy-gcp.sh PROJECT_ID
# Safe to run again: it reuses the server if it already exists.
set -euo pipefail
PROJECT=${1:?Usage: ./deploy-gcp.sh PROJECT_ID}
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

# The server has 1 GB of memory, so add swap before building.
gcloud compute ssh "${target[@]}" --quiet --command="set -e
if [ ! -f /swapfile ]; then
  sudo fallocate -l 1G /swapfile && sudo chmod 600 /swapfile
  sudo mkswap /swapfile >/dev/null && sudo swapon /swapfile
  echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
fi
command -v docker >/dev/null || curl -fsSL https://get.docker.com | sudo sh
[ -d urban-giggle ] || git clone -q $REPO
cd urban-giggle && git pull -q"

gcloud compute ssh "${target[@]}" --quiet --command="cd urban-giggle && sudo ./setup.sh" -- -t
