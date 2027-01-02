"""The administrator's password: how often the person has to type it. No GTK here.

All of virtual-virtman's work as root is done by one program, virtmenu-gpu, and pkexec starts it after the desktop has asked for the password. The desktop forgets the
password after about five minutes, so the same person was asked again and again. There are three ways now, on the page "Administrator's password" under Settings:

  EACH    as the desktop does it: pkexec for every piece of work.
  OPEN    once, until virtual-virtman closes. This is the usual one.
  never   the desktop's own rule lets this account run virtmenu-gpu without a password, see let().

How OPEN works. The first piece of work starts "virtmenu-gpu keep" through pkexec, and the person types the password for that. It stays, as root, and starts virtmenu-gpu
again for every further piece of work. It takes orders from nothing but one socket, whose other end only this window has. Nothing in the file system leads to that socket, and
unlike a pipe it can't be opened through /proc either, so other programs of the same person get nothing from it. When the window closes or crashes, the kernel closes the
socket, and the root program ends by itself: nothing has to be cleaned up.

The rest of the program starts and reads its root programs as it always did, with subprocess. So door() gives it an ordinary command to start. In the way OPEN, that is
pass_on.py, a small program without any rights. It hands its own input and output to the root program, waits, and ends with the same code. The way of a piece of work:

  window: door() makes a pair of sockets, A and B, and sends B with the arguments to the root program      (over the one socket that only the window has)
  pass_on.py: gets A, and sends its stdin, stdout and stderr through it
  root program: takes them out of B, starts virtmenu-gpu with them, and answers STARTED, and later the code

The window never waits here, also not while the person types the password: everything lies in the sockets until the root program is there. If the password is not entered,
pkexec ends, the kernel closes B, and pass_on.py ends with 126, as pkexec does."""
import contextlib
import json
import os
import pwd
import socket
import subprocess
import sys
import tempfile
import threading

from . import gpu, own_files

EACH, OPEN = "each", "open"                     # what the person's settings have under "root_password"
MOST = 1 << 20                                  # bytes of one order. One argument of a command can't be longer than 128 KiB in Linux anyway
STARTED = b"+"                                  # the root program's first answer about a piece of work
NAMES = "/etc/virtmenu/no-password.json"        # the accounts that are never asked. Everybody can read it, and the rule itself only root and polkit
RULE = "/etc/polkit-1/rules.d/10-virtmenu.rules"
# Only at this computer's own screen (local) and not while another person has it (active): somebody who came in over the network is still asked.
# The second action is the one of the RPM, see build-rpm.sh.
RULE_TEXT = """// Written by virtual-virtman: Settings, virtual-virtman itself, Administrator's password. Change it there, or remove it with: sudo virtmenu-gpu password ask
// These accounts may use virtual-virtman's root program without the password. It counts for no other program that asks for it.
polkit.addRule(function(action, subject) {
    var names = %s;
    if ((action.id == "org.virtmenu.gpu" || action.id == "org.virtmenu.gpu.bin") && subject.local && subject.active && names.indexOf(subject.user) >= 0)
        return polkit.Result.YES;
});
"""


# ---------------------------------------------------------------- in the window

class Keeper:
    """The window's end of the root program that stays."""

    def __init__(self):
        self.on = False                         # False: pkexec every time. The commands in a terminal and the window on a VM's monitor leave it like that
        self.lock = threading.Lock()            # pieces of work start in several threads
        self.child = self.sock = self.wrong = None

    @contextlib.contextmanager
    def door(self, *args):
        """How to run "virtmenu-gpu args" as root: gives (the command, the files that it needs), for subprocess' args and pass_fds. The files are only needed until it has
        started. The command ends with 126 or 127 when the password was not entered, like pkexec."""
        if os.geteuid() == 0:
            yield [gpu.TOOL, *args], ()
        elif not self.on:
            yield ["pkexec", gpu.TOOL, *args], ()
        else:
            ours, theirs = socket.socketpair()
            with ours, theirs:
                with self.lock:
                    wrong = os.dup(self._send("\0".join(args).encode(), theirs))        # a copy, because another thread can replace the file meanwhile
                theirs.close()                  # the root program has the only one now, so that ours tells when that ends
                try:
                    yield [sys.executable, "-I", os.path.join(os.path.dirname(os.path.abspath(__file__)), "pass_on.py"), str(ours.fileno()), str(wrong)], (ours.fileno(), wrong)
                finally:
                    os.close(wrong)

    def _send(self, order, theirs):
        """Give an order to the root program, and start that one first if there is none. Returns the file with pkexec's own messages."""
        if self.child is not None and self.child.poll() is None:
            try:
                socket.send_fds(self.sock, [order], [theirs.fileno()])
                return self.wrong.fileno()
            except (BrokenPipeError, ConnectionResetError):     # it ended just now
                pass
        self._forget()
        # Each message stays one piece in such a socket, so an order needs no length in front of it
        self.sock, its = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, MOST)
        self.wrong = tempfile.TemporaryFile()
        with its:
            # Before pkexec starts: the order waits in the socket. Afterwards pkexec could have ended already, for example without anything that can ask for a password
            socket.send_fds(self.sock, [order], [theirs.fileno()])
            # pkexec passes on nothing but stdin, stdout and stderr, so the root program's end of the socket is its stdin
            self.child = subprocess.Popen(["pkexec", gpu.TOOL, "keep"], stdin=its, stdout=subprocess.DEVNULL, stderr=self.wrong)
        return self.wrong.fileno()

    def _forget(self):
        """Let go of the socket. The root program ends when what it does now is done."""
        for x in (self.sock, self.wrong):
            if x is not None:
                x.close()
        if self.child is not None:              # somebody has to ask for its code, or it stays in the list of processes
            threading.Thread(target=self.child.wait, daemon=True).start()
        self.child = self.sock = self.wrong = None

    def has(self):
        """Whether the person has given the permission and it still counts. The root program says one word when it is there, and that stays in the socket."""
        with self.lock:
            if self.child is None or self.child.poll() is not None:
                return False
            try:
                return bool(self.sock.recv(1, socket.MSG_PEEK | socket.MSG_DONTWAIT))
            except OSError:                     # nothing there yet: the window for the password is still open
                return False

    def end(self):
        """Give the permission back. The next piece of work asks for the password again."""
        with self.lock:
            self._forget()


keeper = Keeper()
door = keeper.door


def popen(*args, **how):
    """subprocess.Popen for "virtmenu-gpu args" as root. It doesn't wait for the password."""
    with door(*args) as (cmd, files):
        return subprocess.Popen(cmd, pass_fds=files, **how)


def run(*args, **how):
    """The same for subprocess.run()."""
    with door(*args) as (cmd, files):
        return subprocess.run(cmd, pass_fds=files, **how)


def give_back():
    """Forget the permission at once: ours, and the few minutes for which the desktop remembers a password. The second can only be done for all programs of this session."""
    keeper.end()
    try:
        subprocess.run(["pkcheck", "--revoke-temp"], capture_output=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        pass                                    # they pass by themselves


def never():
    """Whether the person's account is never asked."""
    return pwd.getpwuid(os.getuid()).pw_name in names()


# ---------------------------------------------------------------- as root

def serve(sock):
    """"virtmenu-gpu keep": do what the window orders until it closes its end. sock: the socket that came as stdin.

    It does not look at what is ordered. The person who typed the password may run virtmenu-gpu with anything, and only their window has the other end."""
    try:
        os.setsid()                             # Ctrl+C in a terminal that started the window must not end a piece of work in the middle
    except OSError:
        pass                                    # it leads a session of its own already
    sock.sendall(b"here")                       # for has()
    while True:
        order, files, _flags, _from = socket.recv_fds(sock, MOST, 1, socket.MSG_CMSG_CLOEXEC)
        if not files:                           # the window is gone, or gave the permission back. Python waits for the threads below, so nothing is cut off
            return
        threading.Thread(target=_one, args=(order.decode().split("\0"), socket.socket(fileno=files[0]))).start()


def _one(args, asker):
    """One piece of work, in a thread of its own, because some of them stay open for long, such as the one that looks into images."""
    with asker:
        files = []
        try:
            _word, files, _flags, _from = socket.recv_fds(asker, 1, 3, socket.MSG_CMSG_CLOEXEC)
            if len(files) != 3:                 # pass_on.py ended before it began, so nobody waits for this any more
                return
            # Always the program on the disk, also when an update has replaced it since. pkexec's PKEXEC_UID is still in our environment and says who asks
            child = subprocess.Popen([gpu.TOOL, *args], stdin=files[0], stdout=files[1], stderr=files[2])
        except (OSError, ValueError) as e:
            _tell(asker, f"!{e}".encode())
            return
        finally:
            for f in files:                     # the other side only sees the end of the output when nobody else has it open
                os.close(f)
        _tell(asker, STARTED)
        _tell(asker, str(child.wait()).encode())


def _tell(asker, what):
    try:
        asker.sendall(what)
    except OSError:                             # nobody waits any more. The work goes on, because half of it could be worse than all of it
        pass


def names():
    """The accounts that are never asked."""
    try:
        found = json.loads(gpu.read(NAMES) or "[]")
    except ValueError:
        return []
    return [n for n in found if isinstance(n, str)] if isinstance(found, list) else []


def let(on, who=None):
    """Never ask this account again (on), or ask it as before. who: its name, or None for all accounts, when virtual-virtman is removed."""
    left = [n for n in names() if who is not None and n != who] + ([who] if on else [])
    if left:
        # The rule first: if that fails, the list doesn't promise what is not so
        gpu.write(RULE, RULE_TEXT % json.dumps(left), 0o644)
        own_files.write_json(gpu.P(NAMES), left, mode=0o644)
        return
    for path in (RULE, NAMES):
        try:
            os.unlink(gpu.P(path))
        except FileNotFoundError:
            pass


def asker():
    """The name of the account that runs this through pkexec or sudo."""
    uid = int(os.environ.get("PKEXEC_UID") or os.environ.get("SUDO_UID") or 0)
    if not uid:
        raise gpu.GpuError("Run this from your own account, with sudo. root itself is never asked.")
    return pwd.getpwuid(uid).pw_name
