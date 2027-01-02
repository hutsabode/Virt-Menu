"""The Amiga's front/back button, which comes along with virtual-virtman: a small button in the corner of each monitor of this computer. Each click brings the next window there to the front.

It is AmigaGadget, which was called Depth Gadget before 1.0.2, so its inner names are still the old ones. It is a program of its own (GPL 2 or later), made as an extension of GNOME. Its package can be installed as well. Both have the same name for GNOME, which loads only one of them and prefers
the one in the person's own folder. So this brings a copy there only while the package is missing, and takes it away when the package has come, or an old copy would win over a newer package. The copy can't lie
where the package puts its own, because then apt would refuse to install both."""
import json
import os
import shutil

from gi.repository import Gio, GLib

from . import programs
from .debug import log

NAME = "depth-gadget@hutsabode"
OURS = next((p for p in (os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "depth-gadget"),) if os.path.isdir(p)), "/usr/share/virtmenu/depth-gadget")
PACKAGE = "/usr/share/gnome-shell/extensions/" + NAME
MARK = "from-virtual-virtman"                   # a file in our copy. A folder without it was put there by the person, and is never touched


changed = False                                 # whether GNOME still runs another copy than the one that is there now. Only a sign-in ends that, and until then its settings can't open


def home():
    """Where GNOME looks for this person's own extensions."""
    return os.path.join(GLib.get_user_data_dir(), "gnome-shell", "extensions", NAME)


def version(folder):
    """What its metadata.json says, or "" when there is none."""
    try:
        with open(os.path.join(folder, "metadata.json"), encoding="utf-8") as f:
            return str(json.load(f).get("version-name") or "")
    except (OSError, ValueError):
        return ""


def bring():
    """See to it that GNOME finds the button: with the package, our copy goes, and without it, our copy is there in the version that we have. Returns whether something changed, which GNOME sees at the next
    sign-in."""
    to = home()
    mine = os.path.exists(os.path.join(to, MARK))
    if os.path.isdir(PACKAGE):
        if mine:
            shutil.rmtree(to)
            log.info("AmigaGadget: the separate package is installed, so our copy is gone")
        return mine
    if os.path.lexists(to) and not mine or mine and version(to) == version(OURS):
        return False
    new = to + ".new"                           # as a whole or not at all: GNOME must not find half a button
    shutil.rmtree(new, ignore_errors=True)
    shutil.copytree(OURS, new)
    with open(os.path.join(new, MARK), "w", encoding="utf-8") as f:
        f.write("virtual-virtman put this folder here, and renews or removes it.\n")
    if mine:
        shutil.rmtree(to)
    os.rename(new, to)
    log.info("AmigaGadget: version %s is in %s", version(to), to)
    return True


def is_on():
    """Whether the person wants it, whoever turned it on: the button here, its own program or GNOME's list of extensions."""
    settings = Gio.Settings.new("org.gnome.shell")
    return NAME in settings.get_strv("enabled-extensions") and NAME not in settings.get_strv("disabled-extensions")


def there():
    """Whether this desktop has such buttons at all: only GNOME does."""
    found = Gio.SettingsSchemaSource.get_default()
    return bool(found and found.lookup("org.gnome.shell", True)) and programs.how(NAME) != programs.OTHER


def stale():
    """Whether GNOME runs a copy that was replaced or deleted since the sign-in. The folder that it names also tells this when virtual-virtman was started anew in between."""
    try:
        about, = programs._call(programs.SHELL, "/org/gnome/Shell", "org.gnome.Shell.Extensions", "GetExtensionInfo", GLib.Variant("(s)", (NAME,)))
    except GLib.Error:
        return changed
    return changed or bool(about.get("path")) and not os.path.isdir(about["path"])


def switch(on):
    """Turn it on or off. Returns what programs.how() says then."""
    if on:
        bring()
        return programs.turn_on(NAME)
    return programs.turn_off(NAME)


def renew():
    """At the start of virtual-virtman: a newer version came with an update, or the package was installed or removed. Only for who uses the button."""
    global changed
    if there() and is_on():
        changed = bring()


def settings():
    """Open its own settings: where the buttons are and how large."""
    programs._call(programs.SHELL, "/org/gnome/Shell", "org.gnome.Shell.Extensions", "OpenExtensionPrefs", GLib.Variant("(ssa{sv})", (NAME, "", {})))
