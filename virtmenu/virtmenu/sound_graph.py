"""The sound graph: what plays where, on this computer and on others that share their devices. No GTK here, and nothing in this file changes a sound.

There are three parts:
- World is what PipeWire has now, read from pw-dump: boxes (VMs, programs, speakers, microphones), their ports, and the cables between them.
- Rules are what the person wants, kept in a file: which cables, how loud each one is, and whether everything goes to one device for now.
- plan() compares the two and says what has to be done. sound_keeper.py does it, also while virtual-virtman's window is closed.

Everything that PipeWire has with sound or MIDI is in the graph, as in Patchwire: VMs, programs, studio programs that speak JACK, effects, loops, virtual
devices and MIDI keyboards. Only cameras and pictures aren't. MIDI ports are channels like any others, but their names begin with MIDI, so that they are never
joined with sound.

How a cable stays in place: WirePlumber connects every program to the usual output, and would do so again after each change. So a stream whose cables the
person chose is "held": WirePlumber is told that it belongs to a silent device of ours, PARK or PARK_IN, and leaves it alone. The real cables are then ours.

How a cable gets a volume and a delay: PipeWire's cables have neither. One whose level isn't 100 %, or that is to be late on purpose, runs through a small
filter of PipeWire's, whose volume and delay are the cable's. pw-loopback would be simpler, but it takes PipeWire's own delays off the one that was asked
for: in a test, 200 ms became 157. The filter was exact, and its delay can change without a gap in the sound.
"""
import atexit
import collections
import copy
import hashlib
import json
import os
import re
import subprocess
import threading
from dataclasses import dataclass, field

from . import own_files

PARK, PARK_IN = "virtmenu.nowhere", "virtmenu.nothing"          # silent devices of ours. The first takes sound, the second gives none
LOOP = "virtmenu.cable."                                        # the beginning of the names of our cable filters
FAR = "patchwire.peer."                                         # and of devices on other computers, see patchwire.py
LENT = "Patchwire: "                                            # another computer's name follows, when it plays through a device of this one
SCOPE = "virtmenu-scope-"                                        # what the window of versions 1.96 to 1.98 listened with
MADE = "virtmenu.made."                                          # of what the person added, such as an equalizer, see sound_tools.py
RECORD = "virtmenu-record-"                                      # and of recordings
# What only looks at the sound and is no part of it. The last one is the level meters, see sound_meters.py, which Patchwire itself has under the same name
HIDE = (SCOPE, RECORD, "virtmenu-listen", "Patchwire meter")
MIDI = "midi:"                                                  # the beginning of the names of channels that carry notes and no sound
LATEST = 5000                                                   # the longest delay of a cable, in thousandths of a second
LOUDEST = 1.5                                                   # 150 %, as in the desktop's own settings. Above 100 % it can distort
EMPTY = {"held": [], "cables": [], "levels": {}, "all_to": [], "without": [], "fallback": False, "sets": {}, "spots": {}, "places": {}, "meters": True, "copies": False, "absent": False, "ports": {}, "hidden": [], "names": {}, "called": {}, "channels": False, "still": False, "made": []}
# all_to: the devices that everything plays on for now. without: the cables that the person took out of that. spots: where the person put the boxes until version 1.98, which had other boxes. places: where they are now, {key of a box: [x, y]}. meters, copies: whether levels and monitor ports are shown. absent: whether what isn't here now is shown. ports: the names that the person gave to ports, {"box key, tab, in or out, tab, channel": name}. called: the names that the person gave them. made: what the person added, see sound_tools.py.
SET_PARTS = ("held", "cables", "levels", "all_to", "without")              # what a saved set has: how the sound flows, but not where the boxes are drawn


# ------------------------------------------------------------------ the rules

def made_key(entry):
    """The key of the box of what the person added. An effect or loop has two streams, see _box(), and everything else is a device."""
    return ("fx:" if entry.get("type") in ("plugin", "loop") else "dev:") + str(entry.get("name"))


def made_kind(entry):
    return {"speakers": "out", "mic": "mic"}.get(entry.get("type"), "fx")


def rules_file():
    return os.path.join(own_files.config_dir(), "virtmenu", "sound-graph.json")


def load(path=None):
    """The person's rules. A file that is damaged or from a newer version gives what can be read of it, so the sound never fails because of it."""
    out = copy.deepcopy(EMPTY)
    try:
        with open(path or rules_file(), encoding="utf-8") as f:
            got = json.load(f)
    except (OSError, ValueError):
        return out
    if isinstance(got, dict):
        for r in (got, *(s for s in (got.get("sets") if isinstance(got.get("sets"), dict) else {}).values() if isinstance(s, dict))):
            if isinstance(r.get("all_to"), str):        # version 1.94 knew only one device
                r["all_to"] = [r["all_to"]] if r["all_to"] else []
        out.update({k: v for k, v in got.items() if k in EMPTY and isinstance(v, type(EMPTY[k]))})
    out["cables"] = [c for c in out["cables"] if isinstance(c, dict) and {"from", "to", "pairs"} <= set(c)]
    return out


def save(rules, path=None):
    """Write them in one step, because the keeper may read at any moment."""
    path = path or rules_file()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".new", "w", encoding="utf-8") as f:
        json.dump(rules, f, indent=1)
    os.replace(path + ".new", path)


def pair(a, b):
    """The name of a cable in the rules' levels. Neither key can have a tab in it, see clean()."""
    return f"{a}\t{b}"


def level(rules, a, b):
    """(volume, muted, delay in thousandths of a second) of the cable from box a to box b. 1.0 is 100 %."""
    got = rules["levels"].get(pair(a, b))
    try:
        return min(max(float(got[0]), 0.0), LOUDEST), bool(got[1]), min(max(int(got[2]), 0), LATEST)
    except (TypeError, ValueError, IndexError):
        return 1.0, False, 0


def set_level(rules, a, b, volume=None, muted=None, delay=None):
    """Change what is given and leave the rest."""
    now = level(rules, a, b)
    v, m, d = (n if x is None else x for x, n in zip((volume, muted, delay), now, strict=True))
    rules["levels"][pair(a, b)] = [round(min(max(v, 0.0), LOUDEST), 3), bool(m), min(max(int(d), 0), LATEST)]


def clean(text):
    """A name from outside without line breaks, tabs and other signs that can't be seen."""
    return "".join(c if c.isprintable() else " " for c in str(text)).strip()[:200]


# ------------------------------------------------------------------ the world

@dataclass
class Box:
    """One thing that sound comes from or goes to. Several streams of one program are one box, and so are what a VM plays and what it hears."""
    key: str
    label: str
    kind: str                                   # "vm", "app", "out" (speakers), "mic", "fx" (an effect or a loop, which sound goes through), "midi" or "far" (a device of another computer)
    nodes: dict = field(default_factory=dict)   # number in PipeWire -> media.class
    outs: dict = field(default_factory=dict)    # channel -> [numbers of ports that sound comes out of]
    ins: dict = field(default_factory=dict)     # the same for ports that take sound
    volume: float = 1.0
    muted: bool = False
    here: bool = True                           # False: it is only remembered or its VM is off, so no sound can flow now
    pc: str = ""                                # with "far", the number of the computer it belongs to, and below its name
    pc_name: str = ""
    monitor: bool = False                       # with "far", what that computer plays, and no microphone
    detail: str = ""                            # which connection of a device this is, such as "Digital Stereo (HDMI)"
    taped: bool = False                         # whether it is recorded now
    closed: bool = False                        # how the window draws it: with one socket for each side, and without those of the single channels

    def streams(self, side):
        """The nodes on this side that WirePlumber connects by itself. Devices and JACK programs have none."""
        want = "Stream/Output/Audio" if side == "out" else "Stream/Input/Audio"
        return [n for n, c in self.nodes.items() if c.startswith(want)]

    @property
    def sounds(self):
        """Whether it has sound at all. A MIDI keyboard and a sequencer only have notes, so they have no volume."""
        return not (self.outs or self.ins) or any(not c.startswith(MIDI) for c in (*self.outs, *self.ins))

    def loud(self):
        """The nodes whose volume is that of the box: the device of an effect, what a program plays, or all."""
        return self.kind == "fx" and [n for n, c in self.nodes.items() if c.startswith("Audio/")] or self.streams("out") or list(self.nodes)


@dataclass
class World:
    boxes: dict = field(default_factory=dict)
    links: dict = field(default_factory=dict)       # (out port, in port) -> number of the link
    port_of: dict = field(default_factory=dict)     # port -> (box key, "out" or "in", channel)
    loops: dict = field(default_factory=dict)       # name of a cable filter -> {"in": {channel: port}, "out": {channel: port}, "node": …, "volume": …, "filter": …, "delay": …}
    targets: dict = field(default_factory=dict)     # node -> what WirePlumber was told about where it belongs
    serials: dict = field(default_factory=dict)     # name of a silent device of ours -> its serial number
    facts: dict = field(default_factory=dict)       # node -> what the drawing says about it, see fact()
    node_of: dict = field(default_factory=dict)     # port -> its node
    copies: set = field(default_factory=set)        # the ports that give a copy of what goes into their node
    records: dict = field(default_factory=dict)     # node of a recording -> its properties and its "ports"
    default: dict = field(default_factory=dict)     # "out" and "in" -> key of the usual device

    def cables(self):
        """The cables between boxes that sound can go through now: {(from, to): set of (channel, channel)}. Those with a volume count as well."""
        out = {}
        for a, b in self.links:
            if a in self.port_of and b in self.port_of:
                (ka, _s, ca), (kb, _t, cb) = self.port_of[a], self.port_of[b]
                out.setdefault((ka, kb), set()).add((ca, cb))
        for loop in self.loops.values():
            came = {n: self.port_of[a] for (a, b) in self.links for n, p in loop["in"].items() if p == b and a in self.port_of}
            goes = [(n, self.port_of[b]) for (a, b) in self.links for n, p in loop["out"].items() if p == a and b in self.port_of]
            for n, (kb, _t, cb) in goes:
                if n in came:
                    out.setdefault((came[n][0], kb), set()).add((came[n][2], cb))
        return out


def props(o):
    return (o.get("info") or {}).get("props") or {}


def merge(objects, change):
    """Bring a list of objects up to date with what `pw-dump --monitor` says next. An object without info is gone. objects: {number: object}"""
    for o in change:
        n = o.get("id")
        if n is None:
            continue
        old = objects.get(n)
        if "metadata" in o:
            # Only the values that changed are told, so the others are kept
            now = {(e.get("subject"), e.get("key")): e for e in (old or {}).get("metadata", ())}
            for e in o["metadata"] or ():
                if e.get("value") is None:
                    now.pop((e.get("subject"), e.get("key")), None)
                else:
                    now[(e.get("subject"), e.get("key"))] = e
            objects[n] = {**(old or {}), **o, "metadata": list(now.values())}
        elif o.get("info") is None:
            objects.pop(n, None)
        else:
            objects[n] = o


def _volume(o):
    """(volume as people know it, muted). PipeWire keeps the cube of what a slider shows."""
    p = next((x for x in ((o.get("info") or {}).get("params") or {}).get("Props") or () if "channelVolumes" in x), {})
    v = p.get("channelVolumes") or [1.0]
    return max(0.0, max(v)) ** (1 / 3), bool(p.get("mute"))


def fact(o):
    """What the drawing needs to know about one node, besides the box that it belongs to."""
    p = props(o)
    loud = next((x for x in ((o.get("info") or {}).get("params") or {}).get("Props") or () if x.get("channelVolumes")), {})
    volume, muted = _volume(o)
    where = p.get("audio.position")             # "[ FL FR ]", for a node that tells no volume
    return {"name": str(p.get("node.name", "")), "class": str(p.get("media.class", "")), "media": clean(p.get("media.name") or ""), "app": clean(p.get("application.name") or ""), "volume": volume, "muted": muted,
            "loud": bool(loud), "channels": len(loud.get("channelMap") or loud.get("channelVolumes") or (where.strip("[] ").replace(",", " ").split() if isinstance(where, str) else ())),
            "virtual": p.get("factory.name") == "support.null-audio-sink", "jack": "jack" in str(p.get("client.api", "")).lower() or str(p.get("node.group", "")).startswith("jack"),
            "serial": p.get("object.serial", o.get("id")), "state": (o.get("info") or {}).get("state") or "idle"}


def _delay(o):
    """The delay that a filter of ours has now, in thousandths of a second. All its channels have the same."""
    for x in ((o.get("info") or {}).get("params") or {}).get("Props") or ():
        p = x.get("params") or ()
        if "d0:Delay (s)" in p:
            return round(float(p[p.index("d0:Delay (s)") + 1]) * 1000)
    return 0


def maker(text):
    """A manufacturer's name as people say it: "AMD" for "Advanced Micro Devices, Inc. [AMD/ATI]", and without the form of the company."""
    short = re.search(r"\[([^]/]+)", text)
    return short[1].strip() if short else re.sub(r"(,?\s+(Inc|Corp|Corporation|Co|Ltd|Limited|LLC|GmbH|AG|Technology|Electronics|International)\b\.?,?)+$", "", text, flags=re.I).strip()


def device_name(node, device):
    """(name, which connection) of a speaker or microphone, by the name that people know. node: its properties. device: the object of the hardware, or None.

    Bluetooth gives its own name, HDMI that of the monitor or receiver at the other end, and everything else the maker and the product."""
    d, said = props(device or {}), clean(node.get("node.description") or node.get("node.name") or "")
    which = clean(node.get("device.profile.description") or "")
    if not d:
        return said, ""
    usual = clean(d.get("device.description") or "").replace(":", " ")          # WirePlumber leaves colons out as well
    if d.get("device.api") == "bluez5":
        return clean(d.get("device.alias") or usual or said), "Bluetooth"
    if usual and not said.startswith(usual):    # somebody gave it a name of their own, in WirePlumber's settings
        return said, which
    for r in ((device.get("info") or {}).get("params") or {}).get("Route") or ():
        more = r.get("info") or ()
        if str(r.get("device")) == str(node.get("card.profile.device")) and isinstance(more, list) and "device.product.name" in more[:-1]:
            return clean(more[more.index("device.product.name") + 1]), which     # what the monitor says about itself
    made, product = maker(clean(d.get("device.vendor.name") or "")), clean(d.get("device.product.name") or usual)
    if not product:
        return said, which
    return product if product.lower().startswith(made.lower()) else f"{made} {product}", which


def distinct(boxes):
    """Tell boxes with the same name apart: by their connection, and where that is the same, too, by a number."""
    for tell in (lambda b, _n: b.detail, lambda _b, n: str(n)):
        same = collections.defaultdict(list)
        for _k, b in sorted(boxes.items()):     # sorted, so that a device keeps its number
            same[b.label.lower()].append(b)
        for alike in same.values():
            for n, b in enumerate(alike if len(alike) > 1 else (), 1):
                if tell(b, n):
                    b.label += f" ({tell(b, n)})"


def read_world(objects, vm_of=lambda client: "", program=lambda p: ""):
    """The world from the objects of pw-dump. vm_of: a function that gives the name of the VM behind a client, or "", see listen.owner().
    program: one that gives a program's own name from its properties, or ""."""
    w, found = World(), objects.values() if isinstance(objects, dict) else objects
    clients = {o["id"]: o for o in found if o.get("type", "").endswith(":Client")}
    devices = {o["id"]: o for o in found if o.get("type", "").endswith(":Device")}
    of = {}                                     # node -> box key, or the cable filter it belongs to
    names = {}
    objects_of = {o.get("id"): o for o in found}
    # An effect or a loop has two nodes, one that takes sound and one that gives it. They belong to one box, whose key is that of the device among them, if there is one
    pairs = collections.defaultdict(list)
    for o in found:
        if o.get("type", "").endswith(":Node") and props(o).get("node.link-group") and not props(o).get("node.name", "").startswith((LOOP, FAR)):
            pairs[props(o)["node.link-group"]].append(props(o))
    for o in found:
        p, kind = props(o), props(o).get("media.class", "")
        if not o.get("type", "").endswith(":Node"):
            continue
        name = p.get("node.name", "")
        if name in (PARK, PARK_IN):
            w.serials[name] = str(p.get("object.serial", ""))
            continue
        if name.startswith(LOOP):
            of[o["id"]] = name
            base, _, side = name.rpartition(".")
            loop = w.loops.setdefault(base, {"in": {}, "out": {}, "node": None, "volume": 1.0, "filter": None, "delay": 0, "awake": True})
            if side == "out":
                loop["node"], loop["volume"] = o["id"], _volume(o)[0]
            else:
                loop["filter"], loop["delay"], loop["awake"] = o["id"], _delay(o), (o.get("info") or {}).get("state") not in ("suspended", "creating")
            continue
        if name.startswith(RECORD):
            w.records[o["id"]] = {**props(clients.get(p.get("client.id")) or {}), **p, "ports": []}      # the client knows the number of the program
            continue
        if name.startswith(HIDE) or p.get("application.name") in HIDE or "Video" in kind:
            continue
        if "Midi" in kind:                      # its boxes come from its ports, because all devices are in one node
            of[o["id"]], w.facts[o["id"]] = MIDI, fact(o)
            names[name] = clean(p.get("node.description") or name)
            continue
        box = _box(o, p, kind, name, clients, vm_of, devices, program, pairs.get(p.get("node.link-group"), ()))
        if box is None:
            continue
        old = w.boxes.setdefault(box.key, box)
        old.nodes[o["id"]], w.facts[o["id"]] = kind, fact(o)
        # With several streams, the box shows the volume of what it plays. A VM's own microphone volume must not hide that
        if old is box or o["id"] in old.loud():
            old.volume, old.muted = _volume(o)
        of[o["id"]] = box.key
        names[name] = box.key
    for o in found:
        p = props(o)
        if o.get("type", "").endswith(":Port") and p.get("node.id") in w.records:
            if (o["info"].get("direction") or "").startswith("in"):
                w.records[p["node.id"]]["ports"].append((int(p.get("port.id") or 0), o["id"]))
        elif o.get("type", "").endswith(":Port") and p.get("node.id") in of:
            where, side = of[p["node.id"]], "out" if (o["info"].get("direction") or "").startswith("out") else "in"
            channel, carries = clean(p.get("audio.channel") or p.get("port.name") or p.get("port.id")), str(p.get("format.dsp", "audio"))
            if where == MIDI or "midi" in carries.lower() or "UMP" in carries:
                if where == MIDI:
                    where, channel = _midi_box(w, p, channel, props(objects_of[p["node.id"]]))
                channel = MIDI + channel
            elif "audio" not in carries:
                continue                        # pictures travel in PipeWire, too
            if where.startswith(LOOP):
                base, _, end = where.rpartition(".")
                if side == end:                 # a filter also has ports to listen to what went into it. Those are not used
                    w.loops[base][side][channel] = o["id"]
                continue
            box = w.boxes[where]
            if box.kind == "far" and side == "out" and box.nodes[p["node.id"]].startswith("Audio/Sink"):
                continue                        # a copy of what we send there, which the box it comes from gives as well. What that computer plays has its own box
            if str(p.get("port.monitor")).lower() == "true" and (box.kind == "fx" or box.nodes.get(p["node.id"], "").startswith("Stream/")):
                continue                        # a copy of what goes in, while the box has something better to give: what came out of the effect
            (box.outs if side == "out" else box.ins).setdefault(channel, []).append(o["id"])
            w.port_of[o["id"]], w.node_of[o["id"]] = (where, side, channel), p["node.id"]
            if side == "out" and str(p.get("port.monitor")).lower() == "true":
                w.copies.add(o["id"])
        elif o.get("type", "").endswith(":Link"):
            i = o["info"]
            w.links[(i.get("output-port-id"), i.get("input-port-id"))] = o["id"]
        elif (o.get("props") or {}).get("metadata.name") == "default":
            for e in o.get("metadata") or ():
                if e.get("key") == "target.object":
                    w.targets[e.get("subject")] = str(e.get("value"))
                elif e.get("key") in ("default.audio.sink", "default.audio.source") and isinstance(e.get("value"), dict):
                    w.default["out" if e["key"].endswith("sink") else "in"] = e["value"].get("name", "")
    # Nodes that only drive a clock have no ports, and nobody can do anything with them. A paused program has none either, but it plays again
    w.boxes = {k: b for k, b in w.boxes.items() if b.outs or b.ins or any(c.startswith(("Stream/", "Audio/")) for c in b.nodes.values())}
    for b in w.boxes.values():
        if b.kind == "fx" and not b.sounds:     # pw-mididump calls itself a filter, but it only takes notes
            b.kind = "midi"
    distinct(w.boxes)
    w.default = {side: names.get(name, "") for side, name in w.default.items()}
    return w


def far_box(key, words, **more):
    """A device of another computer. patchwire.py names it "Headset on OFFICE" and "patchwire.peer.<computer>.<device>"."""
    pc = key.partition(FAR)[2].partition(".")[0]
    return Box(key, words, "far", pc=pc, pc_name=words.rpartition(" on ")[2] or words, monitor=words.startswith("Playing on "), **more)


def _midi_box(w, port, name, node):
    """The box and the channel of a MIDI port. PipeWire has the ports of all MIDI devices in one node, "Midi-Bridge", and names them "Keystation:(capture_0) Port 1"."""
    whole = re.match(r"(.+?):\s*\((?:capture|playback)_(\d+)\)\s*(.*)$", name) or re.match(r"(.+?)():\s*(.+)$", name)
    device, words = (whole[1], whole[3] or f"Port {int(whole[2] or 0) + 1}") if whole else (clean(node.get("node.description") or node.get("node.name") or "MIDI"), name)
    if len(words) > len(device) and words.lower().startswith(device.lower()):       # "Midi Through Port-0" of "Midi Through"
        words = words[len(device):].strip() or words
    key = MIDI + device
    w.boxes.setdefault(key, Box(key, device, "midi")).nodes[port["node.id"]] = "Midi"
    return key, words


def _box(o, p, kind, name, clients, vm_of, devices, program, pair=()):
    """The box that a node belongs to, or None for one that isn't about sound."""
    if name.startswith(FAR):
        words = clean(p.get("node.description") or name)
        return far_box("dev:" + clean(name), words)
    device = next((x for x in pair if x.get("media.class", "").startswith("Audio/")), None)
    if len(pair) > 1:
        first = device or min(pair, key=lambda x: x.get("node.name", ""))
        words = clean(first.get("node.description") or first.get("media.name") or first.get("node.name"))
        return Box(("dev:" if device else "fx:") + clean(first.get("node.name")), words, "fx")
    if kind.startswith(("Audio/Sink", "Audio/Duplex", "Audio/Source")):
        words, which = device_name(p, devices.get(p.get("device.id")))
        return Box("dev:" + clean(name), words or clean(name), "mic" if "Source" in kind else "out", detail=which)
    client = clients.get(p.get("client.id"))
    if client is not None and (vm := vm_of(client)):
        return Box("vm:" + clean(vm), clean(vm), "vm")
    if kind.startswith("Stream/") or "jack" in str(p.get("client.api", "")).lower() or p.get("node.group", "").startswith("jack"):
        who = clean(p.get("application.name") or (props(client) if client else {}).get("application.name") or p.get("node.description") or name)
        # The key keeps the name that the program gives itself, because the rules are written with it. The box shows its name in the desktop's menu
        words = f"{who[len(LENT):]} (plays through this computer)" if who.startswith(LENT) else clean(program({**(props(client) if client else {}), **p})) or who
        return Box("app:" + who, words, "app")
    # Everything else, such as the single effects of EasyEffects. Each one is a box of its own, so that the cables between them can be seen
    who = clean((props(client) if client else {}).get("application.name") or "")
    words = clean(p.get("node.description") or p.get("node.nick") or name)
    return Box(f"app:{who}: {clean(name)}" if who else "app:" + clean(name), f"{words} ({who})" if who and who.lower() not in words.lower() else words, "fx" if "ilter" in kind + str(p.get("media.category")) else "app")


def join(outs, ins):
    """Which channels to connect when one box is joined with another: the same ones, or everything when one of them has a single channel."""
    notes = list(zip([c for c in outs if c.startswith(MIDI)], [c for c in ins if c.startswith(MIDI)], strict=False))
    if notes:                                   # notes only go to where notes are taken, and sound to where sound is
        return join([c for c in outs if not c.startswith(MIDI)], [c for c in ins if not c.startswith(MIDI)]) + notes
    outs, ins = [c for c in outs if not c.startswith(MIDI)], [c for c in ins if not c.startswith(MIDI)]
    same = [(c, c) for c in outs if c in ins]
    if same:
        return same
    if len(ins) == 1:
        return [(c, ins[0]) for c in outs]
    if len(outs) == 1:
        # A microphone or another single channel goes to both ears, but not into the rear and bass channels of a large set of speakers
        front = [c for c in ins if c in ("FL", "FR")] or ins[:2]
        return [(outs[0], c) for c in front]
    return list(zip(outs, ins, strict=False))


# ------------------------------------------------------------ what the person does

def hold(rules, world, key, side):
    """From now on the person decides about this side of a box, "out" or "in". What is connected at the moment stays connected."""
    box = world.boxes.get(key)
    name = f"{side}:{key}"
    # A VM that is off has no stream yet, but it will have one
    if name in rules["held"] or not (key.startswith("vm:") or box and box.streams(side)):
        return
    rules["held"].append(name)
    for (a, b), pairs in world.cables().items():
        if (a if side == "out" else b) == key:
            put(rules, world, a, b, pairs)


def plays(world, key):
    """Whether sound ends there. A cable into a program or a VM is its microphone."""
    box = world.boxes.get(key)
    if box and box.kind == "fx":                # an equalizer is a device that programs play on, and a cleaned microphone isn't
        return any(c.startswith("Audio/Sink") for c in box.nodes.values())
    return box.kind in ("out", "far") if box else key.startswith("dev:")


def usual(world, key):
    """Whether this is the device that the computer uses for everything that nobody has connected by hand."""
    box = world.boxes.get(key)
    # Without a microphone, WirePlumber names the copy of what the speakers play as the usual one. Nobody means that
    return bool(box) and (world.default.get("out") == key or world.default.get("in") == key and not plays(world, key))


def is_notes(pairs):
    """Whether a cable carries MIDI only. Then it has no volume and no delay."""
    return bool(pairs) and all(a.startswith(MIDI) for a, _b in pairs)


def everything(rules, key):
    """Let everything play on this device as well, or no longer. The cables from before stay noted, and with the last device gone they count again."""
    if key in rules["all_to"]:
        rules["all_to"].remove(key)
    else:
        rules["all_to"].append(key)
    if not rules["all_to"]:
        put_back(rules)


def put_back(rules):
    """The sound flows as it did before everything went to the chosen devices. What was changed meanwhile goes with them."""
    rules["all_to"], rules["without"] = [], []
    rules["cables"] = [c for c in rules["cables"] if c.get("extra") != "new"]
    for c in rules["cables"]:
        c.pop("extra", None)


def put(rules, world, a, b, pairs):
    """Write a cable down. Further channels are added to those it has."""
    old = next((c for c in rules["cables"] if (c["from"], c["to"]) == (a, b)), None)
    if old is None:
        old = {"from": a, "to": b, "pairs": []}
        rules["cables"].append(old)
    old["pairs"] += [list(p) for p in pairs if list(p) not in old["pairs"]]
    for key in (a, b):                          # so that it still has a name when it is gone
        if key in world.boxes:
            rules["names"][key] = [world.boxes[key].label, world.boxes[key].kind]


def connect(rules, world, a, b, pairs=None):
    """Join two boxes, or single channels of them. The cables that they have already stay."""
    for_now = bool(rules["all_to"]) and plays(world, b)
    if for_now and b in rules["all_to"]:        # it had been taken out
        rules["without"] = [x for x in rules["without"] if x != pair(a, b)]
        return
    if not for_now:
        hold(rules, world, a, "out")
    hold(rules, world, b, "in")
    if pairs is None:
        stereo = ("FL", "FR")                   # what a VM has when it runs, and what most devices have
        pairs = join(world.boxes[a].outs if a in world.boxes and world.boxes[a].outs else stereo, world.boxes[b].ins if b in world.boxes and world.boxes[b].ins else stereo)
    had = any((c["from"], c["to"]) == (a, b) for c in rules["cables"])
    put(rules, world, a, b, pairs)
    for c in rules["cables"] if for_now else ():
        if (c["from"], c["to"]) == (a, b):      # besides the devices that have everything, until the person puts it back
            c.setdefault("extra", "old" if had else "new")


def disconnect(rules, world, a, b, pairs=None):
    """Remove a cable, or some of its channels."""
    if rules["all_to"] and plays(world, b):     # only for as long as everything goes to the chosen devices
        if b in rules["all_to"] and pair(a, b) not in rules["without"]:
            rules["without"].append(pair(a, b))
        for c in [c for c in rules["cables"] if (c["from"], c["to"]) == (a, b) and "extra" in c]:
            if c.pop("extra") == "new":
                rules["cables"].remove(c)
        return
    hold(rules, world, a, "out")
    hold(rules, world, b, "in")
    for c in list(rules["cables"]):
        if (c["from"], c["to"]) == (a, b):
            c["pairs"] = [p for p in c["pairs"] if pairs is not None and tuple(p) not in pairs]
            if not c["pairs"]:
                rules["cables"].remove(c)
                rules["levels"].pop(pair(a, b), None)


def release(rules, key):
    """The person no longer decides about this box. The computer connects it the usual way again."""
    rules["held"] = [h for h in rules["held"] if h.partition(":")[2] != key]
    gone = [c for c in rules["cables"] if key in (c["from"], c["to"])]
    rules["cables"] = [c for c in rules["cables"] if c not in gone]
    for c in gone:
        rules["levels"].pop(pair(c["from"], c["to"]), None)


def keep_set(rules, name):
    """Save how the sound flows now under a name."""
    rules["sets"][name] = copy.deepcopy({k: rules[k] for k in SET_PARTS})


def use_set(rules, name):
    """Let the sound flow as in a saved set."""
    rules.update({k: v for k, v in copy.deepcopy(rules["sets"][name]).items() if k in SET_PARTS})


def insert(rules, world, a, b, key, ins, outs):
    """Put an effect on the cable from a to b. key: that of its box, which isn't there yet. ins and outs: its channels.
    The volume and delay of the cable stay in front of it."""
    pairs = sorted(wanted(world, rules).get((a, b)) or world.cables().get((a, b)) or [(c, c) for c in ("FL", "FR")])
    pairs = [p for p in pairs if not p[0].startswith(MIDI)]
    before = rules["levels"].get(pair(a, b))
    hold(rules, world, a, "out")
    hold(rules, world, b, "in")
    if b in rules["all_to"] and pair(a, b) not in rules["without"]:
        rules["without"].append(pair(a, b))
    rules["cables"] = [c for c in rules["cables"] if (c["from"], c["to"]) != (a, b)]
    rules["levels"].pop(pair(a, b), None)

    def through(theirs, ours):                  # one to one if the effect has as many channels as the cable, else as well as it can be
        return list(zip(theirs, ours, strict=True)) if len(theirs) == len(ours) else join(list(dict.fromkeys(theirs)), ours)
    put(rules, world, a, key, through([p[0] for p in pairs], ins))
    put(rules, world, key, b, [(x, y) for y, x in through([p[1] for p in pairs], outs)] if len(pairs) == len(outs) else join(outs, list(dict.fromkeys(p[1] for p in pairs))))
    if before:
        rules["levels"][pair(a, key)] = before


def take_out(rules, key):
    """Remove an effect, and join what came into it with what it went to, also in the saved sets. A cable never ends where nothing is any more."""
    for r in (rules, *rules["sets"].values()):
        came, goes = [c for c in r["cables"] if c["to"] == key], [c for c in r["cables"] if c["from"] == key]
        for x in came:
            for y in goes:
                a, b, one, two = x["from"], y["to"], x["pairs"], y["pairs"]
                joined = [[p[0], q[1]] for p, q in zip(one, two, strict=True)] if len(one) == len(two) else [list(p) for p in join(list(dict.fromkeys(p[0] for p in one)), list(dict.fromkeys(q[1] for q in two)))]
                old = next((c for c in r["cables"] if (c["from"], c["to"]) == (a, b)), None)
                if old is None:
                    r["cables"].append({"from": a, "to": b, "pairs": joined})
                    if pair(a, key) in r["levels"]:
                        r["levels"][pair(a, b)] = r["levels"][pair(a, key)]
                if b in r["all_to"]:
                    r["without"] = [w for w in r["without"] if w != pair(a, b)]
        r["cables"] = [c for c in r["cables"] if key not in (c["from"], c["to"])]
        r["levels"] = {k: v for k, v in r["levels"].items() if key not in k.split("\t")}
        r["held"] = [h for h in r["held"] if h.partition(":")[2] != key]
        r["without"] = [w for w in r["without"] if key not in w.split("\t")]
        if key in r["all_to"]:
            everything(r, key)
    for name in ("names", "called", "spots"):
        rules[name].pop(key, None)
    rules["hidden"] = [k for k in rules["hidden"] if k != key]


def howls(world, a, b):
    """Whether this cable would lead a device's sound back into itself, which gets louder and louder."""
    x, y = world.boxes.get(a), world.boxes.get(b)
    if a == b:
        return True
    # Follow the sound on from there: speakers give a copy of what they play, and an effect gives what it makes of it. What a program does with a sound isn't known
    onward, seen, cables = [b], set(), world.cables()
    while onward:
        k = onward.pop()
        box = world.boxes.get(k)
        if k in seen or box is None or box.kind not in ("out", "fx", "mic") or not box.ins:
            continue
        seen.add(k)
        nexts = [q for p, q in cables if p == k]
        if a in nexts:
            return True
        onward += nexts
    # What another computer plays includes what this cable would play there
    return bool(x and y and x.kind == "far" and x.monitor and y.kind == "far" and x.pc == y.pc)


# ------------------------------------------------------------------- the plan

def left_alone(world, rules, key):
    """Whether a box keeps its cables while everything goes to the chosen devices: those devices themselves, since an equalizer still has to play on its speakers,
    and a loop that takes its sound from one of them, which would howl."""
    box = world.boxes.get(key)
    return key in rules["all_to"] or bool(box and box.kind == "fx" and any(howls(world, key, to) for to in rules["all_to"]))


def wanted(world, rules):
    """The cables that are to exist now: {(from, to): [(channel, channel)]}, with "everything to one device" taken into account."""
    out = {(c["from"], c["to"]): [tuple(p) for p in c["pairs"]] for c in rules["cables"]}
    goals = rules["all_to"]
    if not goals:
        return out
    extra = {(c["from"], c["to"]) for c in rules["cables"] if "extra" in c}
    before, out = out, {k: v for k, v in out.items() if not plays(world, k[1]) or k in extra or left_alone(world, rules, k[0])}      # what VMs and programs hear stays as it is
    came = {b.key for b in world.boxes.values() if b.streams("out")} | {a for a, b in before if plays(world, b)}
    # What other computers play comes along, if they share it. Not from the one that has the device, which would hear itself, and not from one that sends its
    # sound here already, which would be heard twice
    sent = {b.key[len("app:" + LENT):] for b in world.boxes.values() if b.key.startswith("app:" + LENT)}
    came |= {b.key for b in world.boxes.values() if b.kind == "far" and b.monitor and b.pc_name not in sent}
    # A copy of what one of these devices plays, or their computer, would bring everything a second time
    pcs = {world.boxes[to].pc for to in goals if to in world.boxes} - {""}
    came = {k for k in came if not left_alone(world, rules, k) and not (k in world.boxes and world.boxes[k].monitor and world.boxes[k].pc in pcs)}
    for to in goals:
        into = list(world.boxes[to].ins) if to in world.boxes else []
        for key in came:
            box = world.boxes.get(key)
            if box and box.outs and into and pair(key, to) not in rules["without"]:
                out[(key, to)] = join(box.outs, into)
    return out


def loop_name(a, b):
    return LOOP + hashlib.sha256(pair(a, b).encode()).hexdigest()[:12]


def plan(world, rules, before=()):
    """What has to be done so that the sound flows as the rules say: a list of steps, each a tuple.

    ("park", node, name)    tell WirePlumber that this stream belongs to our silent device with this name
    ("free", node)          let WirePlumber connect this stream again
    A recording is connected with what it records, whatever the rules say.

    ("link", out, in)       connect two ports        ("cut", link)    remove a link
    ("loop", name, n)       start a filter with n channels          ("unloop", name)  end it
    ("volume", node, v)     set the volume of a filter              ("delay", node, n, ms, awake)  set its delay for n channels. Not awake: it can't show that

    before: the cables that were wanted the last time, {(from, to): pairs of channels} or only their keys, so that those no longer wanted are removed. Cables that other programs made are left alone.
    It is called again after every change until nothing is left to do, so a step can wait for one before it."""
    steps, want = [], wanted(world, rules)
    held = set(rules["held"])
    # Our own cables that are no longer wanted, but still there. They have to go before WirePlumber gets the stream back: it would find a cable to the usual device,
    # make none of its own, and the stream would be silent once ours is removed
    leaving = {k for k in set(before) - set(want) if k in world.cables()}
    for box in world.boxes.values():
        for side, name in (("out", PARK), ("in", PARK_IN)):
            ours = f"{side}:{box.key}" in held or side == "out" and bool(rules["all_to"]) and not left_alone(world, rules, box.key)
            if ours and rules["fallback"] and not (side == "out" and any(k in world.boxes for k in rules["all_to"])):
                # The person wants the usual device when all chosen ones are gone
                others = [(b if side == "out" else a) for a, b in want if (a if side == "out" else b) == box.key]
                ours = not others and not rules["all_to"] or any(o in world.boxes for o in others)
            for node in box.streams(side):
                parked = bool(world.serials.get(name)) and world.targets.get(node) == world.serials[name]
                if ours and not parked and world.serials.get(name):
                    steps.append(("park", node, name))
                elif not ours and parked and not any((a if side == "out" else b) == box.key for a, b in leaving):       # also one that WirePlumber remembered from the last time
                    steps.append(("free", node))
    keep = set()
    for (a, b), pairs in want.items():
        x, y = world.boxes.get(a), world.boxes.get(b)
        volume, muted, delay = level(rules, a, b)
        name = loop_name(a, b)
        loop = world.loops.get(name)
        live = [(p, q) for (p, q) in world.links if world.port_of.get(p, ("",))[0] == a and world.port_of.get(q, ("",))[0] == b]
        if x is None or y is None:
            continue
        if muted:                               # no cable at all is the surest silence, and it costs nothing
            steps += [("cut", world.links[k]) for k in live]
            continue
        notes, pairs = [p for p in pairs if p[0].startswith(MIDI)], [p for p in pairs if not p[0].startswith(MIDI)]
        steps += [("link", p, q) for ca, cb in notes for p in x.outs.get(ca, ()) for q in y.ins.get(cb, ()) if (p, q) not in world.links]
        live = [k for k in live if not world.port_of[k[0]][2].startswith(MIDI)]
        if not pairs:                           # MIDI has no volume, so it needs no filter
            continue
        if volume == 1.0 and not delay and loop is None:
            steps += [("link", p, q) for ca, cb in pairs for p in x.outs.get(ca, ()) for q in y.ins.get(cb, ()) if (p, q) not in world.links]
            continue
        keep.add(name)                          # once it is there, it stays also at 100 %, so that moving the slider never makes a gap
        if loop is None:
            steps.append(("loop", name, len(pairs)))
            continue
        if loop["node"] is None or loop["filter"] is None or len(loop["in"]) < len(pairs) or len(loop["out"]) < len(pairs):
            if len(loop["in"]) and len(loop["out"]) and loop["node"] is not None:
                steps.append(("unloop", name))  # the cable has more channels than before
            continue
        wrong = abs(loop["volume"] - volume) > 0.004
        if wrong:
            steps.append(("volume", loop["node"], volume))
        if loop["delay"] != delay:
            # A filter that sleeps takes a new delay but shows the old one until sound wakes it. Waiting for that would be forever, because without cables it never wakes
            steps.append(("delay", loop["filter"], len(loop["in"]), delay, loop["awake"]))
            wrong = wrong or loop["awake"]
        if wrong:
            if not any((p, q) in world.links for p in loop["out"].values() for q in world.port_of):
                continue                        # nobody may hear it before it is set
        ready, right = True, set()
        for i, (ca, cb) in enumerate(pairs):
            inside, outside = loop["in"].get(f"AUX{i}"), loop["out"].get(f"AUX{i}")
            new = [(p, inside) for p in x.outs.get(ca, ())] + [(outside, q) for q in y.ins.get(cb, ())]
            right |= set(new)
            new = [k for k in new if None not in k and k not in world.links]
            steps += [("link", *k) for k in new]
            ready = ready and not new
        # One channel was taken away, so the others moved up in the filter. The filter is ours alone, so whatever else is connected to it is left over from before
        ends = {*loop["in"].values(), *loop["out"].values()}
        steps += [("cut", n) for k, n in world.links.items() if k not in right and ends & set(k)]
        if ready:                               # the plain cable goes when the other one plays
            steps += [("cut", world.links[k]) for k in live]
    steps += [("unloop", name) for name in world.loops if name not in keep]
    steps += [("link", *k) for k in record_links(world) if k not in world.links]
    for k in set(before) - set(want):
        steps += [("cut", n) for (p, q), n in world.links.items() if (world.port_of.get(p, ("",))[0], world.port_of.get(q, ("",))[0]) == k]
    for (a, b), pairs in before.items() if isinstance(before, dict) else ():        # single channels that were taken out of a cable that stays
        gone = {*map(tuple, pairs)} - {*map(tuple, want.get((a, b), pairs))}
        steps += [("cut", n) for (p, q), n in world.links.items() if (x := world.port_of.get(p)) and (y := world.port_of.get(q)) and (x[0], y[0]) == (a, b) and (x[2], y[2]) in gone and ("cut", n) not in steps]
    return steps


def record_links(world):
    """What recordings are connected with: [(out port, in port)]. A VM that starts to play again has new ports, and they get into the same recording."""
    out = []
    for rec in world.records.values():
        box = world.boxes.get(rec.get("virtmenu.from"))
        try:
            channels = json.loads(rec.get("virtmenu.channels") or "[]")
        except ValueError:
            continue
        if box is None or not rec["ports"]:
            continue
        into = [n for _place, n in sorted(rec["ports"])]
        for i, c in enumerate(channels):        # MIDI has one port for all channels
            out += [(p, into[min(i, len(into) - 1)]) for p in box.outs.get(c, ())]
    return out


# -------------------------------------------------------------- for the window

def names_only(world, vms=None):
    """The world as it is, with the names that the person knows the VMs by."""
    w = copy.copy(world)
    w.boxes = dict(world.boxes)
    for name, title in (vms or {}).items():
        key = "vm:" + clean(name)
        if key in w.boxes:
            w.boxes[key] = copy.copy(w.boxes[key])
            w.boxes[key].label = clean(title)
    return w


def with_missing(world, rules, vms=None, absent=True):
    """The world as the person sees it: also with what is not here now, and with the names that they gave to boxes.
    absent: False for only what is here, as JACK and Patchwire do it. What the person added is there all the same, or nobody could remove it when its program fails."""
    w = _with_missing(world, rules, vms) if absent else names_only(world, vms)
    for e in () if absent else rules["made"]:
        if isinstance(e, dict) and made_key(e) not in w.boxes:
            whole = _with_missing(world, rules, vms).boxes
            w.boxes[made_key(e)] = whole[made_key(e)]
    for key, name in rules["called"].items():
        if key in w.boxes:
            w.boxes[key] = copy.copy(w.boxes[key])
            w.boxes[key].label = clean(name) or w.boxes[key].label
    return w


def _with_missing(world, rules, vms):
    """The world with boxes for what is not here now: VMs that are off, and devices that a cable leads to. vms: this computer's VMs, {name in libvirt: name that the person sees}."""
    w = copy.copy(world)
    w.boxes = dict(world.boxes)

    def ghost(key, label, kind):
        ways = dict(outs={c: [] for c in ("FL", "FR")} if kind != "out" else {}, ins={c: [] for c in ("FL", "FR")} if kind not in ("mic",) else {})
        if kind == "midi" or any(p[0].startswith(MIDI) for c in rules["cables"] if key in (c["from"], c["to"]) for p in c["pairs"]):      # only its cables know its ports
            ways = {side: {p[i]: [] for c in rules["cables"] if c[end] == key for p in c["pairs"]} for side, end, i in (("outs", "from", 0), ("ins", "to", 1))}
        w.boxes.setdefault(key, far_box(key, label, here=False, **ways) if kind == "far" else Box(key, label, kind, here=False, **ways))
    for name, title in (vms or {}).items():
        ghost("vm:" + clean(name), clean(title), "vm")
        have = w.boxes["vm:" + clean(name)] = copy.copy(w.boxes["vm:" + clean(name)])
        have.label = clean(title)
        # When it runs but plays or records nothing yet, both sides can be connected all the same
        have.outs, have.ins = have.outs or {"FL": [], "FR": []}, have.ins or {"FL": [], "FR": []}
    for e in rules["made"]:                     # what was added is also seen when its program doesn't run, or nobody could remove it
        if isinstance(e, dict):
            ghost(made_key(e), str(e.get("label") or e.get("name")), made_kind(e))
    for key in {k for c in rules["cables"] for k in (c["from"], c["to"])} | set(rules["all_to"]):
        label, kind = (rules["names"].get(key) or [key.partition(":")[2], {"vm": "vm", "app": "app", "fx": "fx", "midi": "midi"}.get(key.partition(":")[0], "out")])[:2]
        ghost(key, label, kind)
    return w


def shown_cables(world, rules):
    """What to draw: {(from, to): (pairs, state)}. state: "on" (sound can flow), "wait" (it comes as soon as both ends are here) or "mute"."""
    out = {k: (v, "on") for k, v in world.cables().items() if k[0] != k[1]}      # what a program connects within itself is its own affair
    for (a, b), pairs in wanted(world, rules).items():
        x, y = world.boxes.get(a), world.boxes.get(b)
        if x is None or y is None:
            continue
        muted = level(rules, a, b)[1]
        out[(a, b)] = (set(pairs), "mute" if muted else "on" if x.here and y.here else "wait")
    return out


def where(world, rules, key, side):
    """The names of what a box plays on ("out") or hears ("in") now or as soon as it runs."""
    there = with_missing(world, rules)
    return [there.boxes[b if side == "out" else a].label + ("" if there.boxes[b if side == "out" else a].here else " (not here now)")
            for a, b in shown_cables(there, rules) if (a if side == "out" else b) == key]


class Watch:
    """PipeWire's objects for the open graph. One pw-dump stays and tells each change, as Patchwire does it.

    Before, the window started a new pw-dump every second. Each one asks every device for everything it can do, which is work inside the sound system itself,
    while sound plays."""

    def __init__(self):
        self.objects, self.lock = {}, threading.Lock()
        self.proc, self.wrong = None, ""
        self.told = lambda: None                # called in a thread after each change
        atexit.register(self.stop)

    def now(self):
        """All objects at the moment. The first time it waits until PipeWire has told them. Raises OSError when it can't be asked."""
        with self.lock:
            if self.proc is None or self.proc.poll() is not None:
                self.objects = {}
                self.proc = subprocess.Popen(["pw-dump", "--monitor", "--no-colors"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, text=True, errors="replace")
                self.first = threading.Event()
                threading.Thread(target=self.read, args=(self.proc, self.objects, self.first), daemon=True).start()
            told = self.first
        told.wait(8)
        with self.lock:
            if not self.objects:
                raise OSError(self.wrong or "PipeWire doesn't answer.")
            return dict(self.objects)

    def read(self, proc, objects, told):
        """Take what one pw-dump tells, until it ends."""
        lines = []
        for line in proc.stdout:
            lines.append(line)
            if line.rstrip("\n") == "]":        # each change is a list of its own, whose last bracket stands alone at the beginning of a line
                try:
                    change = json.loads("".join(lines))
                except ValueError:
                    change = []
                lines = []
                # Of a list of settings from which something was removed, pw-dump only tells that it is empty. So such a list is read anew, which is seldom, see Keeper.take()
                fresh = {}
                for n in {o.get("id") for o in change if "metadata" in o and o.get("id") in objects}:
                    try:
                        fresh.update({k: v for k, v in dump(only=n).items() if k == n and "metadata" in v})
                    except (OSError, subprocess.TimeoutExpired):
                        pass                    # then the change alone has to do
                with self.lock:
                    merge(objects, change)
                    objects.update(fresh)
                told.set()
                self.told()
        self.wrong = proc.stderr.read().strip()[-300:]
        proc.wait()
        with self.lock:
            objects.clear()                     # the next look starts another one
        told.set()

    def stop(self):
        """The graph closed."""
        with self.lock:
            proc, self.proc = self.proc, None
        if proc:
            proc.terminate()


def objects_in(text):
    """{number: object} of everything that one pw-dump wrote. Raises ValueError when it can't be read.

    That can be more than one list: when something changes while pw-dump is still asking, it writes the change as another list behind the first. Two of them at the same moment are enough for that, because each
    sees the other come and go. Read as one piece of JSON, that was an error, and for a moment it looked as if nothing played at all."""
    out, at, reader, text = {}, 0, json.JSONDecoder(), text.strip()
    while at < len(text):
        change, at = reader.raw_decode(text, at)
        merge(out, change)
        while at < len(text) and text[at].isspace():
            at += 1
    return out


def dump(run=subprocess.run, only=None):
    """All of PipeWire's objects now, {number: object}, or the one with the number `only`. Raises OSError when PipeWire can't be asked."""
    got = run(["pw-dump", *([] if only is None else [str(only)])], capture_output=True, text=True, errors="replace", timeout=8, stdin=subprocess.DEVNULL)
    if got.returncode or not got.stdout.strip():
        raise OSError((got.stderr or "PipeWire doesn't answer.").strip()[-300:])
    try:
        return objects_in(got.stdout)
    except ValueError as e:
        raise OSError(f"PipeWire's answer can't be read: {e}") from e
