"""What is known about a MeshCentral computer, for the remote session screen: asking its agent, and reading the answers. No GTK here. The pages are in session_pages.py, and what runs there
is in session_scripts.py.

One question brings everything that the list beside the screen shows, because each command that an agent runs is also a line in the log of the MeshCentral server. So nothing here asks again by
itself, and a page says how old its answer is. Only lists that must be new, such as the tasks, are asked for when their page opens."""
import base64
import re
import secrets
import shlex
import time

from . import far_mesh, mesh
from . import session_scripts as scripts
from .debug import log
from .mesh import MeshError

LONG, SHORT = 150, 60                           # seconds for all facts at once, and for one list. A slow disk or a package manager with a long list can take its time
GIB = 1 << 30
LITTLE = 10                                     # percent of a disk or of the memory: with less than that free, it is something to look at
HOT = 90                                        # degrees Celsius, where a sensor doesn't say itself what is too hot for it
PROBLEMS_IN_SMART = ("Reallocated_Sector_Ct", "Current_Pending_Sector", "Offline_Uncorrectable", "Reported_Uncorrect")      # what comes before most disks die
LIFELINES = ("mesh agent", "meshagent", "network", "dhcp", "dnscache", "nlasvc", "netprofm", "rpcss", "systemd-resolved", "connman", "iwd", "wpa_supplicant")      # without these, the computer may be out of reach
LATEST = {}                                     # {computer: what its agent said last, and how it went}, for the button Copy report


class Busy(MeshError):
    """Another command of this program runs at the moment, and an agent does one at a time."""


# ------------------------------------------------ asking

def quoted(text):
    """A text inside a PowerShell script. It knows nothing special between single quotes but the quote itself, and it takes the curly ones of a word processor for quotes, too."""
    return "'" + re.sub("(['\u2018\u2019\u201a\u201b])", r"\1\1", text) + "'"


def packed(win, script, mark):
    """(what the agent shall run, its number for the kind of shell).

    Linux gets the script as it is. PowerShell reads its commands line by line from the agent, runs each when it seems complete, and writes its answer in the code page of that Windows. So it gets one
    line that unpacks the real script, and the answer comes back packed as well."""
    if not win:
        return f"{scripts.LINUX_START}echo {mark}\n{script}{scripts.LINUX_END}", 3
    whole = scripts.WINDOWS_START + script + scripts.WINDOWS_END + f"\n[Console]::Out.Write('{mark}:'+[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($VVOUT.ToString()))+':{mark}')"
    return f"Invoke-Expression ([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{base64.b64encode(whole.encode()).decode()}')))", 2


def unpacked(win, text, mark):
    """The lines of an answer, each as a list of its parts. Raises MeshError when it is not whole."""
    if win:
        found = re.search(f"{mark}:([A-Za-z0-9+/=\\s]*):{mark}", text)
        text = base64.b64decode(re.sub(r"\s", "", found[1])).decode("utf-8", "replace") if found else ""
    else:
        text = text.partition(mark + "\n")[2]
    lines = [x.rstrip("\r").split("\t") for x in text.split("\n") if x.strip()]
    if not lines or lines[-1] != ["end"]:
        raise MeshError("The answer of that computer did not come whole. Press Ask again. If that doesn't help, Copy report has what came.")
    return lines[:-1]


def run(server, computer, script, wait=SHORT, as_person=False):
    """Run one of the scripts there with the system's rights, and return the lines of its answer. Not from the window's thread, because it waits.
    as_person: as whoever is signed in at the screen there, if somebody is, and otherwise with the system's rights.

    The agent does one command at a time, and its answers have no name on them but our number, so the lock that installing the helper uses is taken here, too, for this one command."""
    node, win, mark = computer.id, far_mesh.windows(computer), "VV" + secrets.token_hex(8)
    text, kind = packed(win, script, mark)
    if not far_mesh.ONE.acquire(timeout=wait):
        raise Busy("virtual-virtman is still busy with another command, for example an installation on a Mesh computer. Press Ask again in a minute.")
    began, out = time.monotonic(), ""
    try:
        out = _told(server, node, text, kind, wait, as_person)
        lines = unpacked(win, out, mark)
        LATEST[node] = f"answered after {time.monotonic() - began:.1f} s with {len(lines)} lines"
        return lines
    except MeshError as e:
        LATEST[node] = f"failed after {time.monotonic() - began:.1f} s: {e}\nWhat came:\n{out[-3000:]}"
        log.info("MeshCentral: a question to %s failed after %.1f s: %s", computer.name, time.monotonic() - began, e)
        raise
    finally:
        far_mesh.ONE.release()


def _told(server, node, text, kind, wait, as_person=False):
    """Send a command and wait for its own answer. One to an earlier command, which nobody waits for any more, can still come in between and is left out."""
    mine, until = secrets.token_hex(6), time.monotonic() + wait
    told, out = [], []
    with server.lock:
        server.asked["runcommands"], server.asked["msg:runcommands"] = told, out
    if not server.send({"action": "runcommands", "nodeids": [node], "type": kind, "cmds": text, "runAsUser": int(as_person), "reply": True, "responseid": mine}):
        raise MeshError("There is no connection to the MeshCentral server now.")
    while time.monotonic() < until:
        if told and (why := (told[0] or {}).get("result", "no connection")) != "OK":
            raise MeshError("Your account on the MeshCentral server may not run commands on this computer. Whoever runs the server can allow it (Remote Commands)." if why == "Access denied"
                            else f"The MeshCentral server did not pass the question on: {why}.")
        if out:
            if out[0] is None:
                raise MeshError("The connection to the MeshCentral server broke off.")
            if out[0].get("responseid") in (mine, None):
                return out[0].get("result") or ""
            out = []
            with server.lock:
                server.asked["msg:runcommands"] = out
        time.sleep(.05)
    raise MeshError("The agent there did not answer. If that computer has just started, or still works on another command, try again in a minute.")


# ------------------------------------------------ small things

def number(text, otherwise=0):
    try:
        return float(str(text).strip().replace(",", "."))
    except ValueError:
        return otherwise


def size(n):
    """Bytes in words: as disks are labelled in most programs, in units of 1024."""
    n = float(n)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if abs(n) < 1024 or unit == "TiB":
            return f"{n:.0f} {unit}" if unit in ("B", "KiB", "MiB") or n >= 100 else f"{n:.1f} {unit}"
        n /= 1024


def span(seconds):
    """A time in words, in its two largest units."""
    s = int(seconds)
    for one, unit, less, small in ((86400, "day", 3600, "hour"), (3600, "hour", 60, "minute"), (60, "minute", 1, "second")):
        if s >= one:
            a, b = s // one, s % one // less
            return f"{a} {unit}{'s' * (a > 1)}" + (f" {b} {small}{'s' * (b > 1)}" if b else "")
    return f"{s} second{'s' * (s != 1)}"


def many(n, one, more=""):
    return f"{n} {one if n == 1 else more or one + 's'}"


def pairs(line):
    """{name: value} of a line in the way of lsblk -P: NAME="sda" SIZE="1000"."""
    return dict(re.findall(r'([A-Z:-]+)="([^"]*)"', line))


# ------------------------------------------------ everything about one computer

# Who writes errors into the log of Windows that somebody should look at, in small letters: disks and their drivers, file systems, faults that the processor reports, and the crash or the loss of power before the last start.
# Names and not words, because the text is in the language of that Windows
GRAVE_FROM = {"disk", "ntfs", "microsoft-windows-ntfs", "refs", "microsoft-windows-refs", "stornvme", "storahci", "iastora", "iastorac", "iastorvd", "microsoft-windows-storport", "microsoft-windows-whea-logger", "bugcheck",
              "microsoft-windows-wer-systemerrorreporting", "microsoft-windows-kernel-power", "eventlog"}
# The same for what the kernel of a Linux says
GRAVE_WORDS = re.compile(r"I/O error|medium error|critical (target|medium) error|(EXT4|BTRFS|XFS|F2FS)\b.*(error|corrupt)|hardware error|machine check|mce:|out of memory|kernel panic|\bBUG:|\bOops\b|lockup|temperature above|"
                         r"nvme.*(timeout|controller is down|resetting)|ata\d+.*(failed|exception)|md/raid.*fail", re.I)


class Facts:
    """What one computer said about itself. The same names for Windows and Linux, and an empty list or text where it said nothing."""

    def __init__(self, lines, at=None):
        """lines: see unpacked(). at: when they came."""
        self.at = at or time.time()
        self.got = {}                           # {word: [the rest of each line that begins with it]}
        for word, *rest in lines:
            self.got.setdefault(word, []).append(rest)
        one = lambda word, n: ((self.got.get(word) or [[]])[0] + [""] * n)[:n]
        text = lambda word: " ".join(x for x in one(word, 2) if x and x not in ("To Be Filled By O.E.M.", "Default string", "System manufacturer", "System Product Name"))
        self.system, self.version, self.arch = one("os", 3)
        self.model, self.serial, self.board, self.bios = text("model"), one("model", 3)[2], text("board"), ", ".join(filter(None, one("bios", 2)))
        self.cpu, cores, threads, busy = one("cpu", 4)
        self.cpu, self.cores, self.threads, self.busy = " ".join(self.cpu.split()), int(number(cores)), int(number(threads)), busy
        clock, up, self.load = one("time", 3)
        self.clock, self.up = number(clock), number(up)
        self.missing = self.got.get("missing", [])
        self._memory(one)
        self._disks()
        self._network()
        self._rest()

    def lines(self, word):
        """Those that a program there wrote, each as one text."""
        return [" ".join(x) for x in self.got.get(word, ())]

    def _memory(self, one):
        info = {x.split(":")[0]: number(x.split(":")[1].split()[0]) * 1024 for x in self.lines("meminfo") if ":" in x}
        self.memory = (info["MemTotal"], info.get("MemAvailable", info.get("MemFree", 0))) if "MemTotal" in info else tuple(map(number, one("memory", 2)))         # all, free
        self.swap = (info.get("SwapTotal", 0), info.get("SwapFree", 0)) if info else tuple(map(number, one("swap", 2)))
        self.modules = [(a, size(number(b)), c, d) for a, b, c, d in (m + [""] * (4 - len(m)) for m in self.got.get("module", ()))]      # where, how much, how fast, whose
        now = {}
        for x in [*self.lines("dimm"), "Handle end"]:       # dmidecode: a block for each place, which begins with "Handle"
            if x.startswith("Handle"):
                if now.get("Size", "No").split()[0].isdigit():
                    self.modules.append((now.get("Locator", ""), now["Size"].replace("GB", "GiB").replace("MB", "MiB"), now.get("Configured Memory Speed") or now.get("Speed", ""), now.get("Manufacturer", "")))
                now = {}
            elif ":" in x:
                k, _c, v = x.strip().partition(":")
                now[k] = v.strip()
        self.cards = [(a, b) for a, b in (c + [""] * (2 - len(c)) for c in self.got.get("card", ()))]
        for x in self.lines("gpu"):             # lspci -k: the card, and below it the driver that it uses
            if m := re.match(r"\S+ (?:VGA compatible|3D|Display) controller: (.*)", x):
                self.cards.append((re.sub(r" \(rev \w+\)$", "", m[1]), "no driver"))
            elif "Kernel driver in use:" in x and self.cards:
                self.cards[-1] = (self.cards[-1][0], "driver " + x.split(":")[1].strip())

    def _disks(self):
        """drives: what is built in, as {name, model, size, kind, serial, state, wrong, heat, hours, notes}. volumes: what is on them, as (name, file system, size, free, title)."""
        self.drives, self.volumes, self.smart = [], [], "nosmart" not in self.got
        for x in self.got.get("drive", ()):
            name, model, much, kind, bus, serial, state, heat, hours, wear, errors = (x + [""] * 11)[:11]
            notes = [*([f"{wear} % worn"] if number(wear) else []), *([f"{errors} errors when reading"] if number(errors) else [])]
            self.drives.append(dict(name=name, model=model, size=number(much), kind=" ".join(k for k in (kind if kind != "Unspecified" else "", bus) if k), serial=serial, state=state or "unknown",
                                    wrong=state not in ("Healthy", "", "Unknown") or number(errors) > 0, heat=number(heat) or None, hours=number(hours) or None, notes=notes))
        for x in map(pairs, self.lines("disk")):
            if x.get("TYPE") != "disk" or re.match(r"(zram|loop|ram|nbd)", x.get("NAME", "")) or not number(x.get("SIZE")):
                continue
            kind = "NVMe" if x["NAME"].startswith("nvme") else ("HDD" if x.get("ROTA") == "1" else "SSD") if x.get("TRAN") in ("sata", "ata", "sas") else ""
            bus = {"sata": "SATA", "ata": "ATA", "sas": "SAS", "usb": "USB", "nvme": ""}.get(x.get("TRAN", ""), x.get("TRAN", ""))
            self.drives.append(dict(name=x["NAME"], model=x.get("MODEL", "").strip(), size=number(x["SIZE"]), kind=f"{kind} {bus}".strip(), serial=x.get("SERIAL", "").strip(),
                                    **self._smart([" ".join(y[1:]) for y in self.got.get("smart", ()) if y[0] == x["NAME"]])))
        for x in self.lines("volume"):          # df -PkT: device, file system, all, used, free, percent, where
            p = x.split(None, 6)
            if len(p) == 7 and number(p[2]):
                # What only the administrator may still fill counts as used, because programs run out of room before
                self.volumes.append((p[6], p[1], number(p[2]) * 1024, number(p[4]) * 1024, p[0]))
        self.volumes += [(n, fs, number(a), number(b), title) for n, fs, a, b, title in ((x + [""] * 5)[:5] for x in self.got.get("space", ())) if number(a)]
        self.raids = []                         # (name, what is wrong or "")
        name = ""
        for x in self.lines("raid"):
            if m := re.match(r"(md\S+) : (.*)", x):
                name = m[1]
                self.raids.append((name, ""))
            elif name and (m := re.search(r"\[([U_]+)\]", x)) and "_" in m[1]:
                self.raids[-1] = (name, f"{many(m[1].count('_'), 'disk')} of {len(m[1])} missing")
        self.raids += [(p[0], "" if p[1] == "ONLINE" else p[1].lower()) for x in self.lines("zpool") if len(p := x.split()) == 2]

    @staticmethod
    def _smart(lines):
        """What smartctl said about a disk. Most of its numbers mean something else with each maker. These few are the ones that count."""
        state, wrong, heat, hours, notes = "unknown", False, None, None, []
        for x in lines:
            p = x.split()
            if "self-assessment test result:" in x or "SMART Health Status:" in x:
                good = p[-1] in ("PASSED", "OK")
                state, wrong = "healthy" if good else "FAILING", wrong or not good
            elif "STANDBY" in x:
                state = "asleep, so it was not asked"
            elif len(p) >= 10 and p[0].isdigit():                   # the table of SATA disks: number, name, …, and the raw value as the tenth
                raw = number(re.match(r"\d*", p[9])[0])
                if p[1] in PROBLEMS_IN_SMART and raw:
                    wrong = True
                    notes.append(f"{p[1].replace('_', ' ')}: {raw:.0f}")
                elif p[1] in ("Temperature_Celsius", "Airflow_Temperature_Cel"):
                    heat = raw or heat
                elif p[1] == "Power_On_Hours":
                    hours = raw
            elif ":" in x:                                          # NVMe
                k, _c, v = x.partition(":")
                n = number(re.match(r"[\d,]*", v.strip())[0].replace(",", ""))
                if k == "Temperature" and n:
                    heat = n
                elif k == "Power On Hours":
                    hours = n
                elif k == "Percentage Used" and n:
                    notes.append(f"{n:.0f} % worn")
                    wrong = wrong or n >= 100
                elif k == "Media and Data Integrity Errors" and n:
                    notes.append(f"{n:.0f} errors when reading")
                    wrong = True
        return dict(state=state, wrong=wrong, heat=heat, hours=hours, notes=notes)

    def _network(self):
        """nets: (name, what it is, hardware address, state, speed, its addresses, its router)."""
        self.nets, routers = [], {}
        for x in self.lines("route"):
            if m := re.search(r"via (\S+) dev (\S+)", x):
                routers.setdefault(m[2], m[1])
        addresses, speeds = {}, {n: number(s) for n, s in self.got.get("speed", ()) if number(s) > 0}
        for x in self.lines("addr"):
            p = x.split()
            if len(p) > 3 and p[2] in ("inet", "inet6") and not p[3].startswith("fe80:"):
                addresses.setdefault(p[1], []).append(p[3].split("/")[0])
        for x in self.lines("link"):
            if (m := re.match(r"\d+: ([^:@]+)(?:@\S+)?: <([^>]*)>", x)) and m[1] != "lo":
                mac = re.search(r"link/ether (\S+)", x)
                up = "LOWER_UP" in m[2]
                if up or mac:
                    self.nets.append((m[1], "", mac[1] if mac else "", "connected" if up else "not connected", f"{speeds[m[1]]:.0f} Mbit/s" if m[1] in speeds else "",
                                      ", ".join(addresses.get(m[1], ())), routers.get(m[1], "")))
        names = []
        for x in self.lines("dns"):
            names += re.findall(r"(?<![\w.:])(\d+\.\d+\.\d+\.\d+|[0-9a-fA-F]*:[0-9a-fA-F:]+)", x.partition("):")[2] or x.partition(" ")[2])
        for x in self.got.get("net", ()):
            name, what, mac, state, fast, at, router, dns = (x + [""] * 8)[:8]
            self.nets.append((name or what, what, mac, state, f"{number(fast) / 1e6:.0f} Mbit/s" if 0 < number(fast) < 1e15 and state == "connected" else "",
                              ", ".join(a for a in at.split(", ") if a and not a.startswith("fe80:")), router.split(", ")[0]))
            names += filter(None, dns.split(", "))
        self.dns = list(dict.fromkeys(names))

    def _rest(self):
        self.heats = []                         # (what, degrees, whether that is too much)
        for chip, name, at, limit in ((x + [""] * 4)[:4] for x in self.got.get("heat", ())):
            now, top = number(at) / 1000, number(limit) / 1000
            if 0 < now < 150:                   # sensors that are not connected say something wild
                self.heats.append((f"{chip} {name}".strip(), now, now >= (top if 40 < top < 150 else HOT)))
        for name, at, limit in ((x + [""] * 3)[:3] for x in self.got.get("degrees", ())):
            if 0 < number(at) < 150:
                self.heats.append((name, number(at), number(at) >= (number(limit) or HOT)))
        self.people = [(x[0], x[1]) for x in self.got.get("person", ()) if len(x) > 1]      # who, and since when: seconds, or as the system wrote it
        for x in self.lines("user"):            # who: the name, where, and since when
            p = x.split(None, 2)
            if len(p) == 3:
                self.people.append((p[0], f"{p[1]}, since {re.sub(r' *[(].*', '', p[2])}"))

        self.updates = [tuple((x + [""] * 4)[:4]) for x in self.got.get("update", ())]       # what, the version now, the new one, "1" when it closes a hole
        self.updates = [(a, b, c, d == "1") for a, b, c, d in self.updates]
        for x in self.lines("apt"):             # Inst name [old] (new Ubuntu:24.04/noble-updates, Ubuntu:24.04/noble-security [amd64])
            if m := re.match(r"Inst (\S+) (?:\[([^\]]*)\] )?\((\S+) ?(.*)\)", x):
                self.updates.append((m[1], m[2] or "new", m[3], "security" in m[4].lower()))
        for x in self.lines("dnf"):
            p = x.split()
            if p and p[0] == "Obsoleting":
                break
            if len(p) == 3 and "." in p[0]:
                self.updates.append((p[0].rpartition(".")[0], "", p[1], "security" in p[2]))
        for x in self.lines("zypper"):
            p = [y.strip() for y in x.split("|")]
            if len(p) >= 5 and p[0] == "v":
                self.updates.append((p[2], p[3], p[4], False))
        for x in self.lines("pacman"):
            p = x.split()
            if len(p) == 4:
                self.updates.append((p[0], p[1], p[3], False))
        self.asks_updates = "noupdates" not in self.got and not any(x[0] == "updates" for x in self.missing)
        self.looked = number((self.got.get("looked") or [[0]])[0][0])
        self.restart = (self.got.get("restart") or [[""]])[0][0]

        self.failed = [(x[0], " ".join(x[1:])) for x in self.got.get("fell", ())]             # services: their name, and more about it
        for x in self.lines("failed"):
            p = x.split(None, 4)
            if len(p) >= 4:
                self.failed.append((p[0], p[4] if len(p) > 4 else ""))
        self.errors = [(number(x[0]), x[1], " ".join(x[2:])) for x in self.got.get("event", ()) if len(x) > 2]          # when, from whom, what
        for x in self.lines("log"):             # journalctl -o short-unix: 1700000000.123456 computer program[123]: text
            if m := re.match(r"(\d+\.\d+) \S+ ([^:\[]+)(?:\[\d+\])?: ?(.*)", x):
                self.errors.append((number(m[1]), m[2], m[3]))
        self.errors.sort(key=lambda e: -e[0])
        self.guards = [tuple(x[:2]) for x in self.got.get("guard", ()) if len(x) > 1 and x[1]]
        # Services that stop by themselves are no fault, whatever number they leave behind
        self.idle = [n for n, _more in self.failed if idles(n)]
        self.failed = [f for f in self.failed if not idles(f[0])]
        if any(n == "Virus scanner" and "defender" not in s.casefold() for n, s in self.guards):        # Defender steps back by itself when there is another one
            self.guards = [g for g in self.guards if g[0] != "Microsoft Defender"]

    # -- what it means -------------------------------------------------------

    def grave(self):
        """The errors in the log that somebody should look at. Every healthy Windows, and many a Linux, writes dozens of errors a day that mean nothing, and a check that always has something marked
        teaches people not to look. So only those count that come from a disk, the hardware, or a crash of the system. The others stay in the list."""
        return [e for e in self.errors if e[1].casefold() in GRAVE_FROM or e[1] == "kernel" and GRAVE_WORDS.search(e[2])]

    def health(self):
        """The health check: [(what, how it is, whether it needs a look, the page that has more)]. The same lines in the same order for every computer. What nobody could find out says so, because a
        line that is missing looks as if all were well."""
        unknown = "could not be found out"
        full = [v for v in self.volumes if v[3] / v[2] * 100 < LITTLE]
        most = min(self.volumes, key=lambda v: v[3] / v[2], default=None)
        space = ("; ".join(f"{v[0]} has only {size(v[3])} of {size(v[2])} free" for v in full) if full else f"enough. The fullest is {most[0]}, with {size(most[3])} of {size(most[2])} free" if most else unknown)
        ill = [d for d in self.drives if d["wrong"]]
        holes = [r for r in self.raids if r[1]]
        known = [d for d in self.drives if d["state"] not in ("unknown", "Unknown")]
        disks = ("; ".join([f"{d['name']} {d['model']}: {', '.join([d['state'], *d['notes']])}" for d in ill] + [f"{n}: {why}" for n, why in holes]) if ill or holes else
                 "could not be asked. They need the program smartmontools there" if not self.smart else f"{len(known)} of {many(len(self.drives), 'disk')} checked, no errors" if known else unknown)
        total, free = self.memory
        scarce = bool(total) and free / total * 100 < LITTLE
        hot = [h for h in self.heats if h[2]]
        hottest = max(self.heats, key=lambda h: h[1], default=None)
        holes_in = sum(u[3] for u in self.updates)
        # Something that fails again and again is one problem, and not hundreds
        kinds = len({(who, re.sub(r"\d+", "", what)[:60]) for _at, who, what in self.errors})
        grave = self.grave()
        off = [g for g in self.guards if g[1].lower() in ("off", "inactive", "not running")]
        return [
            ("Disk space", space, bool(full), "disks"),
            ("Disks", disks, bool(ill or holes), "disks"),
            ("Memory", f"{size(free)} of {size(total)} free" if total else unknown, scarce, "tasks"),
            ("Temperature", ", ".join(f"{n} {t:.0f} °C" for n, t, _w in (hot or [hottest])) + ("" if hot else " at most") if hottest else "no sensor says", bool(hot), "hardware"),
            ("Updates", (f"{many(len(self.updates), 'update')} waiting" + (f", {holes_in} for security" if holes_in else "") if self.updates else "none waiting") if self.asks_updates else unknown, holes_in > 0, "updates"),
            ("Restart", self.restart or "not needed", bool(self.restart), "power"),
            ("Services", f"{many(len(self.failed), 'service')} failed: {', '.join(f[0] for f in self.failed[:4])}{' …' if len(self.failed) > 4 else ''}" if self.failed else
             unknown if "nosystemd" in self.got else "none has failed" + (f". {', '.join(self.idle[:4])} stopped, as usual" if self.idle else ""), bool(self.failed), "services"),
            ("Errors in the log", (f"{len(self.errors)}{' or more' if len(self.errors) >= 300 else ''} in the last 24 hours, {many(kinds, 'kind')}. " +
                                   (f"{len(grave)} may mean trouble with a disk, the hardware or a crash" if grave else "None about a disk, the hardware or a crash") if self.errors else unknown if "nosystemd" in self.got else
                                   "none in the last 24 hours"), bool(grave), "log"),
            ("Protection", "; ".join(f"{n}: {s}" for n, s in self.guards) or unknown, bool(off), "hardware"),
            ("Running since", span(self.up) + (f", load {self.load}" if self.load else "") if self.up else unknown, False, "power")]

    def troubles(self):
        return sum(bad for _w, _h, bad, _p in self.health())

    def hardware(self):
        """[(what, value)] about the computer itself."""
        rows = [("System", self.system), ("Version", " ".join(filter(None, (self.version, self.arch)))), ("Model", self.model), ("Serial number", self.serial), ("Mainboard", self.board), ("Firmware", self.bios),
                ("Processor", self.cpu + (f", {many(self.cores, 'core')}, {many(self.threads, 'thread')}" if self.cores else "")),
                ("Memory", size(self.memory[0]) if self.memory[0] else ""), *(("Memory module", ", ".join(filter(None, m))) for m in self.modules),
                ("Swap", f"{size(self.swap[0])}, {size(self.swap[1])} free" if self.swap[0] else "none"), *(("Graphics", ", ".join(filter(None, c))) for c in self.cards),
                *(("Temperature", f"{n}: {t:.0f} °C") for n, t, _bad in self.heats), *self.guards]
        return [(a, b) for a, b in rows if b]

    def disk_rows(self):
        """Two lists: the disks, and what is on them, each as [(what, value, wrong)]."""
        drives = [(f"{d['name']}  {d['model']}".strip(), ", ".join(filter(None, [size(d["size"]), d["kind"], d["state"] if d["state"] != "unknown" else "health unknown", f"{d['heat']:.0f} °C" if d["heat"] else "",
                   f"ran {d['hours']:.0f} hours" if d["hours"] else "", *d["notes"], f"serial number {d['serial']}" if d["serial"] else ""])), d["wrong"]) for d in self.drives]
        drives += [(n, why or "complete", bool(why)) for n, why in self.raids]
        return drives, [(f"{n}  {title}".strip(), f"{size(free)} of {size(much)} free, {fs}", free / much * 100 < LITTLE) for n, fs, much, free, title in self.volumes]

    def short(self, what):
        """What stands below a category in the list: a few lines, or none."""
        if what == "health":
            n = self.troubles()
            return [f"{many(n, 'thing')} to look at" if n else "All good"]
        if what == "hardware":
            return [x for x in (self.model, self.cpu, f"{size(self.memory[0])} memory" if self.memory[0] else "", *(c[0] for c in self.cards[:2])) if x]
        if what == "disks":
            return [f"{v[0]}  {size(v[3])} of {size(v[2])} free" for v in self.volumes[:5]]
        if what == "network":
            return [f"{n[0]}  {n[5].split(', ')[0]}" for n in self.nets if n[3] == "connected" and n[5]][:4]
        if what == "services":
            return [f"{many(len(self.failed), 'service')} failed"] if self.failed else []
        if what == "updates":
            return [f"{len(self.updates)} waiting" if self.updates else "None waiting"] if self.asks_updates else []
        if what == "log":
            return [] if "nosystemd" in self.got else [many(len(self.errors), "error") + " in 24 hours"]
        if what == "people":
            return list(dict.fromkeys(p[0] for p in self.people)) or ["Nobody is signed in"]
        if what == "power":
            return [f"On for {span(self.up)}"] if self.up else []
        return []


def facts(server, computer):
    """Ask for everything about it. Waits for the answer."""
    return Facts(run(server, computer, scripts.WINDOWS_FACTS if far_mesh.windows(computer) else scripts.LINUX_FACTS, LONG))


# ------------------------------------------------ tasks

def tasks(server, computer):
    """What runs there: [{pid, user, busy, memory, age, name, command}], the busiest first. busy: percent of the whole processor."""
    if far_mesh.windows(computer):
        return windows_tasks(run(server, computer, scripts.WINDOWS_TASKS))
    return linux_tasks(run(server, computer, scripts.LINUX_TASKS))


def _task(pid, user, busy, memory, age, name, command):
    return dict(pid=int(pid), user=user, busy=number(busy), memory=number(memory), age=number(age), name=name, command=command or name)


def windows_tasks(lines):
    return sorted((_task(*(x + [""] * 7)[1:8]) for x in lines if x[0] == "task"), key=lambda t: (-t["busy"], -t["memory"]))


def linux_tasks(lines):
    """Two looks at the processor time that each task has used. The difference, in percent of what the whole processor can do in that time, is how busy it is."""
    got = {}
    for word, *rest in lines:
        got.setdefault(word, []).append(rest)
    hertz, threads = (number(x) or 1 for x in (got.get("hertz") or [["100", "1"]])[0])
    before, after = ({p: number(n) for p, n in got.get(w, ())} for w in ("before", "after"))
    names, out = {x[0]: x[1] for x in got.get("name", ()) if len(x) > 1}, []
    for (x, *_more) in got.get("ps", ()):
        p = x.split(None, 4)
        if len(p) < 4:
            continue
        pid, user, memory, age = p[:4]
        busy = (after[pid] - before[pid]) / hertz / threads * 100 if pid in before and pid in after else 0
        out.append(_task(pid, user, max(busy, 0), number(memory) * 1024, age, names.get(pid, ""), p[4] if len(p) > 4 else ""))
    return sorted((t for t in out if t["name"]), key=lambda t: (-t["busy"], -t["memory"]))       # without a name: it ended meanwhile, such as the script itself


def _done(lines):
    """Whether an action worked. Raises MeshError with what the system there said."""
    if any(x[0] == "ok" for x in lines):
        return
    why = next((x[1] for x in lines if x[0] == "no" and len(x) > 1), "It did not say why.")
    more = [" ".join(x[1:]) for x in lines if x[0] == "why"]
    raise MeshError(why + ("\n\nThe last lines of its log:\n" + "\n".join(more) if more else ""))


def end_task(server, computer, task, hard=False):
    """End a task. hard: without letting it save or clean up. Windows has no other way for a program that runs elsewhere."""
    win = far_mesh.windows(computer)
    text = scripts.WINDOWS_KILL if win else scripts.LINUX_KILL
    for mark, what in (("{pid}", str(int(task["pid"]))), ("{name}", (quoted if win else shlex.quote)(task["name"])), ("{signal}", "KILL" if hard else "TERM")):
        text = text.replace(mark, what, 1) if mark == "{pid}" else text.replace(mark, what)
    _done(run(server, computer, text))


# ------------------------------------------------ services

STATES = {"Running": "running", "Stopped": "stopped", "Paused": "paused", "Start Pending": "starting", "Stop Pending": "stopping", "active": "running", "inactive": "stopped", "activating": "starting", "deactivating": "stopping"}
# Services of Windows that do their work and stop, or that have nothing to do on most computers. Many leave an error number behind although nothing is wrong. Small letters, and only how the name begins, because
# some have a number after it: the maps, the updaters of Edge and Chrome, the licence check, and those for the person who is signed in
IDLE = ("mapsbroker", "edgeupdate", "gupdate", "googleupdater", "sppsvc", "cdpsvc", "cdpusersvc", "onesyncsvc", "wpnuserservice", "tiledatamodelsvc")
STARTS = {"Auto": "automatic", "Manual": "by hand", "Disabled": "disabled", "enabled": "automatic", "disabled": "by hand", "masked": "disabled", "static": "when needed", "indirect": "when needed", "alias": "other name"}


def services(server, computer):
    """[{name, title, state, start}] in the order of the alphabet, with those that failed first."""
    return sorted(read_services(run(server, computer, scripts.WINDOWS_SERVICES if far_mesh.windows(computer) else scripts.LINUX_SERVICES)), key=lambda s: (s["state"] != "failed", s["title"].casefold()))


def idles(name):
    """Whether it is usual that this service of Windows isn't running although it starts with the computer."""
    return name.casefold().startswith(IDLE)


def read_services(lines):
    out, starts = [], {}
    for word, *rest in lines:
        if word == "nosystemd":
            raise MeshError("This Linux has no systemd, so its services can't be listed here. The terminal can do it.")
        if word == "service":
            name, title, state, start, code = (rest + [""] * 5)[:5]
            fell = state == "Stopped" and start == "Auto" and code not in ("0", "1077", "")
            out.append(dict(name=name, title=title or name, state="failed" if fell and not idles(name) else STATES.get(state, state), start=STARTS.get(start, start), idle=fell and idles(name)))
        elif word == "file":
            p = rest[0].split()
            if len(p) > 1:
                starts[p[0]] = p[1]
        elif word == "unit":
            p = rest[0].split(None, 4)
            if len(p) >= 4 and p[1] != "not-found":
                # "exited" belongs to those that do one thing at the start and are done. That is how they should be
                state = "failed" if p[2] == "failed" else "done" if p[3] == "exited" else STATES.get(p[2], p[2])
                out.append(dict(name=p[0], title=p[4] if len(p) > 4 else p[0], state=state, start=""))
    there = {s["name"] for s in out}
    out += [dict(name=n, title=n, state="stopped", start="") for n in starts if n not in there and "@." not in n and starts[n] != "alias"]      # with an "@" it is only a pattern for others
    for s in out:
        s["start"] = s["start"] or STARTS.get(starts.get(s["name"], ""), starts.get(s["name"], ""))
    return out


ACTS = {"start": ("start", "Start-Service -Name {n}"), "stop": ("stop", "Stop-Service -Name {n} -Force"), "restart": ("restart", "Restart-Service -Name {n} -Force"),
        "automatic": ("enable", "Set-Service -Name {n} -StartupType Automatic"), "by hand": ("disable", "Set-Service -Name {n} -StartupType Manual")}


def lifeline(name, title=""):
    """Whether the computer may be out of reach without this service."""
    return any(x in f"{name} {title}".casefold() for x in LIFELINES)


def act(server, computer, name, what):
    """Do one of the ACTS with a service, and wait until it is done."""
    linux, windows = ACTS[what]
    win = far_mesh.windows(computer)
    text = scripts.WINDOWS_SERVICE.replace("{what}", windows.replace("{n}", quoted(name))) if win else scripts.LINUX_SERVICE.replace("{name}", shlex.quote(name)).replace("{what}", linux)
    _done(run(server, computer, text, LONG))


def service_log(server, computer, name):
    """The last lines that a service wrote, as one text."""
    win = far_mesh.windows(computer)
    lines = run(server, computer, (scripts.WINDOWS_LOG if win else scripts.LINUX_LOG).replace("{name}", quoted(name) if win else shlex.quote(name)))
    return "\n".join(" ".join(x[1:]) for x in lines if x[0] == "line")


# ------------------------------------------------ what MeshCentral's agent does by itself

def programs(server, computer):
    """What is installed there: [(name, version, maker, date)]. The agent has this list ready for its own web page."""
    import json
    got = server.ask({"action": "software", "type": "installedapps", "nodeid": computer.id}, "software", SHORT, "The agent there did not send its list of programs. An older agent can't do this.")
    try:
        found = json.loads(got.get("value") or "")
    except ValueError as e:
        raise MeshError("The list of programs that came can't be read.") from e
    if not isinstance(found, list):
        why = found.get("error") if isinstance(found, dict) else ""
        raise MeshError("Your account on the MeshCentral server may not see the programs of this computer." if why == "Denied" else f"The agent there has no list of programs: {why or 'no reason given'}")
    return sorted(((str(p.get("name") or ""), str(p.get("version") or ""), str(p.get("publisher") or ""), str(p.get("date") or p.get("installdate") or "")) for p in found if isinstance(p, dict) and p.get("name")),
                  key=lambda p: p[0].casefold())


def say_there(server, computer, title, text):
    """Show a message on that computer's screen. Whether anybody has read it is not known."""
    if not server.send({"action": "msg", "type": "messagebox", "nodeid": computer.id, "title": title, "msg": text}):
        raise MeshError("There is no connection to the MeshCentral server now.")


def known(computer):
    """Whether this kind of system can be asked. Macs have other programs for all of this, and nobody has asked for them yet."""
    return computer.kind not in mesh.MACS
