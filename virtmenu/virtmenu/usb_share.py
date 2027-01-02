"""The language of the program usbshare, in both directions: virtual-virtman takes devices from a computer that runs it, and gives it devices. usbshare itself stays as it is.

It is USB/IP, see usb_ip.py, inside an encrypted connection (TLS) on the same port 3240. This comes on top of it, all of it as in usbshare 1.0.27:
- Each computer has a certificate that it made itself. Nobody signed it, so what counts is that it stays the same: its fingerprint is noted the first time.
- Then the server sends the nine letters USBSHARE1 and 16 random bytes, and the client proves with them that it knows the password. The password itself is never sent.
- One question more than USB/IP has: the names of the devices, their serial numbers, and who uses them.
- Computers that share something answer a call to everybody in the home network, on port 3241.

The kernel can't speak TLS for a device here. So it gets one end of a pair of sockets, and Carrier passes on everything between the other end and the encrypted connection."""
import configparser
import hashlib
import hmac
import ipaddress
import json
import os
import selectors
import socket
import ssl
import struct
import threading
import time

from . import gpu, usb_ip
from .usb_ip import IpError

MAGIC = b"USBSHARE1"
ASK_NAMES, NAMES = 0x80F0, 0x00F0
CALL, CALL_PORT = b"USBSHARE?", 3241
CONFIG = "/etc/usbshare.conf"                   # usbshare's own settings on this computer, if it is installed. Only read here, never written
CERTIFICATE = "/etc/virtmenu/usb-share.pem"     # this computer's own, together with its key
ROOM = 1 << 20                                  # so much may wait on the way in one direction, before the sender has to wait as well


class Password(IpError):
    """It wants a password, or another one."""


class Plain(IpError):
    """The other program does not encrypt, so it is not usbshare."""


# ---------------------------------------------------------------- the encrypted connection

def tune(s):
    """usb_ip.tune(), and what usbshare found out about sound: urgent packets, which are acknowledged at once. Otherwise speakers lag."""
    usb_ip.tune(s)
    for level, option, value in ((socket.IPPROTO_IP, socket.IP_TOS, 0xB8), (socket.SOL_SOCKET, socket.SO_PRIORITY, 6), (socket.IPPROTO_TCP, socket.TCP_QUICKACK, 1)):
        try:
            s.setsockopt(level, option, value)
        except OSError:                         # a matter of speed only
            pass


def proof(password, nonce):
    return hmac.new(password.encode(), MAGIC + nonce, hashlib.sha256).digest()


def enter(s, password):
    """The client's side, on a fresh TCP connection. Returns (the encrypted connection, the fingerprint of the other computer)."""
    c = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    c.check_hostname, c.verify_mode, c.minimum_version = False, ssl.CERT_NONE, ssl.TLSVersion.TLSv1_2       # who it is, the fingerprint tells
    try:
        t = c.wrap_socket(s)
    except TimeoutError:
        raise
    except (ssl.SSLError, ConnectionError) as e:        # a program without encryption hangs up on such a greeting, or answers something else
        raise Plain("It does not encrypt.") from e
    who = hashlib.sha256(t.getpeercert(True)).hexdigest()
    if usb_ip.get(t, len(MAGIC)) != MAGIC:
        raise IpError("The program there is no usbshare that this virtual-virtman knows.")
    t.sendall(proof(password, usb_ip.get(t, 16)))
    if usb_ip.get(t, 2) != b"OK":
        raise Password("The password is wrong." if password else "It asks for a password.")
    return t, who


def certificate():
    """This computer's own certificate. The program openssl makes it at the first use, because Python can't."""
    path = gpu.P(CERTIFICATE)
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        key, cert = path + ".key", path + ".new"
        old = os.umask(0o077)                   # nobody else may read the key, not even for a moment
        try:
            code, said = gpu.run("openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", "36500", "-subj", "/CN=usbshare", "-keyout", key, "-out", cert)
            if code:
                raise IpError(f"This computer could not make its certificate for encrypted sharing. It needs the program openssl. {said.strip()[-300:]}")
            with open(key, "rb") as k, open(cert, "ab") as c:
                c.write(k.read())
            os.replace(cert, path)
        finally:
            os.umask(old)
            for p in (key, cert):
                if os.path.exists(p):
                    os.unlink(p)
    return path


def server():
    """What the server's side of every connection needs."""
    c = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    c.minimum_version = ssl.TLSVersion.TLSv1_2
    c.load_cert_chain(certificate())
    return c


def admit(s, context, password):
    """The server's side. Returns the encrypted connection, or None after a wrong password."""
    t, nonce = context.wrap_socket(s, server_side=True), os.urandom(16)
    t.sendall(MAGIC + nonce)
    if hmac.compare_digest(usb_ip.get(t, 32), proof(password, nonce)):
        t.sendall(b"OK")
        return t
    time.sleep(1)                               # so that nobody can try many passwords quickly
    t.sendall(b"NO")
    t.close()
    return None


# ---------------------------------------------------------------- the names

def names(s):
    """More about the devices of the other computer than USB/IP tells: {port: {"name", "serial", "used_by": None or {"address", "name"}}}."""
    usb_ip.ask(s, ASK_NAMES, wants=NAMES)
    size = struct.unpack(">I", usb_ip.get(s, 4))[0]
    if size > 1 << 22:
        raise IpError("The list of names is too long.")
    got = json.loads(usb_ip.get(s, size))
    return {k: v for k, v in got.items() if isinstance(v, dict)} if isinstance(got, dict) else {}


def tell_names(s, found):
    """The answer to that question."""
    said = json.dumps(found).encode()
    s.sendall(usb_ip.HEAD.pack(usb_ip.VERSION, NAMES, 0) + struct.pack(">I", len(said)) + said)


# ---------------------------------------------------------------- between the kernel and the encrypted connection

class Carrier:
    """Passes a device's data on between the encrypted connection t and a pair of sockets, whose other end (self.end) is for us and later for the kernel.

    One thread does both directions, because Python's encrypted sockets must not be used by two at once. It never waits for one side only: a drive that is being written to answers
    meanwhile, and if both sides waited for each other, everything would stand still.

    usb_door.py treats it like the program ssh, which does the same job on the other way. So it has the same few methods as subprocess.Popen."""

    def __init__(self, t):
        self.t, self.over = t, threading.Event()
        self.end, self.ours = socket.socketpair()
        for s in (self.end, self.ours):
            s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, ROOM)
        self.bell, self.rope = socket.socketpair()      # wakes the thread when it is to stop
        t.setblocking(False)
        self.ours.setblocking(False)
        threading.Thread(target=self.go_on, daemon=True).start()

    def go_on(self):
        try:
            self.carry()
        except (OSError, ssl.SSLError):
            pass
        finally:
            self.over.set()
            for s in (self.t, self.ours, self.bell, self.rope):
                s.close()

    def carry(self):
        t, ours, sel = self.t, self.ours, selectors.DefaultSelector()
        out, back = bytearray(), bytearray()    # on the way to the other computer, and to the kernel here
        ended = False                           # the kernel here is done. What it said last still goes out
        t_waits = False                         # the encrypted connection has more to send than the network takes now
        try:
            for s in (t, ours, self.bell):
                sel.register(s, selectors.EVENT_READ)
            while True:
                if ended and not out:
                    return
                sel.modify(t, (selectors.EVENT_READ if len(back) < ROOM else 0) | (selectors.EVENT_WRITE if t_waits else 0) or selectors.EVENT_READ)
                want = (selectors.EVENT_READ if len(out) < ROOM and not ended else 0) | (selectors.EVENT_WRITE if back else 0)
                if ours in sel.get_map():
                    sel.modify(ours, want) if want else sel.unregister(ours)
                elif want:
                    sel.register(ours, want)
                # What is decrypted already is not seen by select(), so then it must not wait
                ready = {k.fileobj for k, _ in sel.select(0 if t.pending() and len(back) < ROOM else None)}
                if self.bell in ready:
                    return
                if len(back) < ROOM:
                    try:
                        while len(back) < ROOM:
                            d = t.recv(65536)
                            if not d:
                                self.last(back)
                                return
                            back += d
                    except (ssl.SSLWantReadError, ssl.SSLWantWriteError):
                        pass
                    self.quick()
                elif t in ready and not t_waits:
                    time.sleep(0.001)           # the kernel here is slower than the network. Give it a moment
                if back:
                    try:
                        del back[:ours.send(back)]
                    except BlockingIOError:
                        pass
                if not ended and len(out) < ROOM:
                    try:
                        d = ours.recv(262144)
                        ended = not d
                        out += d
                    except BlockingIOError:
                        pass
                t_waits = False
                while out:
                    try:
                        # A copy, because OpenSSL wants to see the same bytes again after a "not now"
                        del out[:t.send(bytes(out[:16384]))]
                    except (ssl.SSLWantWriteError, ssl.SSLWantReadError):
                        t_waits = True
                        break
        finally:
            sel.close()

    def quick(self):
        """Linux forgets this wish again and again."""
        try:
            self.t.setsockopt(socket.IPPROTO_TCP, socket.TCP_QUICKACK, 1)
        except OSError:
            pass

    def last(self, back):
        """The other computer is done. What it said last still goes to the kernel here."""
        self.ours.settimeout(2)
        self.ours.sendall(back)

    def poll(self):
        return 0 if self.over.is_set() else None

    def wait(self, timeout=None):
        self.over.wait(timeout)

    def terminate(self):
        try:
            self.rope.send(b".")
        except OSError:                         # it has ended by itself
            pass

    kill = terminate


# ---------------------------------------------------------------- finding each other

def our_own(address):
    """Whether this is an address of this computer: only then a program can take a place at it."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.bind((address, 0))
        return True
    except OSError:
        return False


def near(address):
    """Whether it is in the home network, or in a VPN such as Tailscale."""
    a = ipaddress.ip_address(address)
    return a.is_private or a.is_link_local or a in ipaddress.ip_network("100.64.0.0/10")


def call(wait=1.5):
    """Ask everybody in the home network who shares devices with usbshare: [dict(host, port, title)], without this computer itself."""
    found = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        try:
            s.sendto(CALL, ("255.255.255.255", CALL_PORT))
        except OSError:                         # there is no network now
            return []
        until = time.monotonic() + wait
        while (left := until - time.monotonic()) > 0:
            s.settimeout(left)
            try:
                said, (address, _port) = s.recvfrom(65535)
                d = json.loads(said)
                port = int(d.get("port") or usb_ip.PORT)
                title = str(d.get("name") or address)[:60]
            except TimeoutError:
                break
            except (OSError, ValueError, TypeError, AttributeError):     # not everything that comes is an answer
                continue
            if 0 < port < 65536 and not our_own(address):
                found[address] = dict(host=address, port=port, title="".join(c for c in title if c.isprintable()))
    return list(found.values())


def saved():
    """The computers that usbshare on this computer knows, with their passwords: [dict(host, port, title, password)]. The person entered them there once, so not here again."""
    c = configparser.RawConfigParser(strict=False, allow_no_value=True, delimiters=("=",), comment_prefixes=("#", ";"))
    try:
        c.read_string(gpu.read(CONFIG) or "")
    except configparser.Error:
        return []
    out = []
    for section in c.sections():
        d = c[section]
        if section.split(" ")[0] in ("computer", "connection") and d.get("host"):
            try:
                port = int(d.get("port") or usb_ip.PORT)
            except ValueError:
                continue
            out.append(dict(host=d["host"], port=port, title=d.get("name") or d["host"], password=d.get("password") or "", computer=section.startswith("computer")))
    return out


def respond(s, about):
    """Answer such calls until the socket is closed. about(): what to say."""
    while True:
        try:
            said, who = s.recvfrom(64)
            if said == CALL and near(who[0]):
                s.sendto(json.dumps(about()).encode(), who)
        except ValueError:
            return
        except OSError:
            if s.fileno() < 0:
                return
            time.sleep(0.2)                     # an answer that did not get out
