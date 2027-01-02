"""Move Programs: where windows are and go, where the buttons stand, and how the desktop's monitors are put together with extra ones. No desktop is asked."""
import collections
import time

import pytest

pytest.importorskip("gi")

from virtmenu import desk_more, lend, programs  # noqa: E402

ONE, TWO = (0, 0, 1600, 900), (1600, 0, 1280, 1024)


def state(places, mode=1, scale=1):
    """What GNOME's GetCurrentState answers for these monitors: {name: (x, y, w, h)}."""
    monitors = [((n, "v", "p", "s"), [(f"{w}x{h}", w * scale, h * scale, 60.0, 1.0, [1.0], {"is-current": True})], {}) for n, (_x, _y, w, h) in places.items()]
    logical = [(x, y, float(scale), 0, not i, [(n, "v", "p", "s")], {}) for i, (n, (x, y, _w, _h)) in enumerate(places.items())]
    return 7, monitors, logical, {"layout-mode": mode, "supports-changing-layout-mode": True}


def test_a_window_belongs_to_the_monitor_with_most_of_it():
    screens = {"a": ONE, "b": TWO}
    assert programs.screen_of((1500, 10, 400, 300), screens) == "b" and programs.screen_of((1300, 10, 400, 300), screens) == "a"
    assert programs.screen_of((9000, 0, 10, 10), screens) is None and programs.screen_of((0, 0, 10, 10), {}) is None


def test_a_window_lands_inside_of_its_new_monitor():
    assert programs.landing((800, 600), (0.5, 0.25), (1000, 100, 1920, 1080)) == (1960, 370, 800, 600)
    assert programs.landing((800, 600), (0.9, 0.9), ONE) == (800, 300, 800, 600)       # it would hang over the edge
    assert programs.landing((3000, 2000), (0.2, 0.2), ONE) == ONE                       # larger than the monitor


def test_a_dragged_window_snaps_to_the_grid_and_to_the_edges():
    assert programs.snapped((0.26, 0.01), (0.3, 0.3), (8, 8)) == (0.25, 0)
    assert programs.snapped((0.69, 2), (0.3, 0.3), (8, 8)) == (0.7, 0.7)
    assert programs.snapped((-1, 0.5), (1.4, 1), (8, 8)) == (0, 0)


def test_the_monitors_stand_as_in_arrange():
    base = {"a": ONE, "b": TWO}
    now = desk_more.places(base, {"x": (-1920, 0, 1920, 1080)})
    assert now == {"a": (1920, 0, 1600, 900), "b": (3520, 0, 1280, 1024), "x": (0, 0, 1920, 1080)}
    assert desk_more.wanted(base, base, (-1920, 0, 1920, 1080)) == (-1920, 0) and desk_more.wanted(base, base, None) == (2880, 0)
    # the page counts real pixels here, and GNOME halves
    assert desk_more.wanted({"a": (0, 0, 800, 450)}, {"a": ONE}, (1600, 0, 1920, 1080)) == (800, 0)


def test_what_gnome_is_told():
    was = {"a": ONE, "x": (1600, 0, 1920, 1080)}
    assert desk_more.layout(state(was)) == was and desk_more.layout(state(was, scale=2)) == was
    assert desk_more.orders(state(was), was) is None
    serial, how, monitors, _more = desk_more.orders(state(was), {"a": (1920, 0, 1600, 900), "x": (0, 0, 1920, 1080)})
    assert (serial, how, [m[:2] for m in monitors]) == (7, desk_more.UNTIL_SIGN_OUT, [(1920, 0), (0, 0)])


def test_the_pointer_stays_where_it_was_in_the_picture():
    before, now = {"a": ONE, "b": TWO}, {"a": (1920, 0, 1600, 900), "b": (3520, 0, 1280, 1024)}
    assert desk_more.same_spot((700, 500), before, now) == (2620, 500)
    assert desk_more.same_spot((700, 500), before, before) == (700, 500)                # GNOME may have moved it in between all the same
    assert desk_more.same_spot((2000, 500), before, {"a": ONE}) is None                 # its monitor is gone


def test_a_loan_survives_that_its_last_picture_is_reported_in_between():
    """The thread that hears the VM took the last picture out right after the other one had seen that there is one. That ended the loan."""
    class Emptied(collections.deque):
        def __bool__(self):
            return True                         # it still looked full

    class Source:
        def state(self, _now):
            loan.on = False
        def screens(self):
            return 0, None
    loan = lend.Loan.__new__(lend.Loan)
    loan.on, loan.source, loan.sent_at, loan.follows, loan.flying = True, Source(), Emptied(), None, 1
    end = time.monotonic() + 5
    loan._send()
    assert time.monotonic() < end


def test_what_comes_after_the_page_has_closed_draws_nothing():
    """The list of windows came a moment after the page had gone, and an error window opened. Every function of the page that is called from the background asks first."""
    import ast
    tree = ast.parse(open("virtmenu/programs_pages.py", encoding="utf-8").read())
    page = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "page_programs")
    inner = {n.name: ast.unparse(n) for n in page.body if isinstance(n, ast.FunctionDef)}
    assert all("if state['gone']:" in inner[name] for name in ("heard", "draw", "tell", "failed"))


def test_what_the_running_extension_can_is_unknown_rather_than_an_error(monkeypatch):
    """One of the page's looks at GNOME failed here once, and then no window was drawn at all."""
    said = {"now": '<method name="List"/><method name="Away"/>'}
    monkeypatch.setattr(programs, "_call", lambda *_a: (said["now"],))
    assert programs.offers() == {"Away"}
    said["now"] = "<node></node>"               # the extension is off
    assert programs.offers() is None

    def silent(*_a):
        raise programs.GLib.Error("GNOME is busy")
    monkeypatch.setattr(programs, "_call", silent)
    assert programs.offers() is None


def test_what_was_kept_in_front_is_empty_with_an_extension_from_before_an_update(monkeypatch):
    """The program asks for it after each change of the monitors, for the Debug report. GNOME may still run the extension that doesn't know it, and that is no error."""
    monkeypatch.setattr(programs, "_call", lambda *_a: ("[7, 9]",))
    assert programs.kept() == [7, 9]

    def old(*_a):
        raise programs.GLib.Error("No such method Kept")
    monkeypatch.setattr(programs, "_call", old)
    assert programs.kept() == []
