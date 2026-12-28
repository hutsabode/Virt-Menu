"""Rows and pages fit into the left window, whatever they hold."""
import pytest

gi = pytest.importorskip("gi")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gtk  # noqa: E402

if not Gtk.init_check([])[0]:
    pytest.skip("needs a display", allow_module_level=True)

from virtmenu import ui  # noqa: E402


def shown(w, width):
    """Lay a widget out at this width, as a page of that width would do. Returns the places of its children."""
    w.show_all()
    at = Gdk.Rectangle()
    at.width, at.height = width, w.get_preferred_height_for_width(width)[1]
    w.size_allocate(at)
    return [c.get_allocation() for c in w.get_children()], at.height


def test_buttons_that_do_not_fit_go_to_the_next_line():
    r = ui.row(*(ui.button(f"Button number {i}", lambda: None) for i in range(6)))
    at, high = shown(r, 300)
    assert r.get_preferred_width()[0] < 250 < 300 < r.get_preferred_width()[1]
    assert len({a.y for a in at}) > 1 and all(a.x + a.width <= 300 and a.y + a.height <= high for a in at)


def test_with_enough_room_it_is_one_line():
    at, _high = shown(ui.row(ui.button("One", lambda: None), ui.button("Two", lambda: None)), 500)
    assert len({a.y for a in at}) == 1


def test_a_form_gets_narrow():
    f = ui.Form()
    f.entry("a", "Name of this thing", width=60)
    f.check("b", "A long sentence beside a tick box that has to go to a second line when there is little room")
    f.path("c", "Video BIOS file")
    f.show_all()
    before = f.get_preferred_width()[0]
    ui.slim(f)
    assert f.get_preferred_width()[0] < 360 < before
