"""Virt Menu's window on the monitors of a VM: a second Virt Menu that runs here and shows there.

Why a second one and not a copy of the first window's picture: while a VM fills this computer's monitors in full screen, a copy would show that VM and
no menu. The second one goes its own way, so somebody can start and switch VMs there while the first window stays as it is.

How it works, from here to there:
- Each VM that has this turned on gets a screen of its own in this computer's memory (Xvnc). The second Virt Menu draws on that, as on any other screen.
- The VM's own web browser shows it. Windows and Linux both have one, so nothing has to be installed in the VM, and it is the same in both.
- The way between them is the private network that ends inside this computer, which the VM's helper uses, too. Nothing listens on any other network.

Who gets in: only a VM for which the person turned it on. It is known by its address on that network, and by a code. The address alone would not do, because
somebody with full rights in another VM can take a foreign address. The code alone would not do either, because it could be copied to another VM.
The page also refuses to work inside other web pages, or any site that is open in the VM's browser could use it.

There is no GTK in this file, so that all of it can be tested without a window."""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import select
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time

from .debug import log
from .lend import CAN_ICON
from .names import ADD_HELPER

SHOWN_IN = os.environ.get("VIRTMENU_IN_VM", "")     # in the second Virt Menu: the VM that shows it. Empty in the usual one
PORT = 47801                    # within the range that gpu.link_firewall() opens. The pictures use 47800 and the VM's number, which is at least 2
SERVER = "Xvnc"
PACKAGE = "tigervnc-standalone-server"
PAGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "in_vm_page")
KINDS = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".txt": "text/plain; charset=utf-8"}
LETTERS = "abcdefghjkmnpqrstuvwxyz23456789"         # none that look like another one, because a person may have to type them
MOST_LINES = 40                 # connections of one VM at a time. A browser opens a few, and a program that opens thousands must not stop this one
MOST_ASKED = 1 << 20            # bytes in one message from the browser. Keys and the mouse need a few, copied text more
# These settings stay as the first window has them. The second one is not where it is, and must not take its display away. See for_second().
OWN = ("window", "chosen_views", "next_here", "next_wheel_here", "in_vms")


def new_code():
    """Twelve letters in groups of four: too many possibilities to try, and short enough to type."""
    return "-".join("".join(secrets.choice(LETTERS) for _ in range(4)) for _ in range(3))


def plain(code):
    """A code as it counts, however somebody typed it."""
    return re.sub(r"[^a-z0-9]", "", code.lower())


def for_second(cfg):
    """The settings for the second Virt Menu. The display that was chosen for a VM in the first window doesn't count there: SPICE and Direct Access serve one
    window at a time. This computer's own desktop is no stop there either, because it can't be shown in a VM."""
    cfg.update(window=None, chosen_views={}, next_here=False, next_wheel_here=False)
    return cfg


def there():
    """Whether the program that makes a screen in memory is installed."""
    return bool(shutil.which(SERVER))


# ------------------------------------------------ the web page and its connection

def frame(data, kind=2):
    """One message to the browser (RFC 6455). kind: 2 is data, 8 the end, 10 the answer to "are you there?"."""
    n = len(data)
    head = bytes([0x80 | kind]) + (bytes([n]) if n < 126 else b"\x7e" + struct.pack(">H", n) if n < 65536 else b"\x7f" + struct.pack(">Q", n))
    return head + data


def message(read):
    """The next part of a message from the browser: (kind, data). read(n) gives exactly n bytes. The browser has to scramble what it sends, by the standard."""
    first, second = read(2)
    n = second & 127
    if n > 125:
        n = int.from_bytes(read(2 if n == 126 else 8), "big")
    if not second & 128 or n > MOST_ASKED:
        raise ValueError("not a message from a browser")
    mask, data = read(4), read(n)
    # All at once as one large number, because byte by byte would be slow in Python
    long = int.from_bytes((mask * (n // 4 + 1))[:n], "big")
    return first & 15, (int.from_bytes(data, "big") ^ long).to_bytes(n, "big")


class Web:
    """Hands the page to the browsers in the VMs, and connects each of them with its screen."""

    def __init__(self, allowed, session, host, port=PORT):
        """allowed: a function that gives {address of a VM: (uuid, code)} for those that may, now. session: a function that gives the running Session of a uuid.
        host: this computer's address on the private network."""
        self.allowed, self.session, self.host, self.port = allowed, session, host, port
        self.closed, self.door, self.lines, self.turn = False, None, {}, threading.Lock()
        threading.Thread(target=self._wait, daemon=True, name="in vm").start()

    def _wait(self):
        """Open the door, again and again: the private network and its address come with the first VM."""
        said = ""
        while not self.closed:
            try:
                self.door = socket.create_server((self.host, self.port), backlog=16)
                self.port, said = self.door.getsockname()[1], ""
                log.info("Virt Menu in a VM: waiting at %s port %d", self.host, self.port)
                while not self.closed:
                    s, peer = self.door.accept()
                    threading.Thread(target=self._serve, args=(s, peer[0]), daemon=True, name="in vm page").start()
            except OSError as e:
                if not self.closed and str(e) != said:      # one line for each reason, and not one each second
                    said = str(e)
                    log.info("Virt Menu in a VM: no door at %s yet: %s", self.host, e)
                time.sleep(1)

    def close(self, address=None):
        """End the connections of one VM, or all of them and the door."""
        if address is None:
            self.closed = True
        with self.turn:
            lines = [s for at, open_ in self.lines.items() if address in (None, at) for s in open_]
        for s in (*lines, *([self.door] if address is None and self.door else [])):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        if address is None and self.door:
            self.door.close()

    def _serve(self, s, address):
        with self.turn:
            mine = self.lines.setdefault(address, set())
            full = len(mine) >= MOST_LINES
            if not full:
                mine.add(s)
        try:
            if not full and address in self.allowed():      # any other VM on the network gets no word, not even a refusal
                s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                s.settimeout(10)
                self._answer(s, address)
        except (OSError, ValueError, struct.error) as e:
            log.debug("Virt Menu in a VM: %s", e)
        finally:
            with self.turn:
                mine.discard(s)
            s.close()

    def _answer(self, s, address):
        """One question from the browser. The connection ends after it, which costs nothing inside one computer."""
        got = b""
        while b"\r\n\r\n" not in got:
            part = s.recv(4096)
            if not part or len(got) > 16384:
                return
            got += part
        head, _, rest = got.partition(b"\r\n\r\n")
        first, *lines = head.decode("latin-1").split("\r\n")
        what, path, *_ = first.split(" ") + ["", ""]
        says = {k.strip().lower(): v.strip() for k, _, v in (x.partition(":") for x in lines)}
        here = f"{self.host}:{self.port}"
        # A site on the internet can give its own name our address. The browser then asks here in that site's name, which this line tells apart.
        if what != "GET" or says.get("host") != here or says.get("origin", f"http://{here}") != f"http://{here}":
            return self._say(s, "403 Forbidden", b"Not from here.")
        path = path.partition("?")[0]
        if path.startswith(("/ask/", "/screen/")):
            uuid, code = self.allowed().get(address, ("", ""))
            if not code or not hmac.compare_digest(plain(code), plain(path.rpartition("/")[2])):
                time.sleep(1)                   # so that trying codes takes for ever
                log.warning("Virt Menu in a VM: a wrong code from %s", address)
                return self._say(s, "200 OK", b"code")
            if path.startswith("/ask/"):
                return self._say(s, "200 OK", b"yes" if there() else b"missing")
            return self._connect(s, uuid, says, rest)
        file = os.path.realpath(os.path.join(PAGE, path.lstrip("/") or "index.html"))
        kind = KINDS.get(os.path.splitext(file)[1])
        if not file.startswith(PAGE + os.sep) or not kind or not os.path.isfile(file):
            return self._say(s, "404 Not Found", b"There is nothing here.")
        with open(file, "rb") as f:
            self._say(s, "200 OK", f.read(), kind)
        return None

    @staticmethod
    def _say(s, state, body, kind="text/plain; charset=utf-8"):
        # The last three lines: always the version that this Virt Menu has, never a guess about what a file is, and never inside another page.
        s.sendall(f"HTTP/1.1 {state}\r\nContent-Type: {kind}\r\nContent-Length: {len(body)}\r\nConnection: close\r\nCache-Control: no-store\r\n"
                  "X-Content-Type-Options: nosniff\r\nContent-Security-Policy: default-src 'self' data: ws: 'unsafe-inline'; frame-ancestors 'none'\r\n\r\n".encode() + body)

    def _connect(self, s, uuid, says, rest):
        """The browser wants the screen. From here on, bytes go both ways until one side ends."""
        key = says.get("sec-websocket-key", "")
        if "websocket" not in says.get("upgrade", "").lower() or not key or "origin" not in says:
            return self._say(s, "400 Bad Request", b"This is for the page only.")
        try:
            screen = self.session(uuid).open()
        except (OSError, RuntimeError) as e:
            log.warning("Virt Menu in a VM: the screen did not start: %s", e)
            return self._say(s, "503 Service Unavailable", b"The screen did not start.")
        with screen:
            sign = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
            chosen = "Sec-WebSocket-Protocol: binary\r\n" if "binary" in says.get("sec-websocket-protocol", "") else ""
            s.sendall(f"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: {sign}\r\n{chosen}\r\n".encode())
            s.settimeout(None)
            sending = threading.Lock()          # the picture and the answers to "are you there?" come from two threads

            def picture():
                try:
                    while data := screen.recv(1 << 18):
                        with sending:
                            s.sendall(frame(data))
                    with sending:
                        s.sendall(frame(struct.pack(">H", 1000), 8))
                except OSError:
                    pass
                finally:
                    try:
                        s.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
            threading.Thread(target=picture, daemon=True, name="in vm picture").start()
            left = bytearray(rest)

            def read(n):
                while len(left) < n:
                    part = s.recv(65536)
                    if not part:
                        raise OSError("the browser closed the page")
                    left.extend(part)
                data = bytes(left[:n])
                del left[:n]
                return data
            log.info("Virt Menu in a VM: the screen is open in %s", uuid)
            try:
                while True:
                    kind, data = message(read)
                    if kind == 8:
                        break
                    if kind == 9:
                        with sending:
                            s.sendall(frame(data, 10))
                    elif kind in (0, 2):
                        screen.sendall(data)
            finally:
                try:
                    screen.shutdown(socket.SHUT_RDWR)       # which also wakes the other thread
                except OSError:
                    pass
        return None


# ------------------------------------------------ the screen in memory, and the second Virt Menu on it

def folder(uuid):
    """Where the connection to the screen of this VM is. Only the person may look into it."""
    base = os.environ.get("XDG_RUNTIME_DIR") or os.path.expanduser("~/.cache")
    path = os.path.join(base, "virtmenu-in-vm", uuid)
    os.makedirs(path, mode=0o700, exist_ok=True)
    os.chmod(path, 0o700)
    return path


def permit(path):
    """Write the file that lets a program onto this screen, in the format of the X server. Without it every user of this computer could use the screen."""
    key = secrets.token_bytes(16)
    with open(path, "wb", opener=lambda p, f: os.open(p, f, 0o600)) as f:
        # The same key twice: for any computer, which GTK understands, and for this one by its name, which python3-xlib insists on
        for family, name in ((0xffff, b""), (256, socket.gethostname().encode())):
            f.write(struct.pack(">H", family) + b"".join(struct.pack(">H", len(x)) + x for x in (name, b"", b"MIT-MAGIC-COOKIE-1", key)))


class Session:
    """The screen of one VM with its Virt Menu. It starts when somebody opens the page the first time, and then stays, so that closing the browser does not
    end what was begun there, such as the installation of a VM. Several browser windows of the VM show the same screen, on as many monitors as one likes."""
    SIZE = "1600x900"           # until the browser has said how large its window is

    def __init__(self, uuid, look=None, door=None, place=None, turns=None):
        """place: the name of its folder, when it is not the only one of this VM. look: the desktop's style, for the second window. door: a function that gives the VNC port of a VM's main screen, see FarDoor."""
        self.uuid, self.look, self.door, self.place = uuid, look or {}, door, place or uuid
        self.turns = turns                      # turns(uuid, others): called from another thread, shuts the others down and then starts that VM
        self.turn, self.server, self.program, self.line, self.at = threading.Lock(), None, None, None, ""

    def runs(self):
        return bool(self.program and self.program.poll() is None and self.server and self.server.poll() is None)

    def open(self):
        """A new connection to the screen. Starts everything when it doesn't run."""
        with self.turn:
            if not self.runs():
                self._end()
                self._start()
            at = self.at
        s = socket.socket(socket.AF_UNIX)
        try:
            s.connect(at)
        except OSError:
            s.close()
            raise
        return s

    def _start(self):
        if not there():
            raise RuntimeError(f"{SERVER} is not installed")
        home = folder(self.place)
        self.at, key = os.path.join(home, "screen"), os.path.join(home, "key")
        for old in (self.at, key):
            if os.path.lexists(old):
                os.unlink(old)
        permit(key)
        number, tell = os.pipe()
        try:
            # It picks a free screen number itself and tells it. No network port: only the file in the person's own folder leads in.
            # "-terminate" ends it with the last program on it, so nothing stays when Virt Menu crashes.
            self.server = subprocess.Popen([SERVER, "-displayfd", str(tell), "-geometry", self.SIZE, "-depth", "24", "-rfbport", "-1", "-rfbunixpath", self.at,
                                            "-rfbunixmode", "0600", "-SecurityTypes", "None", "-AlwaysShared", "-auth", key, "-nolisten", "tcp", "-terminate",
                                            "-desktop", "Virt Menu"],
                                           pass_fds=(tell,), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, errors="replace")
            os.close(tell)
            tell = None
            threading.Thread(target=self._words, args=(self.server,), daemon=True, name="in vm words").start()
            screen = self._number(number)
        except BaseException:
            self._end()
            raise
        finally:
            os.close(number)
            if tell is not None:
                os.close(tell)
        mine, its = socket.socketpair()
        env = {k: v for k, v in os.environ.items() if k not in ("WAYLAND_DISPLAY", "XDG_CURRENT_DESKTOP", "GDK_SCALE", "GDK_DPI_SCALE", "DESKTOP_STARTUP_ID", "XDG_ACTIVATION_TOKEN")}
        env.update(DISPLAY=f":{screen}", XAUTHORITY=key, GDK_BACKEND="x11", VIRTMENU_IN_VM=self.uuid, VIRTMENU_LINE=str(its.fileno()), VIRTMENU_LOOK=json.dumps(self.look))
        go = f"import sys; sys.path.insert(0, {os.path.dirname(os.path.dirname(os.path.abspath(__file__)))!r}); from virtmenu.app import main; sys.exit(main())"
        with its:
            self.program = subprocess.Popen([sys.executable, "-c", go], env=env, pass_fds=(its.fileno(),), stdin=subprocess.DEVNULL)
        self.line = mine
        threading.Thread(target=self._listen, args=(mine,), daemon=True, name="in vm line").start()
        log.info("Virt Menu in a VM: started for %s on screen %s", self.uuid, screen)

    @staticmethod
    def _number(fd):
        """The number of the screen, as soon as it is ready. Nothing comes when it could not start."""
        got = b""
        until = time.monotonic() + 15
        while not got.endswith(b"\n"):
            if not select.select([fd], [], [], max(0, until - time.monotonic()))[0]:
                raise RuntimeError(f"{SERVER} did not answer")
            part = os.read(fd, 32)
            if not part:
                raise RuntimeError(f"{SERVER} ended at once")
            got += part
        return int(got)

    @staticmethod
    def _words(server):
        """What the screen's program says goes to the log, where the Debug report finds it. Nothing about each connection, or it would fill up."""
        for line in server.stderr:
            if re.search(r"(?i)error|fatal|fail|cannot", line):
                log.info("%s: %s", SERVER, line.strip()[:300])

    def _listen(self, line):
        """Answer the second Virt Menu. This line also tells it when this program is gone, however that ended: it closes then, too."""
        try:
            with line.makefile("r") as words:
                for text in words:
                    said = json.loads(text)
                    if "start" in said:
                        if self.turns:
                            self.turns(said["start"], said["after"])
                        continue
                    uuid = said["door"]
                    port = self.door(uuid) if self.door else 0
                    line.sendall((json.dumps({"door": uuid, "port": port or 0}) + "\n").encode())
        except (OSError, ValueError, KeyError) as e:
            log.info("Virt Menu in a VM: the line ended: %s", e)

    def _end(self):
        """Both programs, the second Virt Menu first, so that it can still write down a VM that somebody was putting together."""
        if self.line:
            try:
                self.line.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self.line.close()
            self.line = None
        for p in (self.program, self.server):
            if p and p.poll() is None:
                try:
                    p.wait(4 if p is self.program else 1)
                except subprocess.TimeoutExpired:
                    p.terminate()
                    try:
                        p.wait(3)
                    except subprocess.TimeoutExpired:
                        p.kill()
                        p.wait()
        self.program = self.server = None

    def close(self):
        with self.turn:
            self._end()


class Rooms:
    """All of this for the first window: which VMs may, their screens, and the door for their browsers."""

    def __init__(self, base, look, door, port=PORT, turns=None):
        """base: the beginning of the addresses on the private network, such as "10.213.77."."""
        self.base, self.look, self.door, self.port, self.turns = base, look, door, port, turns
        self.may, self.sessions, self.web, self.turn = {}, {}, None, threading.Lock()

    def set(self, may):
        """may: {address: (uuid, code)}. The door is only there while a VM may use it. A VM that may not any more loses its screen at once."""
        old, self.may = self.may, dict(may)
        for address, who in old.items():
            if self.may.get(address) != who and self.web:
                self.web.close(address)
        with self.turn:
            wanted = {uuid for uuid, _code in self.may.values()}
            gone = [self.sessions.pop(uuid) for uuid in list(self.sessions) if uuid not in wanted]
        for s in gone:                          # that takes seconds
            threading.Thread(target=s.close, name="in vm end").start()
        if self.may and not self.web:
            self.web = Web(lambda: self.may, self.session, self.base + "1", self.port)
        elif not self.may and self.web:
            self.web.close()
            self.web = None

    def session(self, uuid):
        with self.turn:
            if uuid not in self.sessions:
                if uuid not in {u for u, _code in self.may.values()}:       # turned off in this very moment
                    raise RuntimeError("it was turned off")
                self.sessions[uuid] = Session(uuid, self.look(), self.door, turns=self.turns)
            return self.sessions[uuid]

    def watched(self, address):
        """Whether the VM shows the window now."""
        s = self.sessions.get(self.may.get(address, ("",))[0])
        web = self.web
        return bool(s and s.runs() and web and web.lines.get(address))

    def close(self):
        """The first window closes. Waits for the second ones, so that they can keep what is not finished."""
        web, self.web, self.may = self.web, None, {}
        if web:
            web.close()
        ends = [threading.Thread(target=s.close, name="in vm end") for s in self.sessions.values()]
        for t in ends:
            t.start()
        for t in ends:
            t.join(6)


# ------------------------------------------------ in the second Virt Menu

class Line:
    """The second Virt Menu's end of the line to the first one."""

    def __init__(self, fd, gone):
        """gone: called from another thread once the first Virt Menu has ended or closed the line."""
        os.set_inheritable(fd, False)
        self.sock, self.gone, self.answers, self.news = socket.socket(fileno=fd), gone, {}, threading.Condition()
        threading.Thread(target=self._listen, daemon=True, name="line").start()

    def _listen(self):
        try:
            with self.sock.makefile("r") as words:
                for text in words:
                    said = json.loads(text)
                    with self.news:
                        self.answers[said["door"]] = said["port"]
                        self.news.notify_all()
        except (OSError, ValueError, KeyError):
            pass
        self.gone()

    def port(self, uuid, wait=8):
        """The VNC port of this VM's main screen, 0 when there is none. Asked each time, because a VM that started again can have another one."""
        with self.news:
            self.answers.pop(uuid, None)
            self.sock.sendall((json.dumps({"door": uuid}) + "\n").encode())
            self.news.wait_for(lambda: uuid in self.answers, wait)
            return self.answers.get(uuid, 0)

    def start_after(self, uuid, others):
        """Let the first Virt Menu shut the others down and then start this VM. One of the others shows this window, so this program ends before that is done."""
        self.sock.sendall((json.dumps({"start": uuid, "after": others}) + "\n").encode())


class FarDoor:
    """Stands in for card_vnc.Door in the second Virt Menu. A VM's helper sends the picture of its graphics card once, to the first Virt Menu. That one offers
    the main screen as an ordinary VNC server on this computer, and this leads there."""

    def __init__(self, line, uuid):
        self.line, self.uuid, self.port = line, uuid, 0

    def look(self, wait=4):
        """Wait until the main screen is there. Returns what card_vnc.Door.look() does: something to close once the display has its own connection. Raises an
        error with the reason, in the words of the VNC server where it gives one."""
        from .gpu import GpuError
        self.port = self.line.port(self.uuid)
        if not self.port:
            raise GpuError("Virt Menu on the computer itself has no picture of this VM's main screen.")
        s = socket.create_connection(("127.0.0.1", self.port), 3)
        try:
            s.settimeout(wait + 9)              # the server waits up to ten seconds for a picture
            with s.makefile("rb") as f:
                f.read(12)
                s.sendall(b"RFB 003.003\n")     # in this version the server says at once whether there is a picture
                if struct.unpack(">I", f.read(4))[0] == 0:
                    raise GpuError(f.read(struct.unpack(">I", f.read(4))[0]).decode("utf-8", "replace"))
        except (OSError, struct.error) as e:
            s.close()
            raise GpuError("The VM's main screen does not answer.") from e
        except BaseException:
            s.close()
            raise
        return s

    def close(self):
        pass                                    # the first Virt Menu looks after the real one


# ------------------------------------------------ the icon in the VM

NAME = "Virt Menu"
ICON_HELPER = "2.8.0"                           # the first helper that can put the icon into its VM
SCRIPT, ENTRY, START, PICTURE = ("/usr/local/bin/virtmenu-window", "/usr/share/applications/virtmenu-window.desktop", "/etc/xdg/autostart/virtmenu-window.desktop",
                                 "/usr/share/icons/hicolor/scalable/apps/virtmenu-window.svg")
POWERSHELL = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"


def address(host, code="", port=PORT):
    """What the browser opens. The code stands behind the #, a part that browsers keep to themselves and never send to anybody."""
    return f"http://{host}:{port}/" + (f"#{code}" if code else "")


def linux_files(url, start):
    """{path: (contents, mode)} of the icon in a Linux VM. Chrome and its relatives can show the page as a window of its own, without tabs. Firefox can't,
    so it gets a new window."""
    script = f"""#!/bin/sh
# Opens Virt Menu, which runs on the computer that this VM is on. Virt Menu's page "On this VM's monitors" put this here and takes it away again.
for b in google-chrome google-chrome-stable chromium chromium-browser microsoft-edge brave-browser; do
    command -v "$b" >/dev/null && exec "$b" --app='{url}'
done
command -v firefox >/dev/null && exec firefox --new-window '{url}'
exec xdg-open '{url}'
"""
    entry = f"[Desktop Entry]\nType=Application\nName={NAME}\nComment=Start and switch the VMs of this computer\nExec={SCRIPT}\nIcon=virtmenu-window\nTerminal=false\nCategories=System;\n"
    return {SCRIPT: (script, "755"), ENTRY: (entry, "644"), **({START: (entry, "644")} if start else {})}


def windows_script(url, start):
    """The same for Windows: an icon on everybody's desktop, and one in the folder of what starts by itself. Edge is part of Windows 10 and 11. Without it, the
    icon leads to whatever browser there is."""
    return f"""$ErrorActionPreference = 'Stop'
$url = '{url}'
$desktop = [Environment]::GetFolderPath('CommonDesktopDirectory')
$startup = [Environment]::GetFolderPath('CommonStartup')
foreach ($f in $desktop, $startup) {{ Remove-Item -Force -ErrorAction SilentlyContinue "$f\\{NAME}.lnk", "$f\\{NAME}.url" }}
$edge = "${{env:ProgramFiles(x86)}}\\Microsoft\\Edge\\Application\\msedge.exe", "$env:ProgramFiles\\Microsoft\\Edge\\Application\\msedge.exe" | Where-Object {{ Test-Path $_ }} | Select-Object -First 1
$icon = "$env:ProgramFiles\\Virt Menu Helper\\virtmenu-helper.exe"
$shell = New-Object -ComObject WScript.Shell
foreach ($f in {'$desktop, $startup' if start else '@($desktop)'}) {{
    if ($edge) {{
        $l = $shell.CreateShortcut("$f\\{NAME}.lnk")
        $l.TargetPath = $edge
        $l.Arguments = "--app=$url"
        if (Test-Path $icon) {{ $l.IconLocation = "$icon,0" }}
    }} else {{
        $l = $shell.CreateShortcut("$f\\{NAME}.url")
        $l.TargetPath = $url
    }}
    $l.Save()
}}
"""


WINDOWS_AWAY = f"""foreach ($f in [Environment]::GetFolderPath('CommonDesktopDirectory'), [Environment]::GetFolderPath('CommonStartup')) {{
    Remove-Item -Force -ErrorAction SilentlyContinue "$f\\{NAME}.lnk", "$f\\{NAME}.url" }}
exit 0
"""


def _powershell(agent, script):
    """Run a script in Windows. It goes as one argument in PowerShell's own coding, so that no quotation mark in it can be misunderstood on the way."""
    code, out = agent.run(POWERSHELL, "-NoProfile", "-NonInteractive", "-EncodedCommand", base64.b64encode(script.encode("utf-16-le")).decode())
    if code:
        raise RuntimeError("Windows did not make the icon. " + out[-300:])


def put_icon(agent, url, start, helper=None):
    """Put the icon into a running VM. start: it also opens by itself when somebody signs in. Returns where the icon is, in words.

    The guest agent does it when the VM has one. Otherwise Virt Menu's own helper does, which is a lend.Guest, or None when that isn't there."""
    system = agent.system()
    if not system:
        if helper and helper.can & CAN_ICON:
            if not helper.icon(url, start):
                raise RuntimeError("The helper in the VM could not make the icon. Its log says why, see Debug report.")
            return "on the desktop in Windows, among the programs in Linux"
        raise RuntimeError(f"Virt Menu's helper in the VM does not do it yet: that takes version {ICON_HELPER}, which {ADD_HELPER} brings. The VM has no guest agent that could do it instead. "
                           "Or open the address by hand in the VM's browser.")
    if system[0] == "windows":
        _powershell(agent, windows_script(url, start))
        return "on the desktop"
    agent.run("/bin/mkdir", "-p", *sorted({os.path.dirname(p) for p in (SCRIPT, ENTRY, START, PICTURE)}))
    agent.run("/bin/rm", "-f", START)           # it may have been wanted before
    with open(os.path.join(PAGE, "virtmenu.svg"), encoding="utf-8") as f:
        files = {**linux_files(url, start), PICTURE: (f.read(), "644")}
    for path, (text, mode) in files.items():
        agent.write(text.encode(), path)
        code, out = agent.run("/bin/chmod", mode, path)
        if code:
            raise RuntimeError("The VM did not take the icon. " + out[-300:])
    return "among the programs"


def take_icon(agent, helper=None):
    """Take the icon out again. Returns False when nobody in the VM can do it. The helper is asked in any case, because it could have been the one that made it."""
    system, gone = agent.system(), bool(helper and helper.can & CAN_ICON and helper.icon(""))
    if not system:
        return gone
    if system[0] == "windows":
        _powershell(agent, WINDOWS_AWAY)
    else:
        agent.run("/bin/rm", "-f", SCRIPT, ENTRY, START, PICTURE)
    return True
