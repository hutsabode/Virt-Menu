#!/bin/sh
# Builds virtmenu-usbshare_<version>_all.deb: usbshare's installer for Windows, which tools_disc.py puts onto the Deskflow CD.
#   sh build-usbshare.sh USB-Device-Share-<version>-x64.msi <folder with usbshare's source> [folder for the result]
# The .msi is made by usbshare itself, on Linux: bash packaging/windows/build-msi.sh in its source.
# It is a package of its own because it is about 15 times as large as virtual-virtman and changes only with usbshare.
set -eu
msi=$(realpath "$1") source=$(realpath "$2") out=$(realpath "${3:-.}")
cd "$(dirname "$0")"
version=$(sed -n 's/^VERSION := //p' "$source/Makefile")
case $(basename "$msi") in *-"$version"-*) ;; *) echo "The installer and the source are not the same version." >&2; exit 1;; esac
d=$(mktemp -d)
trap 'rm -rf "$d"' EXIT
chmod 755 "$d"
install -d "$d/DEBIAN"
install -D -m 644 "$msi" "$d/var/lib/virtmenu/virtmenu-usbshare.msi"
doc="$d/usr/share/doc/virtmenu-usbshare"
install -D -m 644 "$source/packaging/debian/copyright" "$doc/copyright"
# What is inside it by others, and where their sources are
install -m 644 "$source/packaging/windows/driver/README.txt" "$doc/usb-driver.txt"
sed "s/@VERSION@/$version/" usbshare/control > "$d/DEBIAN/control"
dpkg-deb --root-owner-group -Zxz --build "$d" "$out/virtmenu-usbshare_${version}_all.deb"
