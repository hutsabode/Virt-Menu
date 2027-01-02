"""The line to the helper on a real computer, so that this computer's programs can be shown there as windows. helper/far.c is the other end, and explains why it is made like this.

A VM's helper calls over a network that ends inside this computer. A real computer is reached over a network that others use, too, so everything goes through TLS 1.3. Each side has a key that never
leaves it, and knows the other's certificate since the helper was put in, see far_mesh.py. Nobody else gets a word in, and nobody on the way can read or change anything, MeshCentral's server included.

    Keys     this computer's own key and certificate
    Door     where the helpers call, straight over the network. It is open only while there are computers that may call
    Carry    joins a line in TLS and the ordinary socket that lend.Lender works with
    through_mesh   the other way, through the MeshCentral server and the agent there, for a computer that can't call

There is no GTK in this file."""
import base64
import hashlib
import ipaddress
import json
import os
import select
import socket
import ssl
import subprocess
import threading
import time

from . import own_files
from .debug import log

PORT = 47790                                    # where the helpers call. The VMs' own numbers begin at 47800, on a network of their own
THERE = 47799                                   # helper/far.c: where the helper listens on its own computer, for what comes through MeshCentral's agent
NAME = "virtual-virtman"                        # in our certificate. The helper asks for it
DRIVES_THERE = 47798                            # the same for the files, see far_drives.py
FROM_FAR, READY, NOBODY = b"VMFARIN1", b"VMFAROK1", b"NOBODY\0\0"          # as in helper/far.c
PREFIX = "far:"                                 # such a computer stands where VMs stand, and this in front of its number tells it from a VM's uuid and from an IP address
PATIENCE = 8                                    # seconds for everything until the line is ready
ADDRESSES = 12                                  # as many as the helper keeps


class NobodyThere(OSError):
    """The helper answers, but nobody is signed in there, so no window can be shown."""


def is_far(owner):
    """Whether this is such a computer and not a VM."""
    return str(owner).startswith(PREFIX)


def mark(der):
    """A short number for a certificate. It names the computer in the settings. What counts for the line is the whole certificate."""
    return hashlib.sha256(der).hexdigest()[:16]


class Keys:
    """This computer's own key. It is made once, and stays: the helpers out there know its certificate."""

    def __init__(self, folder=None):
        self.folder = folder or os.path.join(own_files.config_dir(), "virtmenu", "far")
        self.key, self.cert = (os.path.join(self.folder, n) for n in ("key.pem", "cert.pem"))

    def make(self):
        """Sure that it is there. Takes a moment the first time."""
        if os.path.exists(self.key) and os.path.exists(self.cert):
            return self
        os.makedirs(self.folder, mode=0o700, exist_ok=True)
        part = self.key + ".new"
        old = os.umask(0o077)                   # nobody else may read it, from its first moment on
        try:
            subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-sha256", "-days", "36500", "-subj", f"/CN={NAME}",
                            "-addext", f"subjectAltName=DNS:{NAME}", "-keyout", part, "-out", self.cert + ".new"], check=True, capture_output=True, timeout=30)
        finally:
            os.umask(old)
        os.replace(self.cert + ".new", self.cert)
        os.replace(part, self.key)              # last, so a key is only there together with its certificate
        return self

    def der(self):
        with open(self.cert, encoding="ascii") as f:
            return ssl.PEM_cert_to_DER_cert(f.read())

    def rules(self, known):
        """The side that is called, also when this computer began the connection through MeshCentral: then the helper knows us by the same certificate in both cases. known: the certificates of
        the computers that may come, as bytes."""
        c = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        c.minimum_version = ssl.TLSVersion.TLSv1_3
        c.load_cert_chain(self.cert, self.key)
        c.verify_mode = ssl.CERT_REQUIRED
        c.num_tickets = 0                       # no shortcut for the next time: both prove themselves each time
        # Each certificate there counts for itself. Without this, the library looks for the one with the caller's name, and all helpers have the same: it took the first, compared only that one, and
        # refused every computer but the first. Nobody gets in by it who isn't known, because secure() also compares the whole certificate
        c.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
        c.load_verify_locations(cadata="".join(ssl.DER_cert_to_PEM_cert(d) for d in known))
        return c


def addresses():
    """Where this computer can be called now: its IPv4 addresses, without those that end inside it. The ones on a real card come first."""
    try:
        out = subprocess.run(["ip", "-j", "-d", "-4", "address", "show", "up"], capture_output=True, text=True, timeout=5, check=True).stdout
        cards = json.loads(out)
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        log.info("This computer's own addresses are not known: %s", e)
        return []
    found = []
    for c in cards:
        kind = (c.get("linkinfo") or {}).get("info_kind", "")
        for a in c.get("addr_info") or ():
            ip = ipaddress.ip_address(a.get("local", "127.0.0.1"))
            # A bridge can lead out, when it has the network cable in it, or only to VMs, as libvirt's does. A call to that one fails quickly, so only those that are sure are left out
            if ip.is_loopback or ip.is_link_local or c.get("ifname", "").startswith(("virbr", "docker", "vnet", "veth", "br-")) or str(ip).startswith("10.213."):
                continue
            found.append((bool(kind), str(ip)))
    return [ip for _kind, ip in sorted(found, key=lambda f: f[0])][:ADDRESSES]


def is_here(ip):
    """Whether this address is one of this computer's own. Only then can a socket stand at it."""
    try:
        with socket.socket(socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind((ip, 0))
        return True
    except OSError:
        return False


def machine():
    """What tells this computer from others, for the settings: they can be copied to another one, see virtmenu-settings."""
    try:
        with open("/etc/machine-id", encoding="ascii") as f:
            return f.read().strip()
    except (OSError, ValueError):
        return ""


class Carry:
    """Joins a line in TLS and an ordinary socket, in a thread of its own. The library must not be used by two threads at the same time, and lend.py has one that sends and one that hears."""
    PIECE = 1 << 18
    silent = 0                                  # seconds without an answer after which the line ends by itself. 0: never. Only where every word gets one

    def __init__(self, safe, first=b""):
        """safe: the ssl.SSLSocket. first: what came through it already. inside is what lend.py gets."""
        self.safe, self.first = safe, first
        self.inside, self.mine = socket.socketpair()
        for s in (self.inside, self.mine):
            s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1 << 20)
        safe.setblocking(False)
        self.mine.setblocking(False)
        self.began, self.sent, self.heard = time.monotonic(), 0, 0
        threading.Thread(target=self.run, daemon=True, name="far line").start()

    def run(self):
        try:
            self._carry()
        except (OSError, ValueError) as e:      # ssl's own errors are a kind of OSError
            log.info("The line to another computer ended: %s", e)
        finally:
            for s in (self.safe, self.mine):
                try:
                    s.close()
                except OSError:
                    pass

    def _carry(self):
        safe, mine = self.safe, self.mine
        room = memoryview(bytearray(self.PIECE))
        unanswered = None                       # since when something is on its way without a word from there
        out, back = room[:0], self.first        # out: on its way to the helper. back: on its way to lend.py
        while True:
            moved, safe_write = False, False
            if not out:
                try:
                    n = mine.recv_into(room)
                    if not n:
                        return                  # lend.py has ended it
                    out = room[:n]
                except BlockingIOError:
                    pass
            if out:
                try:
                    n = safe.send(out)
                    out, moved, self.sent = out[n:], True, self.sent + n
                    unanswered = unanswered or time.monotonic()
                except ssl.SSLWantWriteError:
                    safe_write = True
                except ssl.SSLWantReadError:
                    pass
            if not back:
                try:
                    back = safe.recv(1 << 16)
                    if not back:
                        return
                    unanswered, self.heard = None, self.heard + len(back)
                except (ssl.SSLWantReadError, ssl.SSLWantWriteError):
                    pass
            if back:
                try:
                    back, moved = back[mine.send(back):], True
                except BlockingIOError:
                    pass
            if self.silent and unanswered and time.monotonic() - unanswered > self.silent:
                raise OSError(f"no answer for {self.silent} seconds")
            if not moved:
                # What the library has read but not given out yet is no news for select(), but there is none here: recv() above took all that there was
                select.select([s for s, want in ((safe, not back), (mine, not out)) if want], [s for s, want in ((safe, safe_write), (mine, bool(back))) if want], [], 1)


def _exactly(s, n, until):
    got = b""
    while len(got) < n:
        s.settimeout(max(0.1, until - time.monotonic()))
        piece = s.recv(n - len(got))
        if not piece:
            raise OSError("it closed the line")
        got += piece
    return got


def secure(raw, rules, known):
    """TLS on this connection, until both sides are sure of each other. known: {number of a computer: its certificate}. Returns (number, lend.py's socket, Carry). Raises OSError."""
    until = time.monotonic() + PATIENCE
    raw.settimeout(PATIENCE)
    try:
        safe = rules.wrap_socket(raw, server_side=True)
    except BaseException:
        raw.close()
        raise
    try:
        its = safe.getpeercert(True)
        who = next((i for i, der in known.items() if der == its), None)         # the library has checked it already. This also says which one it is
        if who is None:
            raise OSError("it is no computer that was connected here")
        safe.sendall(READY)
        word = _exactly(safe, 8, until)
        if word == NOBODY:
            raise NobodyThere("nobody is signed in there")
        carry = Carry(safe, word)
        return who, carry.inside, carry
    except BaseException:
        safe.close()
        raise


def notice_loss(s):
    """A computer that vanishes without a word, such as one whose cable is pulled, is noticed after half a minute. Otherwise it takes Linux a quarter of an hour, and programs would wait for it."""
    for level, what, value in ((socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1), (socket.IPPROTO_TCP, socket.TCP_KEEPIDLE, 15), (socket.IPPROTO_TCP, socket.TCP_KEEPINTVL, 5),
                               (socket.IPPROTO_TCP, socket.TCP_KEEPCNT, 3), (socket.IPPROTO_TCP, socket.TCP_USER_TIMEOUT, 30000)):
        s.setsockopt(level, what, value)


class Door:
    """Where the helpers call. It opens with the first computer and closes with the last, so nobody who doesn't use this has an open port."""

    def __init__(self, keys, known, came, port=PORT, host=""):
        """known(): {number: certificate as bytes} of those that may come, asked at each call. came(number, socket, where from, its address, Carry): one is there."""
        self.keys, self.known, self.came, self.port, self.host = keys, known, came, port, host
        self.s, self.trouble, self.closed = None, "", False
        self.waiting = threading.BoundedSemaphore(16)           # strangers can call as often as they like, but not use up this program
        threading.Thread(target=self.run, daemon=True, name="far door").start()

    def run(self):
        while not self.closed:
            if not self.known():
                time.sleep(1)
                continue
            try:
                with socket.create_server((self.host, self.port), backlog=16) as self.s:
                    self.trouble = ""
                    log.info("Other computers' helpers can call at port %d", self.port)
                    self.s.settimeout(2)
                    while not self.closed and self.known():
                        try:
                            raw, at = self.s.accept()
                        except TimeoutError:
                            continue
                        if not self.waiting.acquire(blocking=False):
                            raw.close()
                            continue
                        threading.Thread(target=self.meet, args=(raw, at[0]), daemon=True, name="far in").start()
            except OSError as e:
                if not self.closed and str(e) != self.trouble:
                    self.trouble = str(e)
                    log.info("Other computers' helpers can't call at port %d: %s", self.port, e)
                time.sleep(3)

    def meet(self, raw, where):
        try:
            raw.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            notice_loss(raw)
            known = self.known()
            who, inside, carry = secure(raw, self.keys.rules(known.values()), known)
        except (OSError, ValueError) as e:
            log.info("A call from %s was not let in: %s", where, e)
            return
        finally:
            self.waiting.release()
        self.came(who, inside, f"straight from {where}", where, carry)

    def close(self):
        self.closed = True
        if self.s:
            try:
                self.s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def through_mesh(server, node, keys, known, port=THERE):
    """The line to the helper on this computer through MeshCentral: this computer, its server, the agent there, and the helper, which listens only on its own computer. server: a connected mesh.Server.
    known: as in secure(), with this one computer. port: THERE or DRIVES_THERE. Returns what secure() does. Raises OSError, or mesh.MeshError."""
    import websocket

    from . import mesh
    cookie = server.ask({"action": "authcookie"}, "authcookie")["cookie"]
    query = {"browser": 1, "auth": cookie, "nodeid": node, "tcpport": port, "tcpaddr": "127.0.0.1", **({"key": server.key} if server.key else {})}
    ws = mesh.dial(server.url, "meshrelay.ashx", query, server.mark)
    near, end = socket.socketpair()
    try:
        notice_loss(ws.sock)
        ws.settimeout(PATIENCE)
        until = time.monotonic() + PATIENCE
        while (said := ws.recv()) not in ("c", "cr", b"c", b"cr"):
            if not said or time.monotonic() > until:
                raise OSError("its agent did not answer")
    except (websocket.WebSocketException, OSError) as e:
        ws.close()
        near.close()
        end.close()
        raise OSError(f"MeshCentral does not get through to it: {e}") from e

    def shut():
        for s in (near, end):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        ws.close(timeout=1)

    def there():
        """What we send. In pieces that the agent takes at once."""
        try:
            while piece := end.recv(1 << 16):
                ws.send_binary(piece)
        except (websocket.WebSocketException, OSError) as e:
            log.info("The way through MeshCentral ended: %s", e)
        shut()

    def back():
        try:
            ws.settimeout(None)
            while True:
                kind, data = ws.recv_data()
                if kind == websocket.ABNF.OPCODE_BINARY:
                    end.sendall(data)
                elif kind == websocket.ABNF.OPCODE_CLOSE:
                    break
        except (websocket.WebSocketException, OSError) as e:
            log.info("The way through MeshCentral ended: %s", e)
        shut()
        end.close()
    end.sendall(b"")
    for work in (there, back):
        threading.Thread(target=work, daemon=True, name="far mesh").start()
    near.sendall(FROM_FAR)
    return secure(near, keys.rules(known.values()), known)


BESIDE = 2, 33, 0                               # from this helper on, a VM of this computer keeps its own line for windows and the mouse, and only its drives use the one of this file


def is_beside(row):
    """Whether this connected computer is a VM of this one that kept its own line. row: its settings. Older helpers gave it up, see FarPages.far_meshed()."""
    found = tuple(int(n) for n in str(row.get("version") or "0").split(".") if n.isdecimal())
    return bool(row.get("first")) and found >= BESIDE


def settings_for(keys, name, where, bar, replace=False, first=False):
    """The file that the helper gets, see far_on() in helper/far.c. name: who shows the windows, as the person there reads it. where: addresses() of this computer. bar: (width, height, where the
    button begins, its pixels). first: it is a VM of this computer, so only its drives shall use this line, see far_first() in helper/far.c."""
    lines = [f"name={' '.join(name.split())}", f"cert={base64.b64encode(keys.der()).decode()}", *(f"at={ip}:{PORT}" for ip in where), f"replace={int(replace)}", f"first={int(first)}"]
    w, h, button, pixels = bar
    return ("\n".join(lines) + f"\nbar={w},{h},{button},{base64.b64encode(pixels).decode()}\n").encode()
