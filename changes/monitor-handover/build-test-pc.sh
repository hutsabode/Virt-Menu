set -e
M=http://archive.ubuntu.com/ubuntu
mmdebstrap --variant=apt --mode=root --components=main,universe --skip=check/qemu \
 --aptopt='APT::Install-Recommends "false"' \
 --include=systemd,systemd-sysv,udev,dbus,dbus-user-session,linux-image-generic,gnome-shell,gdm3,mutter-common-bin,gnome-session,ubuntu-session,dracut,python3,python3-gi,python3-libvirt,libvirt-daemon-system,libvirt-clients,qemu-system-x86,kmod,procps,libgl1-mesa-dri,xwayland,dbus-x11,python3-dbus,fonts-dejavu-core,adwaita-icon-theme,psmisc,strace \
 resolute root.tar "deb $M resolute main universe" "deb $M resolute-updates main universe"
