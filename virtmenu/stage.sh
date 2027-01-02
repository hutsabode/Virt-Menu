#!/bin/sh
# Puts every file of virtual-virtman where it belongs, below the folder given as $1. build.sh makes the DEB from that, and build-rpm.sh the RPM,
# so both installers always hold the same program.
# The helpers for the VMs come from helper/bin, which helper/build.sh and helper/build-linux.sh fill:
#   helper/bin/linux/virtmenu-helper
#   helper/bin/linux/virtmenu-rdp      (from helper/rdp/build.sh)
#   helper/bin/windows/virtmenu-helper.exe
# Needs genisoimage and glib-compile-schemas.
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
# The page that shows virtual-virtman in a VM's browser, with noVNC (MPL 2.0) and pako (MIT) and their licences
cp -r virtmenu/in_vm_page "$d/usr/lib/virtmenu/virtmenu/"
chmod -R u=rwX,go=rX "$d/usr/lib/virtmenu/virtmenu/in_vm_page"
# Ubuntu's public key for its images, from its package ubuntu-keyring. Not every system has a package with it, and without it no download could be checked.
install -m 644 data/ubuntu-cloudimage-keyring.gpg "$d/usr/lib/virtmenu/"
install -m 755 data/vfio-bind "$d/usr/lib/virtmenu/vfio-bind"
install -m 755 data/usb-setup "$d/usr/lib/virtmenu/usb-setup"
install -m 755 data/virtmenu-askpass "$d/usr/lib/virtmenu/virtmenu-askpass"
install -m 755 data/virtmenu-share "$d/usr/lib/virtmenu/virtmenu-share"
install -m 755 helper/bin/linux/virtmenu-helper "$d/usr/lib/virtmenu/helper/linux/"
# RDP for the screens of connected computers, see virtmenu/rdp_there.py and helper/rdp. virtual-virtman sends it to them. It holds FreeRDP (Apache 2.0) and OpenSSL (Apache 2.0)
install -m 755 helper/bin/linux/virtmenu-rdp "$d/usr/lib/virtmenu/helper/linux/"
install -d "$d/usr/lib/virtmenu/helper/rdp"
install -m 644 helper/rdp/* "$d/usr/lib/virtmenu/helper/rdp/"
install -m 644 helper/bin/windows/virtmenu-helper.exe "$d/usr/lib/virtmenu/helper/windows/"
disc="$d/disc"
install -d "$disc"
cp -r "$d/usr/lib/virtmenu/helper/windows/." "$disc/"
install -m 755 helper/bin/linux/virtmenu-helper "$disc/virtmenu-helper-linux"
install -m 755 helper/install.sh "$disc/install.sh"
install -d "$disc/source"
install -m 644 helper/*.c helper/*.h helper/*.sh helper/helper.rc helper/helper.manifest helper/helper.ico helper/BUILD.md "$disc/source/"
install -d "$disc/source/tls"
install -m 644 helper/tls/* "$disc/source/tls/"
# Its name in the VM has the version, so that everybody sees at once which disc it is. Joliet allows 16 letters
genisoimage -quiet -J -r -V "VV_$(sed -n 's/^#define HELPER_NUMBERS *//p' helper/version.h | cut -d, -f1-3 | tr , _)" -o "$d/usr/lib/virtmenu/helper/virtmenu-helper.iso" "$disc"
rm -rf "$disc"
install -D -m 755 data/virtmenu "$d/usr/bin/virtmenu"
# The commands by the program's present name. The old ones stay, because services, scripts and people use them
for part in "" -backup -settings -speed; do ln -s "virtmenu$part" "$d/usr/bin/virtual-virtman$part"; done
# The program was the package virtmenu until version 1.100. dpkg lets that package go without its removal script, which would take passthrough away from all VMs, but only
# when each of its files is in this package, too. These five were in older versions and are not used any more
for old in jack layout scope system system_pages; do echo "# Not used any more, see stage.sh." > "$d/usr/lib/virtmenu/virtmenu/sound_$old.py"; done
install -D -m 755 data/virtmenu-gpu "$d/usr/sbin/virtmenu-gpu"
install -D -m 755 data/virtmenu-backup "$d/usr/bin/virtmenu-backup"
install -D -m 755 data/virtmenu-settings "$d/usr/bin/virtmenu-settings"
# The speed test for Move Programs, also for computers without a VM
install -D -m 755 data/virtmenu-speed "$d/usr/bin/virtmenu-speed"
install -D -m 755 data/virtmenu-pair "$d/usr/bin/virtmenu-pair"
# Keeps the cables of the sound graph in place. The window turns its service on when somebody connects something
install -D -m 755 data/virtmenu-sound "$d/usr/bin/virtmenu-sound"
install -D -m 644 data/virtmenu-sound.service "$d/usr/lib/systemd/user/virtmenu-sound.service"
# In every desktop session it waits for a computer that wants to connect. Where the VMs are not shared, it ends at once
install -D -m 644 data/virtmenu-pair.desktop "$d/etc/xdg/autostart/virtmenu-pair.desktop"
# The timer for automatic backups. It belongs to each person and is off until they choose one, see backup.set_timer()
install -D -m 644 data/virtmenu-backup.service "$d/usr/lib/systemd/user/virtmenu-backup.service"
install -D -m 644 data/virtmenu-backup.timer "$d/usr/lib/systemd/user/virtmenu-backup.timer"
# The service for the USB devices of other computers. It runs only while it is used
install -D -m 644 data/virtmenu-usb.socket "$d/usr/lib/systemd/system/virtmenu-usb.socket"
install -D -m 644 data/virtmenu-usb.service "$d/usr/lib/systemd/system/virtmenu-usb.service"
install -D -m 755 data/libvirt-hook "$d/etc/libvirt/hooks/qemu.d/virtmenu"
install -D -m 644 data/apparmor-sound "$d/etc/apparmor.d/abstractions/libvirt-qemu.d/virtmenu"
install -D -m 644 data/virtmenu.cil "$d/usr/share/virtmenu/virtmenu.cil"
install -D -m 644 data/org.virtmenu.policy "$d/usr/share/polkit-1/actions/org.virtmenu.policy"
install -D -m 644 data/virtmenu.desktop "$d/usr/share/applications/virtmenu.desktop"
# The part of Move Programs that runs inside GNOME. It does nothing until the person turns it on there
install -d "$d/usr/share/gnome-shell/extensions/programs@virtual-virtman"
install -m 644 data/gnome-extension/* "$d/usr/share/gnome-shell/extensions/programs@virtual-virtman/"
# AmigaGadget, a program of its own under the GPL 2 or later. Not among GNOME's extensions, or it could not be installed beside its own package, see virtmenu/depth_gadget.py
install -d "$d/usr/share/virtmenu/depth-gadget/schemas" "$d/usr/share/virtmenu/far-kit"
install -m 644 data/far-kit/* "$d/usr/share/virtmenu/far-kit/"       # the folder for a computer without MeshCentral, see far_hand.py
install -m 644 data/depth-gadget/*.js data/depth-gadget/metadata.json data/depth-gadget/LICENSE "$d/usr/share/virtmenu/depth-gadget/"
install -m 644 data/depth-gadget/schemas/*.xml "$d/usr/share/virtmenu/depth-gadget/schemas/"
glib-compile-schemas --strict "$d/usr/share/virtmenu/depth-gadget/schemas"
install -D -m 644 data/virtmenu.svg "$d/usr/share/icons/hicolor/scalable/apps/virtmenu.svg"
install -D -m 644 README.md "$d/usr/share/doc/virtmenu/README.md"
