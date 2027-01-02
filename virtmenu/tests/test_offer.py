"""Arrange puts the VM that the person came from on this computer's main monitor by itself. That is an offer, and it may not show there because of another choice."""
from types import SimpleNamespace as NS

import pytest

from virtmenu import lend, wall

VM, OTHER, MESH = wall.vm_source("q", "u"), wall.vm_source("q", "o"), wall.mesh_source("s", "n")
OWN = wall.Piece("main", "Dell", (0, 0), (1920, 1080), "DP-1", "", None)
SECOND = wall.Piece("second", "Acer", (1920, 0), (1920, 1080), "HDMI-1", "", None)
CARD = wall.Piece("card", "HP", (0, -1080), (1920, 1080), "", "u", 0, "NVIDIA")


def test_an_offer_goes_and_brings_back_what_it_replaced():
    offer = {"now": {"main": VM, "card": MESH}, "auto": ["main", VM], "swapped": ["main", OTHER, VM], "places": {"card": [0, 0]}}
    got = wall.withdrawn(offer)
    assert got == {"now": {"main": OTHER, "card": MESH}, "auto": None, "swapped": None, "places": {"card": [0, 0]}}
    assert offer["now"]["main"] == VM                                                       # the settings that came in stay as they are
    assert wall.withdrawn({**offer, "swapped": None})["now"] == {"card": MESH}
    assert wall.withdrawn({**offer, "now": {"main": VM, "card": OTHER}})["now"] == {"card": OTHER}       # that one is on another monitor by now
    assert wall.withdrawn({**offer, "swapped": ["card", OTHER, MESH]})["now"] == {"card": MESH}          # about another monitor
    for kept in ({}, {"now": {"main": VM}}, {**offer, "auto": None}, {**offer, "now": {"main": MESH}}, {"now": 3, "auto": ["main", VM]}, {**offer, "auto": "x"}, {**offer, "auto": [[], VM]}):
        assert wall.withdrawn(kept) is kept                                                 # chosen by the person, or nonsense from the file


def test_what_shows_without_the_page_has_no_offer():
    kept = {"now": {"main": VM, "card": MESH}, "auto": ["main", VM]}
    assert wall.shown(kept, [OWN, CARD]) == kept["now"] and wall.decided(kept, [OWN, CARD]) == {"card": MESH}
    assert wall.decided({**kept, "auto": None}, [OWN, CARD]) == kept["now"]


def page(cfg, came_from=VM, arranged=False, pictures=False):
    """The real page, with the computer around it made up. Returns (the window, its parts, what Wall.show() was given)."""
    Gdk = pytest.importorskip("gi.repository.Gdk")
    if not Gdk.Display.get_default():
        pytest.skip("this needs a screen, such as xvfb-run")
    pages = pytest.importorskip("virtmenu.wall_pages")
    names, given = {VM: "Win11", OTHER: "Fedora", MESH: "Office"}, []

    class Window(pages.WallPages):
        hosts, data, panes, mesh_servers = {"q": None}, {}, {}, {}
        wall_both, wall_cards, view_first = {}, (0, {}), tuple(came_from.split("|")[1:3]) if came_from else None
        lender = None

        def __getattr__(self, name):            # whatever else the page calls has nothing to say here
            if name.startswith("__"):
                raise AttributeError(name)
            return lambda *_a, **_k: None

        def wall_groups(self, _place=(), _about=None):
            return [("This computer", None, [(wall.HERE, "Its desktop", "")]), *((n, (0.2, 0.4, 0.7), [(s, n, "")]) for s, n in names.items())]

        def wall_pieces(self):
            return [OWN, SECOND, CARD]

        vm = staticmethod(lambda _uri, uuid: {"name": names[wall.vm_source("q", uuid)], "state": "running", "uuid": uuid} if uuid in "uo" else None)
        wall_guests = cards_of_vms = staticmethod(dict)
        has_miniature = is_main = staticmethod(lambda _one: False)
        desk_extras = staticmethod(lambda: {"Meta-0": ("u", 0)} if cfg.get("lent") else {})
        lent_said = mouse_said = staticmethod(lambda *_a: "")

    w = Window()
    if pictures:                                # the VM's screen is open, so its small picture is known, and which monitor it is on
        w.miniature = lambda s: "picture" if s.startswith("vm|") else None
        w.panes = {f"gpuview|{pages.gpu.URI}|u": NS(pane=NS(stands=lambda: {0: (0, 0, 1920, 1080)}))}
        w.wall_guests = lambda: {"u": [lend.monitor_of(0, 0, 1920, 1080, True, b"HP")]}
        w.wall_number = lambda _uuid, screen: screen + 1
    w.cfg = {"wall": cfg, "full_on": {}, "spread": {}, "mesh": [{"id": "s"}]}
    w.spread = NS(main_of_all=lambda _m: "DP-1", elsewhere={}, beside=lambda *_a: (), view=None)
    w.wall = NS(arranged=arranged, aside=set(), title_of=lambda s: names.get(s, s), by_card=lambda *_a: True, show=lambda windows, loans: given.append((windows, loans)) or [], end=lambda **_k: given.append("end"))
    w.get_display = Gdk.Display.get_default
    p = w.page_wall()
    for then in p.after_show:
        then()
    found, labels = {"buttons": []}, []

    def walk(one):
        if hasattr(one, "get_text"):
            labels.append(one)
        if hasattr(one, "clicked"):
            found["buttons"].append(one)
        if isinstance(one, pages.Desk):
            found["desk"] = one
        if isinstance(one, pages.Rows):
            found["rows"] = one
        if hasattr(one, "clicked") and one.get_label() in ("Show", "End (F11)"):
            found["show"] = one
        if hasattr(one, "get_children"):
            for c in one.get_children():
                walk(c)
    walk(p.box if hasattr(p, "box") else p)
    return w, NS(page=p, said=lambda: [one.get_text() for one in labels], **found), given          # GTK takes the buttons apart when nobody holds the page


def press(b):
    """Click, and let GTK do what follows from it."""
    from gi.repository import GLib
    b.clicked()
    while GLib.MainContext.default().iteration(False):
        pass


def test_a_mesh_screen_on_a_vms_monitor_leaves_the_main_one_alone():
    """As it happened: from the VM's screen to Arrange, a MeshCentral computer onto that VM's monitor, Show. The VM came up on the main monitor and covered everything there."""
    w, parts, given = page({})
    assert w.cfg["wall"]["now"] == {"main": VM}
    parts.rows.on_drop(MESH, "second")          # first somewhere, and then as a drag between two monitors
    assert w.cfg["wall"]["now"] == {"second": MESH}
    parts.desk.on_carry("second", "card", False)
    press(parts.show)
    assert given == [([], [("u", 0, MESH)])]


def test_the_offer_still_shows_when_nothing_else_was_chosen():
    w, parts, given = page({})
    press(parts.show)
    assert given == [([("DP-1", VM)], [])] and w.cfg["wall"]["auto"] is None                # shown on purpose, so it is chosen from now on


def test_the_monitors_dont_follow_an_offer_while_they_show():
    w, parts, given = page({"now": {"second": OTHER, "card": MESH}}, arranged=True)
    assert w.cfg["wall"]["now"]["main"] == VM and not given
    parts.desk.chosen = "second"
    parts.desk.on_clear("second")
    assert given == [([], [("u", 0, MESH)])]


def test_a_cleared_vm_doesnt_come_back_by_itself():
    """Each visit from the VM's screen put it on the main monitor again, whatever the person cleared."""
    for clear in (lambda parts: parts.desk.on_clear("main"), lambda parts: press(next(b for b in parts.buttons if b.get_label() == "Clear the screens"))):
        w, parts, _given = page({})
        assert w.cfg["wall"]["now"] == {"main": VM}
        clear(parts)
        assert w.cfg["wall"]["now"] == {}
        w, parts, _given = page(w.cfg["wall"])
        assert w.cfg["wall"]["now"] == {}
        assert page(w.cfg["wall"], came_from=OTHER)[0].cfg["wall"]["now"] == {"main": OTHER}    # only that VM
        parts.rows.on_drop(VM, "second")
        parts.desk.on_clear("second")
        assert page(w.cfg["wall"])[0].cfg["wall"]["now"] == {"main": VM}                        # chosen once more, and never cleared from the main one since


def test_a_cleared_monitor_at_a_vms_card_looks_cleared():
    w, parts, _given = page({"now": {"card": VM}}, came_from=None, pictures=True)
    w.on_miniature()
    assert parts.desk.shots == {"card": "picture"} and parts.desk.texts["card"][0][0] == "Win11"
    parts.desk.on_clear("card")
    w.on_miniature()
    assert parts.desk.shots == {} and parts.desk.texts["card"] == (("Nothing chosen", "Win11's own desktop, Screen 1", "1920 x 1080"), None)
    parts.desk.on_clear("card")                 # once more: nothing changes, and the page says why it still shows that VM
    assert w.cfg["wall"]["now"] == {} and any("shows there by itself" in t for t in parts.said())
    _w, parts, _given = page({"lent": 1}, came_from=None)
    assert parts.desk.texts["card"][0][:2] == ("Nothing chosen", "A part of this computer's desktop") and parts.desk.texts["main"][0][:2] == ("Nothing chosen", "Its own desktop")


def test_the_offer_of_an_earlier_visit_gives_way_to_the_next_one():
    before = {"now": {"main": VM}, "auto": ["main", VM], "swapped": ["main", MESH, VM]}
    w, *_ = page(before, came_from=OTHER)
    assert w.cfg["wall"]["now"] == {"main": OTHER} and w.cfg["wall"]["swapped"] == ["main", MESH, OTHER]
    w, *_ = page(before)
    assert w.cfg["wall"]["now"] == {"main": VM} and w.cfg["wall"]["auto"] == ["main", VM]   # the same VM again stays an offer


def test_a_place_picked_beside_full_screen_leaves_the_offer_out():
    pages = pytest.importorskip("virtmenu.wall_pages")
    w = NS(cfg={"wall": {"now": {"main": VM}, "auto": ["main", VM]}}, wall=NS(title_of=str))
    w.wall_keep = lambda kept: w.cfg.update(wall=kept)
    assert pages.WallPages.wall_move(w, OTHER, "second") == "" and w.cfg["wall"]["now"] == {"second": OTHER}


def test_a_window_on_the_wrong_monitor_is_sent_to_its_own():
    windows = pytest.importorskip("virtmenu.wall_windows")
    at, sent, now = [0, 0], [], [100.0]
    w = NS(resent=0, sent=99.5, area=(1920, 0, 1920, 1080), monitor="HDMI-1", get_mapped=lambda: True, get_window=lambda: NS(get_origin=lambda: (0, *at)), get_size=lambda: (1920, 1080),
           unfullscreen=lambda: sent.append("small"), come=lambda: sent.append("come"))
    clock, windows.time = windows.time, NS(monotonic=lambda: now[0])
    try:
        windows.WallWindow.stay(w)
        assert not sent                         # it was sent only just now
        now[0] += 2
        windows.WallWindow.stay(w)
        assert sent == ["small", "come"]
        for _ in range(9):
            windows.WallWindow.stay(w)
        assert len(sent) == 2 * windows.ASTRAY[1]       # not for ever
        w.resent, at[0] = 1, 1920
        windows.WallWindow.stay(w)
        assert w.resent == 0
    finally:
        windows.time = clock
