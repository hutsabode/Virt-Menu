#!/bin/bash
# usage: ns.sh command...   A computer of its own: own network, /run, D-Bus, udev and NetworkManager. The sandbox's card is not in it.
exec unshare -n -m --propagation private -p -f --mount-proc bash -c '
mount -t sysfs sysfs /sys; mount -t tmpfs tmpfs /run; mount -t tmpfs tmpfs /etc/netplan 2>/dev/null; mount -t tmpfs tmpfs /etc/NetworkManager/system-connections; mount -t tmpfs tmpfs /var/lib/NetworkManager
cp -a /etc/libvirt /run/lv; mount --bind /run/lv /etc/libvirt; mount -t tmpfs tmpfs /var/lib/libvirt/dnsmasq
mkdir -p /run/dbus /run/netns; ip link set lo up
dbus-daemon --system --fork >/dev/null; /usr/lib/systemd/systemd-udevd --daemon 2>/dev/null
ip netns add router; ip link add eno1 type veth peer name r0 netns router; ip link add eno2 type veth peer name r1 netns router
ip -n router addr add 10.9.0.1/24 dev r0; ip -n router link set r0 up; ip -n router link set lo up
ip netns exec router dnsmasq --interface=r0 --bind-interfaces --dhcp-range=10.9.0.50,10.9.0.90 --dhcp-option=3,10.9.0.1 --port=0 --pid-file=/run/dm --dhcp-leasefile=/run/leases
printf "[keyfile]\nunmanaged-devices=none\n" > /run/nm.conf; mount --bind /run/nm.conf /etc/NetworkManager/conf.d/10-globally-managed-devices.conf
NetworkManager; udevadm trigger --subsystem-match=net --action=add; udevadm settle -t 5
ip link set eno1 up; ip link set eno2 up; nm-online -s -q -t 5; sleep 1; nmcli device set eno1 managed yes; nmcli device set eno2 managed yes
for i in $(seq 40); do ip route | grep -q default && break; sleep .5; done
"$@"' x "$@"
