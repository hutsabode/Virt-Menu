"""The order of the lines in the file manager. See line_order() in virtmenu/image_pages.py."""
from gi.repository import Gtk

from virtmenu import folders, image_pages


def test_the_line_up_stays_first_and_sizes_are_numbers():
    store = Gtk.ListStore(str, object)
    store.set_sort_func(0, image_pages.line_order, lambda i: i.size)
    for i in (folders.Item("big", "/big", size=10 << 30), image_pages.UP, folders.Item("small", "/small", size=9 << 20)):
        store.append([i.name, i])
    for way, names in ((Gtk.SortType.ASCENDING, ["..", "small", "big"]), (Gtk.SortType.DESCENDING, ["..", "big", "small"])):
        store.set_sort_column_id(0, way)
        assert [r[0] for r in store] == names
