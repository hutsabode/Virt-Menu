"""The names and icons of this computer's programs, for the taskbar of a Windows VM.

In the VM all their windows belong to one program, our helper, so Windows put all of them behind one button with the helper's icon. Windows groups windows by a name that each window can have
(its AppUserModelID), and it takes the icon from the window. So the helper gets both for each window, see DRESS in helper/show.h: one button for each program, and several windows of the same program share one, as
Windows does it with its own.

GNOME's extension says which program a window belongs to, but only by its name, and without an icon. A newer extension could say more, but GNOME loads that only at the next sign-in. The list of
installed programs has the same names, with the icons."""
import re
import threading
import time
import zlib
from collections import namedtuple

from gi.repository import GdkPixbuf, Gio, GLib, Gtk

from . import programs
from .debug import log

OWN = "virtmenu"                                # what GNOME knows virtual-virtman itself by, and the name of its icon

SIZES = 16, 24, 32, 48, 64                      # pixels. Windows wants 16 and 32 on a monitor of usual size, and more on an enlarged one. The helper takes the closest
USUAL = 2                                       # PROGRAM_USUAL in helper/show.h: a window that people know as one. Nothing else gets a button
GENERIC = "application-x-executable"            # the icon of a program that has none, or that isn't in the list of programs
AGAIN = 3                                       # seconds after which a new window is asked about once more: GNOME can need a moment to know the program that it belongs to

# number: another one for each program, so that the loans know what they have sent. key: what Windows groups by. name: as people know it. pictures: [(size, pixels as blue, green, red, alpha)]
Dress = namedtuple("Dress", "number key pictures name", defaults=("",))


def key_of(name):
    """What Windows shall group by. It takes no spaces and at most 128 letters. Letters that are left out could make two programs the same, so then a number of the whole name follows."""
    plain = re.sub(r"[^A-Za-z0-9._-]", "", name)[:32]
    return "VirtualVirtman." + (plain if plain == name else f"{plain}.{zlib.crc32(name.encode()):08x}")


def pixels(pixbuf, size):
    """A GdkPixbuf as size x size pixels in the order that Windows wants, in the middle if it isn't square."""
    w, h = pixbuf.get_width(), pixbuf.get_height()
    if max(w, h) != size:
        by = size / max(w, h)
        w, h = max(1, round(w * by)), max(1, round(h * by))
        pixbuf = pixbuf.scale_simple(w, h, GdkPixbuf.InterpType.BILINEAR)
    if not pixbuf.get_has_alpha():
        pixbuf = pixbuf.add_alpha(False, 0, 0, 0)
    data, line, out = pixbuf.get_pixels(), pixbuf.get_rowstride(), bytearray(size * size * 4)
    left, top = (size - w) // 2, (size - h) // 2
    for y in range(h):
        at = ((top + y) * size + left) * 4
        out[at:at + w * 4] = data[y * line:y * line + w * 4]
    out[0::4], out[2::4] = out[2::4], out[0::4]
    return bytes(out)


def picture(name, written, size):
    """The icon of a program as a GdkPixbuf, or None when this computer has not even the general one. name: as GNOME calls the program. written: the icon that GNOME shows for it, as text, or ""."""
    theme = Gtk.IconTheme.get_default()
    for one in (Icons._written(written) or Icons._icon(name), Gio.ThemedIcon.new(GENERIC)):
        try:
            found = one and theme.lookup_by_gicon(one, size, Gtk.IconLookupFlags.FORCE_SIZE)
            if found:
                return found.load_icon()
        except GLib.Error as e:                 # a broken file. The general one is tried next
            log.info("The icon of %s in %d pixels: %s", name, size, e.message)
    return None


class Icons:
    """The loans ask of() for each picture, in their own threads, so it only looks up what is known and never waits. What is new is found out meanwhile."""

    def __init__(self):
        self.apps = {}                          # {(what tells it apart, its name, its icon) of a program: Dress}. Drawn once, because an icon hardly changes
        self.windows = {}                       # {GNOME's number of a window: (Dress, or None when GNOME doesn't list it, when it was asked, whether that was the last time)}
        self.asking, self.asked = False, 0.0

    def of(self, them):
        """{number of the window: Dress} for these programs, as far as it is known. them: as desk_more.Extra.programs() has them, the lowest one first."""
        now, out, below, ask = time.monotonic(), {}, None, False
        for number, _at, flags, _title in them:
            if not flags & USUAL:
                continue
            dress, when, last = self.windows.get(number, (None, 0.0, False))
            ask = ask or not when or not last and now - when > AGAIN
            if when:
                # GNOME's list leaves out dialogs that belong to a window. Such a one is right above its window, so it goes with the program below it
                below = dress or below
                if below:
                    out[number] = below
        if ask and not self.asking and now - self.asked > 0.3:
            self.asking, self.asked = True, now
            threading.Thread(target=self._ask, args=([n for n, _at, flags, _title in them if flags & USUAL],), daemon=True, name="icons").start()
        return out

    def _ask(self, numbers):
        """In a thread, because GNOME may take a moment to answer. The icons are for GTK, and that belongs to the window's thread."""
        try:
            # By the same thing as GNOME's own dock. By the name alone, a terminal and the one for root were one program, with one button and one icon
            names = {w.id: (OWN, OWN, OWN) if w.own else (w.key or w.app, w.app, w.icon) for w in programs.look()[0]}
        except GLib.Error as e:
            log.info("The programs' names for the VM's taskbar: %s", e.message)
            names = {}
        GLib.idle_add(self._found, numbers, names)

    def _found(self, numbers, names):
        try:
            now = time.monotonic()
            known = {n: one for n, one in self.windows.items() if n in names}           # what was closed is forgotten
            for n in numbers:
                known[n] = self._dress(names[n]) if n in names else None, now, n in self.windows
            self.windows = known                # replaced, never changed, because the loans read it
        finally:
            self.asking = False
        return False

    def _dress(self, program):
        if program not in self.apps:
            key, name, written = program
            pictures = [(size, pixels(one, size)) for size in SIZES if (one := picture(name, written, size))]
            # A Linux VM goes by the name alone, see lend.Loan._dress(), so a second program with the same name gets a number
            same = sum(name == n for _key, n, _icon in self.apps)
            name += f" {same + 1}" if same else ""
            self.apps[program] = Dress(len(self.apps) + 1, key_of(key), pictures, name)
        return self.apps[program]

    @staticmethod
    def _written(text):
        """The icon that GNOME shows for a program, from what it wrote down, or None."""
        try:
            return Gio.Icon.new_for_string(text) if text else None
        except GLib.Error as e:
            log.info("The icon %s: %s", text, e.message)
            return None

    @staticmethod
    def _icon(name):
        """The icon of the installed program with this name, or None. Several can have the same name, and the one that people see in the list of programs comes first."""
        same = sorted((a for a in Gio.AppInfo.get_all() if a.get_name() == name), key=lambda a: not a.should_show())
        return next((a.get_icon() for a in same if a.get_icon()), None)
