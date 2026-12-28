#!/bin/sh
# Builds virtmenu-drivers_<version>_all.deb: one CD image with everything that is on Fedora's virtio-win disc, except the debug
# symbols (*.pdb), and with Virt Menu's helper for the picture of a graphics card.
#   sh build-drivers.sh virtio-win-0.1.302.iso [folder for the result]
# Needs xorriso, bsdtar and openssl.
set -eu
iso=$(realpath "$1")
out=$(realpath "${2:-.}")
cd "$(dirname "$0")"
version=$(bsdtar -xOf "$iso" data/info.json | sed -n 's/.*"version": *"\([0-9.]*\)".*/\1/p' | head -1)
[ -n "$version" ] || version=$(xorriso -indev "$iso" -pvd_info 2>/dev/null | sed -n "s/^Volume Id *: *virtio-win-\([0-9.]*\).*/\1/p")
[ -n "$version" ] || { echo "This is not Fedora's virtio-win disc."; exit 1; }
d=$(mktemp -d)
trap 'chmod -R u+w "$d"; rm -rf "$d"' EXIT
chmod 755 "$d"
disc="$d/disc"
mkdir "$disc"
bsdtar -x -f "$iso" -C "$disc" --no-same-owner --no-same-permissions --exclude '*.pdb'
chmod -R u+w "$disc"
[ "$(bsdtar -tvf "$iso" | grep -v '^d' | grep -vc '\.pdb\( link to .*\)\?$')" = "$(find "$disc" -type f | wc -l)" ] || { echo "Files are missing."; exit 1; }
# Windows Setup looks for this folder on every drive, and puts the drivers in it into the Windows that it installs
for name in viostor vioscsi NetKVM; do
    openssl smime -verify -noverify -inform der -in "$disc/$name/w11/amd64/$(echo "$name" | tr A-Z a-z).cat" -out /dev/null
    mkdir -p "$disc/\$WinPEDriver\$/$name"
    cp "$disc/$name/w11/amd64/"* "$disc/\$WinPEDriver\$/$name/"
done
install -d "$disc/virtmenu/source"
install -m 644 helper/bin/windows/virtmenu-helper.exe "$disc/virtmenu/"
install -m 755 helper/bin/linux/virtmenu-helper "$disc/virtmenu/virtmenu-helper-linux"
install -m 755 helper/install.sh "$disc/virtmenu/"
install -m 644 helper/*.c helper/*.h helper/*.sh helper/helper.rc helper/helper.manifest helper/helper.ico helper/BUILD.md "$disc/virtmenu/source/"
sed "s/@VERSION@/$version/" drivers-disc/README.txt > "$disc/README-VIRTMENU.txt"
install -d "$d/pkg/DEBIAN" "$d/pkg/var/lib/virtmenu" "$d/pkg/usr/share/doc/virtmenu-drivers"
xorriso -as mkisofs -quiet -J -joliet-long -r -V VIRTMENU -o "$d/pkg/var/lib/virtmenu/virtmenu-drivers.iso" "$disc"
echo "$version" > "$d/pkg/var/lib/virtmenu/virtmenu-drivers.version"
chmod 644 "$d/pkg/var/lib/virtmenu/"*
install -m 644 "$disc/virtio-win_license.txt" "$d/pkg/usr/share/doc/virtmenu-drivers/copyright"
install -m 644 "$disc/README-VIRTMENU.txt" "$d/pkg/usr/share/doc/virtmenu-drivers/README.txt"
sed "s/@VERSION@/$version/" drivers-disc/control > "$d/pkg/DEBIAN/control"
dpkg-deb --root-owner-group -Zxz --build "$d/pkg" "$out/virtmenu-drivers_${version}_all.deb"
