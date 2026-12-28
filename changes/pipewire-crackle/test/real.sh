# End to end: real libvirtd, Virt Menu's own hook, PipeWire of an ordinary person, and Virt Menu as that person on qemu:///system
id desk >/dev/null 2>&1 || useradd -m -u 1000 -s /bin/bash desk
usermod -aG libvirt desk
S=${1:-n3}
rm -rf /usr/lib/virtmenu; mkdir -p /usr/lib/virtmenu; cp -r /root/$S/virtmenu /usr/lib/virtmenu/virtmenu
install -m755 /root/$S/data/virtmenu-gpu /usr/sbin/; install -D -m755 /root/$S/data/libvirt-hook /etc/libvirt/hooks/qemu.d/virtmenu
cat > /etc/libvirt/libvirtd.conf <<X
unix_sock_group = "libvirt"
unix_sock_rw_perms = "0770"
auth_unix_ro = "none"
auth_unix_rw = "none"
X
cat > /etc/libvirt/qemu.conf <<X
security_driver = "none"
cgroup_controllers = []
namespaces = []
X
mkdir -p /run/user/1000 /var/log/libvirt; chown desk /run/user/1000; chmod 700 /run/user/1000
pgrep -x virtlogd >/dev/null || virtlogd -d
pgrep -x libvirtd >/dev/null || libvirtd -d; sleep 3
cat > /home/desk/pw.sh <<'X'
export XDG_RUNTIME_DIR=/run/user/1000
dbus-daemon --session --address=unix:path=$XDG_RUNTIME_DIR/bus --fork; export DBUS_SESSION_BUS_ADDRESS=unix:path=$XDG_RUNTIME_DIR/bus
setsid pipewire >/tmp/dpw.log 2>&1 & sleep 1; setsid wireplumber >/tmp/dwp.log 2>&1 & sleep 2
pw-cli create-node adapter '{ factory.name=support.null-audio-sink node.name=speaker media.class=Audio/Sink object.linger=true audio.position=[FL FR] audio.rate=48000 monitor.channel-volumes=true }'
X
pgrep -u desk -x pipewire >/dev/null || su desk -c 'bash /home/desk/pw.sh'
sleep 1; ls -la /run/user/1000; su desk -c 'virsh -c qemu:///system version | tail -3; virsh -c qemu:///system list --all'
