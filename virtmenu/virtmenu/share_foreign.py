"""Computers and VMs without our helper: they run Deskflow, Barrier or Input Leap as the client, and we are its server.

Protocol 1.6, which every one of them speaks (Deskflow's ProtocolTypes.h describes it). A message is its length, 4 letters and
numbers, the highest byte first. Off until the person turns it on, because it opens a port on the network. Then:
- A computer that the person has not allowed gets nothing, not even an answer to its name. It waits on virtual-virtman's page.
- A computer outside is known again by its certificate, which comes with the encryption.
- One outside that does not encrypt can wait, too. The page says what that means, and the person allows it by itself. It is known by its
  address and name, so with another address it waits again. It has to be in a home network.
- Copies of a VM have the same name and the same certificate. While one of them is here, a second one is told apart by its network card, which every
  copy has for itself. It waits to be allowed like any other.
- A VM on a network that ends inside this computer may do without, because nobody else can listen there.
"""
import hashlib
import ipaddress
import json
import os
import re
import socket
import ssl
import struct
import subprocess
import time

from gi.repository import GLib

from . import share, share_options
from .debug import log

PATIENCE, FAR = 0.4, 1.0                        # an encrypted client speaks first, at once. One without encryption waits for us. Wi-Fi can be slow
FEW, WAITING = 1024, 8                          # bytes a stranger may send at a time, and how many strangers may wait
MOST = 4 << 20                                  # the protocol's own limit for a message
PIECE = 256 << 10


def certificate_path():
    return os.path.join(os.path.dirname(share.config_path()), "share.pem")


def certificate():
    """Our certificate, made on the first use. The other side shows its fingerprint once."""
    path = certificate_path()
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        new = path + ".new"
        if os.path.exists(new):
            os.unlink(new)
        os.close(os.open(new, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        done = subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-sha256", "-days", "36500", "-subj", "/CN=virtual-virtman",
                               "-keyout", new, "-out", new + ".crt"], capture_output=True, text=True, check=False)
        if done.returncode:
            raise OSError(f"no certificate: {done.stderr[-200:]}")
        with open(new, "a", encoding="ascii") as f, open(new + ".crt", encoding="ascii") as crt:
            f.write(crt.read())
        os.unlink(new + ".crt")
        os.replace(new, path)
    return path


def own_mark():
    """The fingerprint of our certificate."""
    with open(certificate_path(), encoding="ascii") as f:
        return fingerprint(ssl.PEM_cert_to_DER_cert(re.search(r"-----BEGIN CERT.*?-----END CERTIFICATE-----", f.read(), re.S)[0]))


def fingerprint(der):
    return hashlib.sha256(der).hexdigest().upper()


def in_pairs(text):
    return ":".join(text[i:i + 2] for i in range(0, len(text), 2))


def networks():
    """[(name, address, network, whether it ends inside this computer)] for IPv4."""
    try:
        cards = json.loads(subprocess.run(["ip", "-j", "-4", "addr"], capture_output=True, text=True, timeout=5, check=False).stdout or "[]")
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return []
    return [(c["ifname"], a["local"], ipaddress.ip_network(f"{a['local']}/{a['prefixlen']}", False), ends_here(c["ifname"]))
            for c in cards for a in c.get("addr_info", ()) if a.get("family") == "inet"]


def ends_here(card, base="/sys/class/net"):
    """A bridge that only has VMs on it. Anything else on it, such as a network card, a bond, a VLAN or a tunnel, leads outside."""
    if card == "lo":
        return True
    try:
        return all(port.startswith("vnet") and os.path.exists(f"{base}/{port}/tun_flags") for port in os.listdir(f"{base}/{card}/brif"))
    except OSError:                             # not a bridge
        return False


def card_of(peer, table="/proc/net/arp"):
    """The hardware address of the network card that this address belongs to, or "" when it is not in one of our own networks. This computer has
    just spoken with it, so the kernel knows it."""
    try:
        with open(table, encoding="ascii") as f:
            for line in f.read().splitlines()[1:]:
                part = line.split()
                if len(part) > 3 and part[0] == peer and part[3] != "00:00:00:00:00:00":
                    return part[3].lower()
    except (OSError, ValueError):
        pass
    return ""


def inside(peer, there):
    """Whether this address belongs to a VM here, or to this computer. there: networks()"""
    return any(ends and ipaddress.ip_address(peer) in net for _n, _a, net, ends in there)


def near(peer, there):
    """Whether this address is in a home network or in one that this computer is in itself."""
    address = ipaddress.ip_address(peer)
    return address.is_private or any(address in net for _n, _a, net, _ends in there)


def message(code, form="", *values, data=b""):
    body = code + struct.pack(">" + form, *values) + data
    return struct.pack(">I", len(body)) + body


def text_of(clipboard):
    """The plain text in a clipboard as the protocol packs it, or ""."""
    try:
        count, at = struct.unpack_from(">I", clipboard)[0], 4
        for _ in range(min(count, 16)):
            kind, size = struct.unpack_from(">II", clipboard, at)
            if kind == 0:
                return clipboard[at + 8:at + 8 + size].decode("utf-8", "replace")
            at += 8 + size
    except struct.error:
        pass
    return ""


def small(n):
    return min(max(int(n), -32768), 32767)


class Foreign(share.Line):
    """One computer with Deskflow or Barrier. The agent treats it like the helper in a VM (share_agent.Guest)."""

    def __init__(self, others, sock, address, trusted_way, home=True):
        """others: the list that this one belongs to. address: where it calls from. trusted_way: it comes over a network inside this computer,
        where nobody can listen in, so it may do without encryption. home: it is at least in a home network (near)."""
        self.others, self.address, self.trusted_way, self.home = others, address, trusted_way, home
        self.name = self.key = self.first = self.tls = self.size = self.mark = None
        self.mac = card_of(address)
        self.corner, self.greeted, self.asked, self.turn, self.clip, self.born = (0, 0), False, False, 0, None, time.monotonic()
        self.pressed, self.clicked = {}, set()
        super().__init__(sock)
        self.start = GLib.timeout_add(int((PATIENCE if trusted_way else FAR) * 1000), self._greet)

    rest = (0, 0)
    told, beaten = None, 0.0                    # the options that it has, and when it got the last sign of life

    @property
    def most(self):
        """How much copied text the person allows, in bytes."""
        return share_options.for_all(self.others.agent.config)["most"] << 20

    def pause(self):
        """Seconds between two signs of life, when the person chose them, else 0 for every time."""
        return share_options.for_all(self.others.agent.config)["beat"] / 1000

    def alive(self):
        """A computer that is asked less often may also be silent for longer. Deskflow waits for three signs as well."""
        return self.size is not None and time.monotonic() - self.heard < max(share.SILENT, 3 * self.pause())

    def tell_options(self):
        """Hand on the settings that the other side has to obey, when they are not what it knows already."""
        new = share_options.wire(self.others.agent.config, self.uuid)
        if self.size is not None and new != self.told:
            self.told = new
            self.write(message(b"CROP") + message(b"DSOP", data=new))

    def label(self):
        """What the log calls it: as in the grid, once it is there. The names that computers give themselves are often the same."""
        return self.others.agent.config["vms"].get(self.uuid, {}).get("name") or self.name or self.address

    # -- getting to know each other

    def _greet(self):
        """Nothing came: this one does not encrypt, and waits for the server's hello."""
        self.start = 0
        if self.sock and not self.tls:
            if self.trusted_way or self.home:
                self._hello()
            else:
                self.others.sent_away(self.address, "It does not encrypt, and it is not in your home network. Turn on TLS (SSL) in its Deskflow or Barrier.")
                self.close("it does not encrypt")
        return False

    def _hello(self):
        self.greeted = True
        name = share_options.for_all(self.others.agent.config)["greeting"]      # Deskflow takes both
        self.write(message(name.encode(), "hh", 1, 6))

    def plain_outside(self):
        """Whether what goes there can be read on the way."""
        return not self.tls and not self.trusted_way

    def _encrypt(self):
        from OpenSSL import SSL
        self.tls = SSL.Connection(self.others.context())
        self.tls.set_accept_state()

    def _stop_waiting(self):
        if self.start:
            GLib.source_remove(self.start)
            self.start = 0

    # -- the wire

    def write(self, data):
        """Send, encrypted when that was agreed on."""
        if self.tls and self.sock:
            try:
                self.tls.sendall(data)
                self._flush()
            except self.others.ssl().Error as e:
                self.close(f"encryption: {e}")
        else:
            self.send(data)

    def _flush(self):
        """What the encryption has made goes on its way."""
        try:
            while True:
                self.send(self.tls.bio_read(1 << 16))
        except self.others.ssl().WantReadError:
            pass

    def _take(self):
        """self.read has something new."""
        if not self.tls and not self.greeted:
            if self.read[0] != 0x16:
                raise ValueError("this is neither Deskflow nor Barrier")
            self._stop_waiting()
            self._encrypt()
        if not self.tls:
            self._messages()
            return
        lib = self.others.ssl()
        self.tls.bio_write(bytes(self.read))
        self.read.clear()
        try:
            if not self.greeted:
                self.tls.do_handshake()
                self._hello()
            while self.sock:
                self.plain += self.tls.recv(1 << 16)
                self._messages()
        except lib.WantReadError:
            pass
        except lib.ZeroReturnError as e:
            raise ValueError("it said goodbye") from e
        except lib.Error as e:
            if not self.greeted:
                self.others.sent_away(self.address, "The encryption did not work. If it has a certificate that it doesn't trust, remove the old "
                                                    "fingerprint there. Barrier has to be 2.4 or newer.")
            raise ValueError(f"encryption: {e}") from e
        if self.sock:
            self._flush()

    def _messages(self):
        """Take all complete messages out of what has arrived. Before the person has let this computer in, only small ones are accepted, so that a
        stranger cannot fill our memory."""
        box = self.plain if self.tls else self.read
        while self.sock and len(box) >= 4:
            size = struct.unpack_from(">I", box)[0]
            if size > (MOST if self.asked else FEW):
                raise ValueError(f"a message of {size} bytes")
            if len(box) < 4 + size:
                return
            body = bytes(box[4:4 + size])
            del box[:4 + size]
            self.heard = time.monotonic()
            try:
                self._said(body)
            except struct.error as e:
                raise ValueError("a broken message") from e

    def _said(self, body):
        """One message. The first must be the greeting. It gives the name, and the certificate gives the fingerprint by which we know the computer
        again. Everything else counts only after the person let it in. Anything impossible raises ValueError, which ends the connection."""
        if self.name is None:
            if body[:7] not in (b"Barrier", b"Synergy"):
                raise ValueError("this is neither Deskflow nor Barrier")
            major, minor, size = struct.unpack_from(">hhI", body, 7)
            if (major, minor) < (1, 6):
                self.write(message(b"EICV", "hh", 1, 6))
                raise ValueError(f"it only speaks version {major}.{minor}")
            name = re.sub(r"[^\w .()-]", "?", body[15:15 + size].decode("utf-8", "replace"))[:64].strip() or self.address
            # Without an argument, because pyOpenSSL knows as_cryptography only from 24.3 on. An older one, as in Ubuntu 24.04, would turn every such
            # computer away. False is its default, so newer ones do the same as before.
            proof = self.tls.get_peer_certificate() if self.tls else None
            if proof is not None:
                from OpenSSL import crypto
                mark = fingerprint(crypto.dump_certificate(crypto.FILETYPE_ASN1, proof))
            elif not self.tls:
                mark = ""
            else:
                self.others.sent_away(self.address, f"{name} has no certificate to be known by. Update its Barrier to 2.4 or newer, or use Deskflow.")
                raise ValueError("it has no certificate")
            self.mark, self.first = mark, f"{share.PLAIN if self.plain_outside() else 'other:'}{mark or self.address}:{name}"
            self.name = name
            self.others.met(self)
            return
        code = body[:4]
        if code == b"DINF" and self.asked:
            x, y, w, h = struct.unpack_from(">hhhh", body, 4)
            if w <= 0 or h <= 0:
                raise ValueError("impossible size")
            first, self.corner, self.size = self.size is None, (x, y), (w, h)
            self.write(message(b"CIAK"))
            self.tell_options()
            if first:
                log.info("Sharing the mouse: %s has %d x %d", self.label(), w, h)
            self.others.agent.changed()
        elif code == b"DCLP" and self.asked:
            self._clipboard(body)
        elif code in (b"EBAD", b"CBYE"):
            raise ValueError("it hung up")
        # CNOP, CALV, CCLP: signs of life

    def _clipboard(self, body):
        """Comes in pieces: 1 how much, 2 some of it, 3 that was all. Board 0 is what was copied, 1 what is selected."""
        board, _turn, step, size = struct.unpack_from(">BIBI", body, 4)
        data = body[14:14 + size]
        if board:
            return
        if step == 1:
            self.clip = bytearray()
        elif step == 2 and self.clip is not None:
            self.clip += data
            if len(self.clip) > 2 * self.most:        # pictures and the like
                self.clip = None
        elif step == 3 and self.clip is not None:
            text, self.clip = text_of(bytes(self.clip)).replace("\0", ""), None
            if len(text.encode()) <= self.most:
                self.others.agent.text_from(self, text)

    def allow(self, uuid):
        """The person agreed. Now it is asked for its screen."""
        self.uuid, self.asked = uuid, True
        self.write(message(b"QINF"))

    def gone(self, why):
        self._stop_waiting()
        log.info("Sharing the mouse: %s is gone: %s", self.label(), why)
        self.others.lost(self)

    # -- what the agent wants of it

    def beat(self):
        now = time.monotonic()
        if self.name is not None and now - self.beaten > self.pause() - 0.1:     # we are called twice a second, never quite on time
            self.beaten = now
            self.write(message(b"CALV"))

    def enter(self, pointer, mask=0):
        self.turn, self.rest = self.turn + 1, [0, 0]
        self.write(message(b"CINN", "hhIH", *self._at(pointer), self.turn, mask))

    def _at(self, pointer):
        return small(pointer.x + self.corner[0]), small(pointer.y + self.corner[1])

    def leave(self, _texts):
        """Nothing stays pressed over there. Barrier does not see to that by itself."""
        for code, what in list(self.pressed.items()):
            self.press(code, False, what, 0)
        for button in list(self.clicked):
            self.click(button, False)
        self.write(message(b"COUT"))

    def move(self, pointer):
        self.write(message(b"DMMV", "hh", *self._at(pointer)))

    def by(self, x, y):
        self.write(message(b"DMRM", "hh", small(x), small(y)))

    def click(self, button, down):
        (self.clicked.add if down else self.clicked.discard)(button)
        self.write(message(b"DMDN" if down else b"DMUP", "B", button))

    def scroll(self, right, down):
        """Whole steps only, and one direction at a time. Some versions make a whole step of the smallest movement."""
        self.rest = [self.rest[0] + right, self.rest[1] - down]
        x, y = (int(n / 120) * 120 for n in self.rest)
        self.rest = [self.rest[0] - x, self.rest[1] - y]
        if x:
            self.write(message(b"DMWM", "hh", small(x), 0))
        if y:
            self.write(message(b"DMWM", "hh", 0, small(y)))

    def press(self, code, down, what, mask, again=False):
        """Press or let go of a key there. what: the key as X11 names it. mask: the modifier keys that are down. again: it is held and repeats. The
        pressed keys are remembered, so that none stays down when the mouse leaves."""
        if again:
            self.write(message(b"DKRP", "HHHH", what, mask, 1, code + 8))
        else:
            if down:
                self.pressed[code] = what
            else:
                self.pressed.pop(code, None)
            self.write(message(b"DKDN" if down else b"DKUP", "HHH", what, mask, code + 8))

    def text(self, data):
        box = struct.pack(">III", 1, 0, len(data)) + data
        steps = [(1, str(len(box)).encode()), *((2, box[i:i + PIECE]) for i in range(0, len(box), PIECE)), (3, b"")]
        self.write(message(b"CCLP", "BI", 0, self.turn) +
                   b"".join(message(b"DCLP", "BIBI", 0, self.turn, step, len(part), data=part) for step, part in steps))


class Others:
    """The door for Deskflow and Barrier."""

    def __init__(self, agent):
        self.agent, self.door, self.source, self.trouble = agent, None, 0, ""
        self.guests, self.away, self._context, self.next_try, self.port = [], {}, None, 0.0, None

    @staticmethod
    def ssl():
        from OpenSSL import SSL
        return SSL

    def context(self):
        """The settings for encryption, made once. Everything older than TLS 1.2 is refused."""
        if self._context is None:
            lib = self.ssl()
            c = lib.Context(lib.TLS_SERVER_METHOD)
            c.set_min_proto_version(lib.TLS1_2_VERSION)
            c.use_privatekey_file(certificate_path())
            c.use_certificate_file(certificate_path())
            # Ask for a certificate and take any: the person says whose it is, and we know it again by its fingerprint.
            c.set_verify(lib.VERIFY_PEER, lambda *_: True)
            c.set_session_cache_mode(lib.SESS_CACHE_OFF)
            self._context = c
        return self._context

    def tick(self, on):
        """Called again and again: open or close the port as the person chose, and end connections that never said who they are or fell silent. A
        lost Wi-Fi connection does not end by itself for a long time."""
        if not on:
            self.close()
            return
        now = time.monotonic()
        if self.port != self.agent.config["port"]:
            self.close()
            self.port = self.agent.config["port"]
        if not self.door and now >= self.next_try:
            self.next_try = now + 5
            self._open()
        for guest in list(self.guests):
            if guest.name is None and now - guest.born > 10 or guest.name is not None and now - guest.heard > max(9, 3 * guest.pause()):
                guest.close("it says nothing")
            else:
                guest.beat()
        self.look()

    def _open(self):
        """Open the port for other computers. When that fails, the page shows why, in words that say what to do, and tick() tries again later."""
        try:
            certificate()
            self.context()
            self.door = socket.create_server(("0.0.0.0", self.port), backlog=8)
        except ImportError:
            self.trouble = "The package python3-openssl is missing."
        except OSError as e:
            self.trouble = "Another program uses the port already. Quit Deskflow, Barrier or Input Leap on this computer." if e.errno == 98 else str(e)
        except Exception as e:                  # a damaged certificate
            self.trouble = f"The certificate {certificate_path()} cannot be used: {e}"
        else:
            self.trouble = ""
            self.door.setblocking(False)
            self.source = GLib.io_add_watch(self.door.fileno(), GLib.PRIORITY_DEFAULT, GLib.IOCondition.IN, self._called)
            log.info("Sharing the mouse: open for Deskflow and Barrier")

    def _called(self, _fd, _condition):
        """Someone connects. Only a few may wait to be let in at the same time."""
        try:
            sock, peer = self.door.accept()
        except OSError:
            return True
        if sum(g.uuid is None for g in self.guests) >= WAITING:
            sock.close()
            return True
        there = networks()
        self.guests.append(Foreign(self, sock, peer[0], inside(peer[0], there), near(peer[0], there)))
        return True

    def met(self, guest):
        """It said its name. The same computer may still be here with an old connection, which is then dead."""
        guest.key = self.key_for(guest)
        for other in [g for g in self.guests if g is not guest and g.key == guest.key]:
            other.close("it called again")
        self.away.pop(guest.address, None)
        log.info("Sharing the mouse: %s at %s would like to join", guest.name, guest.address)
        self.look()
        self.agent.changed()

    def key_for(self, guest):
        """What this computer is known by: its certificate and name, as long as nobody else here has the same. When another one has, it is a copy, and
        its network card goes into the id as well. Without that, the two would push each other out again and again, and share one square. The
        first one keeps the short id, so nothing changes for whoever has no copies."""
        guest.first = self.alias(guest)
        who = guest.mac or guest.address
        copy = f"{guest.first}@{who}"
        taken = any(g is not guest and g.key == guest.first and (g.mac or g.address) != who for g in self.guests)
        return copy if taken or copy in self.agent.config["vms"] else guest.first

    def alias(self, guest):
        """The id of a screen that the person gave this name as a second one. It has to be the same computer by its certificate, or by its address when it
        has none. A name alone would let in anybody who calls himself like that."""
        config, (mark, _, name) = self.agent.config, guest.first.rpartition(":")
        if guest.first in config["vms"]:
            return guest.first
        return next((u for u in config["vms"] if u.startswith(mark + ":") and "@" not in u and name in share_options.of(config, u)["aliases"]), guest.first)

    def look(self):
        """Let in those that the person has allowed by now. A copy may meanwhile be the only one that is here, and then it is simply that computer:
        for example a laptop that went from Wi-Fi to a cable, while its old connection had not ended yet."""
        for guest in list(self.guests):
            if guest.uuid is None and guest.key:
                guest.key = self.key_for(guest)
            if guest.uuid is None and guest.key and guest.key in self.agent.config["vms"] and guest.key not in self.agent.guests:
                self.agent.guests[guest.key] = guest
                guest.allow(guest.key)

    def sent_away(self, address, why):
        self.away[address] = why
        while len(self.away) > 4:
            del self.away[next(iter(self.away))]

    def lost(self, guest):
        if guest in self.guests:
            self.guests.remove(guest)
        self.agent.lost(guest)

    def status(self):
        return {"open": bool(self.door), "trouble": self.trouble, "away": dict(self.away),
                "waiting": [{"key": g.key, "name": g.name, "address": g.address, "mac": g.mac, "mark": g.mark, "plain": g.plain_outside()}
                            for g in self.guests if g.uuid is None and g.key],
                "here": {g.uuid: {"address": g.address, "mac": g.mac} for g in self.guests if g.uuid}}

    def close(self):
        """Say goodbye to all and close the port."""
        for guest in list(self.guests):
            guest.close("virtual-virtman stops sharing")
        if self.door:
            GLib.source_remove(self.source)
            self.door.close()
            self.door = None
        self.trouble, self.away, self.next_try = "", {}, 0.0
