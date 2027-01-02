"""The network bridge br0: VMs on it join the home network like any other computer."""
import json
import os
import re
import time

from . import gpu
from .distro import HOST
from .gpu import GpuError, log

NAME = "br0"
STATE = "/etc/virtmenu/bridge.json"
# Address settings that move from the wired connection to the bridge.
MOVE = [f"{v}.{p}" for v in ("ipv4", "ipv6") for p in (
    "method", "addresses", "gateway", "dns", "dns-search", "dns-options", "dns-priority", "routes", "route-metric",
    "ignore-auto-routes", "ignore-auto-dns", "never-default", "may-fail")] + [
    "ipv4.dhcp-client-id", "ipv6.addr-gen-mode", "ipv6.ip6-privacy", "ipv6.dhcp-duid", "connection.zone", "connection.metered"]


def nmcli(*args, wait=30):
    code, out = gpu.run("env", "LC_ALL=C", "nmcli", "-w", str(wait), *args, timeout=wait + 15)
    if code:
        raise GpuError(out or "NetworkManager did not respond.")
    return out


def exists():
    return os.path.isdir(gpu.P(f"/sys/class/net/{NAME}/bridge"))


def default_route():
    """(device, gateway) that Ubuntu reaches the internet through."""
    m = re.search(r"^default via (\S+) dev (\S+)", gpu.run("ip", "-4", "route", "show", "default")[1], re.M)
    return (m[2], m[1]) if m else ("", "")


def has_address(dev):
    return "inet " in gpu.run("ip", "-4", "addr", "show", "dev", dev, "scope", "global")[1]


def wired():
    """(device, connection id) of the wired connection in use, or None."""
    found = []
    for line in nmcli("-t", "-f", "UUID,TYPE,DEVICE", "connection", "show", "--active").splitlines():
        if line.count(":") < 2:                 # a remark of nmcli
            continue
        uuid, kind, dev = line.split(":", 2)
        if kind == "802-3-ethernet" and os.path.exists(gpu.P(f"/sys/class/net/{dev}/device")):
            found.append((dev, uuid))
    main = default_route()[0]
    return min(found, key=lambda x: (x[0] != main, x[0]), default=None)


def survey():
    """(state, explanation), where state is on, ready or no."""
    if exists():
        return "on", f"{NAME} is on. VMs that use it join your network like any other computer."
    if os.path.exists(gpu.P(f"/sys/class/net/{NAME}")):
        return "no", f"Something that is not a bridge is already called {NAME}."
    try:
        card = wired()
    except GpuError as e:
        return "no", f"NetworkManager does not manage this computer's network, so {NAME} has to be made by hand. ({e})"
    if card is None:
        return "no", "No wired network connection is in use. Wi-Fi cannot be bridged, so VMs use the standard virtual network."
    if value(card[1], "802-1x.eap"):
        return "no", "The wired network needs a login (802.1X), which does not work through a bridge that is made automatically."
    return "ready", f"{NAME} can be made on the wired connection {card[0]}."


def value(uuid, prop):
    return nmcli("-e", "no", "-g", prop, "connection", "show", uuid)


def add(*args):
    """Add a connection to NetworkManager and return its number, by which it can be removed again also after someone renamed it."""
    out = nmcli("connection", "add", *args)
    m = re.search(r"\(([0-9a-f-]{36})\)", out)
    if not m:
        raise GpuError(out)
    return m[1]


def router_behind(dev):
    """The router's address when this computer's own way out goes through dev and the router answers now, or "". Asked before a change to the network,
    to see afterwards whether the way out still works. With "" there is nothing to compare with."""
    route, gateway = default_route()
    return gateway if route == dev and gpu.run("ping", "-c", "1", "-W", "2", gateway)[0] == 0 else ""


def works(had_address, gateway):
    """Has the bridge taken over what the wired connection did?"""
    if had_address and not has_address(NAME):
        return False
    if not gateway:
        return True
    return default_route()[0] == NAME and gpu.run("ping", "-c", "1", "-W", "2", gateway)[0] == 0


def create():
    """Make br0 and plug the computer's network card into it.

    The computer has no network for a moment, and a mistake would cut it off. So everything that is made is written down first, and when the
    network does not come back within 45 seconds, all of it is undone."""
    state, why = survey()
    if state == "on":
        log(why)
        return
    if state == "no":
        raise GpuError(why)
    dev, old = wired()
    gateway = router_behind(dev)
    had_address = has_address(dev)
    keep = [x for p in MOVE for v in [value(old, p)] if v for x in (p, v)]
    mtu = value(old, "802-3-ethernet.mtu")
    saved = dict(old=old, autoconnect=value(old, "connection.autoconnect"), made=[])
    log(f"Making {NAME} on {dev}. The network stops for a few seconds.")
    try:
        # The card's own hardware address keeps the computer's IP address the same.
        saved["made"].append(add("type", "bridge", "con-name", NAME, "ifname", NAME, "bridge.stp", "no",
                                 "bridge.mac-address", gpu.read(f"/sys/class/net/{dev}/address"), *keep))
        # No card is named here, so the bridge still works after the network card is swapped.
        saved["made"].append(add("type", "ethernet", "con-name", f"{NAME} port", "ifname", "*", "master", NAME, "slave-type",
                                 "bridge", "connection.autoconnect-priority", "100", *(["mtu", mtu] if mtu else [])))
        gpu.write(STATE, json.dumps(saved), 0o600)
        nmcli("connection", "modify", old, "connection.autoconnect", "no")
        nmcli("connection", "up", saved["made"][1], "ifname", dev)
        end = time.monotonic() + 45
        while not works(had_address, gateway):
            if time.monotonic() > end:
                raise GpuError("the network did not come back through it")
            time.sleep(1)
    except GpuError as e:
        log(f"{NAME} did not work, so the network is being put back.")
        restore(saved)
        raise GpuError(f"{NAME} was not made: {e}. Your network is as it was before.") from e
    log(f"{NAME} is ready.")


def restore(saved):
    """Take br0 away and put the earlier connection back. saved: what create() wrote down. When that connection cannot be used any more, for
    example with a new network card, the card is connected with automatic settings, so that the computer has a network in any case."""
    ports = gpu.P(f"/sys/class/net/{NAME}/brif")
    cards = [d for d in (os.listdir(ports) if os.path.isdir(ports) else []) if os.path.exists(gpu.P(f"/sys/class/net/{d}/device"))]
    for uuid in reversed(saved["made"]):
        gpu.run("nmcli", "connection", "delete", uuid)
    gpu.run("nmcli", "connection", "modify", saved["old"], "connection.autoconnect", saved["autoconnect"] or "yes")
    code, out = gpu.run("nmcli", "-w", "30", "connection", "up", saved["old"], timeout=45)
    if code:                                    # it may belong to a network card that is gone
        log(f"The earlier connection cannot be used: {out}")
        for dev in cards:
            code, out = gpu.run("nmcli", "-w", "30", "device", "connect", dev, timeout=45)
            log(f"{dev} is connected with automatic settings." if not code else out)
    if os.path.exists(gpu.P(STATE)):
        os.unlink(gpu.P(STATE))


def remove():
    if not os.path.exists(gpu.P(STATE)):
        raise GpuError(f"{NAME} was not made by virtual-virtman, so it is left alone.")
    restore(json.loads(gpu.read(STATE)))
    log(f"{NAME} is gone. {HOST} uses the wired connection directly again.")
