"""A window out of sight stopped the whole program for a second with each picture. See unseen_window.py."""
import itertools
import threading
import time

import pytest

from virtmenu import debug, unseen_window


def run(pace, seconds, sight, start=0.0):
    """What XWayland does: it has four pictures, takes one at once while the window is in sight, and frees one a second otherwise. The VM has something new 60 times a second.
    Returns the time, how many pictures were drawn, and the seconds that the program stood still."""
    now, busy, drawn, still = start, [], 0, 0.0
    while now < start + seconds:
        now += 1 / 60
        busy = [t for t in busy if t > now]
        if not pace.may_draw(now):
            continue
        pace.drawing(now)
        if sight(now):
            busy = []
        else:
            if len(busy) == 4:                  # all are on the way, so it waits for the first one
                still += busy[0] - now
                now = busy.pop(0)
            busy.append(max([now, *busy]) + 1)
        drawn += 1
        pace.handed_over(now)
    return now, drawn, still


def test_a_window_out_of_sight_hardly_stops_the_program():
    pace = unseen_window.Pace(lambda: "the same")
    _now, drawn, still = run(pace, 60, lambda _t: False)
    assert still < 8 and drawn > 30, "it was a second with every picture, so nearly all of the time"


def test_in_sight_every_picture_is_drawn():
    pace = unseen_window.Pace(lambda: "the same")
    assert run(pace, 10, lambda _t: True)[1:] == (600, 0.0) or run(pace, 10, lambda _t: True)[1] >= 599
    assert not pace.stops


def test_it_is_quick_again_at_the_first_sign():
    signs = ["covered"]
    pace = unseen_window.Pace(lambda: signs[0])
    now, _drawn, _still = run(pace, 6, lambda _t: False)
    assert pace.hidden
    signs[0] = "active"
    assert run(pace, 5, lambda _t: True, now)[1] > 280 and not pace.hidden


def test_it_finds_out_by_itself_when_there_is_no_sign():
    pace = unseen_window.Pace(lambda: "the same")
    now, _drawn, _still = run(pace, 6, lambda _t: False)
    now, _drawn, _still = run(pace, unseen_window.TRY_AGAIN + 1, lambda _t: True, now)
    assert not pace.hidden


def test_a_window_with_the_keyboard_is_tried_again_soon():
    """It is hardly ever covered, so a busy graphics card must not leave it slow for long."""
    pace = unseen_window.Pace(lambda: "the same", lambda: True)
    pace.drawing(98.9)
    pace.handed_over(99.9)                      # the first slow one may have any reason, the second in a row counts
    pace.drawing(100.0)
    pace.handed_over(101.0)
    assert pace.hidden and not pace.may_draw(101.2) and pace.may_draw(102.6) and not pace.hidden


def test_all_drawing_of_a_hidden_window_is_held_back(monkeypatch):
    """GTK hands over every drawing of a window that once had an OpenGL area in the same way. Only the picture was held back, so a number that changed stopped the program as before."""
    gi = pytest.importorskip("gi")
    gi.require_version("Gtk", "3.0")
    from gi.repository import GLib, Gtk
    if not Gtk.init_check([])[0]:
        pytest.skip("needs a display")
    top, text, drawn, slow = Gtk.Window(), Gtk.Label(), [], [False]
    top.add(text)
    top.show_all()
    monkeypatch.setattr(unseen_window, "signs_of", lambda _top: "the same")
    monkeypatch.setattr(unseen_window, "TRY_AGAIN", 2.5)

    def draw(*_):
        drawn.append(1)
        if slow[0]:
            time.sleep(0.6)
    top.connect_after("draw", draw)
    keeper = unseen_window.Keeper.of(top)
    assert unseen_window.Keeper.of(top) is keeper
    count = itertools.count()
    clock = GLib.timeout_add(20, lambda: text.set_text(str(next(count))) or True)

    def turn(seconds):
        drawn.clear()
        GLib.timeout_add(int(seconds * 1000), Gtk.main_quit)
        Gtk.main()
        return len(drawn)
    try:
        assert turn(0.5) > 5 and not keeper.held
        slow[0] = True
        turn(0.7)
        slow[0] = False
        assert keeper.held and debug.drawing is None
        assert turn(1) <= 1, "the text changed fifty times, and none of that was drawn"
        turn(2)
        assert not keeper.held and turn(0.5) > 5, "it found out that it is in sight again, and draws everything"
    finally:
        GLib.source_remove(clock)
        top.destroy()
    assert not keeper.ties and top.keeper is None


def test_the_log_says_whether_a_thread_works_or_waits():
    go, stop = threading.Event(), threading.Event()
    t = threading.Thread(target=lambda: (go.set(), stop.wait()))
    t.start()
    go.wait()
    for _ in range(100):
        if "it waits" in (text := debug.inside(t.native_id)):
            break
    stop.set()
    t.join()
    assert "it waits" in text and "processor time" in text
    assert debug.inside(0) == ""


def test_a_window_with_the_keyboard_that_stays_unseen_hardly_stops_the_program():
    """It was tried again every 1.5 seconds, and each time cost a stop, so the program hardly answered."""
    pace = unseen_window.Pace(lambda: "the same", lambda: True)
    _now, _drawn, still = run(pace, 60, lambda _t: False)
    assert still < 15, "it was 38 of 60 seconds"


def test_an_error_never_leaves_the_window_undrawn(monkeypatch):
    gone = []
    held = type("Held", (), {"thaw_updates": lambda _self: gone.append(1)})()
    keeper = unseen_window.Keeper.__new__(unseen_window.Keeper)
    keeper.pace, keeper.held, keeper.timer = unseen_window.Pace(lambda: 1 / 0), held, 1
    keeper.pace.hidden = True
    assert keeper._look() is False and gone == [1] and not keeper.held and not keeper.timer


def test_one_slow_drawing_of_a_window_in_use_holds_nothing_back():
    """The first picture of a VM can take long. The window must not look dead after it."""
    pace = unseen_window.Pace(lambda: "the same", lambda: True)
    pace.drawing(0.0)
    pace.handed_over(1.2)
    assert not pace.hidden and pace.may_draw(1.21)
    pace.drawing(1.21)
    pace.handed_over(1.22)
    pace.drawing(5.0)                           # another one later is again the only one
    pace.handed_over(6.0)
    assert not pace.hidden


def test_two_slow_drawings_in_a_row_are_in_the_log_as_a_warning(caplog):
    """The Debug report shows warnings of earlier runs, so a window that is wrongly held back can be found after a restart."""
    pace = unseen_window.Pace(lambda: "the same", lambda: True)
    for start in (0.0, 1.0):
        pace.drawing(start)
        pace.handed_over(start + 0.9)
    assert pace.hidden and [r.levelname for r in caplog.records] == ["WARNING"]


def test_the_mouse_moving_in_the_window_is_a_sign(monkeypatch):
    at = [("window", 10, 20)]
    monkeypatch.setattr(unseen_window.Gdk.Device, "get_window_at_position", lambda _mouse: at[0], raising=False)
    first = unseen_window.over("window", "mouse")
    at[0] = ("window", 11, 20)
    assert first != unseen_window.over("window", "mouse")
    at[0] = (None, 11, 20)
    assert unseen_window.over("window", "mouse") is None


def test_no_more_stops_once_the_desktop_says_that_nobody_sees_it():
    signs, pace = [0], None
    pace = unseen_window.Pace(lambda: signs[0])
    now, _drawn, still = run(pace, 4, lambda _t: False)
    assert pace.hidden and still
    pace.shown = False
    for i in range(10):                         # other windows come and go in front of it all the time
        signs[0] = i
        now, drawn, still = run(pace, 10, lambda _t: False, now)
        assert not still and drawn > 4, (i, drawn, still)


def test_it_is_quick_again_when_the_desktop_shows_it_or_someone_uses_it():
    for how in ("shown", "used"):
        used = [0]
        pace = unseen_window.Pace(lambda: "the same", used=lambda used=used: used[0])
        now, _drawn, _still = run(pace, 4, lambda _t: False)
        pace.shown = False
        now, _drawn, _still = run(pace, 4, lambda _t: False, now)
        if how == "shown":
            pace.shown = True
        else:
            used[0] = 1
        assert run(pace, 5, lambda _t: True, now)[1] > 280 and not pace.hidden, how


def test_what_the_desktop_answers_about_a_drawing():
    """It says how often the monitor turns only when somebody could see the drawing."""
    class Timing:
        def __init__(self, complete, refresh):
            self.get_complete, self.get_refresh_interval = lambda: complete, lambda: refresh

    class Clock:
        def __init__(self):
            self.answers = {6: Timing(True, 0), 7: Timing(False, 0)}
            self.get_timings = self.answers.get

    keeper = object.__new__(unseen_window.Keeper)
    keeper.clock, keeper.waiting = Clock(), [5, 6, 7]
    assert keeper._answers() is False and keeper.waiting == [7], "5 is forgotten, 6 was out of sight, and 7 has no answer yet"
    assert keeper._answers() is None
    keeper.clock.answers[7] = Timing(True, 16667)
    assert keeper._answers() is True and not keeper.waiting
