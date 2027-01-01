#!/bin/sh
# Builds the package for Ubuntu and Debian, and the same extension as a zip for other systems with GNOME. Needs dpkg-deb, python3 and glib-compile-schemas.
set -e
cd "$(dirname "$0")"
V=$(python3 -c "import json; print(json.load(open('extension/metadata.json'))['version-name'])")
T=$(mktemp -d); E=$T/usr/share/gnome-shell/extensions/depth-gadget@hutsabode
mkdir -p "$E" ../dist "$T/DEBIAN"
cp -r extension/* "$E"; glib-compile-schemas --strict "$E/schemas"
install -Dm755 pkg/depth-gadget "$T/usr/bin/depth-gadget"
install -Dm644 pkg/depth-gadget.desktop "$T/usr/share/applications/depth-gadget.desktop"
install -Dm644 pkg/depth-gadget-first.desktop "$T/etc/xdg/autostart/depth-gadget-first.desktop"
install -Dm644 pkg/depth-gadget.svg "$T/usr/share/icons/hicolor/scalable/apps/depth-gadget.svg"
cat > "$T/DEBIAN/control" <<C
Package: depth-gadget
Version: $V
Architecture: all
Maintainer: hutsabode <hutsabode@users.noreply.github.com>
Depends: gnome-shell (>= 46)
Recommends: zenity
Section: gnome
Priority: optional
Description: The Amiga's front/back button for your windows
 A button in the upper right corner of every screen, and one in the window list.
 Each click brings the next window of that screen to the front.
C
find "$T" -type d -exec chmod 755 {} +
dpkg-deb --root-owner-group --build "$T" ../dist/depth-gadget_${V}_all.deb
(cd "$E" && python3 -m zipfile -c "$OLDPWD/../dist/depth-gadget-$V-gnome.zip" *)
rm -rf "$T"
