"""The menu beside the page: four screens, each with a short tree of its own.

One branch at a time is open on each level, so that a tree stays short. Which one that is stays the
same when the person goes from one VM to the next.
"""
import time

from gi.repository import Gdk, GLib, Gtk, Pango

from . import core, gpu, mesh, qemu_line
from .all_off import CLEAR_TIP, KILL_TIP
from .in_vm_pages import TITLE
from .details import COMPUTERS, KINDS, kind_of
from .look import AROUND, LEAST_CHARS, PAGE, lists_width
from .ui import ABOVE, SIDE, Facts, Page, Scroll, Sunken, WindowFrame, button, by_mouse, label, roomy, vm_look, watch_cursor

AREAS = [("run", "All VMs", "The list of your VMs. The left side shows the screen of the one that you choose"),
         ("vm", "This VM", "Shows the information about the VM that you choose in the list, in place of its screen. Another click brings the screen back"),
         ("net", "Networking", "Networks, bridges and Wi-Fi for VMs"),
         ("pc", "Computer", "This computer: passthrough, storage, checks and preferences"),
         ("mesh", "MeshCentral", "The computers of your MeshCentral servers, in a list of their own")]
MESH_PAGES = ("mesh", "meshnotes", "meshes", "meshserver", "meshgroup", "newmesh", "meshsetup")       # pages that belong to that list
# Buttons below the list: (key, text, what it does in full). They stand there and not among the VMs, so that the list of All VMs has nothing but
# computers, and they stay in sight however long it gets. The texts are short because two of them share the width of one list.
TOOLS = [("create", "Create", "Create a virtual machine"),
         ("others", "Input", "Mouse and keyboard for all"),
         ("remotes", "RemoteDesktop", "Remote desktops: the connections that you have saved"),
         ("newremote", "RDP/VNC/SPICE", "Connect to RDP, VNC or SPICE"),
         ("ask", "AI", "Ask the AI, or tell it what to do. It gets the whole left side"),
         ("wall", "Arrange", "Where your monitors stand, and what each one shows"),
         ("setscreens", "Set Screens", "Put everything on the monitors as it is arranged. Once more ends it, as F11 does"),
         ("killall", "Kill All", KILL_TIP), ("clearscreens", "Clear Screens", CLEAR_TIP)]
ACTIONS = ("setscreens", "killall", "clearscreens")         # those that open no page but do something at once
# Which of them is lit on pages that have another id than the button: the pages of the grid, and a saved remote desktop.
TOOL_PAGES = {"square": "others", "edit": "others", "options": "others", "hotkey": "others", "remote": "remotes"}
STATE_ICONS = {"running": "media-playback-start-symbolic", "paused": "media-playback-pause-symbolic"}
GAP = 6                     # the panel around the buttons and the lists of the menu, in pixels
OFF_ICON = "media-playback-stop-symbolic"
# Pages that are part of a VM's hardware list, and what they are called there.
IN_LIST = {"overview": "overview", "cpu": "cpu", "memory": "memory", "firmware": "firmware", "boot": "boot", "xml": "overview"}
LIST_NODES = ("vm", "screen", "view", "clone", "move", "made", "manage")        # these lead from a VM's own screen to the list, for another VM
SHOW_NODES = (*LIST_NODES, "virtual", "picture", "share", "terminal", "bootlog", "power", "performance", "vmrdp", "invm")
SET_NODES = ("facts", "hw", "group", "more", "add", "gpu", "inside", "vmdrivers", "snapshots", "backups", "notes", "wrong", "vmdebug", *IN_LIST)
VM_NODES = (*SHOW_NODES, *SET_NODES, "own")
PC_NODES = ("home", "host", "drivers", "dosbox", "pools", "pool", "newpool", "poolxml", "problems", "connections", "prefs", "layout", "debug", "sources", "program", "awake", "images", "next")
BASIC = ("overview", "cpu", "memory", "firmware", "boot")
GPU_MENU = [("gpu-auto", "Automatic setup"), ("gpu-single", "Single GPU"), ("gpu-multi", "Multiple GPUs"), ("gpu-custom", "Choose hardware"),
            ("gpu-groups", "Devices and IOMMU groups"), ("gpu-board", "Your motherboard"), ("gpu-status", "Check this computer"), ("gpu-files", "Driver settings"),
            ("gpu-undo", "Undo passthrough")]
GROUPS = {"basics": "Its name, processor, memory and how it starts.", "pass": "Real hardware of this computer that the VM gets, and what goes with that.", "tools": "Notes on the VM, copies of it and of its state, and help."}


def area_of(node):
    """Which tree a page belongs to. A VM has two: "show" for its display, "set" for its details."""
    kind = node.split("|")[0]
    if kind in SET_NODES or kind in ("part", "configure"):
        return "set"
    if kind in SHOW_NODES:
        return "show"
    if kind in ("nets", "net", "newnet", "netxml"):
        return "net"
    return "pc" if kind in PC_NODES or kind.startswith("gpu-") else "run"


def every_row(rows):
    """All rows of a tree's store, also those in branches."""
    for r in rows:
        yield r
        yield from every_row(r.iterchildren()) if hasattr(r, "iterchildren") else ()


def split_state(text):
    """The name and the state in a line such as "debian-13  (running)", which is how each line of the list is worded: (name, state). A line without
    a state has "" for it. The last bracket counts, because a name can have brackets of its own."""
    name, gap, rest = text.rpartition("  (")
    return (name, rest[:-1]) if gap and rest.endswith(")") else (text, "")


def lean_tree(store, headed=False, tick=None, small=None):
    """A tree or list that gets along with little width, since whatever it takes is missing beside it for the VM's picture.

    store: rows of (id, text, icon name). The icons are not drawn, because the names need the room: a VM's state is there in words, and the
    names say what a device is. headed: the first line of a text is bold in every row that has an icon, as a heading for the lines below it.

    tick: a function(id, on) for the tree that can also be the list of all VMs. Its store has three more values in a row: the name, the state, and
    "1", "0" or "" for a tick box that is on, off or not there. tree.as_vms(True) turns it into a table with headings, with the box before the
    name. tree.as_vms(True, False) leaves the boxes out, for a list in which nothing can have one. tree.names is the column with the names, in either look. small: a function for the size of the smaller text in points, see room().

    Long names continue on a second line. Cutting them off would save the same room, but names of
    VMs often differ only at the end. GTK wraps the text of a cell only at a width that is given in pixels, so that width follows the
    width of the tree, also while the person drags the border."""
    tree = Gtk.TreeView(model=store, headers_visible=False, enable_search=True)
    tree.set_search_column(1)
    tree.get_style_context().add_class("menu-tree")
    text = Gtk.CellRendererText(xpad=SIDE, ypad=ABOVE, yalign=0, wrap_mode=Pango.WrapMode.WORD_CHAR, wrap_width=100)
    # A fixed column, or the longest name would decide how narrow the tree can become.
    col = Gtk.TreeViewColumn()
    col.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
    col.set_fixed_width(60)
    col.set_expand(True)
    col.pack_start(text, True)
    apart = lambda: tick is not None and state_col.get_visible()       # whether the state has a column of its own now
    if headed:
        def show(_col, cell, model, it, _data):
            first, *rest = (GLib.markup_escape_text(x) for x in model[it][1].split("\n"))
            cell.set_property("markup", "\n".join([f"<b>{first}</b>" if model[it][2] else first, *rest]))
    else:
        def running(row):
            """Whether the VM in this line runs. None for a line that is not one of a list of VMs."""
            return row[2] == STATE_ICONS["running"] if row[0].split("|")[0] in ("vm", "own", "mesh", "here", "dos") else None

        def show(_col, cell, model, it, _data):
            vm_look(tree, cell, model[it][3 if apart() else 1], tree.get_selection().iter_is_selected(it), running(model[it]))
        watch_cursor(tree, running)
    col.set_cell_data_func(text, show)
    tree.names = col
    if tick:
        # The same cells as in ui.Table, so that both lists look the same.
        box, rest, state = Gtk.CellRendererToggle(xalign=0, yalign=0, xpad=SIDE, ypad=ABOVE), Gtk.CellRendererText(), Gtk.CellRendererText(xpad=SIDE, ypad=ABOVE, yalign=0)
        box_col, state_col = Gtk.TreeViewColumn("Boot"), Gtk.TreeViewColumn("State")
        box_col.pack_start(box, False)
        box_col.pack_start(rest, True)          # a line without a box is not drawn there, and the green bar would have a hole
        state_col.pack_start(state, True)
        col.set_title("Name")

        def show_box(_col, cell, model, it, _data):
            cell.set_property("visible", model[it][5] != "")
            cell.set_active(model[it][5] == "1")
            cell.set_property("cell-background-set", False)
            if running(model[it]) and not tree.get_selection().iter_is_selected(it):
                cell.set_property("cell-background-rgba", tree.get_style_context().lookup_color("vm_bar")[1])
        box_col.set_cell_data_func(box, show_box)
        for c, cell, n in ((box_col, rest, None), (state_col, state, 4)):
            c.set_cell_data_func(cell, lambda _c, cell, model, it, n: vm_look(tree, cell, model[it][n] if n else "", tree.get_selection().iter_is_selected(it), running(model[it])), n)
        for c in (box_col, col, state_col):
            tree.append_column(c)
        for c in (box_col, state_col):
            c.set_visible(False)
        tree.set_expander_column(col)           # with several computers, the little arrow belongs to the name
        box_col.get_button().set_tooltip_text("Ticked: the VM starts when its computer starts")

        def clicked(_tree, ev):
            """A click on a box changes only that. The line is not chosen, or the VM's display would open, too."""
            at = tree.get_path_at_pos(int(ev.x), int(ev.y)) if ev.button == 1 and ev.window == tree.get_bin_window() else None
            if not at or at[1] is not box_col or store[at[0]][5] == "":
                return False
            if ev.type == Gdk.EventType.BUTTON_PRESS:       # a double click comes as two of these, and once more as a double click
                tick(store[at[0]][0], store[at[0]][5] != "1")
            return True
        tree.connect("button-press-event", clicked)

        how = {"now": "", "table": False}       # what room() said last, and whether it is the table now

        def room():
            """How the list of VMs fits into its width: "large" with a column for the state and the text of the pages, "small" with the same column and the
            smaller text of the menu's other lists, and "" when the state has to stand behind the name, as it does in those. A column needs some
            twelve letters beside it for the names.

            Everything is measured here and nothing is asked of the columns that show now. Their widths depend on the last answer, so the list would
            go back and forth, or look different each time it is opened."""
            def fits(points):
                def width(text):
                    layout.set_markup(f"<b>{GLib.markup_escape_text(text)}</b>")
                    return layout.get_pixel_size()[0]
                if points:
                    font.set_size(int(points * Pango.SCALE))
                layout.set_font_description(font)
                states = max(map(width, {"State", *(r[4] for r in every_row(store))}))
                return tree.get_allocated_width() - (width("Boot") if box_col.get_visible() else 0) - states - 6 * SIDE >= width("n" * 12)
            layout = tree.create_pango_layout("")
            font = Pango.FontDescription(Gtk.Settings.get_default().get_property("gtk-font-name"))
            return "large" if fits(None) else "small" if fits(small()) else ""

        def split(new):
            """Take on the look that room() gives, or "" for a list that is no list of VMs."""
            how["now"] = new
            state_col.set_visible(bool(new))
            (tree.get_style_context().add_class if new == "large" else tree.get_style_context().remove_class)("large")

        def as_vms(on, boxes=True):
            if (on, on and boxes) != (how["table"], box_col.get_visible()):
                how["table"] = on
                box_col.set_visible(on and boxes)
                tree.set_headers_visible(on)
                (tree.get_style_context().add_class if on else tree.get_style_context().remove_class)("vm-list")
                split(room() if on else "")
                GLib.idle_add(fit)
        tree.as_vms = as_vms
    else:
        tree.append_column(col)

    def tip(_tree, x, y, keyboard, tooltip):
        """The whole text of a line. Not with set_tooltip_column(), which reads it as markup and shows nothing for a title with an "&"."""
        found, *_at, model, _path, it = tree.get_tooltip_context(x, y, keyboard)
        if found:
            tooltip.set_text(model[it][1])
            tree.set_tooltip_row(tooltip, model.get_path(it))
        return found
    tree.set_has_tooltip(True)
    tree.connect("query-tooltip", tip)
    tree.set_row_separator_func(lambda m, i: m[i][0].startswith("sep-"))

    waiting = []                                # the timer that looks again, while there is one

    def later():
        waiting.clear()
        return fit()

    def fit():
        """Wrap at the width that is really there. The first row that is no separator tells how much the indent takes."""
        if text.get_property("editable"):
            # A title is being typed, see ui.edit_title(). GTK closes that field as soon as any row changes, and the double click that opened it
            # can also have made room for the hardware list, which changes the width. So this comes after it.
            if not waiting:
                waiting.append(GLib.timeout_add(200, later))
            return False
        if tick and how["table"] and how["now"] != (new := room()):
            split(new)
            for row in every_row(store):        # their names are written differently now
                store.row_changed(row.path, row.iter)
        # With several computers, the VMs are indented below theirs, and the one with the least room counts. A closed branch has no width.
        areas = [a for r in every_row(store) if not r[0].startswith("sep-") and (a := tree.get_cell_area(r.path, col)).width > 0 and a.height > 0]
        if not areas:
            return False
        area, (start, _width) = min(areas, key=lambda a: a.width), col.cell_get_position(text)
        wide = max(area.width - start - 4, 40)
        if wide != text.get_property("wrap-width"):
            text.set_property("wrap-width", wide)
            # The width as well: GTK works out the height of a row for the widest cell that it has seen so far, and the first rows, seen
            # when that was still narrow, would get a line too many.
            text.set_property("width", wide)
            col.queue_resize()
            for row in every_row(store):                   # the heights of the rows were worked out for the width before
                store.row_changed(row.path, row.iter)
        return False
    tree.connect("size-allocate", lambda *_: GLib.idle_add(fit) and None)       # not during the layout, which this would start again
    return tree


class Menu:
    """The menu's part of the main window. On the right, on every page: the list of VMs with the buttons below it, and the column about the VM that has
    the cursor. Whatever the person opens shows in the left window. Where that has many pages, their menu is inside the left window, too."""
    focus = None                                # what the menu inside the left window has: ("net", ()), ("pc", ()), ("set", ("draft", which)), or ("run", ()) for none
    live = True                                 # the left side shows the screen of the VM that has the cursor, as at every start. The button This VM turns it off, for the information
    following = False                           # a page opens because the cursor moved, see show_main()
    vm_now = None                               # the VM that was looked at or chosen last
    pointed = None                              # the row in the list of all VMs that has the cursor, when the open page is not about a computer, see point()
    listing = "vms"                             # what the list on the right has: "vms", or "mesh" for the computers of MeshCentral, see show_list()
    seeking = ""                                # what is typed in the search field above the computers of MeshCentral
    came = None                                 # the page that opened last, see came_to()
    _quiet = _building = False
    dragging = None                             # where the border was when the person took hold of it, None while nobody holds it
    _opened_at = 0                              # when a branch was unfolded last
    mesh_at, mesh_title = (), "Server"          # where the list of MeshCentral is, see mesh_list.py, and the heading of that place

    def make_buttons(self):
        """All buttons below the list: what one can do with VMs and other computers, see TOOLS, and at the very bottom the four screens, see AREAS.
        They stay in the same place on every screen. One more line in TOOLS is all that another button needs.

        All have the same width, and together they are as wide as the list above. There are two in a row, and one where the person made the list
        so narrow that two don't fit. A Gtk.Grid can't do that: it would keep the list from getting narrower than two buttons."""
        self.last, self.tabs, self.tools, first = {}, {}, {}, None
        self.button_box = Gtk.FlowBox(homogeneous=True, min_children_per_line=1, max_children_per_line=2, row_spacing=4, column_spacing=4,
                                      selection_mode=Gtk.SelectionMode.NONE, margin=GAP, margin_top=0)
        for key, text, tip in TOOLS:
            # Toggle buttons, so that the one whose page is open stays lit, as its line in the list was.
            b = self.tools[key] = Gtk.ToggleButton(label=text, tooltip_text=tip)
            b.get_accessible().set_name(tip)            # a screen reader says it in full
            b.connect("clicked", lambda b, k=key: self.open_tool(k, b))
        for area, text, tip in AREAS:
            b = self.tabs[area] = Gtk.RadioButton(label=text, draw_indicator=False, tooltip_text=tip)      # words only: icons made the whole menu wider
            b.join_group(first)
            first = first or b
            # GTK also reports a click for the button of the group that goes out, which would turn This VM over.
            b.connect("clicked", lambda b, a=area: b.get_active() and self.open_area(a))
        # AI and MeshCentral, then Arrange and Set Screens, and then Kill All and Clear Screens, came last, so that the others keep the places that the person knows.
        for b in (*(b for k, b in self.tools.items() if k not in ("ask", "wall", *ACTIONS)), *(b for k, b in self.tabs.items() if k != "mesh"), self.tools["ask"], self.tabs["mesh"],
                  self.tools["wall"], *(self.tools[k] for k in ACTIONS)):
            b.get_style_context().add_class("menu-tool")
            place = Gtk.FlowBoxChild(can_focus=False)   # the Tab key goes to the button itself, not to the place around it, too
            place.add(b)
            self.button_box.add(place)
        return self.button_box

    def make_launch(self):
        """The buttons for the computer that has the cursor in the list. They have a row of their own, and Launch the colour of a main button, because they
        act on what is chosen above them, while the buttons below lead to other pages. In a very narrow list they stand one below the other, like those."""
        self.launch_button = button("Launch", self.launch_chosen, "suggested-action", tip="Starts the chosen VM if it is off, and opens its screen")
        self.launch_button.get_style_context().add_class("menu-tool")
        self.stop_button = button("Shut down", self.stop_chosen, tip="Asks the system of the chosen VM to shut down. Force off is in the VM's right-click menu")
        self.stop_button.get_style_context().add_class("menu-tool")
        both = Gtk.FlowBox(homogeneous=True, min_children_per_line=1, max_children_per_line=2, row_spacing=4, column_spacing=4,
                           selection_mode=Gtk.SelectionMode.NONE, margin=GAP, margin_top=0)
        for b in (self.launch_button, self.stop_button):
            place = Gtk.FlowBoxChild(can_focus=False)   # see make_buttons()
            place.add(b)
            both.add(place)
        return both

    def make_add(self):
        """The button below the column of the VM: it adds hardware to the VM that the column is about. It looks and lights up like the buttons beside it.
        Only VMs have it, because no other computer can get hardware from here."""
        b = self.add_button = Gtk.ToggleButton(label="Add hardware", tooltip_text="Add a disk, a network card, a USB device or another part to this VM", margin=GAP, margin_top=0)
        b.get_style_context().add_class("menu-tool")
        b.connect("clicked", self.add_hardware)
        b.show()
        b.set_no_show_all(True)
        return b

    def add_hardware(self, _button):
        """A click on that button."""
        vm = self.cursor_vm()
        if self._quiet or not vm:                       # show_tools() lights the button, which GTK reports as a click
            return
        self.go(f"add|{'|'.join(vm)}")
        self.show_tab()                                 # the click has turned the light over, also when the page did not change

    def launch_chosen(self):
        """The button Launch. A click in the list only chooses. This one acts."""
        node = self.chosen()
        if not node and self.listing == "mesh" and self.pointed.split("|")[0] == "meshin" and self.pointed in self.nodes:
            self.mesh_enter(self.pointed)               # a server or a group of MeshCentral is no computer. The button goes in, as Enter does
        elif not node:
            self.say("Click a VM in the list first. Then Launch starts it and opens its screen." if self.listing == "vms" else "Click a computer in the list first. Then Launch opens its screen.")
        elif node.startswith("vm|"):
            self.launch_vm(*self.vm_of(node))
        elif node.startswith("dos|"):
            self.dos_start(node.split("|")[1])          # one that runs already is only shown
        elif node == "here":
            self.go("desk")                             # it runs already, so there is only its screen to open
        else:                                           # this computer, one of MeshCentral, or a VM that is not built yet: its page has what fits it
            self.go(node)

    def stop_chosen(self):
        """The button Shut down. It does the same as the entry in the right-click menu. It is never grey: where there is nothing to shut down, it says why."""
        node = self.chosen() or ""
        kind, *args = node.split("|")
        v = self.vm(*args) if kind == "vm" else None
        if kind == "here":
            self.here_power("poweroff")                 # this asks first and names the VMs that would stop, too
        elif not node:
            self.say(f"Click a {'VM' if self.listing == 'vms' else 'computer'} in the list first. Then Shut down asks its system to shut down.")
        elif kind == "dos":
            self.dos_stop(*args)
        elif kind == "mesh":
            c = self.mesh_computer(*args)
            if c and c.on:
                self.mesh_power(args[0], c, mesh.OFF)   # this asks first, because somebody else may be working there
            else:
                self.say("That computer is off, or its agent has no connection.")
        elif not v:
            self.say("It is not built yet, so there is nothing to shut down.")
        elif v["state"] in ("shut off", "crashed", "no state"):
            self.say(f"{v['name']} is off already.")
        elif v["state"] == "paused":                    # its system can't hear the request
            self.say(f"{v['name']} is suspended. Launch wakes it, and then it can shut down. Force off is in its right-click menu.")
        else:
            self.power(args[0], v, "shutdown")

    def launch_vm(self, uri, uuid):
        """Open a VM's screen, and start it when it is off. One that runs already is only shown."""
        self.go(f"screen|{uri}|{uuid}")
        v = self.vm(uri, uuid)
        if not v or self.vm_of(self.current) != (uri, uuid):    # it is gone, or the person wants to stay on a page with changes
            return
        if v["state"] in ("shut off", "crashed", "no state"):
            self.power(uri, v, "start")                 # this asks first when the desktop would close
        elif v["state"] == "paused":
            self.power(uri, v, "resume")

    def chosen(self):
        """The computer that has the cursor in the list of all VMs, as the id of its row, or None. Without a click in the list it is the one that
        the open page is about."""
        if self.pointed in self.nodes:
            return self.pointed if self.pointed.split("|")[0] in COMPUTERS else None        # else it is the line All VMs
        return self.computer_of(self.current or "home")

    def computer_of(self, node):
        """The row in the list of all VMs for the computer that a page is about, or None."""
        vm, kind = self.vm_of(node), node.split("|")[0]
        node = {"herenotes": "here", "desk": "here", "meshnotes": node.replace("meshnotes|", "mesh|", 1), **{k: node.replace(f"{k}|", "dos|", 1) for k in ("dosset", "dosconf")}}.get(kind, node)      # the notes on a computer are about that one
        return f"vm|{'|'.join(vm)}" if vm and self.vm(*vm) else node if node.split("|")[0] in COMPUTERS and node in self.nodes else None

    def point(self, node):
        """The cursor goes to a computer in the list of all VMs. No page opens, but the column beside the list is about that one now."""
        self.pointed = node
        if node.startswith("vm|"):
            self.vm_now = self.vm_of(node)              # the button This VM leads to it
        self.rebuild_parts()
        self.follow_cursor()                            # the page beside the list, if that is open

    def open_tool(self, key, button):
        """A click on one of the buttons below the list. A new VM needs to know on which computer it is made. With one connection that is clear,
        and with several a small menu asks, because the button stands for all of them."""
        if self._quiet:                                 # show_tools() lights a button, which GTK reports as a click
            return
        if key == "ask":                                # from a new VM, the AI is about that one
            subject = self.advice_subject()
            self.go(f"ask|{subject[1]}" if subject[0] == "draft" else "ask")
        elif key == "setscreens":                       # no page of its own but an action, and lit while the monitors show it
            self.set_screens()
        elif key == "killall":                          # lit during its five minutes
            self.kill_all()
        elif key == "clearscreens":
            self.clear_screens()
        elif key == "wall":
            self.arrange_viewed()
        elif key != "create":
            self.go(key)
        elif len(self.hosts) < 2:
            self.go(f"create|{next(iter(self.hosts))}" if self.hosts else "connections")
        else:
            menu = Gtk.Menu(attach_widget=button)
            for uri, host in self.hosts.items():
                item = Gtk.MenuItem(label=f"On {host.label}")
                item.connect("activate", lambda _i, u=uri: self.go(f"create|{u}"))
                menu.append(item)
            menu.connect("selection-done", lambda m: m.destroy())
            menu.show_all()
            menu.popup_at_widget(button, Gdk.Gravity.NORTH_WEST, Gdk.Gravity.SOUTH_WEST, None)
        self.show_tab()                                 # the click has turned the light over, also when the page did not change

    def show_tools(self):
        """Light the button whose page is open. Only for show_tab(), which keeps the clicks of set_active() quiet."""
        kind = (self.current or "").split("|")[0]
        for key, b in self.tools.items():
            b.set_active(self.wall.arranged if key == "setscreens" else bool(self.killing) if key == "killall" else key == TOOL_PAGES.get(kind, kind))
        self.add_button.set_active(kind == "add" and self.vm_of(self.current) == self.cursor_vm())

    def open_area(self, area):
        """A click on one of the buttons for the screens, below the tree."""
        node, uri = self.last.get(area), next(iter(self.hosts), "") if gpu.URI not in self.hosts else gpu.URI
        here = self.current or ""
        if self._quiet:
            return
        vm = self.cursor_vm()
        if area == "vm":                        # a switch: pressed is the information about the VM that has the cursor, and not pressed its screen
            if not self.live and self.listing == "vms" and here.startswith("vms|"):
                self.show_screens(uri)
            else:                               # also from any other page, where a click means that the person wants to read about the VM
                self.show_list("vms")
                if vm and not self.chosen():    # the line All VMs had the cursor
                    self.pointed = f"vm|{'|'.join(vm)}"
                self.show_information(uri)
        elif area == "run":                     # also from Create, Input and the remote desktops, whose pages light this button
            self.show_list("vms")
            if not self.chosen():               # the line All VMs has no screen, so the VM that had the cursor last gets it back
                self.pointed = None
            self.show_screens(uri)
        elif area == "mesh":                    # the same screen as All VMs, with other computers in the list. This VM stays on or off meanwhile
            self.show_list("mesh")
            self.retry_mesh()
            self.go(self.main_page() if self.cfg["mesh"] else "meshes")
        elif self.lit_area() != area:
            self.go(node or {"net": f"nets|{uri}", "pc": f"host|{uri}" if uri else "home"}[area])
        self.show_tab()                         # the page may have refused to be left

    def show_information(self, uri):
        """This VM is pressed: the left side has the information about the VM that has the cursor, and no display."""
        before, self.live = self.live, False
        self.go(f"back|{uri}" if uri else "remotes")
        if uri and not self.current.startswith("vms|"):         # the person wants to stay on a page with changes
            self.live = before

    def show_screens(self, uri):
        """All VMs, or This VM let go: the left side has the screen of the VM that has the cursor. A VM that is off is not started."""
        before, self.live = self.live, True
        main = self.main_page()
        if not uri or self.on_main():
            if not uri or main.startswith("vms|"):      # the same page can be about the other list now. A screen that shows already stays as it is
                self.go(main if uri else "remotes")
            return
        self.live = before                              # the back arrow notes how it was
        self.go(main)
        if self.current == main:                        # else the person wants to stay on a page with changes
            self.live = True

    def main_page(self):
        """The page that Virt Menu starts with, and that Close leads to: the screen of the VM that has the cursor, or with This VM pressed the
        information about it. This computer has a screen like a VM. What else has the cursor and is no VM has none here, so it is the information, too."""
        at = self.chosen() or ""
        if self.listing == "mesh":              # a screen of MeshCentral opens only with Launch, because the person who sits there may be told
            return self.first_page() if self.hosts else "meshes"
        if at == "here" and self.live and self.shows_here():
            return "desk"
        if at.startswith("dos|") and self.live:
            return at
        # The line All VMs has a page about all of them. Without any cursor, as at the start, it is the first VM.
        vm = self.cursor_vm() if self.live and (at.startswith("vm|") or not at and self.pointed not in self.nodes) else None
        return f"screen|{'|'.join(vm)}" if vm else self.first_page()

    def on_main(self):
        """Whether that page is open. With several connections, each has a page with information, and they count as one."""
        main = self.main_page()
        return self.current == main or main.startswith("vms|") and (self.current or "").startswith("vms|")

    def show_main(self, node=None):
        """Open the main page because the cursor or the list has changed. The keyboard stays in the list, so that the arrow keys go on there and
        nothing that is typed gets into a VM by accident. From one VM to the next is no step for the back arrow, but leaving another page is, and
        so is letting This VM go. node: the page, when it is a VM's screen that has to show even though This VM is pressed."""
        step = (self.current or "").split("|")[0] not in ("vms", "screen", "desk", "dos") or node is not None and not self.live
        self.moving += not step
        self.following = True                           # go() takes this over
        try:
            self.go(node or self.main_page())
        finally:
            self.moving -= not step
            self.following = False
        self.show_tab()

    def follows(self):
        """Whether the left side has to go along with the cursor now: screens show, and what is open is about another computer of the list than the one
        that has the cursor. The pages that are about none of them stay, such as the AI, Networking, Computer and a new VM. Only a click on a VM that
        runs closes them, see clicked_vm()."""
        here = self.current or "home"
        about = self.computer_of(here)
        return self.live and not self.on_main() and (here.startswith("vms|") or about is not None and about != self.chosen())

    def lit_area(self):
        """Which of the buttons for the screens the open page belongs to. This VM is lit while the
        information shows in place of the screens, and All VMs otherwise. The other pages of a VM leave that as it is.
        MeshCentral is lit in place of All VMs while its computers are in the list."""
        node = self.current or "home"
        if self.vm_of(node) or node.startswith("vms|") and self.listing == "vms":
            return "run" if self.live else "vm"
        area = self.tab_of(area_of(node))
        return "mesh" if area == "run" and self.listing == "mesh" else area

    def show_list(self, which):
        """Put the VMs or the computers of MeshCentral into the list on the right. They are apart because a server can have hundreds of computers, among which
        the VMs would be lost. Each list keeps its cursor for the next time."""
        if which == self.listing:
            return
        self.cursors[self.listing] = self.pointed if self.pointed in self.nodes else self.computer_of(self.came or "")
        self.listing, self.pointed = which, self.cursors.get(which)
        self.search.set_visible(which == "mesh")
        self.rebuild_tree()

    def make_search(self):
        """The field above the computers of MeshCentral. It looks for the name, the group, the system, the server and what the person's notes say."""
        self.cursors = {}                       # the row with the cursor in the list that does not show now, see show_list()
        self.search = Gtk.SearchEntry(placeholder_text="Search", margin=GAP, margin_bottom=0, width_chars=1, no_show_all=True)
        self.search.get_accessible().set_name("Search the computers of MeshCentral")

        def typed(entry):
            if entry.get_text() != self.seeking:        # not when seek_no_more() has emptied it
                self.seeking = entry.get_text()
                self.rebuild_tree()

        def to_list(*_):
            """Enter: the cursor goes to the first computer that was found, and the arrow keys and Enter go on from there."""
            typed(self.search)                  # GTK waits a moment after each letter, and Enter can be faster
            first = next((n for n in self.nodes if n.startswith("mesh|")), None)
            if first:
                self.tree.grab_focus()
                self.point(first)
                self._mark_quietly()
        self.search.connect("search-changed", typed)
        self.search.connect("activate", to_list)
        return self.search

    def seek_no_more(self):
        """Empty the search field, because a computer opens that it leaves out, such as with Pause."""
        self.seeking = ""
        self.search.set_text("")
        self.rebuild_tree()

    @staticmethod
    def tab_of(area):
        return "vm" if area in ("show", "set") else area

    def show_tab(self):
        """Make the tabs and the back arrow fit the open page."""
        before, self._quiet = self._quiet, True
        self.tabs[self.lit_area()].set_active(True)
        self.show_tools()
        if not self.moving:                     # else the screen before this one is not written down yet
            self.show_arrow()
        self._quiet = before

    def came_to(self, node):
        """A page opens. When it is about a computer, the cursor in the list of VMs goes there. Otherwise it stays where it is."""
        vm, kind = self.vm_of(node), node.split("|")[0]
        # The list goes along with the page: a VM, this computer and what is not built yet are among the VMs. All other pages leave it as it is.
        self.show_list("mesh" if kind in MESH_PAGES else "vms" if vm or kind in COMPUTERS or kind in ("herenotes", "desk") else self.listing)
        if kind in ("mesh", "meshnotes") and node != self.came:
            self.mesh_show(*node.split("|", 2)[1:])
        if kind == "mesh" and self.seeking and node not in self.nodes:
            self.seek_no_more()
        if node != self.came:                   # the same page again, because something on it changed, must not take the cursor away
            before = self.pointed or self.computer_of(self.came or "")
            self.came, self.pointed = node, None if self.computer_of(node) else before
        if vm and self.vm(*vm):
            self.vm_now = vm
            self.live = self.live or node.startswith("screen|")     # whoever opens a screen, such as with Launch, has let This VM go
        if kind in ("desk", "dos"):             # the same for this computer and for DOSBox
            self.live = True
        self.last[self.lit_area()] = node

    @staticmethod
    def vm_of(node):
        kind, *args = node.split("|")
        return tuple(args[:2]) if kind in VM_NODES else None

    def focus_of(self, node):
        """Which menu the left window has beside a page: (tree, a new VM or nothing). ("run", ()) is none, because the lists on the right have it all."""
        kind, *args = node.split("|")
        area = area_of(node)
        if kind == "part" and args[0] in self.drafts:
            return area, ("draft", args[0])
        return (area if area in ("net", "pc") else "run"), ()

    # -- what is in each tree: [(id, parent id, label, icon)] ---------------

    def menu_rows(self, focus):
        """The rows of the tree for this focus: (id, id of the row above or None, text, icon)."""
        area, what = focus
        if what[:1] == ("draft",) and what[1] in self.drafts:
            d = self.drafts[what[1]]
            return [(i, None, text, icon) for i, text, icon in d.rows()]
        if what[:1] == ("vm",):
            v = self.vm(*what[1:])
            return (self.show_rows if area == "show" else self.vm_rows)(what[1], v) if v else []
        return getattr(self, "rows_" + area)()

    def each_host(self, node, text, icon, rows):
        """The rows of every connection. With only one, they need no branch around them."""
        for uri, host in self.hosts.items():
            d, top = self.data.get(uri), None
            if len(self.hosts) > 1:
                top = f"{node}|{uri}"
                yield top, None, host.label, "computer-symbolic"
            elif isinstance(d, dict):
                yield f"{node}|{uri}", None, text, icon
            if not isinstance(d, dict):
                yield f"hosterr|{uri}", top, "Connecting…" if d is None else "Not connected", "network-offline-symbolic"
                continue
            yield from rows(uri, d, top)

    def rows_run(self):
        """The list of all VMs, and those that are not built yet. What else belongs here has a button below the list, see TOOLS. The computers of
        MeshCentral have a list of their own, see mesh_rows()."""
        def rows(uri, d, top):
            for v in d["vms"]:
                at = f"{uri}|{v['uuid']}"
                yield f"vm|{at}", top, f"{v['name']}  ({core.shown(v['state'])})", STATE_ICONS.get(v["state"], OFF_ICON)
            for i, text, state in self.dos_rows(uri):
                yield i, top, text, STATE_ICONS.get(state, OFF_ICON)
            for i, text, state in self.here_row(uri):                   # after the VMs, as in Next VM
                yield i, top, text, STATE_ICONS[state]
            for s in self.drafts_kept(uri):
                yield f"later|{s['uuid']}", top, f"{s['name']}  ({self.kept_state(s)})", "document-edit-symbolic"
        yield from self.each_host("vms", "All VMs", "view-list-symbolic", rows)

    def top_rows(self, uri, v, page):
        """The VM's name, in the same place in both trees of a VM."""
        yield f"{page}|{uri}|{v['uuid']}", None, f"{v['name']}  ({core.shown(v['state'])})", STATE_ICONS.get(v["state"], OFF_ICON)
        yield "sep-top", None, "", ""

    def show_rows(self, uri, v):
        """Every way to see and use a VM. The same rows for every VM, the fastest display first."""
        at = f"{uri}|{v['uuid']}"
        yield from self.top_rows(uri, v, "screen")
        for k, text in ([("gpu", "Direct Access")] if uri == gpu.URI else []) + [(qemu_line.KIND, qemu_line.NAME), ("rdp", "RDP"), ("spice", "SPICE"), ("vnc", "VNC")]:
            yield f"view|{at}|{k}", None, text, "video-single-display-symbolic"
        yield f"virtual|{at}", None, "Turn on or off, set up", "emblem-system-symbolic"
        yield "sep-use", None, "", ""
        if uri == gpu.URI:
            yield f"share|{at}", None, "Mouse and keyboard", "input-mouse-symbolic"
            yield f"invm|{at}", None, TITLE, "video-display-symbolic"
        yield f"terminal|{at}", None, "Terminal", "utilities-terminal-symbolic"
        yield f"bootlog|{at}", None, "Boot messages", "text-x-generic-symbolic"
        yield f"power|{at}", None, "Power", "system-shutdown-symbolic"
        yield f"performance|{at}", None, "Performance", "utilities-system-monitor-symbolic"

    def rows_set(self):
        """No VM is chosen yet."""
        yield "configure", None, "Choose a virtual machine", "view-list-symbolic"
        for uri, host in self.hosts.items():
            d = self.data.get(uri)
            for v in d["vms"] if isinstance(d, dict) else ():
                yield f"own|{uri}|{v['uuid']}", None, v["name"] + ("" if len(self.hosts) == 1 else f"  ({host.label})"), STATE_ICONS.get(v["state"], OFF_ICON)

    def short_rows(self, uri, uuid):
        """The hardware of the VM that is shown, for the list beside the list of VMs: [(id, label, icon)].

        It is there to see which VM has which hardware, see details.short_list(). A click opens the page that Details has for it."""
        at = f"{uri}|{uuid}"
        yield f"facts|{at}", f"Hardware of {self.vm(uri, uuid)['name']}", "computer-symbolic"
        for page, what, names, icon in self.vm(uri, uuid).get("short") or ():
            kind, part = page.split("|")
            yield f"{kind}|{at}|{part}", "\n".join([what, *names]), icon

    def beside_rows(self, uri, uuid):
        """Everything of This VM in one column, for the VM that has the cursor in the list of all VMs: [(id, label, icon)].

        First what Display has, then the hardware with its real names, as beside a VM's own menu, then the rest of Details. It is one plain list,
        so nothing has to be unfolded. The rows with an icon are bold."""
        v, at = self.vm(uri, uuid), f"{uri}|{uuid}"
        for i, _parent, text, _icon in self.show_rows(uri, v):
            if i != "sep-top":
                yield i, text, "computer-symbolic" if i == f"screen|{at}" else ""
        yield "sep-hardware", "", ""
        yield from self.short_rows(uri, uuid)
        yield "sep-rest", "", ""
        for i, parent, text, _icon in self.vm_rows(uri, v):
            if i == f"more|{at}" or parent in (f"group|{at}|pass", f"group|{at}|tools"):
                yield i, text, ""

    def other_rows(self, node):
        """The same column for a computer in the list that is no VM: its own page, and what else there is about it."""
        kind, *args = node.split("|")
        yield node, self.store[self.nodes[node].get_path()][1], "computer-symbolic"
        if kind == "here":
            for text, page in self.here_links():
                yield page, text, ""
        elif kind == "dos":
            for page, text in self.dos_links(*args):
                yield page, text, ""
        elif kind == "mesh":
            yield f"meshnotes|{'|'.join(args)}", "Notes", ""
            yield f"meshserver|{args[0]}", "Settings of its server", ""
            yield "sep-mesh", "", ""
            yield from self.mesh_links()

    def cursor_vm(self):
        """The VM that the column beside the list is about: (connection, uuid), or None without any VM. It is the one that has the cursor, or had
        it last, when no computer has it. At the start it is the first one."""
        for at in (self.vm_now, self.vm_of(self.current or "home")):
            if at and self.vm(*at):
                return at
        return next(((uri, v["uuid"]) for uri in self.hosts if isinstance(self.data.get(uri), dict) for v in self.data[uri]["vms"]), None)

    def has_part(self, node):
        """Whether the VM still has the part that the page hw|… is about."""
        _kind, uri, uuid, part = node.split("|", 3)
        return part == "overview" or part in [k for k, *_x in (self.vm(uri, uuid) or {}).get("hw") or ()]

    def vm_rows(self, uri, v):
        """Everything about one VM. The same branches for every VM, in the same order."""
        at, parts, local = f"{uri}|{v['uuid']}", v.get("hw") or (), uri == gpu.URI
        yield from self.top_rows(uri, v, "facts")

        def branch(key, title, icon, rows):
            top = f"group|{at}|{key}"
            yield top, None, title, icon
            for i, text, symbol in rows:
                yield i, top, text, symbol
        hw = [(f"hw|{at}|{k}", "Overview and XML" if k == "overview" else text, icon, k) for k, text, icon in parts]
        yield from branch("basics", "Basics", "computer-symbolic", [x[:3] for x in hw if x[3] in BASIC])
        for key, (title, icon, _tags, _why) in KINDS.items():
            yield from branch(key, title, icon, [x[:3] for x in hw if x[3] not in BASIC and kind_of(x[3]) == key])
        yield f"more|{at}", None, "More hardware", "view-more-symbolic"             # too many for a branch: its page lists them
        yield from branch("pass", "Passthrough", "applications-engineering-symbolic",
                          ([(f"gpu|{at}", "Hardware passthrough", "video-display-symbolic"), (f"inside|{at}", "Nested Virtualization", "computer-symbolic")] if local else []) +
                          [(f"vmdrivers|{at}", "Windows drivers", "application-x-firmware-symbolic")])
        yield from branch("tools", "Tools", "applications-utilities-symbolic",
                          [(f"notes|{at}", "Notes", "accessories-text-editor-symbolic"), (f"backups|{at}", "Backups", "drive-harddisk-symbolic"), (f"snapshots|{at}", "Snapshots", "document-open-recent-symbolic"),
                           (f"wrong|{at}", "Find what's wrong", "edit-find-symbolic"), (f"vmdebug|{at}", "Debug report", "dialog-question-symbolic")])

    def rows_net(self):
        """The computers whose networks can be shown. The menu is only there with several of them, see rebuild_tree(). Their networks are not in it, because
        the page beside it lists them already, and twice the same names left that list too little room to be read."""
        if len(self.hosts) > 1:
            yield from self.each_host("nets", "", "", lambda *_x: ())
            return

        def rows(uri, d, top):
            for n in d["nets"]:
                yield f"net|{uri}|{n['name']}", top, n["name"] + ("" if n["active"] else "  (stopped)"), "network-wired-symbolic"
            yield f"newnet|{uri}", top, "Create a network", "list-add-symbolic"
        yield from self.each_host("nets", "All networks", "view-list-symbolic", rows)

    def rows_pc(self):
        """The tree about this computer: storage, passthrough, drivers, problems, and the program itself."""
        def rows(uri, d, top):
            yield f"pools|{uri}", top, "Storage", "drive-harddisk-symbolic"
            for p in d["pools"]:
                yield f"pool|{uri}|{p['name']}", f"pools|{uri}", p["name"] + ("" if p["active"] else "  (stopped)"), ""
            yield f"newpool|{uri}", f"pools|{uri}", "Add a storage pool", "list-add-symbolic"
        yield from self.each_host("host", "This computer", "computer-symbolic", rows)
        if gpu.URI in self.hosts:
            yield "gpu-home", None, "GPU passthrough", "video-display-symbolic"
            for key, text in GPU_MENU:
                yield key, "gpu-home", text, ""
            yield "drivers", None, "Windows drivers", "application-x-firmware-symbolic"
            yield "problems", None, "Problems found" + (f"  ({len(self.problems)})" if self.problems else ""), "dialog-warning-symbolic"
            yield "allbackups", None, "Backups", "drive-harddisk-symbolic"
            yield "dosbox", None, "DOSBox", "applications-games-symbolic"
        yield "work", None, "Work done", "accessories-text-editor-symbolic"
        yield "wall", None, "Arrange", "video-display-symbolic"
        yield "program", None, "Virt Menu itself", "help-about-symbolic"
        for key, text, icon in (("home", "Start here", "go-home-symbolic"), ("layout", "Layout", "view-dual-symbolic"), ("prefs", "Preferences", "preferences-system-symbolic"), ("next", "Next VM", "go-next-symbolic"), ("connections", "Connections", "network-server-symbolic"),
                                ("debug", "Debug report", "dialog-question-symbolic"), ("sources", "Sources", "accessories-dictionary-symbolic")):
            yield key, "program", text, icon

    # -- pages of branches that have none of their own ----------------------

    def links(self, node, title, why, focus=None):
        """A page with the rows below a branch as links. focus: the menu that has the branch, where that is not the one that is open now."""
        p = Page(title, why)
        p.add_row(Facts([(text, "", lambda i=i: self.go(i), False) for i, parent, text, _icon in self.menu_rows(focus or self.focus_of(node)) if parent == node]))
        return p

    def page_group(self, uri, uuid, key):
        """The page of a branch: its parts together where they are hardware, otherwise links to what is in it."""
        if key in KINDS:
            return self.group_page(uri, uuid, key)
        node, focus = f"group|{uri}|{uuid}|{key}", ("set", ("vm", uri, uuid))
        title = next((text for i, _p, text, _icon in self.menu_rows(focus) if i == node), "")
        return self.links(node, title, GROUPS.get(key, ""), focus)

    def page_program(self):
        return self.links("program", "Virt Menu itself", "How this program looks and works, and what to send when something is wrong.")

    def page_configure(self):
        p = Page("Choose a virtual machine", "It gets a screen of its own, with its display and its details. You can also press Enter on a VM in the list of all VMs.")
        vms = [x for x in self.rows_set() if x[0] != "configure"]
        facts = Facts([(text, "", lambda i=i: self.go(i), False) for i, _p, text, _icon in vms])
        for line, (*_x, icon) in zip(facts.list.get_children(), vms, strict=True):       # the names look as in the menu, see ui.vm_look()
            on = icon == STATE_ICONS["running"]
            (line if on else line.name).get_style_context().add_class("vm-on" if on else "vm-off")
        p.add_row(facts if vms else label("There is no virtual machine yet."))
        return p

    # -- the tree itself ----------------------------------------------------

    def branch_name(self, node):
        """How an open branch is remembered: the same for every VM."""
        kind, *args = node.split("|")
        return node if kind not in VM_NODES else "|".join([kind, *args[2:]])

    def open_branches(self):
        return self.cfg.setdefault("menu_open", ["group|basics"])

    def fold(self, tree, it, path, opened):
        """A branch was opened or closed. The others on its level close, so that the tree stays short."""
        if self._building:
            return
        store = tree.get_model()
        now, names = self.open_branches(), {self.branch_name(store[it][0])}
        if opened:
            self._opened_at = time.monotonic()
            before, self._quiet = self._quiet, True         # closing a branch around the chosen row would choose another one
            row = store.iter_children(store.iter_parent(it))
            while row:
                at = store.get_path(row)
                if at != path and store.iter_has_child(row):
                    names.add(self.branch_name(store[row][0]))
                    if tree.row_expanded(at):
                        tree.collapse_row(at)
                row = store.iter_next(row)
            self._quiet = before
        self.cfg["menu_open"] = [n for n in now if n not in names] + ([self.branch_name(store[it][0])] if opened else [])

    def make_lists(self):
        """What is above the buttons: the tree, which is the list of VMs when a display is open, and beside it the hardware of that VM.

        The hardware is in a list of its own and not in the tree, so that both can be seen at the same time without scrolling, and each
        VM keeps its place when another one is chosen."""
        self.parts = Gtk.ListStore(str, str, str)           # id, label, icon, like the tree's store
        view = self.parts_view = lean_tree(self.parts, headed=True)
        # Its rows are buttons that open a page. The one whose page is open is highlighted, see mark_parts(). The arrow keys only walk through them.
        view.set_activate_on_single_click(True)
        view.connect("row-activated", lambda _v, path, _c: GLib.idle_add(lambda node: self.go(node) and False, self.parts[path][0]))
        view.get_accessible().set_name("The VM and its hardware")
        view.get_style_context().add_class("vm-list")       # as close together as the lines of the list beside it
        scrolls = [Scroll(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True) for _ in range(2)]
        # Each lies in an opening of its own, with some of the panel around it, as wide as around the buttons below.
        self.parts_box, self.list_box = (Sunken(s, margin=GAP) for s in scrolls)
        scrolls[0].add(view)
        scrolls[1].add(self.tree)
        self.parts_box.set_no_show_all(True)
        for w in (scrolls[0], view):
            w.show()                            # show_all() does not reach them while the box is hidden
        self.lists = Gtk.Box(homogeneous=True)     # both have the same width
        self.parts_column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.parts_column.pack_start(self.parts_box, True, True, 0)
        self.parts_column.pack_start(self.make_add(), False, False, 0)
        self.lists.pack_start(self.parts_column, True, True, 0)
        # Each column has its own buttons, so that both lists are as high as they can be.
        self.list_column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.list_column.pack_start(self.make_search(), False, False, 0)
        self.list_column.pack_start(self.list_box, True, True, 0)
        self.list_column.pack_start(self.make_launch(), False, False, 0)
        self.list_column.pack_start(self.make_buttons(), False, False, 0)
        self.lists.pack_start(self.list_column, True, True, 0)
        return self.lists

    def make_page_menu(self):
        """The menu inside the left window, for Computer, a new VM and the networks of several computers. The lists on the right stay as they are
        meanwhile. It is beside the page and not above it, where its many lines would take the height that the page needs."""
        self.page_store = Gtk.TreeStore(str, str, str)      # id, label, icon
        tree = self.page_tree = lean_tree(self.page_store)
        tree.get_accessible().set_name("The pages here")
        tree.get_selection().connect("changed", self._page_selected)
        tree.connect("row-activated", self._activated)
        tree.connect("row-expanded", self.fold, True)
        tree.connect("row-collapsed", self.fold, False)
        scroll = Scroll(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
        scroll.add(tree)
        self.page_menu = Sunken(scroll, margin=GAP)
        scroll.show_all()
        self.page_menu.set_no_show_all(True)    # rebuild_tree() decides
        return self.page_menu

    def make_work(self):
        """What the left window has besides displays: the page with its menu, and under them the information, see OverviewPages.fill_under()."""
        beside, work = Gtk.Box(), Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        beside.pack_start(self.make_page_menu(), False, False, 0)
        beside.pack_start(self.page_slot, True, True, 0)
        work.pack_start(beside, True, True, 0)
        work.pack_start(self.make_under(), False, False, 0)
        # Never more than half of the height, or it would leave no page. It scrolls.
        work.connect("size-allocate", lambda _w, a: GLib.idle_add(lambda: self.under.set_max_content_height(max(a.height // 2, 60)) and False) and None)
        return roomy(work)

    def rebuild_parts(self):
        """Fill the second column. It has everything of the VM that has the cursor in the list of all VMs, see beside_rows(), whatever page is open. For
        another computer it has what there is about that one."""
        other = self.chosen()
        other = other if other and not other.startswith("vm|") else None
        shown = self.cursor_vm() if self.listing == "vms" else None
        want = [list(x) for x in self.other_rows(other)] if other else [list(x) for x in self.mesh_links()] if self.listing == "mesh" else [list(x) for x in self.beside_rows(*shown)] if shown else []
        if [x[0] for x in want] == [r[0] for r in self.parts]:
            for row, x in zip(self.parts, want, strict=True):        # only names or states changed: the column stays where the person has scrolled it
                if list(row) != x:
                    row[1], row[2] = x[1:]
        else:
            self.parts.clear()
            for x in want:
                self.parts.append(x)
        if bool(want) != self.parts_box.get_visible():
            self.parts_box.set_visible(bool(want))
        self.add_button.set_visible(bool(shown) and not other)
        self.mark_parts()
        if self.fitted != (now := (self.lists_shown(), self.shows_display())):
            self.fitted = now
            self.fit_side()

    def mark_parts(self):
        """Highlight the line of the second column whose page is open. A display has the line of the one that is shown, and a disk or a card that of
        its group. No line when the page is about another VM than the column, because the cursor has moved on in the list."""
        kind, *args = (self.current or "home").split("|")
        at, near = "|".join(args[:2]), [self.current]
        if kind == "screen":
            desk = self.desks.get(at)
            near = [f"view|{at}|{desk.kind}", f"{desk.kind}|{at}"] if desk else []
        elif kind == "hw":
            near += [f"group|{at}|{kind_of(args[2])}", f"more|{at}"]
        chosen, rows = self.parts_view.get_selection(), [r[0] for r in self.parts]
        found = next((rows.index(n) for n in near if n in rows), None)
        if found is None:
            chosen.unselect_all()
        else:
            chosen.select_path(found)

    fitted = None                               # what the widths were last worked out for, see rebuild_parts()
    border = 1                                  # how wide the border between the menu and the page is, once it was seen

    def shows_display(self):
        """Whether the open page is the display of a VM or a remote desktop."""
        return (self.current or "").split("|")[0] in ("screen", "view", "terminal", "remote", "mesh", "desk", "dos")

    def fit_side(self, *_):
        """Give the menu its width. It depends on the text and on the person's wish only, not on the window or on the VM that is shown. So
        the lists stay as they are, and whatever a larger window adds goes to the VM's screen.

        A display is never wider than beside two lists, except in full screen: the person wants the size that it has in the list of VMs to be
        the largest. So where only one list is there, it takes the room of both, see lists_shown(). While the menu is hidden, its room stays
        empty beside a display. Every other page takes it."""
        p, total = self.paned, self.paned.get_allocated_width()
        if self.full or not self.side.get_visible():
            self.keep_free(0 if self.full or total <= 600 or not self.shows_display() else self.border + self.menu_width(total - self.border))
            return False
        self.keep_free(0)
        if total <= 600 or self.dragging is not None:
            return False                        # up to 600 the window is not there yet, and arrange() has set it
        self.fit_lists()
        handle = max(total - self.left.get_allocated_width() - self.side.get_allocated_width(), 0)
        if handle < 20:                         # more is no border, but room that was kept free until now
            self.border = handle
        else:
            handle = self.border
        # The top row of a VM gets smaller text before the lists get narrower.
        self.fit_top(max(total - handle - self.side_width() - WindowFrame.AROUND, round(PAGE * self.points())))
        width = self.menu_width(total - handle)
        at = width if p.get_child1() is self.side else total - handle - width
        if abs(at - p.get_position()) > 1:      # rounding must not keep it moving
            p.set_position(at)
        return False

    def show_menu(self, on):
        """Show or hide the lists. The room that was kept free for them goes first, or both together would make the window wider."""
        if on:
            self.keep_free(0)
        self.side.set_visible(on)

    def menu_width(self, both):
        """How wide the menu is, or would be if it were not hidden. both: what it shares with the page."""
        least = self.left.get_preferred_width()[0] - self.left.get_margin_start() - self.left.get_margin_end()
        return lists_width(self.side_width(), self.side_width(LEAST_CHARS), both, max(least, round(PAGE * self.points()) + WindowFrame.AROUND))

    def keep_free(self, width):
        """Leave this much room empty beside the page, where the menu would be."""
        near, w = self.cfg["lists_at"] == "near", self.left
        for now, put, want in ((w.get_margin_start, w.set_margin_start, width if near else 0), (w.get_margin_end, w.set_margin_end, 0 if near else width)):
            if now() != want:                   # setting it starts the layout again, which comes back here
                put(want)

    def border_pressed(self, paned, e):
        """The person takes hold of the border. Buttons in the page or the menu come by here as well, so the place is checked."""
        self.dragging = paned.get_position() if e.window == paned.get_handle_window() else None
        return False

    def border_let_go(self, paned, _e):
        """The border was let go: the lists keep this width from now on, in every window and for every VM. It is remembered in characters, so
        that it still fits when the text size changes. A click without moving changes nothing: a small window may just have narrowed them."""
        was, self.dragging = self.dragging, None
        if was is not None and abs(paned.get_position() - was) > 2:
            one = self.side.get_allocated_width() / self.lists_shown()
            self.cfg["list_chars"] = round(max((one - AROUND) / self.char_width(), LEAST_CHARS), 1)
            self.save()
            self.fit_side()
        return False

    def fit_lists(self):
        """The least width of both lists. Without one, a small window or a dragged border would leave the names a few letters."""
        for box in (self.parts_box, self.list_box):
            box.set_size_request(self.side_width(LEAST_CHARS) // self.lists_shown() - 2 * GAP, -1)     # GTK adds the panel around it
        self.page_menu.set_size_request(self.side_width() // self.lists_shown() - 2 * GAP, -1)      # as wide as one of them wants to be

    def rebuild_tree(self):
        """Bring the menus in line with the data, keeping what is open and selected: the list of VMs, the column beside it, and the menu inside the left
        window, where the open page has one."""
        self.focus = self.focus_of(self.current or self.first_page())
        self.rebuild_parts()
        vms = self.listing == "vms"
        listed = [(i, p, (i, text, icon, *self.vm_cells(i, text))) for i, p, text, icon in (self.rows_run() if vms else self.mesh_rows())]
        # The little arrows need room in front of every row. The list of VMs has branches only when there are several computers, and that of MeshCentral never.
        self.tree.set_show_expanders(vms and len(self.hosts) > 1)
        self.tree.names.set_title("Name" if vms else self.mesh_title)
        self.tree.as_vms(True, vms)             # only VMs can start with the computer
        self.shape, self.nodes = self.fill_menu(self.tree, self.shape, self.nodes, listed)
        # The page about networks has a list of its own. A menu beside it is only needed to choose between several computers.
        beside = self.focus[0] != "run" and (self.focus[0] != "net" or len(self.hosts) > 1)
        rows = [(i, p, (i, text, icon)) for i, p, text, icon in self.menu_rows(self.focus)] if beside else []
        self.page_shape, self.page_nodes = self.fill_menu(self.page_tree, self.page_shape, self.page_nodes, rows)
        self.page_menu.set_visible(beside)

    def fill_menu(self, tree, before, nodes, want):
        """Fill one menu. want: [(id, id of the row above or None, the values of the row)]. Returns the new (shape, {id: row}). before: the shape until now.
        With the same shape only names or states changed, and the rows stay."""
        store, shape = tree.get_model(), [(i, p) for i, p, _ in want]
        if shape == before:
            for i, _, now in want:
                row = store[nodes[i].get_path()]
                for n, x in enumerate(now):
                    if row[n] != x:
                        row[n] = x
            return before, nodes
        nodes, its = {}, {}
        quiet, self._quiet, self._building = self._quiet, True, True
        store.clear()
        for i, parent, now in want:
            its[i] = store.append(its.get(parent), list(now))
            nodes[i] = Gtk.TreeRowReference.new(store, store.get_path(its[i]))
        for i, ref in nodes.items():
            if self.branch_name(i) in self.open_branches():
                tree.expand_row(ref.get_path(), False)
        self._building = False
        node = self.current or "home"
        self.light(tree, nodes.get(self.pointed) or self.row_of(node, nodes))
        self._quiet = quiet
        return shape, nodes

    def vm_cells(self, node, text):
        """What the columns of the list of VMs say in a row: (name, state, "1", "0" or "" for the box Starts at boot). Only a VM has that box."""
        kind, *args = node.split("|")
        v = self.vm(*args) if kind == "vm" else None
        if v:
            return v["name"], core.shown(v["state"]), "1" if v.get("boot") else "0"
        if kind == "here":                      # its bracket says which computer it is and not how it is
            return text, core.shown("running"), ""
        name, state = split_state(text) if kind in ("mesh", "later", "meshin", "dos") else (text, "")
        if kind == "meshin":                    # "50 of 75 on". The heading State says it well enough, and the names get the room
            state = state.removesuffix(" on")
        # One that is not built yet also says since when. That is far longer than any other state, and would take the names' room from the whole list,
        # so the column has just two words for it. The tip of the line has all of it.
        return name, "not built" if state.startswith("not built") else state, ""

    def tick_boot(self, node, on):
        """A click on a box in the list of VMs."""
        _kind, uri, uuid = node.split("|")
        self.boot_with(uri, [self.vm(uri, uuid)], on)

    @staticmethod
    def row_of(node, nodes):
        """The row that stands for a page in one of the menus, whose rows are given. A page without one of its own belongs to the nearest."""
        kind, *args = (node or "home").split("|")
        at = "|".join(args[:2])
        near = [node, {"picture": f"virtual|{at}", "net": f"nets|{args[0]}" if args else None, "newnet": f"nets|{args[0]}" if args else None, "netxml": f"net|{at}", "poolxml": f"pool|{at}", "awake": "gpu-status",
                       "images": "gpu-status", "inbackup": "allbackups", "herenotes": "here", "desk": "here", "meshnotes": f"mesh|{at}", "dosset": f"dos|{args[0]}" if args else None, "dosconf": f"dos|{args[0]}" if args else None}.get(kind), f"more|{at}" if kind == "hw" else None, f"vm|{at}", f"screen|{at}" if kind in SHOW_NODES else None, f"vm|{gpu.URI}|{at}" if kind == "building" else None]
        return next((nodes[n] for n in near if n in nodes), None)

    def row_text(self, node):
        """What a page is called in one of the menus, or "" when none has it."""
        for store, nodes in ((self.page_store, self.page_nodes), (self.store, self.nodes)):
            if node in nodes:
                return store[nodes[node].get_path()][1]
        return ""

    def up_from(self, node):
        """Where the back arrow goes when no earlier screen is known: from a page without a row of its own to the page it belongs to, and from all others to the main screen."""
        ref = self.row_of(node, self.page_nodes) if self.focus[0] != "run" and node not in self.page_nodes else None
        if ref:
            return self.page_store[ref.get_path()][0]
        if self.live:
            return self.main_page()
        uri = node.split("|")[1] if node.count("|") and node.split("|")[1] in self.hosts else gpu.URI
        return f"back|{uri if uri in self.hosts else next(iter(self.hosts), '')}"

    def _mark(self, node):
        """Light up the row of the open page and unfold the branches above it."""
        self.mark_parts()
        # In the list of all VMs, the cursor stays where the person has put it, whatever page is open.
        self.light(self.tree, self.nodes.get(self.pointed) or self.row_of(node, self.nodes))
        self.light(self.page_tree, self.row_of(node, self.page_nodes))

    @staticmethod
    def light(tree, ref):
        """Highlight this row of a menu and unfold what is around it. Without one, no row is highlighted."""
        if ref is None:
            tree.get_selection().unselect_all()
            return
        tree.expand_to_path(ref.get_path())
        tree.expand_row(ref.get_path(), False)
        tree.get_selection().select_path(ref.get_path())
        if tree.get_cursor()[0] != ref.get_path():      # the arrow keys go on from the highlighted row, also after the list was filled anew
            tree.set_cursor(ref.get_path(), None, False)

    def _selected(self, sel):
        """A row was selected in the list of all VMs. A click on a computer only chooses it, as the arrow keys do. Launch opens it, or Enter, or its
        right-click menu. All other rows open their page at once."""
        model, it = sel.get_selected()
        if not it or self._quiet:
            return
        node = model[it][0]
        if node.split("|")[0] in COMPUTERS:
            self.point(node)
            return
        if node.split("|")[0] == "meshin":          # a server or a group of MeshCentral. A click chooses it, and a second one or Enter goes in, see _activated()
            self.point(node)
            if by_mouse():
                self.say("Double-click it, or press Enter, to open it")
            return
        self.pointed = node                     # All VMs: no computer has the cursor, so its page is about all of them, see main_page()
        self.rebuild_parts()
        self.follow_cursor()
        if node != self.current:
            GLib.idle_add(lambda: self.go(node) and False)          # not while the list handles the click

    def _page_selected(self, sel):
        """A row was selected in the menu inside the left window. It opens its page, also with the arrow keys."""
        model, it = sel.get_selected()
        if it and not self._quiet and model[it][0] != self.current:
            GLib.idle_add(lambda node: self.go(node) and False, model[it][0])

    def edit_in_menu(self, node):
        """Let the person change the title of the VM in this row of the menu."""
        _kind, uri, uuid = node.split("|")
        col = self.tree.names
        self.start_title(uri, self.vm(uri, uuid), (self.tree, self.nodes[node].get_path(), col, col.get_cells()[0]))

    def _activated(self, tree, path, _col):
        """A double click on a VM edits its title, and Enter opens its screen. On this computer both open its screen, and on any other computer its page.
        On a branch, both fold and unfold it. A server or a group of MeshCentral opens in place of the list."""
        node = tree.get_model()[path][0]
        if node.startswith("vm|") and by_mouse():
            self.edit_in_menu(node)
        elif node.split("|")[0] == "meshin":
            GLib.idle_add(self.mesh_enter, node)
        elif tree is self.tree and node.split("|")[0] in COMPUTERS:
            GLib.idle_add(lambda: self.go("desk" if node == "here" and self.shows_here() else node) and False)
        elif tree.row_expanded(path):
            if time.monotonic() - self._opened_at > 0.6:            # the first click of a double click has just opened it
                tree.collapse_row(path)
        else:
            tree.expand_row(path, False)
