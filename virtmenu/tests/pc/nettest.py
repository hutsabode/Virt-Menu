"""Runs inside a simulated PC: br0 on real NetworkManager. Booted twice, the second time with another network card."""
import os
import subprocess
import sys
import time

sys.path.insert(0, "/usr/lib/virtmenu")
from virtmenu import bridge, gpu  # noqa: E402

fails = 0


def sh(c):
    r = subprocess.run(c, shell=True, capture_output=True, text=True)
    return (r.stdout + r.stderr).strip()


def check(what, ok, detail=""):
    global fails
    fails += not ok
    print(f"RESULT {'PASS' if ok else 'FAIL'} {what} {'' if ok else detail}", flush=True)


def online(dev=None, sec=60):
    end = time.monotonic() + sec
    while time.monotonic() < end:
        d, gw = bridge.default_route()
        if d and dev in (None, d) and sh(f"ping -c1 -W2 {gw} >/dev/null; echo $?") == "0":
            return d
        time.sleep(1)
    return ""


def address(dev):
    return sh(f"ip -4 -o addr show dev {dev} scope global | awk '{{print $4}}'")


def profile(uuid):
    return sh(f"nmcli -g connection.autoconnect,ipv4.method,ipv4.addresses,ipv4.gateway,ipv4.dns connection show {uuid}")


try:
    state = lambda: sh("nmcli device; nmcli connection; ip -4 addr; ip route; ls -la /etc/netplan /etc/NetworkManager/system-connections; cat /var/log/virtmenu-gpu.log; journalctl -b -u NetworkManager --no-pager | tail -40")
    sh("systemctl start libvirtd")
    if not os.path.exists("/etc/virtmenu/second"):
        dev = online()
        check("the wired card is online first", dev, state())
        before, old = address(dev), bridge.wired()[1]
        prof = profile(old)
        check("br0 can be made", bridge.survey()[0] == "ready", str(bridge.survey()))
        out = sh("virtmenu-gpu bridge create")
        check("br0 is made", "READY" in out, out + state())
        check("the internet goes through br0", online("br0", 5) == "br0", state())
        check("the computer keeps its address", address("br0") == before, before + address("br0"))
        check("making it again changes nothing", "READY" in sh("virtmenu-gpu bridge create"))
        open("/root/n.xml", "w").write("<domain type='qemu'><name>net</name><memory unit='MiB'>64</memory><os><type arch='x86_64' "
                                       "machine='q35'>hvm</type></os><devices><interface type='bridge'><source bridge='br0'/>"
                                       "</interface></devices></domain>")
        out = sh("virsh define /root/n.xml; virsh start net")
        check("a VM plugs into br0", "started" in out and "vnet" in sh("ls /sys/class/net/br0/brif"), out)
        sh("virsh destroy net")
        out = sh("virtmenu-gpu bridge remove")
        check("removing it restores the wired connection", "READY" in out and online(dev) == dev and profile(old) == prof and
              not bridge.exists(), out + state())
        real, bridge.works = bridge.works, lambda *_: False
        clock, t0 = time.monotonic, time.monotonic()
        bridge.time.monotonic = lambda: t0 + (clock() - t0) * 9      # do not wait the full 45 seconds
        try:
            bridge.create()
            check("a bridge that does not work is reported", False)
        except gpu.GpuError as e:
            check("a bridge that does not work is reported", "as it was before" in str(e), str(e))
        bridge.works, bridge.time.monotonic = real, clock
        check("and the network is put back", online(dev) == dev and profile(old) == prof and not bridge.exists(), state())
        sh(f"nmcli connection modify {old} ipv4.method manual ipv4.addresses 10.0.2.77/24 ipv4.gateway 10.0.2.2 ipv4.dns 10.0.2.3; "
           f"nmcli connection up {old}")
        online(dev)
        out = sh("virtmenu-gpu bridge create")
        check("a fixed address moves to br0", "READY" in out and address("br0") == "10.0.2.77/24" and online("br0", 5) and
              "10.0.2.3" in sh("nmcli -g IP4.DNS device show br0"), out + state())
        gpu.write("/etc/virtmenu/second", "")
    else:
        check("after a restart with another network card br0 works", online("br0") == "br0" and address("br0") == "10.0.2.77/24", state())
        out = sh("virtmenu-gpu bridge remove")
        check("and can still be removed", "READY" in out and not bridge.exists() and online(), out + state())
except Exception as e:
    check("network test ran", False, repr(e))
print(f"RESULT DONE fails={fails}", flush=True)
sh("sync")
os.system("systemctl poweroff")
