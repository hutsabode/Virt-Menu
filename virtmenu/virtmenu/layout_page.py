"""The Layout page: on which side the lists are.

The choices are drawings of the window instead of the words left and right, because people count the sides differently: from where
they sit, or from the monitor's point of view. A drawing can only be understood in one way.
"""
from gi.repository import Gdk, Gtk, Pango, PangoCairo

from .ui import Page, label

WIDE, HIGH = 330, 200                           # a drawing, at normal text size
PLACES = ("far", "near")                        # the values of the setting lists_at, see core.load_config()


def parts(at):
    """[(text, left edge, width)] of the drawn window, as parts of its whole width. The lists are mirrored, not only moved: the VMs are
    always at the outer edge and the hardware always next to the picture, as in the real window."""
    seen = [("VM's screen", 0.0, 0.54), ("Hardware", 0.54, 0.28), ("VMs", 0.82, 0.18)]
    return seen if at == "far" else [(text, 1 - left - wide, wide) for text, left, wide in seen]


class Drawing(Gtk.DrawingArea):
    """A small picture of the window with the lists at this side. at: one of PLACES."""

    def __init__(self, at, scale):
        """scale: how much larger than usual the text is, so that the words fit into the drawing at every text size."""
        super().__init__()
        self.at = at
        self.set_size_request(int(WIDE * scale), int(HIGH * scale))
        self.connect("draw", self._draw)

    def _draw(self, w, cr):
        """Draw it with the theme's own colours, so that it can be read in a dark theme as well."""
        style = w.get_style_context()

        def colour(name, other):
            ok, c = style.lookup_color(name)
            Gdk.cairo_set_source_rgba(cr, c if ok else Gdk.RGBA(*other, 1))
        wide, high = w.get_allocated_width() - 2, w.get_allocated_height() - 2
        bar = high * 0.14
        cr.translate(1, 1)
        cr.set_line_width(2)
        colour("theme_base_color", (1, 1, 1))
        cr.rectangle(0, 0, wide, high)
        cr.fill()
        colour("theme_bg_color", (0.9, 0.9, 0.9))       # the title bar and the VM's screen stand out from the lists
        cr.rectangle(0, 0, wide, bar)
        left, share = parts(self.at)[0][1:]
        cr.rectangle(left * wide, bar, share * wide, high - bar)
        cr.fill()
        colour("theme_text_color", (0, 0, 0))
        for text, left, share in parts(self.at):
            words = w.create_pango_layout(text)
            words.set_width(int((share * wide - 6) * Pango.SCALE))
            words.set_alignment(Pango.Alignment.CENTER)
            words.set_ellipsize(Pango.EllipsizeMode.END)
            cr.move_to(left * wide + 3, bar + (high - bar - words.get_pixel_size()[1]) / 2)
            PangoCairo.show_layout(cr, words)
            cr.new_path()                       # the text leaves its place behind, which would become a line
        self._lines(cr, wide, high, bar, colour)
        return False

    def _lines(self, cr, wide, high, bar, colour):
        """The outlines, last, so that no filled area covers them. The back arrow is in the same corner in both drawings, as in the
        window itself, so it shows which way round the drawing is."""
        colour("theme_text_color", (0, 0, 0))
        cr.rectangle(0, 0, wide, high)
        cr.move_to(0, bar)
        cr.line_to(wide, bar)
        cr.move_to(bar * 0.75, bar * 0.25)
        cr.line_to(bar * 0.45, bar * 0.5)
        cr.line_to(bar * 0.75, bar * 0.75)
        for _text, left, _share in parts(self.at):
            if left > 0:
                cr.move_to(left * wide, bar)
                cr.line_to(left * wide, high)
        cr.stroke()


class LayoutPages:
    """The page for the main window."""

    def page_layout(self):
        """Two drawings to choose from. A click changes the window at once, and it stays so for every VM."""
        p = Page("Layout", "Choose where you want the lists of your VMs and their hardware. The window changes as soon as you click, for every VM.")
        scale = self.points() / 13              # 13 points is the size that the drawing was made for
        choices, first = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=2, column_spacing=12, row_spacing=6,
                                     homogeneous=True), None      # with large text, one goes below the other
        for at in PLACES:
            b = Gtk.RadioButton.new_from_widget(first)
            b.set_halign(Gtk.Align.START)
            first = first or b
            b.set_mode(False)                   # a frame that is outlined when it is chosen, instead of a dot
            b.get_style_context().add_class("choice")
            b.add(Drawing(at, scale))
            b.get_accessible().set_name("Lists away from the back arrow" if at == "far" else "Lists below the back arrow")
            b.set_active(self.cfg["lists_at"] == at)
            b.connect("toggled", lambda w, at=at: w.get_active() and self.put_lists(at))
            choices.add(b)
        p.add_row(choices)
        p.add_row(label("The first one is how virtual-virtman starts. The arrow back stays in its corner in both.", "dim-label"))
        return p

    def put_lists(self, at):
        """Put the lists at this side and remember it. at: one of PLACES."""
        self.cfg["lists_at"] = at
        self.save()
        self.arrange()
        self.fit_around()
        self.say("Layout changed")
