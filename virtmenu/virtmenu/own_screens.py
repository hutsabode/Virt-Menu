"""The ways to the screens of real computers. No GTK here. own_screen_pages.py is the person's side of it.

A connected computer shares its screen in a socket file, which only root and the group libvirt there may open. It is reached through SSH as the account that manages the VMs, so it
is encrypted, needs no password, and nobody else on the network can see it. The picture comes over VNC, or over RDP for a long or narrow line. See to_connected().

A computer that is reached only over VNC may use the login that virtual-virtman's complete installer sets up: encrypted, with a name and a password (VeNCrypt, X509Plain). GTK's VNC
display refuses the certificate of such a computer, because no authority has signed it. So with_login() does the login here, and the display gets the plain connection behind it.
All other kinds of VNC are left to the display.

Each door gives the display one end of a pair of connected sockets at once. What takes time happens in the background, and a failure ends the connection and is told by why()."""
import hashlib
import json
import re
import select
import shlex
import socket
import ssl
import struct
import subprocess
import threading

from . import connect, rdp_there, reach_kit
from .debug import log

SOCKET = "/run/virtmenu-reach/vnc"
FULL = 1 << 20                                  # bytes that may wait for one side
PATIENCE = 10                                   # seconds for each answer during the login
LOOK_TIME = 25                                  # seconds for finding out why there is no screen
VENCRYPT, X509_PLAIN = 19, 262                  # numbers of the VNC protocol
# What runs on the other computer. It joins what SSH carries with the socket file, and ends when either side does. It listens to the greeting: a server without a picture
# refuses with a reason there, and the display would only say that the session ended.
RELAY = f"""
import os, socket, struct, sys, threading
s = socket.socket(socket.AF_UNIX)
s.connect({SOCKET!r})
def get(some, n):
    out = b""
    while len(out) < n:
        d = some(n - len(out))
        if not d:
            os._exit(0)
        out += d
    return out
def put(d):
    while d:
        d = d[os.write(1, d):]
put(get(s.recv, 12))
s.sendall(get(lambda n: os.read(0, n), 12))
ways = get(s.recv, 1)
if ways == b"\\0":
    why = get(s.recv, min(struct.unpack(">I", get(s.recv, 4))[0], 2000))
    sys.exit("NO-PICTURE " + why.decode("utf-8", "replace"))
put(ways)
def there():
    while True:
        d = os.read(0, 65536)
        if not d:
            os._exit(0)
        s.sendall(d)
threading.Thread(target=there, daemon=True).start()
while True:
    d = s.recv(65536)
    if not d:
        os._exit(0)
    put(d)
"""

# The same with the pictures beside SSH, for computers that are too slow to encrypt them. SSH still does everything else: it is the login, it carries what the person types, and it
# brings a word that is new each time to whoever may fetch the pictures. The port is open only until they are fetched, and the system chooses its number. So nothing is
# left over there, and nobody has to be an administrator. When a firewall is in the way, the pictures come through SSH as usual.
PLAIN_WAIT = 2                                  # seconds for the direct way to come about
PLAIN = RELAY.replace("put(get(s.recv, 12))", f"""
import hmac, secrets, time
here, word = os.environ["SSH_CONNECTION"].split()[2], secrets.token_hex(16).encode()
door = socket.create_server((here, 0), family=socket.AF_INET6 if ":" in here else socket.AF_INET)
put(f"{{here}} {{door.getsockname()[1]}} ".encode() + word + b"\\n")
way, end = None, time.monotonic() + {PLAIN_WAIT + 1}
while way is None and time.monotonic() < end:
    door.settimeout(max(0.1, end - time.monotonic()))
    try:
        c, _who = door.accept()
        c.settimeout(2)
        if hmac.compare_digest(get2(c, len(word)), word):
            way = c
            way.settimeout(None)
        else:
            c.close()
    except OSError:
        pass
door.close()
put(b"+" if way else b"-")
if way:
    way.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    put = way.sendall
put(get(s.recv, 12))""", 1).replace("def put(d):", """def get2(c, n):
    out = b""
    while len(out) < n:
        d = c.recv(n - len(out))
        if not d:
            break
        out += d
    return out
def put(d):""", 1)

# Turning it on with the rights of the account that manages the VMs. It may do only that much, see ssh_there.write_rules(). The package of virtual-virtman can do it since 1.85, and where
# that is not installed, our part for the screen can. Then it waits until the service has made its socket.
TOOL = ('PATH="$PATH:/usr/sbin:/sbin"; if virtmenu-gpu reach show 2>/dev/null | grep -q near; then tool="$(command -v virtmenu-gpu) reach"; '
        f'elif [ -x {reach_kit.PROGRAM} ]; then tool={reach_kit.PROGRAM}; else echo NO-TOOL >&2; exit 1; fi; ')
WAIT = f"n=0; while [ $n -lt 20 ] && ! [ -S {SOCKET} ]; do n=$((n+1)); sleep 0.5; done"
ASK_ON = TOOL + f'if [ "$(id -u)" = 0 ]; then $tool near; else sudo -n $tool near-ask; fi || exit 1; {WAIT}'
WHY = TOOL + 'if [ "$(id -u)" = 0 ]; then $tool why; else sudo -n $tool why; fi'


class Fault(Exception):
    """Why a screen can't be shown, for the person. repair: what the window offers to do about it: "ask" turns the screen on there with the rights of the account that
    manages the VMs, "admin" needs an administrator's login for that, "" is nothing."""

    def __init__(self, text, repair=""):
        super().__init__(text)
        self.repair = repair


class Refused(Fault):
    """The name or the password was not accepted, so trying again with the same ones is of no use."""


class Changed(Fault):
    """The computer proves itself with another certificate than before."""


class Door:
    """One connection. take() gives the display its end. why() waits for the reason when it has ended."""

    def __init__(self):
        self.ours, self.other = socket.socketpair()
        self.reason, self.over = "", threading.Event()
        self.refused = False                    # whether it ended because of a wrong login
        self.repair = ""                        # see Fault

    def take(self):
        return self.ours.detach()

    def begin(self, work):
        def run():
            try:
                self.reason = work() or ""
            except Fault as e:
                self.reason, self.refused, self.repair = str(e), isinstance(e, Refused), e.repair
            except (OSError, ssl.SSLError, struct.error) as e:
                self.reason = f"The connection broke off: {e}"
            finally:
                self.over.set()                 # before the display hears of the end, or it would ask too early
                self.other.close()
        threading.Thread(target=run, daemon=True).start()
        return self

    def why(self):
        """The reason of the end, or "" when it was an ordinary one. Not for the thread of the window."""
        self.over.wait(LOOK_TIME + 5)           # finding out the reason takes a login of its own
        return self.reason


# ---------------------------------------------------------------- a connected computer

def pour(take, near):
    """Pass on everything to the display's side until one of the two ends."""
    try:
        while some := take(1 << 18):
            rest = memoryview(some)
            while rest:
                select.select([], [near], [])   # SSH has the same socket and turns waiting off on it, so sendall() would give up when the display is slow
                try:
                    rest = rest[near.send(rest):]
                except BlockingIOError:
                    pass
    except (OSError, ValueError):               # the display has closed its end, which is how every session ends. A closed one has no number for select()
        pass


def fetch(out, near, told=None):
    """The pictures that come beside SSH, see PLAIN. out: what the program there says through SSH. near: the display's side. told(): called when the direct way does not come
    about and the pictures take the way through SSH."""
    line = out.readline().split()
    if len(line) != 3:                          # it ended before that, and its last words say why
        return
    way = None
    try:
        way = socket.create_connection((line[0].decode(), int(line[1])), PLAIN_WAIT)
        way.sendall(line[2])
        way.settimeout(None)
    except OSError as e:
        log.info("The direct way to a computer's pictures: %s", e)
    said = out.read(1)
    if said == b"+" and way:
        with way:
            pour(way.recv, near)
        return
    if way:
        way.close()
    if said == b"-" and told:                   # before the pictures, because this goes on until the screen is closed
        told()
    pour(out.read1, near)


def to_connected(uri, plain=False, told=None, rdp=False):
    """The screen of the computer that this connection leads to. plain: send the pictures without encryption. told(): called when that was wanted and is not possible, from another thread.
    rdp: the display speaks RDP and not VNC, see rdp_there.py. The program for it is sent there when it is missing."""
    door, t = Door(), connect.target_of(uri)
    cmd, more = connect.login(t.address, t.manager, None, t.port)
    plain = plain and not rdp                   # RDP packs the pictures so small that encrypting them costs nothing worth saving

    def work():
        if rdp:
            try:
                rdp_there.send(t)
            except connect.Trouble as e:
                raise Fault(str(e)) from e
        over_there = rdp_there.command() if rdp else f"python3 -c {shlex.quote(PLAIN if plain else RELAY)}"
        p = subprocess.Popen([*cmd[:1], "-T", *cmd[1:], over_there], stdin=door.other, stdout=subprocess.PIPE if plain else door.other, stderr=subprocess.PIPE,
                             env=dict(connect.os.environ, LC_ALL="C", **more))
        carrier = None
        if plain:
            def carry_plain():
                fetch(p.stdout, door.other, told)
                try:                            # the pictures have ended, so the display has to hear that, too
                    door.other.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            carrier = threading.Thread(target=carry_plain, daemon=True)
            carrier.start()
        said = p.stderr.read().decode("utf-8", "replace")       # until it ends. When the display closes its end, that ends the relay, and SSH with it
        code = p.wait()
        if carrier:                             # SSH can end while the last pictures are still on their way beside it
            carrier.join(5)
        if not code:
            return ""
        log.info("The screen of a computer: code %s: %s", code, said.strip()[-400:])
        if rdp_there.MISSING in said:
            rdp_there.forget(t)
            raise Fault("virtual-virtman's program for RDP is gone from that computer. Connect again sends it anew.")
        if "NO-PICTURE" in said:
            raise no_picture(t)
        if "FileNotFoundError" in said or "ConnectionRefusedError" in said:
            raise not_shared(t)
        if "PermissionError" in said:
            raise Fault(f"The account {t.manager} there may not see its screen. It has to be in the group libvirt.")
        raise Fault(str(connect.in_words(said, t.address, t.manager, code, True)))
    return door.begin(work)


def at(t, command, timeout=LOOK_TIME):
    """Run a line for the shell on that computer, whatever shell the account has. Raises connect.Trouble."""
    return connect.ssh_run(t.address, t.manager, f"sh -c {shlex.quote(command)}", "", None, t.port, timeout)


def not_shared(t):
    """There is no socket. Returns the Fault that says why, and how to mend it."""
    risk = "Whoever manages its VMs from another computer can then also see and use its desktop. No port is opened."
    try:
        got = at(t, TOOL + "$tool show")
    except connect.Trouble as e:
        return Fault(str(e))
    if "NO-TOOL" in got.stderr:                 # our part is not there yet. root needs no login for that, because its key is enough
        return Fault(f"Its own screen is not shared yet. virtual-virtman can add that from here. virtual-virtman need not be installed there. {risk}", "ask" if t.manager == "root" else "admin")
    try:
        near = json.loads(got.stdout[got.stdout.index("{"):])["near"]
    except (ValueError, KeyError, TypeError):
        return Fault(f"Its screen is not shared, and that computer does not say why: {(got.stderr.strip().splitlines() or ['no words'])[-1][-300:]}", "admin")
    if near:                                    # it is on, so the service has stopped or is only starting. Turning it on again starts it
        return Fault("Its screen is shared, but the service for it does not run there now. Turn it on there starts it again." + journal(t), "ask")
    if near is None:
        return Fault(f"Its own screen is not shared yet. virtual-virtman can turn that on from here. {risk}", "ask")
    return Fault(f"Somebody turned the sharing of its screen off on that computer. An administrator of it can turn it on again from here. {risk}", "admin")


def no_picture(t):
    """The service answers, but has no picture to show."""
    return Fault("That computer was reached, but it has no picture to show. Its monitor may be asleep or off, or the graphics driver does not give the picture away. "
                 "Move the mouse there once, and press Connect again." + journal(t))


def journal(t):
    """The last words of the service there, to stand below a reason, or "" when it says nothing."""
    try:
        got = at(t, WHY)
    except connect.Trouble:
        return ""
    lines = [x.strip() for x in got.stdout.splitlines() if x.strip()] if not got.returncode else []
    return "\n\nThe service there says:\n" + "\n".join(lines[-6:])[-900:] if lines else ""


def turn_on(uri, account="", password=""):
    """Share the screen of that computer. Without an account it is done as the one that manages its VMs. With one, that is an administrator there, and what is missing for it is
    put there, too. Raises Fault, with repair "admin" when an administrator is needed."""
    t = connect.target_of(uri)
    try:
        if account or t.manager == "root":
            connect.add_pieces(t, ["screen"], account or None, password)
            return
        got = at(t, ASK_ON, 60)
    except connect.Trouble as e:
        raise Fault(str(e), "admin" if account else "ask") from e
    if not got.returncode:
        return
    said = got.stderr.strip()
    log.info("Turning on the screen of a computer: code %s: %s", got.returncode, said[-400:])
    if got.returncode == 255:                   # SSH's own number: it did not get in
        raise Fault(str(connect.in_words(said, t.address, t.manager, 255, True)), "ask")
    if "TURNED-OFF" in said:
        raise Fault("Somebody turned the sharing of its screen off on that computer, so this needs an administrator of it.", "admin")
    if "virtmenu:" not in said:                 # our program did not get to speak, so it is missing, or sudo has refused
        raise Fault("The account that manages its VMs may not turn this on, so it needs an administrator of that computer.", "admin")
    raise Fault(f"It could not be turned on. That computer says: {said.splitlines()[-1].removeprefix('virtmenu:').strip()}" + journal(t), "ask")


# ---------------------------------------------------------------- a computer with VNC only

def get(s, n):
    """Exactly so many bytes."""
    out = b""
    while len(out) < n:
        some = s.recv(n - len(out))
        if not some:
            raise Fault("The VNC server hung up during the login.")
        out += some
    return out


def told(s):
    """The reason that a server gives in its own words."""
    return get(s, min(struct.unpack(">I", get(s, 4))[0], 2000)).decode("utf-8", "replace")


def greet(host, port):
    """Connect and exchange the versions. Returns (the connection, [the kinds of login it offers])."""
    try:
        s = socket.create_connection((host, port), PATIENCE)
    except socket.gaierror as e:
        raise Fault(f"Nobody on the network knows the name {host}. Check the spelling, or use its address.") from e
    except ConnectionRefusedError as e:
        raise Fault(f"{host} is on, but nothing answers at port {port}. Its VNC server may be off, or use another port.") from e
    except OSError as e:
        raise Fault(f"{host} does not answer at port {port}. It may be off or asleep, or a firewall is in the way.") from e
    try:
        s.settimeout(PATIENCE)
        hello = get(s, 12)
        if hello[:4] != b"RFB ":
            raise Fault(f"What answers at port {port} of {host} is no VNC server.")
        if hello < b"RFB 003.007":              # an old one, which chooses the login itself. The display knows those
            s.sendall(hello)
            if get(s, 4) == b"\0\0\0\0":         # TigerVNC also speaks like one when it refuses for a while after several failed logins
                raise Fault(f"The VNC server refuses: {told(s)}. After several failed logins, many servers do that for some time.")
            return s, []
        s.sendall(b"RFB 003.008\n" if hello >= b"RFB 003.008" else hello)
        n = get(s, 1)[0]
        if not n:
            raise Fault(f"The VNC server refuses: {told(s)}")
        return s, list(get(s, n))
    except TimeoutError as e:
        s.close()
        raise Fault(f"{host} answers at port {port}, but not like a VNC server.") from e
    except BaseException:
        s.close()
        raise


def subtypes(s):
    """Choose VeNCrypt, and hear which kinds of it there are."""
    s.sendall(bytes([VENCRYPT]))
    version = get(s, 2)
    s.sendall(b"\0\2")
    if version < b"\0\2" or get(s, 1) != b"\0":
        return []
    return list(struct.unpack(f">{(n := get(s, 1)[0])}I", get(s, 4 * n)))


def has_login(host, port):
    """Whether the server there wants a name and a password over an encrypted connection, so that with_login() is the way in. Raises Fault when it can't be reached."""
    s, kinds = greet(host, port)
    try:
        return VENCRYPT in kinds and X509_PLAIN in subtypes(s)
    except TimeoutError:
        return False
    finally:
        s.close()


def proof_of(tls):
    """What a computer is known by: a short form of its certificate."""
    return hashlib.sha256(tls.getpeercert(True)).hexdigest()


def log_in(host, port, user, password, proof):
    """Returns (the encrypted connection after the login, what the computer is known by). proof: what it was known by before, or "" the first time. Raises Fault.

    The password is sent only after the certificate was seen to be the right one."""
    s, kinds = greet(host, port)
    try:
        if VENCRYPT not in kinds or X509_PLAIN not in subtypes(s):
            raise Fault("The VNC server does not offer the encrypted login any more.")
        s.sendall(struct.pack(">I", X509_PLAIN))
        if get(s, 1) != b"\1":
            raise Fault("The VNC server refused the encrypted login.")
        how = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        how.check_hostname, how.verify_mode = False, ssl.CERT_NONE      # no authority knows a computer at home. It is known by its own certificate instead
        try:
            tls = how.wrap_socket(s)
        except ssl.SSLError as e:
            raise Fault(f"No encrypted connection came about: {e.reason or e}") from e
        s, now = tls, proof_of(tls)
        if proof and now != proof:
            raise Changed("It proves its identity with another certificate than before. That happens after a new installation, or when its address now belongs to another computer. It can also mean "
                          "that somebody pretends to be this computer, so the password was not sent. If you know the reason, press Settings, then Forget its certificate.")
        name, secret = user.encode(), password.encode()
        s.sendall(struct.pack(">II", len(name), len(secret)) + name + secret)
        s.settimeout(30)                        # a server may answer a wrong password slowly on purpose
        if struct.unpack(">I", get(s, 4))[0]:
            try:
                why = told(s)
            except (Fault, OSError):            # an old one only says no
                why = ""
            # It may also say no to the right login, for example because it has no picture yet. Only the words tell the two apart, and an old server has none
            # Our own service says "The login was right, but …" then, see reach_serve.py, and asking for another login would be wrong
            kind = Refused if not why or re.search(r"(?i)password|login|authent", why) and "login was right" not in why else Fault
            raise kind(f"The VNC server says no. {why or 'The name or the password is wrong.'}".strip())
        s.settimeout(None)
        return s, now
    except TimeoutError as e:
        s.close()
        raise Fault("The VNC server stopped answering during the login.") from e
    except BaseException:
        s.close()
        raise


def carry(near, far):
    """Pass everything on between the display and the encrypted connection, until one of them ends. In one thread, because OpenSSL allows no reading and writing at the same
    time from two."""
    waiting = {near: b"", far: b""}             # what still has to go to each of them
    near.setblocking(False)
    far.setblocking(False)
    try:
        while True:
            # Nothing new is taken from one side while the other is slow, so a large picture does not pile up here
            read = [s for s, to in ((near, far), (far, near)) if len(waiting[to]) < FULL]
            ready, _w, _x = select.select(read, [s for s in waiting if waiting[s]], [], None if not (far in read and far.pending()) else 0)
            if far in read and far.pending():   # it can hold more that is decrypted already, of which select() knows nothing
                ready.append(far)
            for s, to in ((near, far), (far, near)):
                if s in ready:
                    try:
                        some = s.recv(65536)
                        if not some:
                            return
                        waiting[to] += some
                    except (BlockingIOError, ssl.SSLWantReadError, ssl.SSLWantWriteError):
                        pass
            for s, some in waiting.items():
                if some:
                    try:
                        waiting[s] = some[s.send(some):]
                    except (BlockingIOError, ssl.SSLWantReadError, ssl.SSLWantWriteError):
                        pass
    except (OSError, ssl.SSLError):             # one of the two has closed it, which is how every session ends
        pass
    finally:
        far.close()


def with_login(host, port, user, password, proof="", known=None):
    """The screen of a computer with that login. known(proof): called after the first login, from another thread, so that the certificate is remembered."""
    door = Door()

    def work():
        far, now = log_in(host, port, user, password, proof)
        if known and not proof:
            known(now)
        near = door.other
        near.sendall(b"RFB 003.008\n")          # to the display this looks like a server without a login
        get(near, 12)
        near.sendall(b"\1\1")
        get(near, 1)
        near.sendall(b"\0\0\0\0")

        carry(near, far)
        return ""
    return door.begin(work)
