"""The page on which the person decides whether the programs of this computer may use the drives of a MeshCentral computer, see far_drives.py. And what is seen of it on that computer."""
import struct

import cairo
from gi.repository import GLib, Gtk, Pango, PangoCairo

from . import far, far_drives, ui
from .debug import log
from .far_drives import CHANGE, LOOK, OFF
from .far_lines import STRAIGHT
from .ui import Page, button, label, narrow, row, shows_state

NAMES = {OFF: "Off", LOOK: "Look only", CHANGE: "Change and delete, too"}
TIPS = {OFF: "The folder goes away. A copy that is still running ends unfinished.", LOOK: "Programs here can open and copy everything there, and change nothing.",
        CHANGE: "Programs here can also write, rename and delete there."}
WARN = {LOOK: "Every program on this computer can then read and copy everything there that the person who is signed in at {name} can read: documents, pictures, saved passwords, and other disks and network drives that are in use there.",
        CHANGE: "Every program on this computer can then read, change and delete everything there that the person who is signed in at {name} can. A mistake here, such as deleting the wrong folder, happens there. "
                "What is deleted this way is gone: as a rule it doesn't go to the trash or recycle bin. Harmful software here could damage the files there as well."}
ALSO = ("\n\nThis also counts for programs that you moved to another computer with \"Allow use\" on: whoever sits there can reach these drives with them.\n\n{asks} A bar at {name} says that the drives are in use, "
        "and its button Stop ends it.\n\nIt stays like this until you turn it off, also after a restart.")
ASKS = {True: "The person at {name} is asked first.", False: "The person at {name} is not asked."}

BAR = {LOOK: "{whose} can look at the files on this computer", CHANGE: "{whose} can look at, change and delete the files on this computer"}
QUESTION = {LOOK: "Let {whose} look at the files on this computer?", CHANGE: "Let {whose} look at, change and delete the files on this computer?"}
MEANS = {LOOK: "Programs on {whose}'s computer want to use the drives of this one. They could then open and copy everything that you can open here: your documents, pictures, saved passwords, and other disks that are "
               "connected. They could not change anything.",
         CHANGE: "Programs on {whose}'s computer want to use the drives of this one. They could then open, copy, change and delete everything that you can: your documents, pictures, saved passwords, and other disks "
                 "that are connected. What they delete can't be brought back as a rule."}
LATER = "If you allow it, a bar at the top of your screen shows it for as long as it lasts, and its button Stop ends it. Allow it only if you know {whose} and expect this. Without an answer, it is not allowed."


def _text(c, words, size, wide, bold=False, lines=0):
    """A text in a layout that is at most so wide. lines: how many it may have at most, 0 for any number."""
    one = PangoCairo.create_layout(c)
    one.set_font_description(Pango.FontDescription(f"Sans {'Bold ' if bold else ''}{size}"))
    one.set_text(words, -1)
    one.set_width(wide * Pango.SCALE)
    if lines:
        one.set_ellipsize(Pango.EllipsizeMode.END)
        one.set_height(-lines)
    return one


def _paint(w, h, back, things, buttons):
    """A picture as helper/drives.c wants it. things: [(x, y, layout, colour)], buttons: [(x, y, w, h, layout, its colour)]."""
    s = cairo.ImageSurface(cairo.FORMAT_RGB24, w, h)        # blue, green, red and an unused byte
    c = cairo.Context(s)
    c.set_source_rgb(*back)
    c.paint()
    c.set_source_rgb(0.25, 0.25, 0.25)
    c.set_line_width(2)
    c.rectangle(0, 0, w, h)
    c.stroke()
    for x, y, bw, bh, one, colour in buttons:
        c.set_source_rgb(*colour)
        c.rectangle(x, y, bw, bh)
        c.fill()
        wide, high = one.get_pixel_size()
        things = [*things, (x + (bw - wide) / 2, y + (bh - high) / 2, one, (1, 1, 1))]
    for x, y, one, colour in things:
        c.set_source_rgb(*colour)
        c.move_to(x, y)
        PangoCairo.show_layout(c, one)
    s.flush()
    stride, data = s.get_stride(), bytes(s.get_data())
    places = [b[:4] for b in buttons] + [(0, 0, 0, 0)] * (2 - len(buttons))
    return struct.pack("<10I", w, h, *(int(n) for p in places for n in p)) + b"".join(data[y * stride:y * stride + 4 * w] for y in range(h))


def bar(whose, level):
    """What is seen at the other computer for as long as its drives can be used."""
    c = cairo.Context(cairo.ImageSurface(cairo.FORMAT_RGB24, 1, 1))
    words, stop = BAR[level].format(whose=whose), _text(c, "Stop", 12, 200, True, 1)
    said = _text(c, words, 12, -1, True)
    wide = min(said.get_pixel_size()[0], 900) + 2
    said = _text(c, words, 12, wide, True, 1)
    high, shut = said.get_pixel_size()[1] + 12, stop.get_pixel_size()[0] + 28
    return _paint(wide + 28 + shut, high, (1, 0.92, 0.55) if level == LOOK else (1, 0.8, 0.55), [(14, 6, said, (0, 0, 0))], [(wide + 28, 0, shut, high, stop, (0.65, 0.08, 0.08))])


def question(whose, level):
    """What the person there is asked before, if that is switched on."""
    c, pad, wide = cairo.Context(cairo.ImageSurface(cairo.FORMAT_RGB24, 1, 1)), 24, 640
    parts, y = [], pad
    for words, size, bold in ((QUESTION[level], 15, True), (MEANS[level], 11, False), (LATER, 11, False)):
        one = _text(c, words.format(whose=whose), size, wide - 2 * pad, bold)
        parts.append((pad, y, one, (0, 0, 0)))
        y += one.get_pixel_size()[1] + 16
    yes, no = (_text(c, words, 12, 220, True, 1) for words in ("Allow", "Don't allow"))
    # Of the same size and next to each other, in the order that drives.h says. Neither is the one that happens by itself
    return _paint(wide, y + 44 + pad, (1, 1, 1), parts, [(pad, y, 200, 44, yes, (0.65, 0.08, 0.08)), (pad + 220, y, 200, 44, no, (0.2, 0.3, 0.45))])


class FarDrivesPages:
    """The person's side of it, in the first window only."""
    far_drives = None                           # far_drives.Drives, together with far_lines

    def start_drives(self, keys):
        """Called with start_far()."""
        def over(number, _text):                # from another thread
            GLib.idle_add(self.drives_set, number, OFF)
        self.far_drives = far_drives.Drives(keys, lambda: self.cfg["far"], self.far_find, lambda: self.lender, self.drives_way, lambda: self.cfg["far_ask"],
                                            self.drives_pictures, over, where=self.drives_where)

    def drives_where(self, number):
        """Under which address the helper of this computer answers. Called from another thread, twice a second, so it takes the address that wall_guests() has found already."""
        r = self.cfg["far"].get(number, {})
        return self.wall_addresses.get(self.far_vm_at(r["node"]), (0, ""))[1] if far.is_beside(r) else far.PREFIX + number

    def drives_way(self, number):
        """A VM of this computer calls straight, as far as anybody knows, so its call gets the time that it needs."""
        return STRAIGHT if far.is_beside(self.cfg["far"].get(number, {})) else self.far_state(number)[0]

    def stop_drives(self):
        if self.far_drives:
            self.far_drives.close()
            self.far_drives = None

    def drives_pictures(self, level, ask):
        """Called from another thread. Only draws, and touches no window."""
        whose = self.far_whose()[:60]
        return bar(whose, level) + (question(whose, level) if ask else b"")

    def drives_number(self, sid, node):
        """The number under which this computer is connected, or None."""
        return next((n for n, r in self.cfg["far"].items() if (r["sid"], r["node"]) == (sid, node)), None)

    def drives_set(self, number, level):
        r = self.cfg["far"].get(number)
        if r and r.get("drives", OFF) != level:
            r["drives"] = level
            self.save()
            log.info("Mesh drives: %s: %s", r["name"], far_drives.WORDS[level])
        return False

    def drives_choose(self, number, level):
        """The person has pressed one of the three. Returns whether it counts."""
        r = self.cfg["far"].get(number)
        if not r:
            return False
        if level > r.get("drives", OFF) and not self.ask(f"Use the drives of {r['name']}: {NAMES[level].lower()}?", (WARN[level] + ALSO.replace("{asks}", ASKS[bool(self.cfg["far_ask"])])).format(name=r["name"]), "Use them", danger=level == CHANGE):
            return False
        if self.far_drives:
            self.far_drives.press(number)
        self.drives_set(number, level)
        return True

    def mesh_drives_line(self, sid, node):
        """In a few words, for a list: how it stands with this computer's drives."""
        number = self.drives_number(sid, node)
        level = self.cfg["far"][number].get("drives", OFF) if number else OFF
        if not level:
            return "Off"
        there = self.far_drives and self.far_drives.text(number)[1]
        return NAMES[level] + ("" if there else ", not connected now")

    def page_meshdrives(self, sid, node):
        number, c = self.drives_number(sid, node), self.mesh_computer(sid, node)
        r = self.cfg["far"].get(number) if number else None
        name = r["name"] if r else c.name if c else "this computer"
        p = Page(f"Drives of {name}", f"Use the drives of {name} in every program of this computer, as ordinary folders. A file manager such as Double Commander then has the files of both computers, also when its window is "
                                      f"moved to {name}.")
        self.start_lending()
        self.start_far()
        if not r:
            p.add_row(label(f"The helper isn't on {name} yet. Connect puts it there: on Move Programs, press Mesh. The list is below the drawing."))
            p.add_row(narrow(row(button("Move Programs: Mesh", lambda: self.go("far"), "suggested-action"))))
            return p
        choices, quiet = {}, [False]

        def show():
            quiet[0] = True
            for level, b in choices.items():
                b.set_active(level == self.cfg["far"].get(number, {}).get("drives", OFF))
            quiet[0] = False

        def chosen(_b, level):
            if not quiet[0]:
                if level != self.cfg["far"].get(number, {}).get("drives", OFF):
                    self.drives_choose(number, level)
                show()                          # also when it was pressed once more, or the answer was no
        for level, text in NAMES.items():
            choices[level] = b = shows_state(Gtk.ToggleButton(label=text, tooltip_text=TIPS[level]))
            b.connect("toggled", chosen, level)
        p.add_row(narrow(row(*choices.values())))
        where = p.add_row(label(""))
        folder = button("Open the folder", lambda: self.drives_open(number))
        from . import programs_report
        save, copy = self.report_buttons(lambda: (), programs_report.gather)
        p.add_row(narrow(row(folder, save, copy)))
        p.heading("The person there")
        ask = shows_state(Gtk.ToggleButton(label="Ask first", active=bool(self.cfg["far_ask"]), tooltip_text="For all Mesh computers. On: a question stands on the screen there for a minute, and only Allow counts as a yes. "
                                           "Without an answer, nothing can be used.\n\nOff: nobody is asked. That suits computers of your own at which nobody sits."))

        def asks(b):
            self.cfg["far_ask"] = b.get_active()
            self.save()
            log.info("Mesh drives: the person there is %s first", "asked" if b.get_active() else "not asked")
        ask.connect("toggled", asks)
        p.add_row(narrow(row(ask, label("A bar there always says that the drives are in use, and its button Stop ends it."))))
        p.box.set_spacing(ui.BETWEEN)

        def draw():
            if not where.get_parent():          # the page has closed
                return False
            show()
            text, at = self.far_drives.text(number) if self.far_drives else ("virtual-virtman doesn't listen for it yet.", "")
            trouble = bool(self.far_drives and self.far_drives.trouble.get(number))
            where.set_text(f"The folder is {text}" if at else text)
            (where.get_style_context().add_class if trouble else where.get_style_context().remove_class)("caution")       # below the buttons, so that none of them moves under the mouse
            folder.set_visible(bool(at))
            return True
        timer = GLib.timeout_add(500, draw)
        where.connect("destroy", lambda _w: GLib.source_remove(timer) if GLib.MainContext.default().find_source_by_id(timer) else None)
        p.after_show = [draw]
        return p

    def drives_open(self, number):
        at = self.far_drives and self.far_drives.text(number)[1]
        if at:
            Gtk.show_uri_on_window(None, GLib.filename_to_uri(at), Gtk.get_current_event_time())


