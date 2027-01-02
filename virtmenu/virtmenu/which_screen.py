"""The button that offers the monitors of a computer with small live pictures. How a choice is remembered is in screen_numbers.py."""
import cairo
from gi.repository import GLib, Gtk, Pango

from .ui import Scroll

WIDE, IN_A_ROW = 240, 3                         # pixels of a small picture, and how many stand side by side
AGAIN = 1000                                    # milliseconds until the small pictures are new


def shrunk(picture, w, h, width):
    """A cairo surface of w by h pixels, made to fit into a small picture of this width."""
    k = min(width / w, width * 9 / 16 / h)
    out = cairo.ImageSurface(cairo.FORMAT_RGB24, max(1, round(w * k)), max(1, round(h * k)))
    ctx = cairo.Context(out)
    ctx.scale(k, k)
    ctx.set_source_surface(picture, 0, 0)
    ctx.paint()
    return out


class Chooser(Gtk.MenuButton):
    """The button "Monitors". It is there for every computer and never changes its words or its place. A click shows every monitor as a small live picture with its name
    in large letters, and a click on one shows that one."""

    def __init__(self, view):
        """view: gives the ScreenView that is open now, or None."""
        super().__init__(label="Monitors", tooltip_text="Which monitor of this computer to see here. Each has a small picture")
        self.view, self.timer, self.pictures, self.drawn = view, 0, {}, None
        self.words, self.sign = self.get_child(), Gtk.Image.new_from_icon_name("video-display-symbolic", Gtk.IconSize.BUTTON)
        self.get_accessible().set_name("Monitors")
        self.over = Gtk.Popover()
        self.scroll = Scroll(hscrollbar_policy=Gtk.PolicyType.AUTOMATIC, propagate_natural_width=True, propagate_natural_height=True)
        self.grid = Gtk.Grid(row_spacing=10, column_spacing=10, margin=12)
        self.scroll.add(self.grid)
        self.scroll.show_all()
        self.over.add(self.scroll)
        self.set_popover(self.over)
        self.over.connect("show", lambda _o: self._opened())
        self.over.connect("hide", lambda _o: self._closed())
        self.connect("destroy", lambda _b: self._closed())

    def narrow(self, on):
        """In a narrow window a picture of a monitor takes the place of the word, so that the words of all buttons in the row can stay large."""
        want = self.sign if on else self.words
        if self.get_child() is not want:
            self.remove(self.get_child())
            self.add(want)
            want.show()

    def _opened(self):
        window = self.get_toplevel().get_allocation()
        # It can't be larger than the window, so with many monitors it scrolls
        self.scroll.set_max_content_width(max(300, window.width - 60))
        self.scroll.set_max_content_height(max(200, window.height - 120))
        self.drawn = None
        self._look()
        if not self.timer:
            self.timer = GLib.timeout_add(AGAIN, self._look)

    def _closed(self):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0

    def _look(self):
        """The monitors as they are now. Buttons are only made anew when something about them changed, or a click could miss."""
        view = self.view()
        pane = view and view.pane
        several = pane is not None and hasattr(pane, "show_only")
        offers = view.screens() if several else []
        now = pane.alone if several else None
        if (offers, now) != self.drawn:
            self.drawn = offers, now
            self._draw(view, offers, now, "This display shows the computer's one screen. Direct Access can show each monitor of a VM." if pane else "No screen is open now.")
        for number, picture in self.pictures.items():
            small = pane.small(number, WIDE * self.get_scale_factor()) if pane else None
            if small:
                picture.set_from_surface(small)
            else:                               # a monitor of another computer sends its picture only while it is shown
                picture.set_from_icon_name("video-display-symbolic", Gtk.IconSize.DIALOG)
        return True

    def _draw(self, view, offers, now, none):
        """One large button for each monitor."""
        for w in self.grid.get_children():
            w.destroy()
        self.pictures = {}
        if not offers:
            self.grid.attach(Gtk.Label(label=none, wrap=True, max_width_chars=40), 0, 0, 1, 1)
        for at, (number, name) in enumerate(offers):
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            picture = self.pictures[number] = Gtk.Image()
            picture.set_size_request(WIDE, WIDE * 9 // 16)
            words = Gtk.Label(label=name, wrap=True, max_width_chars=20, justify=Gtk.Justification.CENTER)
            large = Pango.AttrList()
            large.insert(Pango.attr_scale_new(1.3))
            large.insert(Pango.attr_weight_new(Pango.Weight.BOLD))
            words.set_attributes(large)
            box.pack_start(picture, False, False, 0)
            box.pack_start(words, True, True, 0)
            b = Gtk.Button()
            b.add(box)
            b.connect("clicked", lambda _b, n=number: self._take(view, n))
            if number == now:                   # only by its colour: the person wants no check marks
                b.get_style_context().add_class("suggested-action")
            self.grid.attach(b, at % IN_A_ROW, at // IN_A_ROW, 1, 1)
        self.grid.show_all()

    def _take(self, view, number):
        self.over.popdown()
        if view.pane:                           # it can have ended while this was open
            view.show_only(number)
