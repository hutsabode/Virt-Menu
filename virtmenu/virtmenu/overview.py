"""What is known about the chosen VM: on the page beside the list of all VMs, and under the pages of Networking and Computer."""
from gi.repository import GLib, Gtk

from . import core, notebook
from .graphs import vm_sampler
from .here import HERE
from .vm_pages import memory_held
from .ui import EDGE, BETWEEN, Page, Scroll, button, clear, label, row


def in_pairs(lines):
    """A small table of (what, value), two of them beside each other, so that it takes little height. The same word is written once."""
    grid, half = Gtk.Grid(row_spacing=4, column_spacing=14), (len(lines) + 1) // 2
    for i, (what, value) in enumerate(lines):
        x, y = i // half * 2, i % half
        w = label(value)
        w.set_selectable(True)
        w.set_hexpand(True)
        w.set_yalign(0)
        w.set_width_chars(8)                   # a long name takes a second line and does not make the page wider
        name = label("" if y and lines[i - 1][0] == what else what, "dim-label")
        name.set_line_wrap(False)
        name.set_yalign(0)
        grid.attach(name, x, y, 1, 1)
        grid.attach(w, x + 1, y, 1, 1)
    return grid


class OverviewPages:
    """A part of the window: the page vms|…, and what is under other pages. Both follow the cursor in the list, see Menu.point()."""
    overview = None                             # the places that change, while the information shows
    looking = 0                                 # counts, so that a slow answer about a VM is dropped when the cursor has moved on
    soon = 0                                    # the timer of follow_cursor()
    clicked_line = ""                       # the line of a running VM or of this computer that was just clicked, see clicked_vm()

    def page_vms(self, uri):
        """The page itself. Its first part is about the computer that has the cursor, and changes in place. The VMs with their state and the boxes for the start with the computer are only in the list, see Menu.rows_run()."""
        p = Page("Virtual machines")
        places = self.fill_information(p.box, p.box.get_children()[0])
        # These come from the background, and only where there is something to say.
        clash, held, more = p.add_row(label("", "caution")), p.add_row(label("", "dim-label")), p.add_row(row())
        for w in (clash, held, more):
            w.set_no_show_all(True)
        self.start_overview(p, dict(places, uri=uri, clash=clash, held=held, more=more))
        return p

    @staticmethod
    def fill_information(box, title):
        """Put the information in a box, below its title. Returns the places that change."""
        about = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.pack_start(about, False, False, 0)
        return dict(title=title, about=about)

    def start_overview(self, w, places):
        """Keep the places of the information up to date from now on, for as long as the widget w is there."""
        self.overview = dict(places, page=w)
        w.connect("destroy", lambda w: self.overview and self.overview["page"] is w and setattr(self, "overview", None))
        self.fill_overview()
        self.every(self.cfg["interval"], self.measure_chosen)

    # -- the same under Networking and Computer ----------------------------

    def make_under(self):
        """The room under the page. It scrolls when it gets too little height."""
        self.under = Scroll(hscrollbar_policy=Gtk.PolicyType.AUTOMATIC, propagate_natural_height=True, no_show_all=True)
        return self.under

    def fill_under(self):
        """A page opened. Under those of Networking and Computer is the information about the chosen VM. It stays while the person goes from
        one of these pages to the next, so that nothing flickers."""
        inside = self.under.get_child()
        if self.focus[0] not in ("net", "pc") or (self.current or "").startswith("soundgraph"):     # that drawing needs the whole height
            self.under.hide()
            if inside:
                inside.destroy()
            return
        if inside:
            self.fit_under()                    # the setting for it may be another one since the last page
            self.every(self.cfg["interval"], self.measure_chosen)       # each page starts without timers
            return
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=BETWEEN, margin=16, margin_start=EDGE, margin_end=EDGE)
        title = label("", "section")
        box.pack_start(title, False, False, 0)
        places = self.fill_information(box, title)
        both = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        both.pack_start(Gtk.Separator(), False, False, 0)
        both.pack_start(box, True, True, 0)
        self.under.add(both)
        both.show_all()
        self.under.get_child().show()
        self.fit_under()                        # shows it, where there is room enough
        self.start_overview(self.under.get_child(), places)

    def on_overview(self):
        """Whether the information shows now, on the page of all VMs or under another one. It stays behind a display that opens."""
        return bool(self.overview) and bool(self.focus) and ((self.current or "").startswith("vms|") or self.focus[0] in ("net", "pc") and bool(self.under.get_child()))

    def follow_cursor(self):
        """The cursor went to another computer. Wait a moment, because the arrow keys can pass many of them. A screen takes a little longer to come
        up, so that no connection is made to VMs that the cursor only passes."""
        if self.soon:
            GLib.source_remove(self.soon)

        def now():
            if self.naming is not None:         # a double click: the title is being typed in the list, which must not change now
                return True
            self.soon = 0
            line, self.clicked_line = self.clicked_line, ""
            if line and line == self.chosen():          # else the arrow keys have moved on since the click
                screen = "desk" if line == HERE else line if line.startswith(("there|", "remote|")) else f"screen|{'|'.join(self.vm_of(line))}"
                if self.current != screen:
                    self.show_main(screen)
                    return False
            if self.follows():
                self.show_main()                # with the information, the warnings and the AI that belong to it
                return False
            if self.on_overview():
                self.fill_overview()
            if self.advice_subject() != self.advised:       # the warnings and the AI are about the same computer
                self.show_advice()
            return False
        self.soon = GLib.timeout_add(300 if self.clicked_line or self.follows() else 120, now)

    def clicked_vm(self, node):
        """A line of the list was clicked with the left button. When it is a VM that runs, or this computer, its screen comes up in place of whatever is open: the AI,
        Networking, a new VM, the information or another page of the same VM. A page with something unsaved asks first. The arrow keys, and a click
        on a VM that is off, leave such pages open. node: the line's id, or "" beside the lines."""
        at = self.vm_of(node) if node.startswith("vm|") else None
        v = self.vm(*at) if at else None
        self.clicked_line = node if v and v["state"] in ("running", "paused") or node == HERE and self.shows_here() or node.startswith("there|") or node in self.panes else ""
        if self.clicked_line:
            self.follow_cursor()                # opens it after the moment in which a second click would make this a double click

    def fill_overview(self):
        """Bring the page in line with the cursor and with the news from libvirt."""
        o = self.overview
        node = self.chosen() or ""
        kind, *args = node.split("|")
        v = self.vm(*args[:2]) if kind == "vm" else None
        self.looking += 1
        n = self.looking
        if v:
            o["title"].set_text(f"{v['name']}  ({core.shown(v['state'])})")
            o["sample"] = vm_sampler(self.hosts[args[0]], args[1])
            read = lambda: self.vm_facts(*args)
        elif kind == "later":                   # what there is to know about it is on its own page
            o["title"].set_text(self.store[self.nodes[node].get_path()][1])
            o["sample"], read = None, lambda: []
        elif kind == "dos":
            o["title"].set_text(self.dos_machine(args[0])[0]["name"])
            o["sample"], read = None, lambda lines=self.dos_facts(*args): lines
        elif self.listing == "mesh":            # one of MeshCentral's computers, or all of them while none is chosen
            o["title"].set_text(self.store[self.nodes[node].get_path()][1] if node else "MeshCentral computers")
            o["sample"], read = None, lambda lines=self.mesh_lines(node): lines
        else:
            o["title"].set_text("Virtual machines")
            o["sample"], read = None, self.computer_facts

        def got(lines):
            if n != self.looking or not self.overview:
                return
            clear(o["about"])
            if lines:
                o["about"].pack_start(in_pairs(lines), False, False, 0)
            if kind in ("mesh", "later", "dos"):
                o["about"].pack_start(label("Launch opens it."), False, False, 0)
            o["now"] = label("")
            o["now"].set_no_show_all(True)      # until it is measured, and for as long as the VM is off
            o["about"].pack_start(o["now"], False, False, 0)
            o["about"].show_all()
            self.measure_chosen()
        self.bg(read, got, failed=lambda e: got([("Not readable now", str(e))]))
        uri = o.get("uri")
        if uri is None:                         # under another page, what goes for all VMs together would only take room
            return
        if self.listing == "mesh":              # and it has nothing to do with these computers
            for k in ("clash", "held", "more"):
                o[k].hide()
            return
        vms = self.data[uri]["vms"] if isinstance(self.data.get(uri), dict) else []

        def tell(w, text):
            if w.get_parent():
                w.set_text(text)
                w.set_visible(bool(text))
        if any(x.get("boot") for x in vms):     # two that need the same thing: only one of them would run
            self.bg(self.hosts[uri].boot_clashes, lambda found: tell(o["clash"], "\n".join(f"{a} and {b} both use {what}, so only one of them can run at a time." for a, b, what in found)), failed=lambda _e: None)
        else:
            tell(o["clash"], "")
        if self.hosts[uri].local:
            self.bg(self.hosts[uri].in_use, lambda now: tell(o["held"], memory_held(now)), failed=lambda _e: None)

        def offer(found):
            if o["more"].get_parent():
                clear(o["more"])
                if found:
                    o["more"].pack_start(button(f"Add a VNC screen to {len(found)} VM{'s' if len(found) > 1 else ''}…", lambda: self.add_vnc(uri, found)), False, False, 0)
                    for w in o["more"].get_children():
                        w.show_all()
                o["more"].set_visible(bool(found))
        self.bg(lambda: self.without_vnc(uri), offer, failed=lambda _e: None)

    def measure_chosen(self):
        """What the chosen VM uses at this moment, in one line. The graphs are on its page Performance."""
        o = self.overview
        if not o or not self.on_overview():
            return bool(o)
        sample, line = o.get("sample"), o.get("now")
        if sample and line:
            def got(now):
                if line.get_parent():
                    text = ",  ".join(f"{t} {x[1]}" for t, x in now.items() if x[1] != "off")
                    line.set_text(f"In use now:  {text}")
                    line.set_visible(bool(text))
            self.bg(sample, got, failed=lambda _e: None)
        return True

    def vm_facts(self, uri, uuid):
        """What a VM is, for the page beside the list: [(what, value)]. Runs in the background."""
        return [(what, text) for what, text, _key in self.vm_lines(uri, uuid)] + (
            [("Addresses", ", ".join(core._try(lambda: self.hosts[uri].addresses(uuid), [])) or "none reported yet")] if self.vm(uri, uuid)["state"] == "running" else []) + notebook.lines(f"vm:{uuid}")

    def computer_facts(self):
        """The same for this computer, while no VM is chosen."""
        on = [v for d in self.data.values() if isinstance(d, dict) for v in d["vms"]]
        return [("VMs", f"{len(on)}, {sum(v['state'] == 'running' for v in on)} running"), *self.computer_lines()]
