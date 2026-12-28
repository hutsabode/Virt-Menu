# The RPM of Virt Menu, for Fedora and openSUSE. build-rpm.sh calls this. It gives the version and the finished files, which are the same as in the DEB.

# Nothing is compiled here, so rpmbuild must not strip programs, compile Python or look for debug symbols.
%global debug_package %{nil}
%global __os_install_post %{nil}

Name:           virtmenu
Version:        %{version}
Release:        1
Summary:        Menu-driven virtual machine manager with GPU passthrough
License:        LicenseRef-Virt-Menu
BuildArch:      x86_64
# What it needs is listed by hand: rpm would find the helper for the VMs, which runs in the VM and not here, and would ask for that one's libraries.
AutoReqProv:    no

# "a or b": Fedora's name first, then openSUSE's. rpm then takes the one that exists.
Requires:       python3 >= 3.12
Requires:       python3-gobject
# openSUSE has the parts for windows and for drawing in packages of their own. On Fedora they are in the one above, which always brings python3-gobject-base.
Requires:       (python3-gobject-Gdk or python3-gobject-base)
Requires:       (python3-gobject-cairo or python3-gobject-base)
Requires:       (python3-cairo or python3-pycairo)
Requires:       (lz4-libs or liblz4-1)
Requires:       python3-xlib
Requires:       (python3-libvirt or python3-libvirt-python)
Requires:       python3-websocket-client
Requires:       (gtk3 or typelib-1_0-Gtk-3_0)
Requires:       (gtk-vnc2 or typelib-1_0-GtkVnc-2_0)
Requires:       (spice-gtk3 or typelib-1_0-SpiceClientGtk-3_0)
Requires:       (vte291 or typelib-1_0-Vte-2_91)
Requires:       (gtksourceview4 or typelib-1_0-GtkSource-4)
Requires:       (NetworkManager-libnm or typelib-1_0-NM-1_0)
Requires:       (libsecret or typelib-1_0-Secret-1)
Requires:       freerdp
Recommends:     xorg-x11-server-Xvfb
Suggests:       (dosbox-staging or dosbox)
Recommends:     (gstreamer1 or typelib-1_0-Gst-1_0)
Recommends:     (gstreamer1-plugins-base or gstreamer-plugins-base)
Recommends:     (pipewire-gstreamer or gstreamer-plugin-pipewire)
Requires:       (libvirt-daemon-kvm or libvirt-daemon-qemu)
Requires:       libvirt-daemon-config-network
Requires:       libvirt-client
Requires:       virt-install
Requires:       (qemu-kvm or qemu-x86)
Requires:       qemu-ui-spice-core
Requires:       qemu-ui-dbus
Requires:       qemu-ui-opengl
Requires:       (qemu-char-spice or qemu-chardev-spice)
Requires:       qemu-audio-spice
Requires:       qemu-audio-dbus
Requires:       qemu-audio-pipewire
Requires:       qemu-audio-jack
Requires:       (qemu-device-display-qxl or qemu-hw-display-qxl)
Requires:       (qemu-device-display-virtio-gpu or qemu-hw-display-virtio-gpu)
Requires:       (qemu-device-display-virtio-vga or qemu-hw-display-virtio-vga)
Requires:       (qemu-device-usb-redirect or qemu-hw-usb-redirect)
Requires:       (qemu-device-usb-host or qemu-hw-usb-host)
Requires:       qemu-img
Requires:       (edk2-ovmf or qemu-ovmf-x86_64)
Requires:       (swtpm-tools or swtpm)
Requires:       virtiofsd
Requires:       (polkit or pkexec)
Requires:       pciutils
Requires:       (openssh-clients or openssh)
Requires:       (libosinfo or osinfo-db-tools)
Requires:       (python3-pyopengl or python3-opengl)
Requires:       bsdtar
Requires:       openssl
Requires:       acl
Requires:       mtools
Requires:       dosfstools
Requires:       (python3-libguestfs or python3-guestfs)
Requires:       ntfs-3g
Requires:       (7zip or p7zip-full)
Requires:       xorriso
Requires:       (gnupg2-verify or gpg2)
Requires:       (libei or libei1)
Requires:       (libxkbcommon or libxkbcommon0)
Requires:       python3-pyOpenSSL
Requires:       (iproute or iproute2)
Requires:       xdg-desktop-portal
Requires:       udisks2
Requires:       (pipewire-utils or pipewire-tools)
Requires:       dracut
# On openSUSE, the bare libraries also answer to the names gtk3, gtksourceview4 and libsecret, and polkit comes without pkexec. The lines above are content with those,
# but then the window does not start and no password can be asked for. So these are named once more, for openSUSE only: distribution-release exists only there.
Requires:       (typelib-1_0-Gtk-3_0 if distribution-release)
Requires:       (typelib-1_0-GtkSource-4 if distribution-release)
Requires:       (typelib-1_0-Secret-1 if distribution-release)
Requires:       (pkexec if distribution-release)
# for the rule in virtmenu.cil
Requires:       (policycoreutils if selinux-policy-targeted)
# Fedora's tool for the kernel options. openSUSE has its own ways, see distro.py.
Requires:       (grubby if fedora-release-common)
Recommends:     virtmenu-drivers
# With this, Virt Menu checks that an Ubuntu image for a new VM is genuine
Recommends:     ubu-keyring
Recommends:     (tigervnc-x11-server or xorg-x11-Xvnc)
# Only a hint: on Fedora it brings 5 GB of programs for AMD cards along. The page of the AI says how to install it.
Suggests:       (llama-cpp or llamacpp)
Recommends:     NetworkManager
Recommends:     (gstreamer1-plugins-good or gstreamer-plugins-good)

%description
Creates and runs KVM virtual machines from a tree of menus, and shows their
SPICE, VNC and RDP screens inside the same resizable window. Sets up single
and multiple GPU passthrough automatically, and can undo it. Shows the
picture of a passed-through graphics card in its window.

%install
cp -a %{staged}/. %{buildroot}/

%files
%config(noreplace) /etc/libvirt/hooks/qemu.d/virtmenu
/usr/bin/virtmenu
/usr/bin/virtmenu-backup
/usr/sbin/virtmenu-gpu
/usr/lib/virtmenu
/usr/lib/systemd/user/virtmenu-backup.service
/usr/lib/systemd/user/virtmenu-backup.timer
/usr/share/applications/virtmenu.desktop
/usr/share/icons/hicolor/scalable/apps/virtmenu.svg
/usr/share/polkit-1/actions/org.virtmenu.policy
/usr/share/virtmenu
%doc /usr/share/doc/virtmenu/README.md

# In all of these, $1 is how many versions of the package are there afterwards: 1 at the first installation or 0 at the removal, 2 or 1 at an update.

%post
# SELinux may keep libvirt from running hooks, the small programs at the start and stop of a VM, which passthrough, boot messages and the sound of PipeWire need.
# Fedora 45, openSUSE Tumbleweed and Leap 16 only watch the service that starts them, and then nothing has to change here. virtmenu.cil is a rule for the day when one
# of them holds the service back. So the kernel is asked first. The copy in /var/lib remembers that the rule was loaded, and which one. A new version replaces it.
if [ -e /var/lib/virtmenu/selinux.cil ]; then
    cmp -s /usr/share/virtmenu/virtmenu.cil /var/lib/virtmenu/selinux.cil && load= || load=1
elif /usr/sbin/virtmenu-gpu selinux-blocks; then load=1
else load=
fi
if [ -n "$load" ]; then
    if semodule -X 200 -i /usr/share/virtmenu/virtmenu.cil; then
        install -D -m 644 /usr/share/virtmenu/virtmenu.cil /var/lib/virtmenu/selinux.cil
        echo "virtmenu: SELinux has a new rule, virtmenu, which lets libvirt run its scripts at the start and stop of VMs. Passthrough needs it on this system."
    else
        echo "virtmenu: SELinux did not take the rule for passthrough. To try again: sudo semodule -X 200 -i /usr/share/virtmenu/virtmenu.cil"
    fi
fi
# The first RPMs, from 1.58.0 on, turned on SELinux's switch virt_hooks_unconfined instead, and left this file to remember it. It only helps hooks for networks, so it goes off again,
# unless there are such hooks by now.
if [ -e /var/lib/virtmenu/selinux-hooks ]; then
    [ -n "$(find /etc/libvirt/hooks -path '*network*' -type f 2>/dev/null)" ] || setsebool -P virt_hooks_unconfined 0 || :
    rm -f /var/lib/virtmenu/selinux-hooks
fi
# libvirt only notices a new hook folder when it starts. Running VMs are not affected.
if [ -d /run/systemd/system ]; then
    systemctl try-restart libvirtd.service virtqemud.service 2>/dev/null || :
    # The service for the wheel runs on with the old program otherwise
    systemctl try-restart virtmenu-wheel.service 2>/dev/null || :
fi
# Only root may look into libvirt's folders on Fedora. The window has to see the hooks and the boot messages there.
/usr/sbin/virtmenu-gpu open-folders || :
# QEMU may only read discs in its own folder.
install -D -m 644 /usr/lib/virtmenu/helper/virtmenu-helper.iso /var/lib/libvirt/images/virtmenu-helper.iso || :
/usr/sbin/virtmenu-gpu tools-disc || echo "virtmenu: the Deskflow CD has only Virt Menu's helper this time."
[ ! -x /usr/sbin/restorecon ] || /usr/sbin/restorecon -F /var/lib/libvirt/images/virtmenu-helper.iso || :
# Picture memory that VMs of earlier versions left behind.
/usr/sbin/virtmenu-gpu free || :
# The person installing this wants to manage VMs without a password each time.
user=${SUDO_USER:-}
if [ -z "$user" ] && [ -n "${PKEXEC_UID:-}" ]; then user=$(getent passwd "$PKEXEC_UID" | cut -d: -f1); fi
if [ -n "$user" ] && [ "$user" != root ] && getent group libvirt >/dev/null && ! id -nG "$user" | tr ' ' '\n' | grep -qx libvirt; then
    usermod -aG libvirt "$user" && echo "virtmenu: log out and back in once, so that $user may manage virtual machines." || :
fi

%posttrans
# openSUSE installs libvirt without starting it, and leaves its usual network for VMs off. Ubuntu and Fedora do both by themselves. Without it, Virt Menu would find no
# libvirt until the next restart, and new VMs would not start for lack of a network. This is done once, at the first installation: whoever turns something off later
# keeps it off. It stands here and not in %%post, because by now all other packages are ready.
if [ "$1" = 1 ] && [ -d /run/systemd/system ] && grep -qs "^ID.*suse" /etc/os-release; then
    systemctl daemon-reload || :
    for unit in virtlogd virtlockd virtqemud virtnetworkd virtnodedevd virtsecretd virtstoraged virtnwfilterd; do
        ! systemctl is-enabled --quiet $unit.socket 2>/dev/null || systemctl start $unit.socket || :
    done
    if virsh -q -c qemu:///system net-info default 2>/dev/null | grep -q '^Autostart:.*no'; then
        virsh -q -c qemu:///system net-autostart default >/dev/null && virsh -q -c qemu:///system net-start default >/dev/null &&
            echo "virtmenu: libvirt's network \"default\" is on now and starts with the computer, so that VMs have a network." || :
    fi
fi

# The driver disc comes from another package. Whenever it changes, the Deskflow CD is made anew with what is on it.
%triggerin -- virtmenu-drivers
/usr/sbin/virtmenu-gpu tools-disc || echo "virtmenu: the Deskflow CD has only Virt Menu's helper this time."

%triggerpostun -- virtmenu-drivers
[ ! -x /usr/sbin/virtmenu-gpu ] || /usr/sbin/virtmenu-gpu tools-disc || :

%preun
if [ "$1" = 0 ]; then
    # Never leave a machine reserving hardware for a program that is gone.
    if [ -s /etc/virtmenu/reserved.json ] || { [ -s /etc/virtmenu/plans.json ] && ! grep -qx '{}' /etc/virtmenu/plans.json; }; then
        if ! /usr/sbin/virtmenu-gpu undo all; then
            echo "virtmenu: shut down the VMs that use passthrough, then remove the package again." >&2
            exit 1
        fi
    fi
    [ ! -e /etc/systemd/system/virtmenu-wheel.service ] || /usr/sbin/virtmenu-gpu wheel off || :
fi
# Python's own copies of the program, which no package knows about
find /usr/lib/virtmenu -name __pycache__ -type d -prune -exec rm -rf {} + 2>/dev/null || :

%postun
if [ "$1" = 0 ]; then
    # What the program made for itself. The setups and backups of the VMs' definitions in /etc/virtmenu stay.
    # Our rule for SELinux goes, too, also when somebody loaded it by hand as "check-system" advises
    if [ -x /usr/sbin/semodule ] && semodule -l 2>/dev/null | grep -qx virtmenu; then semodule -X 200 -r virtmenu || :; fi
    rm -f /var/lib/virtmenu/selinux.cil
    rm -rf /var/lib/virtmenu/tools
    rmdir --ignore-fail-on-non-empty /var/lib/virtmenu 2>/dev/null || :
    # a VM whose drive still holds the helper disc would not start without it
    grep -qs virtmenu-helper.iso /etc/libvirt/qemu/*.xml || rm -f /var/lib/libvirt/images/virtmenu-helper.iso
fi
