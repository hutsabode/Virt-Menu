"""Connects two computers with a short code in place of a login. One shows the code, and the person types it into virtual-virtman on the other. No GTK here.

It is for computers that are prepared: they share their VMs already, so they have the account virtmenu, and lack only the key of the computer that asks. That key is public.
So nothing here has to be kept secret, but each side has to be sure that the key it got comes from the other one, and not from somebody in between.

The code proves that, and it never crosses the network. The two compare it one bit at a time, like Bluetooth does for a keyboard. For each bit, both first send a sealed note:
a hash of everything that was exchanged, of that bit and of a long random number. When both notes are there, they open them by sending the random numbers. Who does not know the
code has to guess a bit before the other side opens its note, and the first wrong guess ends it. A code is good for one attempt, so with 8 digits a stranger gets in about once
in four million attempts, and the person sees every one of them on the screen. Somebody who listens knows the code when all is over, and by then it is worth nothing.

ask() to Asker.prove() is the side that wants to get in. Listener is the side that shows the code, in show_code.py or in a terminal."""
import collections
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import socket
import threading
import time

from . import ssh_there
from .debug import log

PORT = 24811
DIGITS = 8
BITS = (10 ** DIGITS - 1).bit_length()
LASTS = 300                                     # seconds that a code is good for
REST = 60                                       # seconds in which a computer that was refused is not heard again
MOST = 16384                                    # bytes in one line. Whoever sends more is no virtual-virtman
CALLERS = 20                                    # connections at once. More would only be somebody who wants to block this
KEY = re.compile(r"ssh-ed25519 [A-Za-z0-9+/=]{60,80}(?: [A-Za-z0-9_@. -]{0,120})?")      # only a key: a line in authorized_keys could also hold options
HOST_KEY = re.compile(r"[a-z0-9@.-]{5,60} [A-Za-z0-9+/=]{40,2000}")

# What the person typed for a computer that shows a code. It travels with what else they have agreed to there, see connect.one()
Answer = collections.namedtuple("Answer", "asker code")


class Wrong(Exception):
    """The code was not the same on both sides."""


class Refused(Exception):
    """The other computer did not go along. The text says why, for the person."""


class Busy(Refused):
    """It shows a code already, for somebody else or for an attempt that has only just ended."""


def plain(text, most=60):
    """A name from the network, as it can be shown: without anything that could steer a terminal or fill the window."""
    return re.sub(r"[^\w.@ -]", "", str(text))[:most]


def spaced(code):
    """The code in two halves, which is easier to read and to type."""
    return f"{code[:DIGITS // 2]} {code[DIGITS // 2:]}"


class Line:
    """A connection on which both sides send one JSON object per line."""

    def __init__(self, sock):
        self.sock, self.rest = sock, b""

    def put(self, **what):
        self.sock.sendall(json.dumps(what).encode() + b"\n")

    def get(self):
        """The next object. Raises OSError when the other side is gone or sends something else."""
        while b"\n" not in self.rest:
            if len(self.rest) > MOST:
                raise OSError("too much in one line")
            some = self.sock.recv(4096)
            if not some:
                raise OSError("the other side hung up")
            self.rest += some
        first, self.rest = self.rest.split(b"\n", 1)
        try:
            got = json.loads(first)
        except (ValueError, RecursionError) as e:
            raise OSError("not JSON") from e
        if not isinstance(got, dict):
            raise OSError("not an object")
        return got

    def close(self):
        """End it, also while another thread waits in get()."""
        for end in (lambda: self.sock.shutdown(socket.SHUT_RDWR), self.sock.close):
            try:
                end()
            except OSError:
                pass


# ---------------------------------------------------------------- the comparison

def everything(ask, answer):
    """One hash of all that the two have told each other. It is in every sealed note, so if somebody in between has changed a key or a name, no note fits."""
    return hashlib.sha256(json.dumps([ask, answer], sort_keys=True).encode()).digest()


def sealed(said, side, at, bit, number):
    """The note for one bit. side: who wrote it, so that nobody can send a note back to its writer."""
    return hashlib.sha256(b"virtmenu-pair|" + said + bytes([side, at, bit]) + number).hexdigest()


def compare(line, said, code, first):
    """Compare the code with the other side. Raises Wrong. first: whether this side asks. It opens its notes first, and so it learns last whether they fit."""
    mine, other = (1, 2) if first else (2, 1)
    for at in range(BITS):
        bit, number = int(code) >> at & 1, secrets.token_bytes(32)
        note = sealed(said, mine, at, bit, number)
        if first:
            line.put(note=note)
            theirs = line.get()
            if theirs.get("wrong"):
                raise Wrong
            line.put(open=number.hex())
            opened = line.get()
        else:
            theirs = line.get()
            line.put(note=note)
            opened = line.get()
        if opened.get("wrong"):
            raise Wrong
        try:
            fits = hmac.compare_digest(str(theirs.get("note")).encode(), sealed(said, other, at, bit, bytes.fromhex(opened["open"])).encode())
        except (KeyError, TypeError, ValueError):
            fits = False
        if not fits:                            # before this side opens its own note, if it is the second
            line.put(wrong=True)
            raise Wrong
        if not first:
            line.put(open=number.hex())


# ---------------------------------------------------------------- the side that asks

def prepared(address, patience=1.0):
    """Whether the computer there would show a code. For the list of computers, so nothing appears on its screen yet."""
    try:
        with socket.create_connection((address, PORT), patience) as s:
            s.settimeout(3)
            line = Line(s)
            line.put(hello=1)
            return line.get().get("virtmenu") == "pair"
    except OSError:
        return False


class Asker:
    """One attempt: the other computer shows a code from the start of this until its end."""

    def __init__(self, address, key):
        """key: this computer's public key. Raises Refused when the other one shows no code, and OSError when it does not answer."""
        self.address = address
        sock = socket.create_connection((address, PORT), 3)
        self.line = Line(sock)
        try:
            sock.settimeout(10)
            ask = {"ask": 1, "name": socket.gethostname().split(".")[0], "key": key}
            self.line.put(**ask)
            answer = self.line.get()
            if answer.get("no"):
                raise (Busy if answer.get("busy") else Refused)(plain(answer["no"], 300))
            keys = answer.get("keys")
            if not isinstance(keys, list) or len(keys) > 10 or not all(isinstance(k, str) and HOST_KEY.fullmatch(k) for k in keys):
                raise OSError("no keys in the answer")
        except (OSError, Refused):
            self.close()
            raise
        self.name, self.keys, self.said = plain(answer.get("name", "")) or address, keys, everything(ask, answer)
        self.used = False

    def prove(self, code):
        """Compare the code. After this the other computer lets this one's key in, and self.keys are really its own. Raises Wrong, Refused or OSError."""
        self.used = True
        code = re.sub(r"\D", "", code)
        try:
            if len(code) != DIGITS:
                raise Wrong
            compare(self.line, self.said, code, True)
            self.line.sock.settimeout(60)       # it changes its files now
            end = self.line.get()
            if not end.get("done"):
                raise Refused(plain(end.get("no", "It gave no reason"), 300))
        finally:
            self.close()

    def close(self):
        """Also takes the code off the other screen."""
        self.line.close()


# ---------------------------------------------------------------- the side that shows the code

def shares():
    """Whether this computer shares its VMs with others: whether it has the account for that."""
    return os.path.isdir(ssh_there.HOME)


def ready():
    """Why this computer can't show a code, or "". It needs the account virtmenu, and the person who is logged in has to be the one whose key gets into that account."""
    if not shares():
        return "This computer is not prepared yet: it does not share its VMs. virtual-virtman's complete installer does that, and so does the page Connect in virtual-virtman."
    mine, desk = (ssh_there.read(p).split()[:2] for p in (os.path.expanduser(f"~/.ssh/{ssh_there.KEY}.pub"), os.path.join(ssh_there.HOME, "desk.pub")))
    if not mine or mine != desk:
        return "This computer was prepared from another account. Only that one can show the code."
    return ""


def let_in(key):
    """Let that key into the account virtmenu here. Raises Refused. This account's own key opens it, so no password is needed."""
    from . import connect                       # only now: it brings libvirt and much more along, and this program waits in the background of every session
    try:
        got = connect.ssh(connect.HERE, ssh_there.ACCOUNT, {"as": ssh_there.ACCOUNT, "manager": {"allow": [key]}}, None, timeout=50, only_ours=True)
    except connect.Trouble as e:
        raise Refused(str(e)) from e
    if got.get("trouble"):
        raise Refused(got["trouble"][1])


def is_local(address):
    """Only computers of a home or company network, or of a VPN such as Tailscale. Strangers on the internet should not even be able to open the window with the code."""
    a = ipaddress.ip_address(address)
    return a.is_private or a.is_link_local or a in ipaddress.ip_network("100.64.0.0/10")


class Listener:
    """Waits for computers that ask. show: a function that puts one Request on the screen, or several of them. It runs in the thread of that request and must return at once."""

    def __init__(self, show, address="0.0.0.0", port=PORT):
        """Raises OSError when something else has that port, which mostly is another one of these."""
        self.show, self.now, self.resting = show, None, {}
        self.lock, self.callers = threading.Lock(), threading.Semaphore(CALLERS)
        self.sock = socket.create_server((address, port))
        threading.Thread(target=self.serve, daemon=True).start()

    def close(self):
        now = self.now
        if now:
            now.refuse()
        self.sock.close()

    def serve(self):
        while True:
            try:
                sock, (address, _port) = self.sock.accept()
            except OSError:
                if self.sock.fileno() < 0:
                    return
                time.sleep(1)                   # out of files or memory for a moment
                continue
            if not is_local(address) or not self.callers.acquire(blocking=False):
                sock.close()
                continue
            threading.Thread(target=self.hear, args=(sock, address), daemon=True).start()

    def hear(self, sock, address):
        """One connection, from its start to its end."""
        line = Line(sock)
        try:
            sock.settimeout(5)
            ask = line.get()
            if ask.get("hello"):
                if not ready():
                    line.put(virtmenu="pair")
            elif ask.get("ask"):
                self.asked(line, address, ask)
        except OSError as e:
            log.info("Pairing: %s: %s", address, e)
        finally:
            line.close()
            self.callers.release()

    def asked(self, line, address, ask):
        """A computer wants to get in: show a code, unless there is a reason not to."""
        key = ask.get("key")
        if not isinstance(key, str) or not KEY.fullmatch(key):
            raise OSError("no key in the question")
        why = ready()
        if why:
            line.put(no=why)
            return
        with self.lock:
            if self.now:
                why = "It shows a code for another computer at the moment. Try again when that is done."
            elif time.monotonic() - self.resting.get(address, -REST) < REST:
                why = "Somebody there refused this computer a moment ago. Try again in a minute."
            else:
                now = self.now = Request(line, address, ask)
        if why:
            line.put(no=why, busy=why.startswith("It shows"))
            return
        try:
            self.show(now)
            now.run()
        finally:
            if now.state == "refused":
                self.resting[address] = time.monotonic()
            self.now = None


class Request:
    """One computer that wants to get in, and the code for it. state goes from "shown" to one of "done", "wrong", "refused", "gone", "late" and "failed"."""

    def __init__(self, line, address, ask):
        self.line, self.address, self.ask = line, address, ask
        self.name, self.key = plain(ask.get("name", "")) or address, ask["key"]
        self.code = f"{secrets.randbelow(10 ** DIGITS):0{DIGITS}}"
        self.state, self.why, self.changed = "shown", "", lambda: None         # changed: called after each change of state, from another thread
        self.until = time.monotonic() + LASTS

    def words(self):
        """What became of it, for the person."""
        return {"shown": "", "checking": "The code is right. Letting its key in…", "done": f"{self.name} is connected and can manage the VMs here.",
                "wrong": f"Another code was typed on {self.name}, so this one is not good any more. {self.name} can ask for a new one.", "refused": f"{self.name} was refused.",
                "gone": f"{self.name} gave up.", "late": "The code is too old now. Press Connect there again for a new one.", "failed": f"{self.name} could not be let in: {self.why}"}[self.state]

    def become(self, state, why=""):
        self.state, self.why = state, why
        self.changed()

    def refuse(self):
        """The person does not want it, or this program ends."""
        if self.state == "shown":
            self.become("refused")
            self.line.close()

    def run(self):
        """From the code on the screen to the end."""
        answer = {"name": socket.gethostname().split(".")[0], "keys": [k for k in ssh_there.host_keys() if k]}
        self.line.sock.settimeout(LASTS)        # the first note comes when the person has typed the code. After that everything goes fast
        end = threading.Timer(LASTS, lambda: self.state == "shown" and (self.become("late"), self.line.close()))      # also for one that sends its notes very slowly
        end.daemon = True
        end.start()
        try:
            self.line.put(**answer)
            compare(self.line, everything(self.ask, answer), self.code, False)
            self.become("checking")
            let_in(self.key)
            self.become("done")
            self.line.put(done=True)
        except Wrong:
            self.become("wrong")
        except Refused as e:                    # this computer's own setup is at fault, not the other one
            self.become("failed", str(e))
            self.line.put(no=str(e))
        except Exception as e:                  # a mistake in virtual-virtman, or a part of it is missing here. Both people should hear of it, and the next one can still ask
            if not isinstance(e, OSError):
                log.exception("Letting a computer in")
                self.become("failed", f"Something went wrong in virtual-virtman itself: {e or type(e).__name__}")
                self.line.put(no=self.why)
            elif self.state == "checking":
                self.become("failed", str(e))
            elif self.state == "shown":         # nobody here ended it, so the other side did
                self.become("gone")
        finally:
            end.cancel()
