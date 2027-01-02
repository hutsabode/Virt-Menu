"""Finds the computers on the local network. No GTK, and no program that Ubuntu would not have.

It knocks at SSH's port of every address in this computer's own networks. That answers two questions at once: which computers can be logged in to, and,
through the list of neighbours that Linux keeps, which ones are there without SSH. Nothing is sent to any address outside the local network."""
import ipaddress
import json
import re
import socket
import struct
import subprocess
from concurrent.futures import ThreadPoolExecutor

OWN = re.compile(r"^(lo|virbr|vnet|docker|br-|veth|lxc|lxd|podman|cni|tap)")      # networks inside this computer, which have no other computers
MOST = 1024                                     # addresses to try in one network. A company's network can have 65,000
PATIENCE = 0.8                                  # seconds for one address. On a local network an answer takes a few thousandths


def _ip(*args):
    try:
        return json.loads(subprocess.run(["ip", "-j", *args], capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL).stdout or "[]")
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return []


def networks(links=None):
    """[(this computer's address, the addresses to try)] for each local network. A very large network is only tried around the own address."""
    out = []
    for link in _ip("-4", "addr", "show", "up") if links is None else links:
        if OWN.match(link.get("ifname", "lo")) or "POINTOPOINT" in link.get("flags", ()):       # a VPN is no local network
            continue
        for a in link.get("addr_info", ()):
            net = ipaddress.ip_network(f"{a['local']}/{a['prefixlen']}", strict=False)
            if net.num_addresses > MOST:
                net = ipaddress.ip_network(f"{a['local']}/24", strict=False)
            out.append((a["local"], [str(x) for x in net.hosts()]))
    return out


def is_near(address):
    """Whether an address is in one of this computer's own networks."""
    return any(address == own or address in some for own, some in networks())


def own_addresses():
    return {a["local"] for link in _ip("-4", "addr") for a in link.get("addr_info", ())}


def greeting(address, port=22, patience=None):
    """What the SSH server there says first, such as "SSH-2.0-OpenSSH_10.0p1 Ubuntu-5". None without a server, "" for one that says nothing."""
    try:
        with socket.create_connection((address, port), PATIENCE if patience is None else patience) as s:
            s.settimeout(3)
            try:
                return s.recv(256).split(b"\n")[0].decode("ascii", "replace").strip()
            except OSError:
                return ""
    except OSError:
        return None


def system_in(said):
    """The system that a greeting names, or ""."""
    m = re.search(r"Ubuntu|Debian|Raspbian|Windows|FreeBSD", said or "")
    return m[0] if m else ""


def _name_at(data, at):
    """A name in a DNS answer, and where the next thing starts. Names can point back to an earlier place."""
    parts, end = [], None
    for _ in range(64):                         # a damaged answer could point in circles
        n = data[at]
        if n & 0xc0 == 0xc0:
            end = end or at + 2
            at = struct.unpack_from(">H", data, at)[0] & 0x3fff
        elif n == 0:
            return ".".join(parts), end or at + 1
        else:
            parts.append(data[at + 1:at + 1 + n].decode("utf-8", "replace"))
            at += n + 1
    raise ValueError("no end")


def ask_name(address, patience=0.7):
    """Ask a computer itself for its name, as Ubuntu, macOS and most printers can tell it (mDNS). "" without an answer."""
    turned = ".".join(reversed(address.split("."))) + ".in-addr.arpa"
    question = b"".join(bytes([len(x)]) + x.encode() for x in turned.split(".")) + b"\0"
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(patience)
            s.connect((address, 5353))
            s.send(struct.pack(">6H", 7, 0, 1, 0, 0, 0) + question + struct.pack(">2H", 12, 1))
            data = s.recv(2048)
        _id, _flags, asked, answers, *_ = struct.unpack_from(">6H", data)
        at = 12
        for _ in range(asked):
            at = _name_at(data, at)[1] + 4
        for _ in range(answers):
            at = _name_at(data, at)[1]
            kind, _class, _ttl, size = struct.unpack_from(">2HIH", data, at)
            at += 10
            if kind == 12:
                return _name_at(data, at)[0]
            at += size
    except (OSError, ValueError, IndexError, struct.error):
        pass
    return ""


def name_of(address):
    """A computer's name: from itself, else from the router. "" when neither knows one."""
    name = ask_name(address)
    if not name:
        try:
            name = socket.gethostbyaddr(address)[0]
        except (OSError, UnicodeError):
            return ""
    return name.rstrip(".")


def neighbours():
    """{address: hardware address} of everything that answered on the local network just now."""
    return {n["dst"]: n["lladdr"] for n in _ip("-4", "neigh") if n.get("lladdr") and not set(n.get("state", ())) & {"FAILED", "INCOMPLETE"}}


def shows_code(address):
    """Whether it is prepared. A function of its own, because pairing.py uses this file, too."""
    from . import pairing
    return pairing.prepared(address)


def look():
    """All computers on the local network: [dict(address, name, ssh, system, card, vm)]. Those with SSH come first, and VMs after the real computers.

    code: it is prepared, so it can be connected with a code in place of a login, see pairing.py. card: the hardware address of its network card, by which it is known again when it gets another address. vm: that card has the number of a VM. A VM on this computer's bridge is in the network like a computer of its own."""
    mine = own_addresses()
    every = list(dict.fromkeys(x for _own, some in networks() for x in some if x not in mine))
    with ThreadPoolExecutor(200) as pool:
        said = dict(zip(every, pool.map(greeting, every)))
        cards = neighbours()
        there = [a for a in every if said[a] is not None or a in cards]
        names = dict(zip(there, pool.map(name_of, there)))
        with_ssh = [a for a in there if said[a] is not None]
        codes = dict(zip(with_ssh, pool.map(shows_code, with_ssh)))
    out = [dict(address=a, name=names[a], ssh=said[a] is not None, code=codes.get(a, False), system=system_in(said[a]), card=cards.get(a, ""), vm=cards.get(a, "").lower().startswith("52:54:00")) for a in there]
    return sorted(out, key=lambda c: (not c["ssh"], c["vm"], not c["name"], c["name"].lower(), ipaddress.ip_address(c["address"])))


def with_key(keys, port=22):
    """The address at which a computer is now, by the keys that prove who it is, or "". For one that got another address from the router."""
    def test(address):
        try:
            got = subprocess.run(["ssh-keyscan", "-T", "3", "-p", str(port), address], capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL).stdout
        except (OSError, subprocess.TimeoutExpired):
            return False
        return any(line.split()[-1] in keys for line in got.splitlines() if line and not line.startswith("#"))
    mine = own_addresses()
    every = [x for _own, some in networks() for x in some if x not in mine]
    with ThreadPoolExecutor(200) as pool:
        open_ones = [a for a, said in zip(every, pool.map(lambda a: greeting(a, port), every)) if said is not None]
    with ThreadPoolExecutor(8) as pool:
        return next((a for a, yes in zip(open_ones, pool.map(test, open_ones)) if yes), "")

