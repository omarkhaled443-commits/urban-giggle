#!/bin/bash
# Runs on a new Ubuntu server: prepares it, then sets up the bot. Started by deploy-gcp.sh.
cd "$(dirname "$0")" || exit 1

prepare() {
  set -e
  if [ ! -f /swapfile ]; then  # small servers run out of memory while building
    echo "Adding swap..."
    sudo fallocate -l 1G /swapfile
    sudo chmod 600 /swapfile
    sudo mkswap /swapfile >/dev/null
    sudo swapon /swapfile
    echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
  fi
  if ! docker compose version >/dev/null 2>&1; then
    echo "Installing Docker..."
    # Wait for Ubuntu's own updates, and repair an installation that was cut off.
    echo 'DPkg::Lock::Timeout "600";' | sudo tee /etc/apt/apt.conf.d/99wait-for-lock >/dev/null
    sudo dpkg --configure -a
    curl -fsSL https://get.docker.com | sudo sh
  fi
  sudo ./setup.sh
}

(prepare)  # a subshell, so a failure still reaches the message below
status=$?
[ $status = 0 ] || echo "Setup stopped with an error (code $status). The reason is above."
read -rp "Press Enter to close."
