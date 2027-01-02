"""Copy the texts of virtual-virtman's own pages: with the mouse, with Ctrl+C and with the right mouse button.

GTK lets nobody mark the text of a Gtk.Label unless the program allows it for each single one. Only a few did, so a warning or a message could be read but not be sent to anybody. Here it is
allowed for all of them in one place: ui.py calls appears() for every widget that comes into sight, and that is all a page has to do for it, which is nothing.

What can be done, the same on every page, in every question and in the text below a VM's screen:
- Mark a text with the mouse and press Ctrl+C. A double click marks a word, a triple click a line.
- Press Ctrl+C in a list. That copies the highlighted lines.
- Click any text or list with the right mouse button. The menu can also copy the whole page, because GTK 3 can't mark across several texts.

A VM's screen is not touched by any of this: there, Ctrl+C and the right mouse button belong to the VM. copying.py brings copied text into a VM and back."""
import weakref

from gi.repository import Gdk, Gtk

NOT_OURS = (Gtk.Button, Gtk.MenuItem, Gtk.HeaderBar, Gtk.FileChooserWidget)     # a click on a text in these does something, or GTK has a menu of its own there
NOT_HERE = ("picture-line",)                    # this line lies on the live picture of a VM, and a click on it is meant for the VM
marked = lambda: None                           # noqa: E731  the text that was clicked last, as a weak reference, so that a closed page doesn't stay in memory


# ------------------------------------------------ which texts can be marked

def can_be_marked(w):
    """Whether the mouse may mark the text of this label. Not where a click on it does something already: a label that can be marked takes the click for itself, and the button or the line of a
    list below it would never hear of it. The menu of the right mouse button works on those lines all the same."""
    inner, w = w, w.get_parent()
    while w:
        if isinstance(w, NOT_OURS) or isinstance(w, Gtk.ListBoxRow) and w.get_activatable() or any(map(w.get_style_context().has_class, NOT_HERE)):
            return False
        if isinstance(w, Gtk.Expander) and w.get_label_widget() is inner or isinstance(w, Gtk.Notebook) and w.page_num(inner) < 0:       # the words that open it, and the name of a tab
            return False
        if isinstance(w, Gtk.Window):           # a tooltip and the like goes away before anybody could mark it
            return w.get_window_type() == Gtk.WindowType.TOPLEVEL
        inner, w = w, w.get_parent()
    return False


def has_link(w):
    return "<a " in w.get_label()


def _keys(w, *_):
    """The Tab key goes from field to field and must not stop at every text between them. So a text takes the keyboard only from the click on it until something else has it. One with a link keeps
    it, or nobody could open the link without a mouse."""
    w.set_can_focus(has_link(w) or w.has_focus() or w.is_focus())


def _pressed(w, ev):
    """The mouse button goes down on a text that can be marked."""
    global marked
    if ev.button == 3 and ev.type == Gdk.EventType.BUTTON_PRESS:
        open_for(w, ev)
        return True                             # GTK's own menu would offer Cut, Paste and Delete, which never work here
    if ev.button == 1:
        w.set_can_focus(True)                   # without the keyboard, GTK marks nothing
        marked = weakref.ref(w)
        line = w.get_ancestor(Gtk.ListBoxRow)
        if line and line.get_parent().get_selection_mode() in (Gtk.SelectionMode.SINGLE, Gtk.SelectionMode.BROWSE):
            line.get_parent().select_row(line)  # the list doesn't hear of this click, and highlights the line at every other one
    return False


def appears(w):
    """A widget comes into sight. This can happen often to the same one, so each is prepared only once."""
    if isinstance(w, Gtk.Label):
        if not hasattr(w, "copies") and can_be_marked(w):
            w.copies = True
            w.set_selectable(True)
            _keys(w)
            w.connect("button-press-event", _pressed)
            w.connect("focus-out-event", lambda w, _e: _keys(w))
            w.connect("notify::label", _keys)
    elif isinstance(w, Gtk.TreeView):
        if not hasattr(w, "copies") and not w.get_ancestor(Gtk.FileChooserWidget):
            w.copies = True
            w.connect("button-press-event", _tree_pressed)      # after those of the list itself, so a list with a menu of its own keeps that
    elif isinstance(w, Gtk.Window) and w.get_window_type() == Gtk.WindowType.TOPLEVEL and not hasattr(w, "copies"):
        w.copies = True
        # GTK marks a whole text when it gets the keyboard, which looks as if something was chosen
        w.get_settings().set_property("gtk-label-select-on-focus", False)
        w.connect("button-press-event", _window_pressed)
        w.connect("key-press-event", _key)


# ------------------------------------------------ what a widget says

def words_of(w):
    """What is marked in this label, or ""."""
    if not isinstance(w, Gtk.Label) or not w.get_selectable():
        return ""
    some, start, end = w.get_selection_bounds()
    return w.get_text()[start:end] if some else ""


def tree_lines(view, only_marked):
    """The lines of a list with columns as text, a tab between the columns, so that a spreadsheet takes them apart again. A folded branch is left out, as on the screen."""
    model, out = view.get_model(), []
    if not model:
        return out
    chosen = view.get_selection()

    def one(_model, path, it, *_):
        above = path.copy()
        if above.get_depth() > 1 and above.up() and not view.row_expanded(above):
            return False
        if only_marked and not chosen.iter_is_selected(it):
            return False
        cells = []
        for col in (c for c in view.get_columns() if c.get_visible()):
            col.cell_set_cell_data(model, it, False, False)     # so that the cells hold this line, also where a function fills them
            cells.append(" ".join(filter(None, (_cell(c) for c in col.get_cells() if c.get_property("visible")))))
        out.append("\t".join(cells).rstrip())
        return False
    model.foreach(one)
    return [line for line in out if line]


def _cell(cell):
    if isinstance(cell, Gtk.CellRendererToggle):
        return "[x]" if cell.get_active() else "[ ]"
    return cell.get_property("text") or "" if isinstance(cell, Gtk.CellRendererText) else ""


def _in_order(w):
    """What is in a container, in lines from top to bottom, each from left to right."""
    kids = [k for k in w.get_children() if k.get_mapped()]
    if isinstance(w, Gtk.Grid):
        lines = {}
        for k in kids:
            lines.setdefault(w.child_get_property(k, "top-attach"), []).append((w.child_get_property(k, "left-attach"), k))
        return [[k for _x, k in sorted(line, key=lambda at: at[0])] for _y, line in sorted(lines.items())]
    if isinstance(w, Gtk.Box) and w.get_orientation() == Gtk.Orientation.HORIZONTAL:
        return [sorted(kids, key=lambda k: k.get_allocation().x)]       # what is packed from the end comes last in GTK's own order, but not on the screen
    if isinstance(w, Gtk.ListBox):              # it knows them only by their place
        kids.sort(key=lambda k: k.get_index())
    return [[k] for k in kids]


def text_of(w):
    """All that can be read in this part of a page, as lines of text. Buttons are left out, because they say what could be done and not what is. What stands as dots in a field, such as a password,
    never gets into it."""
    if not w.get_mapped():
        return ""
    if isinstance(w, Gtk.Label):
        return w.get_text().strip()
    if isinstance(w, Gtk.Entry):                # a field for numbers is one, too
        return w.get_text() if w.get_visibility() else ""
    if isinstance(w, Gtk.ComboBoxText):
        return w.get_active_text() or ""
    if isinstance(w, Gtk.TextView):
        return w.get_buffer().get_property("text").strip()
    if isinstance(w, Gtk.TreeView):
        return "\n".join(tree_lines(w, False))
    if isinstance(w, Gtk.ToggleButton):
        inside = w.get_child()
        said = "  ".join(filter(None, (text_of(inside) if inside else "").split("\n")))
        return f"[{'x' if w.get_active() else ' '}] {said}" if said and isinstance(w, Gtk.CheckButton) else ""
    if isinstance(w, Gtk.Button) or not isinstance(w, Gtk.Container):
        return ""
    if isinstance(w, Gtk.Expander):
        head = w.get_label_widget()
        return "\n".join(filter(None, (text_of(head) if head else "", text_of(w.get_child()) if w.get_child() else "")))
    return "\n".join(filter(None, ("  ".join(filter(None, map(text_of, line))) for line in _in_order(w))))


def page_of(w):
    """The page, the question or the display that a widget is in."""
    from .cards import Card                     # these files need ui.py, and that needs this one
    from .ui import Page
    while (up := w.get_parent()) and not isinstance(w, (Page, Card)) and not isinstance(up, (Gtk.Stack, Gtk.Window)):
        w = up
    return w


# ------------------------------------------------ copying

def put(text, near):
    """Copy this text. The line at the bottom of the window says so, because nothing else on the screen changes. near: a widget of the window."""
    if not text:
        return
    Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(text, -1)
    say = getattr(near.get_toplevel(), "say", None)
    if say:
        lines = text.count("\n") + 1
        say("Copied" if lines == 1 else f"Copied {lines} lines")


def wanted(at):
    """What Ctrl+C means now. at: the widget with the keyboard. "" when it isn't ours, such as in a field, which copies by itself, or in a VM's screen."""
    if isinstance(at, Gtk.TreeView):
        return "\n".join(tree_lines(at, True))
    if at is not None and not isinstance(at, (Gtk.Label, Gtk.Button, Gtk.ListBox, Gtk.ListBoxRow)):
        return ""
    last = marked()
    if last and last.get_mapped() and (at is None or last.get_toplevel() is at.get_toplevel()) and words_of(last):
        return words_of(last)                   # also when a button got the keyboard meanwhile, since the text still looks marked
    line = at if isinstance(at, (Gtk.ListBox, Gtk.ListBoxRow)) or at is None else at.get_ancestor(Gtk.ListBoxRow)
    around = line.get_parent() if isinstance(line, Gtk.ListBoxRow) else line
    return "\n".join(filter(None, map(text_of, around.get_selected_rows()))) if around else ""


def _key(window, ev):
    """Ctrl+C or Ctrl+Insert, before the widget with the keyboard gets it."""
    if ev.state & Gtk.accelerator_get_default_mod_mask() != Gdk.ModifierType.CONTROL_MASK or Gdk.keyval_to_lower(ev.keyval) not in (Gdk.KEY_c, Gdk.KEY_Insert, Gdk.KEY_KP_Insert):
        return False
    text = wanted(window.get_focus())
    put(text, window)
    return bool(text)


def open_for(w, ev, line=None):
    """The menu of the right mouse button. Its entries are the same everywhere. w: the label or list that was clicked, or anything else on the page. line: a function that gives the text of what
    was clicked, for a list."""
    from .ui import make_menu, open_menu        # that file needs this one
    page, some = page_of(w), words_of(w)
    link = w.get_current_uri() if isinstance(w, Gtk.Label) else None
    this = line or (lambda: some or text_of(w))
    items = [("Copy", lambda: put(this(), w), bool(this())), ("Copy this whole page", lambda: put(text_of(page), w))]
    if link and ":" in link:                    # others are not addresses, but do something on the page
        items.insert(1, ("Copy the link's address", lambda: put(link, w)))
    open_menu(make_menu(items, w), ev)


def _tree_pressed(view, ev):
    """The right mouse button on a list with columns. A line that isn't marked gets marked first, as in every other list."""
    if ev.button != 3 or ev.type != Gdk.EventType.BUTTON_PRESS or ev.window != view.get_bin_window():
        return False
    at, chosen = view.get_path_at_pos(int(ev.x), int(ev.y)), view.get_selection()
    if at and not chosen.path_is_selected(at[0]) and chosen.get_mode() != Gtk.SelectionMode.NONE:
        chosen.unselect_all()
        chosen.select_path(at[0])
    open_for(view, ev, lambda: "\n".join(tree_lines(view, True)))
    return True


def _under(w, x, y):
    """The innermost widget at this place of the window, or None. GTK itself only knows those that have a window of their own, and most texts and boxes have none."""
    at = w.get_mapped() and w.translate_coordinates(w.get_toplevel(), 0, 0)
    if not at or not (at[0] <= x < at[0] + w.get_allocated_width() and at[1] <= y < at[1] + w.get_allocated_height()):
        return None
    inner = [_under(k, x, y) for k in w.get_children()] if isinstance(w, Gtk.Container) and not isinstance(w, NOT_OURS) else []
    return next(filter(None, inner), w)


def _window_pressed(window, ev):
    """The right mouse button on something that has no use for it: a line of a list, or the empty part of a page. Displays, fields and lists with a menu of their own have answered already, so
    their clicks don't get here."""
    if ev.button != 3 or ev.type != Gdk.EventType.BUTTON_PRESS:
        return False
    _ok, left, top = window.get_window().get_origin()
    at = _under(window, ev.x_root - left, ev.y_root - top)
    if at is None or not _on_a_page(at):
        return False
    row = at if isinstance(at, Gtk.ListBoxRow) else at.get_ancestor(Gtk.ListBoxRow)
    open_for(row or at, ev)                     # the whole line of a list, because its parts belong together
    return True


def _on_a_page(w):
    """Whether this belongs to a page or a question, and not to a button, a field, the edge of the window or a VM's screen."""
    from .advice import WarningsPage            # these files need ui.py, and that needs this one
    from .cards import Card
    from .ui import Page
    while w and not isinstance(w, (Page, Card, WarningsPage)):
        if isinstance(w, (*NOT_OURS, Gtk.Entry, Gtk.TextView)):
            return False
        w = w.get_parent()
    return w is not None
