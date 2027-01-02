"""Browse… on a Move screen: choose a program that isn't open yet. It starts on this computer, and as soon as its window is there, the page sends it to the other one.

GNOME doesn't say which window belongs to a program that was just started, because many programs hand the work to a copy that runs already. So the windows from before the start are remembered, and the first
new one that fits is taken, see Awaited. ProgramsPages.page_programs() asks that with each look at the windows."""
import os

from gi.repository import Gdk, Gio, GLib, Gtk

from .cards import Card, choose_path
from .ui import BETWEEN, Scroll, Sunken, full_names

PATIENT = 60                                    # seconds in which the window of a started program is waited for. A large one on a slow disk needs them
HANDED = 8                                      # seconds after which a window that was open before is taken, when the program only came forward and opened no new one
ROWS = Gtk.IconSize.LARGE_TOOLBAR


class Awaited:
    """A program that was started and whose window isn't there yet."""

    def __init__(self, name, key, before, now):
        """name, key: as programs.Window has them, or "" for what isn't known. before: the ids of the windows that were open. now: seconds, of any clock that only goes forward."""
        self.name, self.key, self.before, self.began, self.sent = name, key, frozenset(before), now, None

    def fits(self, w):
        return bool(self.key and w.key == self.key or self.name and w.app.casefold() == self.name.casefold())

    def find(self, windows, now):
        """The id of the window that has to go now, or None. windows: [programs.Window] from the lowest to the topmost.

        It goes on after the first one: some programs show a small picture while they start, which closes, and their real window comes after that."""
        if self.sent in {w.id for w in windows}:
            return None
        new = [w for w in windows if w.id not in self.before and w.id != self.sent and not w.own]
        fit = [w for w in new if self.fits(w)]
        known = self.name or self.key
        # A program without an entry in the list of programs is known by nothing, and so is one whose window has another name than its entry. Then any new window is the best guess, after a moment
        # in which the right one could have come
        found = fit or (new if not known or now - self.began > HANDED / 2 else [])
        if not found and not self.sent and now - self.began > HANDED:
            found = [w for w in windows if self.fits(w) and not w.own]
        if not found:
            return None
        self.sent = found[-1].id
        return self.sent

    def over(self, now):
        return now - self.began > PATIENT


def installed():
    """[Gio.AppInfo] as GNOME's own list of programs has them, in the order of the alphabet."""
    return sorted((a for a in Gio.AppInfo.get_all() if a.should_show()), key=lambda a: a.get_display_name().casefold())


def words(app):
    """In what the search looks: its name in this language and in English, what it is for, and its command. So "word" finds Writer, as in GNOME's own search."""
    more = [app.get_generic_name(), *(app.get_keywords() or ())] if isinstance(app, Gio.DesktopAppInfo) else []
    return " ".join(x for x in (app.get_display_name(), app.get_name(), app.get_description(), app.get_executable(), *more) if x).casefold()


def key_of(app):
    return (app.get_id() or "").removesuffix(".desktop")


def runs(path):
    """Whether a file is a program itself. The mark for that isn't enough: on a Windows disk or a USB stick every file has it, pictures as well."""
    try:
        with open(path, "rb") as f:
            return os.access(path, os.X_OK) and f.read(4)[:4].startswith((b"\x7fELF", b"#!"))
    except OSError:
        return False


def outside():
    """What a program gets along that is started from here. virtual-virtman runs through XWayland, see data/virtmenu, and others must not do that because of it."""
    context = Gdk.Display.get_default().get_app_launch_context()
    context.unsetenv("GDK_BACKEND")
    return context


def start(chosen):
    """Start a Gio.AppInfo, or what belongs to a file: a program runs, and anything else opens in the program that this computer has for it. Returns (name, key) for Awaited. Raises GLib.Error, or OSError."""
    if isinstance(chosen, str):
        path, chosen = chosen, None
        if path.endswith(".desktop"):
            chosen = Gio.DesktopAppInfo.new_from_filename(path)
        if runs(path):
            GLib.spawn_async([path], envp=outside().get_environment(), working_directory=os.path.dirname(path), flags=GLib.SpawnFlags.DEFAULT)
            return "", ""
        if not chosen:
            file = Gio.File.new_for_path(path)
            chosen = file.query_default_handler(None)
            chosen.launch([file], outside())
            return chosen.get_name(), key_of(chosen)
    chosen.launch([], outside())
    return chosen.get_name(), key_of(chosen)


def choose(app, where):
    """Ask which program. app: the window. where: the name of the computer that gets it. Returns a Gio.AppInfo, the path of a file, or None."""
    card = Card(f"Start a program for {where}", app)
    find = Gtk.SearchEntry(placeholder_text="Search", halign=Gtk.Align.START, width_chars=30)
    store = Gtk.ListStore(Gio.Icon, str, str, object, str)          # the icon, the name, what it is for, the program, and what the search looks in
    for a in installed():
        store.append([a.get_icon() or Gio.ThemedIcon.new("application-x-executable"), a.get_display_name(), a.get_description() or "", a, words(a)])
    seen = store.filter_new()
    seen.set_visible_func(lambda m, it, _d: all(w in (m[it][4] or "") for w in find.get_text().casefold().split()))
    view = Gtk.TreeView(model=seen, headers_visible=False, enable_search=False)
    view.append_column(Gtk.TreeViewColumn("", Gtk.CellRendererPixbuf(stock_size=ROWS, xpad=4, ypad=2), gicon=0))
    for n in (1, 2):
        view.append_column(Gtk.TreeViewColumn("", Gtk.CellRendererText(xpad=6), text=n))
    full_names(view)
    mark = view.get_selection()

    def first(*_):
        """After each letter the first one is marked, so that Enter starts it."""
        seen.refilter()
        if len(seen):
            mark.select_path(0)
            view.scroll_to_cell(0, None, False, 0, 0)
    find.connect("search-changed", first)
    find.connect("activate", lambda _e: card.response(Gtk.ResponseType.OK))
    view.connect("row-activated", lambda *_: card.response(Gtk.ResponseType.OK))
    inside = Scroll(min_content_height=300, vexpand=True)
    inside.add(view)
    box = card.get_content_area()
    box.set_spacing(BETWEEN)
    box.pack_start(find, False, False, 0)
    box.pack_start(Sunken(inside), True, True, 0)
    card.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Other file…", Gtk.ResponseType.APPLY, "Start and send", Gtk.ResponseType.OK)
    card.set_default_response(Gtk.ResponseType.OK)
    first()
    answer = card.run()
    model, at = mark.get_selected()
    chosen = model[at][3] if at else None
    card.destroy()
    if answer == Gtk.ResponseType.APPLY:
        return choose_path(f"A program or a file for {where}", app, "Open and send", Gtk.FileChooserAction.OPEN, folder=os.path.expanduser("~")) or None
    return chosen if answer == Gtk.ResponseType.OK else None
