"""Types what was copied on this computer into a VM, as key presses on the VM's own keyboard.

Copy and paste (copying.py) needs a program in the VM that takes the text. Windows Setup, an Ubuntu installer, a BIOS screen and a sign-in have
none. But every one of them has a keyboard, and libvirt can press its keys. So as long as nothing in the VM takes copied text, Ctrl+V in the VM's
screen types it. Once the helper or SPICE's agent answers there, Ctrl+V is an ordinary key again and normal copy and paste does the work.
"Type the copied text…" under More does the same on request, for screens where Ctrl+V means something else.

The text can be a password or a product key. So it is never written to the log, no error may carry any of it, and the person only sees how much
there is of it. It goes over only when the person asks for it with a key or the menu, never just because something was copied.
"""
import ctypes
import re
import threading
import time
import unicodedata

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

from . import copying, core, share_keys  # noqa: E402
from .cards import ask_card, yes_or_cancel
from .ui import BETWEEN, Form, OnOff, label  # noqa: E402

# ------------------------------------------------ from text to keys

CTRL, SHIFT, ALTGR, V = 29, 42, 100, 47         # Linux key numbers, which are the same whatever is printed on the keys
ENTER, TAB, SPACE = 28, 15, 57
# The keys that type something, on every PC keyboard. American keyboards lack the one beside the left Shift, and Windows takes it for another one
# than Linux does there. So it is only used for what the others do not type, alone or with Shift.
TYPING, EXTRA = (*range(2, 14), *range(16, 28), *range(30, 42), *range(43, 54), SPACE), 86
# What can be held with which keys, in the order of preference. AltGr comes last, because that is where Linux and Windows differ most: a French
# keyboard has < on the extra key in both, but with AltGr only in Linux.
WAYS = ((TYPING, ()), (TYPING, (SHIFT,)), ((EXTRA,), ()), ((EXTRA,), (SHIFT,)), ((*TYPING, EXTRA), (ALTGR,)), ((*TYPING, EXTRA), (SHIFT, ALTGR)))
# A key that waits for a letter types its own sign when Space follows. Only signs for which Windows and Linux agree about that are here.
ALONE = {0x300: "`", 0x302: "^", 0x303: "~", 0x301: "'", 0x308: '"'}
# What web pages and mails put into a text for the looks. It cannot be seen, and nobody wants it typed.
UNSEEN = dict.fromkeys((0x200b, 0x200c, 0x200d, 0x2060, 0xfeff, 0xad)) | dict.fromkeys((0xa0, 0x202f, 0x2009), " ")
KEY = re.compile(r"[A-Za-z0-9]{5}(-[A-Za-z0-9]{5}){4}")     # a Windows product key

# How long a key is down, and how long until the next one goes down, in milliseconds. QEMU's keyboard keeps only 16 events until the VM's system
# fetches them and drops the rest, so faster would lose letters in a VM that is busy.
DOWN, EACH = 25, 60
LONG = 500                                      # from so many characters on it takes half a minute, so the person is asked first


class Names(ctypes.Structure):
    """What libxkbcommon wants to know of a keyboard layout: struct xkb_rule_names."""
    _fields_ = [(n, ctypes.c_char_p) for n in ("rules", "model", "layout", "variant", "options")]


def table(layout):
    """{character: [the keys of one press, ...]} of a keyboard layout such as "us" or "us+intl", or {} if there is no such layout.

    libxkbcommon is asked what every key types, alone and with Shift and AltGr. A character that takes two presses, first a key that waits for a
    letter and then the letter, is in the table too."""
    xkb = share_keys.library()
    name, _, variant = layout.partition("+")
    context = xkb.xkb_context_new(0)
    keymap = context and xkb.xkb_keymap_new_from_names(context, ctypes.byref(Names(b"evdev", b"pc105", name.encode(), variant.encode(), b"")), 0)
    out, waiting = {"\n": [[ENTER]], "\t": [[TAB]]}, {}
    for keys, held in WAYS if keymap else ():
        state = xkb.xkb_state_new(keymap)
        for code in held:
            xkb.xkb_state_update_key(state, code + 8, 1)        # 8: X11 counts keys from there, see glass.py
        for code in keys:
            sym = xkb.xkb_state_key_get_one_sym(state, code + 8)
            if sym in share_keys.SPECIAL:
                waiting.setdefault(share_keys.SPECIAL[sym], [*held, code])
            elif (letter := xkb.xkb_keysym_to_utf32(sym)) >= 0x20 and letter != 0x7f:
                out.setdefault(chr(letter), [[*held, code]])
        xkb.xkb_state_unref(state)
    if keymap:
        xkb.xkb_keymap_unref(keymap)
    if context:
        xkb.xkb_context_unref(context)
    if not keymap:
        return {}
    for mark, first in waiting.items():
        if mark in ALONE:
            # Also instead of a press with AltGr: with the international American keyboard Linux has ' there, but Windows another sign.
            if len(first) < len(out.get(ALONE[mark], [[0] * 9])[0]):
                out[ALONE[mark]] = [first, [SPACE]]
        for letter in [c for c in out if c.isalpha()]:
            both = unicodedata.normalize("NFC", letter + chr(mark))
            if len(both) == 1 and len(out[letter]) == 1:
                out.setdefault(both, [first, *out[letter]])
    return out


def tidy(text):
    """The text as it is typed. Every kind of line end is one Enter, and what cannot be seen goes. So do line ends after the text: they often come
    along when a line is copied, and Enter at the end would send off a form or run a command that the person still wanted to look at."""
    return unicodedata.normalize("NFC", re.sub(r"\r\n?|[\u2028\u2029\v\f]", "\n", text or "").translate(UNSEEN)).rstrip("\n")


def strokes(text, keys, caps=False):
    """(the presses for this text, the characters that this keyboard cannot type). keys: from table(). caps: Caps Lock is on in the VM, which turns
    the meaning of Shift around for letters."""
    out, missing = [], []
    for c in text:
        presses = keys.get(c.swapcase() if caps and len(c.swapcase()) == 1 and c.swapcase().swapcase() == c else c)
        if presses:
            out += presses
        elif c not in missing:
            missing.append(c)
    return out, missing


def press(dom, presses, stopped=lambda: False):
    """Press these keys one after the other. Returns whether all of them were pressed. Not for the window's thread, because it takes its time.

    Shift goes down and comes up again with each letter that needs it, so nothing stays down in the VM when this is stopped."""
    for codes in presses:
        if stopped():
            return False
        began = time.monotonic()
        dom.sendKey(core.libvirt.VIR_KEYCODE_SET_LINUX, DOWN, codes, len(codes), 0)
        # libvirt does not wait until the key is up again. Without a pause QEMU would collect the presses, and stopping would come too late.
        time.sleep(max(0, EACH / 1000 - (time.monotonic() - began)))
    return True


# ------------------------------------------------ which keyboard

def layout_here():
    """The keyboard layout of this computer, such as "us" or "de+nodeadkeys". GNOME says which one is in use now. Elsewhere it is the one that was
    chosen when the system was installed."""
    schema = "org.gnome.desktop.input-sources"
    source = Gio.SettingsSchemaSource.get_default()
    if source and source.lookup(schema, True):
        kept = Gio.Settings.new(schema)
        there = [tuple(s) for s in kept.get_value("sources").unpack()]
        # mru-sources has the one in use first, but can also name some that were removed since.
        for kind, name in [s for s in map(tuple, kept.get_value("mru-sources").unpack()) if s in there] + there:
            if kind == "xkb" and name:
                return name
    found = {}
    try:
        with open("/etc/default/keyboard", encoding="utf-8") as f:
            found = dict(re.findall(r'^XKB(LAYOUT|VARIANT)="?([^"\n]*)"?', f.read(), re.M))
    except OSError:
        pass
    name, variant = (found.get(k, "").split(",")[0].strip() for k in ("LAYOUT", "VARIANT"))
    return (name or "us") + (f"+{variant}" if variant else "")


def layouts():
    """[(layout, its name)] to choose from: one for each language, by name, and the American one with waiting keys, which Windows offers as well."""
    out, part = [("us+intl", "English (US, international)")], ""
    try:
        with open("/usr/share/X11/xkb/rules/evdev.lst", encoding="utf-8") as f:
            for line in f:
                if line.startswith("!"):
                    part = line[1:].strip()
                elif part == "layout" and len(words := line.split(None, 1)) == 2 and words[0] != "custom":
                    out.append((words[0], words[1].strip()))
    except OSError:
        out.append(("us", "English (US)"))
    return sorted(out, key=lambda x: x[1])


# ------------------------------------------------ the window's side

class Typist:
    """Watches for Ctrl+V in a VM's screen, asks where that is needed, and types."""

    def __init__(self, app):
        self.app = app
        self.busy = ""                          # the VM that is typed into now
        self.stop = threading.Event()           # set to end that early
        self.waiting = False                    # Ctrl+V came, and the keys are not up yet
        self.eaten = set()                      # keys whose press the VM did not get, so it must not hear that they come up either
        self.newer_there = set()                # the VMs in which something was copied after the last time that something was copied here
        self.clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        self.clipboard.connect("owner-change", lambda *_: self.newer_there.clear())

    # -- the keys, which the window sees before the VM does

    def key(self, ev):
        """A key goes down. True if it is ours, so that the VM does not get it."""
        view = self.app.visible_view()
        if ev.keyval == Gdk.KEY_F11 or not self.reaches(view):
            return False
        uuid, state = view.desk.uuid, ev.state & Gtk.accelerator_get_default_mod_mask()
        letter = Gdk.keyval_to_lower(ev.keyval)
        if self.busy == uuid or self.waiting:
            # A key of the person among the typed ones would mix up the text, and a held Ctrl would turn it into commands.
            if ev.keyval == Gdk.KEY_Escape:
                self.stop.set()
        elif state == Gdk.ModifierType.CONTROL_MASK and letter == Gdk.KEY_v and uuid not in self.newer_there and not self.app.copying.receives(view):
            self.waiting = True
            self.stop.clear()
            GLib.timeout_add(30, self.when_up, view)
        else:
            if state == Gdk.ModifierType.CONTROL_MASK and letter in (Gdk.KEY_c, Gdk.KEY_x, Gdk.KEY_Insert):
                # The person copies inside the VM. The next Ctrl+V means that text and is left to the VM, until something is copied here again.
                self.newer_there.add(uuid)
            return False
        self.eaten.add(ev.hardware_keycode)
        return True

    def key_up(self, ev):
        """A key comes up. True if the VM never heard that it went down."""
        if ev.hardware_keycode in self.eaten:
            self.eaten.discard(ev.hardware_keycode)
            return True
        return False

    def reaches(self, view):
        """Whether the keys go to a VM's screen that leaves the copying to us. A terminal pastes by itself, and so does Remote Desktop. The text
        that stands in for the picture while a VM starts is a terminal, too, if the VM's system listens there."""
        if not self.app.showing_screen() or not self.app.typing_in_vm() or not view.desk or view.node.split("view|")[0] not in copying.KINDS:
            return False
        w = self.app.get_focus()
        while w and w is not view:
            if getattr(w, "speaks", False):
                return False
            w = w.get_parent()
        return True

    def when_up(self, view):
        """Called again and again until the person has let go of Ctrl. The VM knows that Ctrl is down, and with that the letters would be commands."""
        held = Gdk.Keymap.get_for_display(self.app.get_display()).get_modifier_state() & Gtk.accelerator_get_default_mod_mask()
        if held:
            return True
        if not self.app.is_active() or view is not self.app.visible_view() or not self.reaches(view):
            self.waiting = False                # the person went elsewhere with Ctrl down. Only the VM whose screen is in use gets the text
            return False
        # The display hands on that Ctrl came up a moment after the window hears of it.
        GLib.timeout_add(100, lambda: self.fetch(view, False) and False)
        return False

    # -- what is typed

    def asked(self, view):
        """The menu entry. It is there for every display, and only a click on it tells that Remote Desktop has a better way."""
        if view.node.split("view|")[0] == "rdp":
            # The VM's own keyboard belongs to its own screen, which Remote Desktop locks. The text would land in the sign-in there.
            self.app.message("Remote Desktop pastes by itself.", "Press Ctrl+V in the VM. To type into the VM's own screen instead, for example to sign in there, open "
                             "Direct Access, QEMU Screen, SPICE or VNC above the display and choose this entry again.", Gtk.MessageType.INFO)
        else:
            self.stop.clear()                   # an Esc from an earlier time does not count
            self.fetch(view, True)

    def fetch(self, view, ask):
        """Get the copied text. ask: the person chose the menu entry, and gets the question in any case."""
        def got(_clipboard, text):
            self.waiting = False
            if self.stop.is_set() or view.in_destruction():
                self.stop.clear()
            elif tidy(text):
                self.begin(view, tidy(text), ask)
            elif ask:
                self.app.message("There is no copied text.", "Copy the text on this computer first. Pictures and files cannot be typed.", Gtk.MessageType.INFO)
            else:
                self.run(view, [[CTRL, V]], "Handing Ctrl+V to the VM")         # nothing to type, so it was meant for the VM
        self.clipboard.request_text(got)

    def begin(self, view, text, ask):
        """Type it, after a question if that is needed: several lines, because Enter can set something off, a long text, or characters that the
        keyboard does not have."""
        if KEY.fullmatch(text.strip()):         # a product key, perhaps copied with a space beside it
            text = text.strip()
        plain = text.replace("-", "") if KEY.fullmatch(text) else text         # Windows Setup puts the dashes in by itself
        presses, missing = strokes(plain, table(self.layout(view.desk.uuid)), self.caps())
        if ask or missing or "\n" in plain or len(plain) > LONG:
            self.question(view, text)
        else:
            self.run(view, presses)

    def caps(self):
        return Gdk.Keymap.get_for_display(self.app.get_display()).get_caps_lock_state()

    def layout(self, uuid):
        """The VM's keyboard layout. Unless the person chose one, it is taken to be the same as here, as for everything else that is typed there."""
        return self.app.cfg.get("vm_keyboards", {}).get(uuid) or layout_here()

    def question(self, view, text):
        """Ask before typing. The choices are the same for every VM and text, and what is special about this text is said below them."""
        uuid, kept = view.desk.uuid, self.app.cfg.get("vm_keyboards", {})
        dlg = ask_card("Type the copied text", self.app)
        go = yes_or_cancel(dlg, "Type it")
        form, lines = Form(), text.count("\n") + 1
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=BETWEEN)
        box.add(label(f"virtual-virtman presses the keys for the {len(text)} copied characters on the keyboard of {view.title}. Click the field in the VM first."))
        names, here = layouts(), layout_here()
        there = form.combo("layout", "The VM's keyboard", [("", f"The same as here ({dict(names).get(here, here)})"), *names], kept.get(uuid, ""),
                           "If wrong signs come out, choose the keyboard that is set in the VM. Setup programs often start with English (US).")
        special = label("")
        special.set_max_width_chars(70)
        special.set_line_wrap(True)
        dash = OnOff("Type the dashes of the product key, too", no_show_all=True)
        dash.set_visible(bool(KEY.fullmatch(text)))
        for w in (form, dash, special):
            box.add(w)
        dlg.get_content_area().add(box)
        presses = []

        def look(*_):
            """Work out the keys for what is chosen now, and say what is special."""
            plain = text if dash.get_active() or not dash.get_visible() else text.replace("-", "")
            presses[:], missing = strokes(plain, table(form["layout"] or here), self.caps())
            notes = [f"It has {lines} lines. Enter is pressed after each but the last, which can run a command or send off a form."] if lines > 1 else []
            if len(presses) > LONG:
                notes.append(f"It takes about {round(len(presses) * EACH / 1000)} seconds. Esc in the VM's screen stops it.")
            if missing:
                # Not through App.message(), which would write them to the log.
                shown = "  ".join(c if c.isprintable() else f"U+{ord(c):04X}" for c in missing[:12]) + (" …" if len(missing) > 12 else "")
                notes.append(f"This keyboard cannot type: {shown}\nChoose another one, or copy the text without them.")
            if dash.get_visible() and not dash.get_active():
                notes.append("Windows adds the dashes by itself.")
            special.set_text("\n\n".join(notes))
            special.set_visible(bool(notes))
            go.set_sensitive(not missing)
        there.connect("changed", look)
        dash.connect("toggled", look)

        def answered(_d, said):
            chosen = form["layout"]
            if said == Gtk.ResponseType.OK:
                look()                          # Caps Lock may have changed while the question was open
                self.app.cfg["vm_keyboards"] = {k: v for k, v in {**kept, uuid: chosen}.items() if v}
                self.app.save()
            dlg.destroy()
            if said == Gtk.ResponseType.OK:
                self.run(view, list(presses))
        dlg.connect("response", answered)
        dlg.show_all()
        look()
        go.grab_focus()

    def run(self, view, presses, doing=""):
        """Press the keys in the background."""
        if self.busy:
            self.app.say("virtual-virtman is still typing. Esc in the VM's screen stops it.")
            return
        uuid, host = view.desk.uuid, self.app.hosts[view.desk.uri]
        self.busy = uuid
        self.stop.clear()

        def work():
            try:
                return press(host.dom(uuid), presses, self.stop.is_set)
            finally:
                self.busy = ""

        def done(whole):
            if not whole:
                self.app.say("Stopped typing. What was typed so far is in the VM.")
        self.app.bg(work, done, doing or f"Typing the copied text into {view.title} (Esc stops it)")
        if view.pane:
            view.pane.grab()                    # the menu or the question had the keyboard
