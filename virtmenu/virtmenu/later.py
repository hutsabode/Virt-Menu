"""New VMs that are not built yet, kept in files so that they are still there after the program or the computer was closed."""
import json
import os
import time

from gi.repository import GLib, Gtk

from . import debug, own_files
from .ui import Options, make_menu, open_menu

FOLDER = os.path.expanduser("~/.local/share/virtmenu/drafts")
SECRET = ("password", "again", "key", "db_password")           # never written to a file
VERSION = 1


def path_of(uuid):
    return os.path.join(FOLDER, os.path.basename(uuid) + ".json")


def keep(d):
    """Write one down. Only the person's own account can read it."""
    own_files.write_json(path_of(d["uuid"]), d, mode=0o600, folder_mode=0o700, aside=".tmp")


def drop(uuid):
    try:
        os.remove(path_of(uuid))
    except FileNotFoundError:
        pass


def load():
    """Uuid -> what was kept. A file that cannot be read is left alone and mentioned in the log."""
    out = {}
    try:
        names = os.listdir(FOLDER)
    except OSError:
        return out
    for n in sorted(names):
        if not n.endswith(".json"):
            continue
        try:
            with open(os.path.join(FOLDER, n), encoding="utf-8") as f:
                d = json.load(f)
            if d["version"] == VERSION and isinstance(d["forms"], dict) and d["name"] and d["which"]:
                out[d["uuid"]] = d
        except (OSError, ValueError, KeyError, TypeError):
            debug.log.exception("Reading %s", n)
    return dict(sorted(out.items(), key=lambda x: x[1]["when"]))


def values(form):
    """What is chosen in a form, without secrets and without numbers that were only suggested."""
    out = {}
    for k in form.fields:
        w = form.rows[k][1]
        if k in SECRET or isinstance(w, Options) and not w.touched:
            continue
        out[k] = form[k]
    return out


def put(form, key, value):
    """Set one field of a form, whatever kind of control it is."""
    if key not in form.rows:
        return
    w = form.rows[key][1]
    if isinstance(w, Options):
        w.choose(value)
    elif isinstance(w, Gtk.ComboBoxText) and w.get_has_entry():
        w.get_child().set_text(str(value))
    elif isinstance(w, Gtk.ComboBox):
        w.set_active_id(str(value))
    elif isinstance(w, Gtk.CheckButton):
        w.set_active(bool(value))
    elif isinstance(w, Gtk.SpinButton):
        w.set_value(value)
    elif isinstance(w, Gtk.Entry):
        w.set_text(str(value))
    elif hasattr(w, "entry"):
        w.entry.set_text(str(value))
    elif hasattr(w, "choose"):                  # the list of hard drives
        w.choose(value)


class LaterPages:
    """Keeping, listing and opening VMs that are not finished."""
    saved = None

    def drafts_kept(self, uri=None):
        if self.saved is None:
            self.saved = load()
        return [s for s in self.saved.values() if uri is None or s["uri"] == uri]

    def kept_state(self, s):
        """What the lists say about one that is not built. Several can have the same name, and then the day and time tell them apart."""
        same = sum(x["name"] == s["name"] for x in self.drafts_kept(s["uri"])) > 1
        return "not built yet" + (time.strftime(", %b %-d, %H:%M", time.localtime(s["when"])) if same else "")

    @staticmethod
    def draft_state(d):
        """Everything that was chosen, as plain data for a file. Passwords are left out, because the file is not encrypted."""
        a = d.answers()
        given = {k: v for k, v in d.given.items() if k not in SECRET and k != "kept"}
        given.update(cards=a["cards"], devices=a["devices"], usb=a["usb"], name=a["name"])
        return dict(version=VERSION, uuid=d.uuid, which=d.which, uri=d.uri, name=a["name"] or "vm", given=given, xml=dict(d.edits),
                    forms={k: values(f) for k, f in d.forms.items()}, customize=bool(a.get("customize")))

    def keep_draft(self, d, now=False):
        """Keep a new VM when the person has changed something in it, or always with now."""
        s = self.draft_state(d)
        if not now and (time.monotonic() < d.settled or s == d.as_kept):
            if d.as_kept is None or time.monotonic() < d.settled:
                d.as_kept = s                   # what was filled in for the person is not worth keeping
            return
        self.drafts_kept()
        d.as_kept = s
        s = dict(s, when=time.time(), now=d.now)
        keep(s)
        self.saved[d.uuid] = s
        self.rebuild_tree()

    def save_for_later(self, d):
        """Keep it, close it and say where to find it again."""
        self.keep_draft(d, True)
        uri, name = d.uri, d.answers()["name"]
        self.drop_draft(d.which)
        self.go(f"vms|{uri}")
        self.say(f"{name} is kept. You find it in the menu under All VMs, also after a restart.")

    def forget_kept(self, uuid):
        self.drafts_kept()
        drop(uuid)
        if self.saved.pop(uuid, None):
            self.rebuild_tree()

    def page_later(self, uuid):
        """Go on with one that was kept."""
        self.drafts_kept()
        for d in self.drafts.values():
            if d.uuid == uuid:
                GLib.idle_add(lambda d=d: self.go(f"part|{d.which}|{d.now}") and False)
                return
        s = self.saved.get(uuid)
        if s is None or s["uri"] not in self.hosts:
            GLib.idle_add(lambda: self.go("home") and False)
            return
        for d in list(self.drafts.values()):    # it is kept as well, if there was anything to keep
            self.keep_draft(d)
            self.drop_draft(d.which)
        given = dict(s["given"], uuid=uuid, kept=s)
        if s["which"] == "ai":
            self.start_draft(self.build_draft(given))
            self.after_filling("ai", s["now"])
        else:
            self.own_installer(s["uri"], given)

    def fill_kept(self, d):
        """Put back what was chosen, right after the parts were made."""
        s = d.given.get("kept")
        if not s:
            return
        for part, fields in s["forms"].items():
            for k, v in fields.items():
                if part in d.forms:
                    put(d.forms[part], k, v)
        d.edits.update(s["xml"])
        if hasattr(d, "custom"):
            d.custom.set_active(s["customize"])

    def kept_menu(self, uuid, event, widget):
        """The right-click menu of a VM that is not built yet. It has fewer entries, because there is nothing yet to start or to clone."""
        m = make_menu([("Go on", lambda: self.go(f"later|{uuid}")), ("Delete…", lambda: self.ask_forget_kept(uuid))], widget)
        open_menu(m, event)
        self.open_menu = m
        return m

    def ask_forget_kept(self, uuid):
        """Delete the choices after a question. A page that shows them must close, or saving it would bring them back."""
        s = self.saved.get(uuid)
        if s and self.ask(f"Delete {s['name']}?", "It is not built yet, so only your choices for it are deleted.", "Delete", danger=True):
            for d in list(self.drafts.values()):
                if d.uuid == uuid:
                    self.drop_draft(d.which)
            self.forget_kept(uuid)
            if (self.current or "").startswith(("part|", "later|")):
                self.go(f"vms|{s['uri']}")
