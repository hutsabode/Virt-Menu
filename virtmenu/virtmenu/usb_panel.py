"""The list of USB devices below a VM's screen, with one button to add and one to remove what is chosen in it.

It is the same for every VM and in the same place. Everything that is to be said comes below the list and its buttons, never in a window of
its own: what is special about a device while it is chosen, a question before a running VM loses it, and what came of it.
"""
from gi.repository import GLib, Gtk, Pango

from . import usb
from .distro import HOST
from .ui import Scroll, Sunken, add_line, beside, button, label

HINT = "Click a device to choose it. Hold Ctrl to choose several."
LEAST = 1.5                                     # so many lines show at least in a small window, so that the messages under the list, which may ask something, stay in sight


class UsbPanel(Gtk.Box):
    """The list for one VM. It reads the devices again every few seconds while it can be seen."""

    def __init__(self, app, uri, uuid):
        """app: the main window. uri, uuid: the connection and the VM that Add and Remove work for."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.app, self.uri, self.uuid = app, uri, uuid
        self.rows, self.drawn = [], None        # the devices as usb.look() gave them, and what the list was drawn from
        self.looking = self.working = False     # a look at the devices is under way; devices are on their way in or out
        self.filling = False                    # the list is drawn anew, which is no choice of the person
        self.result, self.asked = "", None      # what came of the last press of a button; the question below the list, see ask()
        # The heading: a line, an arrow that folds the part away, and the most important
        # in a few words. So the devices are counted there also while the list is folded.
        self.pack_start(Gtk.Separator(), False, False, 0)
        self.title = Gtk.ToggleButton(relief=Gtk.ReliefStyle.NONE, tooltip_text="Show or hide the USB devices")
        self.arrow, self.head = Gtk.Image(), label("")
        self.head.set_line_wrap(False)
        self.head.set_ellipsize(Pango.EllipsizeMode.END)
        inner = Gtk.Box(spacing=8)
        inner.pack_start(self.arrow, False, False, 0)
        inner.pack_start(self.head, True, True, 0)
        self.title.add(inner)
        self.pack_start(self.title, False, False, 0)
        # Its left edge is that of the buttons above, its right edge that of "More"
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_start=6, margin_end=6, margin_top=6, margin_bottom=8)
        self.pack_start(self.body, False, True, 0)      # it and the list in it fill the height, see PageBox
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.MULTIPLE)
        # Otherwise GTK takes a click for the use of the line, and Ctrl and Shift do not choose several as they do everywhere else
        self.list.set_activate_on_single_click(False)
        self.list.get_accessible().set_name("USB devices")
        self.empty = label("Looking for USB devices…", "dim-label", margin=8)
        self.empty.show()                       # show_all() does not reach the placeholder of a list
        self.list.set_placeholder(self.empty)
        self.list.connect("selected-rows-changed", self.picked)
        # The list reaches down as far as there is room, see PageBox. GTK passes the wish for more
        # height on to everything around the list, and drops it by itself while the list is folded away.
        self.scroll = Scroll(hscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_height=True, vexpand=True)
        self.scroll.add(self.list)
        self.add_it = button("Add", self.add_chosen, tip="Give the chosen devices to this VM")
        self.remove_it = button("Remove", self.remove_chosen, tip=f"Take the chosen devices out of this VM and give them back to {HOST}")
        self.body.pack_start(beside(Sunken(self.scroll), self.add_it, self.remove_it), False, True, 0)
        self.words = label("")
        self.body.pack_start(self.words, False, False, 0)
        self.yes, self.no = button("", self.agreed, "suggested-action"), button("Cancel", self.never_mind)
        self.answers = Gtk.Box(spacing=8, no_show_all=True)
        for b in (self.yes, self.no):
            self.answers.pack_start(b, False, False, 0)
            b.show()
        self.body.pack_start(self.answers, False, False, 0)
        self.title.connect("toggled", self.fold)
        self.unfold()
        self.dress()

    # -- the heading ------------------------------------------------------

    def fold(self, title):
        """The person opened or closed the part. That counts for every VM, so that all of them look the same."""
        self.app.cfg["usb_on_screen"] = title.get_active()
        self.app.save()
        self.unfold()

    def unfold(self):
        """Show the list, or only its heading, as it was chosen last. Called again when this VM's screen opens, because it can have been chosen
        for another one."""
        on = self.app.cfg.get("usb_on_screen", True)
        if self.title.get_active() != on:
            self.title.set_active(on)           # comes back here through fold()
            return
        self.body.set_no_show_all(not on)
        self.body.set_visible(on)
        self.arrow.set_from_icon_name("pan-down-symbolic" if on else "pan-end-symbolic", Gtk.IconSize.BUTTON)

    # -- what the list shows ----------------------------------------------

    def look(self):
        """Read the devices in the background. Returns True, so that it can run as a timer.

        Not while nobody can see the list, and never twice at a time, because libvirt can take long to answer."""
        self.unfold()
        if not self.looking and self.get_mapped():
            self.looking = True

            def got(rows):
                self.looking = False
                self.fill(rows)

            def failed(_e):                     # libvirt is away for the moment. The next look comes by itself
                self.looking = False
            host = self.app.hosts[self.uri]
            self.app.bg(lambda: usb.look(host, self.uuid), got, failed=failed)
        return True

    def fill(self, rows):
        """Draw the devices, if anything about them changed. The chosen ones stay chosen, also when others come and go."""
        names = self.app.cfg.setdefault("usb_names", {})        # for those that a VM should get but that are not plugged in now
        for r in rows:
            r["name"] = r["name"] or names.get(f"{r['vendor']}:{r['product']}") or f"USB device {r['vendor']}:{r['product']}"
        rows = usb.order(rows)
        drawn = [(usb.key(r), r["name"], r["kinds"], usb.state(r)) for r in rows]
        if drawn != self.drawn:
            before = {usb.key(r) for r in self.chosen()}
            places = [c.get_index() for c in self.list.get_selected_rows()]
            self.drawn, self.rows, self.filling = drawn, rows, True
            at = self.scroll.get_vadjustment().get_value()
            for c in self.list.get_children():
                c.destroy()
            for r in rows:
                self.line(r)
            self.list.show_all()
            self.list.unselect_all()            # nothing is chosen at first, so that no press of a button hits a device by accident
            for c in self.list.get_children():
                if c.device in before:
                    self.list.select_row(c)
            self.filling = False
            # The person may have scrolled, so the list stays there. But a device that was just added goes further down in it, and then the
            # list follows, because the buttons still act on that line. Only after the layout is it known where the lines are.
            moved = places != [c.get_index() for c in self.list.get_selected_rows()]
            GLib.idle_add(self.go_to, at, moved, priority=GLib.PRIORITY_LOW)
            if self.asked and not {usb.key(r) for r in self.asked["rows"]} <= {usb.key(r) for r in rows}:
                self.asked = None               # one of the devices that the question is about was pulled out
            self.empty.set_text("No USB devices are plugged in.")
            line = self.list.get_row_at_index(0)
            self.scroll.set_min_content_height(int(line.get_preferred_height()[1] * min(len(rows), LEAST)) if line else -1)
        self.rows = rows
        self.dress()

    def go_to(self, at, moved):
        """Scroll the list back to where it was, and on to the first chosen line if that has moved out of sight."""
        bar, rows = self.scroll.get_vadjustment(), self.list.get_selected_rows()
        bar.set_value(at)
        if moved and rows:
            place = rows[0].get_allocation()
            bar.clamp_page(place.y, place.y + place.height)
        return False

    def line(self, r):
        """Add one device to the list: its name, what it is, and who has it. The name gives way when the window is narrow, because the other two are short."""
        box = Gtk.Box(spacing=12)
        name = Gtk.Label(label=r["name"], xalign=0, ellipsize=Pango.EllipsizeMode.END)
        what = Gtk.Label(label=", ".join(r["kinds"]), xalign=0)
        what.get_style_context().add_class("dim-label")
        box.pack_start(name, False, True, 0)
        box.pack_start(what, False, False, 0)
        box.pack_end(Gtk.Label(label=usb.state(r), xalign=1), False, False, 0)
        row = add_line(self.list, box, opens=True)
        row.set_tooltip_text(f"{r['name']}\n{r['vendor']}:{r['product']}" + (f", port {r['port']}" if r["port"] else ""))
        row.device = usb.key(r)
        return row

    def chosen(self):
        """The devices whose lines are highlighted, as they were at the last look."""
        marked = {c.device for c in self.list.get_selected_rows()}
        return [r for r in self.rows if usb.key(r) in marked]

    def picked(self, _list):
        """The person chose something else. An open question and the last result were about what was chosen before."""
        if not self.filling:
            self.result, self.asked = "", None
            self.dress()

    def dress(self):
        """Bring the heading, the buttons and the words below the list in line with the devices and with what is chosen."""
        self.head.set_markup("<b>USB devices</b>" + (f":  {GLib.markup_escape_text(usb.counted(self.rows))}" if self.drawn is not None else ""))
        rows, asks = self.chosen(), self.asked
        free = not self.working and not asks
        self.add_it.set_sensitive(free and any(map(usb.can_add, rows)))
        self.remove_it.set_sensitive(free and any(map(usb.can_remove, rows)))
        self.words.set_text("\n".join(filter(None, (self.result, asks["text"]))) if asks else self.result or usb.advice(rows) or HINT)
        if asks:
            self.yes.set_label(asks["yes"])
            self.no.set_label(asks["no"])
        self.answers.set_visible(bool(asks))

    # -- the buttons ------------------------------------------------------

    def add_chosen(self):
        """Add was pressed. When a running VM uses a device, that is said first, and nothing happens without a yes. Everything else is taken at once."""
        rows = [r for r in self.chosen() if usb.can_add(r)]
        self.result, self.asked = "", None
        if asks := usb.question(rows):
            self.ask(rows, *asks)
        elif rows:
            self.give(rows)

    def ask(self, rows, text, yes, no="Cancel", **more):
        """Put a question below the list. rows: what goes to the VM after a yes. more: for usb.add() then."""
        self.asked = dict(rows=rows, text=text, yes=yes, no=no, more=more)
        self.dress()

    def agreed(self):
        """The button under the question. What was asked about goes to the VM, exactly as it was then: see usb.add()."""
        asks, self.asked = self.asked, None
        if asks:
            self.give(asks["rows"], **asks["more"])

    def never_mind(self):
        """The other button. After "Does Bluetooth work" it means yes, and then nobody has to answer that again for this adapter."""
        if self.asked and self.asked["more"].get("whole"):
            fine = self.app.cfg.setdefault("usb_fine", [])
            fine += [m for r in self.asked["rows"] if (m := f"{r['vendor']}:{r['product']}") not in fine]
            self.app.save()
        self.asked = None
        self.dress()

    def give(self, rows, **more):
        """Add these devices, and remember their names for the times when they are not plugged in."""
        self.app.cfg.setdefault("usb_names", {}).update({f"{r['vendor']}:{r['product']}": r["name"] for r in rows})
        self.app.save()
        self.work("Adding", "added", usb.add, rows, **more)

    def remove_chosen(self):
        """Remove was pressed. No question: the devices go back to Ubuntu, and Add undoes it."""
        rows = [r for r in self.chosen() if usb.can_remove(r)]
        if rows:
            self.work("Removing", "removed", usb.remove, rows)

    def work(self, doing, done, fn, rows, **more):
        """Do it in the background, one device after the other. The buttons wait meanwhile, and the list is read again whatever came of it."""
        host, self.working = self.app.hosts[self.uri], True
        self.result = f"{doing} {usb.listed([r['name'] for r in rows])}…"
        self.dress()

        def over(result, held=(), went=()):
            self.working, self.result = False, result
            self.dress()
            if held:                            # drives with open files: the person decides whether they are taken all the same
                self.ask([r for r, _why in held], *usb.held_question(held), force=True)
            elif fn is usb.add and (more_to_do := usb.second_try(host, rows, went, self.app.cfg.get("usb_fine", ()))):
                self.ask(*more_to_do, "Unload it and add again", "It works", whole=True)
            self.look()
            self.app.poll()                     # the VM's hardware is listed beside the screen, too
        self.app.bg(lambda: usb.each(fn, host, self.uuid, rows, **more), lambda got: over(usb.outcome(done, *got), got[2], got[0]), failed=lambda e: over(str(e)))
