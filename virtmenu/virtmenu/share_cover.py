"""Hides this computer's own pointer while the mouse is on another screen.

The desktop hands us the mouse at an edge and leaves its pointer standing there, in plain sight at the left and barely at the right, because the
arrow is drawn to the right of its tip. It has no order for hiding it. But a pointer looks the way the window under it wants, so a small window
that nobody can see goes under it, and wants none. The window belongs to the program that shares the mouse: when that ends, however it ends, the
window is gone and the pointer is back. That is why nothing is changed in the desktop's own settings, where a crash would leave no pointer at all."""
import cairo
import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gtk  # noqa: E402

from .debug import log  # noqa: E402

SIZE = 16                                       # a few pixels to each side, in case the place was rounded


def middle(at, zones, monitors):
    """Where a place on the desktop is for a window of ours. zones: [(width, height, x, y)] as the desktop counts, monitors: [(x, y, width,
    height)] as our windows count. The two differ when a monitor is enlarged, but both cover the same whole."""
    out = []
    for n in (0, 1):
        a, b = min(z[2 + n] for z in zones), max(z[2 + n] + z[n] for z in zones)
        c, d = min(m[n] for m in monitors), max(m[n] + m[n + 2] for m in monitors)
        out.append(round(c + (at[n] - a) / max(b - a, 1) * (d - c)))
    return tuple(out)


class Cover:
    """The window. It is made anew each time, so that it always lies above the others, also above one in full screen."""

    def __init__(self):
        self.window = None

    def show(self, at, zones):
        """Hide the pointer that stands at this place."""
        display = Gdk.Display.get_default()
        # Only a window that goes through X can choose its place
        if self.window or not at or not zones or not display or "X11" not in type(display).__name__:
            return
        areas = [display.get_monitor(i).get_geometry() for i in range(display.get_n_monitors())]
        if not areas:
            return
        x, y = middle(at, zones, [(a.x, a.y, a.width, a.height) for a in areas])
        w = Gtk.Window(type=Gtk.WindowType.POPUP, accept_focus=False, app_paintable=True)       # this kind has no frame and never gets the keyboard
        visual = w.get_screen().get_rgba_visual()
        if not visual:                          # it could be seen then, which is worse than a pointer
            log.info("Sharing the mouse: this desktop has no windows that can be seen through, so the pointer stays in sight")
            w.destroy()
            return
        w.set_visual(visual)
        w.connect("draw", self.draw)
        w.set_default_size(SIZE, SIZE)
        w.move(x - SIZE // 2, y - SIZE // 2)
        w.realize()
        w.get_window().set_cursor(Gdk.Cursor.new_for_display(display, Gdk.CursorType.BLANK_CURSOR))
        w.show()
        self.window = w

    @staticmethod
    def draw(_window, cr):
        """Nothing at all, not even the background."""
        cr.set_operator(cairo.OPERATOR_CLEAR)
        cr.paint()
        return True

    def hide(self):
        """The pointer is back."""
        if self.window:
            self.window.destroy()
            self.window = None
