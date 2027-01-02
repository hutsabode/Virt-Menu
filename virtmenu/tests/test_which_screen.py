"""Which monitor of a computer its display shows, and how that stays so when the monitors get other numbers. See virtmenu/screen_numbers.py and which_screen.py."""
from types import SimpleNamespace as Some

import pytest

pytest.importorskip("gi")
picture = pytest.importorskip("virtmenu.picture")
from virtmenu import lend, lend_pages, wall  # noqa: E402
from virtmenu import screen_numbers as which  # noqa: E402
from virtmenu.arrange import MAIN_SCREEN, picked  # noqa: E402
from virtmenu.picture_memory import AS_IT_IS, BOTH, CARD_ONLY, ONLY, SAME  # noqa: E402

CARD, FAKE = ("AMD Radeon RX 6800 XT", "100012590"), ("virtio_gpu", "QEMU Monitor")


def head(n, mark, place=None, sends=True, arrived=0.0):
    memory = Some(adapter=lambda: mark[0], monitor_name=lambda: mark[1], place=lambda: place)
    return Some(index=n, memory=memory, has_picture=lambda: sends, arrived=arrived, shape=lambda: (1920, 1080, place))


def pane(*heads, choice=MAIN_SCREEN, chief=1, simulated=()):
    """A PicturePane without its window."""
    p = picture.PicturePane.__new__(picture.PicturePane)
    vars(p).update(heads=list(heads), monitors=(len(heads), 0), chief=chief, simulated=frozenset(simulated), lacking=frozenset(), choice=choice, wanted=(), away=False, same={},
                   covered=lambda _place=None, copied=True: False, brought=0, brought_at=-99.0, both=lambda: False, repeat=lambda: False, _choose=lambda: None)
    return p


def test_a_choice_goes_through_the_settings():
    assert which.read(which.kept(1, CARD)) == (1, CARD) and which.read(which.kept(None, None)) == (None, ())
    for bad in (None, 3, {}, {"number": "1"}, {"number": -1}, {"number": True}):
        assert which.read(bad) is None


def test_the_monitor_is_found_by_its_mark_and_not_by_its_number():
    assert which.found(1, CARD, {0: CARD, 1: FAKE}) == 0
    assert which.found(1, CARD, {0: CARD, 1: CARD}) == 1 and which.found(5, CARD, {0: CARD, 1: CARD}) == 0      # two of one kind
    assert which.found(1, CARD, {0: FAKE}) is None
    assert which.found(1, (), {0: FAKE, 1: CARD}) == 1 and which.found(3, (), {0: FAKE}) is None


def test_a_screen_without_the_vms_picture_is_nobodys_first_sight():
    assert picked(MAIN_SCREEN, 2, 1, {1}, {0}) == 1
    assert picked(MAIN_SCREEN, 2, 1, {1}, {0, 1}) == 0                  # none has one, so it stays with the main one
    assert picked(0, 2, 1, {1}, {0}) == 0                               # who picks it gets it


def test_the_choice_follows_fedoras_monitors_when_they_change_places():
    p = pane(head(0, FAKE), head(1, CARD), choice=1, simulated={0})
    p._stay()
    assert p.wanted == CARD and p.to_keep() == {"number": 1, "mark": list(CARD)}
    p.heads = [head(0, CARD), head(1, FAKE)]
    p._stay()
    assert p.choice == 0 and not p.away
    p.heads, p.monitors = [head(0, FAKE)], (1, 0)
    p._stay()
    assert p.away and p.alone == 0                                       # the main screen stands in for it
    p.heads, p.monitors = [head(0, FAKE), head(1, CARD)], (2, 0)
    p._stay()
    assert p.alone == 1 and not p.away


def test_nothing_is_decided_while_a_monitor_has_not_said_its_name():
    p = pane(head(0, FAKE), head(1, ("", "")))
    p.recall(which.kept(0, CARD))
    p._stay()
    assert p.choice == 0 and not p.away
    p.heads[1] = head(1, CARD)
    p._stay()
    assert p.choice == 1


def test_lent_and_silent_monitors_are_passed_over():
    p = pane(head(0, CARD, (0, 0, 3840, 1080)), head(1, FAKE, (1920, 0, 3840, 1080)), simulated={1})
    assert p._find_lacking(10.0) == set()
    p.covered = lambda place=None, copied=True: place == (0, 0, 3840, 1080)
    p.lacking = p._find_lacking(10.0)
    assert p.lacking == {0} and p.alone == 1
    p.covered = lambda place=None, copied=True: False
    p.heads[0].has_picture = lambda: False
    assert p._find_lacking(2.0) == set() and p._find_lacking(10.0) == {0}       # it has some seconds to come


def asked(p, now):
    got = []
    p.main = Some(memory=Some(send=lambda *a: got.append(a), can_only=lambda: True))
    p.ask(now)
    return next(a[1] for a in got if a[0] == ONLY)


def test_a_lent_monitor_is_never_repeated_on_the_virtual_screen():
    """Fedora's page showed this computer's desktop: QEMU Screen repeated the monitor that was lent."""
    mirrored = head(1, FAKE, (0, 0, 1920, 1080))
    p = pane(head(0, CARD, (0, 0, 1920, 1080)), mirrored, simulated={1})
    p.same, p.repeat = {1: "the same as Screen 1"}, lambda: True
    assert asked(p, 1.0) == SAME
    p.covered = lambda place=None, copied=True: not copied              # Windows leaves it out of its copies, but not out of a screen that repeats the monitor
    assert asked(p, 2.0) == BOTH and asked(p, 3.0) == AS_IT_IS          # the helper needs a moment
    assert [asked(p, t) for t in (10.0, 20.0, 30.0)] == [BOTH, BOTH, AS_IT_IS]      # it may have none
    p.brought, p.same = 0, {}
    assert asked(p, 40.0) == AS_IT_IS                                   # it stands apart already
    p.repeat = lambda: False
    assert asked(p, 50.0) == CARD_ONLY                                  # Direct Access of a Windows VM is as before


def test_which_monitors_are_covered():
    monitors = [lend.Monitor(0, 0, 1920, 1080, True, "DP-1", "", "", ""), lend.Monitor(1920, 0, 1920, 1080, False, "Virtual-1", "", "", "")]
    guest, source = Some(can=0, monitors=monitors), Some(around=lambda: False)
    app = Some(lent={("u", 0): (lend_pages.DESK, Some(on=True, guest=guest, monitor=0, source=source))})
    covers = lambda *a, **k: lend_pages.LendPages.covers(app, *a, **k)
    assert covers("u") and covers("u", (0, 0, 3840, 1080)) and not covers("u", (1920, 0, 3840, 1080)) and not covers("other")
    guest.can = lend.CAN_HIDE
    assert not covers("u") and covers("u", copied=False)
    source.around, guest.can = lambda: True, 0                          # only programs lie on the VM's own desktop
    assert not covers("u")


def test_a_mesh_computers_monitor_is_known_by_its_place():
    from virtmenu import mesh, mesh_pane
    shown = []
    p = mesh_pane.MeshPane.__new__(mesh_pane.MeshPane)
    vars(p).update(kept=None, fixed=False, tried=None, avoid=True, alone=1, displays=[1, 2], places={1: (0, 0, 1920, 1080), 2: (1920, 0, 1920, 1080)},
                   link=Some(show=shown.append), on_monitors=lambda: None)
    p.recall(which.kept(1, (1920, 0, 1920, 1080)))
    p._recalled()
    p._recalled()
    assert shown == [2] and p.alone == 2 and not p.avoid
    p.recall(which.kept(None, None))
    p.tried = None
    p._recalled()
    assert shown == [2, mesh.ALL] and p.alone is None


def test_this_computers_monitor_is_remembered():
    from tests.test_desk_pane import TWO
    from tests.test_desk_pane import pane as desk
    p = desk(TWO)
    p.show_only(1)
    said = p.to_keep()
    q = desk(TWO)
    q.recall(said)
    q.cast.on("ready", {0: TWO[1], 1: TWO[0]})
    assert q.alone == 0 and q.chosen


OTHER = ("AMD Radeon RX 6800 XT", "LG TV")


def test_what_becomes_of_the_numbers():
    assert which.renumbered({}, {0: CARD}) == ({}, {0: CARD})
    assert which.renumbered({0: FAKE, 1: CARD}, {0: CARD, 1: FAKE}) == ({0: 1, 1: 0}, {0: CARD, 1: FAKE})
    moves, known = which.renumbered({0: CARD, 1: FAKE}, {0: FAKE})                  # the first one is gone, and the other one has its number
    assert moves == {0: which.AWAY, 1: 0} and known == {0: FAKE, which.AWAY: CARD}
    assert which.renumbered(known, {0: CARD, 1: FAKE})[0] == {which.AWAY: 0, 0: 1}  # and back
    assert which.renumbered({0: CARD, 1: FAKE}, {0: CARD}) == ({}, {0: CARD, 1: FAKE})         # nobody has taken its number
    assert which.renumbered({0: CARD}, {0: OTHER}) == ({}, {0: OTHER})              # a new monitor in the old one's place
    assert which.renumbered({0: CARD, 1: CARD}, {0: CARD, 1: CARD}) == ({}, {0: CARD, 1: CARD})


def test_names_that_say_nothing_certain():
    assert which.steady({0: CARD, 1: FAKE}, 2) and not which.steady({0: CARD}, 2) and not which.steady({}, 0)
    assert not which.steady({0: ("AMD", "LG + HP")}, 1)


def test_the_arrangement_is_brought_along():
    a, b, other = (wall.vm_source("qemu:///system", u, n) for u, n in (("u", 0), ("u", 1), ("x", 1)))
    main = wall.vm_source("qemu:///system", "u")
    kept = {"now": {"k1": a, "k2": b, "k3": other, "k4": main}, "saved": {"old": {"k1": b}}, "auto": ["k1", a], "places": {"k1": [0, 1]}, "mouse": True}
    now = wall.renumbered(kept, "u", {0: 1, 1: 0})
    assert now == {"now": {"k1": b, "k2": a, "k3": other, "k4": main}, "saved": {"old": {"k1": a}}, "auto": ["k1", b], "places": {"k1": [0, 1]}, "mouse": True}


def test_the_settings_follow_and_say_it_once():
    told, saved, spread = [], [], []
    source = lambda n: wall.vm_source("qemu:///system", "u", n)
    app = Some(cfg={"screen_marks": {"u": {"0": list(FAKE), "1": list(CARD)}}, "wall": {"now": {"k": source(1)}}}, save=lambda: saved.append(1),
               wall=Some(renumbered=lambda *a: told.append(a)), spread=Some(renumbered=lambda *a: spread.append(a)))
    for _again in range(2):
        lend_pages.LendPages.screens_numbered(app, "u", {0: CARD, 1: FAKE}, None, "pane")
    assert app.cfg["wall"]["now"] == {"k": source(0)} and told == [("u", {0: 1, 1: 0})] and saved == [1]
    assert spread == [("pane", None, True), ("pane", None, False)]


def test_full_screen_over_several_monitors_keeps_each_monitor():
    from virtmenu.spread import Spread
    here = object()
    s = Some(pane=here, at={"HP": 1, "LG": 0}, before=MAIN_SCREEN, shown=1, fitted=1, known={"u": 1}, view=Some(node="gpuview|h|u"), drop=lambda: dropped.append(1))
    dropped = []
    Spread.renumbered(s, object(), {1: 0, 0: 1}, True)
    assert s.at == {"HP": 1, "LG": 0}                                   # another display of the VM
    Spread.renumbered(s, here, {1: 0, 0: 1}, True)
    assert s.at == {"HP": 0, "LG": 1} and s.shown == 0 and s.before == MAIN_SCREEN and not dropped
    Spread.renumbered(s, here, None, True)
    assert dropped == [1]


def test_what_shows_goes_on_under_its_new_number():
    from virtmenu.wall_windows import Wall
    a, b = (wall.vm_source("h", "u", n) for n in (0, 1))
    w = Some(wanted=[("HP", b)], under={"HP": b}, windows={"HP": Some(source=b)}, lent={("v", 0): (b, "loan")}, aside={("LG", b)}, extra={("HP", b): False}, guests={}, there={b: True})
    Wall.renumbered(w, "u", {1: 0, 0: 1})
    assert w.wanted == [("HP", a)] and w.windows["HP"].source == a and w.lent == {("v", 0): (a, "loan")} and w.aside == {("LG", a)} and w.extra == {("HP", a): False} and w.there == {a: True}


def test_a_loan_follows_its_monitor():
    told, place = [], {0: FAKE, 1: CARD}
    s = lend.FromHelper.__new__(lend.FromHelper)
    screens = lambda: {n: head(n, m).memory for n, m in place.items()}
    vars(s).update(source=Some(screens=screens, main=Some(monitors=lambda: (2, 0))), screen=1, known={}, met=None, looked=0.0, numbers=told.append)
    for t in (1, 2):
        s._same_monitor(t)
    place.update({0: CARD, 1: FAKE})
    s._same_monitor(3)
    assert s.screen == 1                                                # seen once only
    s._same_monitor(4)
    assert s.screen == 0 and told == [{0: FAKE, 1: CARD}, {0: CARD, 1: FAKE}]
