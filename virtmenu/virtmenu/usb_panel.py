"""The list of USB devices below a VM's screen, with one button to add and one to remove what is chosen in it.

It is the same for every VM and for this computer, and in the same place. The devices of the other computers are in it, too, each with the name of its computer. Everything that is to be said comes below the list and its buttons, never in a window of
its own: what is special about a device while it is chosen, a question before a running VM loses it, and what came of it.
"""
import os
import time

from gi.repository import Gdk, GLib, Gtk, Pango

from . import core, tools_disc, usb, usb_far, usb_record
from .distro import HOST
from .cards import ask_card, choose_path
from .ui import Scroll, Sunken, add_line, beside, button, label, make_menu

HINT = "Click a device to choose it. Hold Ctrl to choose several."
LEAST = 1.5                                     # so many lines show at least in a small window, so that the messages under the list, which may ask something, stay in sight

AWAY = 15                                       # seconds that the line of a device stays when the device is gone, because it may be restarting or on its way
PAIRINGS = ("May virtual-virtman take Bluetooth pairings along? A headset remembers only its last pairing with an adapter, so after a move you would have to forget it and pair it again. With a yes, virtual-virtman reads the "
            "pairing keys of this computer and of each running VM that gets or gives up an adapter, through its guest agent, and replaces older keys there, in Windows' registry or in Linux' Bluetooth files. "
            "The keys are secrets: every VM that has such a pairing gets the newest one. This counts for all VMs. You can change it under Settings > virtual-virtman itself > General.")
MOVING = 180                                    # seconds in which a removed device is chosen by itself in the list of the next VM


class UsbPanel(Gtk.Box):
    """The list for one VM. It reads the devices again every few seconds while it can be seen."""
    # What the list says about a device and what the buttons take. HostUsbPanel has others.
    state, counted, advice, can_add, can_remove = map(staticmethod, (usb.state, usb.counted, usb.advice, usb.can_add, usb.can_remove))
    of_a_vm = True
    asking = False                              # whether the question below the list shows now
    tips = "Give the chosen devices to this VM", f"Take the chosen devices out of this VM and give them back to {HOST}"

    def __init__(self, app, uri, uuid):
        """app: the main window. uri, uuid: the connection and the VM that Add and Remove work for."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.app, self.uri, self.uuid = app, uri, uuid
        self.rows, self.drawn = [], None        # the devices as usb.look() gave them, and whether there was a look yet
        self.looking = self.working = False     # a look at the devices is under way; devices are on their way in or out
        self.anew = True                        # the next look puts the list in order
        self.filling = False                    # the list is drawn anew, which is no choice of the person
        self.result, self.asked = "", None      # what came of the last press of a button; the question below the list, see ask()
        self.away = {}                          # {computer: why its devices are not in the list}
        self.others = []                        # the computers with usbshare or another USB/IP program, see usb_far.look()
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
        self.add_it = button("Add", self.add_chosen, tip=self.tips[0])
        self.remove_it = button("Remove", self.remove_chosen, tip=self.tips[1])
        self.net_it = button("Network…", self.network_menu, tip="USB devices of other computers, and other programs that share them")
        self.log_it = button("Record…", self.record, tip="Everything that happened to the USB devices, step by step, also inside the VM")
        self.tray = beside(Sunken(self.scroll), self.add_it, self.remove_it, self.net_it, self.log_it)
        self.body.pack_start(self.tray, False, True, 0)
        self.one_line = label("X")              # never shown. It tells how high a line of text is
        self.words = label("")
        self.body.pack_start(self.words, False, False, 0)
        self.typed = Gtk.Entry(no_show_all=True)
        self.typed.connect("activate", lambda _e: self.agreed())
        self.body.pack_start(self.typed, False, False, 0)
        self.yes, self.no = button("", self.agreed, "suggested-action"), button("Cancel", self.never_mind)
        self.answers = Gtk.Box(spacing=8, no_show_all=True)
        for b in (self.yes, self.no):
            self.answers.pack_start(b, False, False, 0)
            b.show()
        self.body.pack_start(self.answers, False, False, 0)
        self.title.connect("toggled", self.fold)
        self.list.connect("map", self.shown)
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

    def least(self):
        """The height that it needs to be of use: the heading, and unless it is folded, the list beside its buttons and one line of text. It does not count how many devices or what texts there
        are, so that the list keeps its place, see Screens.words_below()."""
        high = lambda w: w.get_preferred_height()[0]
        top = sum(high(w) for w in self.get_children() if w is not self.body)
        if not self.title.get_active():
            return top
        return top + self.body.get_margin_top() + high(self.tray) + self.body.get_spacing() + high(self.one_line) + self.body.get_margin_bottom()

    def show_question(self):
        """In a low window the question below the list can be out of sight. Scroll to its buttons. The list comes back with the answer, see dress()."""
        scroll = self.get_ancestor(Gtk.ScrolledWindow)
        if scroll and self.asked:
            at = scroll.get_vadjustment()
            at.set_value(at.get_upper())
        return False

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
            host, ways, find = self.app.hosts[self.uri], usb_far.ways(self.app.hosts, self.app.cfg.get("usbip_servers", ())), self.app.cfg.get("usbshare_find", True)

            def read():
                """This computer's own devices first of all. Then those of the others, which can be missing without harm."""
                rows, away, others = usb_far.look(host, self.read(host), ways, self.uuid if self.of_a_vm else "", find)
                GLib.idle_add(lambda: (setattr(self, "away", away), setattr(self, "others", others)) and False)
                return rows
            self.app.bg(read, got, failed=failed)
        return True

    def read(self, host):
        """The devices now. Runs in the background."""
        return usb.look(host, self.uuid)

    def fill(self, rows):
        """Bring the list in line with the devices, line by line.

        A line stays where it is, and chosen if it was, whatever happens to its device. The person presses Remove and then Add, and both buttons have to mean the same line without another
        click. So the list is only put in order when it comes into sight, see shown()."""
        names = self.app.cfg.setdefault("usb_names", {})        # for those that a VM should get but that are not plugged in now
        for r in rows:
            r["name"] = r["name"] or names.get(f"{r['vendor']}:{r['product']}") or f"USB device {r['vendor']}:{r['product']}"
        # The same memory for all lists of this connection, so that a list that is opened while an adapter restarts has it, too
        rows = usb.order(rows + usb.missing(self.app.__dict__.setdefault("usb_seen", {}).setdefault(self.uri, {}), rows, time.monotonic(), AWAY))
        lines = [] if self.anew else self.list.get_children()
        before = {usb.home(r) for r in self.chosen()} if self.anew else set()
        now, more = usb.paired([c.row for c in lines], rows)
        self.filling = True
        if self.anew:
            for c in self.list.get_children():
                c.destroy()
        for c, r in zip(lines, now):
            if r:
                self.write(c, r)
            else:
                c.destroy()
        for r in more:                          # above the first line that comes later in the order, and otherwise at the end
            later = {usb.home(x) for x in rows[rows.index(r) + 1:]}
            at = next((c.get_index() for c in self.list.get_children() if usb.home(c.row) in later), -1)
            self.line(r, at)
        lines = self.list.get_children()
        if self.anew:
            self.list.unselect_all()            # nothing is chosen at first, so that no press of a button hits a device by accident
            on_its_way = self.on_its_way()
            for c in lines:
                if usb.home(c.row) in before | on_its_way:
                    self.list.select_row(c)
            if self.list.get_selected_rows():   # only after the layout is it known where the lines are
                GLib.idle_add(self.go_to_chosen, priority=GLib.PRIORITY_LOW)
        self.anew = self.filling = False
        self.rows, self.drawn = [c.row for c in lines], True
        if self.asked and not {usb.key(r) for r in self.asked["rows"]} <= {usb.key(r) for r in rows}:
            self.asked = None                   # one of the devices that the question is about was pulled out
        self.empty.set_text("No USB devices are plugged in.")
        self.scroll.set_min_content_height(int(lines[0].get_preferred_height()[1] * min(len(lines), LEAST)) if lines else -1)
        self.dress()

    def shown(self, _w):
        """The list comes into sight: put it in order at the next look."""
        self.anew = True

    def on_its_way(self):
        """The devices that were just removed, here or below another VM. They are chosen in the list that the person opens next, because they will want to add them there."""
        rows, when = getattr(self.app, "usb_moving", ((), 0))
        return set(rows) if time.monotonic() - when < MOVING else set()

    def go_to_chosen(self):
        """Scroll to the first chosen line, if it is out of sight."""
        if rows := self.list.get_selected_rows():
            place = rows[0].get_allocation()
            self.scroll.get_vadjustment().clamp_page(place.y, place.y + place.height)
        return False

    def line(self, r, at=-1):
        """Add one device to the list: its name, what it is, and who has it. The name gives way when the window is narrow, because the other two are short. at: its place."""
        box = Gtk.Box(spacing=12)
        name, what, who = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END), Gtk.Label(xalign=0), Gtk.Label(xalign=1)
        what.get_style_context().add_class("dim-label")
        box.pack_start(name, False, True, 0)
        box.pack_start(what, False, False, 0)
        box.pack_end(who, False, False, 0)
        row = add_line(self.list, box, opens=True)
        if at >= 0:
            self.list.remove(row)
            self.list.insert(row, at)
        row.name_, row.what, row.who = name, what, who
        self.write(row, r)
        row.show_all()
        return row

    def write(self, row, r):
        """Write into a line what is known of its device now."""
        row.row = r
        where = f"on {r['far']['title']}" if r.get("far") else f"from {r['from']}" if r.get("from") else ""
        for w, text in ((row.name_, r["name"]), (row.what, ", ".join(filter(None, (*r["kinds"], where, "shared" if r.get("shared") else "")))), (row.who, self.state(r))):
            if w.get_text() != text:
                w.set_text(text)
        row.set_tooltip_text(f"{r['name']}\n{r['vendor']}:{r['product']}" + (f", port {r['port']}" if r["port"] else ""))

    def chosen(self):
        """The devices whose lines are highlighted, as they were at the last look."""
        return [c.row for c in self.list.get_selected_rows()]

    def picked(self, _list):
        """The person chose something else. An open question and the last result were about what was chosen before."""
        if not self.filling:
            self.result, self.asked = "", None
            self.dress()

    def dress(self):
        """Bring the heading, the buttons and the words below the list in line with the devices and with what is chosen."""
        self.head.set_markup("<b>USB devices</b>" + (f":  {GLib.markup_escape_text(self.counted(self.rows))}" if self.drawn is not None else ""))
        rows, asks = self.chosen(), self.asked
        free = not self.working and not asks
        self.add_it.set_sensitive(free and any(map(self.can_add, rows)))
        self.remove_it.set_sensitive(free and any(map(self.can_remove, rows)))
        self.words.set_text("\n".join(filter(None, (self.result, asks["text"]))) if asks else self.result or self.advice(rows) or "\n".join(
            [HINT, *(f"{name}: {why}" if name else why for name, why in self.away.items())]))
        self.typed.set_visible(bool(asks and asks["typed"]))
        self.typed.set_placeholder_text(asks["typed"] if asks and asks["typed"] else "")
        if asks:
            self.yes.set_label(asks["yes"])
            self.no.set_label(asks["no"])
        self.answers.set_visible(bool(asks))
        if bool(asks) != self.asking:
            self.asking = bool(asks)
            if asks:
                GLib.timeout_add(100, self.show_question)       # after the layout
            elif scroll := self.get_ancestor(Gtk.ScrolledWindow):
                scroll.get_vadjustment().set_value(0)

    # -- the buttons ------------------------------------------------------

    def add_chosen(self):
        """Add was pressed. The devices are taken from whoever has them. Only a drive that somebody uses is asked about first, see usb.question()."""
        rows = [r for r in self.chosen() if self.can_add(r)]
        self.result, self.asked = "", None
        if asks := usb.question(rows):
            self.ask(rows, *asks)
        elif rows:
            self.give(rows)

    def ask(self, rows, text, yes, no="Cancel", act=None, typed="", **more):
        """Put a question below the list. rows: what goes to the VM after a yes. more: for usb_far.add() then. act: what a yes does in place of that. typed: the person has to type
        the answer, which is in self.typed then. It is a hint at what to write there."""
        self.asked = dict(rows=rows, text=text, yes=yes, no=no, act=act or self.give, typed=typed, more=more)
        self.dress()

    def agreed(self):
        """The button under the question. What was asked about goes to the VM, exactly as it was then: see usb.add()."""
        asks, self.asked = self.asked, None
        if asks:
            asks["act"](asks["rows"], **{k: v for k, v in asks["more"].items() if k != "otherwise"})      # that one is only for the other button

    def never_mind(self):
        """The other button. After "Does Bluetooth work" it means yes, and then nobody has to answer that again for this adapter."""
        if self.asked and (other := self.asked["more"].get("otherwise")):       # here the other button is an answer as well, and not Cancel
            self.asked = None
            other()
            return
        if self.asked and self.asked["more"].get("whole"):
            fine = self.app.cfg.setdefault("usb_fine", [])
            fine += [m for r in self.asked["rows"] if (m := f"{r['vendor']}:{r['product']}") not in fine]
            self.app.save()
        self.asked = None
        self.dress()

    def give(self, rows, **more):
        """Add these devices."""
        self.remember(rows)
        self.about_pairings(rows, lambda: self.work("Adding", "added", usb_far.add, rows, **more), lambda: self.give(rows, **more))

    def about_pairings(self, rows, go_on, again):
        """Before a VM gets a Bluetooth adapter: may its pairings go along? That changes files in the VM's system and copies secret keys, so it is asked, once for all VMs. The answer
        can be changed under General. go_on: adds the devices. again: begins anew once there is an answer."""
        if not any("Bluetooth" in r["kinds"] for r in rows):
            go_on()
            return
        yes = self.app.cfg.get("bt_pairings")
        if yes is None:
            def said(answer):
                self.app.cfg["bt_pairings"] = answer
                self.app.save()
                again()
            self.ask(rows, PAIRINGS, "Take them along", no="Leave them alone", act=lambda _rows: said(True), otherwise=lambda: said(False))
            return
        self.working, self.result = True, "Preparing the adapter…"
        self.dress()
        host = self.app.hosts[self.uri]

        def told(_got=None):
            self.working = False
            go_on()
        self.app.bg(lambda: usb.carry(host, yes), told, failed=told)

    def remember(self, rows):
        """Keep the names of these devices for the times when they are not plugged in."""
        self.app.cfg.setdefault("usb_names", {}).update({f"{r['vendor']}:{r['product']}": r["name"] for r in rows})
        self.app.save()

    def remove_chosen(self):
        """Remove was pressed. No question: the devices leave whatever has them, and Add undoes it. Only a drive that a VM may run from is asked about."""
        self.take_away([r for r in self.chosen() if self.can_remove(r)])

    def take_away(self, rows):
        work = lambda rows: self.work("Removing", "removed", usb_far.remove, rows)
        self.result, self.asked = "", None
        if asks := usb.crash_question(rows):
            self.ask(rows, *asks, act=work)
        elif rows:
            work(rows)

    # -- the record -------------------------------------------------------

    def record(self):
        """Show what happened to the devices, for when one does not work. It can be copied or saved, to send it to somebody."""
        dlg = ask_card("USB record", self.app)
        dlg.set_default_size(900, 520)
        view = Gtk.TextView(editable=False, monospace=True, margin=10, wrap_mode=Gtk.WrapMode.WORD_CHAR)     # its lines are longer than the window
        sw = Scroll(vexpand=True)
        sw.add(view)
        dlg.get_content_area().pack_start(sw, True, True, 0)
        text = view.get_buffer()

        def read():
            text.set_text("Asking the service, the kernel and the VM…")
            host, uuid, rows = self.app.hosts[self.uri], self.uuid if self.of_a_vm else "", list(self.rows)
            show = lambda said: dlg.get_visible() and text.set_text(said)
            self.app.bg(lambda: usb_record.whole(host, uuid, rows), show, failed=lambda e: show(str(e)))

        def save():
            path = choose_path("Save the USB record", dlg, "Save", Gtk.FileChooserAction.SAVE, name=f"virtmenu-usb-{time.strftime('%Y%m%d-%H%M')}.txt", folder=os.path.expanduser("~"))
            if path:
                try:
                    with open(path, "w", encoding="utf-8") as f:
                        f.write(text.get_property("text"))
                except OSError as e:
                    self.app.message("The record was not saved.", str(e))
        for name, fn in (("Read again", read), ("Copy", lambda: Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(text.get_property("text"), -1)), ("Save…", save)):
            dlg.get_action_area().pack_start(button(name, fn), False, False, 0)
        dlg.add_button("Close", Gtk.ResponseType.CLOSE)
        dlg.connect("response", lambda d, _r: d.destroy())
        dlg.show_all()
        read()

    # -- other computers --------------------------------------------------

    def network_menu(self):
        """What has to do with the network and not with one device. The same entries for every VM and for this computer."""
        servers = self.app.cfg.get("usbip_servers", [])
        own = [r for r in self.chosen() if r["here"] and not r.get("far") and not r.get("from")] if self.app.hosts[self.uri].local else []
        find = self.app.cfg.get("usbshare_find", True)
        items = [("Add a computer with usbshare or USB/IP…", self.new_server)]
        items += [(f"Password for {w['title']}…", lambda w=w: self.new_password(w)) for w in self.others if w["program"] != "USB/IP"]
        items += [(f"Forget {w['title']}", lambda w=w: self.forget(w)) for w in servers + [o for o in self.others if not any(usb_far.same(o, x) for x in servers)]]
        items += [("Don't look for usbshare in the network" if find else "Look for usbshare in the network", lambda: self.set_find(not find)),
                  ("Set up a Windows PC for this…", self.windows_pc),
                  None, ("Share the chosen devices with usbshare and USB/IP…", lambda: self.offer(own), bool(own)),
                  ("Stop sharing the chosen devices with them", lambda: self.work("Changing", "taken back from other programs", self.unshare, own), bool(own))]
        self.menu = make_menu(items, self.net_it)
        self.menu.popup_at_widget(self.net_it, Gdk.Gravity.SOUTH_EAST, Gdk.Gravity.NORTH_EAST, None)

    def windows_pc(self):
        """Save the disc with the helper and usbshare as a file for a real computer, which has no CD drive that virtual-virtman could put it into. In a VM, Insert
        Deskflow CD does that."""
        app = self.app
        if not tools_disc.has_usbshare():
            app.message("usbshare for Windows is not on this computer.", "It comes with the package virtmenu-usbshare. Install that next to virtual-virtman, then try again.")
            return
        path = choose_path("Save the installer for a Windows PC", self, "Save", Gtk.FileChooserAction.SAVE, name="virtual-virtman for Windows.iso",
                           folder=GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOWNLOAD) or os.path.expanduser("~"))
        if not path or os.path.lexists(path) and not app.ask("Replace this file?", f"{path}\n\nThere is one with this name already.", "Replace", danger=True):
            return
        app.bg(lambda: tools_disc.copy_for_pc(path), lambda _r: app.message("The installer for the Windows PC is ready.", f"{path}  ({core.human(os.path.getsize(path))})\n\n"
               "1. Copy it to the PC, for example with a USB stick.\n2. Double-click it there and run virtmenu-helper. If Windows warns that the program is unknown, press More info, then Run anyway: "
               "neither the helper nor usbshare has a paid signature.\n3. Leave USB Device Share ticked and press Install. The window says what that changes in Windows.\n"
               "4. Open USB Device Share on the PC and set a password in its Settings.\n\nvirtual-virtman then finds the PC in the home network by itself. If it asks for the password, this menu takes it.",
               Gtk.MessageType.INFO), "Saving the installer", failed=lambda e: app.message("The installer was not saved.", str(e)))

    def new_server(self):
        self.result = ""
        self.ask_for([], "Which computer shares its USB devices with usbshare or another USB/IP program? Computers of the page Connect are not needed here, and usbshare in the home "
                     "network is usually found by itself.", "Show them", self.add_server, "Name or address, such as 192.168.1.20")

    def ask_for(self, rows, text, yes, act, hint, secret=False):
        """ask() for something that is to be typed. secret: a password, which shows as dots."""
        self.typed.set_text("")
        self.typed.set_visibility(not secret)
        self.ask(rows, text, yes, act=act, typed=hint)
        self.typed.grab_focus()

    def new_password(self, w):
        self.result = ""
        self.ask_for([], f"The password that is set in usbshare on {w['title']}. It is kept on this computer, where only root can read it.", "Use it",
                     lambda _rows: self.tell(usb_far.password, w, self.typed.get_text()), "Password", secret=True)

    def tell(self, fn, *args):
        """Something about another computer that is no device. The list shows what came of it."""
        def done(_got):
            self.result = ""
            self.dress()
            self.look()

        def failed(e):
            self.result = str(e)
            self.dress()
        self.app.bg(lambda: fn(*args), done, failed=failed)

    def set_find(self, on):
        self.app.cfg["usbshare_find"] = on
        self.app.save()
        self.look()

    def add_server(self, _rows):
        """The name was typed."""
        try:
            w = usb_far.server(self.typed.get_text())
        except usb_far.GpuError as e:
            self.result = str(e)
            self.dress()
            return
        have = self.app.cfg.setdefault("usbip_servers", [])
        if w not in have:
            have.append(w)
            self.app.save()
        self.result = f"The devices of {w['title']} appear in the list as soon as it answers."
        self.dress()
        self.look()

    def forget(self, w):
        """Also its password and its certificate. One with usbshare that is in the home network is found again, without them."""
        self.app.cfg["usbip_servers"] = [x for x in self.app.cfg.get("usbip_servers", []) if not usb_far.same(x, w)]
        self.app.save()
        self.tell(usb_far.password, w, None)

    def offer(self, rows):
        self.result = ""
        self.ask_for(rows, f"Computers in your home network can then take {usb.listed([r['name'] for r in rows])} while no VM uses {'it' if len(rows) == 1 else 'them'}. With a password, only "
                     "usbshare can, and only with that password. Without one, everybody there can, also programs that don't encrypt, and then others could read along. The password counts for "
                     "everything that this computer shares in this way. Computers of the page Connect don't need any of this.", "Share",
                     lambda rows: self.work("Sharing", "shared", lambda _host, _uuid, r, words=self.typed.get_text(): self.do_share(r, words), rows), "Password, or nothing", secret=True)

    @staticmethod
    def do_share(r, words):
        usb_far.share([r], True, words)
        return "usbshare finds this computer by itself. Other programs need its address, port 3240." if not words else "usbshare finds this computer by itself, and asks for the password."

    @staticmethod
    def unshare(_host, _uuid, r):
        usb_far.share([r], False)
        return ""

    def work(self, doing, done, fn, rows, **more):
        """Do it in the background, one device after the other. The buttons wait meanwhile, and the list is read again whatever came of it."""
        host, self.working = self.app.hosts[self.uri], True
        self.result = f"{doing} {usb.listed([r['name'] for r in rows])}…"
        self.dress()

        def over(result, held=(), went=()):
            self.working, self.result = False, result
            if fn is usb_far.remove:
                self.app.usb_moving = [usb.home(r) for r in rows if r["name"] in went], time.monotonic()
            elif went:
                self.app.usb_moving = (), 0
            self.dress()
            if held:                            # drives with open files: the person decides whether they are taken all the same
                again = dict(act=lambda rows, **m: self.work(doing, done, fn, rows, **m)) if fn is usb_far.bring_back else {}
                self.ask([r for r, _why in held], *usb.held_question(held), force=True, **again)
            elif fn is usb_far.add and (more_to_do := usb.second_try(host, rows, went, self.app.cfg.get("usb_fine", ()))):
                self.ask(*more_to_do, "Unload it and add again", "It works", whole=True)
            self.look()
            self.app.poll()                     # the VM's hardware is listed beside the screen, too
        self.app.bg(lambda: usb.each(fn, host, self.uuid, rows, **more), lambda got: over(usb.outcome(done, *got), got[2], got[0]), failed=lambda e: over(str(e)))


class HostUsbPanel(UsbPanel):
    """The same list below this computer's own screen. Add and Remove mean the same as below a VM's: the device comes to the computer whose screen shows, or it leaves it.

    So Add brings a device back from the VM that has it, and Remove gives it to a VM, which the person chooses."""
    state, counted, advice, can_add, can_remove = map(staticmethod, (usb.state_here, usb.counted_here, usb.advice_here, usb.can_come, usb.can_go))
    of_a_vm = False                             # self.uuid is only the VM that was chosen last
    tips = "Bring the chosen devices back to this computer from the VMs that have them", "Give the chosen devices to a VM"
    there, vms = (), {}                         # what the last look found, for the rows of the VM that is chosen

    def __init__(self, app, uri):
        super().__init__(app, uri, "")

    def read(self, host):
        rows, there, vms = usb.look_here(host)
        GLib.idle_add(lambda: (setattr(self, "there", there), setattr(self, "vms", vms)) and False)
        return rows

    def add_chosen(self):
        """Back to this computer, from whoever has them. Only a drive that somebody uses is asked about first."""
        rows = [r for r in self.chosen() if self.can_add(r)]
        self.result, self.asked = "", None
        if asks := usb.question(rows):
            self.ask(rows, *asks, act=self.take)
        elif rows:
            self.take(rows)

    def take(self, rows):
        self.work("Bringing", "brought here", usb_far.bring_back, rows)

    def remove_chosen(self):
        """A menu with the VMs opens at the button. One that is off gets the device when it starts. What a VM or another computer has is taken away there first."""
        if used := [r for r in self.chosen() if usb.user(r)]:
            self.take_away(used)
            return
        rows = {usb.key(r) for r in self.chosen() if self.can_remove(r)}
        vms = sorted(self.vms.items(), key=lambda x: (not x[1]["on"], x[1]["name"].casefold()))
        if not rows:
            return
        back = [r for r in self.chosen() if usb.key(r) in rows and r.get("from")]
        if not vms and not back:
            self.result = "There is no VM yet that could get it."
            self.dress()
            return
        home = [(f"Back to {usb.listed(sorted({r['from'] for r in back}))}", lambda: self.work("Giving back", "given back", usb_far.give_back, back)), None] if back else []
        self.menu = make_menu(home + [(v["name"] + ("" if v["on"] else "  (off, gets it when it starts)"), lambda u=uuid: self.give_to(u, rows)) for uuid, v in vms], self.remove_it)
        self.menu.popup_at_widget(self.remove_it, Gdk.Gravity.SOUTH_EAST, Gdk.Gravity.NORTH_EAST, None)

    def give_to(self, uuid, keys):
        """The VM was chosen. From here on it is the same as Add below the screen of that VM, with its rows."""
        self.uuid, self.result = uuid, ""
        rows = [r for r in usb.table(self.there, uuid, self.vms) if usb.key(r) in keys] if uuid in self.vms else []
        known = {usb.key(r): r for r in self.rows}
        for r in rows:
            r.update({k: known[usb.key(r)][k] for k in ("name", "from", "link") if known.get(usb.key(r), {}).get(k)})
        if rows:
            self.give(rows)

    def give(self, rows, **more):
        """Also for the questions that can follow, about a drive with open files and about Bluetooth. self.uuid is still the same VM then."""
        self.remember(rows)
        vm = self.vms.get(self.uuid, dict(name="the VM", on=True))
        self.about_pairings(rows, lambda: self.work("Giving away", f"given to {vm['name']}" + ("" if vm["on"] else ", which gets it when it starts"), usb_far.add, rows, **more), lambda: self.give(rows, **more))

    def ask(self, rows, text, *answers, **more):
        """The questions about a VM's devices speak of the button Add. Here a device goes to a VM with Remove."""
        super().ask(rows, text if more.get("act") else text.replace("press Add again", "press Remove again"), *answers, **more)
