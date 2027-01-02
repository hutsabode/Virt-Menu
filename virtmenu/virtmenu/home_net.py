"""Windows computers call home: this computer's end of a WireGuard tunnel, and the file for the other end. No GTK here.

Why not MeshCentral's agent, as on Linux: Microsoft Defender removes that program from Windows at the moment. WireGuard's own program for Windows is signed by its makers, and the
picture comes from Windows' own Remote Desktop. So nothing of virtual-virtman runs on that computer. It gets one file with settings.

Windows calls: its WireGuard sends to this computer's address on the internet, again every 25 seconds, so the way back stays open and no port has to be opened at its end. One UDP
port has to be let through at this end. WireGuard answers nobody without a known key, so a stranger can't even tell that the port is open.

The tunnel is only for Remote Desktop towards Windows. Our own rules drop everything that comes out of it by itself, so a stolen file or an infected Windows computer reaches neither
this computer nor its VMs nor the other Windows computers.

As root: "virtmenu-gpu home-net add" with a JSON on its input, "remove", "show", and "off"."""
import base64
import ipaddress
import json
import os
import random
import re
import shutil
import socket
import subprocess
import sys
import time

LINK = "virtmenu-home"                          # the network device. Linux allows 15 characters
CONF = f"/etc/wireguard/{LINK}.conf"
NOTE = f"/etc/wireguard/{LINK}.json"            # what the conf is made from
RULES = f"/etc/wireguard/{LINK}.nft"
UNIT = f"wg-quick@{LINK}.service"
PORT = 51820                                    # the one that WireGuard's own examples use
RDP = 3389
SITE = "https://www.wireguard.com/install/"

FIREWALL = f"""# Written by virtual-virtman. Only answers come out of the tunnel to the Windows computers, and nothing passes through it.
table inet virtmenu_home {{
    chain input {{
        type filter hook input priority -10; policy accept;
        iifname "{LINK}" ct state established,related accept
        iifname "{LINK}" drop
    }}
    chain forward {{
        type filter hook forward priority -10; policy accept;
        iifname "{LINK}" drop
        oifname "{LINK}" drop
    }}
}}
"""


class Fault(Exception):
    """Why it did not work, in words for the person."""


# ---------------------------------------------------------------- without root

def new_keys():
    """(the secret key, the public key) for one Windows computer. The secret one is made here and only goes into the file for Windows, never to root's tool, whose output is logged."""
    try:
        secret = subprocess.run(["openssl", "genpkey", "-algorithm", "X25519", "-outform", "DER"], capture_output=True, check=True).stdout
        public = subprocess.run(["openssl", "pkey", "-inform", "DER", "-pubout", "-outform", "DER"], input=secret, capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError) as e:
        raise Fault("The keys could not be made. virtual-virtman needs the program openssl for that.") from e
    return base64.b64encode(secret[-32:]).decode(), base64.b64encode(public[-32:]).decode()       # both forms end with the 32 bytes of the key


def is_name(host):
    """Whether this can be the address of this computer on the internet. A line break in it would add a line to the file."""
    return bool(re.fullmatch(r"[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?|\[?[0-9A-Fa-f:.]+\]?", host))


def windows_file(secret, made, host):
    """The settings for WireGuard on Windows. made: the answer of add(). host: this computer's address on the internet."""
    host = f"[{host.strip('[]')}]" if ":" in host else host
    # AllowedIPs has only this computer. So the rest of what Windows does on the internet goes its usual way
    return "\r\n".join(["[Interface]", f"PrivateKey = {secret}", f"Address = {made['address']}/32", "", "[Peer]", f"PublicKey = {made['key']}", f"Endpoint = {host}:{made['port']}",
                        f"AllowedIPs = {made['here']}/32", "PersistentKeepalive = 25", ""])


def file_name(name):
    """WireGuard on Windows names the tunnel after its file, and allows 32 of these characters."""
    return (re.sub(r"[^A-Za-z0-9_=+.-]+", "-", name).strip("-.") or "windows")[:22] + "-home.conf"


def answers(address, port=RDP, wait=4):
    """Whether Remote Desktop answers there: "yes", "off" when the computer is there and refuses, or "no" when nothing comes back."""
    try:
        socket.create_connection((address, port), timeout=wait).close()
        return "yes"
    except ConnectionRefusedError:
        return "off"
    except OSError:
        return "no"


# ---------------------------------------------------------------- as root

def run(*cmd, put=None):
    try:
        r = subprocess.run(cmd, input=put, capture_output=True, text=True, errors="replace", check=False, env={**os.environ, "LC_ALL": "C.UTF-8", "DEBIAN_FRONTEND": "noninteractive"})
    except FileNotFoundError:
        return 127, f"{cmd[0]} is not installed"
    return r.returncode, r.stdout + r.stderr


def must(*cmd, put=None):
    code, said = run(*cmd, put=put)
    if code:
        raise Fault(f"{cmd[0]}: {said.strip()[-500:] or f'ended with code {code}'}")
    return said


def note():
    try:
        with open(NOTE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def write(path, text):
    """Only for root to read, from the first moment on, and never half a file."""
    fd = os.open(path + "~", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(path + "~", path)


def free_net(taken):
    """A small network that this computer does not use yet. taken: the text of "ip route"."""
    used = [ipaddress.ip_network(x, strict=False) for x in re.findall(r"\b\d+\.\d+\.\d+\.\d+(?:/\d+)?", taken)]
    while True:
        net = ipaddress.ip_network(f"10.{random.randrange(64, 250)}.{random.randrange(1, 250)}.0/24")
        if not any(net.overlaps(u) for u in used if u.prefixlen):
            return net


def conf(n):
    """The settings of this end."""
    net = ipaddress.ip_network(n["net"])
    out = ["# Written by virtual-virtman from the file beside this one. A change here is lost with the next computer that is added.", "[Interface]", f"PrivateKey = {n['secret']}",
           f"Address = {net[1]}/{net.prefixlen}", f"ListenPort = {n['port']}", f"PostUp = nft -f {RULES}", "PostDown = nft delete table inet virtmenu_home"]
    for p in n["peers"]:
        out += ["", f"# {p['name']}", "[Peer]", f"PublicKey = {p['key']}", f"AllowedIPs = {p['address']}/32"]
    return "\n".join(out) + "\n"


def let_through(port, on):
    """This computer's own firewall, when one is on. The port is open for everybody, because Windows can call from anywhere."""
    from . import distro
    if "Status: active" in run("ufw", "status")[1]:
        run("ufw", *([] if on else ["delete"]), "allow", f"{port}/udp")
    if distro.firewalld():
        for kept in ([], ["--permanent"]):
            run("firewall-cmd", "-q", *kept, f"--{'add' if on else 'remove'}-port={port}/udp")


def bring(n, fresh):
    """Make what runs the same as what is written. fresh: start it anew, because more than the list of computers has changed."""
    write(NOTE, json.dumps(n, indent=1))
    write(CONF, conf(n))
    write(RULES, FIREWALL)
    must("systemctl", "enable", UNIT)
    if fresh or run("wg", "show", LINK)[0]:
        must("systemctl", "restart", UNIT)
    else:                                       # nobody who is connected loses the picture for it
        write(CONF + ".now", must("wg-quick", "strip", LINK))
        try:
            must("wg", "syncconf", LINK, CONF + ".now")
        finally:
            os.unlink(CONF + ".now")


def add(ask):
    """Let one more Windows computer in, and set up this end when it is the first. ask: {"name", "key": its public key, "port"}. Prints what the file for Windows needs."""
    from . import distro
    name, port = re.sub(r"[^\w .-]", " ", str(ask["name"]))[:60], int(ask["port"])
    if not re.fullmatch(r"[A-Za-z0-9+/]{43}=", str(ask["key"])) or not 1 <= port <= 65535:
        raise Fault("That is no key or no port.")
    for tool, pack in (("wg-quick", "wireguard-tools"), ("nft", "nftables")):
        if not shutil.which(tool):
            print(f"Installing {pack}", flush=True)
            must(*distro.install_command(pack))
    os.makedirs("/etc/wireguard", mode=0o700, exist_ok=True)
    n = note()
    fresh = not n or n["port"] != port
    if fresh:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            try:
                s.bind(("", port))
            except OSError as e:
                raise Fault(f"The UDP port {port} is in use on this computer already, perhaps by another WireGuard. Choose another one.") from e
    if not n:
        n = {"secret": must("wg", "genkey").strip(), "net": str(free_net(run("ip", "route", "show", "table", "all")[1])), "port": port, "peers": []}
    old_port, n["port"] = n["port"], port
    net, taken = ipaddress.ip_network(n["net"]), {p["address"] for p in n["peers"]}
    address = next((str(a) for a in list(net.hosts())[1:] if str(a) not in taken), None)
    if not address:
        raise Fault("There is no address left for another computer.")
    n["peers"].append({"name": name, "key": ask["key"], "address": address})
    bring(n, fresh)
    if old_port != port:
        let_through(old_port, False)
    let_through(port, True)
    print(f"This computer waits for {name} on the UDP port {port} now.")
    print("HOME " + json.dumps({"address": address, "here": str(net[1]), "port": port, "key": must("wg", "pubkey", put=n["secret"]).strip()}))


def remove(address):
    """Let a computer in no more. With the last one, the port closes and everything goes."""
    n = note()
    n["peers"] = [p for p in n.get("peers", ()) if p["address"] != address]
    if n["peers"]:
        bring(n, False)
    else:
        off()
    print("It can't connect any more.")


def off():
    """Take this end away."""
    n = note()
    run("systemctl", "disable", "--now", UNIT)
    if n:
        let_through(n["port"], False)
    for path in (CONF, NOTE, RULES):
        if os.path.exists(path):
            os.unlink(path)


def show():
    """When each computer has called last: {address: seconds ago, or None for never}. Only root may ask WireGuard."""
    n, seen = note(), {}
    for line in run("wg", "show", LINK, "latest-handshakes")[1].splitlines():
        key, _tab, when = line.partition("\t")
        if when.strip().isdigit():
            seen[key] = int(when)
    return {p["address"]: max(0, int(time.time()) - seen[p["key"]]) if seen.get(p["key"]) else None for p in n.get("peers", ())}


def main(args):
    """What virtmenu-gpu hands on."""
    try:
        if args == ["add"]:
            add(json.load(sys.stdin))
        elif len(args) == 2 and args[0] == "remove":
            remove(args[1])
        elif args == ["show"]:
            print("HOME " + json.dumps(show()))
        elif args == ["off"]:
            off()
        else:
            print("home-net add, remove ADDRESS, show or off", file=sys.stderr)
            return 2
    except (Fault, KeyError, TypeError, ValueError, OSError) as e:
        print(e if isinstance(e, Fault) else f"{type(e).__name__}: {e}", file=sys.stderr)
        return 1
    print("READY")
    return 0


def told(out):
    """The answer in what the tool printed."""
    return next((json.loads(x[5:]) for x in reversed(out.splitlines()) if x.startswith("HOME ")), None)
