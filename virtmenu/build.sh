#!/bin/sh
# Builds virtual-virtman_<version>_amd64.deb in the folder given as $1 (default: here). What goes into it is in stage.sh, together with the RPM.
# Needs genisoimage.
set -eu
cd "$(dirname "$0")"
out=$(realpath "${1:-.}")
d=$(mktemp -d)
trap 'rm -rf "$d"' EXIT
version=$(sed -n 's/^Version: //p' debian/control)
sh stage.sh "$d"
# The rule for SELinux. Ubuntu uses AppArmor.
rm "$d/usr/share/virtmenu/virtmenu.cil"
install -d "$d/DEBIAN"
install -m 644 debian/control debian/conffiles debian/triggers "$d/DEBIAN/"
install -m 755 debian/postinst debian/prerm debian/postrm "$d/DEBIAN/"
dpkg-deb --root-owner-group --build "$d" "$out/virtual-virtman_${version}_amd64.deb"
