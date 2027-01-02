"""The boxes and cables of the sound graph as Patchwire shows them, worked out from sound_graph.World. No GTK here.

Patchwire draws one box for each node of PipeWire: a VM that plays and records is two boxes, and so are two players of one program. The rules, though, are written for the
VM or the program as a whole, because the number of a node changes with every start. So each box here knows which box of the rules it belongs to (base), and a cable that the
person draws counts for all boxes with the same base.

The words, colours and names are those of node_color() and kind_label() in graphview.py, and of Node.label in model.py, of Patchwire 2.2.0. One thing is different, because
the person wants it so: a VM has its own name.
"""
import itertools
from dataclasses import dataclass, field

from . import sound_graph

PART = "\x1f"                                   # between the base and what tells apart the boxes of it. clean() lets no such sign into a base
ORDER = {c: i for i, c in enumerate("MONO FL FR FC LFE RL RR SL SR FLC FRC RC TC TFL TFC TFR TRL TRC TRR".split())}


@dataclass
class Item:
    key: str
    base: str                                   # the key in sound_graph.World.boxes, which the rules use
    label: str
    words: str                                  # what kind of thing it is
    colour: str                                 # a name in sound_canvas.COL
    node: int = 0                               # its number in PipeWire, 0 for something that isn't here now
    ins: dict = field(default_factory=dict)     # channel -> [numbers of ports]
    outs: dict = field(default_factory=dict)
    copies: set = field(default_factory=set)    # the channels among outs that only give a copy of what goes in, which Patchwire calls monitor ports
    group: str = ""                             # "play", "record", "out" or "in": what it can be compared with, see solo. "" for the rest
    loud: bool = False                          # whether it has a volume
    volume: float = 1.0
    muted: bool = False
    channels: int = 0
    default: bool = False
    fact: dict = field(default_factory=dict)    # what else is known about the node, see sound_graph.fact()

    @property
    def here(self):
        return bool(self.node)


def base(key):
    """The box of the rules that a box of the drawing belongs to."""
    return key.partition(PART)[0]


def _look(box, f):
    """(words, colour, group) of a node."""
    kind, name = f["class"], f["name"]
    group = "play" if kind.startswith("Stream/Output/Audio") else "record" if kind.startswith("Stream/Input/Audio") else "out" if kind.startswith("Audio/Sink") else "in" if kind.startswith("Audio/Source") else ""
    made = name.startswith(sound_graph.MADE)
    if made and f["virtual"]:
        made = False                            # virtual speakers and microphones aren't effects
    colour = ("fx" if made else "default" if box.kind == "far" else "jack" if f["jack"] else "stream" if kind.startswith("Stream/") else "virtual" if f["virtual"] else
              "sink" if group == "out" or kind == "Audio/Duplex" else "source" if group == "in" else "other")
    words = {"play": "App playing", "record": "App recording"}.get(group) if not made else None
    if not words:
        words = ("Effect" + (" output" if group == "play" else "") if made else "Network " + ("send" if group == "out" else "receive") if box.kind == "far" else "JACK client" if f["jack"] else
                 "Virtual " + ("output" if group == "out" else "input") if f["virtual"] else "Output device" if group == "out" or kind == "Audio/Duplex" else "Input device" if group == "in" else
                 "MIDI" if box.kind == "midi" or "Midi" in kind else kind or "Node")
    return words, colour, group


def _suffix(key, kind):
    """What tells apart the boxes of one base. What plays, and the device itself, keep the key as it is, so that their places stay when a program begins to record, too."""
    if key.startswith("dev:"):
        return "" if kind.startswith("Audio/") else "out" if "Output" in kind else "in"
    return "in" if kind.startswith("Stream/Input") else ""


def picture(world, shown, rules, copies=False):
    """(boxes, cables) to draw. world: what sound_graph.with_missing() gives. shown: its shown_cables(). copies: whether the monitor ports are shown that have no cable.

    boxes: {key: Item}. cables: {(key, channel, key, channel): state}, one for each channel, as in Patchwire. state: as in shown_cables()."""
    boxes, at = {}, {}                          # at: port -> (key of its box, channel)
    for b in world.boxes.values():
        nodes = [n for n in sorted(b.nodes) if n in world.facts]
        if not nodes:                           # it is only remembered
            boxes[b.key] = Item(b.key, b.key, b.label, "Not here now", "other", ins=b.ins, outs=b.outs)
            continue
        seen = {}
        for n in nodes:
            f = world.facts[n]
            ins, outs = ({c: mine for c, ports in side.items() if (mine := [p for p in ports if world.node_of.get(p) == n])} for side in (b.ins, b.outs))
            if not ins and not outs:
                continue                        # a paused program has no ports, and nothing could be joined with it
            tell = _suffix(b.key, f["class"])
            seen[tell] = seen.get(tell, 0) + 1
            key = b.key + (PART + tell if tell else "") + (f"{PART}#{seen[tell]}" if seen[tell] > 1 else "")
            words, colour, group = _look(b, f)
            label, media = b.label, f["media"]
            # What a player plays stands behind its name. Not for a VM, and not when the person gave the box a name
            if group in ("play", "record") and b.kind == "app" and b.key not in rules["called"] and media and media not in (label, f["app"]) and len(media) < 40:
                label = f"{label}: {media}"
            twins = {c for c, ports in outs.items() if any(p in world.copies for p in ports)}
            boxes[key] = Item(key, b.key, label, words, colour, n, *(dict(sorted(x.items(), key=lambda i: (i[0] in twins, ORDER.get(i[0], 99), i[1]))) for x in (ins, outs)), twins, group,
                              f["loud"] and b.sounds, f["volume"], f["muted"], f["channels"], b.key.startswith("dev:") and f["class"].startswith("Audio/") and sound_graph.usual(world, b.key), f)
            at.update({p: (key, c) for side in (ins, outs) for c, ports in side.items() for p in ports})
    parts = {}
    for i in boxes.values():
        parts.setdefault(i.base, []).append(i)
    # What is connected in PipeWire now, straight or through one of our filters for a volume or a delay
    real = {(at[a], at[b]) for a, b in world.links if a in at and b in at}
    for loop in world.loops.values():
        for n, port in loop["in"].items():
            came = [at[a] for a, b in world.links if b == port and a in at]
            goes = [at[b] for a, b in world.links if a == loop["out"].get(n) and b in at]
            real |= set(itertools.product(came, goes))
    cables, done = {}, set()
    for (ka, ca), (kb, cb) in sorted(real):
        a, b = base(ka), base(kb)
        if a != b or ka == kb:
            state = shown.get((a, b), ((), "on"))[1]
            cables[ka, ca, kb, cb] = "mute" if state == "mute" else "on"
            done.add((a, b, ca, cb))
    for (a, b), (pairs, state) in shown.items():        # and what the person connected, but isn't there: muted, or an end is missing
        for ca, cb in pairs:
            if (a, b, ca, cb) not in done:
                cables.update({(x.key, ca, y.key, cb): state for x in parts.get(a, ()) if ca in x.outs for y in parts.get(b, ()) if cb in y.ins})
    if not copies:
        used = {(a, ca) for a, ca, _b, _cb in cables}
        for i in boxes.values():
            if i.copies and i.group != "in":
                i.outs = {c: p for c, p in i.outs.items() if c not in i.copies or (i.key, c) in used}
    return {k: i for k, i in boxes.items() if i.ins or i.outs}, cables
