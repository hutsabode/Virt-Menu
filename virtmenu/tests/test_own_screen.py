"""A VM's own screen on another monitor of the same VM, see lend.OwnScreen."""
import pytest

from virtmenu import lend

# Three in a row and one above the middle, as the VM's desktop has them. The numbers of the monitors go from left to right
ROOM = [lend.monitor_of(x, y, 1920, 1080, x == -1920, b"") for x, y in ((-1920, 0), (0, -1080), (0, 0), (1920, 0))]


@pytest.mark.parametrize("place,shows", [((0, 1080, 5760, 2160), 0), ((1920, 0, 5760, 2160), 1), ((1920, 1080, 5760, 2160), 2), ((3839, 1081, 5760, 2160), 3), ((1920, 540, 2880, 1080), 3)])
def test_a_screen_is_the_monitor_that_stands_in_the_same_place(place, shows):
    """The last one is of a VM whose picture has half the size. All other monitors can show the screen."""
    assert [lend.same_place(place, ROOM, n) for n in range(4)] == [n == shows for n in range(4)]


@pytest.mark.parametrize("place,monitors", [(None, ROOM), ((0, 0, 5760, 2160), []), ((0, 0, 3840, 1080), ROOM)])
def test_it_is_unknown_when_the_two_do_not_fit(place, monitors):
    assert lend.same_place(place, monitors, 0) is None


class Memory:
    """What OwnScreen needs of a screen of the helper."""
    adapter = staticmethod(lambda: "")          # it hasn't said its name
    base, at = 0, (1920, 0, 5760, 2160)
    state = lambda self: (1, 1920, 1080, 1, 7, 0)
    frame = lambda self, *_: 0
    place = lambda self: self.at
    monitors = lambda self: (2, 1)


@pytest.fixture
def own(monkeypatch):
    m = Memory()

    class Source:
        def __init__(self, *_): pass
        follow = lambda self, now: None
        screens, main = lambda self: {1: m}, m
    monkeypatch.setattr(lend, "Source", Source)
    return lambda n: (lend.OwnScreen("", 0, None, 1, lambda: ROOM, n), m)


def test_another_monitor_gets_the_picture_and_the_same_one_never(own):
    assert own(0)[0].state(0)[:3] == (7, 1920, 1080)
    with pytest.raises(lend.AlreadyThere):
        own(1)[0].state(0)


def test_nothing_is_shown_while_the_place_is_unknown(own):
    s, m = own(0)
    m.at = None
    assert s.state(10) is None and s.state(12) is None
    m.at = Memory.at
    assert s.state(13)                          # it was only being arranged
    m.at = None
    assert s.state(20) is None
    with pytest.raises(OSError):
        s.state(20 + lend.PATIENCE + 1)


def test_a_second_picture_stays_on_the_monitor(monkeypatch):
    """The loan before it said GIVE as its last word. When that came after the new one's TAKE, the VM took the window away again and showed its own desktop."""
    import struct
    import threading
    said, slow = [], threading.Event()

    class Wire:
        def sendall(self, data):
            if len(data) == 16:
                kind = struct.unpack("<4I", data)[0] & 255
                if kind == lend.GIVE and lend.TAKE in said:
                    slow.wait(0.3)              # the old one is late, as when it was just sending a large picture
                said.append(kind)

    class Still:
        """A picture that never changes."""
        def state(self, _now): return 1, 4, 4, id_of
        def screens(self): return 0, None
        def pointer(self): return (1, 0, 0, 0, 0, 0, 0, 0), lambda: b""
        def times(self): return {}
        def close(self): pass
    import ctypes
    room = (ctypes.c_char * 64)()
    id_of = ctypes.addressof(room)
    g = lend.Guest(Wire(), "test", lambda: None)
    over = []
    first = g.lend(0, Still, over.append)
    until(lambda: lend.NOW in said)
    second = g.lend(0, Still, over.append)
    until(lambda: said.count(lend.NOW) == 2)
    assert first.over.is_set() and second.on and g.loans[0] is second
    assert [k for k in said if k in (lend.TAKE, lend.GIVE)] == [lend.TAKE, lend.TAKE]        # and the VM's desktop doesn't flash up in between
    second.stop()
    assert second.over.wait(3) and said[-1] == lend.GIVE and not g.loans


def until(what):
    import time
    end = time.monotonic() + 5
    while not what():
        assert time.monotonic() < end
        time.sleep(0.005)


def test_a_change_on_one_monitor_leaves_the_others_alone():
    import types

    from virtmenu import wall_windows

    class Loan:
        on = True

        def stop(self):
            self.on = False
    w = wall_windows.Wall(types.SimpleNamespace(lent_over={}, closed=True))
    w.lend = lambda owner, number, source, again=False: (Loan(), "")
    w.show([], [("win", 0, "a"), ("win", 3, "b")])
    first, other = w.loans
    w.show([], [("win", 0, "c"), ("win", 3, "b")])
    assert w.loans[1] is other and other.on and not first.on and w.loans[0].on
    w.show([], [("win", 0, "c")])
    assert not other.on and len(w.loans) == 1
    w.end(quiet=True)
    assert not w.on and not w.lent


def test_full_screen_leaves_the_mouse_to_the_layout_where_that_works():
    """Windows' desktop can have the VM's monitors elsewhere than the person's desk. The display went by the first, and claimed them, so the mouse got to none of them."""
    import types

    from virtmenu import beyond, spread, wall
    s = spread.Spread.__new__(spread.Spread)
    why = [""]
    s.app = types.SimpleNamespace(cfg={"spread": {}, "full_on": {}, "wall": {"now": {"DP-1": "vm|x|u|0"}}, "at_edge": {}}, wall_order=lambda _u: [0, 1], mouse_said=lambda _u: why[0],
                                  wall_pieces=lambda: [wall.Piece("k", "HP", (-1920, 0), (1920, 1080), "", "u", 0, ""), wall.Piece("DP-1", "LG", (0, 0), (1920, 1080), "DP-1", None, None)])
    s.placed_for = {}
    view = types.SimpleNamespace(node="gpuview|x|u")

    def look():
        s.desk_ways = {}
        return s.at_edge("u"), s.reaches(view)
    assert look() == (beyond.STAY, [])
    why[0] = "no connection"                    # then the display is the only way
    assert look() == (beyond.CARD, [(-1920, 0, 1920, 1080)])
    why[0], s.app.cfg["at_edge"] = "", {"u": beyond.SHOW}
    assert look() == (beyond.SHOW, [(-1920, 0, 1920, 1080)])


def test_a_picture_comes_back_after_the_vm_changed_its_monitors():
    """The loans end then, because a number can mean another monitor. Nobody lent it again, so the person who had put Ubuntu there saw only Windows."""
    import types

    from virtmenu import lend, wall, wall_windows

    class Loan:
        on, why, pictures = True, "", 1

        def stop(self, why=""):
            self.on, self.why = False, why
    ubuntu, number = wall.vm_source("q", "ubu"), [0]
    held = []
    app = types.SimpleNamespace(spread=types.SimpleNamespace(holds=lambda *key: key in held), lent_over={}, cfg={"wall": {"now": {"left": ubuntu}}}, wall_pieces=lambda: [wall.Piece("left", "HP", (-1920, 0), (1920, 1080), "", "win", number[0], "")])
    w = wall_windows.Wall(app)
    asked = []
    w.lend = lambda owner, n, source, again=False: (asked.append(n) or Loan(), "")

    def look():
        w.next = 0
        w.renew()
    w.show([], [("win", 0, ubuntu)])
    number[0] = 1                               # another one stands left of it on Windows' desktop now
    w.loans[0].stop("The VM has other monitors now.")
    look()
    assert asked == [0, 1] and w.on and list(w.lent) == [("win", 1)]
    look()
    assert asked == [0, 1]
    held.append(("win", 1))                     # the full screen of a single VM takes the monitor over, and that is no reason to give up on it or to take it back at once
    count = len(asked)
    w.loans[0].stop()
    look()
    look()
    assert len(asked) == count and w.hopes
    held.clear()
    look()
    assert len(asked) == count + 1 and w.loans[0].on
    asked[2:] = []
    w.loans[0].stop()                           # Scroll Lock on the monitor: that was meant
    look()
    look()
    assert asked == [0, 1] and not w.on
    w.show([], [("win", 1, ubuntu)])
    w.loans[0].stop(lend.ALREADY)
    look()
    assert asked == [0, 1, 1]
    w.end(quiet=True)



def test_a_monitor_gives_away_what_it_shows_and_can_be_cleared():
    """In the step about the screens, a drag from one monitor to another moves the picture, and never the monitor. Delete and a right click are about the monitor that is meant."""
    from types import SimpleNamespace as N
    gi = pytest.importorskip("gi")
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gdk
    from virtmenu import wall, wall_board
    said = []
    D = wall_board.Desk
    # A stand-in with the real functions, because a widget needs a display and the tests have none
    desk = N(drag=None, over=None, chosen=None, grab_focus=lambda: None, queue_draw=lambda: None, hand=lambda name: None, landing=lambda: (0, 0), own_others=lambda p: [],
             pick=lambda k: said.append(("pick", k)), on_place=lambda *a: said.append(("placed", *a)), on_own=lambda *a: said.append(("own", *a)),
             on_clear=lambda k: said.append(("clear", k)), on_menu=lambda k, e: said.append(("menu", k)))
    for name in ("at", "near", "_press", "_motion", "_release", "_key"):
        setattr(desk, name, getattr(D, name).__get__(desk))
    desk.on_carry = lambda *a: said.append(("carry", *a))
    desk.found = [wall.Piece("a", "A", (0, 0), (1920, 1080), "DP-1", "", None, ""), wall.Piece("b", "B", (1920, 0), (1920, 1080), "", "vm", 0, "")]
    desk.places = {"a": (0, 0, 100, 60), "b": (100, 0, 100, 60)}
    desk.get_allocation = lambda: N(width=200, height=100)
    e = lambda x, y, button=1: N(x=x, y=y, button=button, type=Gdk.EventType.BUTTON_PRESS, state=Gdk.ModifierType(0))

    def drag(x, y):
        desk._press(None, e(50, 30))
        desk._motion(None, e(x, y))
        desk._release(None, e(x, y))
        return said.pop()
    desk.carries = frozenset("a")
    assert drag(150, 30) == ("carry", "a", "b", False)
    assert drag(50, 300) == ("carry", "a", None, True)
    desk.carries = None
    assert drag(150, 30)[0] == "own"            # in the first step it is the monitor itself
    desk._press(None, e(150, 30, 3))
    assert said.pop() == ("menu", "b") and desk.chosen == "b"
    for key, what in ((Gdk.KEY_Delete, "clear"), (Gdk.KEY_Menu, "menu")):
        desk._key(None, N(keyval=key, state=Gdk.ModifierType(0)))
        assert said.pop() == (what, "b")


def test_the_covered_main_window_rests_and_comes_back():
    """Its drawing held up the pictures on all monitors. It must draw again as soon as a part of it can be seen, or it would stay a dead picture."""
    import types

    from virtmenu import wall_windows

    calls = []
    surface = types.SimpleNamespace(freeze_updates=lambda: calls.append("rest"), thaw_updates=lambda: calls.append("draw"), is_destroyed=lambda: False)
    app = types.SimpleNamespace(get_window=lambda: surface, is_active=lambda: False, queue_draw=lambda: None)
    w, hidden = wall_windows.Wall(app), [True]
    w.covered = lambda: hidden[0]
    w.rest_main()
    assert calls == []                          # nothing is shown
    w.windows = {"DP-1": object()}
    w.rest_main()
    w.rest_main()
    assert calls == ["rest"]
    hidden[0] = False
    w.rest_main()
    assert calls == ["rest", "draw"]
    hidden[0], app.is_active = True, lambda: True      # the person brought it to the front
    w.rest_main()
    assert calls == ["rest", "draw"]


def test_short_stops_get_into_the_log(monkeypatch):
    """A second at a time was too short for the line about a window that doesn't answer, so the log of a slow showing had nothing about it."""
    import time

    from virtmenu import debug
    beats, lines = [], []
    monkeypatch.setattr(debug, "SHORT", 0.3)
    monkeypatch.setattr(debug.log, "warning", lambda text, *a: lines.append(text % a))
    monkeypatch.setattr(debug.time, "monotonic", lambda real=time.monotonic: real() + 100)
    debug.watch(beats.append)
    beats[0]()
    assert not lines
    time.sleep(0.8)
    beats[0]()
    assert len(lines) == 1 and "1 times" in lines[0] and "time.sleep" in lines[0] and "by place: 1 x unknown." in lines[0]


def test_a_short_stop_while_a_drawing_is_handed_over_is_named(monkeypatch):
    """Five of eight stops had no step of ours in them, and nobody could say what they waited for."""
    import time

    from virtmenu import debug
    beats, lines = [], []
    monkeypatch.setattr(debug, "SHORT", 0.3)
    monkeypatch.setattr(debug.log, "warning", lambda text, *a: lines.append(text % a))
    monkeypatch.setattr(debug.time, "monotonic", lambda real=time.monotonic: real() + 100)
    monkeypatch.setattr(debug, "drawing", 1.0)
    debug.watch(beats.append)
    time.sleep(0.8)
    beats[0]()
    assert "by place: 1 x handing a drawing over to the desktop." in lines[0]
