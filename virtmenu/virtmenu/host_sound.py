"""The sound of this computer itself: whether PipeWire carries it, and what it takes to get there.

Looks at what really runs in the person's session, not at versions. A computer whose sound works through PipeWire is left alone.
Packages change only through apt's own plan, which is shown first. What was there before is remembered, so that it can come back.
"""
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess

from .gpu import GpuError, P, in_vm, log, read, write
from .sound import libjack
from .sound_graph import objects_in

MEMORY = "/etc/virtmenu/sound.json"
WANTED = "pipewire-audio"                       # Ubuntu's package for the whole sound system: it brings all the parts and takes PulseAudio's place
MAY_GO = re.compile(r"(gstreamer1\.0-)?pulseaudio(-[a-z0-9.+-]+)?\Z")
PARTS = {"pipewire": "PipeWire itself", "wireplumber": "WirePlumber, which finds the sound devices", "pipewire-pulse": "The part that serves ordinary programs"}
UNITS = "pipewire.socket pipewire-pulse.socket pipewire.service pipewire-pulse.service wireplumber.service"
START = [f"systemctl --user unmask {UNITS}", f"systemctl --user enable --now {UNITS}"]
AGAIN = ["systemctl --user restart pipewire.service pipewire-pulse.service wireplumber.service"]
AFTER_SWITCH = ["systemctl --user daemon-reload", "systemctl --user stop pulseaudio.socket pulseaudio.service", *START]
AFTER_BACK = ["systemctl --user daemon-reload", "systemctl --user disable --now pipewire-pulse.socket pipewire-pulse.service",
              "systemctl --user unmask pulseaudio.socket pulseaudio.service", "systemctl --user enable --now pulseaudio.socket pulseaudio.service"]
# In a VM, PipeWire and WirePlumber wait for 1024 + 2048 samples, 64 thousandths of a second at 48000 a second. These files ask for 256 + 512, which is 16.
QUICK = {
    "~/.config/pipewire/pipewire.conf.d/90-virtmenu-vm.conf": """# Written by virtual-virtman: less delay for the sound in this VM. Delete this file to undo it.
context.properties.rules = [
    { matches = [ { cpu.vm.name = !null } ]
      actions = { update-props = { default.clock.min-quantum = 256 } }
    }
]
""",
    "~/.config/wireplumber/wireplumber.conf.d/90-virtmenu-vm.conf": """# Written by virtual-virtman: less delay for the sound in this VM. Delete this file to undo it.
monitor.alsa.rules = [
  { matches = [
      { node.name = "~alsa_input.pci.*", cpu.vm.name = "~.*" }
      { node.name = "~alsa_output.pci.*", cpu.vm.name = "~.*" }
    ]
    actions = { update-props = { api.alsa.period-size = 256, api.alsa.headroom = 512 } }
  }
]
"""}
MAY_FAIL = re.compile(r"systemctl --user (stop|unmask|disable) ")   # what is not there needs no stopping


def mine(names):
    """{name: [process ids]} of this account's programs."""
    out = {n: [] for n in names}
    for pid in filter(str.isdigit, os.listdir(P("/proc"))):
        try:
            if os.stat(P(f"/proc/{pid}")).st_uid == os.getuid() and (name := read(f"/proc/{pid}/comm")) in out:
                out[name].append(int(pid))
        except OSError:
            pass                                # it just ended
    return out


def outputs():
    """The names of the sound outputs that PipeWire has, or None when it cannot be asked."""
    try:
        nodes = objects_in(subprocess.run(["pw-dump"], capture_output=True, text=True, timeout=8).stdout).values()
        props = [((n.get("info") or {}).get("props") or {}) for n in nodes]
    except (OSError, subprocess.TimeoutExpired, ValueError, AttributeError):
        return None
    return [p.get("node.description") or p.get("node.name") for p in props if p.get("media.class") == "Audio/Sink" and p.get("node.name") != "auto_null"]


def own_settings():
    """PulseAudio's settings that someone changed by hand. PipeWire reads other files, so these have to be made again."""
    home = os.path.expanduser("~/.config/pulse")
    found = [f"{home}/{n}" for n in ("default.pa", "daemon.conf", "client.conf") if os.path.exists(f"{home}/{n}")]
    got = subprocess.run(["dpkg-query", "-W", "-f=${Conffiles}", "pulseaudio"], capture_output=True, text=True, check=False)
    for path, md5 in re.findall(r"^ (/etc/pulse/\S+) ([0-9a-f]{32})$", got.stdout, re.M):
        try:
            with open(P(path), "rb") as f:
                if hashlib.md5(f.read(), usedforsecurity=False).hexdigest() != md5:
                    found.append(path)
        except OSError:
            pass
    return found


def is_quick():
    return all(os.path.exists(os.path.expanduser(p)) for p in QUICK)


def set_quick(on, texts=QUICK):
    """Write or remove the two files in the person's own settings."""
    for path in QUICK:
        full = os.path.expanduser(path)
        if on:
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as f:
                f.write(texts[path])
        elif os.path.exists(full):
            os.unlink(full)


def installed(package):
    got = subprocess.run(["dpkg-query", "-W", "-f=${db:Status-Status}", package], capture_output=True, text=True, check=False)
    return got.stdout == "installed"


def look():
    """dict(rows=[(level, title, detail)], fix=…). fix: "" when nothing needs doing, "switch", "start" or "again". jack: whether JACK can still be set up.
    quick: in a VM, whether the shorter delay can be turned "on" or "off"."""
    if os.getuid() == 0:
        return dict(rows=[("note", "Sound", "virtual-virtman runs as root now. Open it from your own account to check the sound.")], fix="", jack="", quick="")
    rows, fix = [], ""
    run = mine([*PARTS, "pulseaudio", "jackd", "jackdbus"])
    apt = bool(shutil.which("apt-get"))
    cards = re.findall(r"^\s*\d+ \[.*?\]: *(.+)$", read("/proc/asound/cards"), re.M)
    missing = [p for p in PARTS if not run[p]]
    if run["pulseaudio"]:
        rows.append(("warn", "Sound system", "PulseAudio carries the sound of this computer. VMs reach you with less delay through PipeWire. Programs made for PulseAudio keep working with it."))
        fix = "switch"
    elif not missing:
        rows.append(("ok", "Sound system", "PipeWire carries the sound of this computer."))
        out = outputs()
        if out:
            rows.append(("ok", "Sound outputs", ", ".join(out)))
        elif out is not None and cards:
            rows.append(("warn", "Sound outputs", f"PipeWire runs but found no output, although this computer has {', '.join(cards)}. Starting it again often helps."))
            fix = "again"
    else:
        absent = [p for p in PARTS if apt and not installed(p)]
        rows.append(("warn", "Sound system", "Not everything that PipeWire needs runs in your session: " + "; ".join(
            f"{PARTS[p]} is {'not installed' if p in absent else 'not running'}" for p in missing) + "."))
        fix = "switch" if absent else "start"
    if not cards and in_vm():
        rows.append(("note", "Sound outputs", "This VM has no sound card. On the computer outside, shut it down, select it in virtual-virtman, choose Add Hardware, Sound, and take ICH9."))
    elif in_vm() and not fix:
        rows.append(("note", "Sound inside this VM", "The sound of VMs inside this VM goes through this VM's sound card to the computer outside. " + (
            "The shorter delay is set, about 16 thousandths of a second here." if is_quick() else
            "Linux waits about 64 thousandths of a second in a VM, so that nothing crackles. virtual-virtman can bring that down to about 16.")))
    elif not cards:
        rows.append(("note", "Sound outputs", "Linux sees no sound device here. A device that is reserved for a VM does not count."))
    jack = "" if missing or run["pulseaudio"] or libjack() == "pipewire" else "jack"
    if run["jackd"] or run["jackdbus"]:
        rows.append(("note", "JACK", "A separate JACK server runs. That works for your music programs. VMs only reach it when JACK runs through PipeWire, which you choose under a VM's Sound."))
    elif jack:
        rows.append(("note", "JACK", "Music programs that need JACK don't find PipeWire yet. One line in the settings changes that. Without such programs you don't need it."))
    if fix == "switch" and not apt:
        rows.append(("note", "Installing", "virtual-virtman can install PipeWire only on Ubuntu and its relatives. Use your system's own way."))
        fix = ""
    return dict(rows=rows, fix=fix, jack=jack and apt, quick=("off" if is_quick() else "on") if cards and in_vm() and not fix else "")


def apt_plan(*what):
    """What apt would do: dict(add=[…], remove=[…]). Changes nothing."""
    got = subprocess.run(["apt-get", "-s", "-q", "install", *what], capture_output=True, text=True, check=False, env=dict(os.environ, LC_ALL="C"))
    if got.returncode:
        raise GpuError("Ubuntu's package system cannot do this now: " + (got.stderr.strip() or got.stdout.strip())[-600:] +
                       "\nBring the package list up to date first. In a terminal: sudo apt update")
    names = {k: re.findall(rf"^{k} (\S+)", got.stdout, re.M) for k in ("Inst", "Remv")}
    return dict(add=names["Inst"], remove=[n for n in names["Remv"] if n not in names["Inst"]])


def switch_plan():
    """What apt would do to set PipeWire up. Raises GpuError when it would remove anything that is not the old sound system."""
    plan = apt_plan(WANTED)
    other = [n for n in plan["remove"] if not MAY_GO.match(n)]
    if other:
        raise GpuError(f"Installing PipeWire would also remove {', '.join(other)}. virtual-virtman does not do that. Nothing was changed.")
    return plan


def before():
    """What the switch changed, or {}."""
    try:
        return json.loads(read(MEMORY) or "{}")
    except ValueError:
        return {}


def back_plan(old):
    """What apt would do to go back. old: what was changed, see the file that the switch leaves. Raises GpuError when it would remove more than the
    switch had added."""
    plan = apt_plan(*old["remove"], *(f"{n}-" for n in old["add"]))
    other = [n for n in plan["remove"] if n not in old["add"]]
    if other:
        raise GpuError(f"Going back would also remove {', '.join(other)}. virtual-virtman does not do that. Nothing was changed.")
    return plan


def change(way):
    """Root: "on" installs PipeWire's sound system, "off" brings back what was there before."""
    old = before()
    if way == "off" and not old.get("remove"):
        raise GpuError("virtual-virtman has not replaced a sound system here.")
    plan = switch_plan() if way == "on" else back_plan(old)
    what = [WANTED] if way == "on" else [*old["remove"], *(f"{n}-" for n in old["add"])]
    if plan["add"] or plan["remove"]:
        log(("Installing " if plan["add"] else "") + ", ".join(plan["add"]) + (f". Removing {', '.join(plan['remove'])}" if plan["remove"] else ""))
        subprocess.run(["apt-get", "install", "-y", "-q", *what], check=True, env=dict(os.environ, DEBIAN_FRONTEND="noninteractive"))
    if way == "off":
        os.unlink(P(MEMORY))
    elif plan["remove"] or not old:
        os.makedirs(os.path.dirname(P(MEMORY)), exist_ok=True)
        write(MEMORY, json.dumps(plan) + "\n", 0o644)


def in_session(commands, end=()):
    """Run commands for the person's own session, without administrator rights. end: programs of this account that have to stop."""
    for name, pids in mine(end).items():
        for pid in pids:
            log(f"Ending {name}")
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
    for c in commands:
        got = subprocess.run(c.split(), capture_output=True, text=True, check=False)
        if got.returncode and not MAY_FAIL.match(c):
            raise GpuError(f"This did not work: {c}\n{got.stderr.strip()}")
