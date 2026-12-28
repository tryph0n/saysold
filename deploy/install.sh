#!/bin/bash
# Prepares the server: Debian 13 or Ubuntu 24.04, as root.
# Safe to run again, for example when a file of deploy/ has changed.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
export DEBIAN_FRONTEND=noninteractive  # no question in the middle

# uv builds the environment of each version from uv.lock. Root runs what is installed here, so the archive
# must match a SHA-256 written below (from https://github.com/astral-sh/uv/releases/tag/0.14.0) before anything
# is unpacked. It goes in its own folder: another uv on the server is left alone. Same version: nothing to do.
UV_VERSION=0.14.0
case "$(uname -m)" in
    x86_64) UV_ARCHIVE=uv-x86_64-unknown-linux-gnu
        UV_SHA256=5ef099434875a9c9178db4c6d058b829f9b0619aaf9258ee38dec848acc216b9 ;;
    aarch64) UV_ARCHIVE=uv-aarch64-unknown-linux-gnu
        UV_SHA256=8c02faed8eca1fba99194a9ee56c4795ff78d894bb28559cc2898257d7a88fef ;;
    *) echo "No uv $UV_VERSION is listed for $(uname -m): only x86_64 and aarch64. Nothing installed." >&2; exit 1 ;;
esac

apt-get update
apt-get install -y python3 git curl gpg age rclone adduser unattended-upgrades

if [ "$(/opt/saysold/bin/uv --version 2>/dev/null | cut -d" " -f1,2)" != "uv $UV_VERSION" ]; then
    scratch=$(mktemp -d)
    trap 'rm -rf "$scratch"' EXIT
    curl -fsSL -o "$scratch/uv.tar.gz" "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/$UV_ARCHIVE.tar.gz"
    echo "$UV_SHA256  $scratch/uv.tar.gz" | sha256sum --check --status ||
        { echo "The uv archive does not match its SHA-256. Nothing installed." >&2; exit 1; }
    tar -xzf "$scratch/uv.tar.gz" -C "$scratch" "$UV_ARCHIVE/uv"
    # A new name, then a rename: a copy cut short never takes the place of uv.
    install -d /opt/saysold/bin
    install -m 755 "$scratch/$UV_ARCHIVE/uv" /opt/saysold/bin/uv.new
    mv -f /opt/saysold/bin/uv.new /opt/saysold/bin/uv
fi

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
