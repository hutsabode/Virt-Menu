"""Small GTK building blocks shared by every page."""
import math
import weakref
import xml.etree.ElementTree as ET

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("GtkSource", "4")
from gi.repository import Gdk, GLib, GObject, Gtk, GtkSource, Pango  # noqa: E402

# One look for all lists. The frame around them is in look.frames().
SIDE, ABOVE = 10, 5         # the space in a line: left and right of its contents, above and below them
FREE = 6                    # above the first line and below the last one, so that the shadow of the edge falls there and not on the words


def monitors(display):
    """All monitors of this computer, in the order in which the desktop counts them."""
    return [display.get_monitor(i) for i in range(display.get_n_monitors())]


def on_a_monitor(display, x, y):
    """Whether this place of the desktop is on one of this computer's monitors, and not beside all of them."""
    return any(g.x <= x < g.x + g.width and g.y <= y < g.y + g.height for g in (m.get_geometry() for m in monitors(display)))


def point_with(widget, name):
    """Give the mouse this pointer while it is over a widget that has a window of its own and is shown. name: as CSS calls it, such as "grab"."""
    window = widget.get_window()
    if window:
        window.set_cursor(Gdk.Cursor.new_from_name(widget.get_display(), name))


def only_scrolls(w):
    """The wheel passes this widget by and scrolls the page. GTK lets it change every list, number and slider that comes under the pointer while a page scrolls, without a click. Nobody
    notices: that is how a screen that nobody had picked came to a monitor, and in a VM's settings it could change its memory or its disk."""
    def scrolled(w, _e):
        w.stop_emission_by_name("scroll-event")             # before GTK's own answer to it. False then hands the event on to what is around it, up to the page
        return False
    w.connect("scroll-event", scrolled)


def _appears(w, *_):
    if isinstance(w, (Gtk.ComboBox, Gtk.SpinButton, Gtk.Scale)) and not getattr(w, "only_scrolls", False):
        w.only_scrolls = True
        only_scrolls(w)
    return True                                 # stay for the next one


# For all of them in the whole program, those of later pages and dialogs, too. Each one would have to remember it otherwise, and one that forgets is found only by the damage
if Gdk.Display.get_default():                   # without a display, as in the tests, GTK has no signals yet to hook on to, and no wheel either
    GObject.signal_list_names(Gtk.Widget)       # it names them only when the class is used for the first time
    GObject.add_emission_hook(Gtk.Widget, "map", _appears)


def label(text, *classes, **kw):
    """A text that wraps. classes: names from the style sheet, such as "caution"; empty ones are skipped. Lines stay under 90 letters, because
    longer ones are hard to read."""
    w = Gtk.Label(label=text, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, **kw)
    w.set_max_width_chars(90)
    for c in filter(None, classes):
        w.get_style_context().add_class(c)
    return w


def button(text, fn, *classes, tip=None):
    """A button that calls fn without arguments, so that callers need no GTK details."""
    b = Gtk.Button(label=text)

    def clicked(*_):
        if b.get_style_context().has_class("suggested-action"):     # it saves or uses what was typed, see Trail.loses_typing()
            b.get_toplevel().typed = False
        fn()
    b.connect("clicked", clicked)
    for c in classes:
        b.get_style_context().add_class(c)
    if tip:
        b.set_tooltip_text(tip)
    return b


class Row(Gtk.Box):
    """Things beside each other. Where they do not fit, those at the end go to further lines below, as words in a text do. Every page shows in the
    left window, which has one fixed size, and a plain row that is too wide for it would be cut off at the edge."""

    def _kids(self):
        return [w for w in self.get_children() if w.get_visible()]

    def _whole(self):
        """The width from which on everything fits on one line."""
        return Gtk.Box.do_get_preferred_width(self)[0]

    def _lines(self, width):
        """Share the widgets out among lines of this width: [(height, [(widget, x, width)])]."""
        lines, x, gap = [[]], 0, self.get_spacing()
        for w in self._kids():
            least, wish = w.get_preferred_width()
            wide = min(max(least, min(wish, width)), max(width, least))
            if lines[-1] and x + wide > width:
                lines.append([])
                x = 0
            lines[-1].append((w, x, wide))
            x += wide + gap
        return [(max((w.get_preferred_height_for_width(wide)[1] for w, _x, wide in line), default=0), line) for line in lines]

    # What GTK asks and tells a widget while it lays out the window.

    def do_get_request_mode(self):
        return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH

    def do_get_preferred_width(self):
        """At least as wide as the widest thing in it, and at best all of them on one line."""
        return max((w.get_preferred_width()[0] for w in self._kids()), default=0), Gtk.Box.do_get_preferred_width(self)[1]

    def do_get_preferred_width_for_height(self, _height):
        """GTK asks this way round where something on the page has a height of its own. An ordinary box would then insist on one line."""
        return self.do_get_preferred_width()

    def do_get_preferred_height_for_width(self, width):
        if width >= self._whole():
            return Gtk.Box.do_get_preferred_height_for_width(self, width)
        lines = self._lines(width)
        high = sum(h for h, _line in lines) + self.get_spacing() * (len(lines) - 1)
        return high, high

    def do_size_allocate(self, a):
        """One line is what an ordinary box does. Only for more of them the places are worked out here."""
        if a.width >= self._whole():
            Gtk.Box.do_size_allocate(self, a)
            return
        self.set_allocation(a)
        y = a.y
        for high, line in self._lines(a.width):
            for w, x, wide in line:
                at = Gdk.Rectangle()
                at.x, at.y, at.width, at.height = a.x + x, y, wide, high
                w.size_allocate(at)
            y += high + self.get_spacing()


class Scroll(Gtk.ScrolledWindow):
    """A part of the window that scrolls. When it goes, what is inside goes too. Use this one everywhere instead of GTK's own.

    GTK 3 does not do that by itself: to scroll, it wraps the contents in one more widget, a viewport, and when the scrolling part is destroyed it
    takes the contents out of that and leaves them alone. Nothing in them ever hears "destroy". So their timers went on for ever, and where a widget
    and a function knew each other, a whole page stayed in memory at every visit."""

    def __init__(self, **how):
        super().__init__(**how)
        self.connect("destroy", Scroll._empty)

    @staticmethod
    def _empty(scroll):
        """Runs just before GTK takes it apart, while the contents can still be found."""
        inside = scroll.get_child()
        if isinstance(inside, Gtk.Viewport):    # a list, a text or a terminal can scroll without one, and GTK does destroy those
            inside = inside.get_child()
            if inside:
                inside.destroy()


def slim(w):
    """Let the widgets of a finished page get narrower than they would like, so that the page fits into the left window. With enough room they keep
    their usual width. Texts beside a tick box wrap, fields get shorter, and long choices end in dots."""
    if isinstance(w, Gtk.CheckButton) and isinstance(w.get_child(), Gtk.Label):
        w.get_child().set_line_wrap(True)
        w.get_child().set_xalign(0)
    elif isinstance(w, Gtk.Button) and isinstance(w.get_child(), Gtk.Label) and len(w.get_label() or "") > 24:
        w.get_child().set_line_wrap(True)       # a short one stays on one line, or a row of buttons would get uneven
    elif isinstance(w, Gtk.Expander) and isinstance(w.get_label_widget(), Gtk.Label):
        w.get_label_widget().set_line_wrap(True)
    elif isinstance(w, Gtk.Entry) and not isinstance(w, Gtk.SpinButton) and w.get_width_chars() > 16:
        if w.get_max_width_chars() < 0:
            w.set_max_width_chars(w.get_width_chars())
        w.set_width_chars(16)
    elif isinstance(w, Gtk.ComboBox):
        for cell in w.get_cells():
            if isinstance(cell, Gtk.CellRendererText) and cell.get_property("ellipsize") != Pango.EllipsizeMode.NONE:
                cell.set_property("width-chars", min(cell.get_property("width-chars"), 16))
    if isinstance(w, Gtk.Container):
        w.forall(slim)


def row(*widgets, spacing=8):
    b = Row(spacing=spacing)
    for w in widgets:
        b.pack_start(w, False, False, 0)
    return b


def narrow(w):
    """Let a row of buttons get narrower than it is. It then scrolls sideways, instead of making the whole window wider for everyone."""
    out = Scroll(vscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_width=True)
    out.add(w)
    return out


def roomy(w):
    """Keep a whole page inside the room that the left window has for it. A page that needs more scrolls, in both directions if it has to. Without
    this, one page with a wide row would make the program's window larger, on a small monitor even larger than that."""
    out = Scroll(hexpand=True, vexpand=True)
    out.add(w)
    return out


def clear(box):
    for c in box.get_children():
        c.destroy()


class Page(Scroll):
    """A scrolling page with a heading. Add content with add_row()."""

    def __init__(self, title, intro=""):
        """A page that scrolls, with its title and an introduction on top."""
        super().__init__(hscrollbar_policy=Gtk.PolicyType.AUTOMATIC)
        self.title = title
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, margin=28)
        self.add(self.box)
        self.box.pack_start(label(title, "page-title"), False, False, 0)
        if intro:
            self.box.pack_start(label(intro), False, False, 0)

    def add_row(self, w, expand=False):
        self.box.pack_start(w, expand, expand, 0)
        return w

    def heading(self, text):
        return self.add_row(label(text, "section"))


class XmlPage(Gtk.Box):
    """An editor that gets all the space. Buttons, problems and notes are in a few lines below it."""

    def __init__(self, editor):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, margin=6)
        self.pack_start(editor, True, True, 0)
        self.after_show = [editor.view.grab_focus]


class Form(Gtk.Grid):
    """Label and control pairs. Read answers with form['key']."""

    def __init__(self):
        super().__init__(row_spacing=10, column_spacing=16)
        self.fields, self.rows, self.n = {}, {}, 0

    def _add(self, key, text, w, hint):
        """Put one field in the form, with its name on the left and a hint below. The parts are kept together, so that a whole row can be hidden."""
        lab = Gtk.Label(label=text, xalign=1, yalign=0.5, wrap=True, justify=Gtk.Justification.RIGHT)
        lab.set_mnemonic_widget(w)
        self.attach(lab, 0, self.n, 1, 1)
        self.attach(w, 1, self.n, 1, 1)
        parts = [lab, w]
        if hint:
            h = label(hint, "dim-label")
            self.attach(h, 1, self.n + 1, 1, 1)
            parts.append(h)
        self.rows[key] = parts
        self.n += 2
        return w

    def entry(self, key, text, value="", hint="", secret=False, width=36):
        w = Gtk.Entry(text=str(value or ""), width_chars=width, visibility=not secret, hexpand=False,
                      halign=Gtk.Align.START)
        self.fields[key] = w.get_text
        return self._add(key, text, w, hint)

    def spin(self, key, text, value, low, high, step=1, hint=""):
        """A field for a whole number between low and high."""
        w = Gtk.SpinButton.new_with_range(low, high, step)
        w.set_value(float(value))
        w.set_halign(Gtk.Align.START)
        self.fields[key] = w.get_value_as_int
        return self._add(key, text, w, hint)

    def check(self, key, text, value=False, hint=""):
        w = Gtk.CheckButton(label=text, active=bool(value))
        self.fields[key] = w.get_active
        return self._add(key, "", w, hint)

    def combo(self, key, text, choices, value=None, hint="", free=False):
        """choices: strings or (value, label) pairs. free also accepts typing."""
        pairs = [c if isinstance(c, tuple) else (c, c or "Default") for c in choices]
        if value is not None and value not in [p[0] for p in pairs] and not free:
            pairs.append((value, value or "Default"))
        w = Gtk.ComboBoxText.new_with_entry() if free else Gtk.ComboBoxText()
        for v, t in pairs:
            w.append(str(v), str(t))
        w.set_halign(Gtk.Align.START)
        if free:
            w.get_child().set_width_chars(36)
            w.get_child().set_text(str(value or ""))
            self.fields[key] = lambda: next((v for v, t in pairs if t == w.get_active_text()),
                                            (w.get_active_text() or "").strip())
        else:
            w.set_active_id(str(value) if value is not None else str(pairs[0][0]) if pairs else None)
            self.fields[key] = lambda: w.get_active_id() or ""
            for cell in w.get_cells():
                cell.set_property("ellipsize", Pango.EllipsizeMode.END)
                cell.set_property("max-width-chars", 60)
                cell.set_property("width-chars", min(60, max([len(str(t)) for _, t in pairs] or [8])))
        return self._add(key, text, w, hint)

    def options(self, key, text, rows=(), value=None, unit="", factor=1, low=1, high=65536):
        """A list of possibilities to pick one from, see Options."""
        w = Options(rows, value, unit, factor, low, high)
        self.fields[key] = w.get
        w = self._add(key, text, w, "")
        self.rows[key][0].set_yalign(0)
        self.rows[key][0].set_margin_top(4)
        return w

    def path(self, key, text, value="", hint="", browse=True, folder=False):
        """A path entry; the browse button is for files on this computer."""
        box = Row(spacing=6)
        e = Gtk.Entry(text=value or "", width_chars=44)
        box.pack_start(e, False, False, 0)

        def pick():
            act = Gtk.FileChooserAction.SELECT_FOLDER if folder else Gtk.FileChooserAction.OPEN
            from .cards import choose_path      # that file needs this one
            found = choose_path(text, self, action=act)
            if found is not None:
                e.set_text(found)
        if browse:
            box.pack_start(button("Browse…", pick), False, False, 0)
        self.fields[key] = e.get_text
        box.entry = e
        return self._add(key, text, box, hint)

    def drive(self, key, text, picker):
        """The list of this computer's hard drives, see pick_drive.DrivePicker."""
        self.fields[key] = picker.get
        self._add(key, text, picker, "")
        self.rows[key][0].set_yalign(0)         # beside the first line, because the list can be long
        self.rows[key][0].set_margin_top(8)
        return picker

    def show_rows(self, visible, *keys):
        for k in keys:
            for w in self.rows.get(k, ()):
                w.set_no_show_all(not visible)
                w.set_visible(visible)

    def __getitem__(self, key):
        v = self.fields[key]()
        return v.strip() if isinstance(v, str) else v

    def answers(self):
        return {k: self[k] for k in self.fields}


def round_box(cr, x, y, wide, high, r):
    """The outline of a rectangle with round corners of radius r. It only makes the path. The caller fills it, draws it or cuts off at it."""
    cr.new_sub_path()
    for cx, cy, turn in ((x + wide - r, y + r, -0.5), (x + wide - r, y + high - r, 0), (x + r, y + high - r, 0.5), (x + r, y + r, 1)):
        cr.arc(cx, cy, r, turn * math.pi, (turn + 0.5) * math.pi)
    cr.close_path()


class Sunken(Gtk.Box):
    """The frame of every list in the program: an opening cut into the panel, with the list lying a little deeper.

    What it looks like is in the style sheet, see look.frames(). This class only paints it at the right moment. GTK paints the
    shadow of a widget below its children, where a list with highlighted lines would cover it. A real edge casts its shadow on whatever
    lies in the opening, so here the edge is painted last, over the list."""

    def __init__(self, inside, name="", **kw):
        """inside: the list, or the scrolled window around it. name: what a screen reader calls the list, where no heading says it."""
        super().__init__(**kw)
        self.get_style_context().add_class("sunken")
        if name:
            inside.get_accessible().set_name(name)
        inside.set_margin_top(FREE)
        inside.set_margin_bottom(FREE)
        self.pack_start(inside, True, True, 0)

    def do_draw(self, cr):
        """From the bottom up: the slanted edge that the cutter left, the list, cut off at the round corners, and the shadow on it."""
        wide, high, look = self.get_allocated_width(), self.get_allocated_height(), self.get_style_context()
        Gtk.render_background(look, cr, 0, 0, wide, high)
        Gtk.render_frame(look, cr, 0, 0, wide, high)
        gap, line = look.get_padding(look.get_state()), look.get_border(look.get_state())
        x, y = gap.left + line.left, gap.top + line.top
        wide, high = wide - x - gap.right - line.right, high - y - gap.bottom - line.bottom
        if wide <= 0 or high <= 0:
            return False
        look.save()
        look.add_class("floor")                 # where the list lies, inside of the edge
        cr.save()
        round_box(cr, x, y, wide, high, min(look.get_property("border-radius", look.get_state()), wide / 2, high / 2))
        cr.clip()                               # GTK 3 does not cut children off at round corners by itself
        Gtk.render_background(look, cr, x, y, wide, high)
        for w in self.get_children():
            self.propagate_draw(w, cr)
        look.add_class("shadow")
        Gtk.render_background(look, cr, x, y, wide, high)
        cr.restore()
        look.restore()
        return False


class WindowFrame(Sunken):
    """The same edge around the whole area of the window where pages and displays show, so that it looks like the lists beside it."""
    AROUND = 2 * (6 + 3 + 1)                    # the pixels that it takes from the width: the panel around it, the slanted edge and the line, on both sides

    def __init__(self, inside, live):
        """live: a function that tells whether a display shows now."""
        super().__init__(inside, margin=6)
        self.inside, self.live = inside, live

    def bare(self, on):
        """In full screen nothing is around the display."""
        style = self.get_style_context()
        (style.remove_class if on else style.add_class)("sunken")
        self.set_property("margin", 0 if on else 6)
        self.inside.set_margin_top(0 if on else FREE)
        self.inside.set_margin_bottom(0 if on else FREE)

    def do_draw(self, cr):
        """A display gets the edge, but no shadow and no round corners. A shadow would change its picture, and GTK can only copy a picture from the
        graphics card straight to the window while it is cut off at nothing but straight lines. Anything else is many times slower."""
        if not self.live():
            return Sunken.do_draw(self, cr)
        wide, high, look = self.get_allocated_width(), self.get_allocated_height(), self.get_style_context()
        Gtk.render_background(look, cr, 0, 0, wide, high)
        Gtk.render_frame(look, cr, 0, 0, wide, high)
        if look.has_class("sunken"):            # the panel behind the rows of buttons, inside of the edge
            gap, line = look.get_padding(look.get_state()), look.get_border(look.get_state())
            x, y = gap.left + line.left, gap.top + line.top
            look.save()
            look.add_class("floor")
            Gtk.render_background(look, cr, x, y, max(wide - x - gap.right - line.right, 0), max(high - y - gap.bottom - line.bottom, 0))
            look.restore()
        for w in self.get_children():
            self.propagate_draw(w, cr)
        return False


def add_line(rows, inside, opens=False):
    """Add a line with this widget in it to a Gtk.ListBox, and return it. The space around it is the same in all lists. opens: a click on it
    does something."""
    inside.set_margin_start(SIDE)
    inside.set_margin_end(SIDE)
    inside.set_margin_top(ABOVE)
    inside.set_margin_bottom(ABOVE)
    w = Gtk.ListBoxRow(activatable=opens)
    w.add(inside)
    rows.add(w)
    return w


class Lines(Sunken):
    """A list in its frame, made of lines that can hold anything. A click highlights the whole line, as in every list of the program."""

    def __init__(self, mode=Gtk.SelectionMode.SINGLE, name=""):
        """mode: how many lines can be highlighted at a time. name: see Sunken. The GTK list itself is .list, for its signals and its rows."""
        self.list = Gtk.ListBox(selection_mode=mode)
        super().__init__(self.list, name)

    def line(self, inside, opens=False):
        """See add_line()."""
        return add_line(self.list, inside, opens)


def beside(framed, *buttons):
    """A list and the buttons for what is chosen in it. They stand below each other at its right, in every list of the program, so that they are
    always in the same place and close to the lines, however long the list is."""
    acts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, valign=Gtk.Align.START)
    for b in buttons:
        acts.pack_start(b, False, False, 0)
    both = Gtk.Box(spacing=8)
    both.pack_start(framed, True, True, 0)
    both.pack_start(acts, False, False, 0)
    return both


class Facts(Lines):
    """A list of (what, value, function or None, needs attention). A click on a line runs its function."""

    def __init__(self, rows=()):
        """A list of facts, one per line. Those with an action react to a click."""
        super().__init__()
        self.list.connect("row-activated", lambda _l, w: GLib.idle_add(lambda: w.act() and False))
        self.fill(rows)

    def fill(self, rows):
        """Show these rows: (what, value, action or None, True when something is wrong with it)."""
        clear(self.list)
        for what, value, act, wrong in rows:
            line = Gtk.Box(spacing=24)
            name = label(what)
            line.pack_start(name, False, False, 0)
            text = label(value, *(["caution"] if wrong else []))
            text.set_xalign(1)
            line.pack_end(text, True, True, 0)
            w = self.line(line, opens=act is not None)
            w.what, w.act, w.name = what, act, name
        self.show_all()


class Options(Gtk.Box):
    """Framed choices made of (value, label, why, recommended). With a unit, any other number can be typed as well."""

    def __init__(self, rows=(), value=None, unit="", factor=1, low=1, high=65536):
        """rows: the possibilities. value: the one that is chosen, None for none yet. unit: when given, a field for an own number comes last,
        counted in factor and kept between low and high."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.unit, self.factor, self.low, self.high = unit, factor, low, high
        self.value, self.touched, self.quiet, self.rows, self.buttons = value, value is not None, False, None, {}
        self.picked = lambda: None              # called when the person has picked something
        self.fill(rows)

    def get(self):
        return self.value if self.value is not None else ""

    def fill(self, rows):
        """Offer these. What the person chose stays, if it is still possible. Otherwise the recommended one is taken,
        and a number that is too small becomes the smallest possible one."""
        rows = list(rows)
        if rows == self.rows:
            return
        self.rows, self.quiet, self.buttons = rows, True, {}
        clear(self)
        values = [x[0] for x in rows]
        least = min(values) if self.unit and values else None
        if rows and (not self.touched or (self.value < least if least is not None else self.value not in values)):
            self.value = least if self.touched and least is not None else next((x[0] for x in rows if x[3]), values[0])
        first, grid = None, Gtk.Grid(row_spacing=8, column_spacing=8, column_homogeneous=True)
        across = 1 if len(rows) < 5 else 2
        for i, (v, text, why, best) in enumerate(rows):
            w = Gtk.RadioButton.new_from_widget(first)
            w.set_mode(False)                   # a frame that is outlined when it is chosen, instead of a dot
            w.get_style_context().add_class("choice")
            w.get_accessible().set_name(text + (", recommended" if best else ""))
            name = label("")
            name.set_markup(GLib.markup_escape_text(text) + (' ★' if best else ""))
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, valign=Gtk.Align.CENTER)
            box.add(name)
            if why:
                box.add(label(why, "dim-label"))
            w.add(box)
            w.set_size_request(260, -1)
            first = first or w
            self.buttons[v] = w
            w.connect("toggled", lambda w, v=v: w.get_active() and self._pick(v))
            grid.attach(w, i % across, i // across, 1, 1)
        self.pack_start(grid, False, False, 0)
        self.none = Gtk.RadioButton.new_from_widget(first) if first else None     # not shown: active while nothing is chosen
        if self.unit:
            self.other = Gtk.RadioButton.new_with_label_from_widget(first, "Another number:")
            low = max(self.low, (least or 0) // self.factor)
            self.spin = Gtk.SpinButton.new_with_range(low, max(low, self.high), 1)
            self.spin.set_value((self.value or 0) // self.factor)
            self.other.connect("toggled", lambda w: w.get_active() and self._pick(self.spin.get_value_as_int() * self.factor))
            self.spin.connect("value-changed", lambda _w: self.quiet or (self.other.set_active(True), self._pick(self.spin.get_value_as_int() * self.factor)))
            self.pack_start(row(self.other, self.spin, label(self.unit)), False, False, 0)
        self._show()
        for w in self.get_children():           # the whole can be hidden now and come back later
            w.show_all()

    def _show(self):
        """Mark the row that fits the value. quiet keeps this from counting as a choice of the person."""
        self.quiet = True
        w = self.buttons.get(self.value) or (self.other if self.unit and self.value is not None else self.none)
        if w:
            w.set_active(True)
        self.quiet = False

    def _pick(self, value):
        if not self.quiet:
            self.value, self.touched = value, True
            self.picked()

    def suggest(self, value):
        """Take this one, unless the person has picked something."""
        if not self.touched and value != self.value and value in self.buttons:
            self.value = value
            self._show()

    def choose(self, value):
        """Choose a value from the program. It counts as decided, so that a later suggestion does not replace it."""
        self.value, self.touched = value, True
        if self.unit:
            self.quiet = True
            self.spin.set_value(value // self.factor)
        self._show()


def vm_look(view, cell, text, chosen, running):
    """Put a text in a cell of a Gtk.TreeView with the look of a list of VMs: a running one is green and bold on a green bar for as long as it
    runs, any other one is blue. The colours are in look.sheet().

    chosen: the line is highlighted, like a cursor that stands on it. Its colours then come from the style, see watch_cursor(). running: None
    for a line that is no VM, which looks like all other text."""
    cell.set_property("cell-background-set", False)             # GTK uses the same cell for every line, so the last one's look has to go
    if running is None or chosen and not running:
        cell.set_property("text", text)
        return
    def colour(name):
        c = view.get_style_context().lookup_color(name)[1]
        return "#" + "".join(f"{round(x * 255):02x}" for x in (c.red, c.green, c.blue))
    marks = "" if chosen else f' foreground="{colour("vm_on" if running else "vm_off")}"'
    if running:
        marks += ' weight="bold"'
    cell.set_property("markup", f"<span{marks}>{GLib.markup_escape_text(text)}</span>")
    if running and not chosen:
        cell.set_property("cell-background", colour("vm_bar"))


def edit_title(view, path, col, cell, name, ended):
    """Let the person change a VM's title right in a list. Enter saves, Esc or a click elsewhere leaves it as it was. GTK itself
    would save at a click on another line, but not at one outside the list.

    name: what stands in the field first, since the line itself can say more than that. ended: a function(new title), with "" for an empty
    field and None when nothing changes. It is called exactly once, whatever ends the editing, also when the list goes away."""
    signals, over = [], []

    def end(new=None):
        if over:
            return
        over.append(True)
        for s in signals:
            cell.disconnect(s)
        cell.set_property("editable", False)    # or GTK would open the field again at the next plain click on the line
        new = None if new is None or new.strip() == name else new.strip()
        GLib.idle_add(lambda: ended(new) and False)        # the list may change then, but not while it handles the key

    def started(_cell, field, _path):
        field.set_text(name)
        field.select_region(0, -1)
        field.connect("destroy", lambda *_: end())
    signals += [cell.connect("editing-started", started), cell.connect("edited", lambda _c, _p, new: end(None if by_mouse() else new)), cell.connect("editing-canceled", lambda _c: end())]
    cell.set_property("editable", True)
    view.grab_focus()
    view.set_cursor_on_cell(path, col, cell, True)


def by_mouse():
    """Whether a line of a list was opened with the mouse and not with Enter."""
    ev = Gtk.get_current_event()
    return ev is not None and ev.type != Gdk.EventType.KEY_PRESS


def watch_cursor(view, running):
    """While the highlighted line of a Gtk.TreeView is a running VM, it gets a colour of its own instead of the desktop's: one that stands out
    from the green. So it shows at a glance that the cursor is there and that the VM runs. running: a function(row) that says whether it does.

    A cell can't have its own background in the highlighted line, so the whole tree changes its class, and the style sheet does the rest."""
    def look(*_):
        model, it = view.get_selection().get_selected()
        style = view.get_style_context()
        (style.add_class if it and running(model[it]) else style.remove_class)("cursor-on-running")
    view.get_selection().connect("changed", look)
    view.get_model().connect("row-changed", look)               # it was started or shut down while the cursor stood on it


class Table(Sunken):
    """A list with columns. Each row carries a payload."""

    def __init__(self, columns, rows, on_select=None, on_open=None, height=220, on_menu=None, ticks=None, running=None, on_name=None):
        """ticks: {column: function(payload, on)} for columns of tick boxes. Their cells are "1", "0", or "" for no box.
        running: for a list of VMs, a function(payload) that says whether that one runs, or None when it is no VM yet. See vm_look().
        on_name: a function(payload, place) for a double click on a line's name, the first column. place is what edit_title() needs first."""
        scroll = Scroll(min_content_height=height)
        super().__init__(scroll)
        ticks, boxes, self.running = ticks or {}, [], running
        self.store = Gtk.ListStore(*([str] * len(columns)), object)
        self.n = len(columns)
        self.view = Gtk.TreeView(model=self.store)
        for i, c in enumerate(columns):
            if i in ticks:
                cell = Gtk.CellRendererToggle(activatable=True, xalign=0, xpad=SIDE, ypad=ABOVE)
                col = Gtk.TreeViewColumn(c, cell)
                col.set_cell_data_func(cell, lambda _c, cell, model, it, i: (cell.set_property("visible", model[it][i] != ""), cell.set_active(model[it][i] == "1"), running and self._bar(cell, model[it][self.n])), i)
                cell.connect("toggled", lambda _c, path, i=i: self.store[path][i] and ticks[i](self.store[path][self.n], self.store[path][i] != "1"))
                if running:                     # a line without a box, such as this computer's, is not drawn there, and its green bar would end before it
                    rest = Gtk.CellRendererText()
                    col.pack_start(rest, True)
                    col.set_cell_data_func(rest, lambda _c, cell, model, it, _d: vm_look(self.view, cell, "", self.view.get_selection().iter_is_selected(it), running(model[it][self.n])))
                boxes.append(col)
            else:
                cell = Gtk.CellRendererText(xpad=SIDE, ypad=ABOVE)
                col = Gtk.TreeViewColumn(c, cell, text=i)
                if running:
                    col.set_cell_data_func(cell, lambda _c, cell, model, it, i: vm_look(
                        self.view, cell, model[it][i], self.view.get_selection().iter_is_selected(it), running(model[it][self.n])), i)
            col.set_resizable(True)
            col.set_sort_column_id(i)
            self.view.append_column(col)
        scroll.add(self.view)
        if running:
            watch_cursor(self.view, lambda row: running(row[self.n]))
        self.fill(rows)
        if on_select:
            self.view.get_selection().connect("changed", lambda *_: on_select(self.selected))
        if on_open:
            def opened(view, path, col):
                if on_name and col is view.get_column(0) and by_mouse():
                    on_name(self.selected, (view, path, col, col.get_cells()[0]))
                elif col not in boxes:
                    on_open(self.selected)
            self.view.connect("row-activated", opened)

        if on_menu:
            def clicked(view, ev):
                at = view.get_path_at_pos(int(ev.x), int(ev.y)) if ev.button == 3 else None
                if not at:
                    return False
                view.get_selection().select_path(at[0])
                on_menu(self.selected, ev, view)
                return True
            self.view.connect("button-press-event", clicked)

    def _bar(self, cell, payload):
        """The green bar of a running VM goes through the tick boxes, too, see vm_look()."""
        cell.set_property("cell-background-set", False)
        if self.running(payload):
            cell.set_property("cell-background-rgba", self.view.get_style_context().lookup_color("vm_bar")[1])

    def fill(self, rows):
        self.store.clear()
        for cells, payload in rows:
            self.store.append([str(c) for c in cells] + [payload])

    @property
    def selected(self):
        model, it = self.view.get_selection().get_selected()
        return model[it][self.n] if it else None

    def select(self, index):
        self.view.get_selection().select_path(index)


class XmlEditor(Gtk.Box):
    """A text editor for XML: colours, undo, find and replace. save=None makes it read-only.

    The text comes first. Everything else is below it: find, buttons, and notes, which are (text, class) pairs.
    extra holds more buttons for the row.
    """
    look = {"font": "Monospace 11", "wrap": False}      # shared by all editors; the app keeps it between runs
    remember = staticmethod(lambda: None)               # called when look changes
    extra, dark, open = 0, False, weakref.WeakSet()     # points on top of the chosen font, the theme, and the editors there are

    def __init__(self, xml, save, notes=(), extra=()):
        """xml: the text. save: called with the new text, None when it can only be read. notes, extra: what else belongs to the editor."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        XmlEditor.open.add(self)
        self.original, self.save, self.window = pretty(xml), save, None
        self.buf = GtkSource.Buffer(language=GtkSource.LanguageManager.get_default().get_language("xml"))
        self.buf.begin_not_undoable_action()
        self.buf.set_text(self.original)
        self.buf.end_not_undoable_action()
        self.buf.place_cursor(self.buf.get_start_iter())
        self.view = GtkSource.View(buffer=self.buf, show_line_numbers=True, auto_indent=True, tab_width=2, monospace=True,
                                   insert_spaces_instead_of_tabs=True, highlight_current_line=True,
                                   editable=save is not None, left_margin=6)
        self.font = Gtk.CssProvider()
        self.view.get_style_context().add_provider(self.font, Gtk.STYLE_PROVIDER_PRIORITY_USER)
        # everything sits in one box, so that it can move to a window of its own
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.pack_start(self.body, True, True, 0)
        sw = Scroll(min_content_height=160, shadow_type=Gtk.ShadowType.IN)
        sw.add(self.view)
        self.body.pack_start(sw, True, True, 0)
        self._find_bar()
        tools = self._tools()
        self.body.pack_start(narrow(tools), False, False, 0)
        if save:
            self.problem = label("", "bad", no_show_all=True)
            self.body.pack_start(self.problem, False, False, 0)
            self.save_button = button("Save XML", lambda: save(self.text), "suggested-action", tip="Ctrl+S")
            self.undo_button = button("Undo all changes", lambda: self._put(self.original))
            for i, b in enumerate((self.save_button, self.undo_button)):
                tools.pack_start(b, False, False, 0)
                tools.reorder_child(b, i)
            self.buf.connect("changed", lambda *_: self.check())
            self.check()
        for b in extra:
            tools.pack_start(b, False, False, 0)
        for text, kind in notes:
            self.body.pack_start(label(text, kind), False, False, 0)
        self.body.connect("key-press-event", self._key)
        self.connect("destroy", lambda *_: self.window and self.window.destroy())
        self.dress()

    # -- the tool row ----------------------------------------------------

    def _tools(self):
        """The bar with the menus. What changes the text is left out when it can only be read."""
        def act(signal):
            return lambda: (self.view.grab_focus(), self.view.emit(signal))

        edit = [("Copy\tCtrl+C", act("copy-clipboard")),
                ("Select all\tCtrl+A", lambda: self.buf.select_range(*self.buf.get_bounds())),
                ("Go to line…\tCtrl+G", self.ask_line)]
        if self.save:
            edit = [("Undo\tCtrl+Z", act("undo")), ("Redo\tCtrl+Shift+Z", act("redo")), None,
                    ("Cut\tCtrl+X", act("cut-clipboard")), edit[0], ("Paste\tCtrl+V", act("paste-clipboard")), None,
                    *edit[1:], None, ("Tidy the indentation", self.tidy)]
        tools = row(menu_button("Edit", edit), button("Find" + (" and replace" if self.save else ""), self.find, tip="Ctrl+F"),
                    menu_button("View", [("Larger text\tCtrl++", lambda: self.zoom(1)),
                                         ("Smaller text\tCtrl+-", lambda: self.zoom(-1)),
                                         ("Font…", self.ask_font), None,
                                         ("Wrap long lines on or off", self.toggle_wrap)]))
        self.pop = button("Open in a window", self.toggle_window)
        tools.pack_start(self.pop, False, False, 0)
        return tools

    def dress(self):
        """Give the editor its colours, font and wrapping. The program's own larger text is added to the chosen font size, so that both work
        together."""
        scheme = GtkSource.StyleSchemeManager.get_default().get_scheme("virtmenu-dark" if self.dark else "virtmenu-light")
        if scheme:
            self.buf.set_style_scheme(scheme)
        d = Pango.FontDescription(self.look["font"])
        family = (d.get_family() or "Monospace").replace('"', "")
        self.font.load_from_data(f'textview {{ font: {max(d.get_size() / Pango.SCALE + self.extra, 6):.1f}pt "{family}"; }}'.encode())
        self.view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR if self.look["wrap"] else Gtk.WrapMode.NONE)

    def _restyle(self, **look):
        self.look.update(look)
        self.dress()
        self.remember()

    def zoom(self, step):
        d = Pango.FontDescription(self.look["font"])
        d.set_size(min(max(d.get_size() // Pango.SCALE + step, 6), 40) * Pango.SCALE)
        self._restyle(font=d.to_string())

    def ask_font(self):
        """Let the person choose the editor's font. It is kept for all editors."""
        from .cards import ask_card             # that file needs this one
        dlg, fonts = ask_card("Editor font", self.body), Gtk.FontChooserWidget(font=self.look["font"], vexpand=True)
        dlg.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Choose", Gtk.ResponseType.OK)
        dlg.get_content_area().add(fonts)
        dlg.show_all()
        if dlg.run() == Gtk.ResponseType.OK:
            self._restyle(font=fonts.get_font())
        dlg.destroy()

    def toggle_wrap(self):
        self._restyle(wrap=not self.look["wrap"])

    def ask_line(self):
        """Ask for a line number and go there."""
        from .cards import ask_card             # that file needs this one
        dlg = ask_card("Go to line", self.body)
        dlg.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Go", Gtk.ResponseType.OK)
        dlg.set_default_response(Gtk.ResponseType.OK)
        spin = Gtk.SpinButton.new_with_range(1, self.buf.get_line_count(), 1)
        spin.set_activates_default(True)
        spin.set_margin_top(12)
        dlg.get_content_area().add(spin)
        dlg.show_all()
        if dlg.run() == Gtk.ResponseType.OK:
            spin.update()
            self.go_line(spin.get_value_as_int())
        dlg.destroy()

    def go_line(self, n):
        self.buf.place_cursor(self.buf.get_iter_at_line(n - 1))
        self.view.scroll_to_mark(self.buf.get_insert(), 0.1, False, 0, 0)
        self.view.grab_focus()

    def tidy(self):
        try:
            self._put(pretty(self.text))
        except ET.ParseError:                   # the message under the text already says what is wrong
            pass

    def toggle_window(self):
        """Move the editor to a large window of its own, or back into the page."""
        if self.window:
            win, self.window = self.window, None
            win.remove(self.body)
            self.pack_start(self.body, True, True, 0)
            win.destroy()
            self.pop.set_label("Open in a window")
            return
        self.window = Gtk.Window(title="XML editor", transient_for=self.get_toplevel(), default_width=1000,
                                 default_height=760)
        self.remove(self.body)
        self.body.set_border_width(12)
        self.window.add(self.body)
        self.window.connect("delete-event", lambda *_: self.toggle_window() or True)
        self.pop.set_label("Back into the page")
        self.window.show_all()
        self.finder.set_visible(self.finding)

    # -- find and replace ------------------------------------------------

    finding = False
    done = ""                                   # what the last "Replace all" did

    def _find_bar(self):
        """The bar for finding and replacing. It stays hidden until it is asked for, because the text should have the room."""
        self.settings = GtkSource.SearchSettings(wrap_around=True)
        self.search = GtkSource.SearchContext(buffer=self.buf, settings=self.settings, highlight=False)
        self.word, self.new = Gtk.SearchEntry(placeholder_text="Find", width_chars=26), None
        self.found = label("", "dim-label")
        self.word.connect("changed", lambda *_: self._look_for())
        self.word.connect("activate", lambda *_: self.step())
        self.word.connect("stop-search", lambda *_: self.close_find())      # Esc while typing the word
        self.search.connect("notify::occurrences-count", lambda *_: self._count())
        self.buf.connect("mark-set", lambda _b, _i, m: m.get_name() == "insert" and self.finding and self._count())
        rows = [row(self.word, button("Previous", lambda: self.step(False), tip="Shift+F3"),
                    button("Next", self.step, tip="F3"), self.found)]
        options = []
        for text, prop in (("Match case", "case-sensitive"), ("Whole words", "at-word-boundaries"),
                           ("Regular expression", "regex-enabled")):
            c = Gtk.CheckButton(label=text)
            c.connect("toggled", lambda b, name=prop: (self.settings.set_property(name, b.get_active()), self._count()))
            options.append(c)
        if self.save:
            self.new = Gtk.Entry(placeholder_text="Replace with", width_chars=26)
            self.new.connect("activate", lambda *_: self.replace())
            rows.append(row(self.new, button("Replace", self.replace), button("Replace all", self.replace_all)))
        rows.append(row(*options, button("Close", self.close_find, tip="Esc")))
        self.finder = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, no_show_all=True)
        for r in rows:
            r.show_all()
            r = narrow(r)
            r.show()
            self.finder.pack_start(r, False, False, 0)
        self.body.pack_start(self.finder, False, False, 0)

    def find(self):
        """Open the bar. A selection within one line becomes the word to look for, as in other editors."""
        self.finding = True
        self.search.set_highlight(True)
        self.finder.show()
        sel = self.buf.get_selection_bounds()
        if sel and sel[0].get_line() == sel[1].get_line():
            self.word.set_text(self.buf.get_text(*sel, True))
        self.word.grab_focus()
        self._count()

    def close_find(self):
        self.finding = False
        self.search.set_highlight(False)
        self.finder.hide()
        self.view.grab_focus()

    def _look_for(self):
        """The word changed: go to the next place from here, not from the top."""
        self.done = ""
        self.settings.set_search_text(self.word.get_text() or None)
        at = (self.buf.get_selection_bounds() or [self.buf.get_iter_at_mark(self.buf.get_insert())])[0]
        self._select(self.search.forward(at))
        self._count()

    def _select(self, match):
        """Select a place that was found and scroll to it. Returns whether there was one."""
        ok, start, end, _wrapped = match
        if ok:
            self.buf.select_range(start, end)
            self.view.scroll_to_mark(self.buf.get_insert(), 0.1, False, 0, 0)
        return ok

    def step(self, forward=True):
        at = self.buf.get_iter_at_mark(self.buf.get_insert())
        sel = self.buf.get_selection_bounds()
        self._select(self.search.forward(sel[1] if sel else at) if forward else self.search.backward(sel[0] if sel else at))
        self._count()

    def _count(self):
        """Say which of how many places this is, or what is wrong with the expression."""
        wrong = self.search.get_regex_error()
        n = self.search.get_occurrences_count()
        if wrong:
            text = "This regular expression is not complete."
        elif not self.settings.get_search_text() or n < 0:      # -1 while it is still counting
            text = ""
        else:
            sel = self.buf.get_selection_bounds()
            at = self.search.get_occurrence_position(*sel) if sel else 0
            text = f"{at} of {n}" if at > 0 else f"{n} found" if n else self.done or "Not found"
        self.found.set_text(text)

    def replace(self):
        """Replace the selected match and move on to the next one."""
        sel = self.buf.get_selection_bounds()
        if sel and self.search.get_occurrence_position(*sel) > 0:
            self._swap(lambda t: self.search.replace(*sel, t, -1))
        self.step()

    def replace_all(self):
        """Replace every place at once, and say how many there were."""
        self.done = ""
        n = self._swap(lambda t: self.search.replace_all(t, -1))
        if n is not None:
            self.done = f"{n} replaced"
            self._count()

    def _swap(self, fn):
        """Run a replacement. A mistake in the new text is shown in the bar and changes nothing."""
        try:
            return fn(self.new.get_text())
        except GLib.Error as e:                 # a bad reference in a regular expression
            self.found.set_text(e.message)
            return None

    def _key(self, _w, e):
        """The keys that work anywhere in the editor. Returns True when the key was used, so that nothing else reacts to it."""
        ctrl, name = e.state & Gdk.ModifierType.CONTROL_MASK, Gdk.keyval_name(e.keyval).lower()
        if ctrl:
            fn = {"f": self.find, "h": self.find, "g": self.ask_line, "plus": lambda: self.zoom(1),
                  "equal": lambda: self.zoom(1), "kp_add": lambda: self.zoom(1), "minus": lambda: self.zoom(-1),
                  "kp_subtract": lambda: self.zoom(-1)}.get(name)
            if name == "s" and self.save:
                def fn():
                    if self.save_button.get_sensitive():
                        self.save(self.text)
        else:
            fn = {"f3": lambda: self.step(not e.state & Gdk.ModifierType.SHIFT_MASK)}.get(name)
            if name == "escape" and self.finding:
                fn = self.close_find
        if fn:
            fn()
        return bool(fn)

    # -- the text --------------------------------------------------------

    @property
    def text(self):
        return self.buf.get_text(*self.buf.get_bounds(), True)

    def _put(self, text):
        self.buf.begin_user_action()            # one step for Undo
        self.buf.set_text(text)
        self.buf.end_user_action()

    def check(self):
        """See whether the text is complete XML and differs from the saved one. Only then can it be saved."""
        text, wrong = self.text, ""
        try:
            ET.fromstring(text)
        except ET.ParseError as e:
            wrong = f"Line {e.position[0]}: {str(e).split(':')[0]}"
        changed = text != self.original
        self.problem.set_text(wrong)
        self.problem.set_visible(bool(wrong))
        self.save_button.set_sensitive(changed and not wrong)
        self.undo_button.set_sensitive(changed)


def pretty(xml):
    """Even indentation, whatever libvirt or an earlier edit left behind."""
    root = ET.fromstring(xml)
    ET.indent(root)
    return ET.tostring(root, encoding="unicode") + "\n"


def make_menu(items, widget=None):
    """A menu with these entries: (label, function), or (label, function, whether it can be chosen now), or None for a line in between.
    widget: what the menu belongs to. It lives as long as that, so nobody has to keep it."""
    m = Gtk.Menu()
    for it in items:
        w = Gtk.SeparatorMenuItem() if it is None else Gtk.MenuItem(label=it[0], sensitive=it[2] if len(it) > 2 else True)
        if it:
            w.connect("activate", lambda _w, fn=it[1]: fn())
        m.append(w)
    m.show_all()
    if widget:
        m.attach_to_widget(widget)
    return m


def open_menu(m, event, widget=None, rect=None):
    """Open a menu at the mouse, or, when a key asked for it and there is no event of the mouse, below rect in the list widget."""
    if event is not None:
        m.popup_at_pointer(event)
    else:
        m.popup_at_rect(widget.get_bin_window(), rect, Gdk.Gravity.SOUTH_WEST, Gdk.Gravity.NORTH_WEST, None)


def menu_button(text, items, *classes):
    """A button that opens a menu. items: see make_menu()."""
    b = Gtk.MenuButton(label=text)
    b.set_popup(make_menu(items))
    for c in classes:
        b.get_style_context().add_class(c)
    return b
