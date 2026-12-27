#!/bin/bash
# Prepares the server: Debian 13 or Ubuntu 24.04, as root.
# Safe to run again, for example when a file of deploy/ has changed.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
export DEBIAN_FRONTEND=noninteractive  # no question in the middle

apt-get update
apt-get install -y python3-venv git curl gpg age rclone adduser unattended-upgrades

# Caddy from its own repository (https://caddyserver.com/docs/install): the one of Debian and Ubuntu is old.
curl -fsSL https://dl.cloudsmith.io/public/caddy/stable/gpg.key |
    gpg --dearmor --yes -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -fsSL https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt > /etc/apt/sources.list.d/caddy-stable.list
chmod o+r /usr/share/keyrings/caddy-stable-archive-keyring.gpg /etc/apt/sources.list.d/caddy-stable.list
apt-get update
apt-get install -y caddy

# Settings and copies: root only. The folder and the Linux user of a business come with "saysold add".
install -d -m 700 /etc/saysold /var/backups/saysold
install -d /opt/saysold/releases /opt/saysold/live /etc/caddy/saysold
if [ ! -e /etc/saysold/backup.conf ]; then
    cat > /etc/saysold/backup.conf << 'END'
# Public key that locks the copies (age-keygen, on your computer). The private key never comes here.
BACKUP_KEY=
# Where they go: a remote of /etc/saysold/rclone.conf, then the bucket or folder. Example: offsite:my-bucket
BACKUP_TO=
# Optional: address called after each good backup, by a service that warns you when the call does not come.
BACKUP_PING=
END
    install -m 600 /dev/null /etc/saysold/rclone.conf
fi

install -m 644 Caddyfile /etc/caddy/Caddyfile
install -m 644 saysold@.service saysold-backup.service saysold-backup.timer /etc/systemd/system/
ln -sf "$PWD/saysold" /usr/local/bin/saysold
systemctl daemon-reload
systemctl enable --now saysold-backup.timer
systemctl restart caddy  # not reload: the address where Caddy takes its orders may have changed
echo 'Ready. Next: saysold add shop1 shop1.example.com "Shop One"'
