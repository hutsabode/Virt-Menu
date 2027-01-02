"""What a small window gives up, so that its text stays as large as the person needs it.

Text never shrinks below the chosen size, see look.window_factor(). So in a small window there is too little room for everything, and it goes in this order, each time with a button in its place
that has words on it and brings it back with one click:

- The columns beside the page. Where only one of them fits, it is the one that the open page needs more: the categories of a computer in a remote session, otherwise the list. Their buttons are in
  the title bar.
- In a low window the many buttons below the list, and in a remote session most of those below the screen, with the drawing of the programs.

Nothing is taken away or locked. What was brought back stays until the person folds it again or the window has room for everything."""
from gi.repository import Gdk, Gtk

from .ui import GAP, Scroll, button, make_menu

ROOM = 46                   # so wide, in points of its text, the page should be at least. Columns that would leave it less fold away. 0 never folds them
LOW = 50                    # in a window that is lower than this, in points of its text, rows of buttons fold away. 0 never folds them
KEPT = 30                   # a column counts with this many characters at most, because it gets that narrow before one has to go
LIST_SHARE = 0.3            # of the height, which the list keeps when all buttons are back in a low window
SESSION = ("mesh", "meshsee", "meshterm", "meshnotes", "meshdrives")      # pages about one computer of MeshCentral, whose column has its categories


def columns_for(total, page, one):
    """How many columns fit beside the page: 2, 1 or 0. total: the width of the window. page: what the page needs. one: the width of a column."""
    return 2 if total >= page + 2 * one else 1 if total >= page + one else 0


def name_it(b, text):
    """Give a button this text, if it has another one now. GTK makes a button's text anew each time, also when it is the same, and lays the window out again for that. Each layout calls
    fit_side(), which comes here. So a window of a certain size was drawn anew a hundred times a second for ever, and all of it seemed to flash."""
    if b.get_label() != text:
        b.set_label(text)


class ToolScroll(Scroll):
    """All buttons below the list. They are as high as they need to be at their width, and scroll when there is less.

    GTK's own scrolling part asks how high the contents are where they are as narrow as possible. Then there is one button in a row instead of two, so it would take twice the height."""

    def __init__(self, inside):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER, overlay_scrolling=False)
        self.inside = inside
        self.add(inside)

    def do_get_request_mode(self):
        return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH

    def do_get_preferred_height_for_width(self, width):
        least = Gtk.ScrolledWindow.do_get_preferred_height(self)[0]
        return least, max(least, self.inside.get_preferred_height_for_width(width)[1])

    def do_get_preferred_height(self):
        return self.do_get_preferred_height_for_width(max(self.get_allocated_width(), self.get_preferred_width()[0]))


class Folding:
    """The part of the main window that folds and unfolds."""
    columns = 2                                 # how many columns fit now
    picked = None                               # which one the person wants in a narrow window: "list", "parts", "" for none, or None while they have not chosen
    low = False                                 # whether the window is too low for all buttons
    tools_open = strip_open = False             # whether the person brought back the buttons below the list, and the programs below a remote session
    folding = False                             # the two buttons in the title bar are being lit, which GTK reports as a click
    strip = None                                # the parts of the strip below a remote session, see fold_strip()

    def make_folds(self, bar):
        """The buttons in the title bar. They show in a narrow window only, in place of the one that hides the lists in a wide one."""
        self.fold_buttons = {}
        for which, tip in (("list", "Show or hide the list with its buttons (F9)"), ("parts", "Show or hide the column about what is open")):
            b = self.fold_buttons[which] = Gtk.ToggleButton(no_show_all=True, tooltip_text=tip)
            b.connect("toggled", lambda _b, w=which: self.folding or self.unfold(w))
            bar.pack_end(b)

    def make_more_tools(self):
        """The button in place of all buttons below the list."""
        b = self.more_tools = Gtk.ToggleButton(no_show_all=True, margin=GAP, margin_top=0, tooltip_text="Show or hide the buttons for everything else")
        b.get_style_context().add_class("menu-tool")
        b.connect("toggled", lambda b: self.folding or self.open_tools(b.get_active()))
        return b

    def in_session(self):
        return (self.current or "").split("|")[0] in SESSION

    def has_parts(self):
        """Whether the second column has anything for this page. The drawing of Move Programs needs all the width that there is, and it is not about the VM of that column."""
        return len(self.parts) > 0 and self.current not in ("programs", "far")

    def shows(self):
        """Which columns show now: (the list, the second one)."""
        there = self.has_parts() or self.dos_box.get_visible()
        if self.columns == 2:
            return True, there
        which = self.picked
        if which is None:
            which = "" if not self.columns else "parts" if self.in_session() or self.dos_screen() else "list"
        if which == "parts" and not there:      # the next page has no such column
            which = "list"
        return which == "list", which == "parts"

    def measure_folds(self):
        """Look how much fits into the window as it is now. It goes by the size of the text, so larger text folds earlier."""
        point = self.points() * self.dots
        # A page that has a list of its own needs the room of one more
        own = self.has_page_menu() or (self.current or "").startswith(("hardware|", "addhardware|"))
        one = self.list_width(min(self.cfg["list_chars"], KEPT))
        self.columns = columns_for(self.paned.get_allocated_width(), ROOM * point + own * one, one) if ROOM else 2
        if self.columns == 2:
            self.picked = None
        self.low = self.paned.get_allocated_height() < LOW * point
        if not self.low:
            self.tools_open = False
        if not self.small():
            self.strip_open = False

    def small(self):
        return self.low or self.columns < 2

    def unfold(self, which):
        """A click on a button in the title bar: that column comes, in the place of the other one, or goes."""
        now = self.side.get_visible() and self.shows()[which == "parts"]
        self.picked = "" if now else which
        if not now and not self.menu_toggle.get_active():
            self.menu_toggle.set_active(True)   # a page such as Move Programs had hidden all lists
        self.fit_side()

    def fold_key(self):
        """The key F9. In a narrow window it brings the column that the page needs, or takes away what is there."""
        if self.columns == 2:
            self.menu_toggle.set_active(not self.menu_toggle.get_active())
        elif self.side.get_visible():
            self.picked = ""
            self.fit_side()
        else:
            self.unfold("parts" if self.in_session() else "list")

    def open_tools(self, on):
        self.tools_open = on
        self.fit_folds()

    def parts_name(self):
        """What the button for the second column says."""
        return "Categories" if self.in_session() else "DOSBox" if self.dos_screen() else "MeshCentral" if self.listing == "mesh" else "Hardware" if self.cursor_vm() else "Details"

    def fit_folds(self):
        """Show and hide what measure_folds() and the person's clicks say. Returns whether there is any column."""
        listed, parts = self.shows()
        for w, on in ((self.list_column, listed), (self.tools_scroll, not self.low or self.tools_open or bool(self.killing)), (self.more_tools, self.low), (self.menu_toggle, self.columns == 2)):
            if w.get_visible() != on:
                w.set_visible(on)
        # When all buttons are back in a low window, a part of the height still belongs to the list, and the buttons scroll
        least = round(self.paned.get_allocated_height() * LIST_SHARE) if self.low and self.tools_open else -1
        if self.list_scroll.get_min_content_height() != least:
            self.list_scroll.set_min_content_height(least)
        here = self.menu_toggle.get_active()
        side = here and (listed or parts) and not self.full
        if self.side.get_visible() != side:
            self.side.set_visible(side)
        self.folding = True                     # so that lighting a button is not taken for a click
        for which, name, lit, there in (("list", "Computers" if self.listing == "mesh" else "VMs", listed, True), ("parts", self.parts_name(), parts, self.has_parts() or self.dos_box.get_visible())):
            b = self.fold_buttons[which]
            name_it(b, name)
            b.set_active(here and lit)
            b.set_visible(self.columns < 2 and there)
        name_it(self.more_tools, "Fewer buttons  ▴" if self.tools_open else "All buttons  ▾")
        self.more_tools.set_active(self.tools_open)
        self.folding = False
        self.fold_strip()
        return listed or parts

    # -- below the screen of a remote session ---------------------------------

    def fold_strip_of(self, buttons, kept, reports):
        """A session made its row of buttons. kept: how many of them always stay, from the left. The others go into a menu in a small window, which presses them, so that they do the same as before.
        reports: Debug report and Copy report. They show while the programs are folded, which have those buttons, too. A report is wanted when something is wrong, and nobody should have to look for it then."""
        acts = buttons.get_children()[kept:]
        more = button("Files, power and more  ▾", lambda: make_menu([(b.get_label(), b.clicked) for b in acts], more).popup_at_widget(more, Gdk.Gravity.NORTH_WEST, Gdk.Gravity.SOUTH_WEST, None), tip="Everything else that MeshCentral can do with this computer")
        programs = Gtk.ToggleButton(label="Programs", tooltip_text="Show or hide the programs, to move them to that computer")

        def turn(b):
            if not self.folding:
                self.strip_open = b.get_active()
                self.fold_strip()
        programs.connect("toggled", turn)
        for b in (more, programs, *reports):
            buttons.pack_start(b, False, False, 0)
        self.strip = acts, more, programs, reports

    def fold_strip(self):
        """Fit them to the window. The screen of that computer gets the height."""
        if not self.session_strip or not self.strip:
            return
        (acts, more, programs, reports), small = self.strip, self.small()
        drawing = self.session_strip.get_children()[1:]
        for w, on in (*((b, not small) for b in acts), (more, small), (programs, small and bool(drawing)), *((b, small and bool(drawing) and not self.strip_open) for b in reports), *((w, not small or self.strip_open) for w in drawing)):
            if w.get_visible() != on:
                w.set_visible(on)
        before, self.folding = self.folding, True
        programs.set_active(self.strip_open)
        self.folding = before
