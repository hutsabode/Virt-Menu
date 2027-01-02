"""An extra monitor of the desktop takes its pictures anew after the monitors changed. Without that GNOME hands over only two pictures a second from then on (seen with GNOME 50 and PipeWire 1.6)."""
import os
import types

import pytest

pytest.importorskip("gi")
from virtmenu import desk_more  # noqa: E402


class Line:
    """What GStreamer makes of a line of text."""
    made = []

    def __init__(self, text):
        self.text, self.states = text, []
        Line.made.append(self)

    def set_state(self, state):
        self.states.append(state)

    def get_by_name(self, _name):
        return types.SimpleNamespace(connect=lambda *_: None)

    def get_bus(self):
        return types.SimpleNamespace(pop_filtered=lambda _kinds: None)


@pytest.fixture
def extra(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(desk_more.time, "monotonic", lambda: now[0])
    Line.made = []
    e = object.__new__(desk_more.Extra)
    e.Gst = types.SimpleNamespace(parse_launch=Line, State=types.SimpleNamespace(NULL="off", PLAYING="on"), MessageType=types.SimpleNamespace(ERROR=1))
    e.context, e.line, e.size, e.why, e.closed = types.SimpleNamespace(iteration=lambda _wait: False), None, (1920, 1080), "", False
    return e, now


def test_begins_anew_once_the_monitors_stand_still(extra):
    e, now = extra
    e._added((47,))
    e.look()
    assert len(Line.made) == 1 and "path=47 " in Line.made[0].text
    for _ in range(3):                          # a new monitor, its place, and the places of the others
        e._changed(None)
        now[0] += desk_more.SETTLED / 2
        e.look()
    assert len(Line.made) == 1
    now[0] += desk_more.SETTLED
    e.look()
    e.look()
    old, new = Line.made
    assert old.states == ["on", "off"] and new.states == ["on"] and "path=47 " in new.text and e.line is new


def test_a_change_before_the_first_picture_or_after_the_end_does_nothing(extra):
    e, now = extra
    e._changed(None)
    now[0] += 1
    e.look()
    assert not Line.made
    e._added((47,))
    e.closed = True
    e.look()
    assert len(Line.made) == 1


def test_it_turns_as_often_as_the_monitor_of_the_vm():
    rate = desk_more.rate_for
    assert [rate(t) for t in (0, 30, 59, 60, 75, 119, 143, 165, 239, 240)] == [60, 60, 60, 60, 75, 120, 144, 82, 120, 120]


def test_the_vm_says_how_often_its_monitor_turns():
    lend = pytest.importorskip("virtmenu.lend", exc_type=ImportError)
    monitor = lend.Monitor(0, 0, 1920, 1080, 1, "TV", "", "", "32.0.15.6094 NVIDIA, 119 Hz")
    assert lend.turns_of(monitor) == 119 and lend.turns_of(monitor._replace(driver="")) == 0


def test_a_monitor_that_was_given_back_leaves_nothing_behind(monkeypatch):
    """Each one kept its last picture for ever, about 22 MB for a monitor of 1920 x 1080, because GLib still held the functions that waited for the desktop's signals."""
    import gc
    import threading
    import weakref

    from gi.repository import Gio, GLib
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    except GLib.Error:
        pytest.skip("needs a session bus")
    e = object.__new__(desk_more.Extra)
    e.bus, e.context, e.watches, e.lock = bus, GLib.MainContext.new(), [], threading.Lock()
    e.more, e.name, e.lent, e.line, e.closed = types.SimpleNamespace(remove=lambda _bus, _name, stop: stop(), coming=set()), "Meta-1", None, None, False
    e.pixels = e.given = b"a picture"
    e.context.push_thread_default()             # as Extra.__init__() does it. close() takes it off again
    e._watch("org.gnome.Shell", "org.virtmenu.Windows", "Parts", desk_more.PATH, e._parts_are)
    e.close()
    gone = weakref.ref(e)
    del e
    gc.collect()
    assert gone() is None


def test_a_new_monitor_begins_anew_once_by_itself(monkeypatch):
    """Its own coming and its place are changes of the monitors, and they are over before it listens for changes. Left as it was, GNOME gave it 28 pictures a second in bursts."""
    gst = pytest.importorskip("gi.repository.Gst", exc_type=ImportError)
    monkeypatch.setattr(gst, "init", lambda _a: None)
    monkeypatch.setattr(desk_more.Gio, "bus_get_sync", lambda *_a: None)
    monkeypatch.setattr(desk_more.Extra, "_call", lambda _s, _n, _p, _f, method, _a=None: ("x",))
    monkeypatch.setattr(desk_more.Extra, "_pointers", lambda _s: True)
    monkeypatch.setattr(desk_more.Extra, "_watch", lambda *_a: None)
    now = [50.0]
    monkeypatch.setattr(desk_more.time, "monotonic", lambda: now[0])
    e = desk_more.Extra(types.SimpleNamespace(add=lambda *_a: "Meta-0", coming=set()), (1920, 1080))
    links = []
    e.line = types.SimpleNamespace(get_bus=lambda: types.SimpleNamespace(pop_filtered=lambda _k: None))
    e._link = lambda: links.append(now[0])
    e.look()
    assert not links
    now[0] += 1
    e.look()
    e.look()
    assert links == [51.0]
    e.context.pop_thread_default()


def test_gnome_is_told_once_when_new_windows_shall_open_elsewhere():
    """A new monitor begins with GNOME's own way, so nothing is said until the person wants the other one."""
    told, own = [], [False]
    e = desk_more.Extra.__new__(desk_more.Extra)
    e.around, e.lent, e.ask_at, e.name, e.away, e.told_away = lambda: True, True, 0.0, "Meta-2", lambda: own[0], False
    e.keys, e.told_keys = lambda: False, False
    e.bus = types.SimpleNamespace(call_sync=lambda _n, _p, _f, what, args, *_rest: told.append((what, *args.unpack())))
    e._lend(1.0)
    own[0] = True
    e._lend(2.0)
    e._lend(3.0)
    own[0] = False
    e._lend(4.0)
    assert told == [("Away", "Meta-2", True), ("Away", "Meta-2", False)]


def failure(code):
    from gi.repository import Gio, GLib
    return GLib.Error.new_literal(Gio.dbus_error_quark(), "said by GNOME", code)


def test_a_busy_gnome_does_not_bring_the_wallpaper():
    """Any failure counted as an extension from before an update, and then the VM's monitor showed all of the extra one: this computer's wallpaper over the VM's own desktop."""
    from gi.repository import Gio
    answer = {"Lend": failure(Gio.DBusError.NO_REPLY)}

    def call(_n, _p, _f, what, *_rest):
        got = answer.get(what, types.SimpleNamespace(unpack=lambda: (True,)))
        if isinstance(got, Exception):
            raise got
        return got
    e = desk_more.Extra.__new__(desk_more.Extra)
    e.around, e.away, e.told_away, e.lent, e.ask_at, e.name, e.windows, e.size = lambda: True, lambda: False, False, None, 0.0, "Meta-2", [], (1920, 1080)
    e.bus = types.SimpleNamespace(call_sync=call)

    def broken(_bus):
        raise failure(Gio.DBusError.NO_REPLY)
    e.more = types.SimpleNamespace(state=broken)
    e._lend(1.0)
    assert e.parts() == [] and e.refused and not e.older
    answer["Lend"] = failure(Gio.DBusError.UNKNOWN_METHOD)      # this one really is from before
    e._lend(4.0)
    assert e.parts() is None and e.older
    del answer["Lend"]                          # and now it takes the monitor, though its size can't be asked
    e._lend(7.0)
    assert e.parts() == [] and e.lent and not e.refused and not e.older


def test_windows_of_the_vm_in_front_are_told_in_gnomes_measure():
    """The picture has twice as many pixels as GNOME's units here. An extension from before an update knows nothing of it, and then the programs stay in front."""
    told = []
    e = desk_more.Extra.__new__(desk_more.Extra)
    e.name, e.size, e.area_now, e.closed, e.lent, e.can_turn, e.front = "Meta-2", (3840, 2160), (1920, 1080), False, True, True, lambda: True
    e.bus = types.SimpleNamespace(call=lambda _n, _p, _f, what, args, *_rest: told.append((what, *args.unpack())))
    assert e.turns_front()
    e.covered(True, [(100, 201, 301, 400)])
    e.can_turn = False
    e.covered(False, [])
    assert told == [("Covers", "Meta-2", True, [(50, 100, 151, 200)])] and not e.turns_front()


def test_gnome_is_told_once_where_the_shortcuts_go():
    told, there = [], [True]
    e = desk_more.Extra.__new__(desk_more.Extra)
    e.around, e.lent, e.ask_at, e.name, e.away, e.told_away, e.keys, e.told_keys = lambda: True, True, 0.0, "Meta-2", lambda: False, False, lambda: there[0], False
    e.bus = types.SimpleNamespace(call_sync=lambda _n, _p, _f, what, args, *_rest: told.append((what, *args.unpack())))
    e._lend(1.0)
    e._lend(2.0)
    there[0] = False
    e._lend(3.0)
    assert told == [("Keys", "Meta-2", True), ("Keys", "Meta-2", False)]


def test_ctrl_alt_delete_is_pressed_once_on_the_vms_own_keyboard():
    """Windows takes it from no program. The Delete key by itself goes the usual way, and so do Ctrl and Alt."""
    sent, pressed = [], []
    e = desk_more.Extra.__new__(desk_more.Extra)
    e.down, e.played, e.delete = set(), lambda *k: sent.append(k), lambda: pressed.append(1)
    key = desk_more.KEY
    for code, down in ((111, 1), (111, 0)):
        e._typed(key, code, down)
    assert sent == [(key, 111, 1), (key, 111, 0)] and not pressed
    del sent[:]
    for code, down in ((97, 1), (56, 1), (111, 1), (111, 1), (56, 0), (97, 0), (111, 0)):      # held, and let go in another order
        e._typed(key, code, down)
    assert pressed == [1] and sent == [(key, 97, 1), (key, 56, 1), (key, 56, 0), (key, 97, 0)]
    e._typed(key, 111, 1)
    assert sent[-1] == (key, 111, 1)            # and Delete is itself again


def test_the_keys_of_send_key_are_those_that_the_extension_knows():
    """One list is in displays.KEYS, and the other one runs inside GNOME, which can't ask for it."""
    from virtmenu import displays
    text = open("data/gnome-extension/extension.js", encoding="utf-8").read()
    names = {name.split("+")[-1] for name in displays.KEYS}
    assert names == {"Delete", "Backspace", "Print Screen", *(f"F{n}" for n in range(1, 13))}
    assert "key === DELETE || key === BACKSPACE || F_KEYS.has(key)" in text and "[59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 87, 88]" in text and "PRINT = 99" in text


def test_a_drag_with_this_computers_mouse_goes_to_windows_only_with_a_window_for_each_program():
    """Windows offers its snap layouts only for a window that it moves itself. In the other way of showing programs, the VM's pointer would only wander about for nothing."""
    sent, e = [], object.__new__(desk_more.Extra)
    e.played = lambda *k: sent.append(k)
    e.programs = lambda: None
    e._typed(desk_more.DRAG_TO, 30, 40)
    e._typed(desk_more.DROP, 0, 0)
    assert not sent
    e.programs = lambda: [(7, (0, 0, 10, 10), 0, "x")]
    e._typed(desk_more.DRAG_TO, 30, 40)
    e._typed(desk_more.DROP, 0, 0)
    assert sent == [(desk_more.MOVE_TO, 30, 40), (desk_more.BUTTON, 1, 0)]


class Desk:
    """GNOME as More sees it. asked: every method that was called, in order. old: it runs the extension from before an update, which doesn't know Hold."""

    def __init__(self, old=False):
        self.asked, self.old = [], old

    def call_sync(self, _name, _path, _face, method, args, *_rest):
        self.asked.append((method, args and args.unpack()))
        if self.old:
            raise desk_more.GLib.Error("No such method")
        return desk_more.GLib.Variant("(b)", (True,))

    def call(self, _name, _path, _face, method, *_rest):
        self.asked.append((method, None))


@pytest.mark.parametrize("old", [False, True])
def test_the_real_monitors_keep_their_picture_until_the_change_is_over(monkeypatch, old):
    """GNOME moves all monitors and windows on the way, and a window flashed up on the wrong monitor. Without the new extension everything has to go on as before."""
    more, bus = desk_more.More(), Desk(old)
    monkeypatch.setattr(more, "state", lambda _bus: None)
    monkeypatch.setattr(desk_more, "layout", lambda _state: {"HDMI-1": (0, 0, 9, 9), "Meta-0": (9, 0, 9, 9)})
    monkeypatch.setattr(desk_more, "NAMES", {"Meta-0"})
    with more.same_picture(bus):
        bus.asked.append("the change")
    assert bus.asked == [("Hold", (["HDMI-1"],)), "the change", ("Release", None)]


def test_the_picture_is_let_go_when_the_change_fails(monkeypatch):
    """A picture that stays looks like a computer that hangs."""
    more, bus = desk_more.More(), Desk()
    monkeypatch.setattr(more, "state", lambda _bus: None)
    monkeypatch.setattr(desk_more, "layout", lambda _state: {"HDMI-1": (0, 0, 9, 9)})
    with pytest.raises(OSError), more.same_picture(bus):
        raise OSError("The desktop did not make another monitor.")
    assert bus.asked[-1] == ("Release", None)


def test_the_still_picture_also_ends_by_itself():
    """In GNOME, where no other program can be waited for: after a time, with the program that asked, and when the extension is turned off."""
    text = open("data/gnome-extension/extension.js", encoding="utf-8").read()
    hold = text[text.index("    HoldAsync("):text.index("    Release() {")]
    assert "timeout_add(GLib.PRIORITY_DEFAULT, HOLD" in hold and "bus_watch_name" in hold and "() => this.Release()" in hold
    assert "this.Release();" in text[text.index("    disable() {"):][:60]
    # and one that fails halfway takes away what it has put there, because nobody else knows of it
    made = text[text.index("class Still {"):text.index("    static _direct(")]
    assert made.index("try {") < made.index("shouldToggleByCornerOrButton =") < made.index("this._follow();") < made.index("} catch (e) {") < made.index("this.destroy();")


class Look:
    """An Extra on its way. It has nothing to say."""

    def look(self):
        pass


class Gnome:
    """Enough of GNOME for More.add(): each start() makes one more monitor, unless it is to fail. done: what happened, in order."""

    def __init__(self, monkeypatch):
        self.there, self.done, self.more = {"HDMI-1": (0, 0, 9, 9)}, [], desk_more.More()
        monkeypatch.setattr(desk_more, "NAMES", set())
        monkeypatch.setattr(desk_more, "WAIT", 0.05)
        monkeypatch.setattr(desk_more, "layout", lambda _state: dict(self.there))
        for name, answer in dict(state=None, pointer=None, windows=None).items():
            monkeypatch.setattr(self.more, name, lambda *_a, answer=answer: answer)
        for name in ("arrange", "hold_pointer", "hold_windows"):
            monkeypatch.setattr(self.more, name, lambda *_a, name=name: self.done.append(name))
        self.asked = Desk()

    def start(self):
        self.there[f"Meta-{len(self.there) - 1}"] = 9 * len(self.there), 0, 9, 9


ALL_IN_PLACE = ["arrange", "hold_pointer", "hold_windows"]


def test_several_monitors_are_put_in_place_once_by_the_last_one(monkeypatch):
    """Each time that GNOME arranges its monitors, the real ones can flicker, too. Two VMs that start together did it twice."""
    g, one, two = Gnome(monkeypatch), Look(), Look()
    g.more.coming |= {one, two}
    assert g.more.add(g.asked, one, g.start) == "Meta-0" and not g.done
    assert g.more.add(g.asked, two, g.start) == "Meta-1" and g.done == ALL_IN_PLACE
    assert [m for m, _args in g.asked.asked] == ["Hold", "Release"] and not g.more.change and not g.more.coming


def test_the_places_come_right_when_the_last_one_fails(monkeypatch):
    """The one before has left them to it: while it had its turn, or before it came to that."""
    g, one, two = Gnome(monkeypatch), Look(), Look()
    g.more.coming |= {one, two}
    g.more.add(g.asked, one, g.start)
    with pytest.raises(OSError):
        g.more.add(g.asked, two, lambda: None)
    assert g.done == ALL_IN_PLACE and g.asked.asked[-1] == ("Release", None)

    g.more.coming |= {one, two}
    g.more.add(g.asked, one, g.start)
    assert g.done == ALL_IN_PLACE
    g.more.coming.discard(two)                  # as Extra.close() does it
    g.more.remove(g.asked, None, lambda: g.done.append("stop"))
    assert g.done == [*ALL_IN_PLACE, *ALL_IN_PLACE, "stop"] and not g.more.change


def test_all_shots_keys_stay_with_this_computer():
    """The mouse was at a VM's monitor, to catch what shows only while it rests there, and Ctrl+Print went to the VM. It has to be asked before the VM, which has the keyboard, gets everything."""
    text = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "gnome-extension", "extension.js"), encoding="utf-8").read()
    takes = text[text.index("    takes(binding) {"):]
    assert 0 < takes.index("key === PRINT && state & Clutter.ModifierType.CONTROL_MASK") < takes.index("if (has)\n            return true;")


def test_a_mouse_button_of_a_vm_never_stays_down(monkeypatch):
    """While one is down, GNOME gives no window and no menu a click, whoever clicks. The helper can't tell the end of a click when the window under it has closed meanwhile."""
    now, told = [50.0], []
    monkeypatch.setattr(desk_more.time, "monotonic", lambda: now[0])
    e = desk_more.Extra.__new__(desk_more.Extra)
    e.far, e.may, e.name, e.stream, e.size, e.pressed, e.held = None, lambda: True, "Meta-0", "s", (1920, 1080), set(), set()
    e._tell = lambda method, args: told.append(args.unpack()[1]) if method == "NotifyPointerButton" else None
    under, menu = (7, (0, 0, 1000, 800), 2, "a program"), (8, (100, 100, 200, 200), 0, "its menu")
    e.each = [under, menu]

    def press(x, y, down=1):
        e.send(desk_more.MOVE_TO, x, y, 0)
        e.send(desk_more.BUTTON, 1, down, 0)

    def later(seconds):
        now[0] += seconds
        e.forgotten(now[0])
    press(150, 150)
    later(3)
    assert told == [True]                       # held down on purpose, and its window is there
    e.each = [under]
    later(0.1)
    later(0.3)
    assert told == [True]                       # the end of the click may still be on its way
    later(0.3)
    assert told == [True, False]
    press(150, 150, 0)                          # should it come after all, GNOME isn't told twice
    assert told == [True, False]
    press(150, 150)
    press(160, 150)                             # the end was lost, and it is pressed again
    press(160, 150, 0)
    assert told == [True, False, True, False, True, False]
    press(150, 150)
    later(9)
    e.send(desk_more.MOVE_TO, 400, 400, 0)      # a slow drag
    later(9)
    assert told[6:] == [True]
    later(2)                                    # nobody is at that mouse any more, or the VM hangs
    assert told[6:] == [True, False] and not e.pressed


def test_smart_auto_move_leaves_our_windows_alone():
    """Its list of exceptions goes by the class of the windows. Under another name, every VM's screen would get the size of the main window again."""
    text = open("data/gnome-extension/extension.js", encoding="utf-8").read()
    assert "const OURS = 'virtmenu';" in text and 'GLib.set_prgname("virtmenu")' in open("virtmenu/app.py", encoding="utf-8").read()
