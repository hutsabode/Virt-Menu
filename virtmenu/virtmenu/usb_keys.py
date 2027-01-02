"""Keeps Bluetooth devices paired when their adapter moves from one system to another.

A headset, speaker or keyboard remembers one pairing for each adapter. When an adapter goes to another VM and the person pairs the headset there, the headset forgets the pairing with the
first system. That one still offers its old key, the headset refuses it, and the person has to forget the headset there and pair it again, after every move.

So the newest key goes along. When a system gives the adapter up, its keys are read. Before the next one gets the adapter, each older key in it is replaced. That is the moment for it: both
Windows and Linux read their keys when an adapter appears. Only a pairing that a system has already is changed, and none is added. usbshare does the same in another way, for it carries what
goes to and from the adapter. QEMU has the adapter directly, so there the systems themselves are asked, through the guest agent.

This is for classic Bluetooth, as in usbshare. Bluetooth Low Energy has several keys for each device, which Windows and Linux keep in different forms.

The keys are secrets: whoever has one can pass for the headset. They are in a file that only root can read. They never go into a log, an answer of the service or an argument of a program on this
computer. Part of the service of usb_door.py, so it needs nothing but Python's own library."""
import base64
import contextlib
import fcntl
import json
import os
import re
import subprocess
import time

from . import gpu
from .debug import log

STORE = "/var/lib/virtmenu-usb/bluetooth-keys.json"     # {"adapter device": {"key", "seen": {who: the key that they had when they were last asked}}}
ALLOWED = "/var/lib/virtmenu-usb/carry-pairings"           # is there when the person has said yes. Without it nothing is read or changed, on this computer or in a VM
HERE = "here"                                   # this computer, among those who had an adapter. All others are the uuids of VMs
WINDOWS = r"HKLM\SYSTEM\CurrentControlSet\Services\BTHPORT\Parameters\Keys"
# For each pairing one line with the path of its file and its key. $R is only for the tests
READ = """for f in "$R"/var/lib/bluetooth/*/*/info; do [ -f "$f" ] || continue
k=$(sed -n '/^\\[LinkKey\\]/,/^\\[/s/^Key=//p' "$f" | head -n 1); [ -n "$k" ] && echo "KEY $f $k"; done; exit 0
"""


class Quiet(Exception):
    """A system can't be asked. The text says why, for the log, and has no key in it."""


# ---------------------------------------------------------------- the person's answer

def allowed():
    """Whether the person wants this. It changes files of the systems in their VMs and copies secrets between them, so virtual-virtman asks once before the first time, see
    UsbPanel.give(). This runs as root and knows nothing of a window, so the answer is a file."""
    return os.path.exists(gpu.P(ALLOWED))


def allow(yes):
    """Root: keep the answer. After a no, the keys that were noted go, too."""
    os.makedirs(os.path.dirname(gpu.P(ALLOWED)), mode=0o700, exist_ok=True)
    if yes:
        with open(gpu.P(ALLOWED), "w", encoding="ascii"):
            pass
        return
    for path in (ALLOWED, STORE):
        with contextlib.suppress(FileNotFoundError):
            os.unlink(gpu.P(path))


# ---------------------------------------------------------------- the ways to a system

def here(program, args, text):
    """Run a program on this computer, with a text for it to read."""
    try:
        return subprocess.run([program, *args], input=text, capture_output=True, text=True, errors="replace", timeout=20, check=False, env={**os.environ, "R": gpu.ROOT.rstrip("/")}).stdout
    except (OSError, subprocess.SubprocessError) as e:
        raise Quiet(type(e).__name__) from e


class Inside:
    """A running VM, through its guest agent, which is root or SYSTEM there."""

    def __init__(self, host, uuid):
        self.host, self.uuid = host, uuid

    def call(self, what, **args):
        order = json.dumps({"execute": what, **({"arguments": args} if args else {})})
        try:
            import libvirt_qemu
            said = libvirt_qemu.qemuAgentCommand(self.host.dom(self.uuid), order, 5, 0)
        except ImportError:                     # a computer without virtual-virtman. virsh reads the order from its input, because everybody can see the arguments of a program
            p = subprocess.run(["virsh", "-q", "-c", "qemu:///system"], input=f"qemu-agent-command --timeout 5 {self.uuid} '{order}'\n", capture_output=True, text=True, errors="replace", timeout=20, check=False)
            said = next((x for x in p.stdout.splitlines() if x.lstrip().startswith("{")), "")
        except Exception as e:                  # libvirt's own error: no agent, or the VM is off
            raise Quiet(type(e).__name__) from e
        try:
            return json.loads(said)["return"]
        except (ValueError, KeyError, TypeError) as e:
            raise Quiet("no answer") from e

    def system(self):
        return "windows" if self.call("guest-get-osinfo").get("id") == "mswindows" else "linux"

    def __call__(self, program, args, text):
        pid = self.call("guest-exec", path=program, arg=list(args), **{"capture-output": True, "input-data": base64.b64encode(text.encode()).decode()})["pid"]
        until = time.monotonic() + 10
        while time.monotonic() < until:
            s = self.call("guest-exec-status", pid=pid)
            if s.get("exited"):
                return base64.b64decode(s.get("out-data", "")).decode("utf-8", "replace")
            time.sleep(0.2)
        raise Quiet("it took too long")


# ---------------------------------------------------------------- the keys of a system

bare = lambda address: re.sub(r"[^0-9a-f]", "", address.lower())


def read(run, system="linux"):
    """{"adapter device": key} of a system, all in small letters without colons, as Windows writes them."""
    if system == "windows":
        out, got, adapter = run("reg.exe", ["query", WINDOWS, "/s"], ""), {}, ""
        for x in out.splitlines():
            if m := re.search(r"\\Keys\\([0-9a-f]{12})(\\.*)?$", x.strip(), re.I):
                adapter = "" if m[2] else m[1].lower()          # below a device are the keys of Bluetooth Low Energy
            elif x.startswith("HKEY"):
                adapter = ""
            elif adapter and (m := re.fullmatch(r"\s+([0-9a-f]{12})\s+REG_BINARY\s+([0-9a-f]{32})\s*", x, re.I)):
                got[f"{adapter} {m[1].lower()}"] = m[2].lower()
        return got
    out = run("/bin/sh", ["-s"], READ)
    return {f"{bare(m[1])} {bare(m[2])}": m[3].lower() for m in re.finditer(r"^KEY \S*/([0-9A-F:]{17})/([0-9A-F:]{17})/info (?:0x)?([0-9A-Fa-f]{32})\s*$", out, re.M)}


def write(run, keys, system="linux"):
    """Replace these keys in a system that has these pairings already."""
    if system == "windows":
        lines = [f'reg add "{WINDOWS}\\{a}" /v {d} /t REG_BINARY /d {k} /f' for (a, d), k in ((p.split(), k) for p, k in keys.items())]
        run("cmd.exe", ["/q", "/d"], "\r\n".join([*lines, "exit", ""]))
        return
    colons = lambda x: ":".join(x[i:i + 2] for i in range(0, 12, 2)).upper()
    # The file itself stays, with its owner and its rights
    run("/bin/sh", ["-s"], "umask 077\n" + "".join(
        f'f="$R/var/lib/bluetooth/{colons(a)}/{colons(d)}/info"; [ -f "$f" ] && n=$(sed \'/^\\[LinkKey\\]/,/^\\[/s/^Key=.*/Key={k.upper()}/\' "$f") && [ -n "$n" ] && printf \'%s\\n\' "$n" > "$f"\n'
        for (a, d), k in ((p.split(), k) for p, k in keys.items())) + "exit 0\n")


# ---------------------------------------------------------------- which one is the newest

@contextlib.contextmanager
def store():
    """What is known of all pairings, to change it."""
    path = gpu.P(STORE)
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    with open(path + ".lock", "w", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            with open(path, encoding="utf-8") as f:
                known = json.load(f)
        except (OSError, ValueError):
            known = {}
        yield known
        with open(os.open(path + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            json.dump(known, f)
        os.replace(path + ".new", path)


def learn(known, who, keys, last=True):
    """This system has the adapter, or had it until now. last: it is about to lose it. A key that has changed since it was last asked is from a new pairing, so it is the newest. So is one of a system that was never
    asked, because it is the last that used the adapter. While it still has the adapter, that isn't sure yet: a VM that started with it can offer old keys."""
    for pair, key in keys.items():
        d = known.setdefault(pair, dict(key=key, seen={}))
        if d["seen"].get(who, "" if last else key) != key:
            d["key"] = key
        d["seen"][who] = key


def older(known, who, keys):
    """{pair: the newest key} for those of a system that is about to get the adapter and has older ones. One that has changed since it was last asked is newer itself: it was paired
    while nobody could ask, for example just before the VM was shut down."""
    out = {}
    for pair, key in keys.items():
        d = known.get(pair)
        if d is None:
            known[pair] = dict(key=key, seen={who: key})
        elif d["seen"].get(who, key) != key:
            d["key"] = d["seen"][who] = key
        elif d["key"] != key:
            out[pair] = d["key"]
    return out


def has(who, run, system="linux"):
    """A system has an adapter: note new pairings now and then, because a VM can't be asked any more once it is off."""
    leaves(who, run, system, last=False)


def leaves(who, run, system="linux", last=True):
    """A system is about to lose an adapter: note its keys."""
    keys = read(run, system)
    if keys:
        with store() as known:
            learn(known, who, keys, last)


def comes(who, run, system="linux"):
    """A system is about to get an adapter: replace its older keys. Returns how many."""
    keys = read(run, system)
    if not keys:
        return 0
    with store() as known:
        new = older(known, who, keys)
        if new:
            write(run, new, system)
            now = read(run, system)             # whether it took them
            new = {p: k for p, k in new.items() if now.get(p) == k}
        for pair, key in new.items():
            known[pair]["seen"][who] = key
    return len(new)


def quietly(fn, who, host=None):
    """leaves() or comes(), for this computer or a VM. The adapter moves in any case, so nothing here may stop that. Returns how many keys were replaced, or None when the
    system could not be asked."""
    if not allowed():
        return 0
    try:
        if who == HERE:
            n = fn(HERE, here)
        else:
            run = Inside(host, who)
            n = fn(who, run, run.system())
        log.info("USB: the Bluetooth pairings of %s were %s", who, "read" if n is None else f"compared, and {n} got a newer key")
        return n or 0
    except Quiet as e:
        log.info("USB: the Bluetooth pairings of %s could not be read: %s", who, e)
    except Exception as e:                      # not its text, which could have a key in it
        log.warning("USB: the Bluetooth pairings of %s: %s", who, type(e).__name__)
    return None
