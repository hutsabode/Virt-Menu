"""The service that gives USB devices to other computers and takes theirs. It runs as root, but only while somebody needs it: systemd starts it when its socket is used, and at
the start of the computer when devices are to come back.

Only the person's own computer needs virtual-virtman. On another one, this service is all there is, and Connect puts it there: see part(). So it does without everything that
such a computer may lack, such as libvirt or Python's part of it.

There is one door, a socket file that only root and the group libvirt may open. Both can give any USB device to a VM anyway, so nobody gets new rights. Other computers come to it
through SSH as the account of the page Connect, so everything between the computers is encrypted, and only a computer that was let in there gets this far. No port is open.

Through the door come orders, one JSON object in a line each, or the greeting of USB/IP. After the orders "export" and "import", the connection itself carries the device, and the
kernels of the two computers speak over it. usb_ip.py has that part. Nothing in between knows or cares what kind of device it is.

A Link is one device on its way from one computer to another. The service of the computer where the person clicked keeps it, because that one can reach both: the device can be here
or there, and the VM, too. When the way breaks off, it is built again by itself, and the VM gets its device back.

Other programs work together with this one in both directions: usbshare, which has a password and encryption, see usb_share.py, and everything that speaks plain USB/IP, which has
neither. Nothing is offered to them until the person chooses a device for that."""
import base64
import contextlib
import hashlib
import io
import json
import logging
import os
import pwd
import re
import shlex
import signal
import socket
import ssl
import struct
import subprocess
import sys
import threading
import time
import uuid as uuids
import zipfile

from . import __version__, debug, distro, gpu, usb, usb_driver, usb_ip, usb_keys, usb_share, usb_watch, virsh
from .debug import log
from .gpu import GpuError

DOOR = "/run/virtmenu-usb/door"
UNITS = "virtmenu-usb.socket", "virtmenu-usb.service"
KEPT = "/etc/virtmenu/usb-links.json"           # what is to be there again after a restart: {"links": [...], "shared": [...], "password": "...", "known": {...}}
LENT = "/run/virtmenu-usb/lent.json"            # what other computers have now, for a service that was ended in the middle
IDLE = 60                                       # seconds without any work, after which the service ends. The socket starts it again
WAITS = (1, 2, 3, 5, 10, 20, 30)                # seconds between two attempts to build a link again. The last one repeats
WORDS = 1 << 20                                 # an order or an answer is never longer than this

# What runs on the other computer. It joins what SSH carries with the socket file, and ends when either side does
RELAY = f"""
import os, socket, threading
s = socket.socket(socket.AF_UNIX)
s.connect({DOOR!r})
def there():
    while True:
        d = os.read(0, 262144)
        if not d:
            os._exit(0)
        s.sendall(d)
threading.Thread(target=there, daemon=True).start()
while True:
    d = s.recv(262144)
    if not d:
        os._exit(0)
    while d:
        d = d[os.write(1, d):]
"""


class Said(GpuError):
    """What the service at the other end answered instead of doing it. kind: held (a drive with open files), kept (the person there took it back), gone, busy, login, nodoor, off,
    password (usbshare asks for one) or trouble."""

    def __init__(self, kind, words):
        super().__init__(words)
        self.kind = kind


# ---------------------------------------------------------------- lines

def say(s, answer):
    s.sendall(json.dumps(answer).encode() + b"\n")


def hear(s):
    """One line, or None at the end. Byte by byte, because what comes after it can already belong to the kernel."""
    out = bytearray()
    while len(out) < WORDS:
        c = s.recv(1)
        if not c:
            return None
        if c == b"\n":
            got = json.loads(out)
            if not isinstance(got, dict):
                raise Said("trouble", "That was no order.")
            return got
        out += c
    raise Said("trouble", "The order is too long.")


def order(s, what):
    """Send an order and return the answer. Raises Said when it was refused."""
    say(s, what)
    # The answers of a list can be long, but nothing follows them. For the others, not one byte too many may be read
    got = hear(s)
    if got is None:
        raise Said("off", "It ended the connection.")
    if got.get("no"):
        raise Said(str(got["no"]), str(got.get("why", "")))
    return got


def ask(what, wait=100):
    """Give the service of this computer an order. Raises Said with the reason when it did not work."""
    s = socket.socket(socket.AF_UNIX)
    s.settimeout(wait)
    try:
        with s:
            s.connect(DOOR)
            f = s.makefile("rwb")
            f.write(json.dumps(what).encode() + b"\n")
            f.flush()
            line = f.readline()
    except (FileNotFoundError, ConnectionRefusedError) as e:
        raise Said("nodoor", "The service for USB devices of other computers is not running here. In a terminal: sudo systemctl enable --now virtmenu-usb.socket") from e
    except PermissionError as e:
        raise Said("rights", "Your account may not use USB devices of other computers yet. It has to be in the group libvirt. After you were added to it, log out and back in.") from e
    except OSError as e:
        raise Said("off", f"The service for USB devices does not answer: {e}") from e
    got = json.loads(line or b"{}")
    if not line or got.get("no"):
        raise Said(str(got.get("no", "off")), str(got.get("why", "The service for USB devices ended.")))
    return got


# ---------------------------------------------------------------- the ways to the services of other computers

class Way:
    """How to get to another computer. As an order carries it: {"kind": "ssh", "user", "host", "port", "title"}, or "usbip" with only host, port and title, or "here".

    usbip means another program, either usbshare or one with plain USB/IP. Which of them it is shows when it is asked. So the person need not know it."""
    known = {}                                  # {"host:port": {"password", "fingerprint"}} of the computers with usbshare. Root's file keeps it, and it is never told to anybody
    plain = {}                                  # {"host:port": when it was found out that it does not encrypt}
    learnt = staticmethod(lambda: None)         # called when known has changed

    def __init__(self, d, uid):
        """uid: whose keys open it. That is whoever gave the order, so nobody uses the keys of somebody else."""
        self.kind, self.title, self.uid = d.get("kind"), str(d.get("title") or d.get("host") or socket.gethostname().split(".")[0]), uid
        self.host, self.user, self.port = str(d.get("host") or ""), str(d.get("user") or ""), int(d.get("port") or (22 if self.kind == "ssh" else usb_ip.PORT))
        if self.kind not in ("here", "ssh", "usbip") or self.kind != "here" and not re.fullmatch(r"[\w:%][\w.:%-]*", self.host) or self.kind == "ssh" and not re.fullmatch(r"[\w][\w.@+-]*\$?", self.user):
            raise Said("trouble", "That is no address of a computer.")
        self.here = self.kind == "here"

    def as_dict(self):
        return dict(kind=self.kind, title=self.title, host=self.host, user=self.user, port=self.port)

    @property
    def key(self):
        return self.uid, self.kind, self.user, self.host, self.port

    def open(self):
        """A connection to the door there, or to its USB/IP server. It is an ordinary socket in both cases, which the kernel can take over. Returns (the socket, the program ssh or None)."""
        if self.kind == "usbip":
            return self.other_program()
        who = pwd.getpwuid(self.uid)
        # The same as connect.login(), but for the person's account and not for the one that this runs in
        files = f"{who.pw_dir}/.ssh"
        cmd = ["ssh", "-T", "-p", str(self.port), "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=3", "-o", "ControlPath=none",
               "-o", "StrictHostKeyChecking=accept-new", "-o", f"UserKnownHostsFile={files}/known_hosts {files}/virtmenu_known_hosts", "-o", "Compression=no", "-o", "IPQoS=lowdelay",
               *(x for n in ("virtmenu_ed25519", "id_ed25519", "id_ecdsa", "id_rsa") if os.path.exists(f"{files}/{n}") for x in ("-i", f"{files}/{n}")),
               "-l", self.user, "--", self.host, f"python3 -c {shlex.quote(RELAY)}"]
        ours, other = socket.socketpair()
        for s in (ours, other):                 # room for several blocks of a drive at once
            s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1 << 20)
        try:
            p = subprocess.Popen(cmd, stdin=other, stdout=other, stderr=subprocess.PIPE, text=True, errors="replace", start_new_session=True, cwd="/",
                                 env={"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": who.pw_dir, "USER": who.pw_name, "LOGNAME": who.pw_name, "LC_ALL": "C"},
                                 **({} if self.uid == os.geteuid() else dict(user=who.pw_uid, group=who.pw_gid, extra_groups=os.getgrouplist(who.pw_name, who.pw_gid))))
        except OSError as e:
            ours.close()
            raise Said("trouble", f"SSH could not be started: {e}") from e
        finally:
            other.close()
        p.said = []                             # what it says is read all the time, or it would stop once nobody does
        p.reader = threading.Thread(target=lambda: p.said.extend(p.stderr), daemon=True)
        p.reader.start()
        return ours, p

    def reach(self):
        try:
            s = socket.create_connection((self.host, self.port), 6)
        except OSError as e:
            raise Said("off", f"It does not answer at port {self.port}: {e.strerror or e}.") from e
        usb_share.tune(s)
        return s

    def other_program(self):
        """open() for usbshare or plain USB/IP. usbshare is tried first. One that was usbshare once is never spoken to without encryption, or somebody in between could ask for that."""
        name = f"{self.host}:{self.port}"
        mine, s = self.known.get(name, {}), self.reach()
        if mine.get("fingerprint") or time.monotonic() - self.plain.get(name, -1e9) > 600:
            password = mine.get("password")
            if password is None:                # usbshare on this computer may know it
                password = next((x["password"] for x in usb_share.saved() if x["password"] and (x["host"], x["port"]) == (self.host, self.port)), "")
            address = s.getpeername()[0]
            try:
                t, who = usb_share.enter(s, password)
            except usb_share.Password as e:
                s.close()
                raise Said("password", f"{e} Enter it with the button Network.") from e
            except usb_share.Plain as e:
                s.close()
                if mine.get("fingerprint"):
                    raise Said("off", "It no longer encrypts, as it did before. To use it all the same, let virtual-virtman forget it with the button Network.") from e
                self.plain[name] = time.monotonic()
                return self.reach(), None
            except (OSError, usb_ip.IpError) as e:
                s.close()
                raise Said("off", f"usbshare there did not finish its greeting: {e}") from e
            if who != mine.get("fingerprint"):
                # usbshare does the same: a computer at home that was set up anew is taken as it is, but not one far away
                if mine.get("fingerprint") and not near(address):
                    t.close()
                    raise Said("trouble", "Its certificate is another one than before, so this may be another computer. If it was set up anew, let virtual-virtman forget it with the button Network.")
                if mine.get("fingerprint"):
                    log.warning("USB: %s has a new certificate, %s", name, who)
                self.known[name] = dict(mine, fingerprint=who)
                self.learnt()
            carrier = usb_share.Carrier(t)
            return carrier.end, carrier
        return s, None

    def why(self, p):
        """Why ssh ended, as Said."""
        if isinstance(p, usb_share.Carrier):
            return Said("off", "It ended the connection.")
        try:
            code = p.wait(3)
        except subprocess.TimeoutExpired:
            return Said("off", "It ended the connection.")
        p.reader.join(2)
        said = "".join(p.said)
        if "FileNotFoundError" in said or "ConnectionRefusedError" in said:
            return Said("nodoor", "It does not share its USB devices yet. Right-click Connect and add them there.")
        if "PermissionError" in said:
            return Said("nodoor", f"The account {self.user} there may not use its USB devices. It has to be in the group libvirt.")
        try:
            from . import connect
        except ImportError:                     # this is a computer without virtual-virtman
            return Said("off", (said.strip().splitlines() or ["It ended the connection."])[-1])
        t = connect.in_words(said, self.host, self.user, code, True)
        return Said("login" if t.kind in ("login", "changed", "nopassword") else "off", str(t))

    @contextlib.contextmanager
    def talking(self, wait=30):
        """A connection for orders. It is closed at the end, except when it was taken over: see Talk.keep()."""
        s, p = self.open()
        t = Talk(s, p)
        s.settimeout(wait)
        try:
            yield t
        except (OSError, Said, usb_ip.IpError) as e:
            if isinstance(e, TimeoutError):
                raise Said("off", "It does not answer.") from e
            if p and (not isinstance(e, Said) or e.kind == "off") and not isinstance(e, usb_ip.IpError):
                t.kept = False
                s.close()
                raise self.why(p) from e
            if isinstance(e, OSError):
                raise Said("off", str(e)) from e
            raise
        finally:
            if not t.kept:
                t.close()


class Talk:
    """An open connection, and the program that carries it."""

    def __init__(self, s, p):
        self.s, self.p, self.kept = s, p, False

    def keep(self):
        """It goes on after talking(), because a device goes through it."""
        self.kept = True
        self.s.settimeout(None)
        return self

    def close(self):
        """Also ends the ssh. The kernel has its own hold on the socket, so a device that still uses it only goes when ssh does."""
        try:
            self.s.close()
        except OSError:
            pass
        if self.p and self.p.poll() is None:
            self.p.terminate()
            try:
                self.p.wait(3)
            except subprocess.TimeoutExpired:
                self.p.kill()

    def broken(self):
        return self.p is not None and self.p.poll() is not None


# ---------------------------------------------------------------- the service

class Link:
    """One device on its way from the computer "source" to the computer "dest"."""

    def __init__(self, d, uid):
        self.id, self.uid = d.get("id") or uuids.uuid4().hex, uid
        self.source, self.dest = Way(d["source"], uid), Way(d["dest"], uid)
        if self.source.key == self.dest.key or self.dest.kind == "usbip":
            raise Said("trouble", "A device can't go there.")
        self.device, self.vm, self.drivers = {k: d["device"].get(k) for k in ("vendor", "product", "port", "serial", "name")}, str(d.get("vm") or ""), bool(d.get("drivers"))
        if not usb_ip.BUSID.fullmatch(str(self.device["port"])):
            raise Said("trouble", "That is no USB device.")
        self.local = ""                         # where it appears at dest, once it is there
        self.why, self.over = "", threading.Event()     # why it is not there now; whether nobody wants it any more
        self.talks, self.spot = [], None

    def as_dict(self):
        return dict(id=self.id, uid=self.uid, account=pwd.getpwuid(self.uid).pw_name, source=self.source.as_dict(), dest=self.dest.as_dict(), device=self.device, vm=self.vm, drivers=self.drivers)


class Service:
    """Everything that this computer gives and takes. One for the whole life of the program."""

    def __init__(self):
        self.lock = threading.RLock()           # for everything below. Never held while something waits for the network
        self.links = {}                         # id -> Link: what the persons of this computer asked for
        self.arrived = {}                       # id -> dict: what is plugged in here from outside, whoever keeps the link
        self.lent = {}                          # port -> dict(to, name, kinds, vendor, product): what others have from here
        self.kept_back = {}                     # port -> {the computers it was taken back from}. Their links build themselves again, but they do not get it any more
        self.shared = []                        # [dict(port, vendor, product)]: what usbshare and other programs may take
        self.password = ""                      # what they need for it. With one, only usbshare is let in, because plain USB/IP can't ask for it
        self.found, self.called = [], -1e9      # the computers with usbshare that answered in the home network, and when they were called
        self.calls = self.context = None        # the socket that answers such calls of others, and the certificate for the encrypted connections
        Way.known, Way.plain, Way.learnt = {}, {}, self.save
        self.watched, self.busy, self.last = {}, 0, time.monotonic()
        self.tcp, self.tcp_why = None, ""
        self.name = socket.gethostname().split(".")[0]
        self.watch = usb_watch.Watch(self)      # the devices that VMs here have, in case one restarts by itself

    # -- what stays after a restart -----------------------------------

    def save(self):
        with self.lock:
            gpu.write(KEPT, json.dumps(dict(links=[x.as_dict() for x in self.links.values()], shared=self.shared, password=self.password, known=Way.known), indent=1), 0o600)

    def note_lent(self):
        with self.lock:
            gpu.write(LENT, json.dumps(sorted(self.lent)), 0o644)

    def load(self):
        """At the start: put right what an earlier run left behind, then build the links again."""
        try:
            for port in json.loads(gpu.read(LENT) or "[]"):
                if usb_ip.BUSID.fullmatch(port) and usb_ip.driver(port) == "usbip-host":
                    usb_ip.take_back(port)
        except (ValueError, TypeError):
            pass
        try:
            kept = json.loads(gpu.read(KEPT) or "{}")
        except ValueError:                      # nobody but this program writes it. Without it, there is just nothing to build again
            log.warning("USB: %s can't be read", KEPT)
            kept = {}
        self.shared = [d for d in kept.get("shared", []) if usb_ip.BUSID.fullmatch(d.get("port", ""))]
        self.password = str(kept.get("password") or "")
        Way.known.update(kept.get("known") or {})
        for d in kept.get("links", []):
            try:
                # By name, because the number can be somebody else's after this file was restored on a fresh installation
                link = Link(d, pwd.getpwnam(d["account"]).pw_uid if d.get("account") else int(d["uid"]))
            except (KeyError, TypeError, ValueError, GpuError) as e:
                log.warning("USB: a saved link is of no use: %s", e)
                continue
            self.links[link.id] = link
            threading.Thread(target=self.keep_up, args=(link, True), daemon=True).start()
        if self.shared:
            self.listen()

    # -- what is here -------------------------------------------------

    def host(self):
        """libvirt on this computer. Through virsh where Python's libvirt is missing, see virsh.py."""
        if usb.libvirt is virsh:
            return contextlib.closing(virsh.Host())
        from . import core                      # large, and missing on a computer without virtual-virtman
        return contextlib.closing(core.Host("qemu:///system"))

    def rows(self):
        """The devices that are really plugged in here, as the list of this computer shows them, and who has them. What came from outside is not handed on."""
        try:
            with self.host() as h:
                rows = usb.look_here(h)[0]
        except usb.libvirt.libvirtError:            # without libvirt there are no VMs that could have one
            rows = usb.table(usb.plugged(), usb.HERE, {usb.HERE: dict(name="", on=True, now=[], then=[], disks=set())})
        with self.lock:
            lent = {**self.lent}
        out = []
        for r in rows:
            if usb_ip.from_outside(r["port"]):
                continue
            if r["port"] in lent and lent[r["port"]].get("rests"):
                r["kinds"] = lent[r["port"]]["kinds"]           # nobody has it, but it has no driver that would tell what it is
            elif r["port"] in lent:
                r.update(lent=lent[r["port"]]["to"], kinds=lent[r["port"]]["kinds"])
            elif usb_ip.driver(r["port"]) == "usbip-host" and usb_ip.state_out(r["port"]) == 2:
                r["lent"] = "another computer"  # by another program for USB/IP
            elif usb_driver.with_usbshare(r["port"]):
                r["lent"] = "usbshare"          # that knows who has it, and is the one to take it back
            elif not usb.user(r) and usb_driver.in_a_vm(r["port"]):
                r["other"] = "a VM"             # libvirt doesn't know of it, or can't be asked here
            r["virtual"] = virtual(r["port"])
            out.append(r)
        return out

    def list(self):
        with self.lock:
            arrived = [dict(a) for a in self.arrived.values()]
        return dict(name=self.name, **identity(), rows=self.rows(), arrived=arrived, shared=[d["port"] for d in self.shared], password=bool(self.password), tcp_why=self.tcp_why)

    def find(self, device, again=False):
        """The device that an order means: its row. After it was pulled out, it can be in another port."""
        rows = [r for r in self.rows() if (r["vendor"], r["product"]) == (device.get("vendor"), device.get("product"))]
        same = [r for r in rows if r["port"] == device.get("port")]
        if not same and again and device.get("serial"):
            same = [r for r in rows if r.get("serial") == device["serial"]]
        if not same and again and len(rows) == 1 and not rows[0].get("serial"):
            same = rows
        if not same:
            raise Said("gone", "It is not plugged in any more.")
        return same[0]

    # -- giving a device away -----------------------------------------

    def ready(self, device, to, force=False, again=False, took_from=""):
        """Free a device here and get it ready for another computer. Returns (its port, what the protocol says of it). took_from: the user that the person agreed to take it from."""
        r = self.find(device, again)
        port = r["port"]
        if again and to in self.kept_back.get(port, ()):
            raise Said("kept", "It was taken back on that computer.")
        user = r.get("lent") or usb.user(r)
        if user and user != took_from:
            raise Said("busy", f"{user} uses it now.")
        if why := usb.stays(r):
            raise Said("trouble", why)
        if r.get("lent"):
            if port not in self.lent:
                raise Said("busy", BY_OTHERS)
            self.recall(port)
        with self.host() as h:
            try:
                usb.let_go(h, r, force)
            except usb.Held as e:
                raise Said("held", str(e)) from e
            if usb.user(r):
                self.watch.leave(port, rest=False)              # this computer's service holds it itself from here on
                if not usb.take_from_vm(h, r):
                    raise Said("busy", "A VM there uses it. Remove it from that VM first.")
                if r["other_id"]:
                    usb.forget(h, r["other_id"], r)
        with self.lock:
            before = self.lent.get(port, {}).get("about")       # it rests here since the last time
            self.lent[port] = dict(to=to, name=r["name"], kinds=r["kinds"], vendor=r["vendor"], product=r["product"], mark=object())
            self.kept_back.get(port, set()).discard(to)
        try:
            about = usb_ip.facts(port)          # before its driver goes, because its parts go with that
            if before and not about["parts"]:
                about = dict(before, bus=about["bus"], dev=about["dev"])
            usb_driver.rest(port, 0)
            usb_ip.give_up(port)
            about["dev"] = usb_ip.facts(port)["dev"]
            self.lent[port]["about"] = about
            if "Bluetooth" in r["kinds"]:
                self.watch.blue.add(port)
            self.watch.start()                  # it listens as long as another computer has something
        except (GpuError, OSError):
            self.back(port)
            raise
        self.note_lent()
        return port, about

    def lend(self, port, s, still=lambda: True):
        """Hand a ready device to the kernel, and return when the other computer no longer has it. still: whether the connection goes on, as far as the kernel can't know."""
        mark = self.lent.get(port, {}).get("mark")
        try:
            usb_ip.hand_over(port, s)
            log.info("USB: %s goes to %s", port, self.lent[port]["to"])
            while usb_ip.state_out(port) == 2 and still():
                time.sleep(0.5)
        finally:
            with self.lock:                     # it may have gone to somebody else in the meantime, see ready()
                mine = port in self.lent and self.lent[port].get("mark") is mark
            if mine:
                self.rest(port)

    def rest(self, port):
        """The other computer has given it up, or lost it. A Bluetooth adapter then rests, see usb_driver.rest(), and so does any device that has just restarted: usb_watch.py keeps
        the drivers here off it, and the link finds it ready when it is built again a moment later."""
        with self.lock:
            d = self.lent[port]
            try:
                restarted = usb_ip.facts(port)["dev"] != d["about"]["dev"]
            except (GpuError, OSError, KeyError):
                restarted = True                # it is gone, and may come back
            seconds = usb_driver.REST if "Bluetooth" in d["kinds"] else usb_watch.RETURNS if restarted else 0
            if seconds:
                mark = d["mark"] = object()
                d["rests"] = time.monotonic() + seconds
                usb_driver.rest(port, seconds)  # for the windows, which can't see what the service knows
        if not seconds:
            self.back(port)
            return
        log.info("USB: %s rests for %d seconds", port, seconds)

        def over():
            with self.lock:
                mine = self.lent.get(port, {}).get("mark") is mark
            if mine:
                self.back(port)
        t = threading.Timer(seconds, over)
        t.daemon = True
        t.start()

    def back(self, port, bare=False):
        """This computer has it again. bare: without a driver, see usb_ip.take_back()."""
        with self.lock:                         # first, or usb_watch.py would keep the drivers off it
            self.lent.pop(port, None)
        if not bare:
            usb_driver.rest(port, 0)
        usb_ip.take_back(port, bare)
        if not bare and usb_driver.waits(port):
            usb_driver.give_back()
        self.note_lent()
        log.info("USB: %s is back", port)

    def free(self, device, took_from):
        """Take a device out of whatever has it here, so that it is this computer's own again and nobody gets it by itself at the next start. took_from: who the person saw having it."""
        r = self.find(device)
        user = r.get("lent") or usb.user(r)
        if not user:                            # it is free already, but the settings of a VM that is off can still name it
            took_from = ""
        elif user != took_from:
            raise Said("busy", f"{user} has it now, and not {took_from or 'nobody'}. Look at the list again.")
        if r.get("lent"):
            return dict(shared=self.recall(r["port"]))
        if user and not (r["other_id"] or r["disk_id"]):
            raise Said("busy", "A VM there uses it that libvirt does not know. Take it out with the program that runs that VM.")
        with self.host() as h:
            said = usb.bring_back(h, "", r, rest=True)
        self.look_again()
        return dict(said=said)

    def recall(self, port):
        """The person here wants it back, whatever the other computer does with it. The link there gives up then, because of kept_back. usbshare does not give up, and would take the
        device again at once. So the device is no longer shared with other programs. Returns whether it was."""
        with self.lock:
            if port not in self.lent:
                if usb_ip.BUSID.fullmatch(port) and (usb_ip.state_out(port) == 2 or usb_driver.with_usbshare(port)):
                    raise Said("busy", BY_OTHERS)
                return False
            left = [x for x in self.shared if x["port"] != port]
            shared, self.shared = len(left) < len(self.shared), left
            self.kept_back.setdefault(port, set()).add(self.lent[port]["to"])
        for link in [x for x in self.links.values() if x.source.here and x.device["port"] == port]:
            self.drop(link)
        self.back(port)
        if shared:
            self.save()
            self.stop_listening()
        return shared

    # -- taking a device ----------------------------------------------

    def take(self, s, about, info, still=lambda: True, ready=None):
        """Plug in what comes over this connection, and return when it is gone. info: dict(id, frm, vm, again, drivers, device). ready(local): called once it is there."""
        spot, local = usb_ip.plug_in(s, about, info["drivers"])
        usb_driver.rest(local, 0)               # that was about another device, which was here before
        with self.lock:
            self.arrived[info["id"]] = dict(id=info["id"], port=local, frm=info["frm"], vm=info["vm"], drivers=info["drivers"], spot=spot, device=info["device"])
        try:
            log.info("USB: %s is here from %s, as %s", info["device"].get("name"), info["frm"], local)
            if ready:
                ready(local)
            if info["again"] and info["vm"]:
                self.into_vm(local, info["vm"])
            while usb_ip.still_in(spot) and still():
                time.sleep(0.5)
        finally:
            usb_ip.pull_out(spot)
            with self.lock:
                self.arrived.pop(info["id"], None)
            log.info("USB: %s is gone", local)

    def into_vm(self, local, uuid, still=lambda: True):
        """Give a device that came back to the VM that had it. For the VM it is as if it was pulled out and plugged in again. A VM that is off finds it at its start. Returns whether
        there is nothing left to do. still: whether anybody still wants that."""
        for _ in range(4):                      # it may just be restarting once more
            if not still():
                return True
            try:
                with self.host() as h:
                    r = next((r for r in usb.look(h, uuid) if r["port"] == local), None)
                    if r and r["on"] and not r["has"] and not usb.user(r):
                        usb.clear_shells(h, uuid, r)
                        h.dom(uuid).attachDeviceFlags(usb.element(r, True), usb.libvirt.VIR_DOMAIN_AFFECT_LIVE)
                    if r:
                        return True
            except (usb.libvirt.libvirtError, GpuError, OSError) as e:
                log.warning("USB: %s did not go back into its VM: %s", local, e)
            time.sleep(1.5)
        return False

    # -- links --------------------------------------------------------

    def link(self, d, uid):
        """Bring a device to where the person wants it. Returns its port there."""
        link = Link(d, uid)
        ready, wrong = threading.Event(), []
        with self.lock:
            # One device has one way. The person may have asked for it again while an old one was broken
            for old in [x for x in self.links.values() if x.source.key == link.source.key and x.device == link.device]:
                self.drop(old)
            self.links[link.id] = link
        threading.Thread(target=self.keep_up, args=(link, False, d, ready, wrong), daemon=True).start()
        ready.wait(90)
        if wrong or not link.local:
            self.drop(link)
            raise wrong[0] if wrong else Said("off", "It took too long.")
        self.save()
        self.look_again()
        return dict(id=link.id, port=link.local)

    def drop(self, link):
        """Nobody wants it any more: the device goes back to where it is plugged in."""
        link.over.set()
        with self.lock:
            self.links.pop(link.id, None)
        for t in list(link.talks):
            t.close()
        a = self.arrived.get(link.id)
        if a:
            usb_ip.pull_out(a["spot"])
        self.save()
        self.look_again()

    def home(self, link):
        """Wait a moment until the other computer has its device back. The person removes it here and adds it to another VM right after that, and the list should not say then that it
        is still in use."""
        until = time.monotonic() + 6
        while link.source.kind == "ssh" and time.monotonic() < until:
            try:
                with link.source.talking(5) as t:
                    rows = order(t.s, dict(do="list"))["rows"]
            except (GpuError, OSError, ValueError, KeyError):       # it is off, so there is nothing to wait for
                break
            if not any(r.get("lent") and r["port"] == link.device["port"] for r in rows):
                break
            time.sleep(0.3)
        self.look_again()

    def look_again(self):
        """Something has changed, so what is known of the other computers is out of date. The next question waits for the new lists."""
        with self.lock:
            for look in self.watched.values():
                look.first.clear()
                look.again.set()

    def keep_up(self, link, again, d=None, ready=None, wrong=None):
        """The life of a link: build it, wait until it breaks, and build it again, until nobody wants it. Runs in a thread of its own."""
        tries = 0
        while not link.over.is_set():
            def there(local):
                nonlocal tries
                link.local, link.why, tries = local, "", 0
                if ready:
                    ready.set()
            try:
                self.carry(link, again, d or {}, there)
                link.why = link.why or "The connection broke off."
            except (GpuError, OSError, ValueError, KeyError, usb.libvirt.libvirtError) as e:
                link.why = str(e)
                if ready and not ready.is_set():        # the first time, the person waits for the answer
                    wrong.append(e if isinstance(e, Said) else Said("trouble", str(e)))
                    ready.set()
                    return
                if isinstance(e, Said) and e.kind == "kept":
                    self.drop(link)
                    return
                log.info("USB: %s: %s", link.device["name"], e)
            finally:
                link.local = ""
                for t in link.talks:
                    t.close()
                link.talks = []
            again, d = True, {}                 # what the person agreed to counts once: a link that is built again takes nothing from anybody
            link.over.wait(WAITS[min(tries, len(WAITS) - 1)])
            tries += 1

    def carry(self, link, again, d, there):
        """Build a link once, and stay until it breaks."""
        def hold(t):
            link.talks.append(t.keep())
            if link.over.is_set():              # dropped this moment, by somebody who did not see this one yet
                raise Said("off", "It was given up.")
            return t
        still = lambda: not link.over.is_set() and not any(t.broken() for t in link.talks)
        want = dict(do="export", device=link.device, to=link.dest.title if not link.dest.here else self.name, force=bool(d.get("force")), again=again, took_from=str(d.get("took_from") or ""))
        info = dict(id=link.id, frm=link.source.title, vm=link.vm, again=again, drivers=link.drivers, device=link.device)
        if link.source.here:                    # from here to a VM on another computer
            port, about = self.ready(link.device, want["to"], want["force"], again, want["took_from"])
            try:
                t = self.send(link, about, info, hold)
            except (GpuError, OSError):
                self.back(port)
                raise
            threading.Thread(target=self.look_out, args=(link, there), daemon=True).start()
            self.lend(port, t.s, still)
            return
        with link.source.talking(75 if link.source.kind == "usbip" else 30) as t:      # usbshare unmounts a drive first
            if link.source.kind == "usbip":
                try:
                    about = usb_ip.request(t.s, link.device["port"])
                except usb_ip.IpError as e:
                    if t.p:                     # usbshare has one answer for all of this
                        raise Said("busy", "usbshare there does not give it away now. Either another computer uses it, or it is a drive with open files, or it was pulled out.") from e
                    raise
            else:
                about = order(t.s, want)["about"]
            hold(t)
        if link.dest.here:
            self.take(t.s, about, info, still, there)
            return
        out = self.send(link, about, info, hold)        # from one computer to another, through this one
        threading.Thread(target=self.look_out, args=(link, there), daemon=True).start()
        join(t.s, out.s)

    def send(self, link, about, info, hold):
        """Have the other computer plug in what this connection will carry."""
        with link.dest.talking() as t:
            order(t.s, dict(do="import", about=about, info=info))
            return hold(t)

    def look_out(self, link, there):
        """Find out where a device appeared on the other computer. The connection itself can't tell, because the kernels have it by then."""
        for _ in range(20):
            if link.over.is_set() or not link.talks:
                return
            try:
                with link.dest.talking(10) as t:
                    got = next((a for a in order(t.s, dict(do="list"))["arrived"] if a["id"] == link.id), None)
                if got:
                    there(got["port"])
                    return
            except (GpuError, OSError):
                pass
            time.sleep(0.5)
        for t in list(link.talks):              # it never came up there
            t.close()

    # -- what other computers have ------------------------------------

    def search(self):
        """Look for computers with usbshare in the home network, now and then while somebody sees the list. Those that usbshare on this computer knows are taken, too."""
        if time.monotonic() - self.called < 15:
            return
        self.called = time.monotonic()

        def go():
            found = usb_share.call() + [d for d in usb_share.saved() if d["computer"]]
            self.found = list({(d["host"], d["port"]): dict(kind="usbip", host=d["host"], port=d["port"], title=d["title"]) for d in reversed(found)}.values())
        threading.Thread(target=go, daemon=True).start()

    def around(self, ways, uid):
        """The lists of other computers: [dict(way, name, rows, arrived)], or with "why" in place of the rows when there is none. It waits only a moment: what is not known by
        then comes with the next question, so that a computer that is off holds up nobody."""
        found = []
        for d in ways[:64]:
            try:
                w = Way(d, uid)
            except (Said, ValueError, TypeError) as e:
                found.append((d, None, str(e)))
                continue
            with self.lock:
                look = self.watched.get(w.key)
                if look is None or not look.alive:
                    look = self.watched[w.key] = Look(self, w)
                look.asked = time.monotonic()
            found.append((d, look, ""))
        until = time.monotonic() + 2.5
        for _d, look, _why in found:
            if look:
                look.first.wait(max(0, until - time.monotonic()))
        out, seen = [], set()
        for d, look, why in found:              # Connect comes first. A computer that it can show already does not appear again with usbshare
            if look and look.address and (look.address in seen and d["kind"] == "usbip" or "why" not in look.found and seen.add(look.address)):
                continue
            if look and look.address and d["kind"] == "usbip" and usb_share.our_own(look.address):
                continue                        # this computer itself
            out.append(dict(way=d, address=f"{look.address}:{look.way.port}" if look and look.address else "", **(look.found if look else dict(why=why, kind="trouble"))))
        return out

    # -- the orders ---------------------------------------------------

    def do(self, s, o, uid):
        """Carry out one order and answer it. Returns False when the connection was used up by a device."""
        what = o.get("do")
        if what == "list":
            say(s, self.list())
        elif what == "look":                    # for the window: this computer, the others, and the links that the persons here asked for
            with self.lock:
                links = [dict(x.as_dict(), local=x.local, why=x.why) for x in self.links.values()]
            ways = list(o.get("ways") or [])
            if o.get("find"):
                self.search()
                ways += [d for d in self.found if not any(w.get("kind") == "usbip" and (w.get("host"), w.get("port")) == (d["host"], d["port"]) for w in ways)]
            say(s, dict(self.list(), far=self.around(ways, uid), links=links))
        elif what == "link":
            say(s, self.link(o, uid))
        elif what == "unlink":
            for x in [x for x in self.links.values() if x.id == o.get("id")]:
                self.drop(x)
                self.home(x)
            for a in [a for a in self.arrived.values() if a["id"] == o.get("id")]:        # somebody on another computer sent it here
                usb_ip.pull_out(a["spot"])
            say(s, {})
        elif what == "for":                     # another VM gets a device that is here already
            for x in [x for x in self.links.values() if x.id == o.get("id")]:
                x.vm = str(o.get("vm") or "")
            for a in [a for a in self.arrived.values() if a["id"] == o.get("id")]:
                a["vm"] = str(o.get("vm") or "")
            self.save()
            say(s, {})
        elif what == "recall":
            say(s, dict(shared=self.recall(str(o.get("port")))))
        elif what == "watch":                   # the VMs here have other devices than before
            port, vm = str(o.get("port") or ""), str(o.get("vm") or "")
            if usb_driver.PORT.fullmatch(port) and vm:
                self.watch.given(port, vm, str(o.get("model")), o.get("dev"))
            else:
                self.watch.soon()
            say(s, {})
        elif what == "carry":                   # the person's answer, see usb_keys.allowed()
            usb_keys.allow(o.get("yes") is True)
            say(s, {})
        elif what == "pairings":                # a VM is about to get a Bluetooth adapter. The answer has only a number, never a key
            with self.host() as h:
                say(s, dict(newer=usb_keys.quietly(usb_keys.comes, str(o.get("vm")), h)))
        elif what == "record":                  # for the button Record…, see usb_record.py
            say(s, dict(text=debug.usb_record()))
        elif what == "leaving":                 # somebody is about to take a device out of its VM, see usb.leaving()
            if o.get("vm"):                     # it has a Bluetooth adapter, and can still be asked for its pairings
                with self.host() as h:
                    usb_keys.quietly(usb_keys.leaves, str(o["vm"]), h)
            self.watch.leave(str(o.get("port")))
            say(s, {})
        elif what == "take":                    # the drivers here let go of a device, because a VM gets it. Whoever may open this door may give any device to a VM anyway
            port = str(o.get("port"))
            if not usb_driver.PORT.fullmatch(port) or usb_driver.model(port) == ":":
                raise Said("gone", "It is not plugged in any more.")
            if o.get("whole"):
                usb_driver.whole(usb_driver.model(port))
            if self.lent.get(port, {}).get("rests"):            # another computer had it a moment ago
                self.back(port, bare=True)
            usb_driver.rest(port, usb_driver.SOON)              # before the driver goes, because the adapter can restart from that
            if usb_driver.bluetooth(port):
                self.watch.blue.add(port)
            self.watch.start()
            usb_driver.take([port])
            self.watch.left.pop(port, None)
            say(s, {})
        elif what == "untake":                  # the opposite, after a VM gave it up. rest: see usb_driver.rest()
            port = str(o.get("port"))
            if not o.get("rest") and self.lent.get(port, {}).get("rests"):
                self.back(port)
            rests = bool(o.get("rest")) and usb_driver.PORT.fullmatch(port) and usb_driver.bluetooth(port)
            usb_driver.rest(port, usb_driver.REST if rests else 0)
            usb_driver.give_back()
            self.watch.refresh()
            say(s, dict(rest=usb_driver.REST if rests else 0))
        elif what == "free":
            say(s, self.free(o["device"], str(o.get("took_from") or "")))
        elif what == "password":                # for the usbshare of another computer. None forgets everything about it
            w = Way(o["way"], uid)
            if o.get("password") is None:
                Way.known.pop(f"{w.host}:{w.port}", None)
            else:
                Way.known.setdefault(f"{w.host}:{w.port}", {})["password"] = str(o["password"])
            Way.plain.pop(f"{w.host}:{w.port}", None)
            self.save()
            with self.lock:
                self.watched.pop(w.key, None)   # the next look is a new one, which does not wait after the refusal
            say(s, {})
        elif what == "share":
            self.share(o.get("devices") or [], bool(o.get("on")), o.get("password"))
            say(s, {})
        elif what == "at":                      # an order for the service of another computer
            with Way(o["way"], uid).talking(120) as t:
                got = order(t.s, o["order"])
            self.look_again()
            say(s, got)
        elif what == "export":
            port, about = self.ready(o["device"], str(o.get("to") or "another computer"), bool(o.get("force")), bool(o.get("again")), str(o.get("took_from") or ""))
            try:
                say(s, dict(about=about))
            except OSError:
                self.back(port)
                raise
            self.lend(port, s)
            return False
        elif what == "import":
            i, about = o["info"], o["about"]
            info = dict(id=str(i["id"]), frm=str(i["frm"]), vm=str(i.get("vm") or ""), again=bool(i.get("again")), drivers=bool(i.get("drivers")), device=dict(i["device"]))
            usb_ip.module("vhci-hcd", usb_ip.IN.format(0))       # what can go wrong goes wrong before the answer
            say(s, {})
            self.take(s, {k: int(about[k]) for k in ("bus", "dev", "speed")}, info)
            return False
        else:
            raise Said("trouble", "This virtual-virtman does not know that order. Install the same version on both computers.")
        return True

    # -- usbshare and other programs for USB/IP -----------------------

    def share(self, devices, on, password=None):
        """Offer devices to usbshare and other USB/IP programs in the home network, or no longer. They stay usable here until somebody takes one. password: a new one for all of
        them, "" for none, or None to leave it as it is."""
        before = bool(self.shared)
        if on:
            usb_share.certificate()             # what can go wrong goes wrong now
        if password is not None:
            self.password = str(password)
        for d in devices:
            port = str(d.get("port"))
            if not usb_ip.BUSID.fullmatch(port):
                raise Said("trouble", "That is no USB device.")
            with self.lock:
                self.shared = [x for x in self.shared if x["port"] != port] + ([dict(port=port, vendor=str(d["vendor"]), product=str(d["product"]))] if on else [])
        self.save()
        if self.shared and not self.tcp:
            self.listen()
            if self.tcp_why:
                why, self.shared = self.tcp_why, []
                self.save()
                raise Said("trouble", why)
        if bool(self.shared) != before:
            self.firewall(bool(self.shared))
        self.stop_listening()

    def stop_listening(self):
        """Close the port when nothing is shared any more."""
        if not self.shared and self.tcp:
            t, self.tcp = self.tcp, None
            t.shutdown(socket.SHUT_RDWR)        # close() alone does not wake the thread that waits there
            t.close()
            if self.calls:
                self.calls.close()
                self.calls = None

    def firewall(self, on):
        """Through a firewall that is on, from home networks only. One that is off stays off."""
        try:
            if distro.firewalld() or "Status: active" in gpu.run("ufw", "status")[1]:
                gpu.share_port(on, usb_ip.PORT)
                gpu.share_port(on, usb_share.CALL_PORT, "udp")
        except GpuError as e:
            log.warning("USB: %s", e)

    def listen(self):
        try:
            self.tcp, self.tcp_why = socket.create_server(("", usb_ip.PORT), backlog=8), ""
        except OSError as e:
            running = gpu.run("pgrep", "-x", "usbshare")[0] == 0
            self.tcp_why = ("usbshare runs on this computer and shares its devices already. Choose them in its own window." if running else
                            f"Port {usb_ip.PORT}, which USB/IP uses, is taken by another program, perhaps by usbipd. {e.strerror}.")
            return
        try:
            self.context = usb_share.server()
            with open(gpu.P(usb_share.CERTIFICATE), encoding="ascii") as f:
                mark = hashlib.sha256(ssl.PEM_cert_to_DER_cert(re.search("-----BEGIN CERT.*?-----END CERTIFICATE-----", f.read(), re.S)[0])).hexdigest()
            self.calls = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self.calls.bind(("", usb_share.CALL_PORT))
            threading.Thread(target=usb_share.respond, args=(self.calls, lambda: dict(name=self.name, port=usb_ip.PORT, password=bool(self.password), fingerprint=mark, devices=[])), daemon=True).start()
        except (GpuError, OSError, ValueError) as e:       # it still works for those that know the address, or for plain USB/IP
            log.warning("USB: usbshare on other computers may not find this one: %s", e)
        threading.Thread(target=self.strangers, args=(self.tcp,), daemon=True).start()

    def offered(self):
        """The ports that other programs may see: shared, still the same device, and not lent."""
        with self.lock:
            return [d["port"] for d in self.shared if d["port"] not in self.lent and (gpu.read(f"{usb_ip.USB}/{d['port']}/idVendor"), gpu.read(f"{usb_ip.USB}/{d['port']}/idProduct")) ==
                    (d["vendor"], d["product"])]

    def names(self):
        """More about the shared devices, for usbshare: see usb_share.names()."""
        with self.lock:
            shared, lent = {d["port"] for d in self.shared}, dict(self.lent)
        out = {}
        for r in self.rows():
            if r["port"] in shared:
                user = lent[r["port"]]["to"] if r["port"] in lent else usb.user(r)
                out[r["port"]] = dict(name=r["name"], serial=r.get("serial") or "", used_by=dict(address=user, name=user, link="") if user else None)
        return out

    def strangers(self, door):
        """Serve them. Only computers of the home network or of a VPN get an answer. The first byte tells the two languages apart: an encrypted greeting starts with 0x16."""
        def one(s, address):
            carrier = None
            with contextlib.suppress(OSError, GpuError), s:
                if not near(address):
                    return
                s.settimeout(10)
                usb_share.tune(s)
                if s.recv(1, socket.MSG_PEEK) == b"\x16":
                    if not self.context or not (t := usb_share.admit(s, self.context, self.password)):
                        return
                    carrier = usb_share.Carrier(t)
                    s = carrier.end
                    s.settimeout(10)
                elif self.password:
                    log.info("USB/IP for %s: refused, because a password is set and plain USB/IP has none", address)
                    return

                def lend(port, greet):
                    d = next(x for x in self.shared if x["port"] == port)
                    got, about = self.ready(d, address)
                    try:
                        greet(about)
                        s.settimeout(None)
                    except OSError:
                        self.back(got)
                        raise
                    self.lend(got, s, lambda: not (carrier and carrier.over.is_set()))

                def offered():
                    """usbshare also wants to see what somebody has already, and who, or it takes the device for unplugged."""
                    with self.lock:
                        return self.offered() + ([(d["port"], self.lent[d["port"]]["about"]) for d in self.shared if self.lent.get(d["port"], {}).get("about")] if carrier else [])
                try:
                    usb_ip.answer(s, offered, lend, {usb_share.ASK_NAMES: lambda: usb_share.tell_names(s, self.names())} if carrier else None)
                except (GpuError, ValueError, struct.error, UnicodeError, StopIteration, usb.libvirt.libvirtError) as e:
                    log.info("USB/IP for %s: %s", address, e)
                finally:
                    if carrier:                 # what was said last goes out before it ends, see Carrier.carry()
                        s.close()
                        carrier.wait(3)
                        carrier.terminate()
        while True:
            try:
                s, address = door.accept()
            except OSError:                     # sharing was turned off
                return
            threading.Thread(target=one, args=(s, address[0]), daemon=True).start()

    # -- the door -----------------------------------------------------

    def serve(self, s):
        """One connection through the door, until it ends."""
        uid = struct.unpack("3i", s.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]
        with self.lock:
            self.busy += 1
        try:
            with s:
                while True:
                    try:
                        o = hear(s)
                        if o is None or not self.do(s, o, uid):
                            return
                    except Said as e:
                        say(s, dict(no=e.kind, why=str(e)))
                    except (GpuError, usb.libvirt.libvirtError) as e:
                        say(s, dict(no="trouble", why=str(e)))
                    except (KeyError, TypeError, ValueError, AttributeError) as e:
                        log.exception("USB: an order")
                        say(s, dict(no="trouble", why=f"The order was not complete: {e}"))
        except OSError as e:                    # whoever asked is gone
            log.debug("USB: %s", e)
        finally:
            with self.lock:
                self.busy, self.last = self.busy - 1, time.monotonic()

    def idle(self):
        """Whether the service can end, because it holds nothing."""
        with self.lock:
            for k in [k for k, v in self.watched.items() if not v.alive]:
                del self.watched[k]
            return not (self.busy or self.links or self.arrived or self.lent or self.shared or self.watched or self.watch.busy()) and time.monotonic() - self.last > IDLE


class Look:
    """Reads the list of another computer again and again over one connection, for as long as somebody wants to see it."""
    EVERY, UNWATCHED = 3, 15                    # seconds between two looks; seconds after which nobody is watching any more

    def __init__(self, service, way):
        self.way, self.asked, self.alive = way, time.monotonic(), True
        self.first, self.again = threading.Event(), threading.Event()       # the list is up to date; look again now and not only after the usual time
        self.found, self.address = dict(why="Still connecting.", kind="wait"), ""
        threading.Thread(target=self.go_on, daemon=True).start()

    def wanted(self):
        self.alive = time.monotonic() - self.asked < self.UNWATCHED
        return self.alive

    def go_on(self):
        try:
            while self.wanted():
                try:
                    if not self.address:        # so that the same computer is known again on another way
                        with contextlib.suppress(OSError):
                            self.address = socket.gethostbyname(self.way.host)
                    with self.way.talking(20) as t:
                        if self.way.kind == "usbip":    # such a server answers one question and hangs up
                            have, more = usb_ip.devices(t.s), {}
                            if have and t.p:
                                with self.way.talking(20) as t2:
                                    more = usb_share.names(t2.s)
                            self.found = dict(name=self.way.title, rows=[foreign(d, more.get(d["port"])) for d in have], arrived=[], program="usbshare" if t.p else "USB/IP")
                        while self.way.kind == "ssh" and self.wanted():
                            got = order(t.s, dict(do="list"))
                            self.found = dict(name=got["name"], rows=got["rows"], arrived=got["arrived"], machine=got.get("machine", ""), boot=got.get("boot", ""))
                            if not self.again.is_set():     # otherwise this one was read too early
                                self.first.set()
                            self.again.wait(self.EVERY)
                            self.again.clear()
                except (GpuError, OSError, ValueError, KeyError, struct.error) as e:
                    self.found = dict(why=str(e), kind=getattr(e, "kind", "trouble"))
                self.first.set()
                # One that is off is asked less often, and one that refuses the key much less, because its SSH server counts that
                time.sleep({"login": 60, "nodoor": 20, "password": 30}.get(self.found.get("kind"), 8) if "why" in self.found else self.EVERY)
        finally:
            self.alive = False


# ---------------------------------------------------------------- small helpers

near = usb_share.near


def virtual(port):
    """Whether the device sits in a USB controller that QEMU made. This computer is then a VM, and the device came from its host. One in a real controller, also in a VM that has a
    whole controller, is not. 1af4 is the number that QEMU gives all its own cards as their maker."""
    at = os.path.realpath(gpu.P(f"{usb_ip.USB}/{port}"))
    while "/pci" in at and not os.path.exists(f"{at}/subsystem_vendor"):
        at = os.path.dirname(at)
    try:
        with open(f"{at}/subsystem_vendor", encoding="ascii") as f:
            return f.read().strip() == "0x1af4"
    except OSError:
        return False


def identity():
    """What tells this computer from all others: {"machine", "boot"}. Two entries of Connect can lead to the same computer, and a computer can be a VM on another one. Then the same
    device is seen twice, and its name can't tell that, because two equal dongles are two devices. This can.

    machine: the number of the board. In a VM it is the VM's own uuid, as libvirt on its host knows it. boot: a new random number at each start of Linux, so that a copy of an
    installation, or a board whose maker gave all of them the same number, is never taken for another computer."""
    return dict(machine=gpu.read("/sys/class/dmi/id/product_uuid").strip().lower(), boot=gpu.read("/proc/sys/kernel/random/boot_id").strip())


BY_OTHERS = "Another program on this computer, usbshare or one for USB/IP, gave it to another computer. Take it back in that program."


def foreign(d, more=None):
    """A row for a device of another program. more: what usbshare says of it. Plain USB/IP tells numbers only, so then the names come from this computer's own list of USB devices."""
    more = more or {}
    used = more["used_by"] if isinstance(more.get("used_by"), dict) else {}
    said = dict(x.strip().split("=", 1) for x in gpu.run("systemd-hwdb", "query", f"usb:v{d['vendor'].upper()}p{d['product'].upper()}")[1].splitlines() if "=" in x)
    kinds = [usb.POINTING.get(f"{p:02x}", "") if c == 3 else usb.CLASSES.get(f"{c:02x}", "") for c, _s, p in d["parts"]]
    user = str(used.get("name") or used.get("address") or "")
    return dict(vendor=d["vendor"], product=d["product"], name=str(more.get("name") or "") or usb.full_name(said.get("ID_VENDOR_FROM_DATABASE", ""), said.get("ID_MODEL_FROM_DATABASE", "")), port=d["port"], serial=str(more.get("serial") or ""), bus=d["bus"],
                dev=d["dev"], kinds=list(dict.fromkeys(filter(None, kinds))), online=False, drives=None, here=True, on=True, has=False, later=False, other="", other_id="", disk="", disk_id="",
                mine=False, also=[], twin=False, ejects=bool(more),
                **(dict(lent=user, by_us=bool(used.get("address")) and usb_share.our_own(str(used["address"]))) if user else {}))


def join(a, b):
    """Pass everything on between two connections, until one of them ends. For a device that goes from one computer to another through this one."""
    def one_way(x, y):
        try:
            while d := x.recv(262144):
                y.sendall(d)
        except OSError:
            pass
        for s in (x, y):
            with contextlib.suppress(OSError):
                s.shutdown(socket.SHUT_RDWR)
    t = threading.Thread(target=one_way, args=(a, b), daemon=True)
    t.start()
    one_way(b, a)
    t.join()


PARTS = "__init__", "own_files", "distro", "gpu", "debug", "usb_driver", "virsh", "usb", "usb_ip", "usb_share", "usb_watch", "usb_keys", "usb_door"       # the files that this service consists of
ALONE = "/usr/local/lib/virtmenu/usb.pyz"       # where they are on a computer without virtual-virtman


def part(group):
    """This service for a computer without virtual-virtman, as the page Connect puts it there: {"name", "title", "version", "files": {path: [mode, base64]}, "units"}. All of it is one file with
    Python code, which needs nothing but Python's own library. group: whose members may open the door."""
    here, packed = os.path.dirname(os.path.abspath(__file__)), io.BytesIO()
    with zipfile.ZipFile(packed, "w", zipfile.ZIP_DEFLATED) as z:
        def add(name, content):                 # always with the same date, so that the same version is the same file
            z.writestr(zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0)), content, zipfile.ZIP_DEFLATED)
        for name in PARTS:
            with open(f"{here}/{name}.py", encoding="utf-8") as f:
                add(f"virtmenu/{name}.py", f.read())
        add("__main__.py", "from virtmenu import usb_door\nusb_door.main()\n")
    folder, files = next(p for p in ("/usr/lib/systemd/system", os.path.join(os.path.dirname(here), "data")) if os.path.exists(f"{p}/{UNITS[0]}")), {ALONE: packed.getvalue()}
    for unit in UNITS:
        with open(f"{folder}/{unit}", encoding="utf-8") as f:
            text = f.read().replace("SocketGroup=libvirt", f"SocketGroup={group}").replace("/usr/sbin/virtmenu-gpu usb-door", f"/usr/bin/python3 -I {ALONE}")
        files[f"/etc/systemd/system/{unit}"] = text.encode()
    mark = hashlib.sha256(b"".join(files.values())).hexdigest()[:12]
    return dict(name="usb", title="USB devices", version=f"{__version__}-{mark}", files={p: [0o644, base64.b64encode(c).decode()] for p, c in files.items()}, units=list(UNITS))


def main():
    """The service. systemd hands it the open door as file 3, see virtmenu-usb.socket."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if os.environ.get("LISTEN_PID") != str(os.getpid()):
        raise GpuError("This is for the service virtmenu-usb.")
    os.environ.pop("LISTEN_FDS", None)
    os.environ.pop("LISTEN_PID", None)
    door = socket.socket(fileno=3)
    os.set_inheritable(3, False)
    service = Service()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    service.load()
    service.watch.soon()                        # VMs can run already
    service.last -= IDLE - 10                   # at the start of the computer nobody may want anything, and then it ends soon
    door.settimeout(5)
    try:
        while True:
            try:
                s, _address = door.accept()
            except TimeoutError:
                service.watch.tick()
                if service.idle():
                    return
                continue
            s.settimeout(None)
            threading.Thread(target=service.serve, args=(s,), daemon=True).start()
    finally:                                    # the links stay noted, and are built again at the next start
        for a in list(service.arrived.values()):
            usb_ip.pull_out(a["spot"])
        service.watch.loud()
        for port in list(service.lent):
            usb_ip.take_back(port)
        for port in usb_driver.resting():       # nobody would end that
            usb_driver.rest(port, 0)
        usb_driver.give_back()
