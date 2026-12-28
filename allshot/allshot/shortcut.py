"""The keyboard shortcut, as one of GNOME's own custom shortcuts, so that it works everywhere on the desktop."""
from gi.repository import Gio

BASE = "org.gnome.settings-daemon.plugins.media-keys"
PATH = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/allshot/"
COMMAND, DEFAULT = "allshot shoot", "<Control>Print"


def _known(schema):
    return Gio.SettingsSchemaSource.get_default().lookup(schema, True) is not None


def possible():
    return _known(BASE) and _known(BASE + ".custom-keybinding")


def _entry(path=PATH):
    return Gio.Settings.new_with_path(BASE + ".custom-keybinding", path)


def get():
    """The keys, or "" when it is off."""
    if not possible() or PATH not in Gio.Settings.new(BASE).get_strv("custom-keybindings"):
        return ""
    return _entry().get_string("binding")


def taken_by(keys):
    """What already uses these keys, or None."""
    for path in Gio.Settings.new(BASE).get_strv("custom-keybindings"):
        if path != PATH and _entry(path).get_string("binding").lower() == keys.lower():
            return _entry(path).get_string("name")
    for schema in ("org.gnome.shell.keybindings", "org.gnome.desktop.wm.keybindings", "org.gnome.mutter.keybindings", BASE):
        if not _known(schema):
            continue
        s = Gio.Settings.new(schema)
        for key in s.list_keys():
            value = s.get_value(key)
            if value.get_type_string() == "as" and keys.lower() in (v.lower() for v in value.unpack()):
                return key.replace("-", " ")
    return None


def put(keys):
    """Use these keys. "" turns the shortcut off."""
    base = Gio.Settings.new(BASE)
    paths = [p for p in base.get_strv("custom-keybindings") if p != PATH]
    if keys:
        e = _entry()
        e.set_string("name", "All Shot: picture of everything")
        e.set_string("command", COMMAND)
        e.set_string("binding", keys)
        paths.append(PATH)
    base.set_strv("custom-keybindings", paths)
    Gio.Settings.sync()
