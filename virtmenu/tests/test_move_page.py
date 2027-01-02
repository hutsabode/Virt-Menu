"""The page Move Programs: its drawing with the icons, and its settings on the page MoveIt."""
import types

import cairo
import gi
import pytest

gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gtk  # noqa: E402

from virtmenu import app_icons, core, programs, programs_pages, wall  # noqa: E402

OWN = wall.Piece("own", "HDMI-1", (0, 0), (1920, 1080), "HDMI-1", None, None)
VM = wall.Piece("vm", "LG", (1920, 0), (1920, 1080), "", "u", 0)
FILM = programs.Window(1, "Kodi", "Kodi", (0, 0, 1920, 1080), False, True)
HIDDEN = programs.Window(2, "Terminal", "root@pc: ~", (100, 100, 600, 400), False, False)
ALL = [(HIDDEN, "own", (0.05, 0.09, 0.31, 0.37)), (FILM, "own", (0, 0, 1, 1))]        # the film covers the terminal completely


@pytest.fixture
def desk():
    went = []
    d = programs_pages.ProgramDesk(lambda i, goal: went.append((i, goal)), lambda _i: None)
    d.went, d.top = went, Gtk.OffscreenWindow()
    d.set_size_request(1200, 600)
    d.top.add(d)
    d.top.show_all()
    while Gtk.events_pending():
        Gtk.main_iteration()
    d.fill([OWN, VM], {"own": (("this computer",), None), "vm": (("VM win11",), None)}, ALL, {})
    d.lay()
    yield d
    d.top.destroy()


def mouse(x, y):
    return types.SimpleNamespace(x=x, y=y, button=1, type=Gdk.EventType.BUTTON_PRESS, state=0)


def test_a_covered_program_is_dragged_by_its_icon(desk):
    at = {one[0].id: r for one, r in desk.icons()}
    x, y, w, h = at[2]
    assert w >= programs_pages.ICON[0]
    desk._motion(desk, mouse(x + w / 2, y + h / 2))
    assert desk.order()[-1][0] is HIDDEN, "it comes to the top while the mouse is on its icon"
    desk._press(desk, mouse(x + w / 2, y + h / 2))
    target = desk.places["vm"]
    to = mouse(target[0] + target[2] / 2, target[1] + target[3] / 2)
    desk._motion(desk, to)
    desk._release(desk, to)
    assert [(i, goal.key) for i, goal in desk.went] == [(2, "vm")]


@pytest.mark.parametrize("holds", [False, True])
def test_the_drawing_is_complete(desk, holds):
    """With an icon for root and a window in the hand. GTK only prints an error in a drawing, and the rest of it is missing then."""
    desk.fill(desk.found, desk.texts, ALL, {1: programs.Goal("vm", (0, 0))})
    if holds:
        x, y, w, h = {one[0].id: r for one, r in desk.icons()}[2]
        desk._press(desk, mouse(x + 5, y + 5))
        desk._motion(desk, mouse(x + 300, y + 100))
    page = cairo.ImageSurface(cairo.FORMAT_RGB24, 1200, 600)
    assert desk._draw(desk, cairo.Context(page)) is False


def test_a_click_on_an_icon_moves_nothing_and_leaves_its_window_on_top(desk):
    x, y, w, h = {one[0].id: r for one, r in desk.icons()}[2]
    desk._press(desk, mouse(x + 5, y + 5))
    desk._release(desk, mouse(x + 6, y + 5))
    desk.over_icon(None)
    assert not desk.went and desk.order()[-1][0] is HIDDEN


def test_the_icons_lie_over_the_windows_and_the_monitors_keep_their_shape(desk):
    """The drawing is as it was before there were icons: a monitor has its real shape, and a window that fills it fills it in the drawing, too."""
    at = desk.places["own"]
    assert at[2] / at[3] == pytest.approx(1920 / 1080) and desk.now(ALL[1]) == pytest.approx(at)
    for _one, (x, y, w, h) in desk.icons():
        assert at[0] <= x and x + w <= at[0] + at[2] and at[1] <= y and y + h <= at[1] + at[3]


def test_every_program_has_a_picture():
    got = app_icons.picture("No such program", "", 64)
    assert got is None or got.get_width() > 0, "a general one, or none where the theme has nothing at all. It never fails"


@pytest.mark.parametrize("front", ["", "own"])
def test_the_page_moveit_shows_and_keeps_what_was_chosen(front):
    saved = []
    app = types.SimpleNamespace(cfg={**core.load_config(), "desk_front": front}, save=lambda: saved.append(1), lender=None, bg=lambda *_a, **_k: None, go=lambda _n: None, programs_vms=lambda: (),
                                programs_behind=lambda _have: "", report_buttons=lambda *_a: (Gtk.Button(label="Debug report"), Gtk.Button(label="Copy report")))
    page, found = programs_pages.ProgramsPages.page_moveit(app), {}

    def look(w):
        if isinstance(w, Gtk.Button) and w.get_label():
            found[w.get_label()] = w
        if isinstance(w, Gtk.Container):
            w.forall(look)
    look(page)
    assert {one[1] for one in programs_pages.SWITCHES} <= set(found) and {"JPEG", "Live", "Speed test", "Copy report", "Debug report"} <= set(found)
    assert found["Click to Front"].get_active() == (front == "") and not saved, "opening the page changes nothing"
    found["Click to Front"].clicked()
    assert app.cfg["desk_front"] == ("own" if front == "" else "") and len(saved) == 1


def click(desk, x, y, twice=False):
    desk._press(desk, mouse(x, y))
    if twice:                                   # GTK tells of both presses first, and then that it was a double click
        desk._release(desk, mouse(x, y))
        desk._press(desk, mouse(x, y))
        desk._press(desk, types.SimpleNamespace(x=x, y=y, button=1, type=Gdk.EventType.DOUBLE_BUTTON_PRESS, state=0))
    desk._release(desk, mouse(x, y))


def icon(desk, number):
    x, y, w, h = {one[0].id: r for one, r in desk.icons()}[number]
    return x + w / 2, y + h / 2


def middle(desk, key):
    x, y, w, h = desk.places[key]
    return x + w / 2, y + h / 2


def test_two_clicks_send_a_program_and_a_third_one_does_not(desk):
    click(desk, *icon(desk, 2))
    assert desk.picked == 2 and not desk.went
    click(desk, *middle(desk, "vm"))
    assert [(i, goal.key) for i, goal in desk.went] == [(2, "vm")] and desk.picked is None
    click(desk, *middle(desk, "vm"))
    assert len(desk.went) == 1


@pytest.mark.parametrize("how", ["itself", "its own monitor", "beside", "Esc", "focus", "closed", "time"])
def test_a_choice_can_be_taken_back(desk, how):
    click(desk, *icon(desk, 2))
    if how == "Esc":
        desk._key(desk, types.SimpleNamespace(keyval=Gdk.KEY_Escape))
    elif how == "focus":
        desk.emit("focus-out-event", Gdk.Event.new(Gdk.EventType.FOCUS_CHANGE))
    elif how == "closed":
        desk.fill(desk.found, desk.texts, ALL[1:], {})
    elif how == "time":
        from gi.repository import GLib
        GLib.source_remove(desk.ends)
        desk._end()
    else:
        click(desk, *{"itself": icon(desk, 2), "its own monitor": middle(desk, "own"), "beside": (2, 2)}[how])
    assert desk.picked is None and not desk.went and not desk.ends


def test_a_double_click_is_one_click(desk):
    click(desk, *icon(desk, 2), twice=True)
    assert desk.picked == 2
    click(desk, *middle(desk, "vm"), twice=True)
    assert len(desk.went) == 1 and desk.picked is None


def test_another_icon_changes_the_choice_and_a_covering_window_does_not(desk):
    desk.fill([OWN, VM], desk.texts, [ALL[0], (FILM, "vm", (0, 0, 1, 1))], {})
    click(desk, *icon(desk, 2))
    click(desk, *icon(desk, 1))
    assert desk.picked == 1 and not desk.went
    click(desk, *icon(desk, 2))
    click(desk, *middle(desk, "vm"))            # the film fills that monitor, and still it is the monitor that was meant
    assert [(i, goal.key) for i, goal in desk.went] == [(2, "vm")]


def test_the_drawing_shows_the_choice(desk):
    click(desk, *icon(desk, 2))
    desk._motion(desk, mouse(*middle(desk, "vm")))
    assert desk.below.key == "vm"
    page = cairo.ImageSurface(cairo.FORMAT_RGB24, 1200, 600)
    assert desk._draw(desk, cairo.Context(page)) is False


def test_mesh_computers_stand_beside_this_one():
    from virtmenu import far_desk
    some = [wall.Piece(f"far:{n}", str(n), None, (1920, 1080), "", f"far:{n}", 0) for n in range(3)]
    got = far_desk.beside([OWN], some)
    areas = [wall.area(p) for p in got]
    assert got[0] == OWN and len(got) == 4 and all(p.where for p in got)
    assert all(a[0] + a[2] <= b[0] or b[0] + b[2] <= a[0] or a[1] + a[3] <= b[1] or b[1] + b[3] <= a[1] for n, a in enumerate(areas) for b in areas[n + 1:])
