"""Shows what is about to change: how it is now on the left, how it will be on the right. The right side can be edited."""
import dataclasses
import difflib
import re
import xml.etree.ElementTree as ET
from collections.abc import Callable

from gi.repository import Gdk, GLib, Gtk, GtkSource, Pango

from . import distro, explain, gpu, intent
from .distro import HOST
from .cards import ask_card
from .ui import BETWEEN, Scroll, XmlEditor, button, label, pretty, row


@dataclasses.dataclass
class Change:                                   # name everything after key, so that nothing lands in the wrong place
    """One text that is about to change, with what it is now and what is proposed."""
    title: str                                  # a path, or what it is
    before: str | None                          # None: the file does not exist yet
    after: str | None                           # None: it goes away
    check: Callable = lambda text: ""           # says what is wrong with an edited text
    language: str = "sh"
    about: str = ""                             # one line for people
    key: str = ""                               # what gpu.take_edits() calls it
    fixed: bool = False                         # only to look at
    was: str = ""                               # fingerprint of what is there now
    skipped: bool = False

    def __post_init__(self):
        self.text = self.proposed = self.after


def check_xml(text):
    """What is wrong with this XML, or ""."""
    try:
        ET.fromstring(text)
    except ET.ParseError as e:
        return f"Line {e.position[0]}: {str(e).split(':')[0]}"
    return ""


ABOUT = {
    intent.MODULES: "Takes out lines that do nothing: this Ubuntu makes its startup image with dracut, which does not read this file. Undo brings them back.",
    gpu.UDEV_RULE: f"Makes {HOST} leave the VMs' graphics cards alone, so that a VM can take one without closing your desktop. A file of its own, in place of lines in /etc/modules and vfio-pci options in /etc/modprobe.d.",
    gpu.DRACUT_CONF: "Puts that rule into the startup image, which is rebuilt afterwards. A file of its own, in place of lines in /etc/initramfs-tools/modules.",
    gpu.INITRAMFS_HOOK: "Puts that rule into the startup image, which is rebuilt afterwards. A file of its own, in place of lines in /etc/initramfs-tools/modules.",
    gpu.GRUB_CFG: "Options for the kernel, worked out for this computer. What you have there already stays. " + (
        "update-grub runs afterwards. GRUB reads this file together with /etc/default/grub, which stays as it is." if distro.family() == "debian" else
        f"{distro.OPTIONS_TOOL[distro.family()]} then puts them into the boot entry of every kernel, also of those that come later. Undo takes them out again."),
}
SKIPPED = {
    intent.MODULES: "It does no harm. These lines are just not read.",
    gpu.UDEV_RULE: f"Without it {HOST} uses the card as well, and your desktop may close each time a VM takes it.",
    gpu.DRACUT_CONF: f"Without it {HOST}'s own driver can take the card first at startup, and your desktop may close when a VM takes it.",
    gpu.INITRAMFS_HOOK: f"Without it {HOST}'s own driver can take the card first at startup, and your desktop may close when a VM takes it.",
}


DRIVERCTL = ("A saved setting of driverctl for this hardware. virtual-virtman's own rule replaces it, so the file goes away. Undo brings it back.",
             "driverctl may then give the hardware to the driver in this file, if it runs at startup.")


OWN_HOOK = ("Your own hook for this VM. virtual-virtman does this step now, so the file is set aside. Undo brings it back. Skip this to keep yours: then virtual-virtman leaves "
            "the hand-over to it.", "Your hook keeps doing the hand-over, and virtual-virtman stays out of it.")


def about(path):
    if path.startswith(gpu.OWN_HOOKS):
        return OWN_HOOK[0]
    return DRIVERCTL[0] if path.startswith(gpu.DRIVERCTL) else ABOUT.get(path, "")


def without(path):
    """What happens when the person skips this file, or None if it cannot be skipped."""
    if path.startswith(gpu.OWN_HOOKS):
        return OWN_HOOK[1]
    if path.startswith("vnc:"):
        return "This VM stays as it is."
    return DRIVERCTL[1] if path.startswith(gpu.DRIVERCTL) else gpu.without_options() if path == gpu.GRUB_CFG else SKIPPED.get(path)


def setup_changes(plan, conn):
    """Everything that setting up passthrough would change, for review()."""
    plan, _plans, before, after, files, _devs = gpu.prepare(plan, conn)
    out = [Change(f"The VM {plan['vm']}", pretty(before), pretty(after), check_xml, "xml", "The VM's definition in libvirt.",
                  "xml", was=gpu.fingerprint(before))]
    return out + file_changes(files)


def file_changes(files):
    """The system files that would really change."""
    out = []
    for path, (text, _mode) in sorted(files.items()):
        now = gpu.current_text(path)
        if now != text:
            out.append(Change(path, now, text, lambda t, p=path: gpu.check_text(p, t), "sh", about(path), path, was=gpu.fingerprint(now)))
    return out


def edits(changes):
    """What the person approved, for gpu.take_edits()."""
    return {c.key: {"was": c.was, "skip": True} if c.skipped else {"was": c.was, "text": c.text} for c in changes if c.after is not None or c.skipped}


def blocks(old, new):
    """[(kind, first line and end on the left, the same on the right)] for everything that differs."""
    return [op for op in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes() if op[0] != "equal"]


def pieces(a, b):
    """The parts of two similar lines that differ: ([(start, end) on the left], [… on the right])."""
    split = re.compile(r"\w+|\W")
    x, y = split.findall(a), split.findall(b)
    m = difflib.SequenceMatcher(None, x, y, autojunk=False)
    if m.ratio() < 0.4:
        return [], []
    left, right = [], []
    for kind, a1, a2, b1, b2 in m.get_opcodes():
        if kind != "equal":
            left.append((len("".join(x[:a1])), len("".join(x[:a2]))))
            right.append((len("".join(y[:b1])), len("".join(y[:b2]))))
    return left, right


class Side:
    """One of the two texts."""

    def __init__(self, title, editable, css):
        """One half of the comparison. editable: the right half. css: the font."""
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.title = label(title, "section")
        self.box.pack_start(self.title, False, False, 0)
        self.buf = GtkSource.Buffer()
        self.view = GtkSource.View(buffer=self.buf, show_line_numbers=True, monospace=True, editable=editable,
                                   cursor_visible=editable, left_margin=6, insert_spaces_instead_of_tabs=True, tab_width=2)
        self.view.get_style_context().add_provider(css, Gtk.STYLE_PROVIDER_PRIORITY_USER)
        self.scroll = Scroll(shadow_type=Gtk.ShadowType.IN, min_content_height=160)
        self.scroll.add(self.view)
        self.box.pack_start(self.scroll, True, True, 0)
        color, strong = ("#d9f2dd", "#93d8a0") if editable else ("#fbdfe0", "#f2a5a9")
        make = self.buf.create_tag
        # a dark text colour as well, so that it can be read in a dark theme
        self.line = make("line", paragraph_background=color, foreground="#1d1d1d")
        self.part = make("part", background=strong, foreground="#1d1d1d")
        self.gaps = []

    @property
    def text(self):
        return self.buf.get_text(*self.buf.get_bounds(), True)

    def lines(self):
        return self.text.split("\n")

    def clear(self):
        """Remove all colours and gaps before a new comparison."""
        ends = self.buf.get_bounds()
        for t in (self.line, self.part, *self.gaps):
            self.buf.remove_tag(t, *ends)
        for t in self.gaps:
            self.buf.get_tag_table().remove(t)
        self.gaps = []

    def at(self, line, column=0):
        return self.buf.get_iter_at_line_offset(line, column)

    def end_of(self, line):
        """The end of a line including its line break."""
        it = self.buf.get_iter_at_line(line)
        if not it.ends_line():
            it.forward_to_line_end()
        it.forward_char()                       # an empty line gets its colour from its line break
        return it

    def mark(self, first, end):
        if first < end:
            self.buf.apply_tag(self.line, self.at(first), self.end_of(end - 1))

    def gap(self, line, height):
        """Leave room next to lines that only the other side has, so that the same text stays at the same height."""
        above = line == 0
        t = self.buf.create_tag(None, **{"pixels_above_lines" if above else "pixels_below_lines": height})
        self.gaps.append(t)
        line = 0 if above else line - 1
        self.buf.apply_tag(t, self.at(line), self.end_of(line))


class Compare(Gtk.Box):
    """Goes through a list of changes. The edited text of each one ends up in its .text."""

    def __init__(self, changes, on_state=lambda ok: None, font="Monospace 10", pick=True):
        """changes: what to show. on_state: called with whether the text may be approved. pick: False hides the list of changes, when something
        else leads through them.

        Both halves scroll together, so that the same lines stay side by side."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.changes, self.on_state, self.timer, self.found, self.wrong = changes, on_state, 0, [], {}
        css = Gtk.CssProvider()
        d = Pango.FontDescription(font)
        css.load_from_data(f"textview {{ font-family: \"{d.get_family()}\"; font-size: {d.get_size() / Pango.SCALE + XmlEditor.extra:.1f}pt; }}".encode())
        self.pick = Gtk.ComboBoxText()
        for c in changes:
            kind = "new" if c.before is None else "removed" if c.after is None else "changed"
            self.pick.append_text(f"{c.title}  ({kind})")
        self.about = label("")
        if pick:
            self.pack_start(row(label("Change:"), self.pick), False, False, 0)
        self.pack_start(self.about, False, False, 0)
        self.left, self.right = Side("Now", False, css), Side("After your approval, editable", True, css)
        both = Gtk.Box(spacing=8, homogeneous=True)
        both.pack_start(self.left.box, True, True, 0)
        both.pack_start(self.right.box, True, True, 0)
        self.pack_start(both, True, True, 0)
        for way in ("get_vadjustment", "get_hadjustment"):
            a, b = getattr(self.left.scroll, way)(), getattr(self.right.scroll, way)()
            for one, other in ((a, b), (b, a)):
                one.connect("value-changed", lambda x, o=other: o.set_value(x.get_value()) if abs(o.get_value() - x.get_value()) > 1 else None)
        self.count = label("", "dim-label")
        self.back = button("Undo my edits", self._reset)
        self.pack_start(row(button("Previous difference", lambda: self.step(-1)), button("Next difference", lambda: self.step(1)),
                            self.back, self.count), False, False, 0)
        self.problem = label("", "bad", no_show_all=True)
        self.pack_start(self.problem, False, False, 0)
        self.right.buf.connect("changed", self._edited)
        self.pick.connect("changed", lambda *_: self.show_change(self.pick.get_active()))
        self.connect("destroy", lambda *_: self.timer and GLib.source_remove(self.timer))
        self.pick.set_active(0)
        self.pick.set_sensitive(len(changes) > 1)

    def show_change(self, i):
        """Show one of the changes. Loading the text is not an edit, and undo must not lead back past it."""
        self.now = c = self.changes[i]
        lang = GtkSource.LanguageManager.get_default().get_language(c.language)
        for side, text in ((self.left, c.before), (self.right, c.text)):
            side.clear()
            side.buf.set_language(lang)
            self.loading = True
            side.buf.begin_not_undoable_action()
            side.buf.set_text(text or "")
            side.buf.end_not_undoable_action()
            self.loading = False
            side.buf.place_cursor(side.buf.get_start_iter())
        self.right.view.set_editable(c.after is not None and not c.fixed)
        self.right.title.set_text("After your approval" if c.fixed else "After your approval, editable")
        self._compare()
        GLib.timeout_add(150, self._first, c)   # once the text has its size

    def _first(self, c):
        """Opens a change at its first difference, unless the person has moved on already."""
        if self.now is c and self.found and not self.right.buf.get_iter_at_mark(self.right.buf.get_insert()).get_line():
            self._go_to(min(self.found[0][3], self.right.buf.get_line_count() - 1))
        return False

    def _go_to(self, line):
        self.right.buf.place_cursor(self.right.at(line))
        self.right.view.scroll_to_iter(self.right.at(line), 0, True, 0, 0.3)

    def _edited(self, *_):
        """The person changed the text. It cannot be approved until it was checked, a quarter of a second after the last key."""
        if self.loading:
            return
        self.now.text = self.right.text
        self.on_state(False)                    # until it has been checked
        if self.timer:
            GLib.source_remove(self.timer)
        self.timer = GLib.timeout_add(250, self._compare)

    def _reset(self):
        self.right.buf.begin_user_action()
        self.right.buf.set_text(self.now.proposed or "")
        self.right.buf.end_user_action()

    def _compare(self):
        """Colour the differences. Where one side has fewer lines it gets a gap, so that the rest is level again."""
        self.timer = 0
        a, b = self.left.lines(), self.right.lines()
        self.left.clear()
        self.right.clear()
        self.found = blocks(a, b)
        high = self.left.view.create_pango_layout("Ag").get_pixel_size()[1]
        for _kind, a1, a2, b1, b2 in self.found:
            self.left.mark(a1, a2)
            self.right.mark(b1, b2)
            for i in range(min(a2 - a1, b2 - b1)):
                for side, line, parts in zip((self.left, self.right), (a1 + i, b1 + i), pieces(a[a1 + i], b[b1 + i]), strict=True):
                    for s, e in parts:
                        side.buf.apply_tag(side.part, side.at(line, s), side.at(line, e))
            missing = (b2 - b1) - (a2 - a1)
            if missing > 0:
                self.left.gap(a2, missing * high)
            elif missing < 0:
                self.right.gap(b2, -missing * high)
        n = len(self.found)
        self.count.set_text("No difference." if not n else f"{n} difference{'s' if n > 1 else ''}.")
        self.back.set_sensitive(self.now.text != self.now.proposed)
        c = self.now
        about = [c.about]
        if c.key == gpu.GRUB_CFG:
            line = gpu.kernel_options(c.text)
            about += [f"The kernel starts now with:  {gpu.kernel_options(c.before) or 'no options'}", f"Afterwards with:  {line or 'no options'}",
                      *("•  " + text for _level, text in gpu.explain_options(line))]
        self.about.set_text("\n".join(about))
        self.wrong[id(c)] = "" if c.after is None else c.check(c.text)
        self.problem.set_text(self.wrong[id(c)])
        self.problem.set_visible(bool(self.wrong[id(c)]))
        self.on_state(not any(self.wrong.values()))
        return False

    def step(self, way):
        """Go to the next or previous place that differs."""
        if not self.found:
            return
        here = self.right.buf.get_iter_at_mark(self.right.buf.get_insert()).get_line()
        places = [min(op[3], self.right.buf.get_line_count() - 1) for op in self.found]
        later = [p for p in places if p > here] if way > 0 else [p for p in reversed(places) if p < here]
        self._go_to(later[0] if later else places[0 if way > 0 else -1])


def _window(parent, title):
    """A card for the comparison. Returns it and the box for its contents."""
    dlg = ask_card(title, parent)
    dlg.set_default_size(1100, 700)
    box = dlg.get_content_area()
    box.set_spacing(10)
    return dlg, box


class Steps(Gtk.Box):
    """Asks about one change after the other, then shows every answer once more. Nothing is done before finish()."""

    def __init__(self, changes, intro, finish, cancel, font="Monospace 10"):
        """Lead through the changes one at a time. finish: called at the end, when all have an answer. cancel: called to stop, and then nothing
        changes."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=BETWEEN)
        self.changes, self.at, self.finish = changes, 0, finish
        self.title = label("", "section")
        self.pack_start(self.title, False, False, 0)
        self.stack = Gtk.Stack()
        self.view = Compare(changes, self._can, font, pick=False)
        self.stack.add_named(self.view, "change")
        self.end = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.end.pack_start(label(intro), False, False, 0)
        self.answers = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.end.pack_start(self.answers, False, False, 0)
        page = Scroll(hscrollbar_policy=Gtk.PolicyType.NEVER)
        page.add(self.end)
        self.stack.add_named(page, "end")
        self.full = label("")
        self.full.set_selectable(True)
        story = Scroll(hscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_height=True, max_content_height=190)
        story.add(self.full)
        self.full.show()
        story.set_no_show_all(True)
        self.story = story
        self.pack_start(story, False, False, 0)
        self.pack_start(self.stack, True, True, 0)
        self.explain = button("Explain", lambda: self._explain(not self.story.get_visible()))
        self.cancel = button("Cancel everything", cancel)
        self.back = button("Back", lambda: self.show_step(self.at - 1))
        self.skip = button("Skip this file", lambda: self._answer(True))
        self.yes = button("Approve", lambda: self._answer(False) if self.at < len(changes) else finish(), "suggested-action")
        bar = Gtk.Box(spacing=8)
        bar.pack_start(self.cancel, False, False, 0)
        for w in (self.yes, self.skip, self.back, self.explain):
            bar.pack_end(w, False, False, 0)
        self.pack_start(bar, False, False, 0)
        self.connect("map", lambda _w: self.show_step(self.at))

    def _can(self, ok):
        """The text of the change was checked, and may have been edited."""
        if hasattr(self, "yes") and self.at < len(self.changes):
            c = self.changes[self.at]
            self.yes.set_sensitive(ok or not self.view.wrong.get(id(c)))
            self.yes.set_label("Next" if c.fixed else "Approve" if c.text == c.proposed else "Approve with my edits")

    def _explain(self, on):
        """Show or hide the full explanation of this change."""
        c = self.changes[min(self.at, len(self.changes) - 1)]
        if on:
            self.full.set_text(explain.story(c.key, c.text if c.after is not None else c.before))
        self.story.set_visible(on)
        self.explain.set_label("Less" if on else "Explain")

    def show_step(self, i):
        """Show change number i. After the last one come all answers together, for a final look."""
        self.at, n = i, len(self.changes)
        self.back.set_sensitive(i > 0)
        self.stack.set_visible_child_name("change" if i < n else "end")
        if i < n:
            c = self.changes[i]
            kind = "a new file" if c.before is None and c.key.startswith("/") else "removed" if c.after is None else "new" if c.before is None else "changed"
            self.title.set_text(f"Change {i + 1} of {n}:  {c.title}  ({kind})")
            self.explain.set_visible(bool(explain.story(c.key)))
            self._explain(self.story.get_visible() and self.explain.get_visible())
            self.view.pick.set_active(i)
            self.view.show_change(i)
            self.skip.set_label("Skip this VM" if c.key.startswith("vnc:") else "Skip this file")
            self.skip.set_visible(without(c.key) is not None and (c.after is not None or c.key.startswith((gpu.DRIVERCTL, gpu.OWN_HOOKS))))
            self._can(True)
            return
        self.title.set_text("Your answers")
        self.explain.set_visible(False)
        self.story.set_visible(False)
        self.skip.set_visible(False)
        self.yes.set_label("Do it")
        self.yes.set_sensitive(True)
        for w in self.answers.get_children():
            w.destroy()
        for c in self.changes:
            word = "skipped" if c.skipped else "only shown" if c.fixed else "approved" if c.text == c.proposed else "approved with your edits"
            self.answers.pack_start(label(("✗  " if c.skipped else "✓  ") + f"{c.title}:  {word}"), False, False, 0)
            if c.skipped:
                self.answers.pack_start(label("!  " + without(c.key), "caution"), False, False, 0)
        self.answers.show_all()

    def _answer(self, skipped):
        """Note whether this change was approved or skipped, and go on."""
        c = self.changes[self.at]
        c.skipped = skipped
        if skipped:                             # an edit that has an error does not matter then
            c.text = c.proposed
        self.show_step(self.at + 1)


def review_each(parent, title, intro, changes, notes=()):
    """Ask about every change on its own. True if the person went through all of them and agreed at the end."""
    dlg, box = _window(parent, title)
    for text in notes:
        box.pack_start(label("!  " + text, "caution"), False, False, 0)
    box.pack_start(Steps(changes, intro, lambda: dlg.response(Gtk.ResponseType.OK), lambda: dlg.response(Gtk.ResponseType.CANCEL)), True, True, 0)
    dlg.show_all()
    answer = dlg.run()
    dlg.destroy()
    return answer == Gtk.ResponseType.OK


def review(parent, title, intro, changes, approve, font="Monospace 10", notes=(), refuse="Cancel", tick=False):
    """Show the changes in a window. True if the person approved; the texts are in the changes. refuse: what the button for no says.
    tick: with several changes, each gets a tick box, and those without a tick are marked as skipped.
    The button for yes stays usable without any tick: then nothing is changed, which is what the ticks say."""
    dlg, box = _window(parent, title)
    dlg.add_button(refuse, Gtk.ResponseType.CANCEL)
    yes = dlg.add_button(approve, Gtk.ResponseType.OK)
    yes.get_style_context().add_class("suggested-action")
    if intro:
        box.pack_start(label(intro), False, False, 0)
    for text in notes:
        box.pack_start(label("!  " + text, "caution"), False, False, 0)
    if tick and len(changes) > 1:
        ticks = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=6, column_spacing=12)
        for c in changes:
            w = Gtk.CheckButton(label=c.title, active=True)
            w.connect("toggled", lambda w, c=c: setattr(c, "skipped", not w.get_active()))
            ticks.add(w)
        box.pack_start(ticks, False, False, 0)
    view = Compare(changes, yes.set_sensitive, font)
    box.pack_start(view, True, True, 0)
    dlg.connect("key-press-event", lambda _d, e: e.keyval == Gdk.KEY_Return and view.right.view.is_focus() and
                view.right.view.event(e))       # Enter is for the text, not for the button
    dlg.show_all()
    answer = dlg.run()
    dlg.destroy()
    return answer == Gtk.ResponseType.OK
