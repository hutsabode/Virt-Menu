"""What the labels of Identify say, and that a monitor's name gets here from every helper, old or new."""
from types import SimpleNamespace as Thing

import pytest

from virtmenu.identify import card_name, of_other, of_picture, screen_lines
from virtmenu.picture_memory import ADAPTER, Memory

RADEON = "Advanced Micro Devices, Inc. [AMD/ATI] Navi 21 [Radeon RX 6800/6800 XT / 6900 XT]"
NVIDIA = "NVIDIA Corporation AD104 [GeForce RTX 4070]"


def test_card_names():
    assert card_name("AMD Radeon RX 6800 XT") == "AMD Radeon RX 6800 XT"                  # Windows says it well itself
    assert card_name("amdgpu", [NVIDIA, RADEON]) == "AMD Radeon RX 6800/6800 XT / 6900 XT"
    assert card_name("nvidia", [NVIDIA]) == "NVIDIA GeForce RTX 4070"
    assert card_name("amdgpu", []) == "AMD graphics card"
    assert card_name("amdgpu", [RADEON, RADEON.replace("6800/", "7800/")]) == "AMD graphics card"      # two could be meant, so none is named


def test_lines_of_a_real_and_a_simulated_screen():
    assert screen_lines(1, (3840, 2160), "amdgpu", "LG TV", main=True, cards=[RADEON]) == [
        "Screen 1, main", "LG TV", "AMD Radeon RX 6800/6800 XT / 6900 XT", "3840 x 2160"]
    assert screen_lines(2, (1280, 800), "virtio_gpu", "QEMU Monitor", simulated=True) == ["Screen 2", "Simulated screen, no real monitor", "1280 x 800"]


def test_a_missing_name_says_why():
    assert screen_lines(1, None, "x", "")[1] == "Monitor without a name"
    assert "Add Deskflow" in screen_lines(1, None, "x", None)[1]


def memory(adapter):
    """The part of the shared memory that tells the names, as a helper has written it."""
    m = Memory.__new__(Memory)
    m.map = bytes(ADAPTER) + adapter.ljust(128, b"\0")
    return m


def test_the_name_in_the_shared_memory():
    new = memory(b"amdgpu\0M=LG TV\0")
    assert (new.adapter(), new.monitor_name()) == ("amdgpu", "LG TV")
    assert memory(b"amdgpu\0M=\0").monitor_name() == ""
    assert memory(b"amdgpu\0").monitor_name() is None                                     # a helper before 2.6.1
    assert memory(b"a" * 128).monitor_name() is None


def pane(states, order, simulated, chief):
    heads = [Thing(index=i, memory=Thing(state=lambda s=s: s, adapter=lambda: "amdgpu", monitor_name=lambda i=i: f"M{i}")) for i, s in enumerate(states)]
    return Thing(heads=heads, order=lambda: order, simulated=simulated, chief=chief)


def test_numbers_follow_the_screen_list():
    """The card's screen is Screen 1 also when the VM counts the simulated one first."""
    known = of_picture(pane([(1, 1280, 800), (1, 1920, 1080), None], [1, 0], {0}, 1))
    assert [known[1][0], known[0][0]] == ["Screen 1", "Screen 2, main"] and known[1][1] == "M1" and len(known) == 2


def test_other_displays():
    known = {0: ["Screen 2", "Simulated screen, no real monitor", "1280 x 800"], 1: ["Screen 1, main", "LG TV", "AMD", "3840 x 2160"]}
    assert of_other("spice", (1280, 800), False, known, True, True) == known[0]
    assert of_other("vnc", (3840, 2160), True, known, True, True) == known[1]
    assert of_other("rdp", (1600, 900), False, known, True, True)[0] == "Remote Desktop"
    assert of_other("spice", (1280, 800), False, {}, False, False) == ["Screen 1, main", "Simulated screen, no real monitor", "1280 x 800"]


def test_the_boot_screen_says_that_there_are_more():
    assert "helper" in of_other("gpu", None, False, {}, True, False)[-1]
    assert not any("helper" in line for line in of_other("gpu", None, False, {}, False, False))


def test_the_note_of_full_screen_always_names_a_way_out():
    from virtmenu.screens import way_out
    for locked in (False, True):
        for old in (False, True):
            lines = way_out(locked, old)
            assert any(line.startswith("F11") for line in lines) and any("Add Deskflow" in line for line in lines) == old
    assert not any("top edge" in line for line in way_out(True, False))      # a locked mouse cannot get there


def test_next_vm_goes_round_in_list_order():
    from virtmenu.screens import after
    stops = [("a", "A", True), ("b", "B", False), ("c", "C", True), ("d", "D", True), ("e", "E", False)]
    order = lambda now, of=stops, marked=None: [page for page, _name in after(of, now, marked)]          # noqa: E731
    assert order("c") == ["d", "a"]                             # to the end, then from the beginning, without itself
    assert order("a") == ["c", "d"] and order("b") == ["c", "d", "a"]
    assert order("My desktop") == ["a", "c", "d"]               # a remote desktop is not one of them
    assert order("a", stops[:2]) == []
    assert order("a", marked="d") == ["d", "c"]                 # the person has highlighted another one, so the way begins there
    assert order("a", marked="b") == ["c", "d"] and order("a", marked="a") == ["c", "d"]      # that one is off, or shows already
    assert order("", marked="c") == ["c", "d", "a"]             # nothing shows yet


def test_the_helpers_log_is_repeated_only_once():
    """The helper sends its whole log again after a new connection. Only what is new may reach the log of virtual-virtman."""
    from virtmenu.picture import fresh_lines
    log = ["1.0 a", "2.0 b", "3.0 c"]
    assert fresh_lines(log, "") == log
    assert fresh_lines(log, "2.0 b") == ["3.0 c"]
    assert fresh_lines(log + log, "3.0 c") == []            # sent again
    assert fresh_lines(log + log + ["4.0 d"], "3.0 c") == ["4.0 d"]
    assert len(fresh_lines([str(i) for i in range(100)], "gone")) == 40


def test_the_middle_of_the_full_screen_bar_does_not_move():
    """Its buttons stand at the same place for every VM: the sides are equal, whatever the VM's name and its screens need."""
    from virtmenu.screens import side_width
    for whole in (1280, 1600, 1920, 3840):
        side = side_width(whole, 750)
        assert 0 <= whole - 750 - 2 * side <= 1
    assert side_width(640, 750) == 0


def test_where_the_bar_has_buttons():
    from virtmenu.screens import near
    spans = [(500, 1400), (1600, 1850)]
    assert near(500, spans) and near(1700, spans) and not near(1500, spans) and not near(60, spans) and not near(5, [])


def play(drop, start, *steps):
    """[(place, seconds)] with a look every 40 ms. Returns whether the bar is out after each step, and how often it changed."""
    now, changes, out = start, 0, []
    for place, seconds, crossing in steps:
        end = now + seconds
        while now < end:
            before = drop.out
            changes += drop.look(now, place, crossing) != before
            now += 0.04
        out.append(drop.out)
    return out, changes


def test_the_bar_does_not_flicker_when_the_mouse_crosses_to_another_monitor():
    from virtmenu.screens import Drop
    drop = Drop(0, 0)
    assert play(drop, 1, ("away", 1, True)) == ([False], 1)
    passes = [("edge", 0.1, True), ("away", 0.1, True)] * 6
    assert play(drop, 10, *passes) == ([False] * 12, 0)                          # only on its way
    assert play(drop, 20, ("edge", 0.1, False))[0] == [True]                    # nothing behind the edge: at once
    assert play(drop, 30, ("bar", 1, True), ("away", 0.2, True), ("bar", 9, True), ("away", 0.6, True)) == ([True, True, True, False], 1)


def test_the_bar_gives_way_to_what_is_under_it():
    from virtmenu.screens import Drop
    drop = Drop(0, 6)                           # also in the first seconds, when it shows by itself
    assert play(drop, 0, ("beside", 0.5, False), ("bar", 0.1, False), ("beside", 0.5, False), ("beside", 0.6, False))[0] == [True, True, True, False]


def test_f11_always_leads_out_and_not_back_in_by_mistake():
    from virtmenu.app import f11_counts
    assert f11_counts(10, -10, -10, -10, False) and f11_counts(10, -10, -10, 9.9, True)
    assert not f11_counts(10.5, 10, 10, -10, True)                              # the first repeat of a key that stays down
    assert not f11_counts(13, 10, 12.97, -10, True)                             # and a later one
    assert f11_counts(11.0, 10, 10.7, -10, True)                                # pressed every 0.3 seconds, and letting go was not told
    assert not f11_counts(10.5, -10, -10, 10, False)                            # pressed twice to get out
    assert f11_counts(11.5, -10, -10, 10, False)


def test_the_bar_comes_when_the_mouse_is_thrown_up_to_the_monitor_above():
    from types import SimpleNamespace

    from virtmenu.screens import Drop, FullScreenTab as Tab
    drop = Drop(0, 0)
    play(drop, 1, ("away", 1, True))
    drop.call(2)
    assert play(drop, 2, ("away", 2.4, True), ("away", 0.3, True)) == ([True, False], 1)     # it waits for the mouse, and goes when that stays away
    t = SimpleNamespace(reach=400, LEFT=Tab.LEFT, gone=False, rise=0)

    def went(before, now, here):
        return Tab.went_up(t, before, now, here)
    assert went((0, 90), (5, -200), True) and not went((5, -200), (5, -300), True)          # over an X program there, and only once
    assert not went((5, -300), (0, 90), True) and went((0, 40), (0, 40), False)             # over the desktop, where the X server hears nothing
    assert not went((0, 40), (0, 40), False)
    t.gone = False
    assert not went((-800, 40), (-800, -20), True)                                          # up at the corner
    t.gone = False
    assert not went((0, 900), (0, 500), True) and went((0, 500), (0, 500), False)           # very fast
    t.gone, t.rise = False, 0
    assert not went((0, 500), (0, 500), False)                                              # another program's window came in front


def test_clicks_go_through_a_label():
    """GTK once put the whole label back as the area for clicks when it showed it. So this looks at what the X server has in the end."""
    gi = pytest.importorskip("gi")
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk
    if not Gtk.init_check([])[0]:
        pytest.skip("needs a display")
    from Xlib import display
    from Xlib.ext import shape  # noqa: F401  adds the questions about shapes to Xlib's windows
    from virtmenu import identify
    w = Gtk.Window()
    lab = identify.Label(w, "vm", ["a line"], lambda: (0, 0, 800, 600))
    for _ in range(200):
        while Gtk.events_pending():
            Gtk.main_iteration()
    x = display.Display()
    assert not x.create_resource_object("window", lab.get_window().get_xid()).shape_get_rectangles(2).rectangles      # 2: the area for input
    lab.destroy()
    w.destroy()


def test_a_label_can_stand_in_the_upper_left_corner():
    """The note of Next VM stands there, below what the bar of full screen takes. The labels of Identify stay in the middle of their screens."""
    gi = pytest.importorskip("gi")
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk
    if not Gtk.init_check([])[0]:
        pytest.skip("needs a display")
    from virtmenu import identify
    w = Gtk.Window()
    for corner in (None, 50):
        lab = identify.Label(w, "vm", ["1 of 4"], lambda: (100, 200, 800, 600), corner)
        went = []
        lab.move = lambda *at, went=went: went.append(at)
        assert lab.follow()
        assert went == [(round(100 + (800 - lab.size[0]) / 2), round(200 + (600 - lab.size[1]) / 2)) if corner is None else (240, 262)]
        lab.destroy()
    for wide, high, corner, at in ((800, 600, 90, 102), (100, 600, 0, 62)):    # a taller bar of ours, and a screen with little room
        lab = identify.Label(w, "vm", ["1 of 4"], lambda wide=wide, high=high: (0, 0, wide, high), corner)
        went = []
        lab.move = lambda *to, went=went: went.append(to)
        # How wide the text is depends on the fonts of the computer that runs this. So the place on the narrow screen is worked out from its real width.
        aside = max(lab.AWAY, min(lab.ASIDE, wide - lab.size[0] - lab.AWAY))
        assert lab.follow() and went == [(aside, at)]
        lab.destroy()
    w.destroy()
