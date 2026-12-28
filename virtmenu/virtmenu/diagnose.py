"""Finds out what may be wrong with a VM by comparing its settings with those of a VM that works.

A fixed rule knows one mistake. A comparison also finds the ones that nobody has seen yet. Which differences matter is the AI's guess: it picks from
the list that is made here, and can add nothing to it. Every change is a value that the working VM has, and the person approves it.
"""
import re
import xml.etree.ElementTree as ET

from .details import system_of

QEMU = "{http://libvirt.org/schemas/domain/qemu/1.0}"
# Clock and processor settings can disturb nearly everything else, sound first of all, because QEMU has to be on time to deliver it.
# area: (its name, what is asked, the parts that belong to it, other parts that can cause it)
TIMING = ("clock", "features/hyperv", "cpu", "cputune", "vcpu", "iothreads")
AREAS = {
    "sound": ("Sound", "The sound crackles, rattles, stutters or lags", ("devices/audio", "devices/sound", QEMU + "commandline"), TIMING),
    "speed": ("Speed", "The VM is slow or stutters", (*TIMING, "memoryBacking", "features", "devices/disk"), ("devices/interface", "devices/memballoon")),
    "start": ("Start", "The VM does not start, crashes or hangs", ("os", "features", "cpu", "devices/iommu", "devices/tpm", "devices/disk", "on_crash"), ("clock", "devices/controller", "memoryBacking")),
    "picture": ("Picture", "The picture is missing, wrong or jerky", ("devices/graphics", "devices/video", "devices/shmem"), ("features", "cpu", "clock")),
    "network": ("Network", "The network is missing or slow", ("devices/interface",), ("cpu", "features")),
}
# What differs between any two VMs, or names hardware and files of one of them. Never compared.
OWN = {"address", "alias", "mac", "source", "target", "backingStore", "serial", "wwn", "boot", "streamName", "clientName", "runtimeDir", "serverName", "uuid", "id", "index", "port", "tlsPort", "websocket",
       "passwd", "passwdValidTo", "nvram", "loader", "listen", "connected", "acpiindex", "PIPEWIRE_RUNTIME_DIR", "migratable", "check"}
# Elements that are told apart by an attribute and not by their order. Otherwise one more timer in the middle would make all that follow look different.
KEYED = {"timer": "name", "feature": "name", "env": "name", "vcpupin": "vcpu", "iothreadpin": "iothread", "cache": "level"}
# A wrong value here can keep a VM from starting, or belongs to its disk and its system. Shown, but not copied.
SHOWN_ONLY = ("os", "devices/tpm", "devices/iommu", "devices/controller", "devices/disk", "vcpu", "cpu/topology", "cpu/numa", "cputune", "iothreads", "memoryBacking", "features/acpi", "features/apic", "features/smm")
# What QEMU uses when a setting is not there.
# Without this, "not set" and the same value written out would count as a difference, and the AI could not know that "not set" means 46440.
DEFAULTS = {("devices/audio/output", "latency"): "46440", ("devices/audio/input", "latency"): "46440",
            ("devices/audio/output", "mixingEngine"): "yes", ("devices/audio/input", "mixingEngine"): "yes"}
# What the technical names mean, for the person and for the AI, which knows little about them by itself.
NAMES = {"latency": "how much sound is kept in reserve, in millionths of a second", "mixingEngine": "QEMU's own mixer, which converts the sound", "PIPEWIRE_LATENCY": "the step size that is asked of PipeWire",
         "bufferCount": "number of buffers", "tickpolicy": "what happens to missed ticks", "io": "how the disk is read and written", "cache": "cache of the disk"}


def tag(e):
    """An element's name without its namespace."""
    return e.tag.split("}")[-1]


def step(e, before):
    """How an element is found again below its parent: its tag, and what tells it from others of the same kind. before: the same tags that came earlier."""
    key = KEYED.get(tag(e))
    return e.tag + (f"[{e.get(key)}]" if key and e.get(key) else f"[{before + 1}]" if before else "")


def settings(root, parts):
    """{(path, key): value} of these parts. path: steps, joined with a slash after which the namespace is kept. key: an attribute, "text", or "" for an element without either."""
    out = {}

    def walk(e, path):
        if tag(e) in OWN or KEYED.get(tag(e)) and e.get(KEYED[tag(e)]) in OWN:
            return
        own = {k: v for k, v in e.attrib.items() if k not in OWN and k != KEYED.get(tag(e))}
        if (e.text or "").strip():
            own["text"] = e.text.strip()
        if own:
            out.update({(path, k): v for k, v in own.items()})
        elif not len(e) and not e.attrib:
            out[path, ""] = "there"
        seen = {}
        for c in e:
            if isinstance(c.tag, str):
                walk(c, (*path, step(c, seen.get(c.tag, 0))))
                seen[c.tag] = seen.get(c.tag, 0) + 1
    for part in parts:
        way, at = way_to(part), root
        for s in way[:-1]:
            at = at.find(s) if at is not None else None
        for i, e in enumerate(at.findall(way[-1]) if at is not None else ()):
            walk(e, (*way[:-1], step(e, i)))
    return out


def way_to(part):
    """A part from AREAS as steps. A namespace contains slashes, so a part that has one is a single step."""
    return (part,) if part.startswith("{") else tuple(part.split("/"))


def plain(path):
    """A path without namespaces and numbers: "devices/audio/output"."""
    return "/".join(re.sub(r"\[.*\]$|^\{.*?\}", "", re.sub(r"\[.*\]$", "", s)) for s in path)


class Difference:
    """One setting that is not the same in both VMs, or two that belong together, such as those of recording and playing. mine and theirs are None when it is not set."""

    def __init__(self, path, key, mine, theirs, near):
        self.places, self.key, self.mine, self.theirs, self.near = [path], key, mine, theirs, near
        way = plain(path)
        self.default = DEFAULTS.get((way, key))
        self.copies = not way.startswith(SHOWN_ONLY)

    def name(self):
        """Where the setting is, in short: "audio/output and input latency"."""
        ways = [plain(p).removeprefix("devices/") for p in self.places]
        mark = re.search(r"\[([^\]]*[^\]\d][^\]]*)\]$", self.places[0][-1])
        text = " and ".join([ways[0], *(w.split("/")[-1] for w in ways[1:])]).replace("commandline/env", "environment")
        return text + (f" {mark[1]}" if mark else "") + (f" {self.key}" if self.key not in ("", "text", "value") else "")

    def text(self, mine="this VM", theirs="the other"):
        """The difference as a sentence. The program writes it from the two definitions, so it is right even when the AI is not."""
        known = NAMES.get(self.key) or next((t for k, t in NAMES.items() if k in self.places[0][-1]), "")
        usual = f", so QEMU's own {self.default} counts" if self.default else ""

        def has(vm, v):
            return f"{vm} doesn't set it{usual}" if v is None else f"{vm} has {v}"
        return f"{self.name()}" + (f" ({known})" if known else "") + f": {has(mine, self.mine)}, {has(theirs, self.theirs)}"


def differences(root, good, area):
    """What a VM has other than one that works, the parts that belong to the area first."""
    out = []
    for near, parts in ((True, AREAS[area][2]), (False, AREAS[area][3])):
        a, b = settings(root, parts), settings(good, parts)
        for path, key in dict.fromkeys([*a, *b]):
            mine, theirs = a.get((path, key)), b.get((path, key))
            usual = DEFAULTS.get((plain(path), key))
            if (mine if mine is not None else usual) == (theirs if theirs is not None else usual):
                continue
            # Playing and recording usually have the same settings. One line for both is easier to read, and they are changed together
            twin = next((d for d in out if (d.key, d.mine, d.theirs) == (key, mine, theirs) and d.places[0][:-1] == path[:-1] and {tag_of(d.places[0]), tag_of(path)} == {"input", "output"}), None)
            if twin:
                twin.places.append(path)
            else:
                out.append(Difference(path, key, mine, theirs, near))
    return out


def tag_of(path):
    """The name of the last element of a path."""
    return plain(path[-1:])


def find(root, path, make=False):
    """The element at a path, or None. make: create what is missing."""
    at = root
    for s in path:
        m = re.match(r"((?:\{[^}]*\})?[^\[]+)(?:\[(.*)\])?$", s)
        name, mark = m[1], m[2]
        key = KEYED.get(name.split("}")[-1])
        found = at.findall(name)
        if mark and key:
            found = [e for e in found if e.get(key) == mark]
        elif mark:
            found = found[int(mark) - 1:]
        if found:
            at = found[0]
        elif make:
            at = ET.SubElement(at, name, {key: mark} if mark and key else {})
        else:
            return None
    return at


def put(root, path, key, new):
    """Give one setting this value, or take it away with None."""
    e = find(root, path, new is not None)
    if e is None:
        return
    if new is None:
        if key == "text":
            e.text = None
        elif key:
            e.attrib.pop(key, None)
        rest = set(e.attrib) - {KEYED.get(tag(e))}
        if not rest and not len(e) and not (e.text or "").strip() and len(path) > 1:      # an empty shell means nothing, or something else
            outer = find(root, path[:-1])
            outer.remove(e)
            if tag(outer) == "commandline" and not len(outer):
                root.remove(outer)
    elif key == "text":
        e.text = new
    elif key:
        e.set(key, new)


def copy_from(root, chosen):
    """Give a VM the working VM's values of the chosen differences. Returns what undo() needs."""
    before = []
    for d in chosen:
        if d.copies:
            for p in d.places:
                before.append([list(p), d.key, d.mine, d.theirs])
                put(root, p, d.key, d.theirs)
    return before


def undo(root, before):
    """Put back what copy_from() changed. What was changed again since then stays. Returns how many were put back."""
    n = 0
    for path, key, mine, theirs in before:
        e = find(root, path)
        now = None if e is None else e.text if key == "text" else e.get(key) if key else "there"
        if now == theirs:
            put(root, path, key, mine)
            n += 1
    return n


def way_of_sound(root):
    """How the VM plays its sound, such as "pipewire"."""
    e = root.find("devices/audio")
    return e.get("type") if e is not None else ""


def closest(root, others, area):
    """Other VMs, the most alike first: the same system, the same way of sound, then the fewest differences. others: [definition]"""
    key = system_of(root)[0]

    # The more alike two VMs are, the fewer differences remain that have nothing to do with the problem
    def far(o):
        return (system_of(o)[0] != key, area == "sound" and way_of_sound(o) != way_of_sound(root), len(differences(root, o, area)))
    return sorted(others, key=far)


# ------------------------------------------------ the AI's part

MOST = 24                                       # a small model loses track of longer lists, and each line costs time


def prompt(area, signs, found, system):
    """found: the differences, in the order of their numbers."""
    lines = "\n".join(f"{i}. " + ("" if d.near else "(another part of the VM) ") + d.text("BAD", "GOOD") for i, d in enumerate(found[:MOST], 1))
    return f"""Two virtual machines run on the same Ubuntu computer with QEMU and libvirt. In the one called BAD something is wrong, the one called GOOD works well. \
You find out which difference between their settings causes the problem.
The problem: {AREAS[area][1]}. The system in BAD is {system or 'unknown'}.
What was measured: {signs or 'nothing'}

The differences:
{lines}

Rules:
- likely: the numbers of the differences that can really cause this problem, the most likely first, at most three. A setting of the part that has the problem is \
more likely than one of another part. Leave out those that have nothing to do with it. Leave it empty when none can cause it."""


def schema(found):
    """The only shape an answer can have: numbers from the list, so the AI cannot name a setting that is not a real difference."""
    return {"type": "object", "properties": {"likely": {"type": "array", "maxItems": 3, "items": {"enum": list(range(1, min(len(found), MOST) + 1))}}},
            "required": ["likely"], "additionalProperties": False}


def picked(got, found):
    """The differences that the model means. It is not asked for a reason: it named the right settings of a VM that crackled, but its reasons were wrong."""
    # The engine enforces the schema, but another engine might not, so the numbers are checked once more
    return [found[n - 1] for n in dict.fromkeys(got["likely"]) if isinstance(n, int) and 0 < n <= min(len(found), MOST)]
