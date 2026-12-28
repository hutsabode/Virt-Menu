"""The mouse on the desk: this computer's monitors, and those at the cards of VMs beside them."""
import json

import pytest

from virtmenu import share, share_desk
from virtmenu.share_desk import Desk, Pointer, Spot

# As on a real desk: three in a row and one above the middle. This computer has the middle one and the one above it. VM a has the left one, VM b the right one.
MID, UP = Spot(share.HERE, (0, 1080, 1920, 1080)), Spot(share.HERE, (0, 0, 1920, 1080))
A = Spot("a", (-1920, 1080, 1920, 1080), (1920, 0), (3840, 1080))       # the second of two screens of its VM
B = Spot("b", (1920, 1080, 1280, 720), (0, 0), (1280, 720))
DESK, BOTH = Desk([MID, UP], [A, B]), {"a", "b"}


def test_the_file_comes_back_as_it_was_and_a_damaged_one_does_no_harm(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert share_desk.load() == ([], [])
    share_desk.write(share_desk.described(True, [MID.at, UP.at], [tuple(A), tuple(B)]))
    assert share_desk.load() == ([MID, UP], [A, B])
    good = json.loads(share_desk.described(True, [MID.at], [tuple(A)]))
    for bad in ({**good, "on": False}, {**good, "own": [[0, 0, 0, 5]]}, {**good, "own": 3}, {**good, "monitors": [{"vm": "a"}]},
                {**good, "monitors": [{**good["monitors"][0], "of": [0, 0]}]}, {**good, "monitors": [{**good["monitors"][0], "at": [0, 0, 1e9, True]}]}, {}):
        assert share_desk.load(bad) == ([], [])


def test_only_edges_where_a_monitor_of_a_vm_stands_are_ways_out():
    assert sorted(DESK.ways_out(BOTH)) == [("left", (0, 1080, 0, 2159)), ("right", (1920, 1080, 1920, 1799))]
    assert DESK.ways_out({"b"}) == [("right", (1920, 1080, 1920, 1799))]     # the other is off
    assert DESK.ways_out(set()) == []


def test_an_upper_edge_is_open_along_its_whole_length():
    d = Desk([MID], [Spot("a", (0, 0, 1920, 1080), (0, 0), (1920, 1080))])
    assert d.ways_out({"a"}) == [("top", (0, 1080, 1919, 1080))]


def test_a_desk_that_is_not_like_the_desktops_own_zones_is_not_used():
    zones = [(1920, 1080, 0, 0), (1920, 1080, 0, 1080)]
    assert DESK.fits(zones) and not DESK.fits(zones[:1]) and not DESK.fits([(960, 540, 0, 0), (1920, 1080, 0, 1080)])
    assert not Desk([MID, UP]).fits(zones)


@pytest.mark.parametrize("side, x, y, to", [("left", 0, 1500, (A, -3, 1500)), ("right", 1919, 1500, (B, 1929, 1500)), ("left", 0, 500, None), ("right", 1919, 2100, None)])
def test_the_pointer_comes_out_at_the_same_height(side, x, y, to):
    got = DESK.beside(side, x, y, BOTH)
    assert (got and got[0]) == (to and to[0])
    if to:
        assert got[2] == y and abs(got[1] - x) <= share_desk.TOUCH + 3


def test_going_on_and_back_and_stopping_where_nothing_stands():
    assert DESK.find(-100, 1200, A, BOTH) == (A, -100, 1200)
    assert DESK.find(5, 1200, A, BOTH) == (MID, 5, 1200)
    assert DESK.find(-100, 900, A, BOTH) == (A, -100, 1080)
    assert DESK.find(1000, 1200, A, {"a"})[0] == MID
    # two VMs side by side, and the second one goes off
    c = Spot("c", (3200, 1080, 1920, 1080), (0, 0), (1920, 1080))
    d = Desk([MID], [B, c])
    assert d.find(3250, 1300, B, {"b", "c"}) == (c, 3250, 1300) and d.find(3250, 1300, B, {"b"}) == (B, 3199, 1300)


def test_the_place_for_the_vm_counts_across_all_of_its_screens():
    assert Pointer(A, -1920, 1080).place() == (int(1920.5 * 65536 / 3840), int(.5 * 65536 / 1080))
    x, y = Pointer(A, -1, 2159).place()
    assert x * 3840 // 65536 == 3839 and y * 1080 // 65536 == 1079


def test_what_is_dragged_stays_and_tells_where_it_was_pushed():
    p = Pointer(B, 1930, 1100)
    assert p.move(-50, -100) == [("top", 0.0), ("left", 0.0)] and p.at == (1920, 1080)
    assert p.move(10, 360) == [] and p.along("left") == 0.5 and p.from_edge("left") == 10


def test_coming_home_is_a_little_inside():
    assert DESK.home(-5, 1500) == (3, 1500) and DESK.home(3000, 5000) == (1916, 2156)


def test_the_grid_leaves_the_places_of_the_desk_alone():
    assert share.without([(0, 0, 0, 2159)], [(0, 1080, 0, 1799)]) == [(0, 0, 0, 1079), (0, 1800, 0, 2159)]
    assert share.without([(0, 0, 1919, 0)], [(500, 0, 600, 0)]) == [(0, 0, 499, 0), (601, 0, 1919, 0)]
    assert share.without([(0, 0, 0, 100)], [(0, 0, 0, 100)]) == [] and share.without([(0, 0, 0, 100)], [(5, 0, 5, 100)]) == [(0, 0, 0, 100)]


def test_a_monitor_that_full_screen_reaches_itself_has_no_second_way():
    """Two ways over one edge would fight for the mouse."""
    desk = share_desk.Desk([share_desk.Spot(share.HERE, (0, 0, 1920, 1080))],
                           [share_desk.Spot("a", (1920, 0, 1920, 1080)), share_desk.Spot("b", (-1920, 0, 1920, 1080))])
    assert {side for side, _line in desk.ways_out({"a", "b"})} == {"left", "right"}
    assert {side for side, _line in desk.ways_out({"a", "b"}, {(1920, 0, 1920, 1080)})} == {"left"}


def test_full_screen_that_says_nothing_keeps_the_edges_closed(monkeypatch):
    for said, want in (({}, None), ({"keeps": None}, None), ({"keeps": "x"}, None), ({"keeps": []}, set()), ({"keeps": [[0, 0, 5, 5]]}, {(0, 0, 5, 5)})):
        monkeypatch.setattr(share, "read", lambda _p, said=said: said)
        assert share.kept() == want
