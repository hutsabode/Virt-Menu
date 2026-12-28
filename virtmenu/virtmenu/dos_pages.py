"""The person's side of DOSBox: where it is on this computer, and the machines that run in it.

DOSBox is optional. Until the person has said where it is, the only trace of it is one line in the menu of Computer. After that, its machines stand in the list of all VMs, and
"Create" offers new ones and the import of what the person has already. What a machine is and how it runs is in dosbox.py, and its screen in dos_pane.py.

The pages and buttons have the same names and places as those of a VM wherever DOSBox has the same thing."""
import os

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("GtkSource", "4")
from gi.repository import Gdk, GLib, Gtk, GtkSource  # noqa: E402

from . import distro, dos_pane, dosbox, gpu  # noqa: E402
from .cards import choose_path  # noqa: E402
from .debug import log  # noqa: E402
from .ui import Form, Page, Scroll, button, label, make_menu, open_menu, row  # noqa: E402

SYSTEM = "dosbox"                               # among the systems on the page Create
LOOK = 1                                        # seconds between two looks at which machines run
WHERE = "DOSBox"                                # the page with the place of DOSBox, under Computer
FROM = [("image", "A disk image", "a floppy, a hard disk or a CD: .img, .ima, .iso, .cue and others", True),
        ("folder", "A folder", "with DOS programs or games in it", False),
        ("conf", "A DOSBox setup", "a .conf file, with the drives that it names", False),
        ("empty", "Nothing yet", "a DOS with an empty drive C:", False)]
START = [(dosbox.OWN, "DOSBox's own DOS"), ("a", "Floppy A:, with the system on it"), ("c", "Hard disk C:, with the system on it")]
MOUSE = [("free", "Goes in and out of the picture freely"), ("held", "A click holds it, and Ctrl+Alt lets it go")]
MOUSE_WHY = "Choose the second one for games that turn the view with the mouse, or when the pointer in DOS runs away from yours."
RUN_WHY = "For example GAMES\\DOOM\\DOOM.EXE. Leave it empty to get to the DOS prompt."
# The settings of DOSBox itself that have a field: (section, key, name, what there is to choose, a hint). All others are in the whole file, which has a page, too
OPTIONS = [("dosbox", "machine", "Graphics card", [("svga_s3", "SVGA (S3)"), ("svga_et4000", "SVGA (Tseng ET4000)"), ("svga_et3000", "SVGA (Tseng ET3000)"), ("svga_paradise", "SVGA (Paradise)"),
                                                   ("vesa_nolfb", "SVGA (S3, older VESA)"), ("vgaonly", "VGA"), ("ega", "EGA"), ("cga", "CGA"), ("tandy", "Tandy"), ("pcjr", "PCjr"), ("hercules", "Hercules")], ""),
           ("dosbox", "memsize", "Memory in MB", ["1", "4", "8", "16", "32", "63"], ""),
           ("cpu", "cputype", "Processor", [("auto", "Automatic"), ("386", "386"), ("386_slow", "386, exact"), ("486_slow", "486, exact"), ("pentium_slow", "Pentium, exact")], ""),
           ("cpu", "cycles", "Speed", [("auto", "Automatic"), ("max", "As fast as possible"), ("fixed 3000", "fixed 3000, like a 286"), ("fixed 8000", "fixed 8000, like a 386"),
                                       ("fixed 26000", "fixed 26000, like a 486"), ("fixed 77000", "fixed 77000, like a Pentium")],
            "Instructions in each millisecond. A game that runs too fast needs a lower number. While it runs, Ctrl+F11 makes it slower and Ctrl+F12 faster."),
           ("sblaster", "sbtype", "Sound card", [("sb16", "Sound Blaster 16"), ("sbpro2", "Sound Blaster Pro 2"), ("sbpro1", "Sound Blaster Pro"), ("sb2", "Sound Blaster 2"), ("sb1", "Sound Blaster"),
                                                 ("gb", "Game Blaster"), ("none", "None")], "Games ask for it: address 220, IRQ 7, DMA 1."),
           ("render", "aspect", "Shape of the picture", [("true", "As on a monitor of that time (4:3)"), ("false", "As the pixels are")], ""),
           ("dos", "keyboardlayout", "Keyboard", [("auto", "Automatic"), ("us", "English (US)"), ("uk", "English (UK)"), ("gr", "German"), ("fr", "French"), ("sp", "Spanish"), ("it", "Italian"), ("po", "Portuguese"),
                                                  ("br", "Brazilian"), ("nl", "Dutch"), ("be", "Belgian"), ("dk", "Danish"), ("sv", "Swedish"), ("no", "Norwegian"), ("su", "Finnish"), ("cf", "Canadian (French)"),
                                                  ("sg", "Swiss (German)"), ("la", "Latin American"), ("pl", "Polish")], "")]
DEFAULTS = {"machine": "svga_s3", "memsize": "16", "cputype": "auto", "cycles": "auto", "sbtype": "sb16", "aspect": "false", "keyboardlayout": "auto"}      # DOSBox's own, for a file that doesn't name one


class ConfEditor(Gtk.Box):
    """The text of a dosbox.conf, to edit. It has what Details.may_leave() asks an editor for: text and original."""
    what = "the settings file"

    def __init__(self, text, save):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.original = text
        self.buf = GtkSource.Buffer(language=GtkSource.LanguageManager.get_default().get_language("ini"))
        self.buf.begin_not_undoable_action()
        # Letters in DOS's own code can't show here. They stay in the text as strange signs, and come back as they were in keep()
        self.buf.set_text(text.encode("utf-8", "surrogateescape").decode("utf-8", "replace") if self.odd(text) else text)
        self.buf.end_not_undoable_action()
        self.buf.place_cursor(self.buf.get_start_iter())
        self.view = GtkSource.View(buffer=self.buf, show_line_numbers=True, monospace=True, highlight_current_line=True, left_margin=6)
        inside = Scroll(min_content_height=360, shadow_type=Gtk.ShadowType.IN, vexpand=True)
        inside.add(self.view)
        self.pack_start(inside, True, True, 0)
        self.original = self.text               # as the field has it, so that an unchanged text counts as unchanged
        self.pack_start(row(button("Save", lambda: save(self.text), "suggested-action", tip="Ctrl+S")), False, False, 0)
        self.view.connect("key-press-event", lambda _w, e: e.state & Gdk.ModifierType.CONTROL_MASK and e.keyval == Gdk.KEY_s and (save(self.text), True)[1])

    @staticmethod
    def odd(text):
        """Whether it has bytes that are no letters in today's code."""
        return any("\udc80" <= c <= "\udcff" for c in text)

    @property
    def text(self):
        return self.buf.get_text(*self.buf.get_bounds(), True)


def either(form, key, text, value="", hint=""):
    """A field for a path that can be a file or a folder, since a drive of DOS can be both."""
    box = form.path(key, text, value, hint, browse=False)
    for name, action in (("File…", Gtk.FileChooserAction.OPEN), ("Folder…", Gtk.FileChooserAction.SELECT_FOLDER)):
        def pick(action=action):
            now = box.entry.get_text()
            found = choose_path(text, form, action=action, folder=os.path.dirname(now) if now else None)
            if found is not None:
                box.entry.set_text(found)
        box.pack_start(button(name, pick), False, False, 0)
    return box


class DosPages:
    """A part of the main window."""
    dos = ()                                    # [(machine as in dosbox.load(), whether it runs)], as the last look found them
    dos_busy = frozenset()                      # the machines that start or stop right now
    dos_said = {}                               # {uuid: why it ended}, until the next start

    def dos_begin(self):
        """Look at the machines from now on. They can end by themselves, such as with EXIT, and another window of Virt Menu can start them."""
        self.dos_look()
        GLib.timeout_add_seconds(LOOK, self.dos_look)

    def dos_on(self):
        """Whether the person has said where DOSBox is. Everything else about it only shows then."""
        return bool(self.cfg["dosbox"])

    def dos_look(self):
        """Bring the list, and the open page, in line with what is there and what runs."""
        if self.closed:
            return False
        try:
            before, now = self.dos, [(m, dosbox.running(m["uuid"])) for m in dosbox.every()] if self.dos_on() else []
            if now == list(before):
                return True
            self.dos = now
            ran, runs = ({m["uuid"] for m, on in x if on} for x in (before, now))
            for uuid in ran - runs:             # its screen has ended. In full screen, only a dark page would be left
                view = self.panes.get(f"dos|{uuid}")
                self.dos_said = {**self.dos_said, uuid: dosbox.state(uuid).get("ended", "")}
                if view:
                    if self.full and self.visible_view() is view:
                        self.leave_full("the DOSBox machine, which has ended")
                    view.shut()
            self.rebuild_tree()
            kind, *args = (self.current or "").split("|")
            if kind == "dos" and args[0] in ran ^ runs | {m["uuid"] for m, _on in before} - {m["uuid"] for m, _on in now}:
                self.go(self.current)
        except Exception:                       # GLib would end the timer without a word
            log.exception("Looking at the DOSBox machines")
        return True

    def dos_machine(self, uuid):
        """(machine, whether it runs), or (None, False) when it is gone."""
        return next(((m, on) for m, on in self.dos if m["uuid"] == uuid), (None, False))

    def dos_state(self, uuid):
        return "starting" if uuid in self.dos_busy else "running" if self.dos_machine(uuid)[1] else "shut off"

    def dos_rows(self, uri):
        """The lines for the list of all VMs: [(id, text, state)]. They belong to this computer, so with several connections they stand below that one."""
        return [(f"dos|{m['uuid']}", f"{m['name']}  ({self.dos_state(m['uuid'])})", "running" if on else "shut off") for m, on in self.dos] if uri == gpu.URI else []

    def dos_links(self, uuid):
        """[(page, text)] of what there is about a machine besides its screen."""
        return [(f"dosset|{uuid}", "Settings"), (f"dosconf|{uuid}", "Whole settings file")]

    def dos_facts(self, uuid):
        """What a machine is, for the page beside the list."""
        m, _on = self.dos_machine(uuid)
        if not m:
            return []
        own = dosbox.own_drives(m)
        # Those of its own lie in a folder with a long number for a name, which would only fill the page. The settings have the whole path

        def drive(d):
            return m[d] if d not in own else "its own folder" if os.path.isdir(m[d]) else f"{os.path.basename(m[d])}, its own copy"
        return [("Runs in", self.cfg["dosbox"]), *((name, drive(k)) for k, name in (("a", "Floppy A:"), ("c", "Drive C:"), ("d", "CD drive D:")) if m[k]),
                ("Starts from", dict(START).get(m["start"], "")), *([("Starts", m["run"])] if m["run"] and m["start"] == dosbox.OWN else [])]

    # -- where DOSBox is ----------------------------------------------------

    def page_dosbox(self):
        """The one page that is always there."""
        p = Page(WHERE, "DOSBox runs old DOS programs and games. It is a program of its own and optional. Tell Virt Menu where it is on this computer, and DOSBox machines "
                 "appear in the list of VMs, with the import of your disk images, folders and setups. Until then nothing else in Virt Menu mentions it.")
        now = self.cfg["dosbox"]
        found = [x for x in dosbox.programs() if x != now]
        f = p.add_row(Form())
        place = f.path("where", "Where DOSBox is", now, "The program itself, such as /usr/bin/dosbox. DOSBox, DOSBox-X and DOSBox Staging all work.")
        if found:
            p.add_row(label("Found on this computer:"))
            for x in found:
                p.add_row(row(button(f"Use {x}", lambda x=x: (place.entry.set_text(x), self.dos_place(x))), label(dosbox.name_of(x), "dim-label")))
        elif not now:
            p.add_row(label(f"None was found where programs usually are. If you don't have it yet, type this in a terminal: {distro.how_to_install(dosbox.PACKAGE)}", "dim-label"))
        acts = p.add_row(row(button("Use this one", lambda: self.dos_place(f["where"]), "suggested-action")))
        if now:
            wrong = dosbox.trouble(now)
            p.add_row(label(f"!  {wrong}" if wrong else f"{dosbox.name_of(now)} is in use, with {len(self.dos)} machine{'' if len(self.dos) == 1 else 's'} in the list of VMs.", *(["caution"] if wrong else [])))
            acts.pack_start(button("Stop using DOSBox…", self.dos_forget), False, False, 0)
            p.add_row(row(button("Create or import a DOSBox machine", lambda: self.go("newdos"))))
        return p

    def dos_place(self, path):
        """The person says where DOSBox is. Something else than a program can't work, and what does not call itself DOSBox is theirs to decide."""
        path = os.path.expanduser(path)
        if not os.path.isfile(path) or not os.access(path, os.X_OK):
            self.message("That is no program.", f"{path or 'The field is empty, so there'} {'is not a program that this computer can start' if path else 'is nothing to use'}. Choose the file of DOSBox itself.", Gtk.MessageType.INFO)
            return

        def known(kind):
            if kind == "unknown" and not self.ask("Use this as DOSBox?", f"{path} does not say that it is DOSBox. If it is something else, no machine will start.", "Use it anyway"):
                return
            self.typed = False
            self.cfg["dosbox"] = path
            self.save()
            log.info("DOSBox is %s (%s)", path, kind)
            self.dos_look()
            self.rebuild_tree()
            self.go("dosbox")
            self.say("DOSBox is ready. Create has it among the systems now")
        self.bg(lambda: dosbox.kind_of(path), known, "Asking that program what it is")

    def dos_forget(self):
        """Take everything about DOSBox out of the menus again."""
        on = [m["name"] for m, runs in self.dos if runs]
        if on:
            self.message("DOSBox machines are running.", f"Shut them down first: {', '.join(on)}.", Gtk.MessageType.INFO)
            return
        if not self.ask("Stop using DOSBox?", "Its machines leave the list, and its other pages go away. Nothing is deleted: when you tell Virt Menu again where DOSBox is, all of it comes back.", "Stop using it"):
            return
        self.cfg["dosbox"] = ""
        self.save()
        self.dos_look()
        self.rebuild_tree()
        self.go("dosbox")

    # -- the screen ----------------------------------------------------------

    def page_dos(self, uuid):
        """A machine that was chosen in the list: its screen, or while it is off a dark one, as for a VM."""
        m, on = self.dos_machine(uuid)
        node = f"dos|{uuid}"
        if not m:
            GLib.idle_add(lambda: self.current == node and self.go(self.first_page()) and False)
            return Page("DOSBox", "This machine is not there any more.")
        if on and uuid not in self.dos_busy:
            view = self.show_view(node, m["name"], lambda on_end, mode: dos_pane.DosPane(on_end, mode, uuid, m["mouse"] == "held"),
                                  [("Shut down", lambda: self.dos_stop(uuid)), ("Settings", lambda: self.go(f"dosset|{uuid}"))])
            return self._dos_drop_dark()
        from .screens import DarkScreen         # that file needs parts of the window that need this one
        self._dos_drop_dark()
        busy, why = uuid in self.dos_busy, self.dos_said.get(uuid, "")
        self.dos_dark = DarkScreen(m["name"], "Starting" if busy else "Off", why, [] if busy else [button("Start", lambda: self.dos_start(uuid)), button("Settings", lambda: self.go(f"dosset|{uuid}"))])
        self.stack.add(self.dos_dark)
        self.dos_dark.show_all()
        self.stack.set_visible_child(self.dos_dark)
        return None

    dos_dark = None                             # the dark screen, while a machine that is off is chosen

    def _dos_drop_dark(self):
        old, self.dos_dark = self.dos_dark, None
        if old:
            old.destroy()

    def dos_start(self, uuid):
        """Start it, or show it when it runs already."""
        node = f"dos|{uuid}"
        m, on = self.dos_machine(uuid)
        if not m or on or uuid in self.dos_busy:
            self.go(node)
            return
        self.dos_busy = self.dos_busy | {uuid}
        self.dos_said = {u: why for u, why in self.dos_said.items() if u != uuid}
        self.rebuild_tree()
        self.go(node)

        def over(why=""):
            self.dos_busy = self.dos_busy - {uuid}
            if why:
                self.dos_said = {**self.dos_said, uuid: why}
            self.dos_look()
            self.rebuild_tree()
            if self.current == node:
                self.go(node)
        self.bg(lambda: dosbox.start(uuid, self.cfg["dosbox"]), lambda _r: over(), f"Starting {m['name']}", lambda e: over(str(e)))

    def dos_stop(self, uuid, ask=True):
        """DOS knows no shutting down, so this is turning it off, and the question says so."""
        m, on = self.dos_machine(uuid)
        if not on:
            self.say(f"{m['name'] if m else 'It'} is off already.")
        elif not ask or not self.cfg["confirm"] or self.ask(f"Shut down {m['name']}?", "DOS has no shutting down of its own, so DOSBox closes at once. Save your work in the DOS program first. "
                                                            "If Windows runs in it, shut that down first.", "Shut down", danger=True):
            self.bg(lambda: dosbox.stop(uuid), lambda _r: self.dos_look(), f"Shutting down {m['name']}")

    def dos_menu(self, uuid, event=None, widget=None, rect=None):
        """The right-click menu of a machine. rect: where it opens without a mouse."""
        on = self.dos_machine(uuid)[1]
        m = make_menu([("Show its screen", lambda: self.go(f"dos|{uuid}")) if on else ("Start", lambda: self.dos_start(uuid)), ("Shut down", lambda: self.dos_stop(uuid)), None,
                       *((text, lambda at=page: self.go(at)) for page, text in self.dos_links(uuid)), None, ("Delete…", lambda: self.dos_delete(uuid))], widget)
        open_menu(m, None if rect else event, widget, rect)
        self.open_menu = m
        return m

    def dos_delete(self, uuid):
        m, on = self.dos_machine(uuid)
        if not m:
            return
        if on:
            self.message(f"{m['name']} is running.", "Shut it down first. Then it can be deleted.", Gtk.MessageType.INFO)
            return
        inside = dosbox.own_drives(m)
        kept = [m[d] for d in "acd" if m[d] and d not in inside]
        words = (f"Its files are deleted with it: {', '.join(d.upper() + ':' for d in inside)}, in {dosbox.folder(uuid)}. That includes everything that DOS programs saved there." if inside else "") + (
            f"{chr(32) if inside else str()}These are not Virt Menu's, and stay: {', '.join(kept)}." if kept else "")
        if self.ask(f"Delete {m['name']}?", words or "Its settings are deleted.", "Delete", danger=True):
            def gone(_r):
                self.dos_look()
                if (self.current or "").endswith(uuid):
                    self.go(self.first_page())
            self.bg(lambda: dosbox.delete(uuid), gone, f"Deleting {m['name']}")

    # -- settings ------------------------------------------------------------

    def dos_drive_fields(self, f, m):
        """The fields that both the settings and a new machine have, in the same order."""
        f.combo("start", "Start from", START, m["start"])
        f.entry("run", "Program to start", m["run"], RUN_WHY)
        f.check("leave", "Shut down when that program ends", m["leave"])
        f.combo("mouse", "Mouse", MOUSE, m["mouse"], MOUSE_WHY)

    def page_dosset(self, uuid):
        """Everything about a machine that has a field."""
        m, on = self.dos_machine(uuid)
        if not m:
            return Page("DOSBox", "This machine is not there any more.")
        text = dosbox.conf(uuid)
        p = Page(f"Settings of {m['name']}", "Changes count from the next start." if on else "")
        f = p.add_row(Form())
        f.entry("name", "Name", m["name"])
        either(f, "a", "Floppy A:", m["a"], "An image or a folder")
        either(f, "c", "Drive C:", m["c"], "A folder or the image of a hard disk")
        either(f, "d", "CD drive D:", m["d"], "An .iso or .cue image, or a folder")
        self.dos_drive_fields(f, m)
        f.path("cwd", "Relative paths begin in", m["cwd"], "Only for a setup whose file names drives without their whole path.", folder=True)
        was = {}
        for section, key, name, choices, hint in OPTIONS:
            was[key] = dosbox.get(text, section, key, DEFAULTS[key])
            f.combo(key, name, choices, was[key], hint, free=key in ("memsize", "cycles"))

        def store():
            a = f.answers()
            names = [x["name"] for x, _on in self.dos if x["uuid"] != uuid]
            wrong = self.name_problem(a["name"], names)
            if wrong:
                self.message("Choose another name.", wrong, Gtk.MessageType.INFO)
                return False
            new = {**m, **{k: a[k] for k in dosbox.EMPTY}}
            if not self.dos_sure([new[d] for d in "acd" if new[d] and new[d] != m[d]]):
                return False
            changed = dosbox.conf(uuid)         # as it is now, so that nothing is lost that came into it meanwhile
            for section, key, *_x in OPTIONS:
                if a[key] != was[key]:          # a line that the person did not touch stays as it is written, also when it is missing
                    changed = dosbox.put(changed, section, key, a[key])
            try:
                dosbox.save_conf(uuid, changed)
                dosbox.save(new)
            except OSError as e:
                self.message("The settings could not be saved.", str(e))
                return False
            self.typed = False
            self.dos_look()
            self.go(f"dosset|{uuid}")           # with what is saved now
            self.say(f"Saved. {'It counts from the next start' if self.dos_machine(uuid)[1] else ''}")
            return True
        p.add_row(row(button("Save", store, "suggested-action"), button("Save and start", lambda: store() and self.dos_start(uuid)), button("Whole settings file", lambda: self.go(f"dosconf|{uuid}")),
                      button("Delete…", lambda: self.dos_delete(uuid), "destructive-action")))
        return p

    def page_dosconf(self, uuid):
        """The whole dosbox.conf. The fields on the page Settings change the same file."""
        m, _on = self.dos_machine(uuid)
        if not m:
            return Page("DOSBox", "This machine is not there any more.")
        text = dosbox.conf(uuid)
        p = Page(f"Settings file of {m['name']}", f"All that DOSBox knows can be set here. The drives come first, from the page Settings, and then the commands below [autoexec]. The file is {dosbox.folder(uuid)}/dosbox.conf.")

        def save(new):
            if ConfEditor.odd(text) and not self.ask("Save it with changed letters?", "This file has letters in DOS's own code, which this page can't show. They get lost when you save here. "
                                                     "With another editor you can change the file and keep them.", "Save anyway"):
                return
            try:
                dosbox.save_conf(uuid, new)
            except OSError as e:
                self.message("The file could not be saved.", str(e))
                return
            self.editor = None                  # nothing is unsaved now
            self.go(f"dosconf|{uuid}")
            self.say("Saved. It counts from the next start")
        self.editor = p.add_row(ConfEditor(text, save), True)
        return p

    # -- new ones, and the import ---------------------------------------------

    def dos_sure(self, paths):
        """Whether to go on with these images, which DOSBox may not be able to read."""
        doubts = list(filter(None, map(dosbox.doubt, paths)))
        return not doubts or bool(self.ask("Use it anyway?", "\n\n".join(doubts), "Use it anyway"))

    def dos_name(self, wish="dos"):
        """A name that is still free."""
        taken = {m["name"] for m, _on in self.dos}
        wish = "".join(c if c.isalnum() or c in ".+-_" else "-" for c in wish).strip(".+-_") or "dos"
        return next(n for n in (wish, *(f"{wish}-{i}" for i in range(2, 9999))) if n not in taken)

    def page_newdos(self, name=""):
        """A new machine: from what the person has already, or empty."""
        p = Page("Create a DOSBox machine", "Import what you have, or start with an empty drive C:. DOSBox brings its own DOS, so no system has to be installed.")
        f = p.add_row(Form())
        f.entry("name", "Name", name or self.dos_name())
        source = f.options("from", "Import", FROM)
        image = f.path("image", "Disk image")
        f.combo("kind", "It is a", [("floppy", "Floppy, in drive A:"), ("disk", "Hard disk, as drive C:"), ("cd", "CD, in drive D:")], "disk", "Virt Menu suggests this from its name and size. You decide.")
        folder = f.path("folder", "Folder", hint="It becomes drive C:.", folder=True)
        setup = f.path("conf", "Setup file (.conf)", hint="Virt Menu works with a copy of this file. The folders and images that it names are used where they are.")
        f.path("conf2", "Second one, if there is", hint="Many games that are sold today come with two. The one with the commands is the second.")
        f.path("cwd", "Relative paths begin in", hint="Where the file says something like “mount c ..”, this is the folder that counts. Many games need their folder DOSBOX here.", folder=True)
        f.check("copy", "Copy it, so that the original stays as it is", True, "Without this, DOS programs write into your original.")
        self.dos_drive_fields(f, dosbox.EMPTY)
        own = dict(name=not name, filled="")    # name: whether it is still ours to choose

        def shown(*_):
            way = source.value
            f.show_rows(way == "image", "image", "kind")
            f.show_rows(way == "folder", "folder")
            f.show_rows(way == "conf", "conf", "conf2", "cwd")
            f.show_rows(way in ("image", "folder"), "copy")

        def suggest(path):
            """A name that fits what was chosen, as long as the person has not typed one."""
            entry = f.rows["name"][1]
            if own["name"] and entry.get_text() in (own["filled"], first):
                own["filled"] = self.dos_name(os.path.splitext(os.path.basename(path.rstrip("/")))[0])
                entry.set_text(own["filled"])

        def took_image(*_):
            path = f["image"]
            if not os.path.isfile(path):
                return
            suggest(path)
            kind = dosbox.what_is(path)
            f.rows["kind"][1].set_active_id(kind if kind in ("floppy", "cd") else "disk")

            def looked(yes):
                if f.get_parent() and f["image"] == path:
                    f.rows["start"][1].set_active_id({"floppy": "a", "disk": "c"}[kind] if yes else dosbox.OWN)
            if kind in ("floppy", "disk"):
                self.bg(lambda: dosbox.boots(path), looked, failed=lambda _e: None)

        def took_conf(*_):
            path = f["conf"]
            if os.path.isfile(path):
                suggest(path)
                f.rows["cwd"][1].entry.set_text(os.path.dirname(path))
        first = f["name"]
        image.entry.connect("changed", took_image)
        folder.entry.connect("changed", lambda *_: os.path.isdir(f["folder"]) and suggest(f["folder"]))
        setup.entry.connect("changed", took_conf)
        source.picked = shown
        p.after_show = [shown]

        def make(start):
            a, way = f.answers(), source.value
            wrong = self.name_problem(a["name"], [m["name"] for m, _on in self.dos])
            path = os.path.expanduser(a[way]) if way != "empty" else ""
            if not wrong and way != "empty" and not (os.path.isdir if way == "folder" else os.path.isfile)(path):
                wrong = f"Choose the {dict(image='disk image', folder='folder', conf='setup file')[way]} to import." if not path else f"{path} is not there."
            if not wrong and way == "conf" and a["conf2"] and not os.path.isfile(a["conf2"]):
                wrong = f"{a['conf2']} is not there."
            if wrong:
                self.message("Something is still missing.", wrong, Gtk.MessageType.INFO)
                return
            m, copy = {k: a[k] for k in ("name", "start", "run", "leave", "mouse")}, []
            if way in ("image", "folder"):
                drive = "c" if way == "folder" else {"floppy": "a", "disk": "c", "cd": "d"}[a["kind"]]
                if way == "image" and not self.dos_sure([path]):
                    return
                m[drive], copy = path, [drive] if a["copy"] else []
            elif way == "conf":
                m["cwd"] = a["cwd"] or os.path.dirname(path)

            def work():
                text = dosbox.fresh_conf(distro.keyboard()[0])
                if way == "conf":
                    text = dosbox.read_conf(path)
                    if a["conf2"]:
                        text = dosbox.join(text, dosbox.read_conf(a["conf2"]))
                return dosbox.create(m, text, copy)

            def made(uuid):
                self.typed = False
                self.dos_look()
                (self.dos_start if start else lambda u: self.go(f"dos|{u}"))(uuid)
            self.bg(work, made, f"Creating {m['name']}")
        p.add_row(row(button("Create and start", lambda: make(True), "suggested-action"), button("Create", lambda: make(False))))
        return p
