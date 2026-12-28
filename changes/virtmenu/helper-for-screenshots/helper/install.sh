#!/bin/sh
# For Linux VMs with systemd, such as Ubuntu 26.04. Run it from the disc: sudo sh install.sh
set -e
if [ "$(id -u)" != 0 ]; then
    echo "Run this with sudo: sudo sh install.sh"
    exit 1
fi
new=$(mktemp -d)
trap 'rm -rf "$new"' EXIT
cp "$(dirname "$0")/virtmenu-helper-linux" "$new/virtmenu-helper"
chmod 755 "$new/virtmenu-helper"
"$new/virtmenu-helper" install
