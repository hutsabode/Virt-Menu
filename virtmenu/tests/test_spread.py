"""Full screen on several monitors: which of the VM's screens goes where. See virtmenu/spread.py."""
import pytest

pytest.importorskip("gi")
spread = pytest.importorskip("virtmenu.spread")

TWO = {"DP-1": (0, (0, 0, 1920, 1080)), "HDMI-1": (1, (0, 1080, 1920, 1080))}


def test_only_what_is_there():
    """A monitor that is off and a screen that the VM lost are left out, but nothing else is."""
    assert spread.usable({"DP-1": 0, "HDMI-1": 3, "DP-9": 1}, TWO, [0, 1]) == {"DP-1": 0}


@pytest.mark.parametrize("bad", [None, [], "x", 3])
def test_a_broken_setting_counts_as_none(bad):
    assert spread.usable(bad, TWO, [0, 1]) == {}


def test_two_monitors_change_places():
    """The main window takes the screen of the other monitor, which gets the one that was here."""
    assert spread.swapped({"HDMI-1": 0, "DP-1": 1}, "HDMI-1", 0, 1) == {"HDMI-1": 1, "DP-1": 0}


def test_a_screen_that_shows_nowhere_changes_only_the_main_window():
    assert spread.swapped({"HDMI-1": 0, "DP-1": 1}, "HDMI-1", 0, 2) == {"HDMI-1": 2, "DP-1": 1}


def test_all_screens_in_one_picture_leave_the_other_monitor_alone():
    assert spread.swapped({"HDMI-1": 0, "DP-1": 1}, "HDMI-1", 0, None) == {"HDMI-1": 0, "DP-1": 1}


def test_freerdp_numbers_the_monitors_in_its_own_way():
    """What xfreerdp3 /list:monitor printed. The numbers come in the order of the areas that were asked for."""
    displays = pytest.importorskip("virtmenu.displays")
    said = "      * [0] 1920x1080\t+0+1080\n        [1] 1920x1080\t+0+0\n        [2] 1280x1024\t+1920+0\n"
    assert displays.monitor_numbers(said, [(0, 0, 1920, 1080), (0, 1080, 1920, 1080)]) == [1, 0]
    assert displays.monitor_numbers(said, [(0, 0, 1920, 1080), (5, 5, 1920, 1080)]) == []
    assert displays.monitor_numbers("", [(0, 0, 1920, 1080)]) == []


def told(own, over, monitors=("HDMI-1", "DP-1"), monkeypatch=None):
    """A Spread with only the settings that say where a VM's full screen goes."""
    from types import SimpleNamespace as NS

    from virtmenu.wall import Piece
    monkeypatch.setattr(spread, "monitors_of", lambda _d: {m: (i, (0, 0, 1920, 1080)) for i, m in enumerate(monitors)})
    s = spread.Spread.__new__(spread.Spread)
    s.placed_for = {}
    now = {} if own is None else {k: f"vm|q|v|{n}" for k, n in {**(own if isinstance(own, dict) else {}), **over}.items()}      # these monitors go by their name
    s.app = NS(cfg={"spread": {"v": own} if own == "here" else {}, "full_on": {}, "wall": {"now": now}}, wall_order=lambda _u: [0, 1], get_display=lambda: None, vm=lambda _u, v: {"state": "running" if v == "b" else "shut off"},
               wall_pieces=lambda: [Piece(k, k, (0, 0), (1, 1), "", owner, 0) for k, owner in (("far", "b"), ("off", "c"))]
               + [Piece(m, m, (0, 0), (1, 1), m, None, None) for m in monitors])
    return s.only_elsewhere("v")


@pytest.mark.parametrize("own, over, only", [
    ({}, {"far": 1}, True),                     # only the monitor at the other card, so this computer's stay as they are
    ({"HDMI-1": 0}, {"far": 1}, False),
    ({"gone": 0}, {"far": 1}, True),            # unplugged, and no reason to take another one instead
    ({}, {}, False),                            # everything was cleared, so the usual order counts and not "nowhere"
    ({}, {"off": 1}, False), ({}, {"unplugged": 1}, False), ("here", {"far": 1}, False)])
def test_this_computers_monitors_are_left_alone(own, over, only, monkeypatch):
    assert told(own, over, monkeypatch=monkeypatch) is only


def test_full_screen_leaves_the_main_monitor_free():
    """One monitor for a VM: beside the main one where that is possible, and what the person chose goes first."""
    from virtmenu.placement import STAYS, best_monitor
    areas = {"main": (0, 1080, 1920, 1080), "left": (-1280, 0, 1280, 1024), "up": (0, 0, 1920, 1080), "right": (1920, 0, 1920, 1080)}
    assert best_monitor(areas, "main", "main") == "up"                      # the largest, and then the leftmost
    assert best_monitor(areas, "main", "left") == "left"                    # virtual-virtman is beside the main one already
    assert best_monitor(areas, "main", "left", "main") == "main"
    assert best_monitor(areas, "main", "main", STAYS) == "main"
    assert best_monitor(areas, "main", "main", "unplugged") == "up"
    assert best_monitor({"main": areas["main"]}, "main", "main") == "main"  # there is no other
    assert best_monitor(areas, "main", "main", taken={"up"}) == "right"     # one where nothing is arranged comes first, although it is smaller
    assert best_monitor(areas, "main", "main", taken=set(areas)) == "up"   # but an arrangement keeps no VM away
    assert best_monitor(areas, None, None) in areas                         # a desktop that names no main one


def test_the_window_starts_on_the_main_monitor():
    """A window that was dragged to another monitor is looked for on the main one at the next start, at the same distance from the corner."""
    from virtmenu.look import on_main
    main, up = (0, 1080, 1920, 1080), (0, 0, 1920, 1080)
    assert on_main([100, 50, 800, 600], [main, up]) == [100, 1130, 800, 600]
    assert on_main([100, 1130, 800, 600], [main, up]) == [100, 1130, 800, 600]
    assert on_main([5000, 50, 800, 600], [main, up]) is None        # its monitor is gone: the usual place
    assert on_main(None, [main, up]) is None


def test_a_free_monitor_at_a_card():
    """With one monitor here, full screen goes to another VM's card first. What is used now or can't be reached is left out."""
    from virtmenu.wall import Piece
    p = lambda key, owner, number=0, size=(1920, 1080): Piece(key, key, (0, 0), size, "" if owner else key, owner, number)
    found = [p("main", ""), p("arranged", "b"), p("free", "c"), p("busy", "c", 1), p("off", "d", None), p("own", "a")]
    others, own = spread.free_monitors(found, "a", {"busy"}, {"arranged": "here"})
    assert [x.key for x in others] == ["free", "arranged"] and [x.key for x in own] == ["own"]
