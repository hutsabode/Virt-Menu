"""Move Programs keeps the monitors of all running VMs open, so that windows can be dragged there with GNOME alone. See LendPages.keep_open()."""
import re
from types import SimpleNamespace

import pytest

from virtmenu import drag, jpeg, lend_pages
from virtmenu.lend_pages import DESK, LendPages


class App(LendPages):
    def __init__(self, on=True):
        self.cfg, self.lender, self.lent, self.taken, self.answer, self.asked = {"desk_closed": not on, "desk_around": True, "desk_used": True, "desk_windows": True, "lend_ok": {"a": [DESK], "b": [DESK], "c": [DESK]}}, object(), {}, [], True, 0
        self.pieces = [SimpleNamespace(owner=o, mine=m, number=n, name=f"{o}{n}") for o, m, n in ((None, "DP-1", 0), ("a", "", 0), ("a", "", 1), ("b", "", 0), ("c", "", None))]
        self.why = ""

    def wall_pieces(self):
        return self.pieces

    def programs_why(self, _m):
        return ""

    usual = ()                                  # the VMs in which the usual helper runs

    def programs_old(self, _uuid):
        return ""

    def no_real_windows(self, uuid):
        return uuid in self.usual

    def programs_monitor(self, m, told=False):
        assert told
        self.taken.append((m.owner, m.number))
        if not self.why:
            self.lent[m.owner, m.number] = DESK, SimpleNamespace(source=None)
        return self.why

    def vm(self, _uri, uuid):
        return {"name": uuid}

    def ask(self, *_a, **_k):
        self.asked += 1
        return self.answer

    def save(self):
        pass

    def bg(self, fn, done):
        done(fn())

    def say(self, text):
        self.said = [*getattr(self, "said", []), text]


@pytest.fixture
def clock(monkeypatch):
    at = [100.0]
    monkeypatch.setattr(lend_pages.time, "monotonic", lambda: at[0])
    monkeypatch.setattr(lend_pages.programs, "how", lambda: lend_pages.programs.READY)
    monkeypatch.setattr(lend_pages.programs, "offers", lambda: {"Hold", "Snap", "Kept"})
    return at


def seconds(app, clock, n):
    for _ in range(n):
        clock[0] += 1
        app.keep_open()


def test_every_monitor_of_a_running_vm_opens_at_the_same_time(clock):
    app = App()
    seconds(app, clock, 3)
    assert not app.taken                        # a VM that has just started changes its monitors several times
    seconds(app, clock, 2)
    assert app.taken == [("a", 0), ("a", 1), ("b", 0)]       # not this computer's, and none whose helper doesn't answer. Together, because GNOME then arranges its monitors once, see desk_more.More.add()


def test_one_that_was_given_back_by_hand_stays_so_and_one_whose_vm_was_away_comes_back(clock):
    app = App()
    seconds(app, clock, 10)
    app.lent.clear()
    app.open_not = frozenset({("a", 1)})
    app.taken.clear()
    seconds(app, clock, 10)
    assert app.taken == [("a", 0), ("b", 0)]


def test_a_failure_is_not_tried_again_at_once(clock):
    app = App()
    app.pieces, app.why = app.pieces[1:2], "no"
    seconds(app, clock, 15)
    assert len(app.taken) == 1
    seconds(app, clock, 25)
    assert len(app.taken) == 2


def test_nothing_opens_by_itself_before_move_programs_was_used_and_then_there_is_no_question(clock):
    app = App()
    app.cfg.update(desk_used=False, lend_ok={})
    seconds(app, clock, 10)
    assert not app.taken and not app.open_wanted()
    app.set_open(True)
    seconds(app, clock, 10)
    assert app.taken == [("a", 0), ("a", 1), ("b", 0)] and not app.asked and app.open_wanted()
    app.cfg.update(desk_used=False, lend_ok={"a": [DESK]})      # used with a version before this one
    assert app.open_wanted()


def test_off_brings_everything_home_and_stays_off(clock):
    """"There is no off/on for move." Off left the monitors with programs as they were, and another button gave them back until the next start only."""
    app, ended = App(), []
    loan = lambda what, name: (what, SimpleNamespace(source=None, stop=lambda: ended.append(name)))      # noqa: E731
    app.lent = {("a", 0): loan(DESK, "empty"), ("a", 1): loan(DESK, "with a program"), ("b", 0): loan("another VM's screen", "not ours"), ("far:1", 0): loan(DESK, "at a Mesh computer, which has its own switch")}
    app.set_open(False)
    assert ended == ["empty", "with a program"] and app.cfg["desk_closed"]
    again = App()                               # the next start, with the saved settings
    again.cfg = app.cfg
    seconds(again, clock, 30)
    assert not again.open_wanted() and not again.taken
    again.set_open(True)
    assert again.open_wanted() and again.taken


def test_without_its_part_in_gnome_nothing_opens(clock, monkeypatch):
    app = App()
    monkeypatch.setattr(lend_pages.programs, "how", lambda: "off")
    seconds(app, clock, 10)
    assert not app.taken and "extension" in app.open_told


def test_turned_on_by_hand_all_open_at_once(clock):
    app = App(False)
    app.set_open(True)
    assert app.taken == [("a", 0), ("a", 1), ("b", 0)] and app.open_count() == (3, 3)


def test_the_buttons_have_all_ways():
    assert list(jpeg.SHORT) == [way for way, _text in jpeg.WAYS]
    assert [w for w, _name, _tip in drag.WAYS] == ["", "still", "frame"]


def test_the_extension_tells_a_move_from_a_change_of_size():
    """The numbers of MetaGrabOp in GNOME's meta-enums.h, against the rule in extension.js."""
    text = open("data/gnome-extension/extension.js", encoding="utf-8").read()
    mask = int(re.search(r"return \(op & 1\) === 1 && !\(op & (0x[0-9a-f]+)\);", text)[1], 16)
    moves = lambda op: op & 1 == 1 and not op & mask                    # noqa: E731
    assert all(moves(op) for op in (0x1, 0x101, 0x401)) and not any(moves(op) for op in (0, 0x1001, 0x2001, 0x9001, 0x301, 0x1101))


def test_the_page_says_why_a_background_covers_the_vm():
    from virtmenu import lend
    from virtmenu.programs_pages import ProgramsPages
    source = SimpleNamespace(older=False, refused="")
    app = SimpleNamespace(cfg={"desk_around": False}, vm=lambda _u, _v: {"name": "win"}, lent_around={("a", 0)},
                          lent={("a", 0): (DESK, SimpleNamespace(on=True, source=source, guest=SimpleNamespace(can=lend.CAN_CUT)))})
    said = lambda: ProgramsPages.programs_around(app)           # noqa: E731
    assert said() == ""                         # the person turned it off, and the button shows that
    app.cfg["desk_around"] = True
    assert said() == ""
    source.older = True
    assert "sign out" in said()
    source.older, source.refused = False, "busy"
    assert "win" in said() and "busy" in said()


def test_a_vm_that_answers_a_little_later_opens_with_the_others(clock):
    """At the start of virtual-virtman the helpers call one after the other. Each opening of its own made the real monitors flicker once more."""
    app = App()
    late = app.pieces.pop(3)
    seconds(app, clock, 2)
    app.pieces.append(late)
    seconds(app, clock, 4)
    assert not app.taken
    seconds(app, clock, 1)
    assert sorted(app.taken) == [("a", 0), ("a", 1), ("b", 0)]


def test_a_vm_that_keeps_changing_does_not_keep_the_others_shut(clock):
    app = App()
    restless = app.pieces.pop(3)
    for n in range(12):
        app.pieces = [p for p in app.pieces if p is not restless] + [restless] * (n % 2)
        seconds(app, clock, 1)
    assert app.taken == [("a", 0), ("a", 1)]


def test_it_is_said_once_when_gnome_still_runs_the_part_that_flashes(clock, monkeypatch):
    """That signing out is still needed stood only in the log."""
    app = App()
    seconds(app, clock, 10)
    assert not hasattr(app, "said")             # GNOME has the new part
    monkeypatch.setattr(lend_pages.programs, "offers", lambda: {"Drag", "Away", "Covers", "Keys"})
    app = App()
    seconds(app, clock, 10)
    assert len(app.said) == 1 and "signed out" in app.said[0]
    assert lend_pages.programs.old_flash(None) == ""             # nobody knows, so nothing is claimed


def test_it_is_said_that_the_window_in_front_can_still_vanish_until_the_sign_out(clock, monkeypatch):
    """GNOME runs the part that holds the picture, but not yet the one that keeps the window in front."""
    monkeypatch.setattr(lend_pages.programs, "offers", lambda: {"Drag", "Away", "Covers", "Keys", "Hold", "Snap"})
    app = App()
    seconds(app, clock, 10)
    assert len(app.said) == 1 and "window in front" in app.said[0] and "signed out" in app.said[0]


def test_who_never_opens_move_programs_is_told_once_that_there_are_no_real_windows(clock):
    app = App()
    seconds(app, clock, 10)
    assert not hasattr(app, "said")
    app = App()
    app.usual = ("a",)
    seconds(app, clock, 10)
    assert len(app.said) == 1 and "Add Deskflow" in app.said[0] and app.said[0].startswith("a ")


def test_after_the_update_it_says_that_signing_out_brings_the_real_windows(clock, monkeypatch):
    monkeypatch.setattr(lend_pages.programs, "offers", lambda: {"Hold"})         # that of 1.120.3, which GNOME runs until the next sign-in
    app = App()
    app.cfg["desk_windows"] = True
    seconds(app, clock, 10)
    assert len(app.said) == 1 and "signed out" in app.said[0] and "one picture" in app.said[0]


def test_a_monitor_with_another_number_in_the_vm_stays_lent(monkeypatch):
    """Both of a VM's monitors change places. Each one stays what it is here, and the end of a loan counts for the number that it has by then."""
    app, later, made = App(), [], []
    monkeypatch.setattr(lend_pages.GLib, "idle_add", later.append)

    def lend(n, _source, ended, _title):
        made.append(SimpleNamespace(ended=ended, by_hand=True, on=True, times=SimpleNamespace(title=""), number=n))
        return made[-1]
    app.lender = SimpleNamespace(guests={"at": SimpleNamespace(lend=lend)})
    app.in_vm_address = lambda _uuid: "at"
    sources = [SimpleNamespace(key=[("a", n)]) for n in (0, 1)]
    app.desk_source = lambda _uuid, n, _m: sources[n]
    app.lent_over, app.lent_around = {}, {("a", 0), ("a", 1)}
    for n in (0, 1):
        app.lend_now("a", "VM", n, None, DESK)
    made[0].moved(1)
    made[1].moved(0)
    while later:
        later.pop(0)()
    assert {n: loan.number for (_u, n), (_w, loan) in app.lent.items()} == {1: 0, 0: 1}
    assert [s.key[0][1] for s in sources] == [1, 0] and app.lent_around == {("a", 0), ("a", 1)}
    made[0].ended("")
    later.pop()()
    assert list(app.lent) == [("a", 0)] and app.open_not == {("a", 1)} and "Monitor 2" in app.said[-1]
