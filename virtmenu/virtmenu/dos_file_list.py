"""The list of what is in a .zip file or a folder: beside the files while one is chosen, and on the page that imports it for DOSBox."""
import os

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk, Pango  # noqa: E402

from . import dos_files, dosbox  # noqa: E402
from .ui import Scroll, Sunken, clear, full_names, label, readable  # noqa: E402


def size_of(n):
    return f"{n} bytes" if n < 1000 else f"{n / 1000:.0f} kB" if n < 1000000 else f"{n / 1000000:.1f} MB" if n < 1000000000 else f"{n / 1000000000:.1f} GB"


ICON, NAME, KIND, SIZE, ITEM, PLACE = range(6)  # the columns of the store. ITEM: a dos_files.Item. PLACE: the folder or .zip that its name counts from


class FileList(Gtk.Box):
    """The contents of a folder or .zip. In a folder, each folder and each .zip is one line with the icon of a folder. What is in it is only read when the person opens that line.

    chosen: the marked Item, or None for all of it. source: the folder or .zip in which that is, which is another one than path when it is in a .zip in the folder."""

    def __init__(self, picked=lambda: None, height=240, columns=("Name", "Kind", "Size")):
        """picked: called when the person marked something. columns: the first of these three, or all."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.path, self.quiet, self.zips = "", False, {}        # zips: {path: what is in it}, those that were read
        self.store = Gtk.TreeStore(str, str, str, str, object, object)
        self.view = Gtk.TreeView(model=self.store)
        for i, name in enumerate(columns, NAME):
            col = Gtk.TreeViewColumn(name)
            if i == NAME:
                sign = Gtk.CellRendererPixbuf()
                col.pack_start(sign, False)
                col.add_attribute(sign, "icon-name", ICON)
            text = Gtk.CellRendererText(**({"ellipsize": Pango.EllipsizeMode.MIDDLE} if i == NAME else {}))
            col.pack_start(text, True)
            col.add_attribute(text, "text", i)
            col.set_expand(i == NAME)
            self.view.append_column(col)
        full_names(self.view)                   # beside the files it is on no page that would do this
        self.scroll = Scroll(min_content_height=height)
        self.scroll.add(self.view)
        self.pack_start(Sunken(self.scroll), True, True, 0)
        self.note = Gtk.Box()
        self.pack_start(self.note, False, False, 0)
        self.view.get_selection().connect("changed", lambda *_: self.quiet or picked())
        self.view.connect("test-expand-row", lambda _v, it, _path: not self._load(self.store[it]))
        self.view.connect("row-activated", self._activated)
        self.show_all()

    def _marked(self):
        model, it = self.view.get_selection().get_selected()
        return (model[it][ITEM], model[it][PLACE]) if it else (None, self.path)

    @property
    def chosen(self):
        x, _place = self._marked()
        return None if x and x.kind == "zip" else x     # a .zip in a folder stands for all that is in it

    @property
    def source(self):
        x, place = self._marked()
        return os.path.join(place, x.name) if x and x.kind == "zip" else place

    def items(self, folder=""):
        """What is in the source, to look for programs: all of a .zip, and of a folder what is near. folder: only this one in it."""
        try:
            return self._zip(self.source) if dos_files.is_zip(self.source) else dos_files.near(self.source, folder)
        except dosbox.DosError:                 # said already where the person sees it, or when it is imported
            return []

    def _zip(self, path):
        if path not in self.zips:
            self.zips[path] = dos_files.listing(path)
        return self.zips[path]

    def _fill(self, above, items, place):
        """Add lines. The items of a .zip are all there at once, with the folders before what is in them. Those of a folder are only of that one."""
        lines, packed = {}, dos_files.is_zip(place)
        for x in items:
            folder, _slash, name = x.name.rpartition("/")
            opens = x.kind in ("folder", "zip")
            it = lines[x.name] = self.store.append(lines.get(folder, above), [
                "folder" if opens else "text-x-generic", readable(name), dos_files.WHAT[x.kind], "" if x.kind == "folder" else size_of(x.size), x, place])
            if opens and not packed:            # an empty line in it, or GTK would show nothing to open. _load() replaces it
                self.store.append(it, ["", "", "", "", None, None])

    def _load(self, row):
        """Read what is in a folder or .zip, now that its line opens. Returns whether there is something."""
        first = next(row.iterchildren(), None)
        if first and first[PLACE] is None:
            x, place, why = row[ITEM], row[PLACE], ""
            try:
                path = os.path.join(place, x.name)
                items, place = (self._zip(path), path) if x.kind == "zip" else (dos_files.entries(place, x.name), place)
                self._fill(row.iter, items, place)
                why = "" if items else f"{x.name} is empty."
            except dosbox.DosError as e:
                why = str(e)
            self._say(why)
            self.store.remove(first.iter)       # after the others came, or the line would close again
        return next(row.iterchildren(), None) is not None

    def _activated(self, view, path, _col):
        """A double click or Enter opens a folder or a .zip, and closes it again."""
        if not view.collapse_row(path):
            view.expand_row(path, False)

    def _say(self, why):
        clear(self.note)
        if why:
            self.note.add(label(why, "caution"))
            self.note.show_all()

    def open(self, path):
        """Show another .zip or folder, with the likeliest program marked. The same one again keeps what is marked."""
        if path == self.path:
            return
        self.path, self.zips, items, why = path, {}, [], ""
        packed = dos_files.is_zip(path)
        if path:
            try:
                items = self._zip(path) if packed else dos_files.entries(path)
                why = "" if items else "It is empty."
            except dosbox.DosError as e:
                why = str(e)
        self.quiet = True                       # filling the list is no choice of the person
        self.view.set_model(None)               # a full folder comes much faster when nobody looks
        self.store.clear()
        if items:
            size = size_of(sum(x.size for x in items)) if packed else ""        # of a folder it is not known without reading everything in it
            self.store.append(None, ["folder", f"All of {readable(os.path.basename(path.rstrip('/')))}", "", size, None, path])
        self._fill(None, items, path)
        self.view.set_model(self.store)
        self._say(why)
        if items:
            self.mark("")
            top = dos_files.root(items) if packed else ""
            if top:                             # a single folder would otherwise be all there is to see
                self.view.expand_row(self._row(top).path, False)
            best = dos_files.likely(self.items(), dos_files.title_of(path), surely=not packed)
            if best:
                self.mark(best.name)
        self.quiet = False

    def _row(self, name):
        """The line of what has this name in the path. The folders on the way to it are read."""
        rows, row, parts = self.store, None, name.split("/")
        for n in range(1, len(parts) + 1):
            row = next((r for r in rows if r[ITEM] and r[ITEM].name == "/".join(parts[:n])), None)
            if not row:
                return None
            if n < len(parts):
                self._load(row)
                rows = row.iterchildren()
        return row

    def mark(self, name):
        """Mark the item with this name, as the person would. "" is all of it."""
        row = self._row(name) if name else next(iter(self.store), None)
        if not row:
            return False
        self.view.expand_to_path(row.path)
        self.view.get_selection().select_path(row.path)
        if name:
            path = row.path
            GLib.idle_add(lambda: self.view.get_model() and self.view.scroll_to_cell(path, None, True, 0.4, 0) and False)         # the page can be gone by then
        return True


class ZipPreview(FileList):
    """The same beside the files, see cards.choose_path(). What is marked here is still marked on the page afterwards."""
    left = ("", "")                             # (path of the .zip, name of what was marked in it), for the page

    def __init__(self):
        super().__init__(self._keep, 120, ("What is in it",))         # there is little room beside the files
        self.set_size_request(120, -1)          # as little as it can get. Its real width is half of the space, see cards.equal_sides()
        self.hint = label("Click a .zip file to see what is in it.", "dim-label")
        self.pack_start(self.hint, False, False, 0)
        self.hint.show()

    def _keep(self):
        ZipPreview.left = self.path, self.chosen.name if self.chosen else ""

    def open(self, path):
        super().open(path)
        self._keep()

    def offer(self, path):
        """Show what is in the file that has the cursor. The space stays also for other files, or both sides would jump about with each click."""
        there = bool(path) and dos_files.is_zip(path)
        self.open(path if there else "")
        self.hint.set_visible(not there)
        return True
