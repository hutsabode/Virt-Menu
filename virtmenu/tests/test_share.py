"""One mouse and keyboard for this computer and its VMs."""
import json
import os
import re
import time
import xml.etree.ElementTree as ET

import pytest
from gi.repository import GLib
from test_gpu import DOM, UUID, Conn, Dom, Other, intel, k, nvidia, windowed  # noqa: F401

from virtmenu import gpu, share
from virtmenu.scancodes import SCANCODES

HELPER = os.path.join(os.path.dirname(__file__), "..", "helper")


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    return tmp_path


def test_nothing_is_chosen_at_first_and_a_damaged_file_does_no_harm(home):
    from virtmenu import share_options
    empty = {"off": False, "options": share_options.ALL, "own": {}, "freed": 0, "text": True, "asked": 0, "others": False, "port": 24800, "unasked": False, "vms": {}, "empty": {}, "out": []}
    assert share.load() == empty
    for text in ("", "[]", '{"vms": 3}', '{"vms": {"a": {"side": "up", "address": "10.213.77.2"}, "b": {"side": "left", "address": "1.2.3.4"}}}'):
        share.write(share.config_path(), text)
        assert share.load() == empty


def test_a_new_one_gets_a_free_spot_and_keeps_it(home):
    config = share.load()
    for n, u in enumerate("abcde"):
        share.place(config, u, u.upper(), f"10.213.77.{n + 2}")
    spots = [v["spot"] for v in config["vms"].values()]
    assert spots[:4] == [[1, 0], [-1, 0], [0, -1], [0, 1]] and len({tuple(s) for s in spots}) == 5 and share.out_of_reach(config["vms"]) == []
    share.place(config, "c", "New name", "10.213.77.9")
    share.save(config)
    assert share.load()["vms"]["c"] == {"name": "New name", "spot": [0, -1], "address": "10.213.77.9"}


def test_the_sides_of_1_10_become_spots(home):
    old = {"a": {"name": "A", "side": "left", "address": "10.213.77.2"}, "other:F:b": {"name": "B", "side": "top", "address": ""}}
    share.write(share.config_path(), json.dumps({"text": True, "vms": old}))
    assert {u: v["spot"] for u, v in share.load()["vms"].items()} == {"a": [-1, 0], "other:F:b": [0, -1]}


@pytest.mark.parametrize("spot", [[0, 0], [99, 0], [1], "ab", [1.5, 0], [True, 0], None])
def test_a_spot_that_is_none_is_ignored(home, spot):
    share.write(share.config_path(), json.dumps({"vms": {"a": {"name": "A", "spot": spot, "address": "10.213.77.2"}}}))
    assert share.load()["vms"] == {}


def test_what_the_pointer_meets_in_the_grid():
    spots = {(0, 0): "here", (1, 0): "a", (3, 0): "b", (1, -1): "c"}
    assert share.neighbour(spots, (0, 0), "right") == "a" and share.neighbour(spots, (1, 0), "right") == "b", "over a gap"
    assert share.neighbour(spots, (1, 0), "left") == "here" and share.neighbour(spots, (1, 0), "top") == "c"
    assert share.neighbour(spots, (3, 0), "right") is None and share.neighbour(spots, (1, -1), "left") is None
    vms = {"a": {"spot": [1, 0]}, "c": {"spot": [1, -1]}, "far": {"spot": [2, 1]}}
    assert share.out_of_reach(vms) == ["far"]


def test_the_program_runs_only_while_a_vm_is_chosen(home, monkeypatch):
    started = []
    monkeypatch.setattr(share.subprocess, "Popen", lambda args, **_kw: started.append(args))
    share.keep_running("1")
    assert not started and not os.path.exists(share.autostart_path())
    config = share.load()
    share.place(config, "a", "One", "10.213.77.2")
    share.save(config)
    share.keep_running("1")
    assert started == [[share.AGENT]] and os.path.exists(share.autostart_path())
    share.save(share.load() | {"vms": {}})
    share.keep_running("1")
    assert len(started) == 1 and not os.path.exists(share.autostart_path())


def test_the_switch_for_all_sharing(home, monkeypatch):
    """Off ends the program and keeps it from the next sign-in, but nothing of what was set up is lost. Settings from before there was a switch count as on."""
    started, killed = [], []
    monkeypatch.setattr(share.subprocess, "Popen", lambda args, **_kw: started.append(args))
    monkeypatch.setattr(share.os, "kill", lambda pid, _signal: killed.append(pid))
    config = share.load()
    assert config["off"] is False
    share.place(config, "a", "One", "10.213.77.2", [2, 1])
    config["others"] = True
    share.save(config)
    share.keep_running("1")
    assert len(started) == 1 and os.path.exists(share.autostart_path())
    monkeypatch.setattr(share, "running", lambda: {"pid": 7, "version": "1"})
    share.turn(False, "1")
    now = share.load()
    assert killed == [7] and not os.path.exists(share.autostart_path()) and not share.wanted(now)
    assert now["vms"] == config["vms"] and now["others"]
    monkeypatch.setattr(share, "running", dict)
    share.keep_running("1")                     # virtual-virtman starts, or a VM gets the helper
    assert len(started) == 1
    share.turn(True, "1")
    assert len(started) == 2 and os.path.exists(share.autostart_path()) and share.load() == config


def test_another_program_is_never_stopped(home):
    share.say({"pid": os.getpid(), "version": "0"})         # a number that the background program had once
    assert share.running() == {}


def test_only_the_outer_edges_lead_out():
    two = [(1920, 1080, 0, 0), (1920, 1080, 1920, 0)]
    assert share.edge(two, "right") == ([(3840, 0, 3840, 1079)], (0, 1080))
    assert share.edge(two, "left") == ([(0, 0, 0, 1079)], (0, 1080))
    assert share.edge(two, "bottom") == ([(0, 1080, 1919, 1080), (1920, 1080, 3839, 1080)], (0, 3840))
    stacked = [(1000, 1000, 0, 0), (1000, 1000, 0, 1000)]
    assert share.edge(stacked, "top") == ([(0, 0, 999, 0)], (0, 1000))


@pytest.mark.parametrize("side, out", [("left", (-5, 0)), ("right", (5, 0)), ("top", (0, -5)), ("bottom", (0, 5))])
def test_the_pointer_comes_out_where_it_went_in(side, out):
    p = share.Pointer(side, (1000, 500), 0.5)
    assert p.move(0, 0) == []
    assert p.move(*out) == [(side, pytest.approx(0.5, abs=0.01))]
    assert all(0 <= n <= 65535 for n in p.place())


def test_the_harder_push_counts_in_a_corner():
    assert [s for s, _along in share.Pointer("left", (1000, 500), 0).move(-3, -20)] == ["top", "left"]


def test_keys_carry_the_number_for_linux_and_for_windows():
    kind, code, b, size = share.HEAD.unpack(share.key_message(106, True, SCANCODES))      # the right arrow
    assert (kind, code, b & 1, b >> 8 & 0xff, b >> 16 & 1, size) == (share.KEY, 106, 1, 0x4d, 1, 0)
    assert share.HEAD.unpack(share.key_message(30, False, SCANCODES))[2] == 30 << 8


def test_both_ends_speak_the_same_language():
    text = "".join(open(os.path.join(HELPER, n), encoding="utf-8").read() for n in ("share.c", "share.h"))
    assert str(share.PORT) in text and share.HELLO.decode() in text
    assert 47800 <= share.PORT <= 48055         # what gpu.link_firewall opens


def macs(xml):
    return [m.get("address").lower() for m in ET.fromstring(xml).findall("devices/interface/mac") if gpu.LINK_CARD.match(m.get("address").lower())]


@pytest.fixture
def conn(k, monkeypatch):  # noqa: F811
    nets = []
    monkeypatch.setattr(gpu, "link_network", lambda _c, plans, shares=None: nets.append(sorted((gpu.load_shares() if shares is None else shares).values())))
    c = Conn()
    c.nets = nets
    return c


def test_a_vm_gets_the_card_once_and_loses_it_again(k, conn):  # noqa: F811
    before = len(ET.fromstring(DOM).findall("devices/interface"))
    assert gpu.share_link(UUID, conn) is False and gpu.share_link(UUID, conn) is False
    assert macs(conn.dom.xml) == ["52:54:00:76:6d:02"] and share.address_in(conn.dom.xml) == "10.213.77.2"
    assert gpu.load_shares() == {UUID: 2} and conn.nets[0] == [2]
    gpu.share_unlink(UUID, conn)
    assert macs(conn.dom.xml) == [] and gpu.load_shares() == {} and conn.nets[-1] == []
    assert len(ET.fromstring(conn.dom.xml).findall("devices/interface")) == before


def test_a_vm_that_is_on_gets_the_card_at_once_or_is_restarted(k, conn):  # noqa: F811
    class On(Dom):
        attached, full = (), False

        def XMLDesc(self, flags=0):
            return self.xml if flags & 2 else DOM

        def attachDeviceFlags(self, xml, flags):
            if self.full:
                raise RuntimeError("No more available PCI slots")
            self.attached = (xml, flags)
    conn.dom = On()
    conn.dom.on = True
    assert gpu.share_link(UUID, conn) is False and "76:6d:02" in conn.dom.attached[0] and conn.dom.attached[1] == 1
    conn.dom = On()
    conn.dom.on = conn.dom.full = True
    assert gpu.share_link(UUID, conn) is True and macs(conn.dom.xml)


def test_a_card_of_all_shot_is_used_and_stays(k, conn):  # noqa: F811
    conn.dom.xml = DOM.replace("</devices>", "<interface type='network'><mac address='52:54:00:76:6D:09'/><source network='virtmenu-picture'/><model type='virtio'/></interface></devices>")
    gpu.share_link(UUID, conn)
    assert macs(conn.dom.xml) == ["52:54:00:76:6d:09"] and gpu.load_shares() == {}
    with pytest.raises(gpu.GpuError):
        gpu.share_unlink(UUID, conn)


def test_the_picture_and_the_mouse_use_one_card(k, conn, monkeypatch):  # noqa: F811
    intel(k)
    nvidia(k)
    monkeypatch.setenv("PKEXEC_UID", str(os.getuid()))
    conn.more = [Other("<domain><devices><interface><mac address='52:54:00:76:6d:02'/></interface></devices></domain>")]
    gpu.share_link(UUID, conn)
    gpu.apply(windowed(k), conn)
    assert macs(conn.dom.xml) == ["52:54:00:76:6d:03"] and gpu.load_plans()[UUID]["window"]["link"] == 3
    gpu.undo(UUID, conn)
    assert macs(conn.dom.xml) == ["52:54:00:76:6d:03"], "the mouse still needs it"
    gpu.share_unlink(UUID, conn)
    assert macs(conn.dom.xml) == []


def test_the_picture_first_then_the_mouse(k, conn, monkeypatch):  # noqa: F811
    intel(k)
    nvidia(k)
    monkeypatch.setenv("PKEXEC_UID", str(os.getuid()))
    gpu.apply(windowed(k), conn)
    gpu.share_link(UUID, conn)
    gpu.share_unlink(UUID, conn)
    assert len(macs(conn.dom.xml)) == 1, "the picture still needs it"


def test_a_number_is_never_given_out_twice(k):  # noqa: F811
    gpu.write(gpu.SHARES, json.dumps({"x": 2}))
    assert gpu.link_number({}) == 3


def test_what_the_page_says():
    from virtmenu.share_pages import state_text
    ready = {"state": "ready", "vms": {"a": [1920, 1080]}, "inside": None}
    assert state_text(ready, "a", "One", True)[0] == "good"
    assert "locked" in state_text(ready | {"inside": "a", "locked": True}, "a", "One", True)[1]
    assert "Waiting" in state_text({"state": "waiting", "vms": {}}, "a", "One", True)[1]
    assert "permission" in state_text(ready | {"state": "asking"}, "a", "One", True)[1]
    assert "Ask again" in state_text(ready | {"state": "refused"}, "a", "One", True)[1]
    assert re.search("does not run", state_text({}, "a", "One", True)[1])


class Screen:
    """A VM as the agent sees it."""
    size, left, most = (1000, 500), float("-inf"), share.MOST_TEXT

    def __init__(self, uuid):
        self.uuid, self.did, self.on = uuid, [], True

    def alive(self):
        return self.on

    def __getattr__(self, name):
        return lambda *args, **_kw: self.did.append((name, *args))


@pytest.fixture
def agent(home, monkeypatch):
    from virtmenu import share_agent

    class Capture:
        keys, released, sides = None, None, None

        zones, desk, back, hit = [(1920, 1080, 0, 0)], (), None, None

        def release(self, side=None, along=0.0, at=None):
            self.released, self.back = (side, along), at

        dropped = 0

        def drop(self):
            self.dropped += 1
            return self.droppable
        droppable = False

        def use(self, sides, full=(), corners=None, desk=()):
            self.sides, self.full, self.corners, self.desk = set(sides), set(full), corners, desk
    monkeypatch.setattr(share_agent.Gdk.Display, "get_default", staticmethod(lambda: None))
    a = share_agent.Agent(lambda: None)
    a.capture, a.state = Capture(), "ready"
    for u, spot in {"a": [1, 0], "b": [2, 0], "c": [1, -1], "up": [0, -1]}.items():
        a.config["vms"][u] = {"name": u, "spot": spot, "address": "10.213.77.9"}
        a.guests[u] = Screen(u)
    a.changed()
    return a


def test_the_pointer_goes_to_the_monitors_on_the_desk_and_back(agent, monkeypatch):
    """VM a has a monitor at the left, where the grid has nobody, and VM b one behind it. In the grid, both are at the right."""
    from virtmenu import share_desk
    own, a, b = [(0, 0, 1920, 1080)], ("a", (-1920, 0, 1920, 1080), (0, 0), (1920, 1080)), ("b", (-3200, 0, 1280, 720), (1920, 0), (3200, 1080))
    share_desk.write(share_desk.described(True, own, [a, b]))
    agent.look_at_desk()
    agent.changed()
    assert agent.capture.desk == [("left", (0, 0, 0, 1079))] and agent.capture.sides == {"top"}      # "up" is not on the desk, and stays with the grid
    agent.on_entered_desk("left", 0, 400)
    assert agent.inside.uuid == "a" and agent.pointer.at == (-10, 400)
    agent.on_moved(-2000, 0)
    assert agent.inside.uuid == "b" and agent.pointer.at == (-2010, 400) and agent.capture.back is None
    agent.on_click(0x110, True)                 # what is dragged stays in its VM
    agent.on_moved(3000, 0)
    assert agent.inside.uuid == "b" and agent.pointer.at == (-1921, 400)
    agent.on_click(0x110, False)
    agent.on_moved(1000, 100)
    assert agent.inside.uuid == "a"
    agent.on_moved(1500, 0)
    assert agent.inside is None and agent.capture.back == (579, 500)
    # F11 while the arranged screens show: the mouse comes home, and the VM does not get the key
    agent.on_entered_desk("left", 0, 400)
    did = len(agent.guests["a"].did)
    monkeypatch.setattr(share, "arranged", lambda: True)
    monkeypatch.setattr(share, "filled", lambda: {(0, 0, 1920, 1080)})
    agent.on_key(87, True)
    assert agent.inside is None and agent.capture.back == (3, 400) and [d[0] for d in agent.guests["a"].did[did:]] == ["leave"]
    # a VM that goes off gives the mouse back where it went out, and is no way any more
    agent.on_entered_desk("left", 0, 700)
    agent.guests["a"].on = False
    agent.leave()
    assert agent.capture.back == (3, 700) and agent.capture.desk == []
    # and in full screen with one VM nothing is open, as before
    monkeypatch.setattr(share, "arranged", lambda: False)
    monkeypatch.setattr(share, "filled", lambda: {(0, 0, 1920, 1080)})
    agent.guests["a"].on = True
    agent.changed()
    assert not agent.capture.desk


def test_the_desk_and_the_grid_together(agent, monkeypatch):
    """VM a stands at the right, on the desk and in the grid. b is behind it, but only in the grid."""
    from virtmenu import share_desk, share_options
    share_desk.write(share_desk.described(True, [(0, 0, 1920, 1080)], [("a", (1920, 0, 1920, 1080), (0, 0), (1920, 1080))]))
    agent.look_at_desk()
    agent.changed()
    sides = agent.capture.sides
    agent.on_entered_desk("right", 1919, 400)
    assert agent.inside.uuid == "a" and agent.capture.sides == sides            # other edges here would mean that none is watched for a moment
    agent.on_moved(2500, 0)
    assert agent.inside.uuid == "b"
    agent.on_moved(-3000, 0)                    # back onto a's monitor, and not past it to this computer
    assert agent.inside.uuid == "a" and agent.pointer.at[0] == 3839 and agent.capture.back is None
    agent.on_moved(2500, 0)
    agent.leave()                               # b hangs: the mouse comes back where it went out
    assert agent.capture.back == (1916, 400)
    agent.on_entered_desk("right", 1919, 400)
    agent.on_moved(2500, 0)
    agent.do({"do": "screen", "to": "a", "keys": None})
    assert agent.inside.uuid == "a" and agent.pointer.at == (2880, 540)          # a hotkey: into the middle of the monitor
    monkeypatch.setattr(share, "arranged", lambda: True)
    monkeypatch.setattr(share, "filled", lambda: {(0, 0, 1920, 1080)})
    agent.on_key(87, True)
    assert agent.inside is None
    agent.config["own"]["a"] = {**share_options.SCREEN, "corners": ["tl"], "corner": 100}
    agent.on_entered_desk("right", 1919, 400)
    agent.on_moved(0, -380)
    agent.on_moved(-500, 0)                     # a corner that the person closed for this VM
    assert agent.inside.uuid == "a"
    agent.on_moved(0, 300)
    agent.on_moved(-500, 0)
    assert agent.inside is None


def test_the_pointer_goes_straight_from_one_vm_to_the_next(agent):
    assert agent.capture.sides == {"right", "top"}
    agent.on_entered("right", 0.5)
    assert agent.inside.uuid == "a"
    agent.on_moved(2000, 0)
    assert agent.inside.uuid == "b" and agent.guests["a"].did[-1][0] == "leave" and agent.capture.released is None
    agent.on_moved(-2000, 0)
    agent.on_moved(0, -900)
    assert agent.inside.uuid == "c"
    agent.on_moved(-2000, 0)
    assert agent.inside.uuid == "up"
    agent.on_moved(200, 900)                    # back to Ubuntu on another side than it went out
    assert agent.inside is None and agent.capture.released[0] == "top"


def test_without_the_question_and_with_it_when_the_desktop_has_no_other_way(agent, home, monkeypatch):
    from virtmenu import share_agent
    made = []

    class Way:
        keys = None

        def __init__(self, on):
            self.on, self.did = on, []
            made.append(self)

        def __getattr__(self, name):
            return lambda *_a: self.did.append(name)
    monkeypatch.setattr(share_agent, "Capture", type("Asks", (Way,), {}))
    monkeypatch.setattr(share_agent, "Direct", type("AsksNot", (Way,), {}))
    old = agent.capture = Way(None)             # Ubuntu's question is open, and the person ticks the box
    agent.state = "asking"
    share.save(agent.config | {"unasked": True})
    monkeypatch.setattr(agent.others, "look", lambda: None)
    vms = agent.config["vms"]
    monkeypatch.setattr(share, "load", lambda: agent.config | {"unasked": True, "vms": vms})
    agent.reload()
    assert "stop" in old.did and type(made[-1]).__name__ == "AsksNot" and agent.state == "starting"
    made[-1].on("broken", "no such interface")
    agent.changed()
    assert type(made[-1]).__name__ == "Asks" and agent.state == "asking"
    made[-1].on("refused")
    agent.changed()
    assert type(made[-1]).__name__ == "Asks" and agent.state == "refused"       # a no stays a no


def test_an_edge_on_no_monitor_never_reaches_the_desktop():
    """GNOME ended with every open program when it got one. It happened when an extra monitor made it put all others in a row while a VM's monitor stood beside the lower one."""
    above, below = (1920, 1080, 0, 0), (1920, 1080, 0, 1080)
    beside = (0, 1080, 0, 2159)                 # the left edge of the lower one
    assert share.on_a_screen(beside, [above, below])
    row = [above, (1920, 1080, 1920, 0), (1920, 1080, 3840, 0)]
    assert not share.on_a_screen(beside, row)
    assert not share.on_a_screen((0, 1000, 0, 1500), row), "nor one that goes beyond its end"
    for side in share.SIDES:
        for zones in ([above, below], row):
            assert all(share.on_a_screen(p, zones) for p in share.edge(zones, side)[0]), "the edges of the grid always lie on one"
    from virtmenu import share_input
    c = share_input.Direct.__new__(share_input.Direct)
    c.zones, c.sides, c.full, c.corners, c.corner, c.desk = [above, below], {"right"}, set(), None, 0, (("left", beside),)
    assert (("desk", "left"), beside) in c.pieces()
    c.zones = row
    assert [side for side, _p in c.pieces()] == ["right"]


def test_edges_go_with_the_number_of_the_monitors_they_were_made_for():
    """New monitors can arrive between two edges. Then GNOME must be able to refuse the old ones, and it only can by the number."""
    from virtmenu import share_input
    c, sent = share_input.Direct.__new__(share_input.Direct), []
    c.zones, c.zone_set, c.sides, c.full, c.corners, c.corner, c.desk = [(1920, 1080, 0, 0)], 7, {"left", "right"}, set(), None, 0, ()
    c.session, c.setting, c._ways_set = "/s", True, lambda *_: None
    c._command = lambda _method, then: then()

    def call(method, args, then, *_rest):
        sent.append((method, args.unpack()[0]))
        c.zones, c.zone_set = [(800, 600, 0, 0)], 8                       # what _zones() does when the monitors change
        then((len(sent),), None)
    c._call = call
    c._send_ways()
    assert sent == [("AddBarrier", 7)] * 2


def test_all_edges_stay_closed_in_full_screen(home, monkeypatch):
    left, right = (1920, 1080, 0, 0), (1920, 1080, 1920, 0)
    outer = share.edge([left, right], "right")[0]
    top = share.edge([left, right], "top")[0]
    assert share.still_open(outer, {right}) == [] and share.still_open(outer, {left}) == [], "also those of the other monitor"
    assert share.still_open(outer, set()) == outer and share.still_open(top, set()) == top
    assert share.still_open(outer, set(), 90) == [(3840, 90, 3840, 989)], "the corners stay closed"
    assert share.still_open(top, set(), 90)[1] == (2010, 0, 3749, 0)
    assert share.still_open([(0, 0, 0, 99)], set(), 90) == [(0, 16, 0, 83)], "most of a small edge stays open"
    from virtmenu import full_screen
    assert share.filled() == set()
    full_screen.say([list(left)])
    real, asked = open, []
    monkeypatch.setattr("builtins.open", lambda p, *a, **k: (asked.append(p), real(os.devnull, "rb"))[1] if str(p).startswith("/proc/") else real(p, *a, **k))
    assert share.filled() == set() and asked, "a killed virtual-virtman does not count"
    monkeypatch.undo()


def test_the_pointer_passes_over_a_vm_that_is_off(agent):
    agent.guests["a"].on = False
    agent.changed()
    agent.on_entered("right", 0.5)
    assert agent.inside.uuid == "b"
    agent.on_moved(-2000, 0)
    assert agent.inside is None and agent.capture.released[0] == "right"


def test_the_pointer_crosses_a_vm_that_joined_twice_only_once(agent):
    agent.config["vms"]["a"]["vm"] = "b"        # as if a were the Deskflow in the VM b, whose helper is here too
    agent.on_entered("right", 0.5)
    assert agent.inside.uuid == "b"
    agent.leave()
    agent.guests["b"].on = False                # without the helper, Deskflow has to do
    agent.on_entered("right", 0.5)
    assert agent.inside.uuid == "a"


def test_what_is_dragged_and_a_game_stay_in_the_vm(agent):
    agent.on_entered("right", 0.5)
    agent.on_click(0x110, True)
    agent.on_moved(5000, 0)
    assert agent.inside.uuid == "a"
    agent.on_click(0x110, False)
    agent.on_key(70, True)
    agent.on_moved(5000, 0)
    assert agent.inside.uuid == "a"


def test_a_vm_that_hangs_gives_the_mouse_back_where_it_went_out(agent):
    agent.on_entered("top", 0.25)
    agent.on_moved(700, 0)
    agent.guests["up"].on = False
    agent.tick()
    assert agent.inside is None and agent.capture.released == ("top", 0.25)


def test_text_copied_in_one_vm_reaches_the_next(agent):
    from virtmenu import share_agent
    agent.clipboard = type("C", (), {"set_text": lambda *_: None, "request_text": lambda _s, fn: agent.late.append(fn)})()
    agent.late = []
    agent.on_entered("right", 0.5)
    first = agent.guests["a"]
    agent.on_moved(2000, 0)
    agent.text_from(first, "new")
    agent.late[-1](None, "old")                 # Ubuntu's answer from before comes too late
    assert [d for d in agent.guests["b"].did if d[0] == "text"] == [("text", b"new")]
    assert share_agent.SILENT


def test_dragging_in_the_grid():
    gi = pytest.importorskip("gi")
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gdk, Gtk
    if not Gtk.init_check([])[0]:
        pytest.skip("needs a display")
    from virtmenu.share_grid import Grid
    moves = []
    grid = Grid({"a": {"name": "A", "spot": [1, 0]}, "b": {"name": "B", "spot": [-1, 0]}}, lambda u, spot: moves.append((u, spot)))

    def hand(fn, spot, button=1):
        e = type("E", (), {"x": (spot[0] + grid.room["left"] + 0.5) * grid.wide, "y": (spot[1] + grid.room["top"] + 0.5) * grid.high, "button": button, "type": Gdk.EventType.BUTTON_PRESS})
        fn(None, e)

    def drag(start, end):
        hand(grid._press, start)
        hand(grid._motion, end)
        hand(grid._release, end)
    drag((1, 0), (2, 1))
    assert moves == [("a", (2, 1))] and grid.vms["a"]["spot"] == [2, 1]
    drag((2, 1), (-1, 0))                       # taken: they change places
    assert grid.vms["a"]["spot"] == [-1, 0] and grid.vms["b"]["spot"] == [2, 1]
    drag((-1, 0), (0, 0))                       # this computer
    drag((-1, 0), (-9, 0))                      # outside
    drag((2, -1), (1, 1))                        # nothing there
    assert len(moves) == 2 and grid.vms["a"]["spot"] == [-1, 0]
    hand(grid._press, (-1, 0))
    grid._key(None, type("E", (), {"keyval": Gdk.KEY_Right}))
    assert grid.vms["a"]["spot"] == [1, 0], "over this computer"
    assert grid.room == {"left": 3, "right": 3, "top": 2, "bottom": 2}
    drag((1, 0), (3, 2))
    assert grid.room == {"left": 3, "right": 4, "top": 2, "bottom": 3}, "always a free row and column around it"
    hand(grid._press, (3, 2))
    hand(grid._motion, (-3, 0))
    held = [(p - c) / grid.wide for p, c in zip(grid.drag, grid._corner((3, 2)))]
    grid.grow("left")
    assert grid.room["left"] == 4 and grid.vms["a"]["spot"] == [3, 2]
    assert [(p - c) / grid.wide for p, c in zip(grid.drag, grid._corner((3, 2)))] == pytest.approx(held), "still in the hand"
    grid.frame.get_allocated_width = lambda: 900
    for _ in range(30):
        grid.grow("left")
    assert grid.wide == grid._smallest() and grid.wide * grid.columns() > 3000, "names stay readable"
    grid._stop()


def test_removing_from_the_grid():
    gi = pytest.importorskip("gi")
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gdk, Gtk
    if not Gtk.init_check([])[0]:
        pytest.skip("needs a display")
    from virtmenu.share_grid import Grid
    out = []
    grid = Grid({"a": {"name": "nas", "spot": [1, 0]}, "empty:1": {"name": share.NEW, "spot": [2, 0]}}, lambda *_: None, on_remove=out.append)
    says = grid.remover.get_child().get_text
    press = type("E", (), {"keyval": Gdk.KEY_Delete})
    assert not grid.remover.get_sensitive() and not grid._key(None, press) and out == [], "nothing is chosen"
    grid.choose("a")
    assert says() == "Remove nas" and grid.remover.get_sensitive()
    grid.remover.clicked()
    assert grid._key(None, press) and out == ["a", "a"]
    grid.choose("empty:1")
    assert says() == "Remove the empty square"
    grid.choose("gone")
    assert grid.chosen is None and not grid.remover.get_sensitive()


def test_the_page_removes_only_after_a_yes(home, monkeypatch):
    from virtmenu import share_others_pages
    config = share.load()
    share.place(config, "other:AB:nas", "nas", "", [1, 0])
    share.place(config, "vm", "win11", "10.213.77.3", [-1, 0])
    square = share.add_empty(config, (2, 0))
    share.save(config)
    monkeypatch.setattr(share, "keep_running", lambda *_: None)

    class Window(share_others_pages.ShareOthersPages):
        yes, asked, went = False, [], []

        def ask(self, title, text, _button):
            self.asked.append((title, text))
            return self.yes

        def go(self, page):
            self.went.append(page)
    w = Window()
    w.remove_screen("other:AB:nas")
    assert "other:AB:nas" in share.load()["vms"] and w.asked[0][0] == "Remove nas from the grid?"
    w.yes = True
    w.remove_screen("other:AB:nas")
    w.remove_screen("vm")
    assert share.load()["vms"] == {} and "The VM itself is not deleted" in w.asked[-1][1]
    w.remove_screen(square)
    assert share.load()["empty"] == {} and len(w.asked) == 3, "an empty square goes without a question"
    w.remove_screen("vm")
    assert len(w.asked) == 3 and w.went[-1] == "others", "gone already"


def test_far_apart():
    spots = {(0, 0): "here", (40, 0): "a", (40, -30): "b", (12, 0): "c"}
    assert share.neighbour(spots, (0, 0), "right") == "c" and share.neighbour(spots, (12, 0), "right") == "a"
    assert share.neighbour(spots, (40, 0), "top") == "b" and share.neighbour(spots, (40, -30), "bottom") == "a"
    assert share.neighbour(spots, (40, 0), "left") == "c" and share.neighbour(spots, (0, 0), "top") is None
    many = {}
    for i in range(60):
        many[str(i)] = {"spot": share.free_spot(many)}
    assert len({tuple(v["spot"]) for v in many.values()}) == 60 and share.out_of_reach(many) == []


def test_an_empty_square_waits_for_its_vm(home):
    config = share.load()
    share.place(config, "a", "One", "10.213.77.2", [1, 0])
    square = share.add_empty(config, (2, 1))
    taken = share.add_empty(config, (1, 0))     # not on top of another one
    assert config["empty"][square]["spot"] == [2, 1] and config["empty"][taken]["spot"] != [1, 0]
    share.save(config)
    config = share.load()
    assert set(config["empty"]) == {square, taken} and set(config["vms"]) == {"a"}, "it is no VM for the program in the background"
    config["empty"][square]["for"] = "b"
    share.place(config, "b", "Two", "10.213.77.3")
    assert config["vms"]["b"]["spot"] == [2, 1] and set(config["empty"]) == {taken}
    share.save(share.load() | {"vms": {}, "empty": {square: {"spot": [0, 0]}, "other": {"spot": [1, 1]}, "empty:x": 3}})
    assert share.load()["empty"] == {}, "a damaged file"


def test_which_square_an_allowed_computer_gets():
    pytest.importorskip("gi")
    from virtmenu.share_others_pages import square_for
    free, chosen = {"for": ""}, {"for": "b"}
    assert square_for({"e1": free, "e2": free}, "e2") == "e2" and square_for({"e1": free, "e2": free}) == ""
    assert square_for({"e1": free, "e2": chosen}) == "e1" and square_for({"e2": chosen}) == "" and square_for({"e1": free}, "gone") == ""


def test_a_number_behind_a_name_goes_when_it_is_not_needed():
    vms = {"other:AB:win11": {"name": "win11"}, "other:CD:win11": {"name": "win11"}, "other:EF:nas": {"name": "Office (2)"}}
    share.tell_apart(vms)
    assert [v["name"] for v in vms.values()] == ["win11", "win11 (2)", "Office (2)"]
    vms["other:AB:win11"]["name"] = "Gaming PC"
    share.tell_apart(vms)
    assert [v["name"] for v in vms.values()] == ["Gaming PC", "win11", "Office (2)"]


# ------------------------------------------------ Deskflow's settings

def chosen(agent, **options):
    from virtmenu import share_options
    agent.config["options"] = {**share_options.ALL, **options}


def wait(seconds):
    until, loop = time.monotonic() + seconds, GLib.MainContext.default()
    while time.monotonic() < until:
        if not loop.iteration(False):
            time.sleep(0.002)


def test_settings_from_a_damaged_file_fall_back_to_the_defaults(home):
    from virtmenu import share_options
    config = share.load()
    assert config["options"] == share_options.ALL and config["own"] == {}
    share.place(config, "a", "a", "10.213.77.9")
    config["own"] = {"a": {"keys": {"ctrl": "super", "alt": "alt", "shift": "nonsense"}, "corners": ["br", "x", "tl"], "corner": -4}, "gone": {"corner": 9}, "here": {"corner": 7}}
    config["options"] = {"delay": "5", "tap": 250, "hotkeys": [{"key": {"code": 30}, "do": "tap"}, {"key": {"code": 59, "mods": 6}, "do": "next"}, 5]}
    share.save(config)
    config = share.load()
    assert config["own"]["a"]["keys"] == {"ctrl": "super"} and config["own"]["a"]["corners"] == ["tl", "br"] and config["own"]["a"]["corner"] == 0
    assert set(config["own"]) == {"a", "here"} and config["options"]["delay"] == 0 and config["options"]["tap"] == 250
    assert [h["do"] for h in config["options"]["hotkeys"]] == ["next"]
    share.save(config)
    assert share.load() == config


def test_the_gate_wants_a_wait_or_a_second_tap():
    from virtmenu.share_options import Gate
    g = Gate()
    assert g.push("left", 0, 0, 0)
    assert not g.push("left", 1.0, 0.25, 0) and not g.push("left", 1.2, 0.25, 0) and g.push("left", 1.3, 0.25, 0)
    assert not g.push("left", 2.0, 0.25, 0)
    g.away()
    assert not g.push("left", 2.3, 0.25, 0), "it left the edge, so it begins again"
    g.forget()
    assert not g.push("left", 3.0, 0, 0.25) and not g.push("left", 3.1, 0, 0.25), "pushing on is no second tap"
    g.away()
    assert not g.push("right", 3.2, 0, 0.25), "another edge"
    g.away()
    assert g.push("right", 3.4, 0, 0.25)
    assert not g.push("right", 4.0, 0, 0.25)
    g.away()
    assert not g.push("right", 5.0, 0, 0.25), "too late"


def test_a_delay_keeps_the_pointer_at_the_edge(agent):
    agent.capture.along = lambda _side, pixels: pixels / 1000
    chosen(agent, delay=60)
    agent.on_entered("right", 0.5)
    assert agent.inside is None and agent.capture.released is None
    agent.on_moved(3, 100)
    wait(0.15)
    assert agent.inside.uuid == "a" and agent.way == ("right", 0.6), "it crossed where the hand had moved it"
    agent.on_moved(2000, 0)
    assert agent.inside.uuid == "a"
    wait(0.15)
    assert agent.inside.uuid == "b", "also between two others, without another movement"
    agent.leave()
    agent.on_entered("right", 0.5)
    agent.on_key(30, True)
    assert agent.capture.released == ("right", 0.5) and agent.waiting is None, "whoever types wants to stay"
    agent.on_entered("right", 0.5)
    agent.on_moved(-20, 0)
    wait(0.15)
    assert agent.inside is None and agent.waiting is None


def test_a_double_tap_at_the_edge(agent):
    agent.capture.along = lambda _side, pixels: pixels / 1000
    chosen(agent, tap=200)
    agent.on_entered("right", 0.5)
    assert agent.inside is None
    agent.on_moved(-10, 0)
    assert agent.capture.released == ("right", 0.5)
    agent.on_entered("right", 0.5)
    assert agent.inside.uuid == "a"
    agent.on_moved(2000, 0)
    agent.on_moved(5, 0)
    assert agent.inside.uuid == "a"
    agent.on_moved(-50, 0)
    agent.on_moved(100, 0)
    assert agent.inside.uuid == "b"
    agent.leave()
    agent.capture.released = None
    agent.on_entered("right", 0.5)
    wait(0.25)
    assert agent.capture.released and agent.waiting is None, "a pointer that rests at the edge gives the keyboard back"


def test_dead_corners(agent):
    from virtmenu import share_options
    agent.config["own"] = {"a": {**share_options.SCREEN, "corners": ["tr"], "corner": 50}}
    agent.on_entered("right", 0.02)
    agent.on_moved(5000, 0)
    assert agent.inside.uuid == "a"
    agent.on_moved(0, 100)
    agent.on_moved(5000, 0)
    assert agent.inside.uuid == "b"
    outer = [(0, 0, 0, 1079)]
    assert share.still_open(outer, set(), (0, 200)) == [(0, 0, 0, 879)] and share.still_open(outer, set(), (2000, 2000)) == [(0, 539, 0, 540)]


def test_locks(agent):
    agent.on_entered("right", 0.5)
    chosen(agent, relative=False)
    agent.on_key(70, True)
    agent.on_moved(9000, 0)
    assert agent.locked and agent.inside.uuid == "a" and agent.inside.did[-1][0] == "move"
    agent.on_key(70, True)
    chosen(agent, lock_off=True)
    agent.on_key(70, True)
    assert not agent.locked and agent.inside.did[-1][:3] == ("press", 70, True)
    agent.home = True
    agent.changed()
    assert agent.capture.sides == set()


def test_hotkeys(agent):
    def hot(code, do, to="", mods=6, up=False, keys=None):
        return {"key": {"code": code, "mods": mods, "what": 0, "name": "x"}, "up": up, "do": do, "to": to, "keys": keys}
    chosen(agent, hotkeys=[hot(59, "screen", "c"), hot(60, "screen", "here"), hot(61, "side", "right"), hot(62, "next"), hot(63, "toggle", up=True),
                           hot(64, "tap", keys={"code": 111, "mods": 6, "what": 0xefff, "name": "Delete"})])
    agent.on_entered("right", 0.5)
    agent.on_key(59, True, 0, 0)
    assert agent.inside.uuid == "a" and agent.inside.did[-1][:2] == ("press", 59), "without its modifiers it is an ordinary key"
    agent.on_key(59, True, 0, 6 | 0x1000)
    assert agent.inside.uuid == "c" and not agent.hot[59], "Caps Lock does not matter"
    agent.on_key(59, False, 0, 6)
    assert not any(d[0] == "press" for d in agent.inside.did)
    agent.on_key(62, True, 0, 6)
    assert agent.inside is None, "after the last of the upper row comes this computer"
    agent.on_entered("right", 0.5)
    agent.on_key(61, True, 0, 6)
    assert agent.inside.uuid == "b"
    agent.on_key(63, True, 0, 6)
    assert not agent.locked
    agent.on_key(63, False, 0, 6)
    assert agent.locked
    agent.inside.did.clear()
    agent.on_key(64, True, 0, 6)
    assert [d[1:3] for d in agent.inside.did if d[0] == "press"] == [(29, True), (56, True), (111, True), (111, False), (56, False), (29, False)]
    agent.on_key(29, True, 0xefe3, 0)
    agent.inside.did.clear()
    agent.on_key(64, True, 0, 6)
    keys = [d[1:3] for d in agent.inside.did if d[0] == "press"]
    assert keys[0] == (29, False) and keys[-1] == (29, True), "the finger on Ctrl is not part of the keys that the hotkey types"
    agent.on_key(60, True, 0, 6)
    assert agent.inside is None and agent.capture.released and not agent.fingers


def test_swapped_modifier_keys():
    from virtmenu.share_options import Swapped
    s = Swapped()
    keys = {"ctrl": "super", "alt": "none"}
    assert s.key(97, True, 0, keys) == 126 and s.key(97, False, 0, {}) == 126, "it comes up as what it went down"
    assert s.key(56, True, 0, keys) is None and s.key(56, False, 0, keys) is None
    assert s.key(100, True, 0xef7e, keys) == 100 and s.key(30, True, 0, keys) == 30 and s.key(30, False, 0, keys) == 30


def test_what_is_dragged_on_this_computer_does_not_leave_it(agent, monkeypatch):
    from types import SimpleNamespace as Some

    from virtmenu import share_agent
    Gdk = share_agent.Gdk
    now = {"place": (None, 1910, 500, Gdk.ModifierType.BUTTON1_MASK)}
    root = Some(get_device_position=lambda _m: now["place"])
    display = Some(get_default_seat=lambda: Some(get_pointer=lambda: None), get_default_screen=lambda: Some(get_root_window=lambda: root))
    monkeypatch.setattr(Gdk.Display, "get_default", staticmethod(lambda: display))
    agent.capture.hit = 1919, 500
    agent.on_entered("right", 0.5)
    assert agent.inside is None and agent.capture.released == ("right", 0.5)
    now["place"] = None, 300, 500, Gdk.ModifierType.BUTTON1_MASK           # the X server saw the mouse last elsewhere, so its button is old
    assert not agent.dragging()
    now["place"] = None, 1910, 500, Gdk.ModifierType.LOCK_MASK
    agent.on_entered("right", 0.5)
    assert agent.inside.uuid == "a"


def test_our_own_pointer_is_hidden_while_another_screen_has_the_mouse(agent):
    """It would stay in sight at the edge where the mouse went out. It is back in whichever way the mouse comes back."""
    shown = []
    agent.cover = type("Cover", (), {"show": lambda _s, at, _zones: shown.append(at), "hide": lambda _s: shown.append(None)})()
    agent.capture.hit = (1919, 500)
    agent.on_entered("right", 0.5)
    assert agent.inside and shown[-1] == (1919, 500)
    agent.on_taken_back()
    assert shown[-1] is None
    agent.on_entered("right", 0.5)
    agent.leave()
    assert shown[-1] is None


def test_where_the_window_that_hides_the_pointer_goes():
    """The desktop can count in other pixels than our windows do, when a monitor is enlarged. Its corner need not be at 0, 0 either."""
    from virtmenu.share_cover import middle
    zones = [(1920, 1080, 0, 0), (1920, 1080, 0, 1080)]
    assert middle((1919, 1500), zones, [(0, 0, 1920, 1080), (0, 1080, 1920, 1080)]) == (1919, 1500)
    assert middle((960, 540), zones, [(0, 0, 3840, 2160), (0, 2160, 3840, 2160)]) == (1920, 1080)
    assert middle((-100, 0), [(1000, 500, -1000, 0)], [(0, 0, 1000, 500)]) == (900, 0)


def test_a_vm_that_is_gone_gives_the_mouse_back_without_a_release(agent):
    """GNOME can end when an edge is taken away right after a release, see share_input.Capture._when_calm()."""
    agent.capture.droppable = True
    agent.enter(agent.guests["a"], "left", 0.5)
    agent.lost(agent.guests["a"])
    assert agent.inside is None and agent.capture.dropped == 1 and agent.capture.released is None and "a" not in agent.guests
    agent.capture.droppable = False             # when that isn't possible at this moment, it comes back the other way
    agent.enter(agent.guests["b"], "left", 0.5)
    agent.lost(agent.guests["b"])
    assert agent.inside is None and agent.capture.dropped == 2 and agent.capture.released


@pytest.fixture
def edges(monkeypatch):
    """GNOME's own way of watching the edges, with a pretended GNOME. did: what it was told. later: what waits for its time."""
    from virtmenu import share_input
    c = share_input.Direct.__new__(share_input.Direct)
    c.now, c.did, c.later = 100.0, [], []
    monkeypatch.setattr(share_input.time, "monotonic", lambda: c.now)
    monkeypatch.setattr(share_input.GLib, "timeout_add", lambda ms, f: c.later.append((c.now + ms / 1000, f)) or 1)
    c.session, c.activation, c.armed, c.setting, c.stopping, c.paused, c.sent = "s", 7, True, False, False, False, None
    c.zones, c.zone_set, c.sides, c.full, c.corners, c.corner, c.desk, c.ways, c.barriers = [(1920, 1080, 0, 0)], 1, {"right"}, set(), None, 0, (), {}, {}

    def command(method, then=lambda *_: None, options=None):
        c.did.append(method)
        then()
    c._command, c._call = command, lambda method, _args, then, *_: (c.did.append(method), then((len(c.did),), None))

    def wait(seconds):
        c.now += seconds
        due, c.later = [f for at, f in c.later if at <= c.now], [x for x in c.later if x[0] > c.now]
        for f in due:
            f()
    c.wait = wait
    c.sent = c._basis()
    return c


def test_the_edges_stay_for_a_moment_after_a_release(edges):
    edges.release("right", 0.5)
    edges.use(set())                            # nothing stands there any more
    assert edges.did == ["Release"], "GNOME would read news about an edge that is gone"
    edges.wait(0.1)
    assert edges.did == ["Release"]
    edges.wait(0.3)
    assert edges.did == ["Release", "Disable", "ClearBarriers"]


def test_a_pause_waits_for_that_moment_too(edges):
    done = []
    edges.release("right", 0.5)
    edges.pause(lambda: done.append(1))
    assert edges.did == ["Release"] and not done, "the monitors must not change yet"
    edges.wait(0.4)
    assert edges.did == ["Release", "Disable"] and done


def test_the_mouse_goes_out_again_while_the_edges_wait(edges):
    edges.release("right", 0.5)
    edges.use({"right", "left"})
    edges.now += 0.1
    edges.activation = 8                        # the hand was quick
    edges.wait(0.3)
    assert edges.did == ["Release"], "they don't change under the mouse"
    edges.release("right", 0.5)
    edges.wait(0.4)
    assert edges.did == ["Release", "Release", "Disable", "ClearBarriers", "AddBarrier", "AddBarrier", "Enable"]


def test_a_drop_is_one_order(edges):
    assert edges.drop() and edges.activation is None
    assert edges.did[0] == "Disable" and "Release" not in edges.did
    edges.release("right", 0.5)
    assert "Release" not in edges.did, "it is back already"
    edges.wait(1)
    edges.activation, edges.released = 9, edges.now
    assert not edges.drop() and edges.activation == 9, "right after a release, the other way is the safe one"
