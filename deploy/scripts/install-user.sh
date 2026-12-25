#!/usr/bin/env bash
# Run as dedicated, already provisioned unprivileged da-deploy user, from a
# reviewed checkout. This only installs local scripts/units; it never enables
# a timer, opens firewall ports, replaces host Nginx or changes other services.
set -Eeuo pipefail
umask 077
[[ "$(id -u)" != 0 && "$(id -un)" == da-deploy ]]
source_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
install -d -m 0700 "$HOME/.local/lib/da" "$HOME/.config/da" "$HOME/.config/systemd/user" "$HOME/da/state"
install -m 0755 "$source_dir/scripts/deploy.sh" "$source_dir/scripts/release-driver" "$HOME/.local/lib/da/"
install -m 0644 "$source_dir/systemd/da-deploy.service" "$source_dir/systemd/da-deploy.timer" "$HOME/.config/systemd/user/"
if [[ ! -e "$HOME/.config/da/deploy.env" ]]; then install -m 0600 "$source_dir/deploy.env.example" "$HOME/.config/da/deploy.env"; fi
if [[ ! -e "$HOME/.config/da/secrets.env" ]]; then install -m 0600 "$source_dir/secrets.env.example" "$HOME/.config/da/secrets.env"; fi
if [[ ! -e "$HOME/da/repo/.git" ]]; then
  git clone --no-tags --branch develop https://github.com/Vlad-Ras/DA.git "$HOME/da/repo"
fi
systemctl --user daemon-reload
echo 'Installed, not enabled. Configure secrets/domain, verify rootless engine, then start da-deploy.timer explicitly.'
