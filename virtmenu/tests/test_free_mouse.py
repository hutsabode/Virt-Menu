"""A VM's picture kept the mouse after it had left the window, and VV seemed deaf to clicks. See Pane.free_mouse()."""
from types import SimpleNamespace

from gi.repository import Gtk

from virtmenu import displays, redraw, screens


class Library(Gtk.DrawingArea):
    """The part of SPICE's or VNC's widget that holds the mouse."""
    def __init__(self):
        super().__init__()
        self.freed = 0

    def mouse_ungrab(self):
        self.freed += 1

    def set_property(self, *_):
        """SPICE's own settings, such as scaling."""


def pane():
    p = displays.SpicePane.__new__(displays.SpicePane)
    displays.Pane.__init__(p, lambda *_: None)
    p.display, p.channel = Library(), None
    p._free_when_gone()
    p.show_widget(p.display)
    return p


def test_the_mouse_comes_back_when_the_picture_goes_away():
    """Whatever takes its place: a page, another display, another window."""
    w, p, other = Gtk.Window(), pane(), Gtk.Window()
    said = []
    w.say = said.append
    w.add(p)
    w.show_all()
    other.show_all()
    try:
        p._holds(True)
        assert p.locked and "Ctrl+Alt" in said[0]
        w.remove(p)                             # the way from one window into another
        other.add(p)
        assert not p.locked and p.display.freed == 1
        p._holds(True)
        p.hide()
        assert not p.locked and p.display.freed == 2
        p.show()
        p.hide()
        assert p.display.freed == 2, "nothing was held, so nobody else may lose the mouse"
    finally:
        w.destroy()
        other.destroy()


def test_full_screen_names_the_key_that_works():
    assert any(x.startswith("Ctrl+Alt ") for x in screens.way_out(True, False, key=displays.Pane.free_key))
    assert any(x.startswith("Scroll Lock ") for x in screens.way_out(True, False))


def test_a_vms_picture_is_told_from_a_button():
    p = pane()
    assert redraw.in_picture(p.display) and not redraw.in_picture(Gtk.Button()) and not redraw.in_picture(SimpleNamespace(get_parent=lambda: None))
