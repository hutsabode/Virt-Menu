"""Sharing devices with the other PCs that run Patchwire, on Windows or Linux.

This is peers.py of Patchwire 2.2.0 (MIT licence), by the same person as virtual-virtman. It is kept as it is there, so that a newer one can take its place:
only the name in the messages, the three lines that load the settings folder, and PipeWriter where it is closed while it writes, are different. sound_keeper.py runs it. virtual-virtman and Patchwire use the same settings file, so the
password and the name of this computer are typed once.

Every PC announces itself on the LAN; the devices it shares then appear on the
others as ordinary PipeWire devices, so any program can use them.  Protocol: see
PROTOCOL.md (48 kHz float, 10 ms blocks, TCP and UDP port 47800).

This runs as its own process (`python3 -m patchwire.peers`), so a busy window
never disturbs the sound.  The window writes settings to peers.json and sends
"reload"; this process prints one JSON line whenever its status changes.
A remote microphone is only opened while a program here is recording from it.
"""
from __future__ import annotations

import asyncio
import errno
import fcntl
import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import signal
import socket
import struct
import subprocess
import sys
import time

from pathlib import Path

import numpy as np

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "patchwire"      # Patchwire's own folder, see above

PROTO, PORT, GROUP = 1, 47800, "239.255.77.80"
RATE, BLOCK = 48000, 480
MAX_FRAME, MAX_CH, MAX_STREAMS, MAX_GUESTS = 1 << 20, 32, 64, 32
TIMEOUT = 8
PREFIX = "patchwire.peer."
FILE = CONFIG_DIR / "peers.json"
BAD_PASSWORD = "Different password: set the same one on both PCs"

DEFAULTS = {"uid": "", "name": "", "share": False, "share_out": True, "share_in": True, "share_mon": False,
            "use": True, "password": "", "port": PORT, "manual": [], "unshared": [], "latency": 60}

POS = {"mono": "MONO", "front-left": "FL", "front-right": "FR", "front-center": "FC", "lfe": "LFE",
       "rear-left": "RL", "rear-right": "RR", "side-left": "SL", "side-right": "SR", "rear-center": "RC"}


def load() -> dict:
    c = json.loads(json.dumps(DEFAULTS))
    try:
        c.update(json.loads(FILE.read_text()))
    except (OSError, ValueError):
        pass
    if not c["uid"] or not c["name"]:
        c["uid"] = c["uid"] or secrets.token_hex(8)
        c["name"] = c["name"] or socket.gethostname()
        save(c)
    return c


def save(c: dict):
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)    # it holds the password
    with os.fdopen(fd, "w") as f:
        json.dump(c, f, indent=2)
    tmp.replace(FILE)


# ---------------------------------------------------------------- sound buffer

def _table(taps=32, phases=256):
    x = np.arange(taps)[None, :] - (taps // 2 - 1) - np.arange(phases + 1)[:, None] / phases
    w = np.clip(1 - (x / (taps / 2)) ** 2, 0, None)
    c = np.sinc(x * 0.96) * np.i0(7 * np.sqrt(w)) * (np.abs(x) < taps / 2)
    return (c / c.sum(1, keepdims=True)).astype(np.float32)


class Buffer:
    """Smooths network jitter, and resamples very slightly so that two PCs' clocks
    never drift apart.  The same design as dsp.rs in the Windows version."""
    TAPS = 32
    TABLE = None

    def __init__(self, ch: int, ms: int):
        if Buffer.TABLE is None:
            Buffer.TABLE = _table()
        self.ch = ch
        self.base = self.target = min(max(ms, 10), 400) * RATE / 1000
        self.data = np.zeros((self.TAPS, ch), np.float32)    # history + unread frames
        self.frac, self.avg = 0.0, self.target
        self.primed = self.ever = False
        self.dry = 0
        self.glitches = 0
        self.fade = True

    def fill(self):
        return len(self.data) - self.TAPS // 2

    def push(self, raw: bytes):
        n = len(raw) // (4 * self.ch) * self.ch
        x = np.frombuffer(raw, "<f4", n).reshape(-1, self.ch)
        self.data = np.concatenate([self.data, np.clip(np.nan_to_num(x), -4, 4)])
        if len(self.data) > RATE:
            self.skip_to(self.target)

    def skip_to(self, fill):
        drop = int(self.fill() - fill)
        if drop > 0:
            self.data = self.data[drop:]
            self.avg, self.fade = fill, True

    def pull(self, n=BLOCK) -> np.ndarray:
        half = self.TAPS // 2
        silence = np.zeros((n, self.ch), np.float32)
        if not self.primed:
            if self.fill() < self.target:
                self.dry += n
                return silence
            if self.ever and self.dry < RATE / 4:       # ran dry only briefly: jitter
                self.glitches += 1
                self.target = min(self.target + RATE * 0.01, max(self.base * 4, RATE * 0.16), RATE * 0.4)
            self.skip_to(self.target)
            self.primed = self.ever = self.fade = True
            self.avg, self.frac = self.target, 0.0
        else:
            self.avg += (self.fill() - self.avg) * min(n / RATE / 0.5, 1)
            if self.fill() > self.target * 2 + RATE * 0.1 or self.avg > self.target + RATE * 0.04:
                self.skip_to(self.target)
        step = 1 + min(max((self.avg - self.target) * 2e-6, -0.005), 0.005)
        pos = self.frac + step * np.arange(n + 1)
        whole = pos.astype(np.int64)
        if whole[-1] + self.TAPS > len(self.data):
            self.primed, self.dry = False, n
            left = self.data[half - 1:][:n]
            out = silence
            out[:len(left)] = left * np.linspace(1, 0, len(left), dtype=np.float32)[:, None]
            self.data = np.concatenate([np.zeros((self.TAPS - 1, self.ch), np.float32), self.data[-1:]])
            return out
        ph = (pos[:-1] - whole[:-1]) * 256
        p = ph.astype(np.int64)
        t = (ph - p).astype(np.float32)[:, None]
        k = self.TABLE[p] * (1 - t) + self.TABLE[p + 1] * t
        view = np.lib.stride_tricks.sliding_window_view(self.data, self.TAPS, axis=0)[whole[:-1]]
        out = np.einsum("nct,nt->nc", view, k)
        if self.fade:
            m = min(n, 240)
            out[:m] *= np.linspace(0, 1, m, dtype=np.float32)[:, None]
            self.fade = False
        self.data = self.data[whole[-1]:]
        self.frac = float(pos[-1] - whole[-1])
        return out


# ------------------------------------------------------------------- messages

def frame(kind: int, body: bytes) -> bytes:
    return struct.pack("<IB", len(body) + 1, kind) + body


def msg(**kw) -> bytes:
    return frame(0, json.dumps(kw).encode())


async def read_frame(r: asyncio.StreamReader, limit=MAX_FRAME):
    n, kind = struct.unpack("<IB", await asyncio.wait_for(r.readexactly(5), TIMEOUT))
    if not 0 < n <= limit:
        raise ConnectionError("not a Spaghetti Patch connection")
    return kind, await asyncio.wait_for(r.readexactly(n - 1), TIMEOUT)


async def read_json(r) -> dict:
    kind, b = await read_frame(r, 65536)
    v = json.loads(b) if kind == 0 else None
    if not isinstance(v, dict):
        raise ConnectionError("unexpected data")
    return v


def proof(password: str, role: str, a: str, b: str) -> str:
    return hmac.new(password.encode(), f"patchwire1|{role}|{a}|{b}".encode(), hashlib.sha256).hexdigest()


def text(v, limit=64) -> str:
    return "".join(c for c in v if c.isprintable())[:limit] if isinstance(v, str) else ""


def is_local(ip: str) -> bool:
    """Only the local network or a private VPN, never the internet."""
    try:
        a = ipaddress.ip_address(ip.split("%")[0])
    except ValueError:
        return False
    a = getattr(a, "ipv4_mapped", None) or a
    nets = (["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "127.0.0.0/8", "100.64.0.0/10"]
            if a.version == 4 else ["::1/128", "fc00::/7", "fe80::/10"])
    return any(a in ipaddress.ip_network(n) for n in nets)


def split_host(t: str):
    host, sep, port = t.strip().rpartition(":")
    return (host, int(port)) if sep and port.isdigit() else (t.strip(), PORT)


def small_pipe(size=4096):
    """A pipe that holds only a few milliseconds, to keep the delay short."""
    r, w = os.pipe()
    for fd in (r, w):
        try:
            fcntl.fcntl(fd, 1031, size)       # F_SETPIPE_SZ
        except OSError:
            pass
    return r, w


def stop(proc):
    if proc and proc.returncode is None:
        try:
            proc.terminate()
        except ProcessLookupError:
            pass


class PipeWriter:
    """Writes to a process's stdin at the speed the process takes it."""

    def __init__(self, fd):
        self.fd = fd
        os.set_blocking(fd, False)

    async def write(self, b: bytes):
        loop = asyncio.get_running_loop()
        b = memoryview(b)
        while b:
            try:
                b = b[os.write(self.fd, b):]
            except BlockingIOError:
                ready = loop.create_future()
                loop.add_writer(self.fd, lambda: ready.done() or ready.set_result(None))
                try:
                    await ready
                finally:
                    if self.fd is not None:         # virtual-virtman: close() can come while this waits
                        loop.remove_writer(self.fd)

    def close(self):
        if self.fd is not None:
            # virtual-virtman: the loop has to forget the number first, because the next file that is opened gets the same one
            try:
                asyncio.get_running_loop().remove_writer(self.fd)
            except RuntimeError:                    # the loop has ended already
                pass
            os.close(self.fd)
            self.fd = None


# ------------------------------------------------------------ this PC's devices

def _pactl(kind):
    r = subprocess.run(["pactl", "-f", "json", "list", kind], capture_output=True, text=True, timeout=5,
                       env={**os.environ, "LC_ALL": "C.UTF-8"})
    return json.loads(r.stdout or "[]")


def local_devices(cfg) -> list:
    """What this PC offers: [{key, name, dir, ch, pos}]."""
    out = []
    if not cfg["share"]:
        return out
    try:
        both = [("play", d) for d in _pactl("sinks")] + [("capture", d) for d in _pactl("sources")]
    except (OSError, ValueError, subprocess.SubprocessError):
        return out
    for dir_, d in both:
        name, props = d.get("name", ""), d.get("properties") or {}
        if (name.startswith(PREFIX) or name in cfg["unshared"] or str(props.get("node.network")) == "true"
                or name == "auto_null" or d.get("monitor_source") and dir_ == "capture"
                or props.get("device.class") == "monitor"):
            continue        # never pass on another PC's device, or a monitor as a microphone
        pos = [POS.get(p.strip(), "CH%d" % (i + 1)) for i, p in enumerate(d.get("channel_map", "").split(",")) if p.strip()]
        if not 0 < len(pos) <= MAX_CH:
            continue
        e = {"key": name, "name": text(d.get("description") or name, 128), "ch": len(pos), "pos": pos}
        if dir_ == "play":
            if cfg["share_out"]:
                out.append({**e, "dir": "play"})
            if cfg["share_mon"]:
                out.append({**e, "dir": "monitor"})
        elif cfg["share_in"]:
            out.append({**e, "dir": "capture"})
    return out


# ------------------------------------------------------- a remote device, here

class RemoteDevice:
    """One device of another PC, shown here as a PipeWire sink or source."""

    def __init__(self, session, dev):
        self.s, self.dev = session, dev
        self.play = dev["dir"] == "play"
        self.id = None              # stream number while open
        self.buf = None
        self.proc = None
        self.task = asyncio.create_task(self.run())

    def args(self):
        d = self.dev
        what = f"Playing on {d['name']}" if d["dir"] == "monitor" else d["name"]
        tag = hashlib.sha256(f"{d['dir']}:{d['key']}".encode()).hexdigest()[:10]
        props = {"media.class": "Audio/Sink" if self.play else "Audio/Source",
                 "node.name": f"{PREFIX}{self.s.uid}.{tag}", "node.description": f"{what} on {self.s.name}",
                 "media.name": what, "node.network": True, "node.virtual": True, "priority.session": -1000,   # never chosen as the default by itself
                 "priority.driver": 1}
        pos = d["pos"] if all(p in POS.values() for p in d["pos"]) else [f"AUX{i}" for i in range(d["ch"])]
        return ["pw-cat", "--record" if self.play else "--playback", "--raw", "--rate", str(RATE), "--channels", str(d["ch"]),
                "--channel-map", ",".join(pos), "--format", "f32", "--latency", "10ms",
                "-P", json.dumps(props), "-"]

    async def run(self):
        try:
            while True:
                try:
                    await (self.run_sink() if self.play else self.run_source())
                except OSError as e:
                    self.s.p.log(f"{self.dev['name']}: {e}")
                self.close()
                await asyncio.sleep(3)
        finally:
            self.close()
            stop(self.proc)

    def open(self):
        self.id = self.s.p.number()
        self.buf = Buffer(self.dev["ch"], self.s.p.cfg["latency"])
        self.s.streams[self.id] = self
        self.s.send(msg(t="open", id=self.id, key=self.dev["key"], dir=self.dev["dir"], ch=self.dev["ch"]))
        self.s.p.changed()

    def close(self):
        if self.id is not None:
            self.s.streams.pop(self.id, None)
            self.s.send(msg(t="close", id=self.id))
            self.id = None
            self.s.p.changed()

    async def run_sink(self):
        """PipeWire only runs this while something plays into it."""
        r, w = small_pipe(16384)
        try:
            self.proc = await asyncio.create_subprocess_exec(*self.args(), stdout=w, stdin=subprocess.DEVNULL,
                                                             stderr=subprocess.DEVNULL)
        finally:
            os.close(w)
        reader = asyncio.StreamReader()
        tr, _ = await asyncio.get_running_loop().connect_read_pipe(
            lambda: asyncio.StreamReaderProtocol(reader), os.fdopen(r, "rb"))
        size = BLOCK * self.dev["ch"] * 4
        try:
            while True:
                try:
                    block = await asyncio.wait_for(reader.readexactly(size), 3 if self.id is not None else None)
                except asyncio.TimeoutError:
                    self.close()
                    continue
                except asyncio.IncompleteReadError:
                    raise OSError("the virtual device stopped") from None
                if self.id is None:
                    self.open()
                self.s.send_audio(self.id, block)
        finally:
            tr.close()
            stop(self.proc)

    async def run_source(self):
        """The pipe only drains while a program records from the device."""
        r, w = small_pipe()
        out = PipeWriter(w)
        try:
            self.proc = await asyncio.create_subprocess_exec(*self.args(), stdin=r, stdout=subprocess.DEVNULL,
                                                             stderr=subprocess.DEVNULL)
        finally:
            os.close(r)
        silence = bytes(BLOCK * self.dev["ch"] * 4)
        taken = 0
        try:
            while True:
                b = self.buf.pull().astype("<f4").tobytes() if self.id is not None else silence
                write = asyncio.ensure_future(out.write(b))
                try:
                    done, _ = await asyncio.wait([write], timeout=3)
                    if not done:                    # nobody is listening any more
                        self.close()
                        taken = 0
                        await write
                    elif write.exception():
                        raise OSError("the virtual device stopped")
                finally:
                    write.cancel()
                taken += 1
                if self.id is None and taken > 12:  # more than the pipe holds: somebody is
                    self.open()
        finally:
            out.close()
            stop(self.proc)

    def cancel(self):
        self.task.cancel()


class Session:
    """Our connection to one other PC, to use its devices."""

    def __init__(self, p, target, uid="", name=""):
        self.p, self.target, self.uid, self.name = p, target, uid, name or target
        self.status, self.up, self.os = "Connecting…", False, ""
        self.seen = time.monotonic()
        self.w = None
        self.streams, self.devices = {}, {}
        self.wake = asyncio.Event()
        self.task = asyncio.create_task(self.run())

    def send(self, b):
        if self.w and not self.w.is_closing():
            self.w.write(b)

    def send_audio(self, sid, block):
        # A long queue means the network is stalled; late sound is useless, so drop it.
        if self.w and self.w.transport.get_write_buffer_size() < 64 * (len(block) + 9):
            self.send(frame(1, struct.pack("<I", sid) + block))

    async def run(self):
        wait = 1
        while True:
            t = time.monotonic()
            try:
                await self.connect()
            except asyncio.TimeoutError:
                self.status = "No answer (is a firewall blocking it?)"
            except ConnectionRefusedError:
                self.status = "Spaghetti Patch is not sharing there"
            except (OSError, ValueError, asyncio.IncompleteReadError) as e:
                if getattr(e, "errno", None) in (errno.EHOSTUNREACH, errno.ENETUNREACH):
                    e = "No PC at that address right now"
                self.status = "Connection closed" if isinstance(e, asyncio.IncompleteReadError) else str(e)
            finally:
                if self.up:
                    self.p.log(f"Lost {self.name}: {self.status}")
                self.up = False
                for d in self.devices.values():
                    d.cancel()
                self.devices, self.streams = {}, {}
                if self.w:
                    self.w.close()
                    self.w = None
                self.p.changed()
            wait = 1 if time.monotonic() - t > 20 else min(wait * 2, 8)
            self.wake.clear()
            try:
                await asyncio.wait_for(self.wake.wait(), wait)
            except asyncio.TimeoutError:
                pass

    async def connect(self):
        cfg, loop = self.p.cfg, asyncio.get_running_loop()
        host, port = split_host(self.target)
        try:
            infos = await asyncio.wait_for(loop.getaddrinfo(host, port, type=socket.SOCK_STREAM), 5)
        except socket.gaierror:
            raise OSError("Name not found") from None
        ips = [i[4][0] for i in infos if is_local(i[4][0])]
        if not ips:
            raise OSError("Not a local network address")
        r, self.w = await asyncio.wait_for(asyncio.open_connection(ips[0], port), 4)
        self.w.get_extra_info("socket").setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        nonce = secrets.token_hex(16)
        self.send(msg(t="hello", proto=PROTO, uid=cfg["uid"], name=cfg["name"], os="linux", nonce=nonce))
        h = await read_json(r)
        if h.get("t") != "hello":
            raise OSError(text(h.get("reason"), 200) or "Not a Spaghetti Patch PC")
        if h.get("proto") != PROTO:
            raise OSError("It runs a different version of Spaghetti Patch: update both")
        uid, theirs = text(h.get("uid")), text(h.get("nonce"))
        if uid == cfg["uid"]:
            raise OSError("That is this PC")
        if not uid.isalnum():
            raise OSError("Not a Spaghetti Patch PC")
        if any(s is not self and s.uid == uid and s.up for s in self.p.sessions.values()):
            raise OSError("Already connected through another address")
        self.send(msg(t="auth", mac=proof(cfg["password"], "client", theirs, nonce)))
        a = await read_json(r)
        if a.get("t") != "welcome" or not hmac.compare_digest(
                text(a.get("mac")).encode(), proof(cfg["password"], "server", nonce, theirs).encode()):
            raise OSError(BAD_PASSWORD)
        self.uid, self.name, self.os = uid, text(h.get("name")) or self.target, text(h.get("os"), 16)
        self.up, self.status = True, "Connected"
        self.p.log(f"Connected to {self.name} ({self.target})")
        self.p.changed()
        ping = asyncio.create_task(self.p.ping(self.send))
        try:
            while True:
                kind, b = await read_frame(r)
                if kind == 1 and len(b) >= 4:
                    d = self.streams.get(struct.unpack_from("<I", b)[0])
                    if d and not d.play:
                        d.buf.push(b[4:])
                elif kind == 0:
                    v = json.loads(b)
                    if v.get("t") == "devices":
                        self.set_devices(v.get("list"))
                    elif v.get("t") == "error":
                        self.p.log(f"{self.name}: {text(v.get('msg'), 200)}")
        finally:
            ping.cancel()

    def set_devices(self, lst):
        new = {}
        for d in (lst if isinstance(lst, list) else [])[:256]:
            if not isinstance(d, dict):
                continue
            key, dir_, ch = d.get("key"), d.get("dir"), d.get("ch")
            if (not isinstance(key, str) or len(key) > 512 or dir_ not in ("play", "capture", "monitor")
                    or not isinstance(ch, int) or not 0 < ch <= MAX_CH):
                continue
            pos = [text(p, 8) for p in d.get("pos") or [] if isinstance(p, str)]
            if len(pos) != ch:
                pos = {1: ["MONO"], 2: ["FL", "FR"]}.get(ch, ["?"] * ch)
            new[(dir_, key)] = {"key": key, "dir": dir_, "ch": ch, "pos": pos, "name": text(d.get("name"), 128) or key}
        if not self.p.cfg["use"]:
            new = {}
        for k in list(self.devices):
            if new.get(k) != self.devices[k].dev:
                self.devices.pop(k).cancel()
        for k, d in new.items():
            if k not in self.devices:
                self.devices[k] = RemoteDevice(self, d)
        self.p.changed()

    def cancel(self):
        self.task.cancel()


# ------------------------------------------------------- our devices, lent out

class Lent:
    """One of our devices while another PC uses it."""

    def __init__(self, guest, sid, dev, ch):
        self.g, self.sid, self.dev, self.ch = guest, sid, dev, ch
        self.play = dev["dir"] == "play"
        self.buf = Buffer(ch, guest.p.cfg["latency"])
        self.what = {"play": "playing into", "monitor": "listening to what", "capture": "listening to"}[dev["dir"]] \
            + " " + dev["name"] + (" plays" if dev["dir"] == "monitor" else "")
        self.proc = None
        self.task = asyncio.create_task(self.run())

    def args(self):
        d = self.dev["key"] + (".monitor" if self.dev["dir"] == "monitor" else "")
        a = ["pacat", "--raw", "--format=float32le", f"--rate={RATE}", f"--channels={self.ch}", "--latency-msec=20",
             f"--client-name=Patchwire: {self.g.name}", f"--stream-name={self.g.name}", f"--device={d}"]
        names = {v: k for k, v in POS.items()}
        if self.ch == self.dev["ch"] and all(p in names for p in self.dev["pos"]):
            a.append("--channel-map=" + ",".join(names[p] for p in self.dev["pos"]))
        return a + ["--playback" if self.play else "--record"]

    async def run(self):
        while True:
            try:
                await (self.run_play() if self.play else self.run_capture())
            except OSError as e:
                self.g.p.log(f"{self.dev['name']}: {e}")
            finally:
                stop(self.proc)
            await asyncio.sleep(2)

    async def run_play(self):
        r, w = small_pipe()
        out = PipeWriter(w)
        try:
            self.proc = await asyncio.create_subprocess_exec(*self.args(), stdin=r, stdout=subprocess.DEVNULL,
                                                             stderr=subprocess.DEVNULL)
        finally:
            os.close(r)
        try:
            while True:
                await out.write(np.clip(self.buf.pull(), -1, 1).astype("<f4").tobytes())
        except BrokenPipeError:
            raise OSError("the device stopped; trying again") from None
        finally:
            out.close()

    async def run_capture(self):
        self.proc = await asyncio.create_subprocess_exec(*self.args(), stdout=subprocess.PIPE, stdin=subprocess.DEVNULL,
                                                         stderr=subprocess.DEVNULL)
        size = BLOCK * self.ch * 4
        while True:
            try:
                block = await self.proc.stdout.readexactly(size)
            except asyncio.IncompleteReadError:
                raise OSError("the device stopped; trying again") from None
            if self.g.w.transport.get_write_buffer_size() < 64 * (size + 9):
                self.g.w.write(frame(1, struct.pack("<I", self.sid) + block))

    def cancel(self):
        self.task.cancel()


class Guest:
    """Another PC that is connected to use our devices."""

    def __init__(self, p, r, w):
        self.p, self.r, self.w = p, r, w
        self.addr = w.get_extra_info("peername")[0]
        self.name = self.addr
        self.lent = {}

    async def serve(self):
        p, r, w, cfg = self.p, self.r, self.w, self.p.cfg
        w.get_extra_info("socket").setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        h = await read_json(r)
        if h.get("t") != "hello":
            return
        if h.get("proto") != PROTO:
            w.write(msg(t="denied", reason="It runs a different version of Spaghetti Patch: update both"))
            return await w.drain()
        theirs, nonce = text(h.get("nonce")), secrets.token_hex(16)
        self.name = text(h.get("name")) or self.addr
        w.write(msg(t="hello", proto=PROTO, uid=cfg["uid"], name=cfg["name"], os="linux", nonce=nonce))
        a = await read_json(r)
        if not hmac.compare_digest(text(a.get("mac")).encode(), proof(cfg["password"], "client", nonce, theirs).encode()):
            if self.addr not in p.refused:
                p.refused.add(self.addr)
                p.log(f"Refused {self.name} ({self.addr}): different password")
            await asyncio.sleep(1)                      # slows guessing
            w.write(msg(t="denied", reason=BAD_PASSWORD))
            return await w.drain()
        p.refused.discard(self.addr)
        w.write(msg(t="welcome", mac=proof(cfg["password"], "server", theirs, nonce)))
        w.write(msg(t="devices", list=p.offered))
        p.guests.append(self)
        p.log(f"{self.name} ({self.addr}) connected")
        p.changed()
        ping = asyncio.create_task(p.ping(w.write))
        try:
            while True:
                kind, b = await read_frame(r)
                if kind == 1 and len(b) >= 4:
                    s = self.lent.get(struct.unpack_from("<I", b)[0])
                    if s and s.play:
                        s.buf.push(b[4:])
                elif kind == 0:
                    v = json.loads(b)
                    if v.get("t") == "open":
                        self.open(v)
                    elif v.get("t") == "close" and v.get("id") in self.lent:
                        self.end(v["id"])
        finally:
            ping.cancel()
            for s in list(self.lent):
                self.end(s)
            p.guests.remove(self)
            p.log(f"{self.name} disconnected")
            p.changed()

    def open(self, v):
        sid, ch = v.get("id"), v.get("ch")
        dev = next((d for d in self.p.offered if d["key"] == v.get("key") and d["dir"] == v.get("dir")), None)
        if not isinstance(sid, int) or not 0 <= sid < 1 << 32:
            return
        if not dev:
            why = "That device is no longer shared"
        elif not isinstance(ch, int) or not 0 < ch <= MAX_CH:
            why = "Unsupported number of channels"
        elif len(self.lent) >= MAX_STREAMS or sid in self.lent:
            why = "Too many streams"
        else:
            self.lent[sid] = Lent(self, sid, dev, ch)
            self.w.write(msg(t="opened", id=sid))
            self.p.log(f"{self.name} is {self.lent[sid].what}")
            return self.p.changed()
        self.w.write(msg(t="error", id=sid, msg=why))

    def end(self, sid):
        s = self.lent.pop(sid)
        s.cancel()
        self.p.log(f"{self.name} stopped {s.what}")
        self.p.changed()


# --------------------------------------------------------------- the process

class Peers:
    def __init__(self):
        self.cfg = load()
        self.sessions, self.guests, self.offered = {}, [], []
        self.refused, self.lines = set(), []
        self.error = ""
        self.server = None
        self._n = 0
        self._dirty = asyncio.Event()
        self._poke = asyncio.Event()

    def number(self):
        self._n += 1
        return self._n

    def log(self, s):
        self.lines.append(s)
        self.changed()

    def changed(self):
        self._dirty.set()

    async def ping(self, send):
        while True:
            await asyncio.sleep(2)
            send(msg(t="ping"))

    async def report(self):
        """Tell the window what is going on, at most a few times a second."""
        while True:
            await self._dirty.wait()
            self._dirty.clear()
            lines, self.lines = self.lines, []
            print(json.dumps({
                "log": lines, "error": self.error,
                "peers": [{"target": s.target, "name": s.name, "os": s.os, "up": s.up, "status": s.status,
                           "devices": len(s.devices), "manual": s.target in self.manual()} for s in self.sessions.values()],
                "guests": [{"name": g.name, "addr": g.addr, "using": [x.what for x in g.lent.values()]} for g in self.guests],
            }), flush=True)
            await asyncio.sleep(0.3)

    def manual(self):
        return ["%s:%d" % split_host(m) for m in self.cfg["manual"] if m.strip()]

    async def serve(self, r, w):
        try:
            if is_local(w.get_extra_info("peername")[0]) and len(self.guests) < MAX_GUESTS:
                await Guest(self, r, w).serve()
        except (OSError, ValueError, asyncio.TimeoutError, asyncio.IncompleteReadError):
            pass
        finally:
            w.close()

    async def apply(self):
        """Start or stop listening to match the settings."""
        if self.server:
            self.server.close()
            self.server = None
        for g in list(self.guests):
            g.w.transport.abort()
        for s in self.sessions.values():
            if s.w:
                s.w.transport.abort()
            s.wake.set()
        self.error = ""
        if self.cfg["share"]:
            try:
                self.server = await asyncio.start_server(self.serve, "0.0.0.0", self.cfg["port"])
                self.log(f"Sharing devices on port {self.cfg['port']}")
            except OSError as e:
                self.error = f"Cannot share on port {self.cfg['port']}: {e.strerror}"
                self.log(self.error)
        self._poke.set()
        self.changed()

    async def watch_devices(self):
        """Follow devices that come and go."""
        async def events():
            while True:
                try:
                    pr = await asyncio.create_subprocess_exec("pactl", "subscribe", stdout=subprocess.PIPE,
                                                              stderr=subprocess.DEVNULL)
                    try:
                        async for line in pr.stdout:
                            if b" on sink #" in line or b" on source #" in line or b" on server" in line:
                                self._poke.set()
                    finally:
                        stop(pr)
                except OSError:
                    pass
                await asyncio.sleep(3)
        sub = asyncio.create_task(events())
        try:
            while True:
                await self._poke.wait()
                await asyncio.sleep(0.3)
                self._poke.clear()
                new = await asyncio.to_thread(local_devices, dict(self.cfg))
                if new != self.offered:
                    self.offered = new
                    keys = {(d["key"], d["dir"]) for d in new}
                    for g in self.guests:
                        for sid, s in list(g.lent.items()):
                            if (s.dev["key"], s.dev["dir"]) not in keys:
                                g.end(sid)
                        g.w.write(msg(t="devices", list=new))
        finally:
            sub.cancel()

    async def discover(self):
        """Announce this PC every two seconds, and notice the others."""
        loop = asyncio.get_running_loop()
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
        s.setblocking(False)
        while True:
            try:
                s.bind(("", PORT))
                break
            except OSError as e:
                self.log(f"Cannot look for other PCs: {e.strerror}. You can still add them by address.")
                await asyncio.sleep(10)

        near = {}

        def heard():
            while True:
                try:
                    b, (ip, _) = s.recvfrom(2048)
                except OSError:
                    return
                try:
                    v = json.loads(b)
                    uid, port = text(v["uid"]), int(v["port"])
                    if v["patchwire"] != PROTO or not uid.isalnum() or uid == self.cfg["uid"] or not is_local(ip) \
                            or not 0 < port < 65536:
                        continue
                except (ValueError, KeyError, TypeError):
                    continue
                target, now = f"{ip}:{port}", time.monotonic()
                if len(near) < 256:
                    near[ip] = now
                known = next((x for x in self.sessions.values() if x.target == target
                              or x.uid == uid and (x.up or now - x.seen < 5)), None)
                if known:
                    known.seen = now
                elif len(self.sessions) < 64:
                    self.sessions[target] = Session(self, target, uid, text(v.get("name")))
        loop.add_reader(s.fileno(), heard)
        while True:
            for t in self.manual():
                if t not in self.sessions:
                    self.sessions[t] = Session(self, t)
            for t, x in list(self.sessions.items()):
                if not x.up and t not in self.manual() and time.monotonic() - x.seen > 12:
                    self.sessions.pop(t).cancel()
                    self.changed()
            try:
                pr = await asyncio.create_subprocess_exec("ip", "-j", "-4", "addr", stdout=subprocess.PIPE,
                                                          stderr=subprocess.DEVNULL)
                links = json.loads((await pr.communicate())[0] or b"[]")
            except (OSError, ValueError):
                links = []
            nets = [a for l in links for a in l.get("addr_info", []) if not a["local"].startswith("127.")]
            pkt = json.dumps({"patchwire": PROTO, "uid": self.cfg["uid"], "name": self.cfg["name"],
                              "port": self.cfg["port"]}).encode()
            for a in nets:
                me = socket.inet_aton(a["local"])
                try:
                    s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, socket.inet_aton(GROUP) + me)
                except OSError:
                    pass                                # already joined
                if self.cfg["share"]:
                    try:
                        s.sendto(pkt, (a.get("broadcast") or "255.255.255.255", PORT))
                    except OSError:
                        pass
                    try:
                        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, me)
                        s.sendto(pkt, (GROUP, PORT))
                    except OSError:
                        pass
            # Answer the PCs we hear directly, for networks that pass broadcasts one way only.
            for ip, t in list(near.items()):
                if time.monotonic() - t > 30:
                    del near[ip]
                elif self.cfg["share"]:
                    try:
                        s.sendto(pkt, (ip, PORT))
                    except OSError:
                        pass
            await asyncio.sleep(2)

    async def main(self):
        loop = asyncio.get_running_loop()
        end = asyncio.Event()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, end.set)
        tasks = [asyncio.create_task(c) for c in (self.report(), self.watch_devices(), self.discover())]

        def crashed(t):
            if not t.cancelled() and t.exception():
                loop.call_exception_handler({"message": "task failed", "exception": t.exception()})
                end.set()
        for t in tasks:
            t.add_done_callback(crashed)
        await self.apply()

        async def commands():
            """The window's commands; when it closes, so do we."""
            r = asyncio.StreamReader()
            await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(r), sys.stdin)
            async for line in r:
                if line.strip() == b"reload":
                    self.cfg = load()
                    gone = [t for t in self.sessions if t not in self.manual() and not self.sessions[t].uid]
                    for t in gone:
                        self.sessions.pop(t).cancel()
                    await self.apply()
            end.set()
        if "--standalone" not in sys.argv:
            tasks.append(asyncio.create_task(commands()))
        await end.wait()
        for t in [*tasks, *(s.task for s in self.sessions.values())]:
            t.cancel()
        for g in list(self.guests):
            for sid in list(g.lent):
                g.end(sid)
        for s in self.sessions.values():
            for d in s.devices.values():
                d.cancel()
        await asyncio.sleep(0.2)


def main():
    asyncio.run(Peers().main())


if __name__ == "__main__":
    main()
