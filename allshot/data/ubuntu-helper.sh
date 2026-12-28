#!/bin/sh
# For Ubuntu 26.04 and other Linux VMs with systemd. Run it from the ALLSHOT drive: sudo sh ubuntu-helper.sh
set -e
if [ "$(id -u)" != 0 ]; then
    echo "Run this with sudo: sudo sh $0"
    exit 1
fi
new=$(mktemp -d)
trap 'rm -rf "$new"' EXIT
cp "$(dirname "$0")/files/virtmenu-helper-linux" "$new/virtmenu-helper"      # the drive may not allow running programs
chmod 755 "$new/virtmenu-helper"
"$new/virtmenu-helper" "${1:-install}"
