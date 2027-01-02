"""The click that brings a window to the front does nothing else on a page.

With several windows over each other, people click anywhere into the one they want. GTK gives that click to whatever lies under the mouse, too, so a setting changed without anybody meaning it. Here, a
page lets a press through only when its window was in front already."""
from gi.repository import Gdk, GLib, Gtk

SETTLES = 250                                   # milliseconds after coming to the front in which a press still belongs to the click that brought it there. The desktop tells both almost at once, in either order


def guard(page):
    """Use this for all of the page. It takes the press before anything on the page gets it."""
    g = Gtk.GestureMultiPress(widget=page, button=0, propagation_phase=Gtk.PropagationPhase.CAPTURE)
    at = [None, 0]                              # the window whose coming to the front is watched, with the number of our handler there
    came = [0]                                  # when it came to the front last, in microseconds

    def active(window, _what):
        if window.is_active():
            came[0] = GLib.get_monotonic_time()

    def moved_in(*_):                           # the page gets its window only after it was made
        left()
        top = page.get_toplevel()
        if isinstance(top, Gtk.Window):
            at[:] = top, top.connect("notify::is-active", active)

    def left(*_):
        if at[0]:
            at[0].disconnect(at[1])
            at[:] = None, 0

    def pressed(gesture, _n, _x, _y):
        window = at[0]
        if gesture.get_current_button() == Gdk.BUTTON_PRIMARY and window and is_first(window.is_active(), GLib.get_monotonic_time() - came[0]):
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)       # nothing below hears of it, nor of letting go
        else:
            gesture.set_state(Gtk.EventSequenceState.DENIED)
    g.connect("pressed", pressed)
    page.connect("map", moved_in)
    page.connect("unmap", left)
    page.first_click = g                        # GTK doesn't keep it


def is_first(active, since):
    """Whether a press now belongs to the click that brings the window to the front. since: microseconds since it came there last."""
    return not active or since < SETTLES * 1000
