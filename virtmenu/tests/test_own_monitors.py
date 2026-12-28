"""This computer's own monitors, moved from the page "Arrange"."""
from virtmenu import own_monitors as o

MODE = ("1920x1080@60", 1920, 1080, 60.0, 1.0, [1.0], {"is-current": True})
OTHER = ("1280x720@60", 1280, 720, 60.0, 1.0, [1.0], {})


def state(**props):
    monitors = [((n, "ACR", "B24", s), [OTHER, MODE], {"color-mode": 1, "display-name": n}) for n, s in (("DP-1", "1"), ("HDMI-1", "2"))]
    logical = [(0, 0, 1.0, 0, False, [("DP-1", "ACR", "B24", "1")], {}), (0, 1080, 1.0, 0, True, [("HDMI-1", "ACR", "B24", "2")], {})]
    return 7, monitors, logical, props


OWN = {"DP-1": (0, 0, 1920, 1080), "HDMI-1": (0, 1080, 1920, 1080)}


def test_the_orders_for_gnome_change_only_the_places():
    now = {**OWN, "DP-1": (1920, 1080, 1920, 1080), "HDMI-1": (0, 1080, 1920, 1080)}
    now, by = o.corner(now)
    assert by == (0, -1080)
    orders = o.changed(state(**{"layout-mode": 2, "supports-changing-layout-mode": True}), OWN, now)
    assert orders == (7, 2, [(1920, 0, 1.0, 0, False, [("DP-1", "1920x1080@60", {"color-mode": 1})]), (0, 0, 1.0, 0, True, [("HDMI-1", "1920x1080@60", {"color-mode": 1})])], {"layout-mode": 2})
    assert o.packed(*orders).get_type_string() == "(uua(iiduba(ssa{sv}))a{sv})"
    assert o.changed(state(), OWN, now)[3] == {}


def test_no_orders_when_gnome_measures_in_another_way():
    assert o.changed(state(), {**OWN, "HDMI-1": (0, 540, 960, 540)}, OWN) is None      # enlarged: the X server counts other pixels
    assert o.changed(state(), {"DP-1": OWN["DP-1"]}, {"DP-1": (0, 0, 1920, 1080)}) is None


def test_a_monitor_lands_edge_to_edge():
    low = (0, 1080, 1920, 1080)
    assert o.beside((100, 30, 1920, 1080), [low]) == (0, 0)
    assert o.beside((1700, 1000, 1920, 1080), [low]) == (1920, 1080)
    assert o.beside((1900, 0, 1920, 1080), [low]) not in ((1920, 0), None)              # never only corner to corner, where the mouse can't cross
    for x in range(-3000, 3000, 370):
        for y in range(-1500, 3500, 290):
            spot = o.beside((x, y, 1280, 1024), [low, (1920, 900, 2560, 1440)])
            assert o.touch((*spot, 1280, 1024), low) or o.touch((*spot, 1280, 1024), (1920, 900, 2560, 1440))
    assert o.beside((0, 0, 10, 10), []) is None


def test_all_of_them_must_hang_together():
    a, b, c = (0, 0, 100, 100), (100, 50, 100, 100), (200, 150, 100, 100)
    assert o.together([a, b]) and not o.together([a, b, c]) and not o.together([a, c])
    assert o.together([a]) and o.together([c, a, b, (200, 50, 100, 100)])
