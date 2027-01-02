"""The DOSBox machines in the second column, and the buttons Edit and Edit File below them.

They are not among the VMs, because a mass import can make hundreds of them, among which the VMs would be lost. The button DOSBox leads to them. While one of the pages about DOSBox is open, the
second column has their names in place of the hardware of a VM. A click shows the screen of a machine, a double click or Enter runs it, Edit opens its settings, and Edit File its whole
settings file."""
from gi.repository import Gdk, GLib, Gtk

from .ui import Scroll, Sunken

PAGES = ("dos", "dosset", "dosconf", "newdos", "dosmass")       # the DOSBox screen. The page that asks where DOSBox is belongs to Computer
WAIT = 300                                      # milliseconds until a click shows a screen, because it can be the first one of a double click, or the arrow keys can go on


class DosList:
    """A part of the menu, see menu.Menu."""
    dos_at = ""                                 # the uuid of the machine that is marked in the list
    dos_shown = None                            # the page for which the mark was last put, so that a mark of the person stays while that page is open
    dos_soon = 0                                # the timer until the marked one shows

    def make_dos_list(self, lean_tree, gap):
        """The list with its button, for the second column. lean_tree, gap: from menu.py, which needs this file itself."""
        self.dos_store = Gtk.ListStore(str, str, str)       # id, name, icon, like the other lists of the menu
        tree = self.dos_tree = lean_tree(self.dos_store)
        tree.get_accessible().set_name("The DOSBox machines")
        tree.get_style_context().add_class("vm-list")       # as close together as the lines of the list beside it
        tree.get_selection().connect("changed", self._dos_marked)
        tree.connect("row-activated", lambda _t, path, _c: self.dos_run(self.dos_store[path][0]))
        tree.connect("button-press-event", self._dos_clicked)
        tree.connect("popup-menu", self._dos_menu_key)
        scroll = Scroll(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
        scroll.add(tree)
        self.dos_box = Sunken(scroll, margin=gap)
        # Two in a row, and one below the other in a very narrow column, like the buttons under the VMs
        self.dos_edit = Gtk.FlowBox(homogeneous=True, min_children_per_line=1, max_children_per_line=2, row_spacing=4, column_spacing=4, selection_mode=Gtk.SelectionMode.NONE, margin=gap, margin_top=0)
        for text, page, tip in (("Edit", "dosset", "Opens the settings of the marked DOSBox machine: its program, drives, memory, speed and sound"),
                                ("Edit File", "dosconf", "Opens the whole settings file of the marked DOSBox machine, with everything that DOSBox knows")):
            b = Gtk.Button(label=text, tooltip_text=tip)
            b.get_style_context().add_class("menu-tool")
            b.connect("clicked", lambda _b, page=page: self.dos_edit_marked(page))
            place = Gtk.FlowBoxChild(can_focus=False)       # the Tab key goes to the button itself, not to the place around it, too
            place.add(b)
            self.dos_edit.add(place)
        for w in (self.dos_box, self.dos_edit):
            w.show_all()
            w.set_no_show_all(True)             # fill_dos_list() decides
            w.hide()
        return self.dos_box, self.dos_edit

    def dos_screen(self):
        """Whether the second column has the DOSBox machines now. Not when a click in the first one has chosen something else meanwhile."""
        return (self.current or "").split("|")[0] in PAGES and self.pointed not in self.nodes

    def dos_marked(self):
        """The id of the marked machine, such as for Launch and Shut down, or None."""
        return f"dos|{self.dos_at}" if self.dos_screen() and self.dos_machine(self.dos_at)[0] else None

    def fill_dos_list(self):
        """Show the list, or hide it, and bring it in line with the machines there are."""
        on = self.dos_screen()
        self.dos_box.set_visible(on)
        self.dos_edit.set_visible(on)
        if not on:
            self.dos_shown = None
            return
        want = [list(x) for x in self.dos_rows()]
        if [x[0] for x in want] == [r[0] for r in self.dos_store]:
            for r, x in zip(self.dos_store, want, strict=True):     # only names or states changed: the list stays where the person has scrolled it
                if list(r) != x:
                    r[1], r[2] = x[1:]
            again = False
        else:
            before, self._quiet = self._quiet, True
            self.dos_store.clear()
            for x in want:
                self.dos_store.append(x)
            self._quiet, again = before, True
        kind, *args = self.current.split("|")
        if self.current != self.dos_shown:
            self.dos_shown = self.current
            if kind in ("dos", "dosset", "dosconf") and args[0] != self.dos_at:
                self.dos_at, again = args[0], True
        # The list can have been filled anew, or be shown for the first time
        if again or not self.dos_tree.get_selection().get_selected()[1]:
            self._mark_dos()

    def _mark_dos(self):
        """Put the mark on the machine that has it, and scroll there if it is out of sight."""
        path = next((r.path for r in self.dos_store if r[0] == f"dos|{self.dos_at}"), None)
        before, self._quiet = self._quiet, True
        if path is None:
            self.dos_tree.get_selection().unselect_all()
        else:
            self.dos_tree.set_cursor(path, None, False)         # the arrow keys go on from there, too
            GLib.idle_add(lambda: self.dos_tree.scroll_to_cell(path, None, False, 0, 0) and False)       # after the list has its size
        self._quiet = before

    def _dos_marked(self, sel):
        """Another line was marked, with a click or the arrow keys. Its screen shows after a moment, and nothing is started."""
        model, it = sel.get_selected()
        if not it or self._quiet:
            return
        self.dos_at = model[it][0].split("|")[1]
        self._dos_later()

    def _dos_later(self):
        self._dos_not_yet()

        def now():
            self.dos_soon = 0
            node = self.dos_marked()
            if node and node != self.current:
                self.show_main(node)
                if self.current != node:        # the person wants to stay on a page with changes, so the mark goes back to what that is about
                    self.dos_shown = None
                    self.fill_dos_list()
            return False
        self.dos_soon = GLib.timeout_add(WAIT, now)

    def _dos_not_yet(self):
        if self.dos_soon:
            GLib.source_remove(self.dos_soon)
            self.dos_soon = 0

    def dos_run(self, node):
        """A double click or Enter: the machine runs, in place of another one that does. One that runs already is only shown."""
        self._dos_not_yet()
        GLib.idle_add(lambda: self.dos_start(node.split("|")[1]) and False)      # not while the list handles the click

    def dos_edit_marked(self, page):
        """The buttons Edit and Edit File. page: "dosset" for the settings of the marked machine, or "dosconf" for its whole dosbox.conf. They are apart because that file looks the
        same for most games: what they start and their drives are not in it."""
        self._dos_not_yet()
        node = self.dos_marked()
        if node:
            self.go(node.replace("dos|", f"{page}|", 1))
        else:
            self.say("Click a DOSBox machine in the list first. Then Edit opens its settings, and Edit File its whole settings file.")

    def _dos_clicked(self, tree, ev):
        """The left button on the line that is marked already: its screen comes back from another page, such as from Edit. The right button opens the machine's menu."""
        at = tree.get_path_at_pos(int(ev.x), int(ev.y)) if ev.type == Gdk.EventType.BUTTON_PRESS and ev.window == tree.get_bin_window() else None
        if not at or ev.button not in (1, 3):
            return False
        node = self.dos_store[at[0]][0]
        if ev.button == 1:
            if node == self.dos_marked():
                self._dos_later()
            return False
        self.dos_at = node.split("|")[1]        # so that it is clear which one is meant, without opening it
        self._mark_dos()
        self.dos_menu(self.dos_at, ev, tree)
        return True

    def _dos_menu_key(self, tree):
        """The menu key, or Shift and F10, on the marked line."""
        path = tree.get_cursor()[0]
        if path is None:
            return False
        self.dos_menu(self.dos_store[path][0].split("|")[1], widget=tree, rect=tree.get_cell_area(path, tree.names))
        return True
