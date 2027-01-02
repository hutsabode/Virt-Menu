"""The sound graph: reading PipeWire, planning cables, and the drawing. The objects are made up in the form that pw-dump gives; the real thing needs a PipeWire."""
import json
import os
from types import SimpleNamespace

import pytest

from virtmenu import patchwire, sound_graph as g, sound_keeper, sound_plugins, sound_tools as t


class Fake:
    """A PipeWire that does what plan() says, so that a test sees where the sound ends up. parts: {number: object}"""

    def __init__(self):
        self.parts, self.last, self.targets = {}, 100, {}
        self.loops = {}                         # name -> the numbers of its two nodes
        for name, kind in ((g.PARK, "Audio/Sink"), (g.PARK_IN, "Audio/Source/Virtual")):
            self.node(name, kind, ())

    def new(self, kind, **more):
        self.last += 1
        self.parts[self.last] = {"id": self.last, "type": f"PipeWire:Interface:{kind}", **more}
        return self.last

    def node(self, name, kind, channels=("FL", "FR"), app="", client=None, words=""):
        p = {"node.name": name, "media.class": kind, "object.serial": self.last + 1001, "node.description": words or name}
        p.update({"application.name": app} if app else {}, **({"client.id": client} if client else {}))
        n = self.new("Node", info={"props": p, "params": {"Props": [{"channelVolumes": [1.0], "mute": False}]}})
        for way in (["output"] if "Output" in kind or "Source" in kind else ["input"] if "Input" in kind else ["input", "output"]):
            for c in channels:
                self.new("Port", info={"direction": way, "props": {"node.id": n, "audio.channel": c, **({"port.monitor": True} if way == "output" and kind == "Audio/Sink" else {})}})
        return n

    def client(self):
        return self.new("Client", info={"props": {}})

    def ports(self, node, way):
        return [n for n, o in self.parts.items() if o["type"].endswith("Port") and o["info"]["props"]["node.id"] == node and o["info"]["direction"] == way]

    def link(self, a, b):
        return self.new("Link", info={"output-port-id": a, "input-port-id": b})

    def drop(self, node):
        """A node goes, and with it its ports and their links."""
        ports = self.ports(node, "input") + self.ports(node, "output")
        for n in [n for n, o in self.parts.items() if n in (node, *ports) or o["type"].endswith("Link") and set(o["info"].values()) & set(ports)]:
            del self.parts[n]

    def world(self):
        meta = {"id": 1, "type": "PipeWire:Interface:Metadata", "props": {"metadata.name": "default"}, "metadata": [
            {"subject": n, "key": "target.object", "value": v} for n, v in self.targets.items()] + [{"subject": 0, "key": "default.audio.sink", "value": {"name": "speakers"}}]}
        return g.read_world([*self.parts.values(), meta], lambda c: {self.vm: "win11"}.get(c["id"], ""))

    vm = None                                   # the number of the client that is a VM

    def follow(self, rules, before=()):
        """Do steps until none is left, as the keeper does. More than a few rounds would mean that two steps undo each other."""
        for _round in range(12):
            w = self.world()
            steps = g.plan(w, rules, before)
            if not steps:
                return w
            for what, *a in steps:
                if what == "park":
                    self.targets[a[0]] = w.serials[a[1]]
                elif what == "free":
                    del self.targets[a[0]]
                elif what == "link":
                    self.link(*a)
                elif what == "cut":
                    self.parts.pop(a[0], None)
                elif what == "loop":
                    ch = [f"AUX{i}" for i in range(a[1])]
                    self.loops[a[0]] = self.node(a[0] + ".in", "Stream/Input/Audio", ch), self.node(a[0] + ".out", "Stream/Output/Audio", ch)
                elif what == "unloop":
                    for n in self.loops.pop(a[0]):
                        self.drop(n)
                elif what == "volume":
                    self.parts[a[0]]["info"]["params"]["Props"][0]["channelVolumes"] = [a[1] ** 3]
                elif what == "delay":
                    self.parts[a[0]]["info"]["params"]["Props"][1:] = [{"params": ["d0:Delay (s)", a[2] / 1000]}]
        raise AssertionError(f"It never comes to rest: {steps}")


@pytest.fixture
def pw():
    """Speakers, a headset, a microphone, a VM and a player. WirePlumber has connected both to the speakers."""
    f = Fake()
    f.speakers, f.headset, f.mic = f.node("speakers", "Audio/Sink"), f.node("headset", "Audio/Sink", words="Headset"), f.node("mic", "Audio/Source", ["MONO"])
    f.vm = f.client()
    f.win = f.node("qemu", "Stream/Output/Audio", client=f.vm)
    f.hears = f.node("qemu", "Stream/Input/Audio", client=f.vm)
    f.player = f.node("song", "Stream/Output/Audio", app="Player")
    for n in (f.win, f.player):
        for a, b in zip(f.ports(n, "output"), f.ports(f.speakers, "input"), strict=True):
            f.link(a, b)
    return f


@pytest.fixture
def rules():
    return g.load("/nowhere")


VM, PLAYER, SPEAKERS, HEADSET, MIC = "vm:win11", "app:Player", "dev:speakers", "dev:headset", "dev:mic"


# ----------------------------------------------------------------- the world

def test_each_vm_program_and_device_is_one_box(pw):
    w = pw.world()
    assert {k: b.kind for k, b in w.boxes.items()} == {VM: "vm", PLAYER: "app", SPEAKERS: "out", HEADSET: "out", MIC: "mic"}
    assert w.boxes[HEADSET].label == "Headset" and w.default["out"] == SPEAKERS
    assert set(w.cables()) == {(VM, SPEAKERS), (PLAYER, SPEAKERS)}
    assert w.boxes[VM].outs and w.boxes[VM].ins             # what it plays and what it hears are the same box


def test_the_devices_of_another_computer_belong_together():
    f = Fake()
    f.node(g.FAR + "aa.1", "Audio/Sink", words="Headset on OFFICE")
    f.node(g.FAR + "aa.2", "Audio/Source", words="Playing on Headset on OFFICE")
    sink, copy = f.world().boxes.values()
    assert (sink.kind, sink.pc, sink.pc_name, sink.monitor) == ("far", "aa", "OFFICE", False) and copy.monitor
    assert sink.ins and not sink.outs           # its copy would only be what was sent there from here


def test_changes_from_pipewire_are_merged():
    have = {1: {"id": 1, "info": {}}, 2: {"id": 2, "metadata": [{"subject": 5, "key": "a", "value": "x"}, {"subject": 6, "key": "a", "value": "y"}]}}
    g.merge(have, [{"id": 1, "info": None}, {"id": 2, "metadata": [{"subject": 5, "key": "a", "value": None}]}, {"id": 3, "info": {"props": {}}}])
    assert set(have) == {2, 3} and [e["subject"] for e in have[2]["metadata"]] == [6]


def test_channels_are_joined_by_name_and_a_single_one_goes_to_both_ears():
    assert g.join(["FL", "FR"], ["FR", "FL", "LFE"]) == [("FL", "FL"), ("FR", "FR")]
    assert g.join(["MONO"], ["FL", "FR", "LFE"]) == [("MONO", "FL"), ("MONO", "FR")]
    assert g.join(["FL", "FR"], ["MONO"]) == [("FL", "MONO"), ("FR", "MONO")]
    assert g.join(["out_1", "out_2"], ["FL", "FR"]) == [("out_1", "FL"), ("out_2", "FR")]


# ------------------------------------------------- everything that PipeWire has

class Studio(Fake):
    """A computer with an equalizer, a loop, a studio program and a MIDI keyboard besides."""

    def __init__(self):
        super().__init__()
        self.speakers, self.headset = self.node("speakers", "Audio/Sink"), self.node("headset", "Audio/Sink", words="Headset")
        self.eq, self.eq_out = self.couple("eq", "Audio/Sink", "Equalizer")
        self.loop, self.loop_out = self.couple("loop", "Stream/Input/Audio", "Loop")
        self.player = self.node("song", "Stream/Output/Audio", app="Player")
        self.synth = self.node("synth", "", (), app="Synth")
        self.parts[self.synth]["info"]["props"]["client.api"] = "jack"
        for way, name, kind in (("input", "notes", "8 bit raw midi"), ("output", "left", "32 bit float mono audio"), ("output", "right", "32 bit float mono audio")):
            self.port(self.synth, way, name, kind)
        self.bridge = self.node("Midi-Bridge", "Midi/Bridge", ())
        self.keys = self.port(self.bridge, "output", "Keystation:(capture_0) Keystation MIDI 1", "8 bit raw midi")
        self.port(self.bridge, "input", "Drums:(playback_0) ", "32 bit raw UMP")
        self.node("Dummy-Driver", "", ())
        self.node("webcam", "Video/Source", ("X",))

    def port(self, node, way, name, kind):
        return self.new("Port", info={"direction": way, "props": {"node.id": node, "port.name": name, "format.dsp": kind}})

    def couple(self, name, kind, words):
        """The two nodes of an effect. The first one also has a copy of what goes in, as in PipeWire."""
        a, b = self.node(name, kind, words=words), self.node(name + ".out", "Stream/Output/Audio", words=words)
        for n in (a, b):
            self.parts[n]["info"]["props"]["node.link-group"] = "group-" + name
        if not self.ports(a, "output"):
            for c in ("FL", "FR"):
                self.new("Port", info={"direction": "output", "props": {"node.id": a, "audio.channel": c}})
        for p in self.ports(a, "output"):
            self.parts[p]["info"]["props"]["port.monitor"] = True
        return a, b


EQ, LOOP, SYNTH, KEYS = "dev:eq", "fx:loop", "app:Synth", "midi:Keystation"


def test_everything_with_sound_or_midi_is_in_the_graph():
    f = Studio()
    w = f.world()
    assert {k: (b.kind, b.label) for k, b in w.boxes.items()} == {
        SPEAKERS: ("out", "speakers"), HEADSET: ("out", "Headset"), EQ: ("fx", "Equalizer"), LOOP: ("fx", "Loop"), PLAYER: ("app", "Player"),
        SYNTH: ("app", "Synth"), KEYS: ("midi", "Keystation"), "midi:Drums": ("midi", "Drums")}
    # An effect gives what it made of the sound, and not the copy of what went in
    assert w.boxes[EQ].outs == {c: [p] for c, p in zip(("FL", "FR"), f.ports(f.eq_out, "output"), strict=True)}
    assert w.boxes[EQ].loud() == [f.eq] and w.boxes[LOOP].loud() == [f.loop_out]
    assert list(w.boxes[SYNTH].ins) == ["midi:notes"] and list(w.boxes[SYNTH].outs) == ["left", "right"]
    assert w.boxes[KEYS].outs == {"midi:MIDI 1": [f.keys]} and list(w.boxes["midi:Drums"].ins) == ["midi:Port 1"]


def test_a_filter_that_only_takes_notes_is_no_effect():
    f = Studio()
    n = f.node("dump", "", ())
    f.parts[n]["info"]["props"]["media.category"] = "Midi/Filter"
    f.port(n, "input", "in", "8 bit raw midi")
    assert f.world().boxes["app:dump"].kind == "midi"


def test_notes_and_sound_are_never_joined():
    assert g.join(["left", "right", "midi:out"], ["FL", "FR", "midi:in"]) == [("left", "FL"), ("right", "FR"), ("midi:out", "midi:in")]
    assert not g.join(["midi:out"], ["FL", "FR"]) and not g.join(["left"], ["midi:in"])


def test_a_studio_program_and_a_keyboard_are_connected_like_anything_else(rules):
    f = Studio()
    g.connect(rules, f.world(), KEYS, SYNTH)
    g.connect(rules, f.world(), SYNTH, EQ)
    g.set_level(rules, KEYS, SYNTH, volume=0.5)             # it means nothing for notes, and must not start a filter
    w = f.follow(rules)
    assert w.cables() == {(KEYS, SYNTH): {("midi:MIDI 1", "midi:notes")}, (SYNTH, EQ): {("left", "FL"), ("right", "FR")}} and not w.loops
    g.set_level(rules, KEYS, SYNTH, muted=True)
    assert (KEYS, SYNTH) not in f.follow(rules).cables()
    f.drop(f.synth)                                         # when it is closed, its cable to the keyboard is still seen
    ghost = g.with_missing(f.world(), rules).boxes[SYNTH]
    assert not ghost.here and "midi:notes" in ghost.ins


def test_everything_through_an_equalizer_still_comes_out_of_it(rules):
    f = Studio()
    for n, to in ((f.eq_out, f.speakers), (f.player, f.speakers)):
        for a, b in zip(f.ports(n, "output"), f.ports(to, "input"), strict=True):
            f.link(a, b)
    g.connect(rules, f.world(), EQ, HEADSET)
    f.follow(rules)
    g.everything(rules, EQ)
    cables = set(f.follow(rules).cables())
    assert {(PLAYER, EQ), (EQ, HEADSET), (EQ, SPEAKERS)} <= cables and (EQ, EQ) not in cables
    assert (LOOP, EQ) in cables
    g.connect(rules, f.world(), SPEAKERS, LOOP)             # now it takes what the equalizer plays, so going back into it would howl
    assert (LOOP, EQ) not in f.follow(rules, before={(LOOP, EQ)}).cables()


def test_a_circle_of_cables_is_noticed(rules):
    f = Studio()
    for a, b in ((LOOP, HEADSET), (EQ, SPEAKERS)):
        g.connect(rules, f.world(), a, b)
    w = f.follow(rules)
    assert g.howls(w, HEADSET, LOOP) and not g.howls(w, SPEAKERS, LOOP) and not g.howls(w, PLAYER, LOOP)


def test_a_box_can_have_another_name(rules):
    f = Studio()
    rules["called"] = {HEADSET: "Night", "dev:gone": "x"}
    assert g.with_missing(f.world(), rules).boxes[HEADSET].label == "Night" and f.world().boxes[HEADSET].label == "Headset"


# ------------------------------------------------------------------ the plan

def test_without_rules_nothing_is_touched(pw, rules):
    assert g.plan(pw.world(), rules) == []


def test_a_second_cable_leaves_the_first_one(pw, rules):
    g.connect(rules, pw.world(), VM, HEADSET)
    w = pw.follow(rules)
    assert set(w.cables()) == {(VM, SPEAKERS), (VM, HEADSET), (PLAYER, SPEAKERS)}
    assert set(pw.targets) == {pw.win}          # only what the VM plays is taken from WirePlumber, not its microphone and not the player


def test_a_removed_cable_is_cut_and_the_vm_can_be_silent(pw, rules):
    before = set(g.wanted(pw.world(), rules))
    g.disconnect(rules, pw.world(), VM, SPEAKERS)
    w = pw.follow(rules, before | {(VM, SPEAKERS)})
    assert set(w.cables()) == {(PLAYER, SPEAKERS)}


def test_a_vm_that_starts_again_goes_where_it_belongs(pw, rules):
    g.connect(rules, pw.world(), VM, HEADSET)
    g.disconnect(rules, pw.world(), VM, SPEAKERS)
    pw.follow(rules, {(VM, SPEAKERS)})
    pw.drop(pw.win)
    pw.follow(rules)
    pw.node("qemu", "Stream/Output/Audio", client=pw.vm)
    assert (VM, HEADSET) in pw.follow(rules).cables()


def test_volume_and_delay_belong_to_one_cable(pw, rules):
    w = pw.world()
    g.connect(rules, w, VM, HEADSET)
    g.set_level(rules, VM, HEADSET, volume=0.5, delay=120)
    w = pw.follow(rules)
    loop, = w.loops.values()
    assert loop["volume"] == pytest.approx(0.5) and loop["delay"] == 120
    assert set(w.cables()) == {(VM, SPEAKERS), (VM, HEADSET), (PLAYER, SPEAKERS)}
    # The plain cable is gone, or the VM would be heard twice
    assert not any(w.port_of.get(a, ("",))[0] == VM and w.port_of.get(b, ("",))[0] == HEADSET for a, b in w.links)
    g.set_level(rules, VM, HEADSET, volume=1.0, delay=0)
    w = pw.follow(rules)
    assert w.loops and next(iter(w.loops.values()))["delay"] == 0       # the filter stays, so that the slider never makes a gap


def test_nothing_is_heard_through_a_filter_before_it_is_set(pw, rules):
    g.connect(rules, pw.world(), VM, HEADSET)
    g.set_level(rules, VM, HEADSET, volume=0.1)
    pw.targets[pw.win] = pw.world().serials[g.PARK]
    (_loop, name, n), = [s for s in g.plan(pw.world(), rules) if s[0] == "loop"]
    pw.loops[name] = pw.node(name + ".in", "Stream/Input/Audio", [f"AUX{i}" for i in range(n)]), pw.node(name + ".out", "Stream/Output/Audio", [f"AUX{i}" for i in range(n)])
    assert {s[0] for s in g.plan(pw.world(), rules)} >= {"volume"}
    w = pw.world()
    out = set(w.loops[name]["out"].values())
    assert not any(s[0] == "link" and s[1] in out for s in g.plan(w, rules))


def test_a_muted_cable_is_no_cable(pw, rules):
    g.connect(rules, pw.world(), VM, HEADSET)
    g.set_level(rules, VM, HEADSET, muted=True)
    assert (VM, HEADSET) not in pw.follow(rules).cables()
    g.set_level(rules, VM, HEADSET, muted=False)
    assert (VM, HEADSET) in pw.follow(rules).cables()


def test_everything_on_the_headset_and_back(pw, rules):
    g.connect(rules, pw.world(), MIC, VM)       # its microphone, which must stay
    w = pw.follow(rules)
    was = set(w.cables())
    before, rules["all_to"] = set(g.wanted(w, rules)), [HEADSET]
    for n in list(pw.parts):                    # WirePlumber takes its own cables away from a stream that belongs elsewhere
        if pw.parts.get(n, {}).get("type", "").endswith("Link") and pw.parts[n]["info"]["input-port-id"] in pw.ports(pw.speakers, "input"):
            del pw.parts[n]
    w = pw.follow(rules, before)
    assert set(w.cables()) == {(VM, HEADSET), (PLAYER, HEADSET), (MIC, VM)}
    before, rules["all_to"] = set(g.wanted(w, rules)), []
    w = pw.follow(rules, before)
    assert set(w.cables()) == was - {(VM, SPEAKERS), (PLAYER, SPEAKERS)}
    assert pw.win not in pw.targets and pw.player not in pw.targets     # they belong to WirePlumber again, which connects them to the speakers


def test_a_computer_whose_device_is_used_does_not_hear_itself(rules):
    f = Fake()
    f.node(g.FAR + "aa.1", "Audio/Sink", words="Headset on OFFICE")
    f.node(g.FAR + "aa.2", "Audio/Source", words="Playing on Headset on OFFICE")
    f.node(g.FAR + "bb.1", "Audio/Source", words="Playing on Speakers on KITCHEN")
    goal = f"dev:{g.FAR}aa.1"
    rules["all_to"] = [goal]
    assert set(g.wanted(f.world(), rules)) == {(f"dev:{g.FAR}bb.1", goal)}
    f.node("x", "Stream/Output/Audio", app=g.LENT + "KITCHEN")          # it sends its sound here by itself
    assert (f"dev:{g.FAR}bb.1", goal) not in g.wanted(f.world(), rules)
    assert g.howls(f.world(), f"dev:{g.FAR}aa.2", f"dev:{g.FAR}aa.1") and not g.howls(f.world(), f"dev:{g.FAR}bb.1", f"dev:{g.FAR}aa.1")


@pytest.mark.parametrize("fallback", [False, True])
def test_when_the_headset_is_gone_the_person_chose_what_happens(pw, rules, fallback):
    g.connect(rules, pw.world(), VM, HEADSET)
    g.disconnect(rules, pw.world(), VM, SPEAKERS)
    rules["fallback"] = fallback
    pw.follow(rules, {(VM, SPEAKERS)})
    pw.drop(pw.headset)
    pw.follow(rules)
    assert (pw.win in pw.targets) is not fallback       # held means silent. Free means that WirePlumber connects it to the usual device


# ----------------------------------------------------------------- the rules

def test_rules_are_kept_and_a_damaged_file_does_no_harm(tmp_path, pw, rules):
    path = str(tmp_path / "x" / "sound-graph.json")
    g.connect(rules, pw.world(), VM, HEADSET)
    g.set_level(rules, VM, HEADSET, volume=9, delay=-3)
    g.keep_set(rules, "Night")
    g.save(rules, path)
    assert g.load(path) == rules and g.level(rules, VM, HEADSET) == (g.LOUDEST, False, 0)
    for bad in ("", "[]", '{"cables": 5, "held": "x", "levels": {"a": null}}', '{"cables": [1, {"from": "a"}]}'):
        (tmp_path / "bad").write_text(bad)
        got = g.load(str(tmp_path / "bad"))
        assert got["cables"] == [] and got["held"] == []
        assert g.level({"levels": {g.pair("a", "b"): ["x"]}}, "a", "b") == (1.0, False, 0)


def test_a_saved_set_comes_back_whole(pw, rules):
    g.connect(rules, pw.world(), VM, HEADSET)
    g.keep_set(rules, "Night")
    g.release(rules, VM)
    rules["spots"] = {VM: [1, 2]}
    assert rules["cables"] == [] and rules["held"] == []
    g.use_set(rules, "Night")
    assert [(c["from"], c["to"]) for c in rules["cables"]] == [(VM, SPEAKERS), (VM, HEADSET)] and rules["spots"] == {VM: [1, 2]}
    rules["cables"].clear()
    assert rules["sets"]["Night"]["cables"]     # the set is a copy


def test_a_vm_that_is_off_can_be_connected(pw, rules):
    w = g.with_missing(pw.world(), rules, {"studio": "Ubuntu Studio"})
    g.connect(rules, w, "vm:studio", HEADSET)
    assert "out:vm:studio" in rules["held"]
    assert g.shown_cables(g.with_missing(pw.world(), rules, {"studio": "Ubuntu Studio"}), rules)[("vm:studio", HEADSET)][1] == "wait"
    assert g.where(pw.world(), rules, "vm:studio", "out") == ["Headset"]


# ---------------------------------------------------------------- the keeper

def test_the_keeper_does_each_step_once_until_pipewire_can_show_it(monkeypatch):
    k = sound_keeper.Keeper()
    now = [10.0]
    monkeypatch.setattr(sound_keeper.time, "monotonic", lambda: now[0])
    assert k.once(("link", 1, 2)) and not k.once(("link", 1, 2)) and k.once(("link", 1, 3))
    now[0] += sound_keeper.AGAIN + 0.1
    assert k.once(("link", 1, 2))


def test_the_keeper_sets_a_delay_for_each_channel(monkeypatch):
    k, ran = sound_keeper.Keeper(), []
    monkeypatch.setattr(k, "run", lambda *cmd: ran.append(cmd))
    k.do(None, ("delay", 44, 2, 125, True))
    assert ran == [("pw-cli", "set-param", "44", "Props", '{ params = [ "d0:Delay (s)" 0.125 "d1:Delay (s)" 0.125 ] }')]


def test_the_filter_of_a_cable_has_a_way_for_each_channel():
    text = sound_keeper.filter_text("virtmenu.cable.x", 3)
    assert text.count("label = delay") == 3 and '"d2:Out"' in text and "AUX3" not in text and text.count("{") == text.count("}")
    assert text.count("node.autoconnect = false") == 2      # or WirePlumber would connect it to the speakers


def test_the_keeper_leaves_pipewire_alone_while_nobody_decided_anything(monkeypatch, pw, rules):
    k, ran = sound_keeper.Keeper(), []
    k.rules = rules
    monkeypatch.setattr(k, "run", lambda *cmd: ran.append(cmd))
    monkeypatch.setattr(k, "world", pw.world)
    assert k.look() is False and ran == []


def test_status_of_a_program_that_is_gone_is_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    k = sound_keeper.Keeper()
    k.told["peers"] = [{"name": "OFFICE"}]
    k.tell()
    assert sound_keeper.status()["peers"] == [{"name": "OFFICE"}]
    assert (tmp_path / "virtmenu-sound.json").stat().st_mode & 0o077 == 0
    monkeypatch.setattr(sound_keeper.os, "kill", lambda *_a: (_ for _ in ()).throw(ProcessLookupError()))
    assert sound_keeper.status() == {}


def test_the_port_is_the_one_of_patchwire_everywhere():
    from virtmenu import gpu
    assert patchwire.PORT == sound_keeper.PORT
    assert str(patchwire.PORT) in open(gpu.__file__, encoding="utf-8").read()


def test_nothing_is_shared_before_the_person_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(patchwire, "FILE", tmp_path / "peers.json")
    assert patchwire.load()["share"] is False


# --------------------------------------------------------------- the drawing

def canvas_of(pw, rules, **more):
    """The drawing as the page makes it, and what it told the page."""
    canvas = pytest.importorskip("virtmenu.sound_canvas")
    from gi.repository import Gdk

    from virtmenu import sound_items
    if Gdk.Display.get_default() is None:
        pytest.skip("no screen")
    calls = []

    def tell(name):
        return lambda *a: calls.append((name, *a))
    w = pw.world()
    host = SimpleNamespace(sound_rules={**rules, **more}, **{n: tell(n) for n in ("say", "sound_plug", "sound_unplug", "sound_button", "sound_places", "sound_hide", "sound_show_all", "sound_popup")},
                           sound_mixer=lambda: None, sound_zoomed=lambda _z: None)
    c = canvas.Canvas(host)
    c.show_world(*sound_items.picture(w, g.shown_cables(w, rules), rules, more.get("copies", False)), {})
    return canvas, c, calls


def mouse(c, *way, button=1, state=0):
    """Press at the first place of the drawing, go to the others, and let go."""
    from gi.repository import Gdk
    t = Gdk.EventType
    made = [SimpleNamespace(type=t.MOTION_NOTIFY, button=button, state=Gdk.ModifierType(state), x=x * c.zoom + c.shift[0], y=y * c.zoom + c.shift[1]) for x, y in way]
    made[0].type = t.BUTTON_PRESS
    c._press(c, made[0])
    for e in made[1:]:
        c._move(c, e)
    c._release(c, made[-1])
    return made[0]


def test_the_boxes_have_the_measures_of_patchwire(pw, rules):
    """The person wants a copy of Patchwire's graph, so these numbers are its own."""
    canvas, c, _calls = canvas_of(pw, rules)
    assert (canvas.W, canvas.HEAD, canvas.ROW, canvas.RADIUS, canvas.GAP) == (230, 46, 19, 5, 16)
    assert c.height(c.boxes[SPEAKERS]) == 46 + 2 * 19 + 6
    assert canvas.COL["bg"] == pytest.approx((0x1e / 255, 0x21 / 255, 0x27 / 255))
    p = canvas.Canvas._curve((0, 0), (200, 50))
    assert p == ((0, 0), (100.0, 0), (100.0, 50), (200, 50))


def test_boxes_never_lie_on_top_of_each_other(pw, rules):
    canvas, c, _calls = canvas_of(pw, rules)
    at = [(x, y, c.height(c.boxes[k])) for k, (x, y) in c.places.items()]
    assert len(at) == 6                         # the VM has one for what it plays and one for what it records
    for i, (x, y, h) in enumerate(at):
        assert not any(abs(x - x2) < canvas.W and y < y2 + h2 and y2 < y + h for x2, y2, h2 in at[i + 1:])
    assert c.places[VM][0] < c.places[SPEAKERS][0]          # sound runs from left to right


def test_each_channel_has_a_cable_and_the_mouse_finds_everything(pw, rules):
    canvas, c, _calls = canvas_of(pw, rules)
    assert {k for k in c.cables if k[0] == VM} == {(VM, "FL", SPEAKERS, "FL"), (VM, "FR", SPEAKERS, "FR")}
    assert c.hit(*c.spot(VM, "out", "FR")) == ("port", VM, "out", "FR")
    x, y = c.places[HEADSET]
    assert c.hit(x + canvas.W / 2, y + 60) == ("box", HEADSET)
    for name, (bx, by, bw, bh) in c.buttons(c.boxes[HEADSET]).items():
        assert c.hit(x + bx + bw / 2, y + by + bh / 2) == ("button", HEADSET, name)
    a, b, d, e = c.way((PLAYER, "FL", SPEAKERS, "FL"))
    assert c.hit(*((a[i] + 3 * b[i] + 3 * d[i] + e[i]) / 8 for i in (0, 1)))[0] == "cable"


def test_cables_are_drawn_and_removed_with_the_mouse(pw, rules):
    from gi.repository import Gdk
    _canvas, c, calls = canvas_of(pw, rules)
    out, into = c.spot(VM, "out", "FL"), c.spot(HEADSET, "in", "FL")
    mouse(c, out, into)
    mouse(c, into, out)                         # from either end
    assert calls == [("sound_plug", VM, HEADSET, [("FL", "FL")])] * 2
    mouse(c, out, (c.places[HEADSET][0] + 100, c.places[HEADSET][1] + 12))      # onto the box: every channel
    assert calls[2:] == [("sound_plug", VM, HEADSET)]
    mouse(c, out, c.spot(PLAYER, "out", "FL"))  # two that both give sound
    assert len(calls) == 3
    p = c.way((VM, "FL", SPEAKERS, "FL"))
    e = mouse(c, tuple((p[0][i] + 3 * p[1][i] + 3 * p[2][i] + p[3][i]) / 8 for i in (0, 1)))
    e.type = Gdk.EventType.DOUBLE_BUTTON_PRESS
    c._press(c, e)
    assert calls[3][0] == "sound_unplug" and len(calls) == 4


def test_a_box_dropped_on_another_goes_to_the_nearest_free_place(pw, rules):
    canvas, c, calls = canvas_of(pw, rules)
    rest = {k: v for k, v in c.places.items() if k != HEADSET}
    (x, y), (x2, y2) = c.places[HEADSET], c.places[VM]
    mouse(c, (x + 50, y + 60), (x2 + 60, y2 + 65))
    assert {k: v for k, v in c.places.items() if k != HEADSET} == rest and calls[-1][0] == "sound_places"
    h, spots = c.height(c.boxes[HEADSET]), [(*rest[k], c.height(c.boxes[k])) for k in rest]
    assert not c._hits(*c.places[HEADSET], h, spots) and c.places[HEADSET] != (x, y)


def test_a_new_box_appears_beside_its_kind(pw, rules):
    """Also after Auto-arrange, which puts the columns anywhere. It must not appear outside of the window."""
    from virtmenu import sound_items
    _canvas, c, _calls = canvas_of(pw, rules)
    before = dict(c.places)
    n = pw.node("mpv", "Stream/Output/Audio", ["FL", "FR"], app="mpv")
    assert n
    w = pw.world()
    c.show_world(*sound_items.picture(w, g.shown_cables(w, rules), rules, False), {})
    new, = set(c.boxes) - set(before)
    assert c.places[new][0] == before[VM][0] and {k: c.places[k] for k in before} == before


def test_the_ports_with_a_copy_show_when_asked_for(pw, rules):
    canvas, c, _calls = canvas_of(pw, rules)
    assert not c.boxes[SPEAKERS].outs and canvas.port_name(c.boxes[SPEAKERS], "in", "FL") == "FL"
    canvas, c, _calls = canvas_of(pw, rules, copies=True)
    assert list(c.boxes[SPEAKERS].outs) == ["FL", "FR"]
    assert canvas.port_name(c.boxes[SPEAKERS], "out", "FL") == "monitor FL" and canvas.port_name(c.boxes[SPEAKERS], "in", "FL") == "FL"


def test_a_single_channel_can_be_taken_out_of_a_cable(pw, rules):
    """The cable stays, so only its other channel is removed. It once came back, because the keeper looked at whole cables."""
    w = pw.world()
    g.connect(rules, w, VM, HEADSET)
    had = g.wanted(w, rules)
    g.disconnect(rules, w, VM, SPEAKERS, {("FL", "FL")})
    cut = [s[1] for s in g.plan(w, rules, had) if s[0] == "cut"]
    ends = [(w.port_of[p], w.port_of[q]) for (p, q), n in w.links.items() if n in cut]
    assert [(a[0], a[2], b[0], b[2]) for a, b in ends] == [(VM, "FL", SPEAKERS, "FL")]


def test_a_removed_setting_is_noticed(monkeypatch):
    """pw-dump tells the removal of a setting as an empty list. The stream has to count as free then, or it would never be parked again."""
    from virtmenu import sound_graph, sound_keeper
    k = sound_keeper.Keeper()
    have = [{"subject": 5, "key": "target.object", "value": 77}, {"subject": 0, "key": "default.audio.sink", "value": {"name": "a"}}]
    k.take([{"id": 9, "type": "PipeWire:Interface:Metadata", "metadata": have}])
    monkeypatch.setattr(sound_graph, "dump", lambda only=None: {9: {"id": 9, "metadata": have[1:]}})
    k.take([{"id": 9, "metadata": []}])
    assert [e["subject"] for e in k.objects[9]["metadata"]] == [0]


def test_our_cables_go_before_a_stream_is_handed_back(pw, rules):
    """WirePlumber connects a stream the moment it gets it back. If our cable to the usual device were still there, it would make none, and then ours would go: silence."""
    g.connect(rules, pw.world(), PLAYER, HEADSET)           # it plays on the speakers as well, and both cables are ours from now on
    pw.follow(rules)
    before = set(g.wanted(pw.world(), rules))
    g.release(rules, PLAYER)
    first = g.plan(pw.world(), rules, before)
    assert "cut" in {s[0] for s in first} and "free" not in {s[0] for s in first}
    for n in [s[1] for s in first if s[0] == "cut"]:
        del pw.parts[n]
    assert ("free", pw.player) in g.plan(pw.world(), rules, before)


# ------------------------------------------------- several devices, and names

def test_everything_plays_on_two_devices_and_a_cable_can_be_added_meanwhile(pw, rules):
    third = pw.node("tv", "Audio/Sink")
    assert third
    g.everything(rules, HEADSET)
    g.everything(rules, SPEAKERS)
    want = {(x, y) for x in (VM, PLAYER) for y in (HEADSET, SPEAKERS)}
    w = pw.follow(rules)
    assert set(w.cables()) == want
    g.connect(rules, w, VM, "dev:tv")
    g.disconnect(rules, w, PLAYER, SPEAKERS)
    before = set(g.wanted(w, {**rules, "without": []}))
    w = pw.follow(rules, before)
    assert set(w.cables()) == want - {(PLAYER, SPEAKERS)} | {(VM, "dev:tv")}
    g.put_back(rules)
    assert rules["cables"] == [] and rules["held"] == [] and g.wanted(w, rules) == {}       # as if nothing had been


def test_the_last_device_taken_away_puts_everything_back(pw, rules):
    g.connect(rules, pw.world(), VM, HEADSET)
    was = g.wanted(pw.world(), rules)
    g.everything(rules, SPEAKERS)
    g.connect(rules, pw.world(), VM, HEADSET)               # it had this one before as well
    g.everything(rules, SPEAKERS)
    assert g.wanted(pw.world(), rules) == was and not any("extra" in c for c in rules["cables"])


def test_the_one_device_of_version_1_94_is_read(tmp_path):
    (tmp_path / "r").write_text('{"all_to": "dev:a", "sets": {"Night": {"all_to": "dev:b"}, "Day": {"all_to": ""}}}')
    got = g.load(str(tmp_path / "r"))
    assert got["all_to"] == ["dev:a"] and got["sets"]["Night"]["all_to"] == ["dev:b"] and got["sets"]["Day"]["all_to"] == []


def hardware(routes=(), **p):
    return {"id": 1, "type": "PipeWire:Interface:Device", "info": {"props": {k.replace("_", "."): v for k, v in p.items()}, "params": {"Route": list(routes)}}}


@pytest.mark.parametrize("device, node, name", [
    (hardware(device_api="bluez5", device_alias="INSIGNIA NS-2810BT", device_description="INSIGNIA"), {}, "INSIGNIA NS-2810BT"),
    (hardware(device_description="USB Audio Device", device_vendor_name="C-Media Electronics, Inc.", device_product_name="USB Audio Device"), {}, "C-Media USB Audio Device"),
    (hardware(device_description="Logitech G560", device_vendor_name="Logitech, Inc.", device_product_name="Logitech G560 Gaming Speaker"), {}, "Logitech G560 Gaming Speaker"),
    (hardware([{"device": 4, "info": [2, "port.type", "hdmi", "device.product.name", "ASUS VG27A"]}, {"device": 5, "info": [1, "device.product.name", "Other"]}],
              device_description="Navi 21 HDMI Audio", device_vendor_name="Advanced Micro Devices, Inc. [AMD/ATI]", device_product_name="Navi 21 HDMI Audio"), {}, "ASUS VG27A"),
    (hardware(device_description="Navi 21 HDMI Audio", device_vendor_name="Advanced Micro Devices, Inc. [AMD/ATI]", device_product_name="Navi 21 HDMI Audio"), {}, "AMD Navi 21 HDMI Audio"),
    (hardware(device_description="Navi 21 HDMI Audio", device_product_name="Navi 21 HDMI Audio"), {"node.description": "My television"}, "My television"),
    (None, {"node.description": "Combined"}, "Combined"),
])
def test_devices_have_the_names_that_people_know(device, node, name):
    usual = (device or {"info": {"props": {}}})["info"]["props"].get("device.description", "x")
    assert g.device_name({"node.description": f"{usual} Digital Stereo", "card.profile.device": 4, **node}, device)[0] == name


def test_equal_names_can_be_told_apart():
    boxes = {k: g.Box(k, "HP", "out", detail=d) for k, d in (("a", "HDMI 1"), ("b", "HDMI 2"), ("c", "HDMI 2"), ("d", ""))}
    g.distinct(boxes)
    assert len({b.label for b in boxes.values()}) == 4 and boxes["a"].label == "HP (HDMI 1)"


def test_a_vm_has_the_name_that_virt_menu_shows(pw, rules):
    assert g.with_missing(pw.world(), rules, {"win11": "Games"}).boxes[VM].label == "Games"


def test_the_lists_come_back_with_a_vms_screen():
    """A live screen leaves the page before it in place, hidden. Before, only the end of that page brought the lists back, so they stayed away behind a VM's screen."""
    import inspect

    from virtmenu import app
    steps = inspect.getsource(app.App.open_page)
    assert steps.index("self.sound_left(self.sound_canvas)") < steps.index("if page is not None:")


def test_a_sleeping_filter_gets_its_cables_although_it_shows_no_delay(pw, rules, monkeypatch):
    """A new filter sleeps until it has cables, and shows a delay of 0 until then. Version 1.95 waited for the right delay first, so the delay never came."""
    g.connect(rules, pw.world(), VM, HEADSET)
    g.set_level(rules, VM, HEADSET, delay=500)
    world, ran = pw.world, []

    def asleep():
        w = world()
        for loop in w.loops.values():
            loop.update(awake=False, delay=0)
        return w
    k = sound_keeper.Keeper()
    k.rules = rules
    (_what, name, n), = [s for s in g.plan(world(), rules) if s[0] == "loop"]
    pw.node(name + ".in", "Stream/Input/Audio", [f"AUX{i}" for i in range(n)])
    pw.node(name + ".out", "Stream/Output/Audio", [f"AUX{i}" for i in range(n)])
    monkeypatch.setattr(k, "world", asleep)
    monkeypatch.setattr(k, "do", lambda _w, s: (ran.append(s), s[0] == "delay" and k.delays.update({s[1]: s[3]}), s[0] == "link" and pw.link(*s[1:]), s[0] == "park" and pw.targets.update({s[1]: _w.serials[s[2]]})))
    k.look()
    kinds = [s[0] for s in ran]
    assert kinds.count("delay") == 1 and kinds.index("delay") < kinds.index("link") and kinds.count("link") >= 4
    ran.clear()
    k.done.clear()
    k.look()
    assert not any(s[0] == "delay" for s in ran)            # told once is enough


# ------------------------------------------------------------ the level meters

def test_the_meters_listen_exactly_as_patchwire_does():
    """The person knows that sound keeps its speed with Patchwire open, so nothing here may differ from it: not the rate, not the delay, and passive, so that no device wakes up for it."""
    from virtmenu import sound_meters
    cmd = sound_meters.command(5, dict(serial=77, name="speakers", **{"class": "Audio/Sink"}, app="", state="running", channels=2, bluez=False))
    text = " ".join(cmd)
    assert cmd[0] == "parec" and "--rate=2000" in cmd and "--latency-msec=40" in cmd and "--format=float32le" in cmd and "node.passive=true" in text and "--client-name=Patchwire meter" in cmd


def test_a_meter_is_no_box_and_no_cable(pw):
    n = pw.node("Patchwire meter", "Stream/Input/Audio", ["MONO"], app="Patchwire meter")
    port, = pw.ports(n, "input")
    pw.link(pw.ports(pw.win, "output")[0], port)
    w = pw.world()
    assert len(w.boxes) == 5 and set(w.cables()) == {(VM, SPEAKERS), (PLAYER, SPEAKERS)}


# ------------------------------------------------------------ what is added

ECHO = {"kind": "builtin", "id": "delay", "label": "delay", "name": "Echo", "ins": 1, "outs": 1, "controls": [{"name": "Feedback", "min": 0.0, "max": 0.95, "default": 0.4}], "config": {"max-delay": 2.1}}


def added(rules, kind="plugin", number="a1b2c3", **more):
    """An entry as the window writes it."""
    e = {"name": f"{g.MADE}{kind}-{number}", "type": kind, "label": 'My "own"', **({"plugin": ECHO, "ins": ["FL", "FR"], "outs": ["FL", "FR"]} if kind == "plugin" else {}), **more}
    rules["made"].append(e)
    return e


def test_an_effect_stands_on_a_cable_and_leaves_no_hole(pw, rules):
    e = added(rules)
    key = g.made_key(e)
    g.connect(rules, pw.world(), PLAYER, HEADSET)
    g.set_level(rules, PLAYER, HEADSET, volume=0.5, delay=20)
    g.keep_set(rules, "Night")
    g.insert(rules, pw.world(), PLAYER, HEADSET, key, e["ins"], e["outs"])
    a = pw.node(e["name"], "Stream/Input/Audio")
    b = pw.node(e["name"] + ".out", "Stream/Output/Audio")
    for n in (a, b):
        pw.parts[n]["info"]["props"]["node.link-group"] = "fx"
    cables = pw.follow(rules).cables()
    assert cables[key, HEADSET] == {("FL", "FL"), ("FR", "FR")} and (PLAYER, key) in cables and (PLAYER, HEADSET) not in cables and (PLAYER, SPEAKERS) in cables
    assert g.level(rules, PLAYER, key) == (0.5, False, 20)
    g.keep_set(rules, "With echo")
    g.take_out(rules, key)
    for r in (rules, *rules["sets"].values()):              # the saved set must not lead into nothing either
        assert [c["pairs"] for c in r["cables"] if (c["from"], c["to"]) == (PLAYER, HEADSET)] == [[["FL", "FL"], ["FR", "FR"]]]
        assert g.level(r, PLAYER, HEADSET) == (0.5, False, 20) and key not in str(r["cables"]) + str(r["levels"]) + str(r["held"])


def test_an_effect_works_while_everything_plays_on_the_headset(pw, rules):
    e = added(rules)
    key = g.made_key(e)
    g.everything(rules, HEADSET)
    pw.follow(rules)
    g.insert(rules, pw.world(), PLAYER, HEADSET, key, e["ins"], e["outs"])
    for name, kind in ((e["name"], "Stream/Input/Audio"), (e["name"] + ".out", "Stream/Output/Audio")):
        pw.parts[pw.node(name, kind)]["info"]["props"]["node.link-group"] = "fx"
    cables = pw.follow(rules, {(PLAYER, HEADSET), (VM, HEADSET)}).cables()      # as the keeper remembers them
    assert {(PLAYER, key), (key, HEADSET), (VM, HEADSET)} <= set(cables) and (PLAYER, HEADSET) not in cables
    g.take_out(rules, key)
    assert (PLAYER, HEADSET) in g.wanted(pw.world(), rules)


def test_the_channels_of_an_effect_fit_its_cable():
    one_to_two, stereo = {"ins": 1, "outs": 2}, [("FL", "FL"), ("FR", "FR")]
    assert t.fitting(ECHO, stereo) == (["FL", "FR"], ["FL", "FR"])
    assert t.fitting(one_to_two, stereo) == (["MONO"], ["FL", "FR"])
    assert t.fitting(ECHO, [("MONO", "FL"), ("MONO", "FR")]) == (["FL", "FR"], ["FL", "FR"])
    assert t.fitting({"ins": 2, "outs": 2}, [("left", "in")]) == (["FL", "FR"], ["FL", "FR"])


@pytest.mark.parametrize("kind", ["speakers", "mic", "loop", "eq", "clean", "plugin"])
def test_a_name_can_not_break_out_of_the_settings(rules, kind):
    e = added(rules, kind, label='x" } evil = { "', **{"from": 'dev:a" b', "to": "dev:c"} if kind in ("loop", "eq", "clean") else {})
    text = t.text(e)
    assert '"x\\" } evil = { \\""' in text and text.count("{") - text.count("}") == 0
    assert t.known(rules["made"]) == [e] and not t.known([{**e, "name": g.MADE + "../../x"}, {"type": kind}, 7])


def test_moving_a_slider_starts_nothing_anew(rules):
    e = added(rules)
    before, text = t.shape(e), t.text(e)
    e["values"] = {"Feedback": 0.8}
    assert t.shape(e) == before and t.text(e) != text
    assert t.set_command(e, 7, "Feedback", 0.8) == ["pw-cli", "set-param", "7", "Props", '{ params = [ "fx:Feedback" 0.8 ] }']


def test_the_keeper_runs_what_was_added_and_waits_longer_each_time_it_ends(tmp_path, monkeypatch, rules):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    started, clock = [], [100.0]

    class Proc:
        def __init__(self, cmd, stderr, **_kw):
            started.append(cmd)
            stderr.write("[E][15:51:42] filter-graph | [ filter-graph.c: 2384 impl_init()] can't load graph: No such file\nmore\n")
            self.over = None

        def poll(self):
            return self.over

        def terminate(self):
            self.over = 0

        def wait(self, _t=None):
            return 0
    monkeypatch.setattr(sound_keeper.subprocess, "Popen", Proc)
    monkeypatch.setattr(sound_keeper.time, "monotonic", lambda: clock[0])
    k = sound_keeper.Keeper()
    k.rules = rules
    e = added(rules)
    assert k.keep_made() and not k.keep_made() and len(started) == 1
    k.made[e["name"]]["proc"].over = 1
    assert k.keep_made() and k.told["made"] == {e["name"]: "can't load graph: No such file"} and len(started) == 1        # not at once
    clock[0] += 1.1
    k.keep_made()
    assert len(started) == 2
    k.made[e["name"]]["proc"].over = 1
    clock[0] += 1.1
    k.keep_made()
    assert len(started) == 2                                # now it waits twice as long
    clock[0] += 1
    k.keep_made()
    clock[0] += 6
    assert not k.keep_made() and not k.told["made"]         # it stays up, so all is well
    rules["made"].clear()
    k.keep_made()
    assert not k.made and not list(tmp_path.glob("virtmenu.made*"))


def test_a_recording_goes_on_when_the_vm_plays_again(pw, rules):
    box = pw.world().boxes[VM]
    cmd = t.record_command(box, "/tmp/x.flac")
    more = json.loads(cmd[cmd.index("-P") + 1])
    rec = pw.node(more["node.name"], "Stream/Input/Audio")
    pw.parts[rec]["info"]["props"].update(more)
    for i, p in enumerate(pw.ports(rec, "input")):
        pw.parts[p]["info"]["props"]["port.id"] = i
    w = pw.follow(rules)
    into = pw.ports(rec, "input")
    assert not any("Recording" in b.label for b in w.boxes.values()) and {(a, b) for a, b in w.links if b in into} == set(zip(pw.ports(pw.win, "output"), into, strict=True))
    pw.drop(pw.win)
    pw.follow(rules)
    pw.win = pw.node("qemu", "Stream/Output/Audio", client=pw.vm)
    assert {(a, b) for a, b in pw.follow(rules).links if b in into} == set(zip(pw.ports(pw.win, "output"), into, strict=True))


def test_notes_are_recorded_as_notes():
    f = Studio()
    cmd = t.record_command(f.world().boxes[KEYS], "/tmp/x.mid", True)
    assert "--midi" in cmd and "--channels" not in cmd and json.loads(json.loads(cmd[cmd.index("-P") + 1])["virtmenu.channels"]) == ["midi:MIDI 1"]


def test_what_was_added_can_be_removed_although_it_does_not_run(pw, rules):
    e = added(rules)
    assert not g.with_missing(pw.world(), rules).boxes[g.made_key(e)].here


def test_a_plugin_that_crashes_does_not_hide_the_others(monkeypatch, tmp_path):
    for n in "abc":
        (tmp_path / f"{n}.so").write_text("")
    monkeypatch.setattr(sound_plugins, "LADSPA_DIRS", [str(tmp_path)])

    def run(cmd, **_kw):
        files = [os.path.basename(f) for f in cmd[5:]]
        lines = [json.dumps([{"name": f}]) for f in files[:files.index("b.so")]] if "b.so" in files else [json.dumps([{"name": f}]) for f in files]
        return SimpleNamespace(stdout="noise\n" + "\n".join(lines))
    monkeypatch.setattr(sound_plugins.subprocess, "run", run)
    assert [p["name"] for p in sound_plugins.scan_ladspa()] == ["a.so", "c.so"]


def test_an_lv2_description_is_read():
    text = sound_plugins._expand("""@prefix lv2: <http://lv2plug.in/ns/lv2core#> .
<urn:x> lv2:port [ a lv2:InputPort, lv2:AudioPort ; lv2:symbol "in" ] , [ a lv2:OutputPort, lv2:AudioPort ; lv2:symbol "out" ] ,
 [ a lv2:InputPort, lv2:ControlPort ; lv2:symbol "gain" ; lv2:name "Gain" ; lv2:minimum -10.0 ; lv2:maximum 10 ; lv2:default 1.5 ] .
""")
    ins, outs, controls = sound_plugins._parse_lv2_ttl(text)
    assert (ins, outs) == (1, 1) and [(c["title"], c["min"], c["max"], c["default"]) for c in controls] == [("Gain", -10.0, 10.0, 1.5)]


def test_the_service_ends_however_often_it_is_told_to(tmp_path):
    """Two signals in a row once locked it up: the second one interrupted the first one, while that held the lock of an event."""
    import signal
    import subprocess
    import sys
    import time
    from pathlib import Path
    code = ("import sys; sys.path.insert(0, sys.argv[1]); from virtmenu.sound_keeper import Keeper\n"
            "k = Keeper(); k.follow = k.share = k.watch_files = k.give_back = lambda: None\n"
            "k.look = lambda: print('ready', flush=True)\nk.changed.set(); k.main(); print('gave back', flush=True)")
    env = {**os.environ, "XDG_RUNTIME_DIR": str(tmp_path), "XDG_CONFIG_HOME": str(tmp_path)}
    for _i in range(8):
        proc = subprocess.Popen([sys.executable, "-B", "-c", code, str(Path(__file__).resolve().parent.parent)], env=env, stdout=subprocess.PIPE, text=True)
        try:
            assert proc.stdout.readline() == "ready\n"
            for _j in range(200):
                if proc.poll() is None:
                    proc.send_signal(signal.SIGTERM)
                    time.sleep(0.0001)
            proc.wait(10)
            assert proc.stdout.read() == "gave back\n"      # a signal after that finds only an interpreter that is closing down, which may end by it
        finally:
            proc.kill()
            proc.wait()
            proc.stdout.close()


# ------------------------------------------------ the window leaves the sound alone

def test_nothing_listens_while_nobody_can_see_the_meters():
    """On a real computer everything played too fast while virtual-virtman was open. What records from the devices may run only for meters that can be seen."""
    page = pytest.importorskip("virtmenu.sound_graph_page")
    for mapped, wanted in ((True, False), (False, True)):
        did = []
        meters = SimpleNamespace(follow=lambda *_a, did=did: did.append("follow"), stop=lambda did=did: did.append("stop"))
        canvas = SimpleNamespace(boxes={}, get_mapped=lambda mapped=mapped: mapped)
        host = SimpleNamespace(sound_canvas=canvas, get_window=lambda: None, sound_rules={"meters": wanted}, sound_world=g.World(), sound_meters=meters, sound_ticks=0, bg=lambda work, **_k: work())
        page.SoundGraphPages.sound_listen(host)
        assert did == ["stop"] and host.sound_ticks == 0


def test_one_pw_dump_serves_the_open_graph(monkeypatch):
    runs = []

    class Dump:
        def __init__(self, cmd, **_k):
            runs.append(cmd)
            self.gone, self.end = None, __import__("threading").Event()
            self.stderr = SimpleNamespace(read=lambda: "it ended")
            self.stdout = self.lines()

        def lines(self):
            yield from ('[{"id": 5, "info": {"props": {}}}\n', "]\n", '[{"id": 6, "info": {"props": {}}}, {"id": 5, "info": null}\n', "]\n")
            self.end.wait(5)

        def poll(self):
            return self.gone

        def wait(self):
            self.gone = 0

        def terminate(self):
            self.end.set()
    monkeypatch.setattr(g.subprocess, "Popen", Dump)
    w = g.Watch()
    w.now()
    for _ in range(100):
        if set(w.now()) == {6}:
            break
        __import__("time").sleep(0.01)
    assert set(w.now()) == {6} and len(runs) == 1 and "--monitor" in runs[0]
    w.stop()
    w.now()
    assert len(runs) == 2                       # the next page looks anew
    w.stop()


def test_mute_and_volume_of_a_box(monkeypatch):
    """Mute alone comes without a volume, which once was an error."""
    page = pytest.importorskip("virtmenu.sound_graph_page")
    ran = []
    monkeypatch.setattr(page.subprocess, "run", lambda cmd, **_k: ran.append(cmd))
    host = SimpleNamespace(bg=lambda work, *a, **k: work(), sound_canvas=None, sound_refresh=lambda *a: None, sound_moved=0)
    item = SimpleNamespace(node=7, volume=1.0, muted=False)
    page.SoundGraphPages.sound_loud(host, item, muted=True)
    page.SoundGraphPages.sound_loud(host, item, 0.5)
    assert ran == [["wpctl", "set-mute", "7", "1"], ["wpctl", "set-volume", "7", "0.500"]]


def test_a_meter_draws_all_of_a_window_that_had_direct_access_and_else_only_itself(monkeypatch):
    """GTK draws such a window with OpenGL, where drawing a part may let the graph come and go."""
    Gtk = pytest.importorskip("gi.repository.Gtk")
    if not Gtk.init_check()[0]:
        pytest.skip("no display")
    from virtmenu import sound_canvas
    whole, parts = [], []
    top = SimpleNamespace(keeper=None, queue_draw=lambda: whole.append(1))
    c = sound_canvas.Canvas(SimpleNamespace())
    c.boxes, c.places = {"app:film": SimpleNamespace(node=7)}, {"app:film": (0, 0)}
    c.get_toplevel, c.queue_draw_area = lambda: top, lambda *a: parts.append(a)
    c.set_peaks({7: [0.5]})
    assert len(parts) == 1 and not whole
    pace = SimpleNamespace(stops=0, since=0.0, drew=0.0)
    top.keeper = SimpleNamespace(pace=pace)
    c.set_peaks({7: [0.9]})
    c.set_peaks({7: [0.9]})                     # nothing moved, so nothing is drawn
    assert len(parts) == 1 and whole == [1]
    monkeypatch.setattr(sound_canvas.time, "monotonic", lambda: 1000.0)
    pace.stops, pace.since, pace.drew = 1, 995.0, 999.5     # the program just stood still because the desktop was slow
    c.set_peaks({7: [0.1]})
    assert whole == [1] and c.levels == {7: [0.9]}, "later, so that the desktop gets the time"
    pace.drew = 997.0
    c.set_peaks({7: [0.1]})
    assert whole == [1, 1]
    pace.since, pace.drew = 900.0, 999.9
    c.set_peaks({7: [0.9]})
    assert whole == [1, 1, 1], "a minute later at full speed again"


def test_after_an_update_the_service_goes_on_in_place(tmp_path):
    """The window's signal turns the running service into the new program: the same number, and the filter of a cable goes on without a gap."""
    import os
    import signal
    import subprocess
    import sys
    import time
    from pathlib import Path
    # A keeper without PipeWire, whose one filter is "sleep". Started anew it finds that filter through the handover, and says so
    code = ("import subprocess, sys; sys.path.insert(0, sys.argv[1]); from virtmenu.sound_keeper import Keeper\n"
            "k = Keeper(); k.follow = k.share = k.watch_files = k.give_back = lambda: None; k.look = lambda: False\n"
            "take = k.take_over\n"
            "def first():\n"
            "    take()\n"
            "    if not k.loops: k.loops = {'x': subprocess.Popen(['sleep', '60'])}; k.before = {('a', 'b'): {(1, 2)}}\n"
            "    print(k.loops['x'].pid, k.loops['x'].poll(), type(k.loops['x']).__name__, k.before, flush=True)\n"
            "k.take_over = first; code = k.main(); k.end(k.loops['x']); sys.exit(code)")
    p = subprocess.Popen([sys.executable, "-c", code, str(Path(__file__).parent.parent)], stdout=subprocess.PIPE, text=True, env={**os.environ, "XDG_RUNTIME_DIR": str(tmp_path)})
    try:
        said = [p.stdout.readline().split(maxsplit=3)]
        for _ in range(2):                      # twice, because what was taken over has to be handed on as well
            time.sleep(0.2)
            p.send_signal(signal.SIGHUP)
            said.append(p.stdout.readline().split(maxsplit=3))
        assert {s[0] for s in said} == {said[0][0]}
        assert [s[1:3] for s in said] == [["None", "Popen"], ["None", "Adopted"], ["None", "Adopted"]]
        assert said[2][3].strip() == "{('a', 'b'): {(1, 2)}}"
        time.sleep(0.2)
        p.terminate()
        assert p.wait(5) == 0
        assert not (tmp_path / "virtmenu-sound.handover").exists()
    finally:
        p.kill()


@pytest.mark.parametrize("renews", [True, False])
def test_only_a_service_that_can_go_on_gets_the_signal(monkeypatch, renews):
    """An older one would end from it, without giving the sound back. So that one is restarted by systemd, once."""
    ran, sent = [], []
    monkeypatch.setattr(sound_keeper, "status", lambda: {"pid": 7, "version": "1.0", **({"renews": True} if renews else {})})
    monkeypatch.setattr(sound_keeper.os, "kill", lambda *a: sent.append(a))
    sound_keeper.start(run=lambda cmd, **_k: ran.append(cmd[2]) or SimpleNamespace(returncode=0, stderr=""))
    assert (ran, sent) == ((["start"], [(7, sound_keeper.signal.SIGHUP)]) if renews else (["start", "restart"], []))
