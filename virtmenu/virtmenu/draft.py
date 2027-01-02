"""A VM that is being put together: its parts are listed in the menu tree, and the chosen part is worked on here."""
import time

from gi.repository import GLib, Gtk, Pango

from . import drivers, gpu, vital
from .advice import tip
from .distro import HOST
from .ui import EDGE, BETWEEN, Facts, Scroll, button, label, narrow, roomy, row

NEEDS = "dialog-warning-symbolic"
OVERVIEW = "finish"                             # the part with everything, and with the whole XML


DRIVER_DISC = ("driver_disc", "Put the driver disc in a second CD drive")


def driver_tick(form, given):
    """The tick for the driver disc. It follows the disk type until the person changes it. Returns what to call with (suggested, a word about it)."""
    w = form.check(*DRIVER_DISC, given.get("driver_disc", False), "Fedora's VirtIO drivers and virtual-virtman's helper, on one disc.")
    state = dict(own="driver_disc" in given, quiet=False)
    w.connect("toggled", lambda _w: state["quiet"] or state.update(own=True))

    def suggest(on):
        here = bool(drivers.disc())
        w.set_sensitive(here)
        w.set_tooltip_text("" if here else f"The package {drivers.PACKAGE} is not installed.")
        if not here or not state["own"]:
            state["quiet"] = True
            w.set_active(here and on)
            state["quiet"] = False
    w.suggest = suggest
    return w


class Draft(Gtk.Box):
    """One part at a time, with Back and Next. The menu shows only its parts and their values meanwhile."""

    def __init__(self, app, which, node, title, drop, intro=""):
        """app: the window. which: under what name it is kept there. node: the page to begin with. drop: called to throw it away. intro: a text on
        top, where the kind of VM needs one.

        The parts come from the subclasses. This has what is the same for all: the title, the buttons and the part that is open."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.app, self.which, self.node = app, which, node
        self.parts, self.now, self.shown, self.alive, self.intro = {}, None, 0, True, intro
        self.tips, self.words = [], ""          # for the page of the warnings
        self.vital = self.head_line = ""        # the warning about what Ubuntu needs itself, while there is one, in full and in one line
        self.uuid, self.uri, self.given = "", "", {}        # who it is, for keeping it in a file
        self.as_kept, self.settled = None, time.monotonic() + 2.5       # until then, fields are filled in by the program
        self.connect("destroy", lambda *_: setattr(self, "alive", False))
        self.step = label("", "dim-label")
        top = Gtk.Box(spacing=12, margin=10, margin_start=EDGE)
        # One below the other. Side by side, a part with a long name left the title so little room that it broke after every few letters.
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, valign=Gtk.Align.CENTER)
        words.pack_start(label(title, "page-title" if intro else "section"), False, False, 0)
        words.pack_start(self.step, False, False, 0)
        top.pack_start(words, True, True, 0)
        top.pack_end(button("Start over", lambda: app.ask("Start over?", "What you chose for this new VM is forgotten. Nothing was created yet.",
                                                          "Start over") and (app.forget_kept(self.uuid), drop())), False, False, 0)
        top.pack_end(button("Save for later", lambda: app.save_for_later(self), tip="Keeps your choices, also when the computer is off. Passwords are not kept."), False, False, 0)
        for w in top.get_children()[1:]:
            w.set_valign(Gtk.Align.CENTER)      # beside two lines of text, the buttons would grow as high as those
        self.pack_start(top, False, False, 0)
        self.head = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_start=EDGE, margin_end=EDGE)
        self.about = label(intro)
        self.heard = label("")                  # what say() was told last. It stays in sight on every part, because it can be a warning
        self.heard.set_no_show_all(True)
        # Both texts stand outside of what scrolls sideways, which would cut off their last lines.
        for w in (self.about, self.heard):
            w.set_margin_start(EDGE)
            w.set_margin_end(EDGE)
            w.set_margin_bottom(8)
        if intro:
            self.pack_start(self.about, False, False, 0)
        self.pack_start(narrow(self.head), False, False, 0)
        self.pack_start(self.heard, False, False, 0)
        self.stack = Gtk.Stack(vhomogeneous=False, hhomogeneous=False)
        self.pack_start(self.stack, True, True, 0)
        self.pack_start(Gtk.Separator(), False, False, 0)
        self.back = button("Back", lambda: self.move(-1))
        self.next = button("Next", lambda: self.move(1), "suggested-action")
        self.missing = button("", self.go_missing)
        self.missing.get_child().set_ellipsize(Pango.EllipsizeMode.END)
        self.missing.set_no_show_all(True)
        self.first = None                       # (part, what is still to do there)
        self.bar = row(self.back, self.next)
        self.bar.set_margin_start(EDGE)
        self.bar.set_margin_top(8)
        self.bar.set_margin_bottom(10)
        self.pack_start(narrow(self.bar), False, False, 0)

    def finish(self, text, action, hint=""):
        """The button that makes the VM. It is there on every part, and what is still missing stands next to it."""
        w = button(text, action, "suggested-action")
        w.set_tooltip_text(hint or None)
        self.bar.pack_start(w, False, False, 0)
        self.bar.pack_start(self.missing, False, True, 0)
        return w

    def go_missing(self):
        """Open the part that still needs the person, with the cursor in the first empty field."""
        if not self.first:
            return
        self.app.go(f"part|{self.which}|{self.first[0]}")
        for f in getattr(self, "forms", {}).get(self.first[0], Gtk.Box()).get_children()[::-1]:
            w = getattr(f, "entry", f)
            if isinstance(w, Gtk.Entry) and w.get_mapped() and not w.get_text():
                w.grab_focus()
                break

    def add_part(self, key, icon, title, question, *widgets, wrap=None):
        """wrap(page): what to show in place of the plain page, for example with a tab for its XML."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=BETWEEN, margin=EDGE, margin_top=12)
        box.pack_start(label(title, "section" if self.intro else "page-title"), False, False, 0)
        if question:
            box.pack_start(label(question), False, False, 0)
        for w in widgets:
            box.pack_start(w, False, False, 0)
        page = Scroll(hscrollbar_policy=Gtk.PolicyType.AUTOMATIC)
        page.add(box)
        self.parts[key] = dict(icon=icon, title=title, value="", needs=[], visible=True)
        self.stack.add_named(wrap(page) if wrap else page, key)

    def add_overview(self, text, *widgets, wrap=None):
        """The first part: every choice at once, each a click away."""
        self.facts = Facts()
        self.add_part(OVERVIEW, "computer-symbolic", "Overview", text, self.facts, *widgets, wrap=wrap)

    def set(self, key, value):
        self.parts[key]["value"] = value

    def visible(self):
        return [k for k, p in self.parts.items() if p["visible"]]

    def rows(self):
        """[(node, text, icon)] for the tree."""
        out = []
        for k in self.visible()[:self.shown]:
            p = self.parts[k]
            out.append((f"part|{self.which}|{k}", p["title"], NEEDS if p["needs"] else p["icon"]))
        return out

    def update(self, needs, tips=()):
        """needs: [(part, what is still to do there)]. tips: other advice. Shows both on the page of the warnings and marks the parts in the tree."""
        for k, p in self.parts.items():
            p["needs"] = [t for part, t in needs if part == k]
        keys = self.visible()
        at = keys.index(self.now) if self.now in keys else 0
        self.step.set_text(f"Step {at} of {len(keys) - 1}: {self.parts[keys[at]]['title']}" if at else "")
        self.facts.fill([(p["title"], p["needs"][0] if p["needs"] else p["value"], lambda k=k: self.app.go(f"part|{self.which}|{k}"), p["needs"])
                         for k, p in self.parts.items() if k in keys and k != OVERVIEW])
        order = sorted((x for x in needs if x[0] in keys), key=lambda x: keys.index(x[0]))
        self.first = order[0] if order else None
        self.missing.set_visible(bool(self.first))
        if self.first:
            self.missing.set_label(f"Still needed: {self.first[1]}")
            self.missing.get_child().set_ellipsize(Pango.EllipsizeMode.END)
            self.missing.set_tooltip_text("\n".join(t for _k, t in order))
        self.about.set_visible(self.now == OVERVIEW)        # the room belongs to the part
        self.back.set_sensitive(at > 0)
        last = at == len(keys) - 1
        self.next.set_visible(not last)
        if not last:
            self.next.set_label(f"Next: {self.parts[self.after(keys, at)]['title']}")
        self.tips = [tip("todo", t, None if k == self.now else f"part|{self.which}|{k}", self.parts[k]["title"]) for k in keys for t in self.parts[k]["needs"]] + list(tips)
        if self.app.advice_subject() == ("draft", self.which):
            self.app.show_advice()
        self.app.rebuild_tree()

    def say(self, text):
        """What the assistant or the program has to say about this VM."""
        self.words = text
        self.heard.set_text(text)
        self.heard.set_visible(bool(text))
        if self.app.advice_subject() == ("draft", self.which):
            self.app.advice.say(text)

    def warn_vital(self, devs, addrs, usb):
        """Say at once when the choices take something that Ubuntu needs itself. addrs: the ticked PCI devices. usb: the ticked USB devices.

        It stands on the AI's page, too, so that it can be asked about. It comes from the program's own checks and not from the model, so it is there
        without one, and the model can't get it wrong. It is said once for each choice, or it would cover up the AI's other answers all the time."""
        found = vital.losses(devs, gpu.expand(devs, addrs)[0], usb)
        text, head = vital.words(found), vital.headline(found)
        if text != self.vital:
            was, self.vital, self.head_line = self.head_line, text, head
            if text:
                self.say(head)
            elif self.words == was:             # the AI may have said something else since, and that stays
                self.say(f"{HOST} keeps everything that it needs.")
            self.app.ai_noticed(("draft", self.which), text)
        return found

    def open(self, key):
        keys = self.visible()
        self.now = key if key in keys else keys[0]
        self.stack.set_visible_child_name(self.now)

    def after(self, keys, at):
        """From the overview, the next part is the one that still needs the person."""
        return next((k for k in keys if self.parts[k]["needs"]), keys[1]) if at == 0 else keys[min(at + 1, len(keys) - 1)]

    def move(self, step):
        keys = self.visible()
        at = keys.index(self.now)
        self.app.go(f"part|{self.which}|{self.after(keys, at) if step > 0 else keys[max(at - 1, 0)]}")

    def first_open(self):
        """The first part that needs the person, or the overview."""
        return next((k for k in self.visible() if self.parts[k]["needs"]), OVERVIEW)

    def appear(self):
        """The parts turn up in the tree one after the other, as the VM is put together."""
        def one():
            if not self.alive or self.shown >= len(self.parts):
                return False
            self.shown += 1
            self.app.rebuild_tree()
            return True
        one()
        GLib.timeout_add(90, one)


class DraftPages:
    """The new VMs that are being put together, as pages of the window."""
    def start_draft(self, d):
        """Begin with a new VM. One of the same kind that was open before makes room, but what is kept in a file stays."""
        self.drop_draft(d.which)
        self.drafts[d.which] = d
        self.fill_kept(d)
        d.place = roomy(d)
        d.place.show_all()
        self.stack.add_named(d.place, f"draft {d.which}")
        d.appear()

    def drop_draft(self, which):
        d = self.drafts.pop(which, None)
        if d is not None:
            d.place.destroy()
            self.rebuild_tree()

    def page_part(self, which, key):
        """One part of a new VM. The page is not built anew like others, because its fields have what the person typed."""
        d = self.drafts.get(which)
        if d is None:
            self.go("build" if which == "ai" else f"create|{which}")        # nothing is being put together
            return
        d.open(key)
        self.current = f"part|{which}|{d.now}"
        self.stack.set_visible_child(d.place)
        d.refresh(True)
        self._mark_quietly()
