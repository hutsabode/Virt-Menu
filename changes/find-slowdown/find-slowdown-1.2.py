#!/usr/bin/env python3
"""find-slowdown: watches this computer for a few minutes and writes down what is slowing it.

    python3 find-slowdown.py                 watch for 3 minutes
    python3 find-slowdown.py --minutes 10    watch for 10 minutes
    python3 find-slowdown.py --watch         watch until Ctrl+C (at most 4 hours)

It only looks. It changes no settings, closes nothing and sends nothing anywhere.
The one file it makes is the log, next to this program.
"""
import sys

# This may run as root from a Downloads folder, so never load code that lies next to it.
if not sys.flags.isolated and sys.path:
    sys.path.pop(0)

import argparse
import collections
import glob
import ipaddress
import json
import os
import platform
import pwd
import queue
import re
import select
import signal
import socket
import struct
import subprocess
import tempfile
import threading
import time

VERSION = "1.2"
STEP = 2.0                                  # seconds between two looks
TICK = os.sysconf("SC_CLK_TCK")
PAGE = os.sysconf("SC_PAGE_SIZE")
GIB = 1 << 30
MIB = 1 << 20


# ---------------------------------------------------------------- small tools

def read(path, default=""):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except (OSError, ValueError):
        return default


def number(path, default=None):
    try:
        return int(read(path).split()[0])
    except (IndexError, ValueError):
        return default


def run(cmd, seconds=20):
    """Output of a command, or None. Never waits longer, even for a command that can't be killed."""
    env = dict(os.environ, LC_ALL="C", PAGER="cat", SYSTEMD_COLORS="0",
               PATH="/usr/sbin:/usr/bin:/sbin:/bin")
    try:
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, env=env, start_new_session=True)
    except OSError:
        return None
    try:
        return p.communicate(timeout=seconds)[0].decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        p.kill()
        return None


def size(n):
    return f"{n / GIB:.1f} GB" if n >= GIB else f"{n / MIB:.0f} MB"


def span(seconds):
    seconds = int(seconds)
    if seconds < 120:
        return f"{seconds} seconds"
    if seconds < 7200:
        return f"{seconds // 60} minutes"
    return f"{seconds // 3600} hours {seconds % 3600 // 60} minutes"


def cpus(text):
    """'0-3,8' -> {0, 1, 2, 3, 8}"""
    found = set()
    for part in text.split(","):
        a, _, b = part.strip().partition("-")
        if a.isdigit():
            found.update(range(int(a), int(b or a) + 1))
    return found


class Private:
    """Takes names and addresses out of everything that goes into the log."""

    def __init__(self):
        self.words = []
        host = socket.gethostname()
        for w in {host, host.split(".")[0]}:
            if len(w) > 2 and w != "localhost":
                self.words.append((w, "<computer>"))
        users = {p.pw_name for p in pwd.getpwall() if 1000 <= p.pw_uid < 60000}
        users |= {os.path.basename(d) for d in glob.glob("/home/*")}
        self.words += [(u, "<user>") for u in users if len(u) > 1]
        self.words.sort(key=lambda w: -len(w[0]))
        self.rules = [
            (re.compile(r"/(media|mnt)/\S+(/\S+)?"), r"/\1/<drive>"),
            (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I), "<id>"),
            (re.compile(r"\b(?:[0-9a-f]{2}:){5,}[0-9a-f]{2}\b", re.I), "<address>"),
            (re.compile(r"\b(?:[0-9]{1,3}\.){3}[0-9]{1,3}\b"), "<address>"),
            (re.compile(r"\b(?:[0-9a-f]{1,4}:){4,7}[0-9a-f]{1,4}\b", re.I), "<address>"),
            (re.compile(r"\b[0-9a-f]{0,4}(?::[0-9a-f]{1,4})*::(?:[0-9a-f]{1,4}:)+[0-9a-f]{1,4}\b", re.I), "<address>"),
            (re.compile(r"(serial\s*(?:number)?\s*[:=]?\s*)\S+", re.I), r"\1<removed>"),
            (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "<email>"),
        ]

    def __call__(self, text):
        for rx, to in self.rules:
            text = rx.sub(to, text)
        if not self.words:
            return text
        rx = "|".join(re.escape(w) for w, _to in self.words)
        to = dict(self.words)
        return re.sub(rf"(?<![A-Za-z0-9<])({rx})(?![A-Za-z0-9>])", lambda m: to[m[1]], text)


class Log:
    """Writes on its own thread, because a jammed disk must not stop the watching.

    Each write is pushed to the disk and timed, which is also a test of the disk.
    """

    def __init__(self, folder, clean):
        self.clean, self.lines, self.q = clean, [], queue.Queue()
        self.waits, self.since = [], None
        stamp = time.strftime("%Y-%m-%d-%H%M%S")
        self.path = self.f = None
        for d in (folder, os.path.expanduser("~"), "/tmp"):
            path = os.path.join(d, f"slowdown-log-{stamp}.txt")
            try:
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o644)
                owner = os.stat(d)
                if os.geteuid() == 0 and d != "/tmp":
                    os.fchown(fd, owner.st_uid, owner.st_gid)
            except OSError:
                continue
            self.path, self.f = path, os.fdopen(fd, "w", encoding="utf-8")
            break
        if not self.f:
            sys.exit("There is no folder where the log can be saved. Is the disk full or read-only?")
        self.thread = threading.Thread(target=self._write, daemon=True)
        self.thread.start()

    def add(self, line=""):
        line = self.clean(line)
        self.lines.append(line)
        self.q.put(line + "\n")

    def _write(self):
        while True:
            text = self.q.get()
            if text is None:
                return
            while True:
                try:
                    more = self.q.get_nowait()
                except queue.Empty:
                    break
                if more is None:
                    self.q.put(None)
                    break
                text += more
            self.since = time.monotonic()
            try:
                self.f.write(text)
                self.f.flush()
                os.fsync(self.f.fileno())
            except OSError:
                pass
            self.waits.append(time.monotonic() - self.since)
            self.since = None

    def finish(self, top):
        """Puts the result above what was written along the way."""
        self.q.put(None)
        self.thread.join(20)
        body = self.clean("\n".join(top)) + "\n\n" + "\n".join(self.lines) + "\n"
        if self.thread.is_alive():
            return False
        self.f.seek(0)
        self.f.truncate()
        self.f.write(body)
        self.f.close()
        return True


# ---------------------------------------------------------------- programs

KNOWN = {
    "EmbyServer": "Emby, your media server. It works hard when it scans the library, makes previews or converts a video. Look under Scheduled Tasks in its dashboard.",
    "ffmpeg": "a video converter, usually started by Emby or another media program.",
    "mysqld": "the MySQL database. Something is asking it for a lot of data.",
    "mariadbd": "the MariaDB database. Something is asking it for a lot of data.",
    "gnome-shell": "the Ubuntu desktop itself. High use usually means an extension, or a desktop drawn without the graphics card.",
    "deskflow": "Deskflow, which shares the mouse and keyboard.",
    "deskflow-core": "Deskflow, which shares the mouse and keyboard.",
    "deskflow-server": "Deskflow, which shares the mouse and keyboard.",
    "deskflow-client": "Deskflow, which shares the mouse and keyboard.",
    "wl-paste": "the clipboard helper that Deskflow and others start again and again on Wayland.",
    "wl-copy": "the clipboard helper that Deskflow and others start again and again on Wayland.",
    "Xorg": "the program that draws the screen.",
    "chrome": "Google Chrome. Shift+Esc inside Chrome shows which tab or extension it is.",
    "firefox": "Firefox. The page about:processes shows which tab it is.",
    "gnome-software": "the App Center's helper, which looks for updates.",
    "packagekitd": "the update checker.",
    "apt": "a software update or install.",
    "apt-get": "a software update or install.",
    "dpkg": "a software update or install.",
    "unattended-upgr": "Ubuntu's automatic updates.",
    "snapd": "the snap software service.",
    "updatedb": "the nightly list of files for the locate command.",
    "updatedb.plocat": "the nightly list of files for the locate command.",
    "localsearch-3": "Ubuntu's file search, making its index.",
    "tracker-miner-f": "Ubuntu's file search, making its index.",
    "tracker-extract": "Ubuntu's file search, making its index.",
    "llama-server": "the AI model of Virt Menu.",
    "virtmenu": "Virt Menu.",
    "variety": "Variety, the wallpaper changer.",
    "qemu-system-x86": "a virtual machine.",
    "kswapd0": "Linux looking for free memory, because memory is short.",
    "kcompactd0": "Linux joining up free memory, often for a VM with a lot of memory.",
    "khugepaged": "Linux joining up memory into large pages.",
    "ksmd": "Linux merging identical memory of VMs.",
    "systemd-journal": "the system log. High use means that something is flooding the log with messages.",
    "rsyslogd": "the system log. High use means that something is flooding the log with messages.",
}
INTERPRETERS = re.compile(r"^(python[\d.]*|node|java|perl|ruby|bash|sh|mono|dotnet)$")
DESKTOPS = ("gnome-shell", "kwin_wayland", "Xorg", "Xwayland", "cinnamon", "plasmashell")


def about(name):
    text = KNOWN.get(name.split(" ")[0].strip("[]"))
    return f"{name} is {text}" if text else ""


class Program:
    __slots__ = ("pid", "start", "name", "kernel", "ticks", "read", "written", "rss", "first_rss", "seen",
                 "stuck", "busy", "threads")


class Programs:
    """Follows every program between two looks."""

    def __init__(self):
        self.all = {}
        self.stuck = {}                     # name -> [longest seconds, where in the kernel]
        self.first = True

    def name(self, pid, comm, kernel, state):
        if kernel:
            return "[kworker]" if comm.startswith("kworker/") else f"[{comm}]"
        # Reading the command line of a stuck program can get us stuck too.
        if state != "D" and INTERPRETERS.match(comm):
            try:
                with open(f"/proc/{pid}/cmdline", "rb") as f:
                    args = f.read(4096).decode("utf-8", "replace").split("\0")[1:]
            except OSError:
                return comm
            for i, a in enumerate(args):
                if a in ("-c", "-e"):
                    break
                if a == "-m" and i + 1 < len(args):
                    return f"{comm} ({args[i + 1][:40]})"
                if a and not a.startswith("-"):
                    return f"{comm} ({os.path.basename(a)[:40]})"
        return comm

    def look(self, seconds):
        """-> list of (name, pid, cpu % of one core, bytes read, bytes written)"""
        now, used = {}, []
        for d in os.listdir("/proc"):
            if not d.isdigit():
                continue
            pid = int(d)
            try:
                with open(f"/proc/{d}/stat", encoding="utf-8", errors="replace") as f:
                    raw = f.read()
            except OSError:
                continue
            a, b = raw.find("("), raw.rfind(")")
            comm, s = raw[a + 1:b], raw[b + 2:].split()
            start, ticks = int(s[19]), int(s[11]) + int(s[12])
            old = self.all.get(pid)
            if old and old.start != start:
                old = None
            p = old or Program()
            if not old:
                p.pid, p.start, p.stuck, p.busy = pid, start, 0.0, 0.0
                p.kernel = bool(int(s[6]) & 0x00200000)
                p.name = self.name(pid, comm, p.kernel, s[0])
                # Whatever a new program did so far, it did since the last look.
                p.ticks = ticks if self.first else 0
                p.read = p.written = None if self.first else 0
                p.first_rss, p.seen = int(s[21]) * PAGE, time.monotonic()
            p.rss, p.threads = int(s[21]) * PAGE, int(s[17])
            cpu = max(0, ticks - p.ticks) / TICK / seconds * 100
            p.ticks = ticks
            p.busy += cpu * seconds / 100
            r = w = 0
            if cpu or not old or s[0] == "D" or p.read is None:
                try:
                    with open(f"/proc/{d}/io", encoding="ascii") as f:
                        io = dict(line.split(": ") for line in f.read().splitlines())
                    new_r, new_w = int(io["read_bytes"]), int(io["write_bytes"])
                    if p.read is not None:
                        r, w = max(0, new_r - p.read), max(0, new_w - p.written)
                    p.read, p.written = new_r, new_w
                except (OSError, ValueError, KeyError):
                    p.read = p.written = 0
            if s[0] == "D":
                p.stuck += seconds
                if p.stuck >= 3 * STEP:
                    where = read(f"/proc/{d}/wchan")
                    if p.stuck > self.stuck.get(p.name, [0])[0]:
                        self.stuck[p.name] = [p.stuck, where, p.kernel]
            else:
                p.stuck = 0.0
            now[pid] = p
            if cpu >= 1 or r or w:
                used.append((p.name, pid, cpu, r, w))
        self.all, self.first = now, False
        return used


# ---------------------------------------------------------------- one look

def cpu_times():
    rows, forks = {}, 0
    for line in read("/proc/stat").splitlines():
        if line.startswith("cpu"):
            k, *v = line.split()
            rows[k] = [int(x) for x in v[:8]]
        elif line.startswith("processes"):
            forks = int(line.split()[1])
    return rows, forks


def pressure():
    """Microseconds that programs spent waiting, since boot."""
    out = {}
    for what in ("cpu", "io", "memory"):
        for line in read(f"/proc/pressure/{what}").splitlines():
            m = re.match(r"(some|full).*total=(\d+)", line)
            if m:
                out[what, m[1]] = int(m[2])
    return out


def table(path):
    out = {}
    for line in read(path).splitlines():
        k = line.replace(":", " ").split()
        if len(k) > 1 and k[1].isdigit():
            out[k[0]] = int(k[1]) * (1024 if k[-1] == "kB" else 1)
    return out


def disks():
    """Whole disks only: name -> (reads, ms reading, writes, ms writing, sectors read, sectors written, ms busy)"""
    out = {}
    for line in read("/proc/diskstats").splitlines():
        s = line.split()
        name = s[2]
        if re.match(r"(loop|ram|zram|sr|fd|dm-|md)", name) or not os.path.exists(f"/sys/block/{name}"):
            continue
        out[name] = (int(s[3]), int(s[6]), int(s[7]), int(s[10]), int(s[5]), int(s[9]), int(s[12]))
    return out


def interrupts():
    out = {}
    for line in read("/proc/interrupts").splitlines()[1:]:
        k, _, rest = line.partition(":")
        k = k.strip()
        if k in ("LOC", "RES", "CAL", "TLB", "ERR", "MIS", "RCU", "IWI", "PIN", "NPI", "PIW"):
            continue
        parts = rest.split()
        n = 0
        while n < len(parts) and parts[n].isdigit():
            n += 1
        out[f"{k} {' '.join(parts[n:])}"[:70]] = sum(int(x) for x in parts[:n])
    return out


class Sensors:
    def __init__(self):
        self.temps = []                     # (kind, label, path)
        for h in glob.glob("/sys/class/hwmon/hwmon*"):
            chip = read(f"{h}/name")
            kind = {"coretemp": "processor", "k10temp": "processor", "zenpower": "processor",
                    "nvme": "SSD", "amdgpu": "graphics card", "drivetemp": "disk"}.get(chip)
            if kind:
                for p in sorted(glob.glob(f"{h}/temp*_input")):
                    label = read(p.replace("_input", "_label"))
                    if label != "Tctl" or not os.path.exists(f"{h}/temp3_input"):
                        self.temps.append((kind, label, p))
        self.throttle = glob.glob("/sys/devices/system/cpu/cpu*/thermal_throttle/*_throttle_count")
        self.freq = sorted(glob.glob("/sys/devices/system/cpu/cpu[0-9]*/cpufreq/scaling_cur_freq"))
        self.top_freq = max([number(p.replace("scaling_cur_freq", "cpuinfo_max_freq"), 0) for p in self.freq] or [0])

    def heat(self):
        out = {}
        for kind, _label, p in self.temps:
            t = number(p)
            if t is not None and 0 < t < 150000:
                out[kind] = max(out.get(kind, 0), t / 1000)
        return out

    def throttled(self):
        return sum(number(p, 0) for p in self.throttle)

    def speed(self):
        """The fastest core right now, in MHz."""
        return max([number(p, 0) for p in self.freq] or [0]) / 1000


class Beside(threading.Thread):
    """Slower checks that must not hold up the watching: graphics card, network, and tiny freezes."""

    def __init__(self, nvidia):
        super().__init__(daemon=True)
        self.nvidia, self.gpu, self.gpu_reasons = nvidia, [], collections.Counter()
        self.ping, self.dns = [], []
        self.hiccups = []                   # (when, seconds)
        self.over = False
        threading.Thread(target=self._hiccup, daemon=True).start()

    def _hiccup(self):
        while not self.over:
            a = time.monotonic()
            time.sleep(0.05)
            late = time.monotonic() - a - 0.05
            if late > 0.25:
                self.hiccups.append((time.time(), late))

    def run(self):
        gateway = None
        for line in read("/proc/net/route").splitlines()[1:]:
            s = line.split()
            if s[1] == "00000000" and int(s[3], 16) & 2:
                gateway = ".".join(str(b) for b in bytes.fromhex(s[2])[::-1])
                break
        n = 0
        while not self.over:
            if self.nvidia:
                self._nvidia()
            for c in glob.glob("/sys/class/drm/card[0-9]*/device/gpu_busy_percent"):
                d = os.path.dirname(c)
                total = number(f"{d}/mem_info_vram_total", 0)
                self.gpu.append((time.time(), number(c, 0), number(f"{d}/mem_info_vram_used", 0), total, None))
            if gateway and n % 2 == 0:
                out = run(["ping", "-n", "-c1", "-W2", gateway], 5)
                m = re.search(r"time=([\d.]+)", out or "")
                self.ping.append(float(m[1]) if m else None)
            if gateway and n % 6 == 0:
                a = time.monotonic()
                try:
                    socket.getaddrinfo("archive.ubuntu.com", 443)
                    self.dns.append(time.monotonic() - a)
                except OSError:
                    self.dns.append(None)
            n += 1
            time.sleep(5)

    def _nvidia(self):
        # A VM may have started since: then the card is on its way to the VM, so leave it alone.
        if any(c["maker"] == "NVIDIA" and c["driver"] != "nvidia" for c in cards()):
            return
        ask = "utilization.gpu,memory.used,memory.total,temperature.gpu"
        more = ",clocks_throttle_reasons.hw_slowdown,clocks_throttle_reasons.sw_thermal_slowdown"
        out = None
        for fields in (ask + more, ask):            # the second for drivers that dropped the old names
            out = run(["nvidia-smi", f"--query-gpu={fields}", "--format=csv,noheader,nounits"], 15)
            if out is None or re.match(r"\d+, ", out):
                break
        if out is None:
            self.gpu_reasons["nvidia-smi gave no answer"] += 1
            return
        for line in out.splitlines():
            s = [x.strip() for x in line.split(",")]
            try:
                self.gpu.append((time.time(), int(s[0]), int(s[1]) * MIB, int(s[2]) * MIB, int(s[3])))
            except (ValueError, IndexError):
                continue
            if s[4:5] == ["Active"]:
                self.gpu_reasons["the card slowed itself down (hardware: heat or power)"] += 1
            if s[5:6] == ["Active"]:
                self.gpu_reasons["the card slowed itself down (heat)"] += 1


# ---------------------------------------------------------------- network traffic

def cards_traffic():
    """Network card -> (bytes in, bytes out, errors and drops)"""
    out = {}
    for d in glob.glob("/sys/class/net/*"):
        name = os.path.basename(d)
        if name != "lo":
            n = {k: number(f"{d}/statistics/{k}", 0) for k in ("rx_bytes", "tx_bytes", "rx_errors", "tx_errors", "rx_missed_errors", "rx_fifo_errors")}
            out[name] = (n["rx_bytes"], n["tx_bytes"], sum(list(n.values())[2:]))
    return out


def card_kind(name):
    d = f"/sys/class/net/{name}"
    if os.path.exists(f"{d}/device"):
        return "Wi-Fi" if os.path.exists(f"{d}/wireless") or os.path.exists(f"{d}/phy80211") else "network card"
    if os.path.exists(f"{d}/tun_flags"):
        return "a VM or VPN"
    if os.path.exists(f"{d}/bridge"):
        return "bridge"
    return "a container" if name.startswith("veth") else "virtual"


def counters():
    """The counters of /proc/net/snmp and /proc/net/netstat, as 'Tcp.RetransSegs' -> number"""
    out = {}
    for path in ("/proc/net/snmp", "/proc/net/netstat"):
        lines = read(path).splitlines()
        for a, b in zip(lines[::2], lines[1::2]):
            kind = a.split(":")[0]
            for k, v in zip(a.split()[1:], b.split()[1:]):
                try:
                    out[f"{kind}.{k}"] = int(v)
                except ValueError:
                    pass
    out["softnet"] = sum(int(line.split()[1], 16) for line in read("/proc/net/softnet_stat").splitlines())
    return out


def place(address):
    """'internet', 'home' or 'here'. The address itself is never written down."""
    try:
        ip = ipaddress.ip_address(address.split("%")[0].strip("[]"))
    except ValueError:
        return "here"
    ip = getattr(ip, "ipv4_mapped", None) or ip
    if ip.is_loopback:
        return "here"
    return "internet" if ip.is_global else "home"


class Server:
    def __init__(self):
        self.most = collections.Counter()   # place -> most connections at once
        self.visitors, self.at_once, self.one = set(), 0, 0
        self.sent = self.got = 0
        self.seen, self.full = 0, 0


class Net(threading.Thread):
    """Every few seconds: who is connected to which server on this computer, and how well it goes."""
    EVERY = 8.0

    def __init__(self):
        super().__init__(daemon=True)
        self.servers = collections.defaultdict(Server)      # (name, port, tcp or udp, where) -> Server
        self.looks, self.over, self.ok = [], False, None    # looks: (when, internet connections, visitors)
        self.half_open = self.track = self.track_max = 0
        self.outgoing = collections.Counter()
        self.delay = []                                     # (usual ms, ms now) of internet connections
        self.old, self.first = {}, True
        self.start_count = counters()
        self.share, self.share_lost = [], 0                 # Deskflow: (usual ms, ms now)

    def spaces(self):
        """One program id for each separate network on this computer (containers have their own)."""
        out = {}
        try:
            mine = os.readlink("/proc/self/ns/net")
        except OSError:
            return []
        for d in glob.glob("/proc/[0-9]*"):
            try:
                ns = os.readlink(f"{d}/ns/net")
            except OSError:
                continue
            if ns != mine and ns not in out:
                out[ns] = os.path.basename(d)
        return list(out.items())[:30]

    def run(self):
        while not self.over:
            a = time.monotonic()
            try:
                self.look()
            except (ValueError, IndexError, KeyError):      # a line that looks different than expected
                pass
            took = time.monotonic() - a
            time.sleep(max(self.EVERY, took * 10))          # never use more than a tenth of a core

    def look(self):
        now, people, total, half = {}, set(), 0, 0
        inside = set()                                      # ports that were seen in a program or container
        udp_names = {}
        for ns, pid in [("", None)] + self.spaces():
            cmd = ["ss", "-OHtinap"]
            if pid:
                cmd = ["nsenter", "-t", pid, "-n"] + cmd
            out = run(cmd, 15)
            if not pid:
                self.ok = out is not None
            if not out:
                continue
            where = "in a container" if pid else ""
            rows, listen = [], {}
            for line in out.splitlines():
                s = line.split(None, 5)
                if len(s) < 5:
                    continue
                rest = s[5] if len(s) > 5 else ""
                m = re.search(r'users:\(\("([^"]+)"', rest)
                name = m[1] if m else ""
                port = s[3].rsplit(":", 1)[1]
                if s[0] == "LISTEN":
                    listen[port] = name or listen.get(port, "")
                    inside.add(port)
                    if int(s[1]) > 0 and int(s[1]) >= int(s[2]):
                        self.servers[name or "?", port, "tcp", where].full += 1
                else:
                    rows.append((s[0], port, s[3], s[4], name, rest))
            here = collections.defaultdict(lambda: [collections.Counter(), collections.Counter()])
            for state, port, local, remote, name, rest in rows:
                if state == "SYN-RECV":
                    half += 1
                    continue
                far = place(remote.rsplit(":", 1)[0])
                incoming = port in listen
                key = (listen.get(port) or name or "?", port, "tcp", where)
                if state == "ESTAB" and far != "here" and (name.startswith("deskflow") or "24800" in (port, remote.rsplit(":", 1)[1])):
                    m, low = re.search(r"\brtt:([\d.]+)", rest), re.search(r"\bminrtt:([\d.]+)", rest)
                    if m and low:
                        self.share.append((float(low[1]), float(m[1])))
                    m = re.search(r"\bretrans:\d+/(\d+)", rest)
                    self.share_lost = max(self.share_lost, int(m[1]) if m else 0)
                if state == "ESTAB":
                    if far == "internet":
                        total += 1
                        m, low = re.search(r"\brtt:([\d.]+)", rest), re.search(r"\bminrtt:([\d.]+)", rest)
                        if m and low:
                            self.delay.append((float(low[1]), float(m[1])))
                    if incoming:
                        here[key][0][far] += 1
                        if far == "internet":
                            who = remote.rsplit(":", 1)[0]
                            here[key][1][who] += 1
                            people.add(who)
                    elif far == "internet":
                        self.outgoing[name or "?"] = max(self.outgoing[name or "?"], 1)
                if far == "here":
                    continue
                sent, got = (int(m[1]) if (m := re.search(rf"\bbytes_{k}:(\d+)", rest)) else 0 for k in ("sent", "received"))
                sock = (ns, local, remote)
                now[sock] = (sent, got)
                was = self.old.get(sock, (sent, got) if self.first else (0, 0))
                if incoming:
                    v = self.servers[key]
                    v.sent += max(0, sent - was[0])
                    v.got += max(0, got - was[1])
            for key, (count, who) in here.items():
                v = self.servers[key]
                for far, n in count.items():
                    v.most[far] = max(v.most[far], n)
                v.visitors |= who.keys()
                v.at_once = max(v.at_once, len(who))
                v.one = max([v.one] + list(who.values()))
            out = run((["nsenter", "-t", pid, "-n"] if pid else []) + ["ss", "-OHunap"], 15)
            for line in (out or "").splitlines():
                s = line.split(None, 5)
                if len(s) > 4 and s[0] == "UNCONN":
                    m = re.search(r'users:\(\("([^"]+)"', s[5] if len(s) > 5 else "")
                    udp_names[s[3].rsplit(":", 1)[1]] = (m[1] if m else "?", where)
        self.forwarded(people, inside, udp_names)
        self.half_open = max(self.half_open, half)
        self.track = max(self.track, number("/proc/sys/net/netfilter/nf_conntrack_count", 0))
        self.track_max = number("/proc/sys/net/netfilter/nf_conntrack_max", 0)
        self.looks.append((time.time(), total, len(people)))
        self.old, self.first = now, False

    def forwarded(self, people, inside, udp_names):
        """UDP has no connections, and traffic for VMs passes by the programs here. The firewall's list has both."""
        if self.track > 200000:
            return
        here = collections.defaultdict(collections.Counter)
        for line in read("/proc/net/nf_conntrack").splitlines():
            f = re.findall(r"\b(src|dst|sport|dport)=(\S+)", line)
            kind = "udp" if " udp " in line else "tcp" if " tcp " in line else ""
            if len(f) < 8 or not kind or (kind == "tcp" and "ESTABLISHED" not in line):
                continue
            src, port, back = f[0][1], f[3][1], f[6][1]     # back: the port that really answers
            if place(src) != "internet" or (kind == "tcp" and back in inside):
                continue
            if kind == "udp" and back in udp_names:
                key = (udp_names[back][0], port, "udp", udp_names[back][1])
            elif f[4][1] != f[1][1]:
                key = ("passed on", port, kind, "to a VM or container")
            else:
                continue
            here[key][src] += 1
            people.add(src)
        for key, who in here.items():
            v = self.servers[key]
            v.most["internet"] = max(v.most["internet"], sum(who.values()))
            v.visitors |= who.keys()
            v.at_once = max(v.at_once, len(who))
            v.one = max([v.one] + list(who.values()))


def judge_network(w, log, found, net):
    """Fills the log and the findings. -> lines for the top of the log"""
    s, sec, add = w["samples"], w["seconds"], log.add
    if not s:
        return []
    count, start = counters(), net.start_count
    more = {k: v - start.get(k, v) for k, v in count.items()}
    real = [k for k in w["net_total"] if card_kind(k) in ("network card", "Wi-Fi")]
    got, sent = (sum(w["net_total"][k][i] for k in real) for i in (0, 1))
    top_in, top_out = max(x["in"] for x in s), max(x["out"] for x in s)
    add("")
    add("NETWORK TRAFFIC")
    for k, (a, b, bad) in sorted(w["net_total"].items(), key=lambda x: -(x[1][0] + x[1][1])):
        kind = card_kind(k)
        up = read(f"/sys/class/net/{k}/operstate") == "up"
        speed = number(f"/sys/class/net/{k}/speed", 0) if kind == "network card" and up else 0
        if not up and not a + b:
            continue
        if kind in ("a VM or VPN", "a container"):
            a, b = b, a                                     # seen from the other end of the cable
        if a + b or speed:
            add(f"  {k:16} {kind:13} in {size(a):>8}, out {size(b):>8}{f', cable speed {speed} Mbit/s' if speed > 0 else ''}{f', {bad} errors' if bad else ''}")
        if bad > 50 and k in real:
            found.add(50, f"The network card {k} makes errors", f"{bad} during the check.", "Try another cable or another port on the router.")
        if 0 < speed <= 100 and k in real:
            found.add(46, f"The network cable runs at only {speed} Mbit/s", f"{k} could probably do 1000 or more.", "Usually a damaged cable or an old switch.")
        if speed > 0 and k in real:
            full = [x for x in s if max(x["net"].get(k, (0, 0))) * 8 > speed * 1e6 * 0.85]
            if len(full) >= 2 and len(full) / len(s) >= 0.05:
                found.add(60 + 25 * min(1, 2 * len(full) / len(s)), "Your network cable is full", f"{k} was at its limit of {speed} Mbit/s {len(full) / len(s):.0%} of the time.",
                          "The servers use all of it. A faster network card, or a speed limit in the server that sends the most, helps.")
    add(f"  new connections: {more.get('Tcp.PassiveOpens', 0) / sec:.1f} a second to servers here, {more.get('Tcp.ActiveOpens', 0) / sec:.1f} a second made by programs here")
    out_segs, again = more.get("Tcp.OutSegs", 0), more.get("Tcp.RetransSegs", 0)
    add(f"  sent again because it got lost: {again / max(1, out_segs):.1%} of {out_segs} packets")
    add(f"  half-open connections: at most {net.half_open}; refused because a server was too busy: {more.get('TcpExt.ListenDrops', 0)}")
    add(f"  UDP packets lost because a program was too slow: {more.get('Udp.RcvbufErrors', 0)}; packets dropped by Linux: {more.get('softnet', 0)}")
    if net.track_max:
        add(f"  firewall's list of connections: at most {net.track} of {net.track_max}")
    if net.ok is False:
        add("  connections could not be listed (the command ss is missing or gave no answer)")

    rows = [(k, v) for k, v in net.servers.items() if v.most or v.full or v.sent + v.got > MIB]
    rows.sort(key=lambda x: (-x[1].most["internet"], -(x[1].sent + x[1].got)))
    add("")
    add("SERVERS ON THIS COMPUTER (addresses of visitors are counted, never written down)")
    add("  internet: most    different   most from       home      here    sent at   received   server")
    add("  connections       visitors    one visitor     network             least   at least")
    for (name, port, kind, where), v in rows[:30]:
        add(f"  {v.most['internet']:11}  {len(v.visitors):13}  {v.one:12}  {v.most['home']:9}  {v.most['here']:8}  {size(v.sent):>9}  {size(v.got):>9}   {name}, {kind} port {port} {where}")
    if not rows:
        add("  nobody was connected")
    if net.outgoing:
        add(f"  programs here that connected to the internet themselves: {', '.join(sorted(net.outgoing)[:20])}")

    label = lambda k: f"{k[0]} (port {k[1]})" if k[0] != "passed on" else f"a VM or container (port {k[1]})"
    busiest = label(rows[0][0]) if rows else "a server"
    dropped = more.get("TcpExt.ListenDrops", 0)
    if dropped >= 5:
        full = [k for k, v in rows if v.full]
        who = label(max(full, key=lambda k: net.servers[k].full)) if full else "A server"
        found.add(66, f"{who} can't keep up with new visitors", f"{dropped} connections were refused because its waiting line was full.",
                  "Allow it more workers or connections in its settings.")
    if net.half_open >= 100 or more.get("TcpExt.TCPReqQFullDoCookies", 0) > 0:
        found.add(68, "Very many connections are started and never finished", f"Up to {net.half_open} at the same time. This is what an attack from the internet (SYN flood) looks like.",
                  "Limit the open ports in your router, or put a service such as Cloudflare in front of a web server.")
    if net.track_max and net.track > net.track_max * 0.9:
        found.add(74, "The firewall's list of connections is full", f"{net.track} of {net.track_max}. New connections are thrown away when it is full.", "Send me this log. The limit can be raised.")
    slow = [(a, b) for a, b in net.delay if b > 3 * a and b > a + 100]
    if len(net.delay) >= 10 and len(slow) > len(net.delay) * 0.5:
        a, b = (sorted(x[i] for x in slow)[len(slow) // 2] for i in (0, 1))
        found.add(64, "Your internet line is overfull", f"Answers to your visitors normally take {a:.0f} ms, but took {b:.0f} ms. At most {top_out * 8 / 1e6:.0f} Mbit/s went out and {top_in * 8 / 1e6:.0f} came in.",
                  "This makes web pages slow for you as well. Set a speed limit in the server that sends the most, a bit below your upload speed.")
    elif out_segs > 2000 and again > out_segs * 0.05:
        found.add(50, "Much of what this computer sends gets lost", f"{again / out_segs:.0%} had to be sent again.", "The internet line may be overfull, or a cable or the Wi-Fi is bad.")
    if more.get("Udp.RcvbufErrors", 0) > 100:
        found.add(52, "A server loses incoming packets", f"{more['Udp.RcvbufErrors']} UDP packets came in faster than a program could take them.", "Players or viewers notice this as lag.")
    if more.get("softnet", 0) > 100:
        found.add(54, "Linux can't keep up with the incoming packets", f"{more['softnet']} were dropped.", "Send me this log.")
    for k, v in rows:
        if v.one >= 100:
            found.add(48, f"One visitor holds {v.one} connections to {label(k)}", "That is far more than a person needs.", "It can be a program that copies everything, or an attack. Your server can limit connections for each visitor.")
            break

    # do the slow moments and the traffic come together?
    def bad(x):
        return bool(x["flags"]) or any(-12 <= x["t"] - t <= 4 for t in w["marks"])
    rate = lambda xs: sum(x["in"] + x["out"] for x in xs) / len(xs)
    yes, no = [x for x in s if bad(x)], [x for x in s if not bad(x)]
    link = "There were too few slow moments, or too few calm ones, to compare the traffic with them."
    if len(yes) >= 3 and len(no) >= 3:
        a, b = rate(yes), rate(no)
        add("")
        add(f"  traffic in slow moments: {a / MIB:.2f} MB/s, in calm moments: {b / MIB:.2f} MB/s")
        if a > 2 * b and a > MIB:
            link = "The slow moments came together with heavy traffic."
            found.add(56, "The slow moments come with heavy network traffic", f"{a / MIB:.1f} MB/s in slow moments, {b / MIB:.1f} MB/s in calm ones. The server with the most visitors is {busiest}.",
                      "It may be the visitors, or work of your own that also uses the network.")
        else:
            link = "The slow moments did not come with more traffic."

    top = ["", "NETWORK TRAFFIC",
           f"  In:  {size(got)}, at most {top_in * 8 / 1e6:.1f} Mbit/s",
           f"  Out: {size(sent)}, at most {top_out * 8 / 1e6:.1f} Mbit/s"]
    if net.looks:
        everyone = set().union(*(v.visitors for v in net.servers.values())) if net.servers else set()
        top.append(f"  Visitors from the internet: {len(everyone)} different ones, at most {max(x[2] for x in net.looks)} at the same time")
        for k, v in [r for r in rows if r[1].most["internet"]][:5]:
            top.append(f"    {label(k)}: up to {v.most['internet']} connections from {v.at_once} visitors at once"
                       + (f", {size(v.sent)} sent" if v.sent else ""))
    if net.ok is False:
        top.append("  Who is connected could not be listed.")
    return top + [f"  {link}"]


# ---------------------------------------------------------------- the computer as it is

class Findings(list):
    def add(self, score, title, seen, advice=""):
        self.append((score, title, seen, advice))


def cards():
    out = []
    for d in sorted(glob.glob("/sys/bus/pci/devices/*")):
        if not read(f"{d}/class").startswith("0x03"):
            continue
        maker = {"0x10de": "NVIDIA", "0x1002": "AMD", "0x8086": "Intel"}.get(read(f"{d}/vendor"), "other")
        driver = os.path.basename(os.path.realpath(f"{d}/driver")) if os.path.exists(f"{d}/driver") else ""
        out.append({"slot": os.path.basename(d), "maker": maker, "driver": driver,
                    "id": read(f"{d}/device")[2:], "boot": read(f"{d}/boot_vga") == "1",
                    "power": read(f"{d}/power/runtime_status"),
                    "link": f"{read(f'{d}/current_link_speed')} x{read(f'{d}/current_link_width')}"
                            f" (can do {read(f'{d}/max_link_speed')} x{read(f'{d}/max_link_width')})"})
    return out


def desktop_drawing():
    """Whether the desktop holds a graphics card open: True, False, or None when that can't be seen."""
    answer = None
    for d in glob.glob("/proc/[0-9]*"):
        if read(f"{d}/comm") not in DESKTOPS[:3]:
            continue
        try:
            links = [os.readlink(f"{d}/fd/{f}") for f in os.listdir(f"{d}/fd")]
        except OSError:
            continue
        if any(re.match(r"/dev/(dri/renderD|nvidia\d)", x) for x in links):
            return True
        if any(x.startswith("/dev/dri/card") for x in links):
            answer = False
    return answer


def smart(name):
    """(line for the log, problem or None)"""
    out = run(["smartctl", "-n", "standby", "-i", "-H", "-A", "-j", f"/dev/{name}"], 15)
    try:
        j = json.loads(out or "")
    except ValueError:
        return None, None
    bad, notes = [], []
    if j.get("smart_status", {}).get("passed") is False:
        bad.append("the disk says itself that it is failing")
    for a in j.get("ata_smart_attributes", {}).get("table", []):
        n = a.get("raw", {}).get("value", 0) & 0xffffffff
        if a.get("id") in (5, 197, 198) and n:
            bad.append(f"{a.get('name')} = {n}")
    nv = j.get("nvme_smart_health_information_log", {})
    if nv.get("critical_warning"):
        bad.append(f"critical warning {nv['critical_warning']}")
    if nv.get("media_errors"):
        bad.append(f"{nv['media_errors']} media errors")
    if "percentage_used" in nv:
        notes.append(f"{nv['percentage_used']}% of its life used")
    if not bad and not notes and not j.get("smart_status"):
        return None, None
    smart.firmware[name] = j.get("firmware_version", "")
    return ", ".join(bad + notes) or "healthy", ", ".join(bad) or None


smart.firmware = {}                          # disk -> full number; Linux itself shows only the last 4 letters


def disk_uses():
    """Disk -> what is on it, without names of files or drives."""
    out = collections.defaultdict(list)
    try:
        tree = json.loads(run(["lsblk", "-J", "-b", "-o", "NAME,SIZE,TYPE,FSTYPE,MOUNTPOINTS"], 15) or "{}")
    except ValueError:
        tree = {}

    def walk(node, disk, deep):
        spots = [private_place(m) for m in node.get("mountpoints") or [] if m]
        what = "swap" if node.get("fstype") == "swap" else node.get("fstype") or ("" if node.get("children") else "nothing known")
        use = f"used as {', '.join(spots)}" if spots else "" if node.get("children") else "not in use by Ubuntu"
        out[disk].append(f"{'  ' * deep}{node['name'] if node.get('type') != 'lvm' else 'volume'} {size(int(node.get('size') or 0))} {what} {use}".rstrip())
        for c in node.get("children") or []:
            walk(c, disk, deep + 1)
    for node in tree.get("blockdevices", []):
        if node.get("type") == "disk":
            walk(node, node["name"], 0)
    return out


def private_place(where):
    return re.sub(r"^(/run/media|/media|/mnt)/.+", r"\1/<drive>", where)


def used_by_vms():
    """Disk names that some VM's settings mention, running or not."""
    names = {}
    text = "".join(run(["cat", f], 5) or "" for f in glob.glob("/etc/libvirt/qemu/*.xml"))
    for path in set(re.findall(r"<source dev=['\"]([^'\"]+)", text)):
        m = re.match(r"([a-z]+|nvme\d+n\d+)", os.path.basename(os.path.realpath(path)))
        if path.startswith("/dev/") and m:
            names[m[1]] = True
    return names


def sata(name):
    """(ata8, how Linux saves power on that connection) or None"""
    real = os.path.realpath(f"/sys/block/{name}")
    port, host = re.search(r"/(ata\d+)/", real), re.search(r"/(host\d+)/", real)
    if not port:
        return None
    return port[1], read(f"/sys/class/scsi_host/{host[1]}/link_power_management_policy") if host else ""


def standing(log, found):
    """Everything that doesn't need watching. Fills the log and the findings."""
    add = log.add
    add("THE COMPUTER")
    model = re.search(r"model name\s*:\s*(.+)", read("/proc/cpuinfo"))
    mem = table("/proc/meminfo")
    system = re.search(r'PRETTY_NAME="?([^"\n]+)', read("/etc/os-release"))
    add(f"  System:      {system[1] if system else '?'}, kernel {platform.release()}")
    add(f"  Processor:   {model[1] if model else '?'}, {os.cpu_count()} threads")
    add(f"  Memory:      {size(mem.get('MemTotal', 0))}, swap {size(mem.get('SwapTotal', 0))}")
    add(f"  Running for: {span(float(read('/proc/uptime', '0').split()[0]))}")
    keep = [w for w in read("/proc/cmdline").split() if re.match(
        r"(isolcpus|nohz|rcu_nocbs|intel_iommu|amd_iommu|iommu|vfio|hugepages|default_hugepagesz|pcie|video|"
        r"nomodeset|mitigations|clocksource|tsc|maxcpus|nosmt|processor\.|intel_idle|preempt|transparent_hugepage)", w)]
    add(f"  Boot words:  {' '.join(keep) or 'nothing special'}")

    # the clock
    base = "/sys/devices/system/clocksource/clocksource0/"
    clock, others = read(base + "current_clocksource"), read(base + "available_clocksource")
    add(f"  Clock:       {clock} (available: {others})")
    if clock in ("hpet", "acpi_pm"):
        found.add(85, "The computer is using a slow clock",
                  f"Linux gave up on the processor's own clock and uses '{clock}'. Everything that asks for the time gets slow, which is "
                  "nearly everything. It lasts until the next restart.",
                  "Restarting fixes it for a while. A BIOS update often fixes it for good.")

    # processor speed
    f = "/sys/devices/system/cpu/cpu0/cpufreq/"
    driver, governor = read(f + "scaling_driver"), read(f + "scaling_governor")
    low, high = number(f + "scaling_max_freq", 0), number(f + "cpuinfo_max_freq", 0)
    profile = read("/sys/firmware/acpi/platform_profile")
    add(f"  Speed rules: driver {driver or '?'}, mode {governor or '?'}, preference "
        f"{read(f + 'energy_performance_preference') or '-'}, profile {profile or '-'}, limit {low // 1000} of {high // 1000} MHz")
    if governor == "powersave" and driver in ("acpi-cpufreq", "intel_cpufreq", "amd-pstate"):
        found.add(80, "The processor is locked at its lowest speed", f"Its mode is 'powersave', which with the driver '{driver}' never speeds up.",
                  "Settings > Power > Power Mode, choose Balanced or Performance.")
    if high and low and low < high * 0.7:
        found.add(75, "Something limits the processor's speed", f"It may only reach {low // 1000} of its {high // 1000} MHz.",
                  "Settings > Power > Power Mode, choose Balanced or Performance.")

    # cores that are kept away from the desktop
    online = cpus(read("/sys/devices/system/cpu/online"))
    present = cpus(read("/sys/devices/system/cpu/present"))
    if present - online:
        found.add(60, f"{len(present - online)} processor threads are switched off", f"Only {len(online)} of {len(present)} are in use.",
                  "If you didn't do this on purpose, a restart brings them back.")
    vms = [d for d in glob.glob("/proc/[0-9]*") if read(f"{d}/comm").startswith("qemu-system")]
    for part in ("user.slice", "system.slice"):
        allowed = cpus(read(f"/sys/fs/cgroup/{part}/cpuset.cpus.effective"))
        if allowed and len(allowed) < len(online):
            found.add(75 if not vms else 50, "Your programs may only use part of the processor",
                      f"{part} is held to {len(allowed)} of {len(online)} threads" + (", with no VM running." if not vms else " while a VM runs."),
                      "This is usually set for a VM and should be undone when the VM stops.")
            break
    iso = cpus(read("/sys/devices/system/cpu/isolated"))
    if iso:
        found.add(55, f"{len(iso)} of {len(online)} processor threads are reserved", "A boot setting (isolcpus) keeps normal programs off them.",
                  "This helps VMs but leaves less for everything else.")

    # graphics
    add("")
    add("GRAPHICS")
    all_cards = cards()
    for c in all_cards:
        add(f"  {c['slot']}  {c['maker']} {c['id']}, driver {c['driver'] or 'NONE'}{', main card' if c['boot'] else ''}, {c['power'] or '?'}, {c['link']}")
        if not c["driver"]:
            found.add(70, f"The {c['maker']} graphics card has no driver",
                      f"No driver is running the card at {c['slot']}. After a VM used it, this means Ubuntu did not get it back.",
                      "A restart brings it back. Send me this log so that Virt Menu can be fixed.")
    draws = desktop_drawing()
    add(f"  Desktop is drawn by: {'a graphics card' if draws else 'the PROCESSOR, not a graphics card' if draws is False else 'could not tell'}")
    if draws is False:
        found.add(90, "Your desktop is drawn by the processor instead of a graphics card",
                  "The desktop has no graphics card open for drawing, so every window, video and web page is much slower.",
                  "This happens when a card is not handed back after a VM, or its driver did not load. A restart usually helps.")
    add(f"  VMs running now: {len(vms)}")

    # disks
    add("")
    add("DISKS")
    tool = any(os.path.exists(f"{d}/smartctl") for d in ("/usr/sbin", "/usr/bin", "/sbin"))
    uses, vm_disks = disk_uses(), used_by_vms()
    for name in disks():
        kind = "hard disk" if number(f"/sys/block/{name}/queue/rotational") else "SSD"
        line, bad = smart(name)
        add(f"  {name:9} {kind:9} {size(number(f'/sys/block/{name}/size', 0) * 512):>10}  {read(f'/sys/block/{name}/device/model')}  health: {line or ('no report' if tool else 'not checked (smartmontools not installed)')}")
        link = sata(name)
        more = [f"firmware {v}" for v in [smart.firmware.get(name) or read(f"/sys/block/{name}/device/rev") or read(f"/sys/block/{name}/device/firmware_rev")] if v]
        more += [f"connection {link[0]}, power saving {link[1] or '?'}"] if link else []
        more += ["a VM's settings use this disk"] if name in vm_disks else []
        if more:
            add(f"            {', '.join(more)}")
        for line in uses.get(name, []):
            add(f"            {line}")
        if bad:
            found.add(88, f"The disk {name} is wearing out or failing", f"Its own health report says: {bad}.", "Back up what is on it now, then replace it.")
    seen = set()
    for line in read("/proc/mounts").splitlines():
        dev, where, kind, options = line.split()[:4]
        if not dev.startswith("/dev/") or dev in seen or kind in ("squashfs", "iso9660", "udf", "vfat") or dev.startswith("/dev/loop"):
            continue
        seen.add(dev)
        where = where.replace("\\040", " ")
        try:
            s = os.statvfs(where)
        except OSError:
            continue
        total, free = s.f_blocks * s.f_frsize, s.f_bavail * s.f_frsize
        where = private_place(where)                        # names of drives can be private
        add(f"  {where:24} {kind:6} {size(free)} free of {size(total)}{', READ-ONLY' if 'ro' in options.split(',') else ''}")
        if total and (free < total * 0.03 or (where == "/" and free < 3 * GIB)):
            found.add(65, f"{where} is almost full", f"Only {size(free)} of {size(total)} is free.", "Free some space. A full disk makes everything slow and can stop programs.")
        if s.f_files and s.f_favail < s.f_files * 0.01:
            found.add(65, f"{where} can hold almost no more files", f"{s.f_favail} files are left.", "Delete folders with very many small files.")
        if where == "/" and "ro" in options.split(","):
            found.add(95, "The system disk went read-only", "Linux does that after disk errors.", "Back up now and check the disk.")
    raid = read("/proc/mdstat")
    if re.search(r"(resync|recovery|check|reshape)\s*=", raid):
        found.add(60, "A RAID is being checked or rebuilt", "This keeps the disks busy until it is done.", "It ends by itself.")

    # leftovers
    add("")
    add("LEFTOVERS")
    left = []
    for d in ("/dev/shm", "/run/shm"):
        if os.path.islink(d) or not os.path.isdir(d):
            continue
        for e in os.scandir(d):
            try:
                s = e.stat(follow_symlinks=False)
            except OSError:
                continue
            if s.st_blocks * 512 > 10 * MIB:
                left.append((s.st_blocks * 512, e.name))
    for n, name in sorted(left, reverse=True)[:10]:
        add(f"  shared memory {size(n):>8}  {name}")
    if sum(n for n, _ in left) > 2 * GIB:
        found.add(40, "Leftover files hold memory", f"{size(sum(n for n, _ in left))} in /dev/shm.", "Send me this log so I can see which program left them.")
    huge = mem.get("Hugetlb", 0)
    add(f"  memory set aside in huge pages: {size(huge)}")
    if huge > mem.get("MemTotal", 1) * 0.1 and not vms:
        found.add(55, "Memory is set aside for a VM that isn't running", f"{size(huge)} is reserved as huge pages.", "It should be given back when the VM stops.")
    out = run(["systemctl", "--failed", "--plain", "--no-legend"], 15)
    bad = [line.split()[0] for line in (out or "").splitlines() if line.split()]
    add(f"  services that failed: {', '.join(bad[:12]) or 'none'}")
    restarts = []
    out = run(["systemctl", "show", "*.service", "-p", "Id,NRestarts"], 15)
    for block in (out or "").split("\n\n"):
        p = dict(x.split("=", 1) for x in block.splitlines() if "=" in x)
        if p.get("NRestarts", "0").isdigit() and int(p.get("NRestarts", 0)) >= 20:
            restarts.append(f"{p.get('Id')} ({p['NRestarts']} times)")
    if restarts:
        add(f"  services that keep restarting: {', '.join(restarts[:8])}")
        found.add(45, "A service keeps crashing and starting again", ", ".join(restarts[:4]) + ".", "Send me this log.")
    add("")
    return all_cards, vms


KERNEL = [
    # kind, score, few are fine, pattern, title, advice
    ("frozen", 88, 0, r"blocked for more than \d+ seconds|soft lockup|hard LOCKUP|rcu.{0,40}(detected|self-detected) stall",
     "Linux itself reported that something froze", "The lines in the log show what it was waiting for."),
    ("disk", 86, 0, r"I/O error(?!.{0,12}dev (sr|fd|loop)\d)|nvme.{0,20}I/O.{0,60}timeout|nvme.{0,40}(controller is down|resetting controller)|ata\d+.{0,20}(failed command|hard resetting link|SError)|critical (medium|target) error|EXT4-fs error|BTRFS error|XFS.{0,30}[Cc]orrupt",
     "A disk is making errors", "Back up first. Then check the disk's cable, or replace the disk."),
    ("graphics", 80, 0, r"NVRM: Xid|NVRM:.{0,60}(fallen off the bus|RmInitAdapter failed)|amdgpu.{0,80}(ring \S+ timeout|GPU reset)|GPU HANG|nouveau.{0,60}(fault|timed out|SCHED_ERROR)",
     "The graphics card or its driver had errors", "This often freezes the picture. The Xid number in the log says what went wrong."),
    ("memory", 78, 0, r"Out of memory: Killed|oom-kill:|page allocation failure|page allocation stalls",
     "Linux ran out of memory and closed programs", "Give the VMs less memory, or close programs before starting one."),
    ("hardware", 72, 5, r"\[Hardware Error\]|mce:.{0,30}(error|Error)|AER:.{0,60}error|PCIe Bus Error|EDAC.{0,30}(CE|UE) ",
     "The hardware reported errors", "Often a card that isn't firmly in its slot, unstable memory settings (XMP), or PCIe power saving."),
    ("heat", 76, 0, r"temperature (is )?above threshold|clock throttled|critical temperature",
     "The processor got too hot and slowed itself down", "Clean the fans and check that the cooler sits well."),
    ("clock", 70, 0, r"[Mm]arking (clocksource '?tsc|TSC).{0,20}unstable|TSC found unstable",
     "Linux stopped trusting the processor's clock", "This makes everything slower until a restart. A BIOS update often helps."),
    ("card handover", 74, 0, r"vfio-pci.{0,60}(not ready|timed out|reset fail|Unable to change power|can't change power)|not ready \d+ms after|DMAR:.{0,90}[Ff]ault|AMD-Vi:.{0,60}(IO_PAGE_FAULT|timed out)",
     "Trouble with a card that is passed to a VM", "Send me this log so that Virt Menu can be fixed."),
    ("usb", 50, 20, r"usb \S+: (reset \S+ USB device|device descriptor read|device not accepting address|unable to enumerate)",
     "A USB device keeps dropping out", "Unplug USB devices one at a time to find it."),
]


def failing_disks(lines):
    """Which disks the kernel's lines are about, in words."""
    ports = {}
    for name in disks():
        link = sata(name)
        if link:
            ports[link[0]] = name
    hit, count = collections.Counter(), collections.Counter()
    for h in lines:
        m = re.search(r"\bdev (sd[a-z]+|nvme\d+n\d+)|\b(ata\d+)[.:]|\b(nvme\d+)[:n]", h)
        if m:
            hit[m[1] or ports.get(m[2]) or m[2] or f"{m[3]}n1"] += 1
        if "resetting link" in h:
            count["resets"] += 1
    text = []
    for name, _n in hit.most_common(2):
        model = read(f"/sys/block/{name}/device/model")
        text.append(f"{name} ({model})" if model else name)
    return " and ".join(text), count["resets"], [n for n, _ in hit.most_common(2)]


def kernel_log(log, found, began):
    """Looks through Linux's own log, for this start of the computer and the four before it."""
    add = log.add
    add("")
    add("LINUX'S OWN LOG (errors, for this start of the computer and the four before)")
    now_boot, earlier, any_out = {}, {}, False
    for boot in range(0, -5, -1):
        cmd = ["journalctl", "-k", "-b", str(boot), "--no-hostname", "-o", "short-iso", "-q", "--no-pager"]
        out = run(cmd, 40)
        if not out:
            if boot == 0:
                out = run(["dmesg", "--time-format", "iso"], 20)
            if not out:
                continue
        any_out = True
        for kind, _s, few, rx, _t, _a in KERNEL:
            hits = [x for x in out.splitlines() if re.search(rx, x)]
            if len(hits) > few:
                (now_boot if boot == 0 else earlier).setdefault(kind, []).append((boot, hits))
    if not any_out:
        add("  could not be read (run with sudo)")
        return
    if not now_boot and not earlier:
        add("  no known errors")
    for kind, score, _few, _rx, title, advice in KERNEL:
        for where, factor, when in ((now_boot, 1, "since the computer started"), (earlier, 0.8, "before an earlier restart")):
            for boot, hits in where.get(kind, []):
                add(f"  {kind}, {'this start' if boot == 0 else f'{-boot} start(s) ago'}: {len(hits)} lines")
                for h in hits[:3] + (hits[-3:] if len(hits) > 6 else []):
                    add(f"      {h[:230]}")
            total = sum(len(h) for _b, h in where.get(kind, []))
            if total and not (where is earlier and kind in now_boot):     # listed once is enough
                recent = False
                if where is now_boot:
                    stamp = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(began))
                    recent = where[kind][0][1][-1][:19].replace(",", ".") >= stamp
                if kind == "disk":
                    lines = [x for _b, h in where[kind] for x in h]
                    who, resets, disk_names = failing_disks(lines)
                    if who:
                        title = f"The disk {who} is making errors"
                    if resets:
                        advice = (f"Its connection dropped {resets} times. Each time, everything that needs this disk stands still. "
                                  "Back it up first. Then try another SATA cable and another port.")
                    for d in disk_names:
                        link = sata(d)
                        if link and link[1] not in ("", "max_performance"):
                            advice += f" Linux saves power on this connection ({link[1]}), which some disks can't stand."
                found.add(min(99, score * factor + (10 if recent else 0)), title,
                          f"{total} line{'s' if total > 1 else ''} {'during this check' if recent else when}.", advice)
    out = run(["journalctl", "--since", "-10min", "-q", "--no-pager", "-o", "cat"], 40)
    n = out.count("\n") if out else 0
    add(f"  messages in the whole system log in the last 10 minutes: {n}")
    if n > 20000:
        who = collections.Counter()
        out = run(["journalctl", "--since", "-10min", "-q", "--no-pager", "-o", "short", "--no-hostname"], 40)
        for line in (out or "").splitlines():
            m = re.match(r"\w+ +\d+ [\d:]+ ([^\s:\[]+)", line)
            if m:
                who[m[1]] += 1
        top = ", ".join(f"{a} ({b})" for a, b in who.most_common(3))
        add(f"  most of them from: {top}")
        found.add(62, "Something is flooding the system log", f"{n} messages in 10 minutes, mostly from {top}.", "Send me this log.")


# ---------------------------------------------------------------- watching

class Starts(threading.Thread):
    """Linux tells us about every program that starts, also those that are gone a moment later. Needs root."""

    def __init__(self):
        super().__init__(daemon=True)
        self.programs, self.threads = collections.Counter(), collections.Counter()   # (what, started by) and started by
        self.ok = False
        self.parents = {}                       # program id -> (started by, when)

    def run(self):
        try:
            s = socket.socket(socket.AF_NETLINK, socket.SOCK_DGRAM, 11)     # 11: the kernel's connector
            s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * MIB)
            s.bind((0, 1))                                                  # 1: news about processes
            ask = struct.pack("=IIIIHHI", 1, 1, 0, 0, 4, 0, 1)
            s.send(struct.pack("=IHHII", 16 + len(ask), 3, 0, 0, 0) + ask)
        except (OSError, AttributeError):
            return
        self.ok = True
        while True:
            try:
                x = s.recv(4096)
            except OSError:                     # more news than we could take: go on with the next
                continue
            if len(x) < 68:
                continue
            what, = struct.unpack_from("=I", x, 36)
            a, b, c, d = struct.unpack_from("=IIII", x, 52)
            if what == 1:                       # a, b: thread and program that start; c, d: the new ones
                if d == b:
                    self.threads[read(f"/proc/{b}/comm") or "?"] += 1
                else:
                    self.parents[d] = read(f"/proc/{b}/comm") or "?"
            elif what == 2:                     # program b becomes something else
                name = read(f"/proc/{b}/comm") or "gone too fast to see"
                self.programs[name, self.parents.get(b, "?")] += 1
            elif what == 0x80000000 and a == b:
                self.parents.pop(b, None)

    def report(self, log, found, w):
        add, sec = log.add, w["seconds"]
        add("")
        add("PROGRAMS THAT WERE STARTED DURING THE CHECK")
        if not self.ok:
            add("  could not be followed (run with sudo)")
            return
        for (name, by), n in self.programs.most_common(20):
            add(f"  {n:7} times  {name}, started by {by}")
        if not self.programs:
            add("  none")
        for by, n in self.threads.most_common(5):
            if n >= 20:
                add(f"  {n:7} new threads inside {by}")
        both = collections.Counter()
        for (name, _by), n in self.programs.items():
            both[name] += n
        clip = both["wl-paste"] + both["wl-copy"]
        if clip > 20 and clip / sec > 0.3:
            by = collections.Counter({b: n for (name, b), n in self.programs.items() if name in ("wl-paste", "wl-copy")}).most_common(1)[0][0]
            found.add(56, "The clipboard helper is started again and again", f"wl-paste or wl-copy ran {clip} times in {span(sec)}, started by {by}.",
                      "On the Ubuntu desktop each start can take the focus away for a moment, which feels like stuttering or lost typing. "
                      "If it is Deskflow, turn off its wl-clipboard setting and see if that helps.")
        for (name, by), n in self.programs.most_common(1):
            if n / sec > 15 and name not in ("wl-paste", "wl-copy"):
                found.add(52, f"{by} keeps starting {name}", f"{n} times in {span(sec)}.", "Usually a script or program caught in a loop.")


def deskflow(log, found, net, w):
    """Deskflow draws the mouse of other computers, so its connection matters as much as its work."""
    names = [n for n in w["procs"] if n.lower().startswith("deskflow")]
    here = any(read(f"{d}/comm").startswith("deskflow") for d in glob.glob("/proc/[0-9]*"))
    pack = run(["dpkg-query", "-W", "-f", "${Package} ${Version}\n", "deskflow", "libportal1", "gnome-shell", "wl-clipboard", "libei1"], 15) or ""
    if not here and "deskflow" not in pack and not names:
        return
    add = log.add
    add("")
    add("DESKFLOW")
    add(f"  running: {'yes' if here else 'no'}")
    versions = [" ".join(x.split()) for x in pack.splitlines() if len(x.split()) == 2]
    add(f"  installed: {', '.join(versions) or 'not as an Ubuntu package'}")
    out = run(["flatpak", "list", "--system", "--columns=application,version"], 15) or ""
    flat = [" ".join(x.split()) for x in out.splitlines() if "deskflow" in x.lower()]
    if flat:
        add(f"  as Flatpak: {', '.join(flat)}")
    kinds = set()
    for line in (run(["loginctl", "list-sessions", "--no-legend"], 10) or "").splitlines():
        if line.split():
            kinds.add((run(["loginctl", "show-session", line.split()[0], "-p", "Type", "--value"], 10) or "").strip())
    add(f"  desktop session: {', '.join(sorted(kinds & {'wayland', 'x11'})) or 'unknown'}")
    cpu = sum(w["procs"][n][0] for n in names)
    add(f"  processor time: {cpu:.1f} s, at most {max([w['procs'][n][3] for n in names] or [0]):.0f}% of a core")
    if net.share:
        times = sorted(b for _a, b in net.share)
        late = [b for _a, b in net.share if b > 30]
        add(f"  answers from the other computers: usually {times[len(times) // 2]:.0f} ms, at most {times[-1]:.0f} ms, sent again {net.share_lost} times")
        if len(late) >= 3 and len(late) > len(times) * 0.2:
            found.add(54, "Deskflow's connection to another computer is slow", f"An answer took more than 30 ms in {len(late) / len(times):.0%} of the checks, up to {times[-1]:.0f} ms.",
                      "The shared mouse then moves in jerks, while this computer itself is fine. Wi-Fi on the other computer is the usual cause.")
    elif here:
        add("  no connection to another computer was seen")


class Kernel(threading.Thread):
    """Listens to Linux's own messages while we watch, so that an error can be laid next to a slow moment."""

    def __init__(self):
        super().__init__(daemon=True)
        self.q, self.hits = queue.Queue(), []

    def run(self):
        try:
            fd = os.open("/dev/kmsg", os.O_RDONLY)
            os.lseek(fd, 0, os.SEEK_END)
        except OSError:
            return
        while True:
            try:
                text = os.read(fd, 8192).decode("utf-8", "replace")
            except BrokenPipeError:             # some messages were overwritten before we read them
                continue
            except OSError:
                return
            self.take(text.split(";", 1)[-1].split("\n")[0])

    def take(self, text):
        for kind, _s, _f, rx, *_ in KERNEL:
            if re.search(rx, text):
                self.q.put((time.time(), kind, text))
                return


def watch(log, minutes, beside, sensors, programs, net, kernel):
    samples, slow_marks = [], []
    procs = collections.defaultdict(lambda: [0.0, 0, 0, 0.0])   # name -> cpu seconds, read, written, peak %
    blame = collections.defaultdict(collections.Counter)
    irqs = collections.Counter()
    stop = {"now": False}

    def ask_stop(*_):
        stop["now"] = True
    signal.signal(signal.SIGINT, ask_stop)
    signal.signal(signal.SIGTERM, ask_stop)
    try:
        listen = sys.stdin.isatty()
    except (AttributeError, ValueError):
        listen = False

    cores = os.cpu_count() or 1
    programs.look(STEP)
    old = (cpu_times(), pressure(), table("/proc/vmstat"), disks(), interrupts(), sensors.throttled())
    first_mem = table("/proc/meminfo")
    lan, lan_total = cards_traffic(), {}
    physical = {k for k in lan if card_kind(k) in ("network card", "Wi-Fi")}
    began = last = time.monotonic()
    asleep = time.clock_gettime(time.CLOCK_BOOTTIME) - last
    end = began + minutes * 60
    log.add("MINUTE BY MINUTE (net in and out are in MB each second)")
    log.add("  time      cpu%  1core%  wait: cpu  disk  memory   free mem  temp  net in  net out  visitors   what stood out")
    n, shown = 0, 0.0
    while time.monotonic() < end and not stop["now"]:
        left = last + STEP - time.monotonic()
        if left > 0:
            if listen:
                try:
                    if select.select([sys.stdin], [], [], left)[0]:
                        if not sys.stdin.readline():
                            listen = False
                        else:
                            slow_marks.append(time.time())
                            log.add(f"  {time.strftime('%H:%M:%S')}  >>> you pressed Enter: it is slow now")
                            print("\r  Noted: slow now." + " " * 50)
                        continue
                except (OSError, InterruptedError):
                    continue
            else:
                time.sleep(left)
                if stop["now"]:
                    break
        now = time.monotonic()
        dt = now - last
        sleep = time.clock_gettime(time.CLOCK_BOOTTIME) - now
        slept, asleep = sleep - asleep > 1, sleep
        last = now
        new = (cpu_times(), pressure(), table("/proc/vmstat"), disks(), interrupts(), sensors.throttled())
        used = programs.look(dt)
        mem = table("/proc/meminfo")
        s = {"t": time.time(), "dt": dt, "flags": []}
        flag = s["flags"].append

        # processor
        delta = {k: [max(0, b - a) for a, b in zip(old[0][0].get(k, v), v)] for k, v in new[0][0].items()}
        total = sum(delta["cpu"]) or 1
        idle = delta["cpu"][3] + delta["cpu"][4]
        s["cpu"] = 100 * (total - idle) / total
        s["irq"] = 100 * (delta["cpu"][5] + delta["cpu"][6]) / total
        s["core"] = max([100 * (sum(v) - v[3] - v[4]) / (sum(v) or 1) for k, v in delta.items() if k != "cpu"] or [0])
        s["forks"] = (new[0][1] - old[0][1]) / dt
        s["psi"] = {k: min(100, (new[1][k] - old[1].get(k, 0)) / (dt * 1e4)) for k in new[1]}
        cpu_wait, io_wait, mem_wait = (s["psi"].get((k, "some"), 0) for k in ("cpu", "io", "memory"))
        per = collections.Counter()
        for name, _pid, cpu, r, w in used:
            per[name] += cpu
            p = procs[name]
            p[0] += cpu * dt / 100
            p[1] += r
            p[2] += w
        for name, cpu in per.items():
            procs[name][3] = max(procs[name][3], cpu)
        s["top"] = per.most_common(3)
        s["unseen"] = s["cpu"] - sum(per.values()) / cores
        if s["cpu"] >= 88 or cpu_wait >= 50:
            flag("processor")
            for name, cpu in per.most_common(8):
                blame["processor"][name] += cpu * dt / 100
        desk = max([per[d] for d in DESKTOPS] or [0])
        if desk >= 70:
            flag("desktop")
        for name, _pid, cpu, _r, _w in used:
            if cpu >= 92 and not name.startswith("qemu"):
                flag("one core")
                blame["one core"][name] += dt
                break

        # disks
        s["disk"] = {}
        for name, v in new[3].items():
            d = [b - a for a, b in zip(old[3].get(name, v), v)]
            ops = d[0] + d[2]
            wait = (d[1] + d[3]) / ops if ops else 0
            busy = min(100, d[6] / (dt * 10))
            s["disk"][name] = (busy, wait, (d[4] + d[5]) * 512 / dt)
            slow_ms = 150 if number(f"/sys/block/{name}/queue/rotational") else 40
            jammed = busy >= 95 and ops == 0            # busy but nothing comes back
            if (busy >= 60 and wait >= slow_ms) or (busy >= 90 and io_wait >= 25) or jammed:
                flag("disk")
                s["slow_disk"] = name
                blame["disks"][name] += dt
                s["wait"] = max(s.get("wait", 0), wait)
        if "disk" in s["flags"]:
            for name, _pid, _c, r, w in used:
                if name != "[kworker]":     # writes for others, and those are counted already
                    blame["disk"][name] += r + w
        if io_wait >= 40 and "disk" not in s["flags"]:
            flag("waiting for disk")
            for name, _pid, _c, r, w in used:
                if name != "[kworker]":
                    blame["disk wait"][name] += r + w
        if log.since and now - log.since > 2:
            flag("disk write stuck")

        # memory
        swap_in = (new[2].get("pswpin", 0) - old[2].get("pswpin", 0)) * PAGE / dt
        s["avail"], s["swap_in"] = mem.get("MemAvailable", 0), swap_in
        traffic, s["net"] = cards_traffic(), {}
        for k, v in traffic.items():
            d = [max(0, b - a) for a, b in zip(lan.get(k, v), v)]
            s["net"][k] = (d[0] / dt, d[1] / dt)
            lan_total[k] = tuple(a + b for a, b in zip(lan_total.get(k, (0, 0, 0)), d))
        lan = traffic
        s["in"], s["out"] = (sum(s["net"].get(k, (0, 0))[i] for k in physical) for i in (0, 1))
        s["reclaim"] = (sum(v for k, v in new[2].items() if k.startswith("allocstall") or k == "compact_stall")
                        - sum(v for k, v in old[2].items() if k.startswith("allocstall") or k == "compact_stall")) / dt
        if mem_wait >= 5 or swap_in > 8 * MIB or s["avail"] < mem.get("MemTotal", 1) * 0.04:
            flag("memory")

        # heat and speed
        heat = sensors.heat()
        s["heat"] = heat
        s["mhz"] = sensors.speed()
        if new[5] > old[5] or heat.get("processor", 0) >= 97:
            flag("heat")
        if s["core"] >= 80 and sensors.top_freq and s["mhz"] * 1000 < sensors.top_freq * 0.45:
            flag("low speed")
        for k, v in new[4].items():
            rate = (v - old[4].get(k, v)) / dt
            if rate > irqs[k]:
                irqs[k] = rate
        if s["irq"] >= 8 or s["irq"] * cores >= 60:
            flag("interrupts")
        if s["forks"] >= 300:
            flag("many short programs")
        if slept:
            flag("was asleep")
        elif dt > STEP + 1.5:
            flag(f"everything stood still for {dt - STEP:.0f} s")
            s["freeze"] = dt - STEP
        while True:
            try:
                when, kind, text = kernel.q.get_nowait()
            except queue.Empty:
                break
            kernel.hits.append((when, kind, text))
            if f"{kind} error" not in s["flags"]:
                flag(f"{kind} error")
            if sum(k == kind for _w, k, _t in kernel.hits) <= 30:
                log.add(f"  {time.strftime('%H:%M:%S', time.localtime(when))}  >>> Linux says: {text[:200]}")
        old = new
        samples.append(s)
        n += 1

        if s["flags"] or now - shown >= 10:
            shown = now
            what = ", ".join(s["flags"])
            who = ", ".join(f"{a} {b:.0f}%" for a, b in s["top"] if b >= 5)
            if s.get("slow_disk"):
                b, w, r = s["disk"][s["slow_disk"]]
                what += f" ({s['slow_disk']} {b:.0f}% busy, {w:.0f} ms, {r / MIB:.0f} MB/s)"
            log.add(f"  {time.strftime('%H:%M:%S')}  {s['cpu']:4.0f}  {s['core']:5.0f}  {cpu_wait:9.0f}  {io_wait:4.0f}  {mem_wait:6.0f}  "
                    f"{size(s['avail']):>9}  {heat.get('processor', 0):3.0f}C  "
                    f"{s['in'] / MIB:6.2f}  {s['out'] / MIB:7.2f}  {net.looks[-1][2] if net.looks else 0:8}   {what}{' | ' if what and who else ''}{who}")
        if sys.stdout.isatty():
            to_go = max(0, end - now)
            print(f"\r  {int(to_go // 60)}:{int(to_go % 60):02d} to go   processor {s['cpu']:3.0f}%   "
                  f"{(', '.join(s['flags']) or 'nothing odd right now')[:44]:44}", end="", flush=True)
    if sys.stdout.isatty():
        print()
    return {"samples": samples, "marks": slow_marks, "procs": procs, "blame": blame, "irqs": irqs,
            "first_mem": first_mem, "net_total": lan_total, "seconds": time.monotonic() - began, "cores": cores}


# ---------------------------------------------------------------- what it means

def judge(w, log, found, beside, programs, all_cards, vms):
    s, n = w["samples"], len(w["samples"])
    if not n:
        return
    top_ram = table("/proc/meminfo")

    def share(name):
        hit = [x for x in s if name in x["flags"]]
        return hit, len(hit) / n

    def score(base, part):
        return base + 25 * min(1, part * 2)     # half of the time or more counts fully

    def names(counter, k=3):
        whole = sum(counter.values()) or 1
        return [(a, b / whole) for a, b in counter.most_common(k) if b / whole >= 0.1]

    hit, part = share("processor")
    if len(hit) >= 2:
        who = names(w["blame"]["processor"])
        first = who[0][0] if who else "many small programs"
        found.add(score(65, part), f"The processor is overloaded, mostly by {first}",
                  f"It was full {part:.0%} of the time. Used by: " + ", ".join(f"{a} ({b:.0%})" for a, b in who) + ".",
                  about(first) or "Close that program and see if the slowness goes away.")
    hit, part = share("desktop")
    if len(hit) >= 2:
        found.add(score(60, part), "The desktop itself is struggling", f"It used most of a processor core {part:.0%} of the time, so windows move in jerks.",
                  "Turn off desktop extensions one by one. If the desktop is drawn by the processor, fix that first.")
    hit, part = share("one core")
    if part >= 0.3 and not share("processor")[1] >= 0.3:
        who, t = w["blame"]["one core"].most_common(1)[0]
        found.add(score(30, part), f"{who} keeps one processor core fully busy", f"For {span(t)} of {span(w['seconds'])}.",
                  about(who) or "This may be normal work, or a program caught in a loop.")
    hit, part = share("disk")
    if len(hit) >= 2:
        name = w["blame"]["disks"].most_common(1)[0][0]
        who = [x for x in names(w["blame"]["disk"]) if x[0]]
        text = "Used by: " + ", ".join(f"{a} ({b:.0%})" for a, b in who) + "." if who else \
               "No single program moved much data, which points to the disk itself." if os.geteuid() == 0 else ""
        found.add(score(65, part), f"The disk {name} can't keep up" + (f", mostly because of {who[0][0]}" if who else ""),
                  f"It was jammed {part:.0%} of the time, and one read or write took up to {max(x.get('wait', 0) for x in hit):.0f} ms. {text}",
                  about(who[0][0]) if who else "Look at the disk's health in this log.")
    hit, part = share("waiting for disk")
    if len(hit) >= 3 and part >= 0.25:
        who = names(w["blame"]["disk wait"])
        found.add(score(35, part), "Programs spend much time waiting for a disk",
                  f"In {part:.0%} of the time." + (" Most data was moved by: " + ", ".join(f"{a} ({b:.0%})" for a, b in who) + "." if who else ""),
                  about(who[0][0]) if who else "It can also be a network drive or USB drive.")
    slowest = max(log.waits or [0])
    if log.since:
        slowest = max(slowest, time.monotonic() - log.since)
    log.add(f"  slowest small write to the disk: {slowest * 1000:.0f} ms")
    if slowest > 1.5:
        found.add(70, "Saving a small file took very long", f"Writing a few lines took {slowest:.1f} seconds. Normal is far under 0.1.",
                  "The disk with your home folder is jammed or failing.")
    hit, part = share("memory")
    if len(hit) >= 2:
        big = collections.Counter()
        for p in programs.all.values():
            big[p.name] += p.rss
        text = ", ".join(f"{a} ({size(b)})" for a, b in big.most_common(4))
        found.add(score(70, part), "Memory is short", f"Programs had to wait for memory {part:.0%} of the time. The least that was available: "
                  f"{size(min(x['avail'] for x in s))}. Biggest: {text}.", "Close the biggest ones, or give VMs less memory.")
    hit, part = share("heat")
    if hit:
        found.add(score(65, part), "The processor is too hot and slows itself down",
                  f"In {part:.0%} of the time, up to {max(x['heat'].get('processor', 0) for x in s):.0f} C.", "Clean the fans and check the cooler.")
    hit, part = share("low speed")
    if part >= 0.15 and len(hit) >= 3:
        found.add(score(60, part), "The processor doesn't speed up when it has work",
                  f"It stayed near {sum(x['mhz'] for x in hit) / len(hit):.0f} MHz while busy.",
                  "Settings > Power > Power Mode, choose Performance. If that changes nothing, it is heat, the power supply or a BIOS setting.")
    hit, part = share("interrupts")
    if len(hit) >= 3 and part >= 0.1:
        k, rate = w["irqs"].most_common(1)[0]
        found.add(score(55, part), "A device keeps interrupting the processor", f"The busiest is '{k}' with {rate:.0f} interrupts a second.",
                  "It can be a faulty device or driver. Send me this log.")
    hit, part = share("many short programs")
    if len(hit) >= 3 and part >= 0.1:
        found.add(score(50, part), "Something keeps starting very many short programs", f"Up to {max(x['forks'] for x in s):.0f} a second.",
                  "Usually a script caught in a loop. Send me this log.")
    frozen = [x["freeze"] for x in s if x.get("freeze")]
    if frozen:
        found.add(82, "The whole computer stood still", f"{len(frozen)} time(s), up to {max(frozen):.0f} seconds. Even this program was not allowed to run.",
                  "Causes on this list with a similar time in the log are the first suspects.")
    elif len(beside.hiccups) >= 3:
        found.add(48, "Short hiccups", f"{len(beside.hiccups)} times nothing ran for {max(h for _t, h in beside.hiccups):.1f} seconds or less.",
                  "Usually a driver, or the processor being full.")
    stuck = {k: v for k, v in programs.stuck.items() if not v[2] or v[0] > 20}
    for name, (sec, where, _k) in sorted(stuck.items(), key=lambda x: -x[1][0])[:8]:
        log.add(f"  stuck waiting for hardware: {name}, {sec:.0f} s, in {where or '?'}")
    mine = [(k, v) for k, v in stuck.items() if not v[2]]
    if mine:
        k, v = max(mine, key=lambda x: x[1][0])
        found.add(min(80, 55 + v[0] / 2), f"{k} was stuck waiting for hardware", f"For at least {v[0]:.0f} seconds, in '{v[1] or 'unknown'}'"
                  + (f", and {len(mine) - 1} more program(s)." if len(mine) > 1 else "."),
                  "A program in this state can't be closed. The cause is a disk, a network drive, a graphics card or a driver.")

    # graphics
    if beside.gpu:
        busy = [g[1] for g in beside.gpu]
        full = [g for g in beside.gpu if g[3] and g[2] > g[3] * 0.93]
        log.add(f"  graphics card: on average {sum(busy) / len(busy):.0f}% busy, most {max(busy)}%, "
                f"memory up to {size(max(g[2] for g in beside.gpu))} of {size(max(g[3] for g in beside.gpu))}")
        if len(full) > len(beside.gpu) * 0.2:
            found.add(66, "The graphics card's memory is full", f"{size(full[-1][2])} of {size(full[-1][3])} is used, so pictures move through slower memory.",
                      "Close browser windows, games or the AI model.")
        if sum(b >= 95 for b in busy) > len(busy) * 0.4:
            found.add(58, "The graphics card is fully busy", f"At its limit in {sum(b >= 95 for b in busy) / len(busy):.0%} of the checks.",
                      "Close videos, games or programs that use the card.")
    for why, k in beside.gpu_reasons.items():
        log.add(f"  graphics card: {why}, {k} times")
        if k >= 3 or "no answer" in why:
            found.add(68, "The graphics card has a problem", f"{why[0].upper() + why[1:]}, {k} times.", "Check the card's fans and power cable. If it gives no answer, only a restart helps.")

    # network
    good = [p for p in beside.ping if p is not None]
    if len(beside.ping) >= 5:
        lost = 1 - len(good) / len(beside.ping)
        mid = sorted(good)[len(good) // 2] if good else 0
        log.add(f"  router: {mid:.0f} ms, {lost:.0%} lost")
        if good and (lost >= 0.15 or mid > 60):          # a router that never answers simply ignores pings
            found.add(52, "The connection to your router is bad", f"{lost:.0%} of the tests got lost, and an answer took {mid:.0f} ms.",
                      "This makes web pages slow, not the computer. Try a cable or move closer to the router.")
    names_ok = [d for d in beside.dns if d is not None]
    if beside.dns:
        log.add(f"  looking up a web address: {max(names_ok) * 1000:.0f} ms at most" if names_ok else "  looking up a web address: failed")
        if names_ok and sorted(names_ok)[len(names_ok) // 2] > 1:
            found.add(50, "Looking up web addresses is slow", f"It took {max(names_ok):.1f} seconds.", "Pages start slowly. Try another DNS server, such as your router's default.")

    # programs that grow, and memory nobody owns
    for p in programs.all.values():
        grown, seen = p.rss - p.first_rss, time.monotonic() - p.seen
        if grown > 400 * MIB and p.rss > p.first_rss * 1.3 and seen > 60 and not p.name.startswith("qemu"):
            found.add(47, f"{p.name} keeps taking more memory", f"It grew by {size(grown)} in {span(seen)}, to {size(p.rss)}.",
                      about(p.name) or "If it never stops growing, the program has a fault.")
    m = top_ram
    owned = sum(m.get(k, 0) for k in ("MemFree", "Buffers", "Cached", "SwapCached", "AnonPages", "Slab", "PageTables", "KernelStack", "Percpu", "Hugetlb"))
    lost = m.get("MemTotal", 0) - owned
    log.add("")
    log.add("MEMORY AT THE END")
    log.add(f"  total {size(m.get('MemTotal', 0))}, available {size(m.get('MemAvailable', 0))}, programs {size(m.get('AnonPages', 0))}, "
            f"file cache {size(m.get('Cached', 0) - m.get('Shmem', 0))}, shared {size(m.get('Shmem', 0))}, kernel {size(m.get('Slab', 0))}, "
            f"drivers and other {size(max(0, lost))}, swap used {size(m.get('SwapTotal', 0) - m.get('SwapFree', 0))}")
    log.add(f"  available at the start of the check: {size(w['first_mem'].get('MemAvailable', 0))}")
    if lost > max(6 * GIB, m.get("MemTotal", 0) * 0.15):
        found.add(54, "A driver holds a lot of memory", f"{size(lost)} belongs to no program. This is what a memory leak in a driver looks like.",
                  "A restart gives it back. Send me this log.")

    # tables
    log.add("")
    log.add("PROGRAMS THAT WORKED MOST")
    log.add("  processor time   peak%      read   written   program")
    rows = sorted(w["procs"].items(), key=lambda x: -x[1][0])[:18]
    rows += [r for r in sorted(w["procs"].items(), key=lambda x: -(x[1][1] + x[1][2]))[:8] if r not in rows and r[1][1] + r[1][2] > MIB]
    for name, (cpu, r, wr, peak) in rows:
        log.add(f"  {cpu:12.1f} s  {peak:5.0f}  {size(r):>8}  {size(wr):>8}   {name}")
    log.add("  (100% is one full processor core)")
    unseen = sum(x["unseen"] for x in s) / n
    if unseen > 5:
        log.add(f"  programs too short to see used about {unseen:.0f}% of the whole processor")
    log.add("")
    log.add("PROGRAMS WITH THE MOST MEMORY")
    big = collections.defaultdict(lambda: [0, 0, 0])
    for p in programs.all.values():
        b = big[p.name]
        b[0] += p.rss
        b[1] += 1
        b[2] += p.threads
    for name, (rss, k, th) in sorted(big.items(), key=lambda x: -x[1][0])[:15]:
        log.add(f"  {size(rss):>8}  {k:3} running, {th:4} threads   {name}")
    log.add("")
    log.add("BUSIEST INTERRUPTS (most in one second)")
    for k, v in w["irqs"].most_common(5):
        log.add(f"  {v:9.0f}  {k}")

    # moments that were marked
    if w["marks"]:
        log.add("")
        log.add("WHEN YOU SAID IT WAS SLOW")
        for t in w["marks"][:20]:
            near = [x for x in s if -12 <= x["t"] - t <= 4]
            flags = collections.Counter(f for x in near for f in x["flags"])
            top = collections.Counter()
            for x in near:
                for a, b in x["top"]:
                    top[a] += b / len(near)
            log.add(f"  {time.strftime('%H:%M:%S', time.localtime(t))}  "
                    f"{', '.join(flags) or 'nothing stood out'}; network in {sum(x['in'] for x in near) / max(1, len(near)) / MIB:.2f}, "
                    f"out {sum(x['out'] for x in near) / max(1, len(near)) / MIB:.2f} MB/s; busiest: {', '.join(f'{a} {b:.0f}%' for a, b in top.most_common(3))}")


def summary(found, w, root, traffic):
    found.sort(key=lambda f: -f[0])
    out = ["WHAT IS SLOWING THIS COMPUTER", f"find-slowdown {VERSION}, {time.strftime('%Y-%m-%d %H:%M')}, watched for {span(w['seconds'])}", ""]
    real = [f for f in found if f[0] >= 45]
    if not real:
        out += ["Nothing was slowing the computer while I watched.", "",
                "If it felt slow just now, send me the log anyway. If it did not, run this again",
                "while it is slow, or let it wait for the slowness:",
                "    python3 find-slowdown.py --watch"]
    else:
        out.append("MOST LIKELY CAUSE")
        for i, (points, title, seen, advice) in enumerate(real):
            if i == 1:
                out += ["", "ALSO FOUND"]
            out += ["", f"  {i + 1}. {title}", f"     {seen}"]
            if advice:
                out.append(f"     {advice}")
    small = [f for f in found if f[0] < 45]
    if small:
        out += ["", "SMALL THINGS"] + [f"  - {t}. {seen}" for _p, t, seen, _a in small]
    out += traffic
    if not root:
        out += ["", "NOTE: this ran without administrator rights, so disk use by program, names of servers and some errors are missing."]
    return out


def main():
    ap = argparse.ArgumentParser(description="Watches this computer and writes down what is slowing it.")
    ap.add_argument("--minutes", type=float, default=3, help="how long to watch (3)")
    ap.add_argument("--watch", action="store_true", help="watch until Ctrl+C, at most 4 hours")
    ap.add_argument("--no-root", action="store_true", help="don't ask for the administrator password")
    a = ap.parse_args()
    here = os.path.realpath(__file__)
    if not os.path.exists("/proc/stat"):
        sys.exit("This program needs Linux.")
    root = os.geteuid() == 0
    if not root and not a.no_root:
        print("To see every program and disk error, this needs your password.")
        try:
            os.execvp("sudo", ["sudo", sys.executable, "-I", here] + sys.argv[1:] + ["--no-root"])
        except OSError:
            print("sudo isn't here, so I go on without it.")
    minutes = 240 if a.watch else min(1440, max(0.1, a.minutes))
    log = Log(os.path.dirname(here), Private())
    began = time.time()
    print("\nfind-slowdown: I only look. Nothing on your computer is changed.\n")
    print("  Use the computer as you normally do, best while it is slow.")
    if sys.stdin.isatty():
        print("  Press Enter in this window each time it feels slow.")
    print("  Press Ctrl+C to stop early. The log is saved either way.\n")

    log.add("DETAILS")
    log.add("")
    found = Findings()
    all_cards, vms = standing(log, found)
    makers = [c for c in all_cards if c["maker"] == "NVIDIA"]
    # Asking an NVIDIA card while it is handed to a VM could get in the way, so then I don't.
    nvidia = bool(makers) and all(c["driver"] == "nvidia" for c in makers) and os.path.exists("/proc/driver/nvidia/version")
    beside, sensors, programs = Beside(nvidia), Sensors(), Programs()
    net, kernel = Net(), Kernel()
    kernel.start()
    starts = Starts()
    starts.start()
    beside.start()
    net.start()
    w = watch(log, minutes, beside, sensors, programs, net, kernel)
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    beside.over = net.over = True
    print("  Looking through Linux's own log...")
    log.add("")
    log.add("MEASUREMENTS")
    judge(w, log, found, beside, programs, all_cards, vms)
    starts.report(log, found, w)
    deskflow(log, found, net, w)
    traffic = judge_network(w, log, found, net)
    kernel_log(log, found, began)
    top = summary(found, w, root, traffic)
    print("\n" + log.clean("\n".join(top)) + "\n")
    if log.finish(top + ["", "=" * 78]):
        print(f"The log is saved here:\n\n    {log.path}\n")
        print("It has no passwords, files, web pages or command lines in it. Your name, the")
        print("computer's name and all network addresses, also of your visitors, are taken out.\nNames of programs and scripts stay in.\n")
    else:
        print(f"The disk is too jammed to finish the log. What there is, is here:\n\n    {log.path}\n")
    sys.stdout.flush()
    os._exit(0)                             # don't wait for helpers that hang


if __name__ == "__main__":
    main()
