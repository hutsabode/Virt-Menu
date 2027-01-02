"""The pages with Deskflow's settings: one for each screen in the grid, one for all screens, and one for a hotkey. What the settings mean and do is
in share_options.py. Nothing here is greyed out. Where a setting has no effect on a screen, a note says so once it is chosen."""
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gtk  # noqa: E402

from . import __version__, gpu, share, share_options  # noqa: E402
from .distro import HOST  # noqa: E402
from .share_keys import key_id  # noqa: E402
from .share_options import HERE  # noqa: E402
from .ui import Row, Form, Page, OnOff, button, label, row  # noqa: E402

X_KEYCODES = 8                                  # what X adds to the kernel's number of a key
GTK_MODIFIERS = {"ctrl": Gdk.ModifierType.CONTROL_MASK, "alt": Gdk.ModifierType.MOD1_MASK, "shift": Gdk.ModifierType.SHIFT_MASK, "super": Gdk.ModifierType.MOD4_MASK}
SIDES = {"left": "to the left", "right": "to the right", "top": "up", "bottom": "down"}


class KeyField(Row):
    """A key with its modifiers. Click the button and press the key. The modifiers can also be ticked, because the desktop keeps some shortcuts for
    itself, such as those with the Super key, and they would never arrive here."""

    def __init__(self, key=None):
        super().__init__(spacing=10)
        self.key, self.waits = dict(key or {}), False
        self.ticks = {role: OnOff(share_options.ROLES[role].split(" (")[0], bool(self.key.get("mods", 0) & bit)) for role, bit, _c, _w in share_options.MODIFIERS}
        for tick in self.ticks.values():
            self.pack_start(tick, False, False, 0)
        self.button = Gtk.Button()
        self.button.set_size_request(200, 40)
        self.button.connect("clicked", lambda *_: self.wait(True))
        self.button.connect("key-press-event", self._pressed)
        self.button.connect("focus-out-event", lambda *_: self.wait(False))
        self.pack_start(self.button, False, False, 0)
        self.wait(False)

    def wait(self, on):
        """Wait for the key, or show the one that there is."""
        self.waits = on
        self.button.set_label("Press the key now…" if on else self.key.get("name") or "Click, then press a key")
        return False

    def _pressed(self, _w, e):
        """The key is known by its place on the keyboard, like the program in the background sees it, and by what it means, for Deskflow."""
        if not self.waits:
            return False
        code = e.hardware_keycode - X_KEYCODES
        if code in share_options.ROLE_OF:       # the modifier comes first, and the key is still to follow
            return True
        plain = Gdk.keyval_to_lower(e.keyval)
        self.key = {"code": code, "what": key_id(e.keyval, Gdk.keyval_to_unicode(e.keyval)), "name": Gtk.accelerator_get_label(plain, 0) or Gdk.keyval_name(plain) or str(code)}
        for role, tick in self.ticks.items():
            tick.set_active(bool(e.state & GTK_MODIFIERS[role]))
        self.wait(False)
        return True

    def get(self):
        """The key as share_options.py keeps it, or None when none was pressed yet."""
        return share_options.checked_keys(dict(self.key, mods=sum(bit for role, bit, _c, _w in share_options.MODIFIERS if self.ticks[role].get_active())))


def note(form, key, text, when=lambda answer: answer):
    """A line below a setting that appears once something is chosen there. key: the field. when: whether its answer needs the note."""
    w, words = form.rows[key][1], label(text, "caution")
    form.attach(words, 1, form.n, 1, 1)
    form.n += 1
    words.set_no_show_all(True)

    def look(*_):
        words.set_visible(bool(when(form.fields[key]())))
    w.connect("toggled" if isinstance(w, Gtk.CheckButton) else "value-changed" if isinstance(w, Gtk.SpinButton) else "changed", look)
    look()


def only_when(form, key, keys, when):
    """Rows that only make sense for some answers. key: the field that decides, a list to choose from. keys: the rows below it. when: whether its answer needs them.
    A hidden field keeps what was typed, so changing back and forth loses nothing."""
    parts = [w for k in keys for w in form.rows[k]]
    for w in parts:
        w.show_all()                            # what is inside, for a control made of several. From here on show_all() of the page leaves them alone
        w.set_no_show_all(True)

    def look(*_):
        for w in parts:
            w.set_visible(bool(when(form.fields[key]())))
    form.rows[key][1].connect("changed", look)
    look()


def keep(uuid, chosen):
    """Save the settings of one screen, as long as it is still there."""
    config = share.load()
    config["own"][uuid] = chosen
    share.save(config)                          # load() leaves out what belongs to a screen that is gone


class ShareOptionsPages:
    """Each page is saved with its button. The program in the background sees the changed file and obeys at once."""

    def page_edit(self, uuid):
        """The settings of one screen. uuid: its id in the grid, or HERE."""
        config = share.load()
        if uuid != HERE and uuid not in config["vms"]:
            p = Page("Edit a screen", "")
            p.add_row(label("This screen is not in the grid any more."))
            p.add_row(row(button("Back to the grid", lambda: self.go("others"))))
            return p
        own = share_options.of(config, uuid)
        if uuid == HERE:
            if HERE not in config["own"]:       # what counts as long as nothing was chosen
                own = dict(own, corners=list(share_options.CORNERS), corner=share.CORNER)
            p = Page("Edit this computer", "Where the pointer must not leave this computer.")
            f = p.add_row(Form())
            self.corner_rows(f, own)
            p.add_row(label("They keep the pointer here when you reach for the desktop's own menus, or for the buttons of a large window. They count on each monitor.", "dim-label"))
            p.add_row(row(button("Save", lambda: self.save_screen(uuid, f), "suggested-action"), button("Back to the grid", lambda: self.go("others"))))
            return p
        entry = config["vms"][uuid]
        vm, foreign = self.vm(gpu.URI, entry.get("vm") or uuid), uuid.startswith("other:")
        name = vm["name"] if vm else entry["name"]
        p = Page(f"Edit {name}", "These are the settings that Deskflow has for each computer.")
        f = p.add_row(Form())
        f.entry("name", "Name", name, hint="This is the VM's title, so it changes everywhere in virtual-virtman. Leave it empty for the VM's own name." if vm else
                "It is only for you, and changes nothing on that computer. Leave it empty for the computer's own name.")
        f.entry("aliases", "Aliases", ", ".join(own["aliases"]), hint="Other names that this computer may call itself in Deskflow or Barrier, with commas between them. It then keeps its place and need not be allowed again.")
        helper = f"This has no effect while {name} uses virtual-virtman's helper. It counts for Deskflow and Barrier."
        if not foreign:
            note(f, "aliases", helper)
        p.heading("Modifier keys")
        p.add_row(label("What a key of your keyboard does over there. This swaps Ctrl and Super for a Mac, for example."))
        k = p.add_row(Form())
        choices = [*share_options.ROLES.items(), (share_options.NONE, "None")]
        for role, text in share_options.ROLES.items():
            k.combo(role, text, choices, own["keys"].get(role, role))
            if not foreign:
                note(k, role, "In a VM with virtual-virtman's helper, Meta is the same key as Super.", lambda to, role=role: to == "meta" and role != "meta")
        p.heading("Dead corners")
        p.add_row(label("The pointer does not leave this screen in these corners."))
        c = p.add_row(Form())
        self.corner_rows(c, own)
        p.heading("Fixes")
        x = p.add_row(Form())
        fixes = [(lock, f"Fix the {text} key", lock in own["half"], "For a computer where this key only works every second time.") for lock, text in share_options.LOCKS.items()]
        fixes += [("xtest", "Fix XTest for Xinerama", own["xtest"], "For a Linux computer with X11 and several monitors where the pointer lands in the wrong place."),
                  ("focus", "Weaken X11 focus", own["focus"], "For a Linux computer with X11 where a window loses the keyboard when the mouse comes in.")]
        for key, text, on, hint in fixes:
            x.check(key, text, on, hint=hint)
            if not foreign:
                note(x, key, helper)

        def save():
            self.save_screen(uuid, f, k, c, x)
        p.add_row(row(button("Save", save, "suggested-action"), button("Back to the grid", lambda: self.go("others")), button(f"Remove {name}", lambda: self.remove_screen(uuid))))
        return p

    @staticmethod
    def corner_rows(f, own):
        """The four corners and how large they are. Whoever ticks the first corner gets a size with it, because a corner without one does nothing."""
        ticks = [f.check(corner, text, corner in own["corners"]) for corner, text in share_options.CORNERS.items()]
        size = f.spin("corner", "Corner size", own["corner"], 0, share_options.LARGEST, hint="In pixels. With 0, no corner is dead.")
        for tick in ticks:
            tick.connect("toggled", lambda t: t.get_active() and not size.get_value_as_int() and size.set_value(share.CORNER))

    def save_screen(self, uuid, *forms):
        """Save what the forms say, and then the name, which can take a moment because it is libvirt's when this is a VM."""
        a = {k: v for f in forms for k, v in f.answers().items()}
        keep(uuid, {"keys": {r: a[r] for r in share_options.ROLES if a.get(r, r) != r}, "corners": [c for c in share_options.CORNERS if a[c]], "corner": a["corner"],
                    "half": [k for k in share_options.LOCKS if a.get(k)], "xtest": bool(a.get("xtest")), "focus": bool(a.get("focus")),
                    "aliases": [n.strip() for n in a.get("aliases", "").split(",") if n.strip()]})
        if uuid != HERE:
            self.name_screen(uuid, a["name"])
        self.go("others" if uuid == HERE else f"others|{uuid}")

    def name_screen(self, uuid, name):
        """Call a screen something else: a VM by its title, which is the same everywhere, and another computer only here."""
        config = share.load()
        entry = config["vms"].get(uuid)
        if not entry:
            return
        if vm := self.vm(gpu.URI, entry.get("vm") or uuid):
            if (name or vm["real"]) != vm["name"]:
                self.change_title(gpu.URI, vm, name or vm["real"])
            return
        entry["name"] = name or (share.own_name(uuid) if uuid.startswith("other:") else entry["name"])
        share.tell_apart(config["vms"])
        share.save(config)

    # -- for all screens

    def page_options(self):
        config = share.load()
        now = share_options.for_all(config)
        p = Page("Settings for all screens", "These are the settings that Deskflow has for its server, which virtual-virtman takes the place of.")
        p.heading("Switching")
        f = p.add_row(Form())
        f.spin("delay", "Switch after waiting", now["delay"], 0, 60000, 50, hint="Milliseconds that the pointer has to stay at the edge. 0 switches at once. Deskflow suggests 250.")
        f.spin("tap", "Switch on double tap within", now["tap"], 0, 60000, 50, hint="Milliseconds in which the pointer has to hit the edge twice. 0 is off. Deskflow suggests 250. With both, either one is enough.")
        p.heading("Locking")
        k = p.add_row(Form())
        k.check("lock_off", "Scroll Lock does not lock the mouse", now["lock_off"], hint="Scroll Lock otherwise keeps the mouse in the screen that has it. With this, the other screen gets the key.")
        note(k, "lock_off", "The mouse can then only be locked with a hotkey, which you can add below. Super+Shift+Escape still brings it back.")
        k.check("lock_start", "Start with the mouse locked to this computer", now["lock_start"], hint="After every sign-in, the mouse stays here until you let it out.")
        note(k, "lock_start", f"To let the mouse out, open Input under All VMs and click Let the mouse out again. Scroll Lock cannot do it here, because {HOST} does not show the keys of this computer to other programs.")
        k.check("relative", "Use relative mouse movements while locked", now["relative"], hint="Most games need this. Turn it off if the pointer jumps or does not follow in a program.")
        p.heading("Copied text")
        c = p.add_row(Form())
        c.check("text", "Share copied text", config["text"])
        c.spin("most", "At most", now["most"], 1, share_options.MOST, hint="In MB. A longer text is not shared.")
        note(c, "most", "More than 1 MB only goes to and from computers with Deskflow or Barrier. virtual-virtman's helper in a VM takes 1 MB at most.", lambda n: n > 1)
        p.heading("Deskflow and Barrier")
        d = p.add_row(Form())
        d.check("front", "Don't take the foreground window", now["front"], hint="On Windows, Deskflow then leaves the window in front that is there.")
        note(d, "front", "This has no effect on Linux, on a Mac, or on VMs with virtual-virtman's helper.")
        d.check("beats", "Choose how often the computers are checked", bool(now["beat"]), hint="Without this, twice a second, and the mouse comes back after 3 seconds from a computer that does not answer.")
        d.spin("beat", "Check every", now["beat"] or 5000, 500, 60000, 500, hint="In milliseconds. It counts only when it is chosen above.")
        note(d, "beats", "The mouse comes back only after three checks without an answer. If a computer hangs, Super+Shift+Escape brings it back sooner. VMs with virtual-virtman's helper are always checked twice a second.")
        d.combo("greeting", "Network protocol", share_options.GREETINGS, now["greeting"], hint="Deskflow, Barrier and Input Leap work with Barrier. Old versions of Synergy need Synergy.")
        note(d, "greeting", "Barrier and Input Leap may not connect with this. It counts for computers that connect from now on.", lambda name: name == "Synergy")

        def save():
            config, a = share.load(), {k: v for form in (f, k, c, d) for k, v in form.answers().items()}
            config["text"] = a.pop("text")
            a["beat"] = a["beat"] if a.pop("beats") else 0
            config["options"].update(a)
            share.save(config)
            share.keep_running(__version__)

        def done():
            save()
            self.go("others")
        p.add_row(row(button("Save", done, "suggested-action"), button("Back to the grid", lambda: self.go("others"))))
        self.hotkey_rows(p, config, save)
        return p

    # -- hotkeys

    def hotkey_rows(self, p, config, save):
        """All hotkeys. They are saved one by one on a page of their own. save: keeps what was changed above, which would be lost with this page."""
        def leave(act):
            save()
            act()
        p.heading("Hotkeys")
        p.add_row(label(f"They work while the mouse is on another screen. While it is on this computer, {HOST} does not show its keys to other programs."))
        for n, h in enumerate(share_options.for_all(config)["hotkeys"]):
            p.add_row(row(label(f"{share_options.shown(h['key'])}{' (when released)' if h['up'] else ''}:  {self.told_action(config, h)}"),
                          button("Edit", lambda n=n: leave(lambda: self.go(f"hotkey|{n}"))), button("Remove", lambda n=n, h=h: leave(lambda: self.save_hotkey(n, h, None)))))
        p.add_row(row(button("Add a hotkey", lambda: leave(lambda: self.go("hotkey|new")))))

    @staticmethod
    def told_action(config, h):
        """What a hotkey does, in words."""
        what, to = share_options.ACTIONS[h["do"]], h["to"]
        name = "this computer" if to == HERE else "all screens" if to == share_options.EVERY else config["vms"].get(to, {}).get("name", "a screen that is gone")
        if h["do"] == "screen":
            return f"Switch to {name}"
        if h["do"] == "side":
            return f"Switch to the computer {SIDES.get(to, '')}"
        if h["do"] in share_options.WITH_KEYS:
            return f"{what}: {share_options.shown(h['keys'])}" + (f", on {name}" if to else "")
        return what

    def page_hotkey(self, which):
        """One hotkey. which: its place in the list, or "new"."""
        config = share.load()
        keys = share_options.for_all(config)["hotkeys"]
        old = keys[int(which)] if which.isdigit() and int(which) < len(keys) else None
        h = old or {"key": None, "up": False, "do": "screen", "to": HERE, "keys": None}
        p = Page("Edit a hotkey" if old else "New hotkey", "It works while the mouse is on another screen, which then does not get this key.")
        f, mine, typed = p.add_row(Form()), KeyField(h["key"]), KeyField(h["keys"])
        f.fields["key"], f.fields["keys"] = mine.get, typed.get
        f._add("key", "Hotkey", mine, "Press the modifiers yourself if the desktop takes the shortcut.")
        f.combo("up", "When", [("down", "When it is pressed"), ("up", "When it is released")], "up" if h["up"] else "down")
        do = f.combo("do", "Action", list(share_options.ACTIONS.items()), h["do"])
        screens = [(u, v["name"]) for u, v in config["vms"].items()]
        f.combo("screen", "Computer", [(HERE, "This computer"), *screens], h["to"] if h["do"] == "screen" else None)
        f.combo("side", "Direction", list(SIDES.items()), h["to"] if h["do"] == "side" else None)
        f._add("keys", "Keys", typed, "")
        f.combo("where", "On", [("now", "The computer that has the mouse"), (share_options.EVERY, "All computers"), *screens], (h["to"] or "now") if h["do"] in share_options.WITH_KEYS else None)

        def look(*_):
            """Only what belongs to the chosen action."""
            f.show_rows(f["do"] == "screen", "screen")
            f.show_rows(f["do"] == "side", "side")
            f.show_rows(f["do"] in share_options.WITH_KEYS, "keys", "where")
        do.connect("changed", look)
        p.after_show = [*getattr(p, "after_show", []), look]
        look()
        note(f, "do", "The keys stay down until another hotkey releases them or the mouse leaves that screen.", lambda what: what == "press")
        note(f, "where", "Deskflow and Barrier on Linux may drop keys that arrive while the mouse is not on their screen.", lambda where: where != "now")

        def save():
            a = f.answers()
            if not a["key"] or a["do"] in share_options.WITH_KEYS and not a["keys"]:
                self.say("Choose a key first: click the button and press the key.")
                return
            to = a["screen"] if a["do"] == "screen" else a["side"] if a["do"] == "side" else a["where"] if a["do"] in share_options.WITH_KEYS and a["where"] != "now" else ""
            self.save_hotkey(which, old, {"key": a["key"], "up": a["up"] == "up", "do": a["do"], "to": to, "keys": a["keys"] if a["do"] in share_options.WITH_KEYS else None})
        p.add_row(row(button("Save", save, "suggested-action"), button("Back to the settings", lambda: self.go("options"))))
        return p

    def save_hotkey(self, which, old, new):
        """Change, add or remove one. old: what was shown for that place, so that nothing else is changed when the list is another one by now."""
        config = share.load()
        keys = config["options"]["hotkeys"]
        at = int(which) if old and int(which) < len(keys) and keys[int(which)] == old else len(keys)
        keys[at:at + 1] = [new] if new else []
        share.save(config)
        self.go("options")
