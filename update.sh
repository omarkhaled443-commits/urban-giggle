#!/bin/bash
# Run on the server: change settings if given, then restart the bot with the latest code.
#   ./update.sh DAILY_DIGEST=08:00 RELAY_URL=https://...
set -euo pipefail
cd "$(dirname "$0")"
sudo sed -i -e '$a\' .env  # make sure the last line is complete
for setting in "$@"; do
  name=${setting%%=*}
  [[ $setting =~ ^[A-Z_]+=[^[:space:]]*$ ]] || { echo "Not a setting: $name"; exit 1; }
  sudo sed -i "/^$name=/d" .env
  printf '%s\n' "$setting" | sudo tee -a .env >/dev/null
  echo "Set $name"
done
sudo docker compose up -d --build --quiet-pull
sleep 8
sudo docker compose ps --format '{{.Service}}: {{.Status}}'
