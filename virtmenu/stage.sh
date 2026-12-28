#!/bin/sh
# Puts every file of Virt Menu where it belongs, below the folder given as $1. build.sh makes the DEB from that, and build-rpm.sh the RPM,
# so both installers always hold the same program.
# The helpers for the VMs come from helper/bin, which helper/build.sh and helper/build-linux.sh fill:
#   helper/bin/linux/virtmenu-helper
#   helper/bin/windows/virtmenu-helper.exe
# Needs genisoimage.
set -eu
# The same permissions in the installers, whatever the person who builds them has set for new files.
umask 022
cd "$(dirname "$0")"
d=$(realpath "$1")
chmod 755 "$d"
install -d "$d/usr/lib/virtmenu/virtmenu" "$d/usr/lib/virtmenu/helper/linux" "$d/usr/lib/virtmenu/helper/windows"
install -m 644 virtmenu/*.py virtmenu/*.json virtmenu/*.md "$d/usr/lib/virtmenu/virtmenu/"
install -d "$d/usr/lib/virtmenu/virtmenu/styles"
install -m 644 virtmenu/styles/*.xml "$d/usr/lib/virtmenu/virtmenu/styles/"
# The page that shows Virt Menu in a VM's browser, with noVNC (MPL 2.0) and pako (MIT) and their licences
cp -r virtmenu/in_vm_page "$d/usr/lib/virtmenu/virtmenu/"
chmod -R u=rwX,go=rX "$d/usr/lib/virtmenu/virtmenu/in_vm_page"
# Ubuntu's public key for its images, from its package ubuntu-keyring. Not every system has a package with it, and without it no download could be checked.
install -m 644 data/ubuntu-cloudimage-keyring.gpg "$d/usr/lib/virtmenu/"
install -m 755 data/vfio-bind "$d/usr/lib/virtmenu/vfio-bind"
install -m 755 data/virtmenu-share "$d/usr/lib/virtmenu/virtmenu-share"
install -m 755 helper/bin/linux/virtmenu-helper "$d/usr/lib/virtmenu/helper/linux/"
install -m 644 helper/bin/windows/virtmenu-helper.exe "$d/usr/lib/virtmenu/helper/windows/"
disc="$d/disc"
install -d "$disc"
cp -r "$d/usr/lib/virtmenu/helper/windows/." "$disc/"
install -m 755 helper/bin/linux/virtmenu-helper "$disc/virtmenu-helper-linux"
install -m 755 helper/install.sh "$disc/install.sh"
install -d "$disc/source"
install -m 644 helper/*.c helper/*.h helper/*.sh helper/helper.rc helper/helper.manifest helper/helper.ico helper/BUILD.md "$disc/source/"
genisoimage -quiet -J -r -V VIRTMENU -o "$d/usr/lib/virtmenu/helper/virtmenu-helper.iso" "$disc"
rm -rf "$disc"
install -D -m 755 data/virtmenu "$d/usr/bin/virtmenu"
install -D -m 755 data/virtmenu-gpu "$d/usr/sbin/virtmenu-gpu"
install -D -m 755 data/virtmenu-backup "$d/usr/bin/virtmenu-backup"
# The timer for automatic backups. It belongs to each person and is off until they choose one, see backup.set_timer()
install -D -m 644 data/virtmenu-backup.service "$d/usr/lib/systemd/user/virtmenu-backup.service"
install -D -m 644 data/virtmenu-backup.timer "$d/usr/lib/systemd/user/virtmenu-backup.timer"
install -D -m 755 data/libvirt-hook "$d/etc/libvirt/hooks/qemu.d/virtmenu"
install -D -m 644 data/apparmor-sound "$d/etc/apparmor.d/abstractions/libvirt-qemu.d/virtmenu"
install -D -m 644 data/virtmenu.cil "$d/usr/share/virtmenu/virtmenu.cil"
install -D -m 644 data/org.virtmenu.policy "$d/usr/share/polkit-1/actions/org.virtmenu.policy"
install -D -m 644 data/virtmenu.desktop "$d/usr/share/applications/virtmenu.desktop"
install -D -m 644 data/virtmenu.svg "$d/usr/share/icons/hicolor/scalable/apps/virtmenu.svg"
install -D -m 644 README.md "$d/usr/share/doc/virtmenu/README.md"
