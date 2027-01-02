#!/bin/sh
# Builds the RPM for Fedora and openSUSE:   sh build-rpm.sh [folder for the result]
# and the one with the Windows drivers, out of its DEB:   sh build-rpm.sh drivers virtmenu-drivers_<version>_all.deb [folder for the result]
# and the one with usbshare for Windows, the same way:         sh build-rpm.sh usbshare virtmenu-usbshare_<version>_all.deb [folder for the result]
# Works on Ubuntu and on Fedora. Needs genisoimage and rpmbuild (Ubuntu: rpm, Fedora: rpm-build), and dpkg-deb for the drivers and usbshare.
set -eu
what=virtmenu
case "${1:-}" in drivers|usbshare) what=$1 deb=$(realpath "$2"); shift 2;; esac
out=$(realpath "${1:-.}")
cd "$(dirname "$0")"
top=$(mktemp -d)
trap 'rm -rf "$top"' EXIT
files="$top/files"
mkdir -p "$files"
chmod 755 "$files"
if [ $what != virtmenu ]; then
    version=$(dpkg-deb -f "$deb" Version)
    dpkg-deb -x "$deb" "$files"
else
    version=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' virtmenu/__init__.py)        # the same place that the program itself reads
    sh stage.sh "$files"
    # AppArmor's rule for the sound. These systems use SELinux, whose own rules allow it already.
    rm -r "$files/etc/apparmor.d"
    # On Fedora /usr/sbin is only a link to /usr/bin. pkexec follows it and looks for the permission of the file at the end, so there is one for that place, too.
    # Without it, every change would ask for the password again, with pkexec's own words instead of ours.
    policy="$files/usr/share/polkit-1/actions/org.virtmenu.policy"
    sed -n '/<action /,/<\/action>/p' "$policy" | sed 's/id="org.virtmenu.gpu"/id="org.virtmenu.gpu.bin"/; s,/usr/sbin/,/usr/bin/,' > "$top/second"
    sed -i "/<\/action>/r $top/second" "$policy"
fi
[ -n "$version" ] || { echo "The version was not found." >&2; exit 1; }
# rpmbuild on Ubuntu has no list of installed RPMs to check needs against, and nothing here is compiled, so --nodeps is right.
# The format is fixed: rpm 6, as on Ubuntu 26.04, would make its new format 6 with another compression, which older systems can't read. Every system reads this one.
rpmbuild -bb --nodeps --quiet --define "_topdir $top" --define "version $version" --define "staged $files" --define "_build_id_links none" --define "_rpmformat 4" --define "_binary_payload w9.gzdio" \
    --target "$([ $what = virtmenu ] && echo x86_64 || echo noarch)" "rpm/$what.spec"
find "$top/RPMS" -name '*.rpm' -exec cp {} "$out/" \; -exec sh -c 'echo "$1/$(basename "$2")"' _ "$out" {} \;
