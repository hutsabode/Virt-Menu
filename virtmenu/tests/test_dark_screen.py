"""The place of a VM's display stays the same while the VM is off."""
from types import SimpleNamespace

import pytest

gi = pytest.importorskip("gi")
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

screens = pytest.importorskip("virtmenu.screens")
needs_screen = pytest.mark.skipif(not Gtk.init_check(None)[0], reason="needs a display, such as xvfb-run")


class App(screens.Screens):
    """The display area with one page and a row of 30 pixels above it, as a VM's row of buttons."""
    def __init__(self, view):
        self.full, self.stack = None, Gtk.Stack()
        around = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        row = Gtk.DrawingArea()
        row.set_size_request(-1, 30)
        around.pack_start(row, False, False, 0)
        around.pack_start(view, True, True, 0)
        self.stack.add(around)
        self.stack.show_all()
        self.view = view

    def visible_view(self):
        return self.view


@needs_screen
def test_a_dark_screen_is_as_high_as_a_display():
    app = App(screens.DarkScreen("win11", "Off", "", [Gtk.Button(label="Start")]))
    assert app.picture_height(1600) == 900 + 30
    app.full = True
    assert app.picture_height(1600) is None
    assert App(Gtk.Box()).picture_height(1600) is None          # any other page takes the room that it wants


@needs_screen
@pytest.mark.parametrize("state, first, says", (("shut off", "Start", "Off"), ("crashed", "Start", "Crashed"), ("starting", "Starting…", "Starting"), ("shutting down", "Force off", "Shutting down")))
def test_a_dark_screen_says_what_the_vm_does(state, first, says):
    labels = {"shut off": "Run", "crashed": "Run", "starting": "Starting…", "shutting down": "Force off"}
    app = SimpleNamespace(power_buttons=lambda _uri, v: [Gtk.Button(label=labels[v["state"]])], vm_gpus=lambda *_: [])

    def texts(w):
        if isinstance(w, (Gtk.Label, Gtk.Button)):
            return [w.get_label()]
        return [t for c in w.get_children() for t in texts(c)]
    v = dict(name="win11", uuid="u", state=state)
    got = texts(screens.Screens.dark_screen(app, "q", v, ""))
    assert got[:2] == ["win11", says] and got[-1] == first
    if first == "Start":                        # SPICE was chosen, but is off for this VM
        assert texts(screens.Screens.dark_screen(app, "q", v, "spice"))[2:] == ["SPICE is turned off for this VM.", "Start", "Turn on SPICE…"]


@needs_screen
@pytest.mark.parametrize("empty, first, text, page", (
    (0, False, 0, 450),         # no text: the picture has its full size
    (0, False, 40, 450),        # a short text has room below it
    (200, False, 150, 350),     # a flat picture gives its empty part, and only as much as the text needs
    (30, False, 150, 420),      # it never gets smaller for an ordinary text
    (0, True, 150, 350),        # but for instructions that were just asked for
    (0, True, 900, 250),        # and even then it keeps half of the height
))
def test_a_text_below_the_picture_can_be_read(empty, first, text, page):
    """The place of the picture is 800 x 450 in a window that is 500 high, so 50 are left below it."""
    shown, notes = Gtk.DrawingArea(), Gtk.DrawingArea()
    notes.set_size_request(-1, max(text, 1))
    box = screens.PageBox(shown, (notes,), lambda _w: 450, lambda _w: (text, empty, first))
    w = Gtk.OffscreenWindow()
    w.add(box)
    w.set_default_size(800, 500)
    w.show_all()
    r = screens.Gdk.Rectangle()
    r.width, r.height = 800, 500
    box.size_allocate(r)
    assert shown.get_allocated_height() == page
    w.destroy()
