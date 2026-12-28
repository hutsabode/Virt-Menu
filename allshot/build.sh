#!/bin/sh
# Builds allshot_<version>_amd64.deb in the folder given as $1 (default: here). Needs dosfstools and mtools.
set -eu
cd "$(dirname "$0")"
out=$(realpath "${1:-.}")
d=$(mktemp -d)
b=$(mktemp -d)
trap 'rm -rf "$d" "$b"' EXIT
# The helper is the same file in Virt Menu and All Shot, so it is not built here. helper/source/ builds the very same files.
(cd helper/bin && sha256sum --quiet -c ../SHA256SUMS)
truncate -s 16M "$b/helper.img"
mkfs.fat -F 16 -n ALLSHOT "$b/helper.img" >/dev/null
export MTOOLS_SKIP_CHECK=1
mmd -i "$b/helper.img" ::files
mcopy -i "$b/helper.img" helper/bin/virtmenu-helper.exe "::Windows 11 helper.exe"
mcopy -i "$b/helper.img" helper/bin/virtmenu-helper ::files/virtmenu-helper-linux
mcopy -i "$b/helper.img" data/ubuntu-helper.sh ::ubuntu-helper.sh
version=$(sed -n 's/^Version: //p' debian/control)
id=io.github.allshot.AllShot
chmod 755 "$d"
install -d "$d/DEBIAN" "$d/usr/lib/allshot/allshot"
install -m 644 allshot/*.py "$d/usr/lib/allshot/allshot/"
install -D -m 755 data/allshot "$d/usr/bin/allshot"
install -D -m 644 "data/$id.desktop" "$d/usr/share/applications/$id.desktop"
install -D -m 644 "data/$id.service" "$d/usr/share/dbus-1/services/$id.service"
install -D -m 644 "data/$id.svg" "$d/usr/share/icons/hicolor/scalable/apps/$id.svg"
install -D -m 644 README.md "$d/usr/share/doc/allshot/README.md"
install -D -m 644 "$b/helper.img" "$d/var/lib/allshot/helper.img"
install -m 644 helper/SHA256SUMS "$d/var/lib/allshot/"
install -m 644 debian/control "$d/DEBIAN/"
install -m 755 debian/postinst "$d/DEBIAN/"
dpkg-deb --root-owner-group --build "$d" "$out/allshot_${version}_amd64.deb"
