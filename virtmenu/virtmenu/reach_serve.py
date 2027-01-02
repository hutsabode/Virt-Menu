"""The service that shows this computer's own screen over VNC. reach.py sets it up.

Two programs, so that the one that listens to strangers is not root:
- serve() is root. It makes the memory for the picture, opens the doors, and starts our helper, the same one that VMs have, which reads the finished picture from
  the graphics driver and plays the mouse and the keyboard. So the lock screen and the sign-in screen are shown, too.
- door() is an account that may do nothing else. It speaks VNC with the viewers, see card_vnc.py, and shares only that memory with the helper.

The helper copies nothing while nobody looks, so without a viewer this costs nothing, and a graphics card stays free for a VM.
"""
import ctypes
import ctypes.util
import grp
import hmac
import json
import logging
import os
import re
import secrets
import signal
import socket
import ssl
import struct
import subprocess
import sys
import threading
import time

from . import card_vnc, reach
from .debug import log
from .gpu import GpuError, read

HELPER = f"{reach.KIT}/virtmenu-helper" if reach.ALONE else "/usr/lib/virtmenu/helper/linux/virtmenu-helper"
ROOM = 1 << 30                                  # for the pictures of all screens. Only what is really used takes memory
NONE, OLD, VENCRYPT = 1, 2, 19                  # ways to sign in, from the public list of VNC's numbers
X509_PLAIN = 262                                # VeNCrypt: encrypted with a certificate, then a name and a password
TLS_PLAIN = 259                                 # the same without a certificate, see _easy_context()
# The public numbers "ffdhe3072" of RFC 7919, which both sides need for a key without a certificate. They are the same everywhere and no secret
GROUP = """-----BEGIN DH PARAMETERS-----
MIIBiAKCAYEA//////////+t+FRYortKmq/cViAnPTzx2LnFg84tNpWp4TZBFGQz
+8yTnc4kmz75fS/jY2MMddj2gbICrsRhetPfHtXV/WVhJDP1H18GbtCFY2VVPe0a
87VXE15/V8k1mE8McODmi3fipona8+/och3xWKE2rec1MKzKT0g6eXq8CrGCsyT7
YdEIqUuyyOP7uWrat2DX9GgdT0Kj3jlN9K5W7edjcrsZCwenyO4KbXCeAvzhzffi
7MA0BM0oNC9hkXL+nOmFg/+OTxIy7vKBg8P+OxtMb61zO7X8vC7CIAXFjvGDfRaD
ssbzSibBsu/6iGtCOGEfz9zeNVs7ZRkDW7w09N75nAI4YbRvydbmyQd62R0mkff3
7lmMsPrBhtkcrv4TCYUTknC0EwyTvEN5RPT9RFLi103TZPLiHnH1S/9croKrnJ32
nuhtK8UiNjoNq8Uhl5sN6todv5pC1cRITgq80Gv6U93vPBsg7j/VnXwl5B0rZsYu
N///////////AgEC
-----END DH PARAMETERS-----
"""
STRANGERS = 12                                  # viewers at the same time that have not signed in yet
PATIENCE = 60                                   # seconds for signing in. The person may have to look at the certificate first


# ---------------------------------------------------------------- root's part

def _speak():
    """What this service says goes to the system's journal, because it has no window and no home folder with a log."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")


def serve():
    """Until one of the two programs ends. systemd starts everything anew then, which is simpler and safer than mending half of it."""
    if os.geteuid():
        raise GpuError("This is for the service, as root.")
    _speak()
    now, secret = reach.settings(), json.loads(read(reach.SECRET) or "{}")
    login = bool(now.get("vnc") and secret)     # without a login nothing is opened on the network
    if not login and not now.get("near"):
        raise GpuError("VNC to this computer is not set up.")
    memory = os.memfd_create("virtmenu-reach", 0)
    os.ftruncate(memory, ROOM)
    # Each door only when it is wanted, see reach.py. The numbers keep their places, with None for a door that stays shut
    far, near = _listen(now["port"]) if login else None, _near() if now.get("near") else None
    fds = [memory, far and far.fileno(), near and near.fileno()]
    # A new program and not a fork: it starts with an empty memory, so nothing of root's is left in it
    door = subprocess.Popen([*reach.START, "door"], stdin=subprocess.PIPE, pass_fds=[f for f in fds if f is not None], user=reach.ACCOUNT, group=reach.ACCOUNT, extra_groups=[],
                            env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}, cwd="/")
    door.stdin.write(json.dumps({"fds": fds, "secret": secret if login else None, "easy": now.get("easy"), "cert": read(reach.CERT), "key": read(reach.KEY), "keys": letters()}).encode())
    door.stdin.close()
    helper = subprocess.Popen([HELPER, "run", f"/proc/{os.getpid()}/fd/{memory}"], stdin=subprocess.DEVNULL)
    log.info("VNC for this computer: %s", " and ".join(filter(None, (login and f"port {now['port']}", near and "the computers joined with Connect"))))

    def stop(*_):
        raise SystemExit(0)
    signal.signal(signal.SIGTERM, stop)
    try:
        while door.poll() is None and helper.poll() is None:
            time.sleep(1)
        raise GpuError("The helper ended." if door.poll() is None else "The program for the viewers ended.")
    finally:
        for p in (door, helper):
            p.terminate()


def _listen(port):
    """For every network, IPv4 and IPv6. Where IPv6 is turned off, IPv4 alone."""
    try:
        if socket.has_dualstack_ipv6():
            return socket.create_server(("::", port), family=socket.AF_INET6, dualstack_ipv6=True, backlog=8)
    except OSError as e:
        log.info("VNC without IPv6: %s", e)
    return socket.create_server(("", port), backlog=8)


def _near():
    """The door for virtual-virtman itself. Only root and the group libvirt can open it, and both can do anything on this computer already, so it asks for no password."""
    s = socket.socket(socket.AF_UNIX)
    try:
        os.unlink(reach.DOOR)
    except FileNotFoundError:
        pass
    old = os.umask(0o177)                       # nobody gets in between making it and saying who may use it
    try:
        s.bind(reach.DOOR)
    finally:
        os.umask(old)
    try:
        # Without libvirt there is no such group. Then it is the one of the account through which other computers come, see ssh_there.make_account()
        groups = {g.gr_name: g.gr_gid for g in grp.getgrall()}
        os.chown(reach.DOOR, 0, groups["libvirt"] if "libvirt" in groups else groups["virtmenu"])
        os.chmod(reach.DOOR, 0o660)
    except KeyError:
        pass                                    # only root gets in
    s.listen(8)
    return s


class _Names(ctypes.Structure):
    """struct xkb_rule_names"""
    _fields_ = [(n, ctypes.c_char_p) for n in ("rules", "model", "layout", "variant", "options")]


def letters():
    """{the letter on a key, as X and VNC name it: Linux's number for the key} with this computer's keyboard layout, for viewers that send letters and no key numbers.
    There is no desktop to ask here, as at the sign-in screen, so the layout is the one that the whole computer has."""
    said = {k: v.strip("\"'") for k, v in re.findall(r"^\s*(XKB\w+)=(.*?)\s*$", read("/etc/default/keyboard"), re.M)}       # Ubuntu and Debian
    said |= {"XKB" + k.upper(): v for k, v in re.findall(r'^\s*Option\s+"Xkb(\w+)"\s+"([^"]*)"', read("/etc/X11/xorg.conf.d/00-keyboard.conf"), re.M)}      # the others
    try:
        x = ctypes.CDLL("libxkbcommon.so.0")
    except OSError as e:
        log.warning("VNC: no names for keys: %s", e)
        return {}
    for f in ("xkb_context_new", "xkb_keymap_new_from_names"):
        getattr(x, f).restype = ctypes.c_void_p
    x.xkb_keymap_new_from_names.argtypes = ctypes.c_void_p, ctypes.POINTER(_Names), ctypes.c_int
    x.xkb_keymap_num_levels_for_key.argtypes = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32
    x.xkb_keymap_key_get_syms_by_level.argtypes = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.POINTER(ctypes.c_uint32))
    context, found = x.xkb_context_new(0), {}
    for layout, variant in ((said.get("XKBLAYOUT", ""), said.get("XKBVARIANT", "")), ("us", "")):       # a layout that xkb does not know must not cost all keys
        names = _Names(None, None, layout.encode() or None, variant.encode() or None, None)
        keymap = x.xkb_keymap_new_from_names(context, ctypes.byref(names), 0)
        if keymap:
            break
    else:
        return {}
    syms = ctypes.POINTER(ctypes.c_uint32)()
    for code in range(9, 256):                  # X counts keys from 8 on, Linux from 0
        for level in range(x.xkb_keymap_num_levels_for_key(keymap, code, 0)):
            for i in range(x.xkb_keymap_key_get_syms_by_level(keymap, code, 0, level, ctypes.byref(syms))):
                found.setdefault(syms[i], []).append((level, code - 8))
    return {name: min(places)[1] for name, places in found.items() if name}         # the easiest way to type it


# ---------------------------------------------------------------- the part that talks to the viewers

def door():
    """Serve the viewers. It gets the open doors and the secret from serve(), because it may read neither of them itself."""
    _speak()
    # When root's part dies, this one must not go on holding the port
    ctypes.CDLL(None).prctl(1, signal.SIGTERM)
    got = json.loads(sys.stdin.buffer.read())
    memory, far, near = got["fds"]
    keys = {int(k): v for k, v in got["keys"].items()}
    where = f"/proc/self/fd/{memory}", ROOM, None
    doors = []
    if near is not None:
        doors.append((socket.socket(fileno=near), lambda s, _who: Viewer(Place(where, keys), s).run()))
    if far is not None:
        guard = Guard(got["secret"], _context(got["cert"], got["key"]), _easy_context() if got.get("easy") else None)
        doors.append((socket.socket(fileno=far), lambda s, who: Stranger(Place(where, keys), s, guard, who).run()))
    for d in doors[1:]:
        threading.Thread(target=_wait, args=d, daemon=True).start()
    _wait(*doors[0])


class Place:
    """What card_vnc.Server wants to know from a door."""

    def __init__(self, where, keys):
        self.where, self.keys = where, keys


def _wait(listener, serve_one):
    while True:
        s, who = listener.accept()
        if s.family != socket.AF_UNIX:
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)         # a laptop that was closed never says goodbye
        threading.Thread(target=serve_one, args=(s, who[0] if isinstance(who, tuple) else ""), daemon=True, name="reach").start()


def _context(cert, key):
    """TLS with this computer's certificate. Python only reads both from a file, so they stand in memory that has the shape of one."""
    c = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    c.minimum_version = ssl.TLSVersion.TLSv1_2
    fd = os.memfd_create("cert")
    try:
        with open(fd, "w", encoding="ascii", closefd=False) as f:
            f.write(f"{cert}\n{key}\n")       # gpu.read() took the last line break off each
        c.load_cert_chain(f"/proc/self/fd/{fd}")
    finally:
        os.close(fd)
    return c


def _easy_context():
    """TLS without a certificate, for viewers that can't be told to trust one of our own: Remmina, which Ubuntu has, asks for the files of an authority, and GNOME
    Connections gives up. It is encrypted all the same. What it lacks is a proof that the right computer answers, so somebody who can redirect the traffic of the
    network could stand in between. That is why the person can turn it off. TLS 1.3 has no such way, and OpenSSL allows it only on its lowest level of strictness; the
    list of ciphers here leaves nothing weak in."""
    c = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    c.minimum_version = c.maximum_version = ssl.TLSVersion.TLSv1_2
    c.set_ciphers("ADH-AES256-GCM-SHA384:ADH-AES128-GCM-SHA256:AECDH-AES256-SHA:AECDH-AES128-SHA:@SECLEVEL=0")
    fd = os.memfd_create("dh")
    try:
        with open(fd, "w", encoding="ascii", closefd=False) as f:
            f.write(GROUP)
        c.load_dh_params(f"/proc/self/fd/{fd}")
    finally:
        os.close(fd)
    return c


class Guard:
    """Checks logins. It makes guessing slow: each wrong password makes the next answer to that address take longer, and only a few may try at once."""

    def __init__(self, secret, tls, easy=None):
        """tls: for viewers that check the certificate. easy: for those that can't, or None when the person does not want them."""
        self.contexts = {TLS_PLAIN: easy, X509_PLAIN: tls} if easy else {X509_PLAIN: tls}       # the first one is what most viewers take
        self.name, self.salt, self.proof, self.old = secret["name"], bytes.fromhex(secret["salt"]), bytes.fromhex(secret["proof"]), secret.get("old") or ""
        self.wrong, self.lock, self.places = {}, threading.Lock(), threading.BoundedSemaphore(STRANGERS)
        self.slow = threading.Lock()            # one check at a time, because each takes 16 MB and a noticeable moment of a processor

    def wait_time(self, who):
        """Seconds that this address has to wait now."""
        n, at = self.wrong.get(who, (0, 0.0))
        return max(0.0, at + min(2 ** (n - 2), 60) - time.monotonic()) if n > 2 else 0.0

    def note(self, who, right):
        with self.lock:
            if right:
                self.wrong.pop(who, None)
                return
            if len(self.wrong) > 1000:          # somebody with many addresses must not fill the memory
                self.wrong.clear()
            self.wrong[who] = self.wrong.get(who, (0, 0.0))[0] + 1, time.monotonic()
        log.warning("VNC: wrong login from %s", who)

    def fits(self, name, password):
        """Name and password. Both are always checked, so the time says nothing about which one was wrong."""
        with self.slow:
            right = hmac.compare_digest(reach.proof(password, self.salt), self.proof)
        return hmac.compare_digest(name.encode(), self.name.encode()) and right

    def fits_old(self, asked, answer):
        """The old way of VNC: the viewer encrypted our random number with the password."""
        return bool(self.old) and hmac.compare_digest(old_answer(self.old, asked), answer)


def old_answer(password, asked):
    """The standard's DES, where the password is the key, with the bits of each letter in reverse."""
    try:
        from cryptography.hazmat.decrepit.ciphers.algorithms import TripleDES
    except ImportError:                         # before version 43
        from cryptography.hazmat.primitives.ciphers.algorithms import TripleDES
    from cryptography.hazmat.primitives.ciphers import Cipher, modes
    key = bytes(int(f"{b:08b}"[::-1], 2) for b in password.encode("latin-1")[:8].ljust(8, b"\0"))
    e = Cipher(TripleDES(key * 3), modes.ECB()).encryptor()         # three times the same key is plain DES
    return e.update(asked) + e.finalize()


class Sealed:
    """An encrypted connection that one thread may read while another writes. Python's own TLS socket would keep the writer waiting until the viewer moves its mouse,
    so TLS works on buffers here, and only that part has a lock."""

    def __init__(self, sock, context):
        self.sock, self.coming, self.going = sock, ssl.MemoryBIO(), ssl.MemoryBIO()
        self.tls = context.wrap_bio(self.coming, self.going, server_side=True)
        self.lock, self.out = threading.Lock(), threading.Lock()
        self._until(self.tls.do_handshake)

    def _push(self):
        """Send what TLS has ready. In the order in which it was made, so both steps are under one lock."""
        with self.out:
            with self.lock:
                data = self.going.read()
            if data:
                self.sock.sendall(data)

    def _until(self, step):
        """Do something that may need more from the other side first."""
        while True:
            try:
                with self.lock:
                    got = step()
                self._push()                    # an answer to the other side, such as a new key
                return got
            except ssl.SSLWantReadError:
                self._push()
                data = self.sock.recv(65536)
                with self.lock:
                    if data:
                        self.coming.write(data)
                    else:
                        self.coming.write_eof()

    def recv_into(self, view, size=0, _flags=0):
        try:
            return self._until(lambda: self.tls.read(size or len(view), view))
        except (ssl.SSLEOFError, ssl.SSLZeroReturnError):
            return 0

    def recv(self, size, _flags=0):
        data = bytearray(size)
        return bytes(data[:self.recv_into(memoryview(data), size)])

    def sendall(self, data):
        view = memoryview(data).cast("B")
        for at in range(0, len(view), 1 << 18):             # in parts, so that a whole screen does not stand in memory a second time
            with self.out:                      # nobody else may send between encrypting and sending, because TLS counts its parts
                with self.lock:
                    self.tls.write(view[at:at + (1 << 18)])
                    out = self.going.read()
                self.sock.sendall(out)

    def shutdown(self, how):
        self.sock.shutdown(how)

    def settimeout(self, seconds):
        self.sock.settimeout(seconds)

    def close(self):
        self.sock.close()


class Viewer(card_vnc.Server):
    """A viewer that comes through the door for Connect."""

    def __init__(self, place, sock):
        super().__init__(place, sock)
        self.packer = card_vnc.Packer()         # it sits at another computer, behind a network

    def _begin(self):
        """A computer that nobody has touched for some minutes shows a black screen, although its monitor is on. Whoever connects would take that for a fault. So the mouse
        moves by one point and back, which wakes the desktop, as a hand on the real mouse does. A locked screen stays locked."""
        found = super()._begin()
        for step in (1, -1):
            self.source.main.send(card_vnc.MOVE_BY, step)
        return found


class Stranger(Viewer):
    """A viewer that comes over the network. It has to sign in before it learns anything about this computer."""

    def __init__(self, place, sock, guard, who):
        super().__init__(place, sock)
        self.guard, self.who = guard, who

    def _greet(self):
        if not self.guard.places.acquire(blocking=False):
            raise ValueError("too many viewers are signing in at once")
        try:
            self.sock.settimeout(PATIENCE)
            return super()._greet()
        finally:
            self.guard.places.release()
            self.sock.settimeout(None)

    def _let_in(self, version):
        """Offer the encrypted way first. Whether there is a picture is only said to somebody who is in."""
        ways = [VENCRYPT] + ([OLD] if self.guard.old else [])
        if version == 3:                        # there, the server chooses, and the encrypted way does not exist yet
            if OLD not in ways:
                self._refuse(version, "This viewer is too old for an encrypted login. Use a newer one, such as TigerVNC, or turn on the old password in virtual-virtman.", False)
                return False
            self.sock.sendall(struct.pack(">I", OLD))
            way = OLD
        else:
            self.sock.sendall(bytes([len(ways), *ways]))
            way = self._read(1)[0]
        if way not in ways:
            raise ValueError("the viewer wants another way to sign in")
        right = self._encrypted() if way == VENCRYPT else self._old()
        self.guard.note(self.who, right)
        why = card_vnc.first_picture(self.source, 10) if right else "The name or the password is wrong."
        if right and why:                       # its words are about VMs, but here it is a real computer
            why = "The login was right, but " + ("this computer's screen shows nothing now. Its monitors may be off." if "shows nothing" in why else
                                                 f"the helper that reads the screen does not answer. The reason is in: journalctl -u {reach.SERVICE}")
        if why:
            self._refuse(version, why)
            return False
        self.sock.sendall(bytes(4))             # the viewer is in
        log.info("VNC: %s is in%s", self.who, "" if way == VENCRYPT else ", with the old password and without encryption")
        return True

    def _refuse(self, version, why, begun=True):
        """begun: a way to sign in was chosen already. Only from 3.8 on, a viewer can be told the reason then."""
        text = why.encode()
        reason = struct.pack(">I", len(text)) + text
        self.sock.sendall(struct.pack(">I", 1) + (reason if version == 8 else b"") if begun else bytes(4) + reason)
        log.info("VNC: %s: %s", self.who, why)

    def _hold(self):
        """Somebody who has guessed wrong several times waits before the next try is looked at."""
        left = self.guard.wait_time(self.who)
        if left:
            log.info("VNC: %s has to wait %d s", self.who, left)
            time.sleep(left)

    def _encrypted(self):
        self.sock.sendall(b"\0\2")              # VeNCrypt 0.2
        if bytes(self._read(2)) != b"\0\2":
            self.sock.sendall(b"\1")
            raise ValueError("the viewer knows another version of the encrypted login")
        kinds = self.guard.contexts
        self.sock.sendall(bytes([0, len(kinds)]) + struct.pack(f">{len(kinds)}I", *kinds))
        kind = struct.unpack(">I", self._read(4))[0]
        if kind not in kinds:
            self.sock.sendall(b"\0")
            raise ValueError("the viewer wants another encrypted login")
        self.sock.sendall(b"\1")
        self.sock = Sealed(self.sock, kinds[kind])
        n, m = struct.unpack(">2I", self._read(8))
        if n > 256 or m > 256:
            raise ValueError("the viewer sent a login of impossible length")
        name, password = (bytes(self._read(k)).decode("utf-8", "replace") for k in (n, m))
        self._hold()
        return self.guard.fits(name, password)

    def _old(self):
        asked = secrets.token_bytes(16)
        self.sock.sendall(asked)
        answer = bytes(self._read(16))
        self._hold()
        return self.guard.fits_old(asked, answer)
