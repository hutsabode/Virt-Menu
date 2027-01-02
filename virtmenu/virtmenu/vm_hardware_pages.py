"""The page Hardware of a VM, which works like virt-manager's: the list of its parts at the left with Add Hardware below it, the chosen part at the right with the views Details and XML, and
Remove, Cancel and Apply below that. What a choice changes is in vm_hardware.py, and Add Hardware in vm_hardware_add.py.

It differs from virt-manager in two things, both on purpose. The view XML has this program's own editor, which shows a change side by side before it is saved. And nothing is grey only to protect
the person: what can do harm is said before it is done, and then it is their choice."""
import os

from gi.repository import Gdk, GLib, Gtk, Pango

from . import compare, core, display, firmware
from . import vm_hardware as hw
from . import vm_hardware_more as more
from .cards import Card, yes_or_cancel
from .details import mib
from .devices import get
from .graphs import VM_GRAPHS, Graphs, vm_sampler
from .ui import ABOVE, BETWEEN, SIDE, Form, Page, OnOff, Scroll, Sunken, XmlPage, button, clear, label, make_menu, open_menu, pretty, row

DEFAULT = ("", "Hypervisor default")
CACHE = [DEFAULT, "none", "writethrough", "writeback", "directsync", "unsafe"]
# In the lists below, virt-manager's own choices come first and in its order. The rarer ones that only this program offers follow them.
DISCARD = [DEFAULT, "ignore", "unmap"]
ACTIONS = [("reset", "Forcefully reset the guest"), ("shutdown", "Gracefully shutdown the guest"), ("poweroff", "Forcefully power off the guest"), ("pause", "Pause the guest"),
           ("dump", "Dump guest memory core"), ("none", "No action"), ("inject-nmi", "Send the guest an NMI")]
SOUNDS = [("ich6", "HDA (ICH6)"), ("ich9", "HDA (ICH9)"), ("ac97", "AC97"), ("usb", "USB audio"), ("virtio", "VirtIO"), ("es1370", "ES1370")]
VIDEOS = [(m, hw.video_name(m)) for m in ("vga", "bochs", "qxl", "virtio", "vmvga", "ramfb", "none", "cirrus")]
WATCHDOGS = [(m, m.upper()) for m in ("i6300esb", "ib700", "diag288")] + [("itco", "iTCO, built into Q35")]
CHIPSETS = [("q35", "Q35"), ("pc", "i440FX")]
READERS = [("passthrough", "Passthrough"), ("host", "Host")]
SCREENS = [("spice", "Spice server"), ("vnc", "VNC server")]
ADDRESSES = [DEFAULT, ("127.0.0.1", "Localhost only"), ("0.0.0.0", "All interfaces")]
POLICIES = [DEFAULT, "mandatory", "optional", "requisite"]
FOLDERS = [("virtiofs", "virtiofs"), ("", "virtio-9p")]
USB = [("usb3", "USB 3"), ("ich9-ehci1", "USB 2"), DEFAULT, ("nec-xhci", "USB 3, NEC"), ("piix3-uhci", "USB 1.1")]
SCSI = [("virtio-scsi", "VirtIO SCSI"), DEFAULT, ("lsilogic", "LSI Logic"), ("lsisas1068", "LSI SAS 1068"), ("megasas", "MegaRAID SAS")]
# What a drive can be connected to, by what it is
BUSES = {"disk": ("ide", "sata", "scsi", "sd", "usb", "virtio"), "cdrom": ("ide", "sata", "scsi", "usb"), "floppy": ("fdc",), "lun": ("scsi",)}
TITLES = dict(disk="Virtual Disk", interface="Virtual Network Interface", input="Virtual Input Device", sound="Sound Device", video="Video", watchdog="Watchdog", controller="Controller",
              filesystem="Filesystem", smartcard="Smartcard Device", redirdev="Redirected device", tpm="TPM Device", rng="Random Number Generator", panic="Panic Notifier", vsock="VirtIO VSOCK",
              serial="Serial Device", parallel="Parallel Device", console="Console Device", channel="Channel Device")
SHARED_FIRST = "You may need to 'Enable shared memory' on the 'Memory' screen."
SHARED_TOO = "This also turns on 'Enable shared memory' on the 'Memory' screen, because virtiofs needs it."
# What a page changes that is not in the definition, or is changed by a way of its own
BESIDE = {"name": "The name of the VM changes.", "autostart": "Whether the VM starts with the computer changes.", "path": "What is in the drive changes."}
LATER = "These changes will take effect after the next guest shutdown."


NARROW = 28                                     # characters that a field shows at least. Beside the list there is less room than on other pages


def bus_choices(caps, device, now=""):
    """The connections for such a drive: those that QEMU has, or the usual ones when it does not say."""
    has = caps.values("devices/disk", "bus")
    return [(b, hw.BUSES[b]) for b in BUSES.get(device, ()) if not has or b in has or b == now]


def nic_models(root, now=""):
    """The network cards: first those that suit this VM's kind of board, then the others, which work on it as well."""
    out = [DEFAULT, "virtio", *(["e1000e", "e1000", "rtl8139"] if hw.chipset(root) == "q35" else ["rtl8139", "e1000", "e1000e"])]
    return out + ([now] if now and now not in out else [])


def render_nodes():
    """[(path, text)] of the graphics cards here that can draw for a VM."""
    top = "/dev/dri/by-path"
    return [("", "Auto"), *((f"{top}/{n}", n.removeprefix("pci-").removesuffix("-render")) for n in sorted(os.listdir(top) if os.path.isdir(top) else ()) if n.endswith("-render"))]


class Sheet(Page):
    """The fields of one part. It remembers which of them the person has touched, because only those are saved, as in virt-manager."""

    def __init__(self, title, told=lambda: None):
        """told: called after every change."""
        super().__init__(title)
        self.told, self.ready = told, False             # not ready while the fields get their first values
        self.sets, self.touched = {}, set()             # {what: (set_… function, reads the value)}, and what was touched
        self.live = None                                # makes what a running VM gets at once, see vm_hardware.save()
        self.wrong = lambda: ""                         # says what is missing or can't be, before anything is saved
        self.risks = lambda _h: []                      # [text] of what can go wrong, asked in the background before saving
        self.files = lambda: []                         # paths that the VM must be allowed to read
        self.after = {}                                 # {what: fn(host)} for a change that is none of the definition
        self.then = None                                # called when all is saved
        self.section()

    def section(self, title="", folded=None):
        """The next fields stand under this heading. folded: they are in a fold, as virt-manager has its advanced options, and it is closed (True) or open (False)."""
        self.form = Form()
        if folded is None:
            if title:
                self.heading(title)
            return self.add_row(self.form)
        fold = Gtk.Expander(label=title, expanded=not folded)
        self.form.set_margin_top(6)
        self.form.set_margin_start(12)
        fold.add(self.form)
        return self.add_row(fold)

    def touch(self, *what):
        if self.ready:
            self.touched.update(what)
            self.told()

    def sets_to(self, what, fn, read):
        """What the field, or several of them together, change in the definition."""
        self.sets[what] = fn, read

    def _field(self, key, w, signal, fn, what):
        form = self.form
        if fn:
            self.sets_to(key, fn, lambda: form[key])
        w.connect(signal, lambda *_: self.touch(what or key))
        return w

    def entry(self, key, text, value, fn=None, what="", **more):
        """what: this field belongs to several that are saved together, under this name."""
        return self._field(key, self.form.entry(key, text, value, **more), "changed", fn, what)

    def spin(self, key, text, value, low, high, fn=None, what="", **more):
        return self._field(key, self.form.spin(key, text, value, low, high, **more), "value-changed", fn, what)

    def check(self, key, text, value, fn=None, what="", **more):
        return self._field(key, self.form.check(key, text, value, **more), "toggled", fn, what)

    def combo(self, key, text, choices, value, fn=None, what="", **more):
        w = self.form.combo(key, text, choices, value, **more)
        if more.get("free"):
            w.get_child().set_width_chars(NARROW)
        for cell in w.get_cells():                      # a long name, such as that of a network, must not push the page wider than the room beside the list
            cell.set_property("width-chars", min(cell.get_property("width-chars"), NARROW))
        return self._field(key, w, "changed", fn, what)

    def path(self, key, text, value, fn=None, what="", **more):
        box = self.form.path(key, text, value, **more)
        box.entry.set_width_chars(NARROW)
        self._field(key, box.entry, "changed", fn, what)
        return box

    def fact(self, text, value):
        """What can only be read. It can be copied."""
        w = label(value or "-")
        w.set_selectable(True)
        self.form._add(text, text, w, "")
        return w

    def warn(self, text=""):
        """A line for a warning, which can come and go."""
        w = label(text, "caution", no_show_all=True)
        w.set_visible(bool(text))
        self.add_row(w)

        def say(text):
            w.set_text(text)
            w.set_visible(bool(text))
        return say

    def edits(self):
        """[(set_… function, value)] of the touched fields, in the order of the page."""
        return [(fn, read()) for what, (fn, read) in self.sets.items() if what in self.touched]


class HardwareView(Gtk.Box):
    """The page. app: the window."""

    def __init__(self, app, uri, uuid, key):
        super().__init__(spacing=BETWEEN, margin=8)
        self.app, self.uri, self.uuid, self.h, self.key = app, uri, uuid, app.hosts[uri], key
        self.sheet = self.root = self.caps = None
        self.filling = False                            # the list is being filled, so that its signals mean nothing
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.BROWSE)
        self.list.connect("row-selected", self.chose)
        self.list.connect("button-press-event", self.clicked)
        self.list.connect("popup-menu", lambda _w: self.menu(None))
        inside = self.scroll = Scroll(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
        inside.add(self.list)
        self.unseen = False                             # whether the chosen line still has to be scrolled to, see reveal()
        self.list.connect_after("size-allocate", lambda *_: GLib.idle_add(self.reveal) if self.unseen else None)
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        left.pack_start(Sunken(inside, "Hardware"), True, True, 0)
        left.pack_start(button("Add Hardware", self.add_new), False, False, 0)
        self.pack_start(left, False, False, 0)
        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.stack = Gtk.Stack(hexpand=True, vexpand=True)
        self.details, self.xml = (Gtk.Box(orientation=Gtk.Orientation.VERTICAL) for _ in range(2))
        self.stack.add_titled(self.details, "settings", "Details")
        self.stack.add_titled(self.xml, "xml", "XML")
        right.pack_start(Gtk.StackSwitcher(stack=self.stack, halign=Gtk.Align.CENTER), False, False, 0)
        right.pack_start(self.stack, True, True, 0)
        self.remove_b = button("Remove", self.remove)
        self.cancel_b, self.apply_b = button("Cancel", self.show_part), button("Apply", self.apply, "suggested-action")
        self.acts = Gtk.Box(spacing=6)
        self.acts.pack_start(self.remove_b, False, False, 0)
        self.acts.pack_end(self.apply_b, False, False, 0)
        self.acts.pack_end(self.cancel_b, False, False, 0)
        self.compare_b = button("Show changes…", self.compare)
        self.acts.pack_end(self.compare_b, False, False, 0)
        right.pack_start(self.acts, False, False, 0)
        self.pack_start(right, True, True, 0)
        self.connect("destroy", self.gone)
        self.after_show = [self.begin]

    def gone(self, _w):
        if self.app.hardware_view is self:
            self.app.hardware_view = None

    # -- reading the VM ------------------------------------------------------

    def begin(self):
        """The page is in the window now. The list needs only the definition. What the computer can do takes longer the first time, and comes in the background."""
        self.app.hardware_view = self
        self.stack.set_visible_child_name("xml" if self.app.detail_xml else "settings")
        self.stack.connect("notify::visible-child-name", self.turned)
        self.take(self.h.xml(self.uuid))
        self.app.bg(lambda: (hw.ask_caps(self.h, self.root), hw.networks(self.h)), self.learned, failed=lambda _e: self.learned((hw.Caps(), [])))
        self.app.every(2, self.look)

    def learned(self, found):
        if not self.in_destruction() and self.get_parent():
            self.caps, self.nets = found
            self.show_part()

    looking = False

    def look(self):
        """Every two seconds: did something change the VM, such as another program, or did it start or stop? The page follows, unless the person is in the middle of a change."""
        if self.looking or self.caps is None or self.busy():
            return True
        self.looking, was = True, (self.state, hw.ET.tostring(self.root))

        def seen(x):
            self.looking = False
            state, root = x
            if self.get_parent() and not self.busy() and (state, hw.ET.tostring(root)) != was:
                self.take(root)
                self.show_part()
        self.app.bg(lambda: (core.state_of(self.h.dom(self.uuid)), self.h.xml(self.uuid)), seen, failed=lambda _e: setattr(self, "looking", False))
        return True

    def busy(self):
        """Whether the person has changed something here that is not saved."""
        ed = self.app.editor
        return bool(self.sheet and self.sheet.touched) or ed is not None and ed.text != ed.original

    def take(self, root):
        """A new definition. The list keeps the chosen part, or goes back to the overview when that is gone."""
        self.root, self.state = root, core.state_of(self.h.dom(self.uuid))
        parts = hw.rows(root)
        at = hw.place(root, self.key)
        if not at and self.key in hw.WITHOUT:           # a link to a kind of which the VM has nothing yet
            GLib.idle_add(lambda add=hw.WITHOUT[self.key]: (self.get_parent() and self.app.go(f"addhardware|{self.uri}|{self.uuid}|{add}")) and False)
        if at != self.key:
            self.key = at or "overview"
            self.app.current = f"hardware|{self.uri}|{self.uuid}|{self.key}"
            self.app.hardware_at[self.uuid] = self.key
            self.app.mark_parts()
        self.filling = True
        have = self.list.get_children()
        if [(r.key, r.text) for r in have] != [(k, t) for k, t, _i in parts]:
            for r in have:
                r.destroy()
            for key, text, icon in parts:
                line = Gtk.Box(spacing=8, margin_start=SIDE, margin_end=SIDE, margin_top=ABOVE, margin_bottom=ABOVE)
                line.pack_start(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.MENU), False, False, 0)
                line.pack_start(Gtk.Label(label=text, xalign=0, ellipsize=Pango.EllipsizeMode.END, width_chars=20, max_width_chars=24, tooltip_text=text), True, True, 0)
                r = Gtk.ListBoxRow()
                r.key, r.text = key, text
                r.add(line)
                self.list.add(r)
            self.list.show_all()
        self.mark()
        self.filling = False

    def mark(self):
        """The line of the part that is shown gets the highlight."""
        self.list.select_row(next(r for r in self.list.get_children() if r.key == self.key))
        GLib.idle_add(self.reveal)

    def reveal(self, *_):
        """Scroll the list to that line, because a link can lead to a part far down. The lines have their places only once the list was drawn, which calls this again."""
        line = self.list.get_selected_row()
        if line is None or self.in_destruction():
            return False
        place, adj = line.get_allocation(), self.scroll.get_vadjustment()
        if place.height > 1 and adj.get_page_size() > 1:
            adj.clamp_page(place.y, place.y + place.height)
            self.unseen = False
        else:
            self.unseen = True
        return False

    @property
    def on(self):
        return self.state not in ("shut off", "crashed", "no state")

    # -- the list ------------------------------------------------------------

    def chose(self, _list, line):
        """Another line was clicked. With changes on the page, the person decides about them first."""
        if self.filling or line is None or line.key == self.key:
            return
        want = line.key

        def there():
            self.key = want
            self.filling = True
            self.mark()
            self.filling = False
            self.app.current = f"hardware|{self.uri}|{self.uuid}|{want}"
            self.app.hardware_at[self.uuid] = want
            self.show_part()

        def decide():
            if self.leave(there):
                there()
            elif self.key != want:
                self.filling = True
                self.mark()
                self.filling = False
            return False
        GLib.idle_add(decide) if self.busy() else there()           # a question waits for its answer, which a signal of GTK must not

    def leave(self, then=None):
        """Whether the part can be left. As in virt-manager, changes can be applied on the way out: that takes a moment, so then() goes on when it is done, and this is False."""
        ed = self.app.editor
        if ed is not None and ed.text != ed.original:
            if not self.app.ask("Leave without saving?", f"Your changes to {ed.what} are lost.", "Leave"):
                return False
            self.app.editor = None
        if not (self.sheet and self.sheet.touched):
            return True
        said = self.app.ask("There are unapplied changes. Would you like to apply them now?", "Discard goes on without them.", "Apply", other="Discard")
        if said is True:
            self.apply(then)
        elif said:
            self.sheet.touched.clear()
        return said == "other"

    def clicked(self, _w, ev):
        if ev.button != 3 or ev.type != Gdk.EventType.BUTTON_PRESS:
            return False
        line = self.list.get_row_at_y(int(ev.y))
        if line:
            self.list.select_row(line)
        self.menu(ev)
        return True

    def menu(self, ev):
        m = make_menu([("Add Hardware", self.add_new, True), ("Remove Hardware", self.remove, self.dev() is not None)], self.list)
        open_menu(m, ev, self.list)
        return True

    def add_new(self):
        self.app.go(f"addhardware|{self.uri}|{self.uuid}")

    def dev(self):
        """The device that the page is about, or None."""
        return hw.find(self.root, self.key)

    # -- the part --------------------------------------------------------------

    def show_part(self):
        """Fill the right side anew. Cancel does the same, because that brings back what is saved."""
        self.sheet = self.app.editor = None
        self.app.typed = False
        clear(self.details)
        clear(self.xml)
        dev = self.dev()
        if self.caps is None:
            self.details.pack_start(label("Loading…", "dim-label"), False, False, 12)
        else:
            self.sheet = Sheet(TITLES.get(dev.tag) or hw.OTHERS.get(dev.tag, dev.tag) if dev is not None else next(t for k, t, _i in hw.TOP if k == self.key), self.show_buttons)
            make = getattr(self, "part_" + (dev.tag if dev is not None else self.key), self.part_other)
            make(self.sheet, dev) if dev is not None else make(self.sheet)
            self.details.pack_start(self.sheet, True, True, 0)
            self.sheet.ready = True
        self.details.show_all()
        if self.stack.get_visible_child_name() == "xml":
            self.show_xml()
        self.show_buttons()

    def show_buttons(self):
        """Apply and Cancel light up with the first change. In the XML the editor has buttons of its own."""
        some = bool(self.sheet and self.sheet.touched)
        self.cancel_b.set_sensitive(some)
        self.apply_b.set_sensitive(some)
        self.compare_b.set_sensitive(some)
        self.remove_b.set_visible(self.dev() is not None)
        self.acts.set_visible(self.stack.get_visible_child_name() == "settings")

    def turned(self, *_):
        """The person changed between Details and XML."""
        xml = self.stack.get_visible_child_name() == "xml"
        self.app.detail_xml = xml

        def go():
            if xml:
                if not self.app.editor:
                    self.show_xml()
            elif not self.busy():
                self.show_part()
            self.show_buttons()

        def decide():
            if self.leave(self.show_part):
                self.show_part()
            else:
                self.stack.set_visible_child_name("settings")
            return False
        GLib.idle_add(decide) if xml and self.sheet and self.sheet.touched else go()

    def show_xml(self):
        """This program's own editor: the device's XML, or the whole definition on a page about the VM itself, as in virt-manager."""
        clear(self.xml)
        dev, app = self.dev(), self.app
        if dev is not None:
            was, key = hw.copy.deepcopy(dev), self.key

            def define(text):
                new, root = hw.ET.fromstring(text), self.h.xml(self.uuid)
                if new.tag != was.tag:
                    raise core.HostError(f"Keep the outer <{was.tag}> element. To swap it for another kind of device, remove it and add the new one.")
                old = hw.find(root, key)
                if old is None or not hw.same(old, was):
                    raise core.HostError(hw.MOVED)
                self.h.update_device(self.uuid, list(root.find("devices")).index(old), new)
        else:
            def define(text):
                if hw.ET.fromstring(text).findtext("uuid") != self.uuid:
                    raise core.HostError("Keep the uuid line as it is. Changing it would create a second VM.")
                self.h.define(text)
        what = "the XML of " + (hw.part_name(dev, 1) if dev is not None else "the VM")
        notes = [(LATER, "caution")] if self.on else []
        ed = app.approved_editor(hw.ET.tostring(dev if dev is not None else self.root, encoding="unicode"), what, define, notes)
        ed.what = what
        page = XmlPage(ed)
        self.xml.pack_start(page, True, True, 0)
        self.xml.show_all()
        app.editor = ed

    # -- Apply and Remove --------------------------------------------------------

    def compare(self):
        """Show side by side what Apply would do to the definition. virt-manager can't. Nothing is saved before the person says so there."""
        s = self.sheet
        if s.wrong():
            self.app.message("This can't be applied yet.", s.wrong(), Gtk.MessageType.INFO)
            return
        edits, was = s.edits(), self.dev()
        was = hw.copy.deepcopy(was) if was is not None else None
        beside = [BESIDE[what] for what in s.after if what in s.touched]

        def work():
            old = self.h.xml(self.uuid)
            new = hw.copy.deepcopy(old)
            hw.change(new, self.key, was, edits)
            return [pretty(hw.ET.tostring(x, encoding="unicode")) for x in (old, new)]

        def show(both):
            if self.sheet is not s:                     # the person went on to another part meanwhile
                return
            if both[0] == both[1]:
                self.app.message("There is nothing to compare.", " ".join(beside) or "The fields have the values that the VM has already.", Gtk.MessageType.INFO)
            elif compare.review(self.app, "Apply these changes?", "“Now” is what the VM has. The other side is what Apply makes of it. To write it yourself, use the view XML.",
                                [compare.Change(s.box.get_children()[0].get_text(), *both, language="xml", about="The VM's definition in libvirt.", fixed=True)], "Apply", notes=beside):
                self.apply()
        self.app.bg(work, show, "Working out the change")

    def apply(self, then=None):
        """Save what was changed. then: go on with this when all went well. If not, the person stays on the part with everything that they typed."""
        s, h = self.sheet, self.h
        if s.wrong():
            self.app.message("This can't be applied yet.", s.wrong(), Gtk.MessageType.INFO)
            return
        edits, was, key = s.edits(), self.dev(), self.key
        was = hw.copy.deepcopy(was) if was is not None else None
        after = [fn for what, fn in s.after.items() if what in s.touched]

        def work():
            for fn in after:            # first, because they find the part by what it is called now
                fn(h)
            dev = hw.find(h.xml(self.uuid), key) if after and was is not None else was      # they may have changed it, so save() must not take that for a change by someone else
            why = hw.save(h, self.uuid, key, dev, edits, s.live) if edits and (dev is not None or was is None) else ""
            return why, h.xml(self.uuid)

        def saved(x):
            why, root = x
            self.app.poll()
            if not self.get_parent():
                return
            s.touched.clear()
            self.take(root)
            if s.then:
                s.then()
            if why:
                self.app.message(LATER, why, Gtk.MessageType.INFO)
            then() if then else self.show_part()

        def asked(risks):
            if risks and not self.app.ask("Apply it all the same?", "\n\n".join(risks), "Apply it", danger=True):
                return
            self.app.with_access(self.uri, s.files(), lambda: self.app.bg(work, saved, "Applying"))
        self.app.bg(lambda: s.risks(h), asked)

    def remove(self):
        """Ask, and take the part out. For a disk the question also has a tick for deleting its file, as in virt-manager."""
        dev = self.dev()
        if dev is None:
            return
        name = next(r.text for r in self.list.get_children() if r.key == self.key)
        path = get(dev, "source/@file") if dev.tag == "disk" and dev.get("device", "disk") == "disk" else ""
        words = [w for w in (
            "This VM has a display, but no other video card. Without one the display stays black." if dev.tag == "video" and len(self.root.findall("devices/video")) == 1
            and self.root.find("devices/graphics") is not None else "",
            "libvirt gives every PC such a mouse and keyboard, so it comes back by itself." if dev.tag == "input" and dev.get("bus") == "ps2" else "",
            "These use it, and may not work without it: " + ", ".join(x.rsplit(" on ", 1)[0] for x in hw.on_controller(self.root, dev)) + "." if dev.tag == "controller"
            and hw.on_controller(self.root, dev) else "",
            "The VM needs this controller. libvirt puts one back if something is connected to it." if dev.tag == "controller" and dev.get("type") == "pci" else "",
            "The keys in this TPM go with it. If the VM's disk is locked with BitLocker, its recovery key is needed afterwards." + (" A Windows PIN stops working, too: sign in with the password once, and set a new PIN." if firmware.is_windows(self.root) else "")
            if dev.tag == "tpm" else "") if w]
        dlg = Card(f"Remove {name}?", self.app)
        area = dlg.get_content_area()
        area.set_spacing(8)
        area.add(label("\n\n".join(["Are you sure you want to remove this device?", *words])))
        tick, keep = OnOff(f"Also delete the file {path}"), label("", "caution", no_show_all=True)
        if path:
            area.add(tick)
            area.add(keep)

            def known(disks):
                why = next((d["keep"] for d in disks if d["path"] == path), "")
                if why and not keep.in_destruction():
                    keep.set_text(f"Deleting it would do harm elsewhere: {why}.")
                    keep.show()
            self.app.bg(lambda: self.h.storage(self.uuid), known, failed=lambda _e: None)
        yes_or_cancel(dlg, "Remove", "destructive-action", Gtk.ResponseType.CANCEL)
        said, erase = dlg.run(), path and tick.get_active()
        dlg.destroy()
        if said != Gtk.ResponseType.OK:
            return
        was, key = hw.copy.deepcopy(dev), self.key

        def work():
            left = hw.remove(self.h, self.uuid, key, was)
            if erase and left:
                raise core.HostError(f"The disk is out of the VM's definition, but the running VM still has it, so its file was not deleted. {left}")
            if erase:
                self.h._delete_file(path)
            return left

        def gone(left):
            self.app.poll()
            if self.get_parent():
                self.sheet.touched.clear()
                self.app.editor = None
                self.take(self.h.xml(self.uuid))
                self.show_part()
            if left:
                self.app.message("This change will take effect after the next guest shutdown.", left, Gtk.MessageType.INFO)

        def failed(e):
            gone("")
            self.app.message(f"Removing {name} did not work.", str(e))
        self.app.bg(work, gone, f"Removing {name}", failed)

    # -- the pages about the VM ------------------------------------------------------

    def part_overview(self, s):
        root, app = self.root, self.app
        v = app.vm(self.uri, self.uuid) or {}
        t = root.find("os/type")
        s.section("Basic Details")
        s.entry("name", "Name", root.findtext("name"), hint="Shut the VM down to rename it." if self.on else "")
        basic = s.form
        s.after["name"] = lambda h: h.rename(self.uuid, basic["name"])
        s.fact("UUID", self.uuid)
        s.fact("Status", core.shown(v.get("state", self.state)).capitalize())
        title = s.entry("title", "Title", root.findtext("title") or "", hw.set_words("title"))
        title.set_hexpand(True)
        words = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, accepts_tab=False, left_margin=6, top_margin=4)
        words.get_buffer().set_text(root.findtext("description") or "")
        box = Scroll(min_content_height=64)
        box.add(words)
        s.form._add("description", "Description", Sunken(box, "Description", hexpand=True), "")
        read = lambda: words.get_buffer().get_text(*words.get_buffer().get_bounds(), True).strip()
        s.sets_to("description", hw.set_words("description"), read)
        words.get_buffer().connect("changed", lambda *_: s.touch("description"))
        s.section("Hypervisor Details")
        f = s.form
        s.fact("Hypervisor", {"kvm": "KVM", "qemu": "QEMU TCG"}.get(root.get("type"), root.get("type")))
        s.fact("Architecture", t.get("arch"))
        s.fact("Emulator", root.findtext("devices/emulator"))
        s.combo("chipset", "Chipset", CHIPSETS if t.get("arch") in ("x86_64", "i686") else [], hw.chipset(root), hw.set_chipset)
        osel = root.find("os")
        now = root.findtext("os/loader") if osel.get("firmware") != "efi" and firmware.kind(root) != firmware.BIOS else firmware.kind(root)
        loaders = [p for p in dict.fromkeys([*self.caps.loaders(), *([now] if now.startswith("/") else [])])]
        s.combo("firmware", "Firmware", [(k, firmware.NAMES[k]) for k in (firmware.BIOS, firmware.UEFI, firmware.SECURE)] + [(p, f"UEFI {t.get('arch')}: {p}") for p in loaders], now)

        def put_firmware(x, _dev, want):
            if want.startswith("/"):
                hw.set_loader(x, None, want)
                return
            if firmware.kind(x) == want and x.find("os").get("firmware") != "efi":      # the same kind, but from now on libvirt chooses the file
                hw.drop_loader(x)
            try:
                firmware.change(x, want, firmware.tpm(x), self.uri.endswith("/system"))
            except firmware.CannotChange as e:
                raise core.HostError(str(e)) from e
        s.sets_to("firmware", put_firmware, lambda: f["firmware"])
        more.firmware_notes(self, s, f)

        def risks(h):
            """What may not start any more. The disks tell which firmware their system was installed with."""
            out = []
            if "chipset" in s.touched:
                out.append("Another chipset is like moving the disk into another computer. Linux usually starts as before. Windows can ask for a new activation, or not find its disk. "
                           "Hardware that you passed through gets another place in the VM.")
            want = f["firmware"]
            if "firmware" in s.touched:
                if h.dom(self.uuid).hasManagedSaveImage(0):
                    out.append("This VM was saved while it ran, and that state belongs to the old firmware. Run it and shut it down first, or it may not come up again.")
                if not want.startswith("/"):
                    out += [text for level, text in more.about_firmware(self, want) if level == "bad"]
            return out
        s.risks = risks
        s.wrong = lambda: "The VM needs a name." if not basic["name"] else "Shut the VM down before you rename it." if "name" in s.touched and self.on else ""

        def live(d):
            """Title and description count at once, the rest at the next start."""
            hw.live_words(basic["title"] if "title" in s.touched else None, read() if "description" in s.touched else None)(d)
            return "The chipset and the firmware change when the VM starts the next time." if s.touched & {"chipset", "firmware"} else ""
        s.live = live

    def part_os(self, s):
        s.section()
        now = hw.system_id(self.root)
        box = s.combo("os", "Operating System", [(now, now or "Unknown")], now, free=True, hint="Type a part of the name, and choose from the list.")
        found = {}
        s.sets_to("os", hw.set_system, lambda: found.get(box.get_active_text() or "", (box.get_active_text() or "").strip()))
        s.wrong = lambda: "" if not (t := (box.get_active_text() or "").strip()) or t in found or "://" in t else "libosinfo does not know this system. Choose one from the list."

        def loaded(systems):
            if s.in_destruction() or not box.get_parent():
                return
            s.ready = False
            box.remove_all()
            store = Gtk.ListStore(str)
            for short, name, ident in systems:
                text = f"{name} ({short})"
                found[text] = ident
                box.append_text(text)
                store.append([text])
                if ident == now:
                    box.get_child().set_text(text)
            # The whole name is searched, so that "11" finds Windows 11
            done = Gtk.EntryCompletion(model=store, minimum_key_length=1)
            done.set_text_column(0)
            done.set_match_func(lambda _c, typed, it: typed.lower() in store[it][0].lower())
            box.get_child().set_completion(done)
            s.ready = True
        self.app.bg(hw.systems, loaded, failed=lambda _e: None)
        s.live = lambda _d: ""                          # only a note, which changes nothing in the VM
        s.add_row(label("This is only a note in the VM's definition. It decides which hardware is suggested for the VM.", "dim-label"))

    def part_performance(self, s):
        names = dict(zip(VM_GRAPHS, ("CPU usage", "Memory usage", "Disk I/O", "Network I/O"), strict=True))
        g = s.add_row(Graphs(list(names.values()), 1))       # below each other, as in virt-manager, and so they fit beside the list
        ask = vm_sampler(self.h, self.uuid)
        sample = lambda: {names[k]: x for k, x in ask().items()}

        def turn():
            if s.in_destruction() or self.sheet is not s:
                return False
            self.app.sample_into(g, sample)
            return True
        self.app.sample_into(g, sample)
        self.app.every(self.app.cfg["interval"], turn)

    def part_cpu(self, s):
        root, caps = self.root, self.caps
        s.fact("Logical host CPUs", str(caps.cpus or "unknown"))
        most = int(root.findtext("vcpu") or 1)
        many = s.spin("vcpus", "vCPU allocation", int(get(root, "vcpu/@current") or most), 1, 1024, what="vcpus")
        crowd = s.warn()
        s.section("Configuration")
        f, now = s.form, hw.cpu_now(root)
        is_host = now in ("host-passthrough", "host-model")
        copy_b = s.check("host", "Copy host CPU configuration" + (f" ({now})" if is_host else ""), is_host, what="model")
        modes = [("app-default", "Application Default"), ("", "Hypervisor Default"), ("clear", "Clear CPU configuration"), "host-model", "host-passthrough", "maximum"]
        s.combo("model", "Model", [*modes, *(m for m in caps.models() if m != now), *([now] if now and now not in hw.CPU_MODES else [])], now, what="model", free=True)
        if not now:
            f.rows["model"][1].get_child().set_text("Hypervisor Default")
        s.check("secure", "Enable available CPU security flaw mitigations", hw.is_secure(root, caps.security), what="model",
                hint="" if caps.security else "This computer has none to pass on: it needs none, or it lacks an update.")

        def model():
            want = f["model"]
            want = (now if is_host else "host-passthrough") if f["host"] else "host-passthrough" if want == "app-default" else "" if want == "clear" else want
            return want, f["secure"], caps.security
        s.sets_to("model", hw.set_cpu, model)
        shape = root.find("cpu/topology")
        s.section("Topology", folded=shape is None)
        top = s.form
        by_hand = s.check("topology", "Manually set CPU topology", shape is not None, what="topology")
        for k in ("sockets", "cores", "threads"):
            s.spin(k, k.capitalize(), int(shape.get(k, 1)) if shape is not None else 1, 1, 1024, what="topology")
        s.sets_to("topology", hw.set_topology, lambda: (top["sockets"], top["cores"], top["threads"]) if top["topology"] else None)

        def follow(*_):
            f.show_rows(not f["host"], "model", "secure")
            for k in ("sockets", "cores", "threads"):
                top.rows[k][1].set_sensitive(top["topology"])
            if not s.ready:                             # the page only shows what the VM has
                pass
            elif top["topology"]:                       # then the number of CPUs is what these three give
                many.set_value(top["sockets"] * top["cores"] * top["threads"])
            else:                                       # what QEMU does without: a socket for each
                top.rows["sockets"][1].set_value(many.get_value_as_int())
            crowd("Overcommitting vCPUs can hurt performance." if caps.cpus and many.get_value_as_int() > caps.cpus else "")
        for w in (copy_b, by_hand):
            w.connect("toggled", follow)
        for k in ("sockets", "cores", "threads"):
            top.rows[k][1].connect("value-changed", follow)

        def fewer(_w):
            """The number itself was changed. With a topology it can only be smaller than what that gives, and the VM can then grow to the rest."""
            if not top["topology"]:
                follow()
            crowd("Overcommitting vCPUs can hurt performance." if caps.cpus and many.get_value_as_int() > caps.cpus else "")
        many.connect("value-changed", fewer)
        follow()
        more.cpu(self, s, many, top, by_hand)

    def part_memory(self, s):
        root, caps = self.root, self.caps
        s.fact("Total host memory", f"{caps.memory} MiB" if caps.memory else "unknown")
        now = s.spin("now", "Current allocation (MiB)", mib(root, "currentMemory"), 64, 16777216, hw.set_memory, step=128)
        most = s.spin("most", "Maximum allocation (MiB)", mib(root), 64, 16777216, hw.set_most_memory, step=128)
        # The present amount can't be above the limit, so each takes the other along
        now.connect("value-changed", lambda _w: most.get_value() < now.get_value() and most.set_value(now.get_value()))
        most.connect("value-changed", lambda _w: most.get_value() < now.get_value() and now.set_value(most.get_value()))
        s.check("shared", "Enable shared memory", hw.shares_memory(root), hw.set_shared)
        s.live = lambda d: (hw.live_memory(now.get_value_as_int(), most.get_value_as_int())(d) if s.touched & {"now", "most"} else "") or (
            "This counts from the next start on." if s.touched & {"shared", "balloon"} else "")
        more.memory(self, s, now, most)

    def part_boot(self, s):
        root, h = self.root, self.h
        s.section("Autostart")
        s.check("autostart", "Start virtual machine on host boot up", core._try(lambda: h.dom(self.uuid).autostart(), False))
        s.after["autostart"] = lambda h, f=s.form: h.dom(self.uuid).setAutostart(1 if f["autostart"] else 0)
        s.section("Boot device order")
        s.check("menu", "Enable boot menu", get(root, "os/bootmenu/@enable") == "yes", hw.set_boot_menu)
        store = Gtk.ListStore(str, str, str, bool)
        for line in hw.boot_order(root):
            store.append(line)
        view = Gtk.TreeView(model=store, headers_visible=False)
        tick, icon, text = Gtk.CellRendererToggle(), Gtk.CellRendererPixbuf(), Gtk.CellRendererText()
        for cell, attr, n in ((tick, "active", 3), (icon, "icon-name", 2), (text, "text", 1)):
            view.append_column(Gtk.TreeViewColumn("", cell, **{attr: n}))
        tick.connect("toggled", lambda _c, path: (store[path].__setitem__(3, not store[path][3]), s.touch("order")))

        def move(step):
            _m, it = view.get_selection().get_selected()
            other = (store.iter_next if step > 0 else store.iter_previous)(it) if it else None
            if other:
                store.swap(it, other)
                s.touch("order")
        inside = Scroll(min_content_height=130)
        inside.add(view)
        acts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, valign=Gtk.Align.CENTER)
        for name, words, step in (("go-up-symbolic", "Move up", -1), ("go-down-symbolic", "Move down", 1)):
            b = Gtk.Button.new_from_icon_name(name, Gtk.IconSize.BUTTON)
            b.set_tooltip_text(words)
            b.get_accessible().set_name(words)
            b.connect("clicked", lambda _b, step=step: move(step))
            acts.add(b)
        both = s.add_row(Gtk.Box(spacing=8))
        both.pack_start(Sunken(inside, "Boot device order"), True, True, 0)
        both.pack_start(acts, False, False, 0)
        s.sets_to("order", hw.set_boot_order, lambda: [r[0] for r in store if r[3]])
        has = any(root.findtext(f"os/{x}") for x in ("kernel", "initrd", "cmdline", "dtb"))
        s.section("Direct kernel boot", folded=not has)
        f = s.form
        direct = s.check("direct", "Enable direct kernel boot", has, what="kernel")
        parts = [("kernel", "Kernel path"), ("initrd", "Initrd path"), *([("dtb", "DTB path")] if root.findtext("os/dtb") or root.find("os/type").get("arch") not in ("x86_64", "i686") else [])]
        for k, words in parts:
            s.path(k, words, root.findtext(f"os/{k}") or "", what="kernel", browse=h.local)
        s.entry("cmdline", "Kernel args", root.findtext("os/cmdline") or "", what="kernel", width=NARROW)
        tags = [k for k, _w in parts] + ["cmdline"]

        def put_kernel(x, _dev, texts):
            for tag, value in texts.items():
                hw.set_os(tag)(x, None, value)
        s.sets_to("kernel", put_kernel, lambda: {k: f[k] if f["direct"] else "" for k in tags})
        grey = lambda *_: [f.rows[k][1].set_sensitive(f["direct"]) for k in tags]
        direct.connect("toggled", grey)
        grey()
        s.wrong = lambda: "" if not f["direct"] or f["kernel"] else "Cannot set initrd without specifying a kernel path." if f["initrd"] else \
            "Cannot set kernel arguments without specifying a kernel path." if f["cmdline"] else ""
        s.files = lambda: [f[k] for k in tags[:-1] if f["direct"]] if "kernel" in s.touched else []

    # -- the pages of the devices ------------------------------------------------------

    def part_disk(self, s, d):
        device, app = d.get("device", "disk"), self.app
        path = next((v for k, v in (d.find("source").attrib if d.find("source") is not None else {}).items() if k in ("file", "dev", "dir", "volume", "name")), "")
        f = s.form
        if device in ("cdrom", "floppy"):
            s.path("path", "Source path", path, browse=self.h.local, hint="Leave it empty for no disc." if device == "cdrom" else "Leave it empty for no floppy.")
            s.after["path"] = lambda h: h.change_media(self.uuid, get(d, "target/@dev"), f["path"])
            s.files = lambda: [f["path"]] if "path" in s.touched else []
        else:
            s.fact("Source path", path)
        s.fact("Device type", dict(cdrom="CDROM", lun="LUN Passthrough").get(device, device.capitalize()) + f" {get(d, 'target/@dev')}")
        now = get(d, "target/@bus")
        s.combo("bus", "Disk bus", bus_choices(self.caps, device, now), now, hw.set_bus)
        size = s.fact("Storage size", "")
        if path:
            def sized(x):
                if not size.in_destruction():
                    size.set_text(f"{x / 2 ** 30:.2f} GiB" if x else "unknown")
            app.bg(lambda: hw.disk_size(self.h, self.uuid, d, path), sized)
        s.section("Advanced options", folded=True)
        s.combo("cache", "Cache mode", CACHE, get(d, "driver/@cache"), hw.set_at("driver/@cache"))
        s.combo("discard", "Discard mode", DISCARD, get(d, "driver/@discard"), hw.set_at("driver/@discard"))
        s.check("readonly", "Readonly", get(d, "readonly/?"), hw.set_at("readonly/?"))
        s.check("shareable", "Shareable", get(d, "shareable/?"), hw.set_at("shareable/?"))
        if now == "usb":
            s.check("removable", "Removable", get(d, "target/@removable") == "on", hw.set_at("target/@removable", "on", "off"))
        s.entry("serial", "Serial", get(d, "serial/#"), hw.set_at("serial/#"))
        s.risks = lambda _h: ["The system in the VM needs a driver for the new connection before it can start from this disk. Windows has none for VirtIO and SCSI until you install it. If it "
                              "does not start any more, change this back."] if "bus" in s.touched and device == "disk" else []
        more.disk(self, s, d)

    def extras(self, s, d):
        """What this program can do with a device beyond virt-manager. It stands below virt-manager's own fields."""
        make = more.BY_KIND.get(d.tag)
        if make:
            make(self, s, d)

    def part_other(self, s, d):
        """A kind that virt-manager leaves out. Its settings are in its XML, except for what more.BY_KIND has."""
        for k, v in d.attrib.items():
            s.fact(k.capitalize(), v)
        self.extras(s, d)
        s.add_row(label("Its settings are in the view XML.", "dim-label"))

    def part_interface(self, s, d):
        self.nic_fields(s, d)
        s.combo("model", "Device model", nic_models(self.root, get(d, "model/@type")), get(d, "model/@type"), hw.set_model("model/@type"))
        s.entry("mac", "MAC address", get(d, "mac/@address"), hw.set_at("mac/@address"), width=20)
        ip = s.fact("IP address", "Unknown")

        def ask():
            def got(found):
                if not ip.in_destruction():
                    ip.set_text("\n".join(found) or "Unknown")
            self.app.bg(lambda: hw.addresses(self.h, self.uuid, get(d, "mac/@address")), got, failed=lambda _e: None)
        s.form._add("again", "", row(button("Refresh IP address", ask)), "")
        ask()
        s.check("link", "Link state: active", get(d, "link/@state") != "down", hw.set_link)
        f = s.form
        s.wrong = lambda: s.nic_wrong() or ("" if hw.re.fullmatch(r"([0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}", f["mac"]) else "A MAC address looks like 52:54:00:12:34:56.")
        self.extras(s, d)

    def nic_fields(self, s, d=None):
        """The network that a card is plugged into. The new cards of Add Hardware have the same fields."""
        nets, f = {n: (t, g, on) for n, t, g, on in self.nets}, s.form
        kind = d.get("type") if d is not None else "network"
        name = (get(d, "source/@network") or get(d, "source/@bridge") or get(d, "source/@dev")) if d is not None else next(iter(["default"] if "default" in nets else nets), "")
        choices = [(f"net:{n}", t) for n, (t, _g, _on) in nets.items()]
        if kind == "network" and name and name not in nets:
            choices.append((f"net:{name}", f"Virtual network '{name}' (missing)"))
        choices += [("bridge", "Bridge device..."), ("direct", "Macvtap device..."), ("vdpa", "vDPA device...")]
        now = f"net:{name}" if kind == "network" and name else kind if kind != "network" else "bridge"
        if now not in [c[0] for c in choices]:
            choices.append((now, f"{now.capitalize()} networking" if now != "user" else "Usermode networking"))
        box = s.combo("source", "Network source", choices, now, what="source")
        here = sorted(os.listdir("/sys/class/net")) if self.h.local else []
        plugs = {"bridge": [n for n in here if os.path.isdir(f"/sys/class/net/{n}/bridge")], "direct": [n for n in here if os.path.exists(f"/sys/class/net/{n}/device")]}
        named = s.combo("device", "Device name", sorted({*plugs["bridge"], *plugs["direct"]}), name if kind != "network" else "", what="source", free=True)
        group = s.combo("portgroup", "Portgroup", [("", "")], None, what="source")
        note = s.warn()

        def show(*_):
            want = f["source"]
            f.show_rows(want in ("bridge", "direct", "vdpa"), "device")
            was, s.ready = s.ready, False
            for w, items, value in ((named, plugs.get(want, []), None), (group, ["", *(nets.get(want[4:], ("", (), 0))[1] if want.startswith("net:") else ())], get(d, "source/@portgroup") if d is not None else "")):
                w.remove_all()
                for x in items:
                    w.append(x, x)
                if value is not None:
                    w.set_active_id(value)
            f.show_rows(len(group.get_model()) > 1, "portgroup")
            s.ready = was
            note("In most configurations, macvtap does not work for host to guest network communication." if want == "direct" else "")
        box.connect("changed", show)
        show()

        def source():
            want = f["source"]
            return ("network", want[4:], f["portgroup"]) if want.startswith("net:") else (want, f["device"] if want in ("bridge", "direct", "vdpa") else "", "")
        s.sets_to("source", hw.set_nic_source, source)
        s.nic_wrong = lambda: "Type the name of the device that the card is plugged into." if f["source"] in ("bridge", "direct", "vdpa") and not f["device"] else ""
        return source

    def part_input(self, s, d):
        s.fact("Type", hw.input_name(d))
        if d.get("type") in ("tablet", "mouse"):
            s.fact("Mode", "Absolute Movement" if d.get("type") == "tablet" else "Relative Movement")

    def part_graphics(self, s, d):
        s.box.get_children()[0].set_text(f"{hw.screen_name(d.get('type'))} Server")
        self.screen_fields(s, d)
        self.extras(s, d)

    def screen_fields(self, s, d=None):
        """The fields of a display, also for a new one. Returns a function with all answers: (type, listen, port or 0, password or None, (OpenGL, its card))."""
        f, d = s.form, d if d is not None else hw.tree("graphics", dict(type="spice", port="-1", autoport="yes"))
        kind = s.combo("type", "Type", SCREENS, d.get("type"), hw.set_screen)
        way = s.combo("listens", "Listen type", [("address", "Address"), ("none", "None")], hw.listens(d), what="listen")
        s.combo("address", "Address", ADDRESSES, d.get("listen") or get(d, "listen/@address"), what="listen")
        s.sets_to("listen", hw.set_listen, lambda: "none" if f["listens"] == "none" else f["address"])
        number = int(d.get("port") or -1)
        auto = d.get("autoport") == "yes" or number < 1
        auto_b = s.check("auto", "Port: Auto", auto, what="port")
        s.spin("port", "Port", 5900 if auto else number, 1, 65535, what="port")
        s.sets_to("port", lambda root, dev, n: hw.listens(dev) == "none" or hw.set_port(root, dev, n), lambda: 0 if f["auto"] else f["port"])
        secret = d.get("passwd")
        lock = s.check("locked", "Password", secret is not None, what="passwd")
        text = s.entry("passwd", "", secret or "", what="passwd", secret=True, width=20)
        text.get_style_context().add_class("private")       # in no report, also while it shows
        eye = f.check("eye", "Show password")
        eye.connect("toggled", lambda _w: text.set_visibility(f["eye"]))

        def put_password(_root, dev, word):
            dev.attrib.pop("passwd", None)
            if word is not None:
                dev.set("passwd", word)
        s.sets_to("passwd", put_password, lambda: f["passwd"] if f["locked"] else None)
        s.check("gl", "OpenGL", get(d, "gl/@enable") == "yes", what="gl")
        nodes, node = render_nodes() if self.h.local else [("", "Auto")], get(d, "gl/@rendernode")
        s.combo("node", "Graphics card for OpenGL", nodes, node, what="gl")
        s.sets_to("gl", lambda root, dev, x: dev.get("type") == "spice" and hw.set_gl(root, dev, x), lambda: (f["gl"], f["node"]))
        note = s.warn()

        def show(*_):
            none = f["listens"] == "none"
            f.show_rows(not none, "address", "auto")
            f.show_rows(not none and not f["auto"], "port")
            f.show_rows(f["type"] in ("spice", "vnc"), "locked")
            f.show_rows(f["locked"] and f["type"] in ("spice", "vnc"), "passwd", "eye")
            f.show_rows(f["type"] == "spice", "gl")
            f.show_rows(f["type"] == "spice" and f["gl"], "node")
            words = []
            if f["type"] == "spice" and f["gl"]:
                if get(self.root, "devices/video/model/acceleration/@accel3d") != "yes":
                    words.append("Spice GL requires VirtIO graphics configured with accel3d.")
                if not none:
                    words.append("Spice GL requires graphics listen=none.")
            if f["address"] == "0.0.0.0" and not none and not f["locked"]:
                words.append("Without a password, everyone on your network can see and control this VM.")
            note("\n".join(words))
        for w in (kind, way, f.rows["address"][1]):
            w.connect("changed", show)
        for w in (auto_b, lock, f.rows["gl"][1]):
            w.connect("toggled", show)
        show()
        return lambda: (f["type"], "none" if f["listens"] == "none" else f["address"], 0 if f["auto"] else f["port"], f["passwd"] if f["locked"] else None, (f["gl"], f["node"]))

    def part_sound(self, s, d):
        s.combo("model", "Model", SOUNDS, d.get("model"), hw.set_model("@model"))
        self.extras(s, d)

    def part_video(self, s, d):
        box = s.combo("model", "Model", VIDEOS, get(d, "model/@type"), hw.set_video)
        s.check("accel", "3D acceleration", get(d, "model/acceleration/@accel3d") == "yes", hw.set_at("model/acceleration/@accel3d", "yes", "no"))
        f, note = s.form, s.warn()
        console = display.text_only([hw.system_id(self.root), (self.root.findtext("name") or "")])     # a VM made by hand often names its system only in its name

        def show(*_):
            f.show_rows(f["model"] == "virtio", "accel")
            note("NetBSD shows only text on this card, no desktop." if console and f["model"] == "virtio" else "")
        box.connect("changed", show)
        show()
        self.extras(s, d)

    def part_watchdog(self, s, d):
        s.combo("model", "Model", WATCHDOGS, d.get("model"), hw.set_model("@model"))
        s.combo("action", "Action", ACTIONS, d.get("action") or "reset", hw.set_at("@action"))

    def char(self, s, d):
        """A serial or parallel port, a console or a channel. virt-manager only shows these."""
        kind, name = d.get("type") or "", hw.CHANNELS.get(get(d, "target/@name"))
        s.fact("Device type", f"{hw.CHARS.get(kind, kind)} ({kind})")
        host, port = get(d, "source/@host"), get(d, "source/@service")
        for text, value in (("Source host", f"{host}:{port}" if host else ""), ("Source path", get(d, "source/@path")), ("Source channel", get(d, "source/@channel")),
                            ("Target type", get(d, "target/@type")), ("Target name", get(d, "target/@name"))):
            if value:
                s.fact(text, value)
        if kind == "qemu-vdagent":
            s.fact("Clipboard sharing", get(d, "source/clipboard/@copypaste") or "no")
        if name == "qemu-ga":
            state = next((get(c, "target/@state") for c in (core._try(lambda: hw.ET.fromstring(self.h.dom(self.uuid).XMLDesc(0)).findall("devices/channel"), []) if self.on else [])
                          if get(c, "target/@name") == get(d, "target/@name")), "")
            s.fact("State", (state or "disconnected").capitalize())
        self.extras(s, d)

    part_serial = part_parallel = part_console = part_channel = char

    def part_hostdev(self, s, d):
        s.box.get_children()[0].set_text({"pci": "Physical PCI Device", "usb": "Physical USB Device", "mdev": "Mediated Device"}.get(d.get("type"), "Physical Device"))
        name = s.fact("Device", next((r.text for r in self.list.get_children() if r.key == self.key), ""))
        kind = {"usb": "usb_device"}.get(d.get("type"), d.get("type"))

        def named(found):
            """The real name, from what is plugged into the computer now."""
            for _n, text, cap, _many in found:
                if self.mark_of(hw.new_hostdev(cap)) == self.mark_of(d) and not name.in_destruction():
                    name.set_text(text)
        self.app.bg(lambda: hw.host_parts(self.h, kind), named, failed=lambda _e: None)
        if d.get("type") == "pci":
            s.check("rom", "ROM BAR", get(d, "rom/@bar") != "off", hw.set_at("rom/@bar", "on", "off"))
        if d.get("type") == "usb":
            s.combo("policy", "Startup Policy", POLICIES, get(d, "source/@startupPolicy"), hw.set_at("source/@startupPolicy"))
        self.extras(s, d)

    @staticmethod
    def mark_of(d):
        """What tells one piece of hardware from another: its place, or maker and product."""
        s = d.find("source")
        return hw.pci_address(d) if d.get("type") == "pci" else [e.get("id") for e in s if e.tag in ("vendor", "product")] or get(d, "source/address/@uuid") if s is not None else ""

    def part_controller(self, s, d):
        kind = d.get("type")
        s.fact("Type", hw.CONTROLLERS.get(kind, kind))
        if kind in ("usb", "scsi"):
            s.combo("model", "Model", USB if kind == "usb" else SCSI, hw.controller_model(d), hw.set_controller)
            if kind == "usb":
                s.risks = lambda _h: ["All USB controllers of the VM are replaced by the new kind."] if len(
                    [c for c in self.root.findall("devices/controller") if c.get("type") == "usb" and c.get("model") not in hw.HELPERS]) > 1 else []
        elif d.get("model"):
            s.fact("Model", d.get("model"))
        s.fact("Devices", "\n".join(hw.on_controller(self.root, d)) or "None")

    def part_filesystem(self, s, d):
        self.folder_fields(s, d)

    def folder_fields(self, s, d=None):
        """A shared folder, also a new one. Returns a function that gives (driver, folder, name, read only)."""
        hint = SHARED_FIRST if d is not None else SHARED_TOO
        f, d = s.form, d if d is not None else hw.tree("filesystem", {}, hw.tree("driver", dict(type="virtiofs")))
        box = s.combo("driver", "Driver", FOLDERS, "virtiofs" if get(d, "driver/@type") == "virtiofs" else "", hw.set_folder_driver)
        s.path("folder", "Source path", get(d, hw.folder_at(d)), hw.set_folder, browse=self.h.local, folder=True)
        s.entry("target", "Target path", get(d, "target/@dir"), hw.set_at("target/@dir"), hint="The name by which the VM mounts it.")
        s.check("readonly", "Export filesystem as readonly mount", get(d, "readonly/?"), hw.set_at("readonly/?"))
        note = s.warn()
        show = lambda *_: note(hint if f["driver"] == "virtiofs" and not hw.shares_memory(self.root) else "")
        box.connect("changed", show)
        show()
        s.wrong = lambda: "Choose the folder on this computer." if not f["folder"] else "Give the folder a name for the VM, such as shared." if not f["target"] else ""
        return lambda: (f["driver"], f["folder"], f["target"], f["readonly"])

    def part_smartcard(self, s, d):
        s.combo("mode", "Mode", READERS, d.get("mode"), hw.set_card_reader)

    def part_redirdev(self, s, d):
        s.fact("Type", {"spicevmc": "Spice channel"}.get(d.get("type"), (d.get("type") or "").upper()))
        if get(d, "source/@host"):
            s.fact("Address", f"{get(d, 'source/@host')}:{get(d, 'source/@service')}")

    def part_tpm(self, s, d):
        self.tpm_fields(s, d)

    def tpm_fields(self, s, d=None):
        """The security chip, also a new one. Returns a function that gives (type, model, version, path)."""
        new, has = d is None, self.caps.values("devices/tpm", "model")
        d = d if d is not None else hw.tree("tpm", dict(model="tpm-crb" if not has or "tpm-crb" in has else ""), hw.tree("backend", dict(type="emulator")))
        f = s.form
        box = s.combo("type", "Type", [("emulator", "Emulated"), ("passthrough", "Passthrough")], get(d, "backend/@type") or "emulator", hw.set_tpm_type)
        s.path("path", "Device Path", get(d, "backend/device/@path") or "/dev/tpm0", what="path", browse=self.h.local)
        names = {"tpm-crb": "CRB", "tpm-tis": "TIS", "tpm-spapr": "SPAPR"}
        s.combo("model", "Model", [DEFAULT, *((m, names.get(m, m)) for m in (has or ["tpm-crb", "tpm-tis"]))], d.get("model") or "", hw.set_at("@model"))
        s.section("Advanced options", folded=True)
        g = s.form
        s.combo("version", "Version", [DEFAULT, "2.0", "1.2"], get(d, "backend/@version"), what="version")
        s.sets_to("path", lambda _r, dev, x: get(dev, "backend/@type") == "passthrough" and hw.put(dev, "backend/device/@path", x), lambda: f["path"])
        s.sets_to("version", lambda _r, dev, x: get(dev, "backend/@type") == "emulator" and hw.put(dev, "backend/@version", x), lambda: g["version"])

        def show(*_):
            f.show_rows(f["type"] == "passthrough", "path")
            g.show_rows(f["type"] == "emulator", "version")
            if f["type"] == "passthrough":              # the path that stands there counts, also when nobody typed it
                s.touch("path")
        box.connect("changed", show)
        show()
        s.risks = lambda _h: [] if new or not s.touched & {"type", "version"} else [
            "This is another chip, without the keys of the old one. If the VM's disk is locked with BitLocker, its recovery key is needed at the next start."]
        return lambda: (f["type"], f["model"], g["version"], f["path"])

    def part_rng(self, s, d):
        kind = get(d, "backend/@model")
        s.fact("Type", {"random": "Random", "egd": "Entropy Gathering Daemon", "builtin": "Builtin RNG"}.get(kind, kind))
        if kind == "random":
            s.entry("source", "Host Device", get(d, "backend/#").strip(), hw.set_at("backend/#"))
        elif get(d, "backend/#").strip():
            s.fact("Host Device", get(d, "backend/#").strip())

    def part_panic(self, s, d):
        s.fact("Model", d.get("model") or "Hypervisor default")

    def part_vsock(self, s, d):
        self.vsock_fields(s, d)

    def vsock_fields(self, s, d=None):
        """The number of the VM for vsock. Returns a function that gives it, 0 for any."""
        f, number = s.form, int(get(d, "cid/@address") or 3) if d is not None else 3
        auto = s.check("auto", "Auto", d is None or get(d, "cid/@auto") == "yes", what="cid")
        s.spin("cid", "Guest CID", number, 3, 2 ** 31 - 1, what="cid")
        read = lambda: 0 if f["auto"] else f["cid"]
        s.sets_to("cid", hw.set_cid, read)
        show = lambda *_: f.show_rows(not f["auto"], "cid")
        auto.connect("toggled", show)
        show()
        return read


class HardwarePages:
    """The window's part of it."""
    hardware_view = None                        # the open HardwareView
    hardware_at = {}                            # {uuid: the part that was open last}, so that the page opens there again

    def page_hardware(self, uri, uuid, key=""):
        key = key or self.hardware_at.get(uuid, "overview")
        self.current = f"hardware|{uri}|{uuid}|{key}"
        self.hardware_at[uuid] = key
        return HardwareView(self, uri, uuid, key)
