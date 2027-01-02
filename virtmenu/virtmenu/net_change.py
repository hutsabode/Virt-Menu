"""Change and restart the networks of this computer: libvirt's own, and those that NetworkManager looks after.

A restart takes the cable out of every VM that runs on the network, and libvirt does not put it back. This does.
A change of the computer's own connection is taken back by itself when the network does not return with it.
"""
import copy
import ipaddress
import json
import os
import re
import time
import xml.etree.ElementTree as ET

from . import bridge, core, gpu
from .distro import HOST
from .gpu import GpuError, log

UUID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}\Z")
WAIT = 45
PORT_FIRST = 100                                # the priority of the connection that puts a wired card into br0, see bridge.create()
# what can be edited of a connection: key -> NetworkManager's name for it
FIELDS = {"method": "ipv4.method", "address": "ipv4.addresses", "gateway": "ipv4.gateway", "dns": "ipv4.dns", "ipv6": "ipv6.method", "auto": "connection.autoconnect",
          "stp": "bridge.stp"}


# -- the cables of VMs --------------------------------------------------------

def ports(br):
    path = gpu.P(f"/sys/class/net/{br}/brif")
    return sorted(os.listdir(path)) if br and os.path.isdir(path) else []


def rejoin(br, before):
    """Put back the cables that a restart pulled out of a bridge."""
    lost = [p for p in before if p not in ports(br) and os.path.exists(gpu.P(f"/sys/class/net/{p}"))]
    for p in lost:
        code, out = gpu.run("ip", "link", "set", p, "master", br)
        if code:
            log(f"{p} could not be connected again: {out}")
    return lost


# -- libvirt's networks -------------------------------------------------------

def family(root, want):
    """The first address of a libvirt network of this family."""
    return next((ip for ip in root.findall("ip") if (ip.get("family") or "ipv4") == want), None)


def subnet(ip):
    return "" if ip is None else str(ipaddress.ip_interface(f"{ip.get('address')}/{ip.get('prefix') or ip.get('netmask') or 24}"))


def facts(root):
    """What the form shows of a libvirt network."""
    fwd, dom = root.find("forward"), root.find("domain")
    out = dict(mode=(fwd.get("mode") or "nat") if fwd is not None else "isolated", device="", domain=dom.get("name", "") if dom is not None else "")
    if fwd is not None:
        pf, br, card = fwd.find("pf"), root.find("bridge"), fwd.find("interface")
        out["device"] = pf.get("dev", "") if pf is not None else br.get("name", "") if out["mode"] == "bridge" and br is not None else fwd.get("dev") or (card.get("dev", "") if card is not None else "")
    for want in ("ipv4", "ipv6"):
        ip = family(root, want)
        r = ip.find("dhcp/range") if ip is not None else None
        out |= {want: subnet(ip), want + "_dhcp": r is not None, want + "_first": r.get("start") if r is not None else "", want + "_last": r.get("end") if r is not None else ""}
    return out


def edit(root, a):
    """A copy of a libvirt network with the answers of the form. What the form does not show stays as it is."""
    new, was = copy.deepcopy(root), facts(root)
    plain = a["mode"] in ("bridge", "hostdev")
    if (a["mode"], a["device"]) != (was["mode"], was["device"]):
        if a["mode"] != was["mode"]:
            for e in new.findall("forward"):
                new.remove(e)
            if plain or was["mode"] in ("bridge", "hostdev"):
                for e in new.findall("bridge"):
                    new.remove(e)
        fwd = new.find("forward")
        if a["mode"] != "isolated" and fwd is None:
            fwd = ET.Element("forward", mode=a["mode"])
            new.insert(1, fwd)
        if a["mode"] == "bridge":
            br = new.find("bridge")
            br = ET.SubElement(new, "bridge") if br is None else br
            br.set("name", a["device"])
        elif a["mode"] == "hostdev":
            fwd.set("managed", "yes")
            for e in list(fwd):
                fwd.remove(e)
            ET.SubElement(fwd, "pf", dev=a["device"])
        elif fwd is not None:
            fwd.attrib.pop("dev", None)
            for e in fwd.findall("interface"):
                fwd.remove(e)
            if a["device"]:
                fwd.set("dev", a["device"])
    if plain:
        for tag in ("ip", "domain", "dns", "mac"):
            for e in new.findall(tag):
                new.remove(e)
        return new
    if a["domain"] != was["domain"]:
        for e in new.findall("domain"):
            new.remove(e)
        if a["domain"]:
            new.insert(2, ET.Element("domain", name=a["domain"], localOnly="yes"))
    for want in ("ipv4", "ipv6"):
        keys = [want, want + "_dhcp", want + "_first", want + "_last"]
        if [a[k] for k in keys] == [was[k] for k in keys]:
            continue
        ip = family(new, want)
        if not a[want]:
            if ip is not None:
                new.remove(ip)
            continue
        block = core.ip_block(a[want], want)
        if ip is None:
            ip = ET.SubElement(new, "ip")
        moved = a[want] != was[want]
        if moved:
            for k in ("address", "prefix", "netmask", "family"):
                ip.attrib.pop(k, None)
            ip.attrib.update(block)
        net, dh = ipaddress.ip_interface(f"{block['address']}/{block['prefix']}").network, ip.find("dhcp")
        if not a[want + "_dhcp"]:
            if dh is not None:
                ip.remove(dh)
            continue
        first, last = a[want + "_first"], a[want + "_last"]
        if not first or not last or moved and (first, last) == (was[want + "_first"], was[want + "_last"]):
            first, last = core.dhcp_range(a[want])
        try:
            ok = ipaddress.ip_address(first) in net and ipaddress.ip_address(last) in net and int(ipaddress.ip_address(first)) <= int(ipaddress.ip_address(last))
        except ValueError:
            ok = False
        if not ok:
            raise core.HostError(f"The addresses to give out, {first} to {last}, have to be inside {net}, the lower one first.")
        if dh is None:
            dh = ET.SubElement(ip, "dhcp")
        old = dh.find("range")
        if old is None:
            old = ET.Element("range")
            dh.insert(0, old)
        old.set("start", first)
        old.set("end", last)
        for h in dh.findall("host") if moved else ():
            if h.get("ip") and ipaddress.ip_address(h.get("ip")) not in net:
                dh.remove(h)                    # an address that was kept for one VM in the old network
    return new


def bridge_of(net):
    e = ET.fromstring(net.XMLDesc(0)).find("bridge")
    return e.get("name", "") if e is not None else ""


def restart(conn, name, old=""):
    """Stop and start a libvirt network, with the VMs that run on it. old: its definition from before an edit, for when the new one does not start."""
    net = conn.networkLookupByName(name)
    on = bool(net.isActive())
    # a network that only names a bridge of somebody else has nothing of its own to stop
    before = ports(bridge_of(net)) if on else []
    if on:
        net.destroy()
    error = None
    try:
        net.create()
    except core.libvirt.libvirtError as e:
        error = e
        if old:
            log(f"{name} does not start with the new settings, so the old ones come back.")
            net = conn.networkDefineXML(old)
            net.create()
    if before and os.geteuid() == 0:
        back = rejoin(bridge_of(net), before)
        if back:
            log(f"{len(back)} VM connection{'s are' if len(back) > 1 else ' is'} plugged in again.")
    if error is not None:
        raise GpuError(f"{name} could not start{' with the new settings. It runs with the old ones again' if old else ''}: {error}")
    log(f"{name} is on.")


# -- connections of NetworkManager --------------------------------------------

def program(dev):
    """The program that makes this bridge and keeps its settings in a place of its own, or "". It would undo what is changed here, and its
    containers would lose their network."""
    for name, begins in (("Docker", r"docker|br-[0-9a-f]{12}\Z"), ("LXD", r"lxd|lxc"), ("Podman", r"podman|cni"), ("libvirt", r"virbr")):
        if re.match(begins, dev):
            return name
    return ""


def look_up(dev):
    """Who looks after a network device, and with which connection.

    uuid: its connection in NetworkManager, "" when it has none yet. who: the program other than NetworkManager that has its settings, or "".
    Nothing is locked for that reason. A change is then made on the running device, see direct(), and the page says how to make it last.
    on: it is connected now. foreign: it was made by hand or by a script, and NetworkManager only watches it. NetworkManager takes such a
    device over as soon as its connection is changed and started."""
    code, out = gpu.run("env", "LC_ALL=C", "nmcli", "-g", "GENERAL.STATE,GENERAL.NM-MANAGED,GENERAL.CON-UUID", "device", "show", dev)
    state, managed, uuid = ([x.strip() for x in out.splitlines()] + ["", "", ""])[:3] if not code else ("", "", "")
    foreign, uuid = "externally" in state, uuid if UUID.match(uuid) else ""
    found = dict(uuid=uuid, who="", on=state.startswith("100"), foreign=foreign)
    if uuid and not foreign:
        return found
    # The number has to be there: without one, the path would be the folder itself, which exists on many computers
    number = gpu.read(f"/sys/class/net/{dev}/ifindex")
    link = gpu.read(f"/run/systemd/netif/links/{number}") if number else ""
    if link and "ADMIN_STATE=unmanaged" not in link.split():        # it keeps such a note about every device, also about those it leaves alone
        found["who"] = "systemd-networkd"
    elif program(dev):
        found["who"] = program(dev)
    elif managed != "yes":
        found["who"] = "another program"
    elif not uuid:                              # a card without a cable, for example. Its connection waits for it
        found["uuid"] = waiting(dev)
    return found


def connections():
    """[uuid] of everything that NetworkManager has saved for wired cards, bridges and the like."""
    lines = (x.split(":") for x in bridge.nmcli("-t", "-f", "UUID,TYPE", "connection", "show").splitlines())
    return [x[0] for x in lines if len(x) == 2 and UUID.match(x[0]) and x[1] != "802-11-wireless"]


def waiting(dev):
    """The connection that was made for this device alone, although the device is not connected now. Connections for any card are left out,
    because a change of them would change other cards, too."""
    return next((u for u in connections() if bridge.value(u, "connection.interface-name") == dev and not bridge.value(u, "connection.master")), "")


def joins():
    """Whether a wired card that gets a cable becomes part of a bridge by itself. br0 is made in this way, so that it outlives a swapped card."""
    return any(bridge.value(u, "connection.type") == "802-3-ethernet" and bridge.value(u, "connection.master") and not bridge.value(u, "connection.interface-name")
               and bridge.value(u, "connection.autoconnect") == "yes" for u in connections())


def cable(dev):
    return gpu.read(f"/sys/class/net/{dev}/operstate") == "up" or gpu.read(f"/sys/class/net/{dev}/carrier") == "1"


def settings(uuid):
    """What can be edited of a connection. Without one, it is what NetworkManager does by itself with a card that nobody has set up."""
    if not uuid:
        return dict(method="auto", address="", gateway="", dns="", ipv6="auto", auto="yes")
    kind = bridge.value(uuid, "connection.type")
    out = {k: bridge.value(uuid, p) for k, p in FIELDS.items() if k != "stp" or kind == "bridge"}
    for k in ("address", "dns"):
        out[k] = ", ".join(x.strip() for x in re.split(r"[,;|]", out[k]) if x.strip())
    return out


LASTING = {
    "Docker": "Docker makes its networks anew when it starts, so a change here counts until then. To make it last, set “bip” in /etc/docker/daemon.json for docker0, or make a new network with: docker network create",
    "LXD": "LXD puts its own settings back when it starts, so a change here counts until then. To make it last, use: lxc network edit {}",
    "Podman": "Podman puts its own settings back when it starts the network, so a change here counts until then. To make it last, make a new network with: podman network create",
    "systemd-networkd": f"{HOST}'s network service has its settings in files, so a change here counts until the next start. To make it last, change the file in /etc/netplan, then run: sudo netplan apply",
}


def lasting(dev, who):
    """How long a change counts for a device whose settings another program has, and how to make it last."""
    return LASTING.get(who, "Another program looks after this and may put its own settings back, so a change here counts until then or until the next start of this computer.").format(dev)


def settings_now(dev):
    """The same as settings(), for a device whose settings another program has: what counts right now."""
    code, out = gpu.run("ip", "-j", "-4", "addr", "show", "dev", dev, "scope", "global")
    # some versions of ip put empty objects between the real ones
    found = [a for link in (json.loads(out or "[]") if not code else []) for a in link.get("addr_info", []) if a.get("local")]
    route, gateway = bridge.default_route()
    s = dict(method="auto" if any(a.get("dynamic") for a in found) else "manual" if found else "disabled", address=", ".join(f"{a['local']}/{a['prefixlen']}" for a in found),
             gateway=gateway if route == dev else "", dns="", ipv6="disabled" if gpu.read(f"/proc/sys/net/ipv6/conf/{dev}/disable_ipv6") == "1" else "auto")
    if s["method"] == "auto":
        s.update(address="", gateway="")
    stp = gpu.read(f"/sys/class/net/{dev}/bridge/stp_state")
    return dict(s, stp="no" if stp == "0" else "yes") if stp else s


def current(dev, found):
    """What the form shows for a device. found: from look_up()."""
    return settings_now(dev) if found["who"] else settings(found["uuid"])


def do(*cmd):
    code, out = gpu.run(*cmd)
    if code:
        raise GpuError(out or f"{cmd[0]} did not work.")


def set_now(dev, who, s):
    """Give a running device these settings, without touching what the other program has saved."""
    if s["method"] == "auto":
        if who != "systemd-networkd":
            raise GpuError(f"{dev} can't get an address from a router by itself, because NetworkManager doesn't look after it. Choose “Set by hand”.")
        do("networkctl", "reconfigure", dev)
    else:
        do("ip", "-4", "addr", "flush", "dev", dev, "scope", "global")
        for a in filter(None, (x.strip() for x in s["address"].split(","))):
            do("ip", "addr", "add", a, "dev", dev)
        do("ip", "link", "set", dev, "up")
        if s["gateway"]:
            do("ip", "route", "replace", "default", "via", s["gateway"], "dev", dev)
    if s["dns"]:
        do("resolvectl", "dns", dev, *re.split(r"[,\s]+", s["dns"]))
    if os.path.exists(gpu.P(f"/proc/sys/net/ipv6/conf/{dev}")):     # not there when the whole computer runs without IPv6
        do("sysctl", "-qw", f"net/ipv6/conf/{dev}/disable_ipv6={int(s['ipv6'] == 'disabled')}")
    if "stp" in s:
        do("ip", "link", "set", dev, "type", "bridge", "stp_state", str(int(s["stp"] == "yes")))


def direct(dev, who, text=""):
    """Root: restart a device whose settings another program has, or change them while it runs. As with every other network, the old state comes
    back when this computer's own connection does not survive it."""
    old, routes = settings_now(dev), gpu.run("ip", "-4", "route", "show", "dev", dev)[1].splitlines()
    gateway = bridge.router_behind(dev)

    def back(all_of_them):
        """The routes that went away with the device or its address. After a change, set_now() has already dealt with the way to the router."""
        for r in sorted(routes, key=lambda r: "via" in r):          # the way to the router first, then what goes through it
            if "proto kernel" not in r and (all_of_them or not r.startswith("default")):
                gpu.run("ip", "route", "replace", *[w for w in r.split() if w != "linkdown"], "dev", dev)

    def works():
        end = time.monotonic() + WAIT
        while gateway and gpu.run("ping", "-c", "1", "-W", "2", "-I", dev, bridge.default_route()[1] or gateway)[0]:
            if time.monotonic() > end:
                return False
            time.sleep(1)
        return True
    if not text:
        log(f"Restarting {dev}.")
        if who == "systemd-networkd":
            do("networkctl", "reconfigure", dev)
        else:
            do("ip", "link", "set", dev, "down")
            do("ip", "link", "set", dev, "up")
            back(True)
        if not works():
            raise GpuError(f"{dev} was restarted, but the network did not come back within {WAIT} seconds. Check the cable and the router.")
        log(f"{dev} is on.")
        return
    new = merged(old, text)
    try:
        set_now(dev, who, new)
        if new["address"] == old["address"]:
            back(False)
        if not works():
            raise GpuError("the network did not come back with them")
    except GpuError as e:
        try:
            set_now(dev, who, dict(old, dns=""))
            back(False)
        except GpuError as other:
            log(str(other))
        raise GpuError(f"The new settings did not work, so the old ones are back: {e}") from e
    log(f"{dev} has the new settings. " + lasting(dev, who))


def take_away(dev, who):
    """Root: remove a bridge that another program made. The program is asked first, or it would go on counting on the bridge."""
    ask = {"Docker": ["docker", "network", "rm", dev[3:]] if dev.startswith("br-") else None, "LXD": ["lxc", "network", "delete", dev] if dev.startswith("lxd") else None}.get(who)
    code, out = gpu.run(*ask) if ask else (127, "")
    if code and code != 127:                    # 127: the program itself is gone, and only its bridge is left
        raise GpuError(f"{who} did not remove it: {out}")
    if os.path.exists(gpu.P(f"/sys/class/net/{dev}")):
        do("ip", "link", "delete", dev, "type", "bridge")
    log(f"{dev} is gone.")


def card_reset(dev):
    """Root: take away the settings that were saved for a network card. The card itself is hardware. It then connects by itself, as a new one
    would. A connected card goes through net_restart(), which puts the settings back when the network does not return."""
    found, plain = look_up(checked(dev)), settings("")
    if found["who"]:
        raise GpuError(f"The settings of {dev} are not saved in NetworkManager, so there is nothing here to remove. " + lasting(dev, found["who"]))
    if not found["uuid"]:
        log(f"Nothing is saved for {dev}. It connects by itself.")
    elif found["on"]:
        net_restart(dev, json.dumps(plain))
        log(f"The settings of {dev} are gone. It connects by itself now.")
    elif joins():                               # without a connection of its own, it goes into br0 again
        bridge.nmcli("connection", "delete", found["uuid"])
        log(f"The settings of {dev} are gone.")
    else:                                       # NetworkManager would not make a new one for this card, so it stays, without settings
        put(found["uuid"], plain)
        log(f"The settings of {dev} are gone. It connects by itself when it has a cable.")


def problem(s):
    """Why these settings can't work, or ""."""
    try:
        nets = [ipaddress.ip_interface(x.strip()) for x in s["address"].split(",") if x.strip()]
        if any(n.version != 4 or n.network.prefixlen == 32 and "/" not in s["address"] for n in nets):
            return "Type the address with the size of the network, such as 192.168.1.20/24."
    except ValueError:
        return "Type the address with the size of the network, such as 192.168.1.20/24."
    if s["method"] == "manual" and not nets:
        return "Type the address that this computer should have."
    try:
        if s["gateway"] and not any(ipaddress.ip_address(s["gateway"]) in n.network for n in nets):
            return "The gateway has to be in the same network as the address."
        for x in filter(None, re.split(r"[,\s]+", s["dns"])):
            ipaddress.IPv4Address(x)
    except ValueError:
        return "The gateway and the DNS servers are addresses such as 192.168.1.1."
    if s["method"] not in ("auto", "manual", "disabled", "link-local", "shared") or s["ipv6"] not in ("auto", "disabled", "ignore", "manual", "link-local", "dhcp", "shared"):
        return "This kind of address setting is not known."
    return "" if all(s.get(k, "yes") in ("yes", "no") for k in ("auto", "stp")) else "Yes or no is missing."


def as_text(s):
    """The settings as lines, to show side by side."""
    return "".join(f"{FIELDS[k]}: {v}\n" for k, v in s.items())


def put(uuid, s):
    if s["method"] != "manual":
        s = dict(s, gateway="") if not s["address"] else s
    args = [x for k, p in FIELDS.items() if k in s for x in (p, s[k])]
    bridge.nmcli("connection", "modify", uuid, *args)


def came_back(dev, had_address, gateway, s=None):
    """Whether the connection works again after a change. had_address: it had one before. gateway: the router was reachable before, so it must
    answer again. s: the new settings, of which one with a fixed address must give an address.

    What did not work before is not asked for, or every change of an unplugged card would be undone."""
    if (had_address or s and s["method"] == "manual") and not bridge.has_address(dev):
        return False
    if not gateway:
        return True
    route = bridge.default_route()
    return route[0] == dev and gpu.run("ping", "-c", "1", "-W", "2", route[1])[0] == 0


def again(dev, uuid, had, gateway, s=None, soft=False):
    """Take a connection down and up. Returns whether the network came back.

    soft: only hand the new settings to the running connection. That is for Wi-Fi whose password lies in the person's own keyring. Root can't
    read it, so a connection that was taken down would stay down."""
    before = ports(dev)
    cables = [(p, bridge.nmcli("-g", "GENERAL.CON-UUID", "device", "show", p)) for p in before if os.path.exists(gpu.P(f"/sys/class/net/{p}/device"))]
    error = ""
    try:
        bridge.nmcli("device", "reapply", dev) if soft else bridge.nmcli("connection", "up", uuid, *([] if os.path.isdir(gpu.P(f"/sys/class/net/{dev}/bridge")) else ["ifname", dev]))
    except GpuError as e:
        error = str(e)
    for p, con in cables:                       # the wired card of a bridge has a connection of its own
        if UUID.match(con) and p not in ports(dev):
            gpu.run("nmcli", "-w", "30", "connection", "up", con, "ifname", p, timeout=45)
    rejoin(dev, [p for p in before if p not in dict(cables)])
    if error:
        log(error)
        return False
    end = time.monotonic() + WAIT
    while not came_back(dev, had, gateway, s):
        if time.monotonic() > end:
            return False
        time.sleep(1)
    rejoin(dev, before)
    return True


def checked(dev):
    """The name of a network device, after a look that it is one. It arrives from outside of the root tool."""
    if not re.fullmatch(r"[\w.:-]{1,15}", dev) or not os.path.exists(gpu.P(f"/sys/class/net/{dev}")):
        raise GpuError(f"There is no network device {dev}.")
    return dev


def merged(old, text):
    """The old settings with those of the window, checked again, because this part runs as root."""
    given = json.loads(text)
    new = {k: str(given.get(k, old[k])).strip() for k in old}
    if problem(new):
        raise GpuError(problem(new))
    return new


def own_keyring(uuid):
    """Whether the password of a Wi-Fi connection is kept in the person's keyring, and not with NetworkManager."""
    return bridge.value(uuid, "connection.type") == "802-11-wireless" and bridge.value(uuid, "802-11-wireless-security.psk-flags")[:1] not in ("", "0")


def net_save(target, text):
    """Root: save settings for a network that is not connected now: a remembered Wi-Fi network (target is the uuid of its connection), or a
    card or bridge (target is its name). Nothing can break off, so there is nothing to wait for or to take back."""
    dev = uuid = ""
    if UUID.match(target):
        uuid, dev = target, bridge.value(target, "GENERAL.DEVICES")
        if dev:                                 # it connected while the form was open
            net_restart(dev, text)
            return
    else:
        dev = checked(target)
        found = look_up(dev)
        if found["who"]:
            direct(dev, found["who"], text)
            return
        if found["on"] and found["uuid"]:
            net_restart(dev, text)
            return
        uuid = found["uuid"]
    new = merged(settings(uuid), text)
    if not uuid:
        # it may not start before its settings are in it, so that is switched on by put()
        uuid = bridge.add("type", "ethernet", "con-name", dev, "ifname", dev, "connection.autoconnect", "no")
    put(uuid, new)
    log("The settings are saved.")
    if not dev:
        return
    if bridge.value(uuid, "connection.type") == "802-3-ethernet" and joins() and int(bridge.value(uuid, "connection.autoconnect-priority") or 0) <= PORT_FIRST:
        # otherwise the connection that puts any card into br0 wins, and what was just set never counts
        bridge.nmcli("connection", "modify", uuid, "connection.autoconnect-priority", str(PORT_FIRST + 1))
    if cable(dev) and new["auto"] == "yes":
        try:
            bridge.nmcli("connection", "up", uuid, *([] if os.path.isdir(gpu.P(f"/sys/class/net/{dev}/bridge")) else ["ifname", dev]))
        except GpuError as e:
            raise GpuError(f"The settings are saved, but {dev} could not connect with them: {e}") from e
        log(f"{dev} is on.")


def plugs(dev, uuid):
    """The connections in NetworkManager that plug something into this bridge. They name it by its device or by the number of its connection."""
    return [u for u in connections() if bridge.value(u, "connection.master") in (dev, uuid)]


def cards_in(dev):
    """The real network cards in a bridge. The cables of VMs and containers have no device behind them."""
    return [p for p in ports(dev) if os.path.exists(gpu.P(f"/sys/class/net/{p}/device"))]


def no_way_back(dev, found):
    """How to get the connection back by hand after this bridge is removed, or "" when virtual-virtman sees to that itself.

    It can't when the bridge holds a network card and its settings are in the files of another program or in some script. That is no reason
    to refuse: the person is told what happens, and decides."""
    cards = cards_in(dev)
    if not cards or found["uuid"] and not found["who"] and not found["foreign"]:
        return ""
    if found["who"] == "systemd-networkd":
        return "sudo netplan apply"
    return "\n".join(f"sudo nmcli device connect {c}" for c in cards)


def net_remove(dev, anyway=False):
    """Root: remove a bridge of this computer.

    The network card in it carries the computer's own connection. So the card gets a connection of its own first, and only when the network
    works through that is the bridge deleted. Otherwise the bridge comes back. br0 has its own way, see bridge.remove().
    anyway: the person knows that there may be no way back, see no_way_back()."""
    if not os.path.isdir(gpu.P(f"/sys/class/net/{checked(dev)}/bridge")):
        raise GpuError(f"{dev} is not a bridge, so there is nothing to remove.")
    found = look_up(dev)
    uuid, cards = found["uuid"], cards_in(dev)
    if found["who"] or found["foreign"] or not uuid:
        by_hand = no_way_back(dev, found)
        if by_hand and not anyway:              # on the command line, nobody has seen the warning yet
            raise GpuError(f"{dev} has the network card {', '.join(cards)} in it, so this computer may lose its network. To remove it anyway: virtmenu-gpu net-remove {dev} anyway")
        take_away(dev, found["who"])
        for card in cards:                      # it may well work, so it is tried
            code, out = gpu.run("nmcli", "-w", "30", "device", "connect", card, timeout=45)
            log(f"{card} connects by itself now." if not code else f"{card} is not connected: {out}\nTo connect it by hand, run in a terminal:\n{by_hand}\nIf that does not help, restart this computer.")
        return
    plugged, made, moved = plugs(dev, uuid), [], []
    gateway = bridge.router_behind(dev)
    starts = {u: bridge.value(u, "connection.autoconnect") for u in [uuid, *plugged]}
    log(f"Removing {dev}." + (" The network stops for a few seconds." if cards else ""))
    try:
        for u in starts:                        # or the card would be pulled into the bridge again at once
            bridge.nmcli("connection", "modify", u, "connection.autoconnect", "no")
        if found["on"]:
            bridge.nmcli("connection", "down", uuid)
        for card in cards:
            own = waiting(card)
            if not own:
                own = bridge.add("type", "ethernet", "con-name", card, "ifname", card, "connection.autoconnect", "no")
                made.append(own)
            else:
                moved.append((own, bridge.value(own, "connection.autoconnect")))
            bridge.nmcli("connection", "modify", own, "connection.autoconnect", "yes")
            bridge.nmcli("connection", "up", own, "ifname", card)
        end = time.monotonic() + WAIT
        while gateway and not (bridge.default_route()[0] in cards and gpu.run("ping", "-c", "1", "-W", "2", bridge.default_route()[1])[0] == 0):
            if time.monotonic() > end:
                raise GpuError("the network did not come back without it")
            time.sleep(1)
    except GpuError as e:
        log(f"That did not work, so {dev} is put back.")
        for u in made:
            gpu.run("nmcli", "connection", "delete", u)
        for u, auto in moved:
            gpu.run("nmcli", "connection", "modify", u, "connection.autoconnect", auto)
        for u, auto in starts.items():
            gpu.run("nmcli", "connection", "modify", u, "connection.autoconnect", auto)
        if found["on"]:
            for u in [uuid, *plugged]:
                gpu.run("nmcli", "-w", "30", "connection", "up", u, timeout=45)
        raise GpuError(f"{dev} was not removed: {e}") from e
    for u in [*plugged, uuid]:
        bridge.nmcli("connection", "delete", u)
    log(f"{dev} is gone." + (f" {', '.join(cards)} has the connection now." if cards else ""))


def net_restart(dev, text=""):
    """Root: restart a connection of NetworkManager, with new settings if text has them."""
    found = look_up(checked(dev))
    uuid = found["uuid"]
    if found["who"]:
        direct(dev, found["who"], text)
        return
    if not uuid:                                # a card that nobody has set up yet
        if text:
            net_save(dev, text)
        else:
            bridge.nmcli("device", "connect", dev)
            log(f"{dev} is on.")
        return
    old = settings(uuid)
    new = merged(old, text) if text else None
    soft = new is not None and own_keyring(uuid)
    if found["foreign"] and new is not None:
        log(f"{dev} was made outside of NetworkManager. From now on NetworkManager looks after it.")
    gateway = bridge.router_behind(dev)
    had = bridge.has_address(dev)
    if new is not None:
        put(uuid, new)
    log(f"Restarting {dev}. The network stops for a few seconds.")
    if again(dev, uuid, had and (new or old)["method"] != "disabled", gateway if not new or new["method"] in ("auto", "manual") else "", new, soft):
        log(f"{dev} is on.")
        return
    if new is None:
        raise GpuError(f"{dev} was restarted, but the network did not come back within {WAIT} seconds. Check the cable and the router.")
    log(f"The network did not come back with the new settings within {WAIT} seconds, so the old ones are put back.")
    put(uuid, old)
    ok = again(dev, uuid, had, gateway, soft=soft)
    raise GpuError("The new settings did not work. " + ("Your network is as it was before." if ok else "The old settings are back, but the network does not answer yet."))
