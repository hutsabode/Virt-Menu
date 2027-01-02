"""Talks to a MeshCentral server: the list of its computers, and the screen of one of them.

MeshCentral is a program for reaching computers from afar. An agent on every computer keeps a connection to the server, and whoever wants to see one
of them asks the server, too. So nothing has to be opened in the network of either side.

Two kinds of connection, both of them WebSockets with JSON text in them:
- control.ashx is open all the time. It gives the list of computers and says when one comes or goes. See Server.
- meshrelay.ashx is opened for each screen. The server ties it to the agent, which then sends the picture and gets the keys. See Screen.

What goes over them is not described anywhere, so this follows MeshCentral's own meshctrl.js and its web page (agent-desktop-0.0.2.js,
agent-redir-ws-0.1.1.js) in version 1.3.3. There is no GTK in this file: it calls back from its own threads, and the caller has to bring that to the
window's thread.

The sign-in: with the password once, and a code when the account has two steps. The server then makes a "login token", a name and password of its own
for this program, which can be taken back on the server at any time. Only that is kept, in the keyring. The person's own password never is, unless
the server gives no tokens.
"""
import base64
import hashlib
import json
import secrets
import socket
import ssl
import struct
import threading
import time
import urllib.parse

import websocket                                # python3-websocket

from .debug import log

AGENT = 1                                       # the bit of a computer's "conn" that says its agent is connected
DESKTOP = 1                                     # the bit of an agent's "caps" that says it can show a screen
PATIENCE = 20                                   # seconds for connecting and for an answer
ASK = 5                                         # seconds between two pings. They keep proxies from cutting a silent connection, and show that the other end is there
GONE = 20                                       # after so many seconds without a word, not even an answer to those pings, the connection is dead
FRESH = 120                                     # seconds after which the whole list is fetched again, in case that news about a change got lost
LATER = 300                                     # seconds until a sign-in that had worked and is refused now is tried again. Servers shut out who tries often
WAITS = (5, 10, 20, 40, 60)                     # seconds before connecting again, longer each time
MACS = (16, 29, 10005)                          # agent types that run on a Mac, see isMacNode() in MeshCentral's page
OFF, RESTART, SLEEP = 2, 3, 4                   # MeshCentral's numbers for these


class MeshError(Exception):
    """Something the person should read. The text says it in plain words."""


class SignIn(MeshError):
    """The server did not accept the sign-in. Asking again by itself would be wrong: MeshCentral shuts out an address after several failures."""


class NeedsCode(SignIn):
    """The account has a second step. ways: what the server can send a code with: email, sms, msg."""

    def __init__(self, ways=(), sent=""):
        super().__init__("This account needs a code as well.")
        self.ways, self.sent = tuple(ways), sent


class Unknown(MeshError):
    """Nobody vouches for the server's certificate, or it is not the one that the person accepted. mark: its fingerprint."""

    def __init__(self, mark, changed=False):
        super().__init__("The server's certificate has changed since you accepted it." if changed else "Nobody vouches for this server's certificate.")
        self.mark, self.changed = mark, changed


def address(text):
    """(the address in one form, the login key or ""). A person types "mesh.example.com", or copies the address of the web page with all that hangs
    on it. Some servers only answer when a login key is in the address (?key=…), so that is kept."""
    text = text.strip()
    if not text:
        raise MeshError("Type the server's address first.")
    parts = urllib.parse.urlsplit(text if "://" in text else "https://" + text)
    if parts.scheme not in ("https", "wss"):
        raise MeshError("MeshCentral is only reached with encryption. The address starts with https://.")
    try:
        host, port = parts.hostname, parts.port
    except ValueError:
        host = None
    if not host:
        raise MeshError("This is not an address. Example: mesh.example.com")
    folder = parts.path.strip("/")
    if folder.endswith((".ashx", ".htm", ".html")) or folder == "login":        # a page and no folder
        folder = folder.rpartition("/")[0]
    key = urllib.parse.parse_qs(parts.query).get("key", [""])[0]
    host = f"[{host}]" if ":" in host else host
    return f"https://{host}{f':{port}' if port and port != 443 else ''}/{folder + '/' if folder else ''}", key


def safe_line(url, mark=""):
    """An encrypted connection to the server, with its certificate checked and nothing sent yet. mark: the fingerprint of the certificate that the person accepted, or "" to
    ask the computer's own list of authorities."""
    parts = urllib.parse.urlsplit(url)
    host, port = parts.hostname, parts.port or 443
    if mark:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname, context.verify_mode = False, ssl.CERT_NONE     # compared below instead
    else:
        context = ssl.create_default_context()
    try:
        raw = socket.create_connection((host, port), timeout=PATIENCE)
    except socket.gaierror as e:
        raise MeshError(f"There is no computer named {host}, or this computer has no network.") from e
    except TimeoutError as e:
        raise MeshError(f"{host} does not answer on port {port}. Is it on, and does a firewall let this port through?") from e
    except OSError as e:
        raise MeshError(f"No connection to {host} on port {port}: {e.strerror or e}") from e
    try:
        try:
            safe = context.wrap_socket(raw, server_hostname=host)
        except ssl.SSLCertVerificationError as e:
            log.info("MeshCentral: the certificate of %s: %s", host, e.verify_message)
            raise Unknown(seen_mark(host, port)) from e
        except (ssl.SSLError, TimeoutError, ConnectionError) as e:
            raise MeshError(f"{host} answers on port {port}, but not with encryption. Is this the right port?") from e
        raw = safe
        if mark and (now := fingerprint(safe.getpeercert(True))) != mark:
            raise Unknown(now, changed=True)
        return safe
    except BaseException:
        raw.close()
        raise


def dial(url, page, query=None, mark="", headers=()):
    """Open a WebSocket to a page of the server. mark: see safe_line().

    The sign-in is in the very first message, so the certificate has to be checked before that. That is why the encrypted connection is made first
    and only then handed to the WebSocket library."""
    parts, safe = urllib.parse.urlsplit(url), safe_line(url, mark)
    host = parts.hostname
    try:
        safe.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)      # a key press must not wait for more to come
        where = f"wss://{parts.netloc}{parts.path}{page}" + (f"?{urllib.parse.urlencode(query)}" if query else "")
        try:
            return websocket.create_connection(where, socket=safe, header=list(headers), timeout=PATIENCE, suppress_origin=True)
        except websocket.WebSocketBadStatusException as e:
            raise MeshError(f"There is no MeshCentral at this address (the server answered {e.status_code}). Is the address complete?") from e
        except (websocket.WebSocketException, OSError) as e:
            raise MeshError(f"The server at {host} does not talk like MeshCentral. Is this the right address?") from e
    except BaseException:
        safe.close()
        raise


def fingerprint(der):
    """The SHA-256 of a certificate in the way that web browsers show it."""
    return ":".join(f"{b:02X}" for b in hashlib.sha256(der).digest())


def seen_mark(host, port):
    """The fingerprint of a certificate that could not be checked, so that the person can compare it. Nothing is sent."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
    try:
        with socket.create_connection((host, port), timeout=PATIENCE) as raw, context.wrap_socket(raw, server_hostname=host) as s:
            return fingerprint(s.getpeercert(True))
    except OSError as e:
        raise MeshError(f"No connection to {host} on port {port}: {e}") from e


def refused(said):
    """The exception for the server's "close" message."""
    why, what = said.get("cause"), said.get("msg")
    if what == "tokenrequired":
        return NeedsCode([w for w in ("email", "sms", "msg") if said.get(w + "2fa")], next((w for w in ("email", "sms", "msg") if said.get(w + "2fasent")), ""))
    if why == "banned":
        return SignIn("The server has shut out this computer for a while, after too many wrong sign-ins. Wait some minutes, then try again.")
    if what == "nokey":
        return SignIn("This server wants a login key in its address, like https://mesh.example.com/?key=… Whoever runs it knows it.")
    if what == "2farequired":
        return SignIn("This server wants every account to have a second step. Set it up on the server's web page first.")
    if why == "notools":
        return SignIn("The server lets this account use the web page only, and no other programs. Whoever runs it can change that.")
    if why == "emailvalidation":
        return SignIn("The server wants this account's email address confirmed first. Its web page does that.")
    if why == "noauth":
        return SignIn("The server did not accept this name and password.")
    return MeshError(f"The server closed the connection ({what or why or 'no reason given'}).")


def sign_in(url, key, mark, user, password, code=""):
    """An open control connection. It is signed in once the server has sent the first message that is not a refusal.
    code: for the second step, or **email**, **sms** or **msg** to have one sent. Returns (connection, the messages that came already)."""
    words = [user, password] + ([code] if code else [])
    head = "x-meshauth: " + ",".join(base64.b64encode(w.encode()).decode() for w in words)
    ws = dial(url, "control.ashx", {"key": key} if key else None, mark, [head])
    try:
        said = []
        while True:
            got = ws.recv()
            if not got:
                raise MeshError("The server closed the connection without a reason.")
            m = json.loads(got)
            if m.get("action") == "close":
                raise refused(m)
            said.append(m)
            if m.get("action") == "userinfo":   # the first message that only an accepted account gets
                return ws, said
    except (websocket.WebSocketException, OSError, ValueError) as e:
        ws.close()
        raise MeshError("The server stopped answering during the sign-in.") from e
    except BaseException:
        ws.close()
        raise


def own_token(ws, name):
    """Have the server make a login token for this program: (name, password), or None when the server gives none to this account."""
    ws.send(json.dumps({"action": "createLoginToken", "name": name, "expire": 0, "responseid": "virtmenu"}))
    until = time.monotonic() + PATIENCE
    try:
        while time.monotonic() < until:
            m = json.loads(ws.recv())
            if m.get("action") == "createLoginToken":
                if m.get("tokenUser") and m.get("tokenPass"):
                    return m["tokenUser"], m["tokenPass"]
                log.info("MeshCentral gives no login token: %s", m.get("result"))
                return None
    except (websocket.WebSocketException, OSError, ValueError):
        pass
    return None


def first_time(url, key, mark, user, password, code=""):
    """Sign in with what the person typed. Returns (name, password, whether they are a token of our own)."""
    ws, _said = sign_in(url, key, mark, user, password, code)
    try:
        token = None if user.startswith("~t:") else own_token(ws, f"virtual-virtman on {socket.gethostname()}")
    finally:
        ws.close()
    if token:
        return (*token, True)
    if code:
        # The account's password alone would not be enough the next time.
        raise MeshError("This server gives this account no login tokens, and with a second step virtual-virtman can't sign in by itself without one. Whoever runs the server can allow "
                        "them (passwordRequirements, loginTokens).")
    return user, password, user.startswith("~t:")


class Computer:
    """One computer of a server, as the lists need it."""

    def __init__(self, node, group="", last=0):
        """node: what the server says about it. group: the name of its device group. last: when its agent last came or went, in seconds, or 0 when the server doesn't know."""
        agent = node.get("agent") or {}
        self.id, self.name, self.group = node["_id"], node.get("name") or "(no name)", group
        self.system, self.kind, self.caps = node.get("osdesc") or "", agent.get("id"), agent.get("caps") or 0
        self.has_agent = bool(agent)
        self.host = (node.get("rname") or "").split(".")[0].lower()     # what the computer calls itself. The name above may be one that a person chose
        self.on = bool((node.get("conn") or 0) & AGENT)
        self.last = last

    @property
    def shows(self):
        """Whether its screen can be opened now."""
        return self.on and bool(self.caps & DESKTOP)

    @property
    def here(self):
        """Whether it is probably the computer that this runs on. Two can have the same name, so whoever needs to be sure has to look further."""
        return bool(self.host) and self.host == socket.gethostname().split(".")[0].lower()

    @property
    def mac(self):
        return self.kind in MACS

    def __eq__(self, other):
        return isinstance(other, Computer) and vars(self) == vars(other)

    __hash__ = None


class Server:
    """The lasting connection to one server, in a thread of its own. It connects again by itself when the network was gone, but not after the server
    refused the sign-in."""

    def __init__(self, url, key, mark, user, password, changed):
        """changed: called without arguments, from this thread, when there is news in computers or problem."""
        self.url, self.key, self.mark, self.user, self.password, self.changed = url, key, mark, user, password, changed
        self.computers, self.groups, self.kinds, self.nodes = [], {}, {}, {}      # kinds: {group: 2 for computers with an agent, or another number}
        self.last = {}                          # computer -> when its agent last came or went, in seconds
        self.problem, self.refused, self.connected, self.listed = "", None, False, False       # listed: the list came
        self.ws, self.over, self.wake = None, False, threading.Event()
        self.asked, self.lock = {}, threading.Lock()        # who waits for which answer
        self.account = ""                       # the server's own name for who is signed in. A token's name does not say it
        self.stale = 0.0                        # when to ask for the whole list again, 0 for never
        self.viewers, self.layouts = {}, {}     # {computer: [Screen]} of this program, see Screen.target(), and {computer: [(number, x, y, width, height)]} of its monitors, once told

    def start(self):
        threading.Thread(target=self.run, daemon=True, name="MeshCentral").start()
        return self

    def close(self):
        """End it. Waiting threads get told."""
        self.over = True
        self.wake.set()
        ws = self.ws
        if ws:
            try:
                ws.close(timeout=1)
            except (websocket.WebSocketException, OSError):
                pass

    def again(self):
        """Try now, without waiting for the rest of the pause."""
        self.wake.set()

    def run(self):
        """Connect, listen until it ends, wait, and once more."""
        tries = 0
        while not self.over:
            try:
                self.ws, said = sign_in(self.url, self.key, self.mark, self.user, self.password)
                log.info("MeshCentral: connected")
                self.problem, self.refused, self.connected, tries = "", None, True, 0
                self.send({"action": "meshes"})
                self.send({"action": "nodes"})
                self.send({"action": "lastconnects"})         # when each was there last. It tells an old entry from the computer that took its name
                for m in said:
                    self.heard(m)
                self.listen()
                self.problem = "The connection to the server was lost. virtual-virtman keeps trying."
            except (SignIn, Unknown) as e:
                self.refused, self.problem = e, str(e)
            except MeshError as e:
                self.problem = str(e)
            except Exception:                   # a message that nobody foresaw must not end the thread silently
                log.exception("MeshCentral")
                self.problem = "Something unexpected came from the server. The debug report has the details."
            finally:
                self.connected = False
                if self.ws:
                    try:
                        self.ws.close(timeout=1)
                    except (websocket.WebSocketException, OSError):
                        pass
                self.ws = None
                with self.lock:
                    waiting, self.asked = self.asked, {}
                for box in waiting.values():
                    box.append(None)
            if self.over:
                return
            log.info("MeshCentral: %s", self.problem)
            for c in self.nodes.values():       # nothing is known about them now
                c["conn"] = 0
            self.tell()
            if self.refused and not self.account:   # it never worked, so only the person can help
                return
            self.wake.wait(LATER if self.refused else WAITS[min(tries, len(WAITS) - 1)])
            self.wake.clear()
            tries += 1

    def listen(self):
        """Take messages until the connection ends. In the pauses, keep it awake and ask for the list again when something in it changed.

        A line can go dead without an end, for example when a router forgets it or this computer slept. Then the list would stay as it was, with computers that
        can't be opened and without new ones, so the server is asked often whether it is there."""
        ws, pinged, seen, full = self.ws, time.monotonic(), time.monotonic(), time.monotonic()
        ws.settimeout(1)
        while not self.over:
            try:
                got = ws.recv()
                if not got:
                    return
                seen = time.monotonic()
                self.heard(json.loads(got))
            except websocket.WebSocketTimeoutException:
                pass
            except ValueError:
                log.warning("MeshCentral: a message that is no JSON")
            except (websocket.WebSocketException, OSError) as e:
                log.info("MeshCentral: %s", e)
                return
            now = time.monotonic()
            if now - pinged > ASK:
                pinged = now
                self.send({"action": "ping"})
            if now - seen > GONE:               # pings get an answer, so the line is dead
                log.info("MeshCentral: the server has stopped answering")
                return
            if self.stale and now > self.stale or now - full > FRESH:
                self.stale, full = 0.0, now
                self.send({"action": "meshes"})
                self.send({"action": "nodes"})
                self.send({"action": "lastconnects"})         # when each was there last. It tells an old entry from the computer that took its name

    def send(self, message):
        """One message to the server. False when there is no connection. The library locks, so any thread may."""
        ws = self.ws
        try:
            if ws:
                ws.send(json.dumps(message))
                return True
        except (websocket.WebSocketException, OSError) as e:
            log.info("MeshCentral: could not send: %s", e)
        return False

    def ask(self, message, answer, wait=None, silence="The MeshCentral server did not answer."):
        """Send a message and wait for the answer with this action. silence: what to say when none comes. Not from the listening thread, which has to receive it."""
        box = []
        with self.lock:
            self.asked[answer] = box
        if not self.send(message):
            raise MeshError("There is no connection to the MeshCentral server now.")
        until = time.monotonic() + (PATIENCE if wait is None else wait)
        while not box and time.monotonic() < until:
            time.sleep(.01)
        if not box or box[0] is None:
            raise MeshError(silence)
        return box[0]

    def heard(self, m):
        """One message from the server."""
        what = m.get("action")
        with self.lock:                         # answers of an agent all have the action "msg", and their type tells them apart
            box = self.asked.pop(f"msg:{m.get('type')}" if what == "msg" else what, None)
        if box is not None:
            box.append(m)
        if what == "close":
            raise refused(m)
        if what == "ping":
            self.send({"action": "pong"})
        elif what == "userinfo":
            self.account = (m.get("userinfo") or {}).get("_id") or ""
        elif what == "meshes":
            self.groups = {g["_id"]: g.get("name") or "" for g in m.get("meshes") or () if "_id" in g}
            self.kinds = {g["_id"]: g.get("mtype") for g in m.get("meshes") or () if "_id" in g}
            self.tell()
        elif what == "nodes" and isinstance(m.get("nodes"), dict):
            self.listed = True
            self.nodes = {n["_id"]: dict(n, meshid=group) for group, nodes in m["nodes"].items() for n in nodes if "_id" in n}
            self.tell()
        elif what == "lastconnects" and isinstance(m.get("lastconnects"), dict):
            self.last = {node: at / 1000 for node, at in m["lastconnects"].items() if isinstance(at, (int, float))}
            self.tell()
        elif what == "event" and isinstance(m.get("event"), dict):
            self.event(m["event"])

    def event(self, e):
        """Something happened on the server. Coming and going is written down at once. After anything else about the computers, the whole list is
        fetched again a moment later, because many such events come together."""
        what = e.get("action")
        if what == "nodeconnect" and e.get("nodeid") in self.nodes:
            node = self.nodes[e["nodeid"]]
            node["conn"] = e.get("conn") or 0
            self.last = {**self.last, e["nodeid"]: time.time()}
            if node["conn"] & AGENT and not (node.get("agent") or {}).get("caps"):
                self.stale = time.monotonic() + 1       # it is here for the first time, and what it can do is not known yet
            self.tell()
        elif what in ("nodeconnect", "addnode", "removenode", "changenode", "nodemeshchange", "createmesh", "deletemesh", "meshchange", "devicesessions"):
            if what != "devicesessions":        # who looks at which screen. That changes nothing in the list
                self.stale = time.monotonic() + 1

    def tell(self):
        """Make the list new, and say so if it is different."""
        now = sorted((Computer(n, self.groups.get(n.get("meshid"), ""), self.last.get(n["_id"], 0)) for n in self.nodes.values()), key=lambda c: (c.group.lower(), c.name.lower(), c.id))
        state = (now, self.problem, self.connected)
        if state != getattr(self, "told", None):
            self.computers, self.told = now, state
            self.changed()

    def computer(self, node):
        return next((c for c in self.computers if c.id == node), None)

    def power(self, node, what):
        """Turn off, restart or put to sleep (OFF, RESTART, SLEEP), or "wake"."""
        if not self.send({"action": "wakedevices", "nodeids": [node]} if what == "wake" else {"action": "poweraction", "nodeids": [node], "actiontype": what}):
            raise MeshError("There is no connection to the MeshCentral server now.")

    def copied(self, node):
        """The text that was copied on that computer. Waits for the answer, so not from the window's thread. The agent stays silent when it finds none."""
        return self.ask({"action": "msg", "type": "getclip", "nodeid": node, "tag": 1}, "msg:getclip", 8,
                        "No text came. Either nothing is copied there, or its agent can't read it. On Linux it needs the program xclip there.").get("data") or ""

    def put_copied(self, node, text):
        """Text that can then be pasted on that computer."""
        self.ask({"action": "msg", "type": "setclip", "nodeid": node, "data": text}, "msg:setclip", 8,
                 "The agent did not take the text. On Linux it needs the program xclip there. “Type the copied text” works without it.")


# ------------------------------------------------ one screen

KEY, MOUSE, COMPRESSION, REFRESH, PAUSE, DISPLAYS, DISPLAY, CAD, UNICODE = 1, 2, 5, 6, 8, 11, 12, 10, 85      # what we send
PICTURE, COPY, SIZE, ALERT, PLACES, CURSOR = 3, 4, 7, 65, 82, 88                                             # what comes, besides DISPLAYS
JUMBO = 27                                      # wraps a message that is too long for its own 16-bit length
ALL = 65535                                     # the number that stands for all monitors in one picture


FIRST = -1                                      # stands for the computer's first monitor, as long as nobody knows its number


def jpeg_size(data):
    """(width, height) out of a JPEG picture's own header, or None. Decoding it takes far longer, and a part of the picture that nobody sees is not worth that."""
    at = 2
    while at + 9 <= len(data) and data[at] == 0xff:
        kind, long = data[at + 1], struct.unpack_from(">H", data, at + 2)[0]
        if 0xc0 <= kind <= 0xcf and kind not in (0xc4, 0xc8, 0xcc):
            high, wide = struct.unpack_from(">HH", data, at + 5)
            return wide, high
        at += 2 + long
    return None


def command(what, body=b""):
    """A message to the agent: what it is, its whole length, and its contents."""
    return struct.pack(">HH", what, 4 + len(body)) + body


class Parts:
    """Cuts what comes from the agent into messages. One can be spread over several packets, and the agent fills packets up with zeros."""

    def __init__(self):
        self.rest = b""

    def feed(self, data):
        """Yield (number, contents) for each complete message."""
        data = self.rest + data
        self.rest = b""
        if len(data) < 4:
            self.rest = data
            return
        what, size, skip = *struct.unpack_from(">HH", data), 0
        if what == JUMBO and size == 8:
            if len(data) < 12:
                self.rest = data
                return
            size, what, skip = int.from_bytes(data[4:8], "big"), struct.unpack_from(">H", data, 8)[0], 8
        if size < 4:
            log.warning("MeshCentral: a message of length %d from the agent", size)
            return
        if len(data) - skip < size:
            self.rest = data
            return
        yield what, data[skip + 4:skip + size]


class Silent(MeshError):
    """The agent does not answer, or stopped without a goodbye, as when its computer was reset, lost its network or went to sleep. It can come back."""


class Screen:
    """The screen of one computer: a thread that receives, and functions that send keys and the mouse.

    heard: called from the thread with (what, details): ("size", (w, h)), ("tile", (x, y, jpeg)), ("copy", six numbers), ("displays", ([numbers], the
    one that shows)), ("places", {number: (x, y, width, height)}) of these monitors in the picture of all, ("cursor", number), ("say", text or ""), ("end", why), and ("lost", why) in place of that when the agent only fell silent."""

    def __init__(self, server, node, heard, quality=60, pause=50, display=None):
        """quality: of the JPEG pictures, in percent. pause: milliseconds between two pictures. display: the monitor to show, ALL, FIRST, or None for the agent's
        own choice.

        An agent has one picture for all who look at its computer, so choosing a monitor there chooses it for everybody. When two displays of this program want different ones, it is told
        to send all of them in one picture, and each display cuts out its own, see _part()."""
        self.every, self.now, self.places, self.full = [], None, {}, None       # the agent's monitors, the one that it sends, where they stand, and the size of its picture
        self.part, self.told = None, None       # what is cut out of it: x, y, width, height, or None for the whole, and the size that was told last
        self.asked = float("-inf")              # when the agent was asked for another monitor last
        self.server, self.node, self.heard, self.quality, self.pause, self.display = server, node, heard, quality, pause, display
        self.ws, self.over, self.live, self.said = None, False, False, ""
        self.sized = 0                          # when the agent said how large the screen is. 0 before that, None once a picture has come
        self.dark = False                       # the person was told that no picture comes
        self.began, self.pictured = time.monotonic(), False     # when it was asked for, and whether a picture has come, both for the log

    def start(self):
        threading.Thread(target=self.run, daemon=True, name="MeshCentral screen").start()
        return self

    def note(self, text):
        """A step for the log. Between a click and a picture there are the server, the agent and sometimes a person who has to agree, and a black screen doesn't tell which one is missing."""
        c = self.server and self.server.computer(self.node)
        log.info("MeshCentral: the screen of %s: %s, after %.1f s", c.name if c else "a computer", text, time.monotonic() - self.began)

    def run(self):
        """Have the server connect us with the agent, then receive until it ends."""
        why, how = "", "end"
        self._viewers().append(self)
        try:
            self.note("connecting")
            self.join()
            self.note("the server has asked its agent")
            self.receive()
            if not (self.live or self.over or self.said):      # the server gave up waiting. An agent that has just started is there before it can do this
                raise Silent("The agent on this computer does not answer.")
            why = "" if self.over else self.said or "The connection to this computer ended."
        except MeshError as e:
            why, how = str(e), "lost" if isinstance(e, Silent) else "end"
        except Exception:
            log.exception("A screen through MeshCentral")
            why = "Something unexpected came from this computer. The debug report has the details."
        self.live = False
        self._leave()
        self.note("closed here" if self.over else f"ended: {why}")
        if not self.over:
            self.heard(how, why)

    def reaches(self):
        """Whether the agent can be reached now. The server may still take one for connected that is gone. Not from the window's thread, because it waits.
        The agent is not told what the connection is for, so it shows nothing and tells nobody."""
        try:
            self.join(5)                        # 5: files. It does nothing before it is asked for one
            self.ws.settimeout(PATIENCE / 2)
            return self.ws.recv() in ("c", "cr", b"c", b"cr")
        except (MeshError, websocket.WebSocketException, OSError):
            return False
        finally:
            self.close()

    def join(self, use=2):
        """Both ends call the server with the same made-up number, which is how it knows that they belong together. use: 2 is the screen."""
        s, number = self.server, secrets.token_hex(8)
        cookies = s.ask({"action": "authcookie"}, "authcookie")
        query = {"browser": 1, "p": use, "nodeid": self.node, "id": number, "auth": cookies["cookie"], **({"key": s.key} if s.key else {})}
        self.ws = dial(s.url, "meshrelay.ashx", query, s.mark)
        if self.over:                           # closed while this was going on
            self.ws.close()
            return
        folder = urllib.parse.urlsplit(s.url).path      # "*" is the server as the agent knows it
        s.send({"action": "msg", "type": "tunnel", "nodeid": self.node, "usage": use,
                "value": f"*{folder}meshrelay.ashx?p={use}&nodeid={self.node}&id={number}&rauth={cookies['rcookie']}"})

    def receive(self):
        """First the server's word that the agent is there, then its messages.

        An agent whose computer is reset can't say goodbye, and the server keeps our end open. So the last picture would stay there for ever, and it is black
        when the screen went dark first. That is why a silent agent is asked for a sign of life. Only one that has answered before is given up when it
        does not, because an older agent may not know the question, and a screen on which nothing moves is silent, too."""
        parts, began, pinged, answers = Parts(), time.monotonic(), float("-inf"), False        # the first question goes out at once
        last = began                            # when anything came
        self.ws.settimeout(2)
        while not self.over:
            now = time.monotonic()              # not only in pauses: a blinking cursor is enough for there to be none
            if self.live and now - pinged > ASK:
                pinged = now
                self.post(json.dumps({"ctrlChannel": "102938", "type": "rtt", "time": int(time.time() * 1000)}))
            try:
                kind, data = self.ws.recv_data()
            except websocket.WebSocketTimeoutException:
                now = time.monotonic()
                if not self.live and now - began > 2 * PATIENCE and not self.said:       # said: the person there is being asked
                    raise Silent("The agent on this computer does not answer.") from None
                if self.live and answers and now - last > GONE:
                    raise Silent("This computer has stopped answering.") from None
                self.look_dark(now)
                continue
            except (websocket.WebSocketException, OSError):
                return
            if kind == websocket.ABNF.OPCODE_CLOSE:
                return
            last = time.monotonic()
            answers = answers or kind == websocket.ABNF.OPCODE_TEXT and b'"rtt"' in data
            if not self.live:
                if data in (b"c", b"cr"):       # cr: the server records the session
                    self.live = True
                    self.note("its agent is there")
                    self.post("2")              # what we want: 2 is the screen
                    if data == b"cr":
                        self.heard("say", "The server records this session.")
                    continue
                if kind == websocket.ABNF.OPCODE_TEXT:
                    self.control(data)
                continue
            if kind == websocket.ABNF.OPCODE_TEXT:
                self.control(data)
            else:
                for what, body in parts.feed(data):
                    self.message(what, body)

    def look_dark(self, now):
        """The agent is there but sends no picture, as it does while the other screen is asleep. Ask for one again, and tell the person why it is black."""
        if self.live and self.sized and now - self.sized > 3:
            self.sized = now
            self.refresh()
            if not self.dark and not self.said:
                self.dark = True
                self.note("no picture comes, so its screen may be asleep")
                self.heard("say", "No picture comes from this computer. Its screen may be asleep. A key or a click can wake it.")

    def control(self, data):
        """Text beside the picture: notes for the person, for example that somebody at the other computer has to agree first."""
        try:
            m = json.loads(data)
        except ValueError:
            return
        if not isinstance(m, dict):
            return
        if m.get("action") == "close":
            raise refused(m)
        if m.get("type") == "console":
            self.said = m.get("msg") or ""
            self.note(f"it says: {self.said or 'nothing any more'}")
            self.heard("say", self.said)
        elif m.get("type") == "ping":
            self.post(json.dumps({"ctrlChannel": "102938", "type": "pong"}))

    def message(self, what, b):
        """One message of the agent. Unknown ones are left alone, because newer agents may send more."""
        if what == PICTURE and len(b) > 4:
            self.sized = None                   # from now on it is not looked for any more
            if not self.pictured:
                self.pictured = True
                self.note("the first part of its picture is here")
            if self.dark:
                self.dark = False
                self.heard("say", self.said)
            (x, y), part = struct.unpack_from(">HH", b), self.part
            if part:                            # only what lies in it, counted from its corner. The surface that it is painted on cuts off the rest
                size = jpeg_size(b[4:]) or part[2:]
                if x >= part[0] + part[2] or y >= part[1] + part[3] or x + size[0] <= part[0] or y + size[1] <= part[1]:
                    return
                x, y = x - part[0], y - part[1]
            self.heard("tile", (x, y, b[4:]))
        elif what == COPY and len(b) >= 12:
            from_x, from_y, x, y, w, h = struct.unpack_from(">6H", b)
            if part := self.part:
                left, top = part[:2]
                if min(from_x, x) < left or min(from_y, y) < top or max(from_x, x) + w > left + part[2] or max(from_y, y) + h > top + part[3]:
                    self.refresh()              # it comes from outside of what is known here, so the picture has to come anew
                    return
                from_x, from_y, x, y = from_x - left, from_y - top, x - left, y - top
            self.heard("copy", (from_x, from_y, x, y, w, h))
        elif what == SIZE and len(b) >= 4:
            self.full, self.told = struct.unpack_from(">HH", b), None
            self._settle()
            if self.sized == 0:
                self.sized = time.monotonic()
            self.set_picture()
            self.post(command(PAUSE, b"\0"))    # it waits for this before it sends the first picture
            self.post(command(DISPLAYS))
        elif what == DISPLAYS and len(b) >= 2:
            n = struct.unpack_from(">H", b)[0]
            if len(b) >= 2 + 2 * n + 2:
                self.every, self.now = list(struct.unpack_from(f">{n}H", b, 2)), struct.unpack_from(">H", b, 2 + 2 * n)[0]
                self._learned()
                self._settle()
                self.heard("displays", (self.every, self.wish() if self.part else self.now))
                self.agree()                    # the one that the person had before
        elif what == DISPLAY and len(b) >= 2:   # the agent changed to this one, for whoever asked for it
            self.now = struct.unpack_from(">H", b)[0]
            self._settle()
        elif what == PLACES and len(b) % 10 == 0:
            self.places = {n: at for n, *at in struct.iter_unpack(">5H", b)}
            self._learned()
            self._settle()
            self.heard("places", self.places)
        elif what == CURSOR and b:
            self.heard("cursor", b[0])
        elif what == ALERT and b[:1] not in (b".", b""):
            self.said = b.rstrip(b"\0").decode("utf-8", "replace")
            self.note(f"it says: {self.said}")
            self.heard("say", self.said)

    # -- which of its monitors --------------------------------------------

    def _viewers(self):
        """The displays of this program that look at the same computer, this one included while it is open."""
        return self.server.viewers.setdefault(self.node, []) if self.server else [self]

    def _leave(self):
        """This display goes. Those that stay may have less to share now, for example one monitor only."""
        others = self._viewers()
        if self.server and self in others:
            others.remove(self)
            if others:
                others[0].agree(True)

    def wish(self):
        """The number that this display wants from the agent, ALL, or None when it takes what comes."""
        if self.display == FIRST:
            real = [n for n in self.every if n != ALL]
            return real[0] if len(real) > 1 else None
        return self.display if self.display in self.every else None

    def target(self):
        """What the agent should send so that every display of this program gets its own."""
        wishes = {w for s in list(self._viewers()) if (w := s.wish()) is not None}
        return next(iter(wishes)) if len(wishes) == 1 else ALL if wishes and ALL in self.every else None

    def agree(self, at_once=False):
        """Ask the agent for it. at_once: something changed here. Otherwise not too often, because another program can want another monitor, and the two would take turns without an end."""
        want, now = self.target(), time.monotonic()
        if want is not None and want != self.now and (at_once or now - self.asked > 5):
            self.asked = now
            self.post(command(DISPLAY, struct.pack(">H", want)))

    def _part(self):
        """Where the monitor that this display wants is in a picture of all: x, y, width, height. None: the picture is taken as it comes."""
        want = self.wish()
        if self.now != ALL or want in (None, ALL) or want not in self.places or not self.full or len(self.places) < 2:
            return None
        signed = {n: [v - 65536 if v > 32767 else v for v in at[:2]] + at[2:] for n, at in self.places.items()}         # left of the main one, Windows counts below zero
        left, top = min(p[0] for p in signed.values()), min(p[1] for p in signed.values())
        wide, high = max(p[0] + p[2] for p in signed.values()) - left, max(p[1] + p[3] for p in signed.values()) - top
        if not wide or not high or abs(self.full[0] * high - self.full[1] * wide) > 0.01 * self.full[0] * high:
            return None                         # not a picture of all, although the agent said so a moment ago
        x, y, w, h = signed[want]
        by, down = self.full[0] / wide, self.full[1] / high
        return round((x - left) * by), round((y - top) * down), round(w * by), round(h * down)

    def _settle(self):
        """Any of the agent's messages about its monitors can change what this display shows of its picture."""
        if not self.full:
            return
        before, self.part = self.part, self._part()
        size = self.part[2:] if self.part else self.full
        if size != self.told:
            self.told = size
            self.heard("size", size)
        if before != self.part:
            self.refresh()                      # what came until now was cut out elsewhere

    def _learned(self):
        """Keep how the monitors stand, so that each can be offered by itself later without connecting, see WallPages.mesh_screens()."""
        if self.server and self.every:
            self.server.layouts[self.node] = [(n, *self.places.get(n, (0, 0, 0, 0))) for n in self.every if n != ALL]

    # -- what we send ----------------------------------------------------

    def post(self, data):
        """To the agent: bytes as they are, text as text. Nothing happens without a connection."""
        ws = self.ws
        try:
            if ws and self.live and not self.over:
                ws.send(data) if isinstance(data, str) else ws.send_binary(data)
        except (websocket.WebSocketException, OSError):
            pass                                # the receiving thread notices it, too, and says so

    def set_picture(self, quality=None, pause=None):
        """How the picture comes: always JPEG, which every agent can make."""
        self.quality, self.pause = quality or self.quality, pause or self.pause
        self.post(command(COMPRESSION, struct.pack(">BBHH", 1, self.quality, 1024, self.pause)))        # 1024: the full size

    def refresh(self):
        self.post(command(REFRESH))

    def show(self, display):
        """Another monitor of that computer, or ALL."""
        self.display = display
        self.agree(True)
        self._settle()

    def key(self, code, down, extended=False):
        """A key by its Windows number. Agents on Linux and Mac translate it."""
        self.post(command(KEY, bytes([(4 if down else 3) if extended else (0 if down else 1), code])))

    def text(self, letters):
        """Characters, whatever keyboard layout the other computer has."""
        for unit in struct.iter_unpack(">H", letters.encode("utf-16-be")):
            self.post(command(UNICODE, struct.pack(">BH", 0, *unit)) )
            self.post(command(UNICODE, struct.pack(">BH", 1, *unit)))

    def ctrl_alt_del(self):
        """A message of its own, because Windows takes these keys only from a service."""
        self.post(command(CAD))

    def mouse(self, x, y, button=0, down=False, wheel=0, double=False):
        """Move, press, release or scroll. button: 1 left, 2 middle, 3 right."""
        if self.part:
            x, y = x + self.part[0], y + self.part[1]
        what = 0x88 if double else {0: 0, 1: 2, 2: 0x20, 3: 8}[button] * (1 if down else 2)
        self.post(command(MOUSE, struct.pack(">BBHH", 0, what, x, y) + (struct.pack(">h", wheel) if wheel else b"")))

    def close(self):
        """End it. In a thread, because saying goodbye can take a moment."""
        self.post('{"ctrlChannel":"102938","type":"close"}')
        self.over = True
        self._leave()
        ws = self.ws
        if ws:
            def bye():
                try:
                    ws.close(timeout=1)
                except (websocket.WebSocketException, OSError):
                    pass
            threading.Thread(target=bye, daemon=True).start()
