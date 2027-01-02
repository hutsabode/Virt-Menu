"""Questions, warnings and small forms inside the left window, instead of in windows of their own.

A Card works like a Gtk.Dialog, with the same names, so that the code that asks something reads as usual. The difference is where it shows: it
takes the place of the page or the display until it is answered, and then that comes back as it was."""
import os

from gi.repository import GLib, GObject, Gtk

from .ui import EDGE, BETWEEN, Scroll, full_names, label

CANCELS = (Gtk.ResponseType.CANCEL, Gtk.ResponseType.CLOSE)


class Fitting(Scroll):
    """Scrolls only when there is no room. An ordinary one asks for the height that its content has when no line is wrapped, so in a narrower window
    the last lines of a longer text were cut off. This one asks for the height at the width that it really gets."""

    def do_get_request_mode(self):
        return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH

    def do_get_preferred_height_for_width(self, width):
        least, usual = Gtk.ScrolledWindow.do_get_preferred_height(self)
        child = self.get_child()
        return least, max(least, usual, child.get_preferred_height_for_width(max(width, child.get_preferred_width()[0]))[1] if child else 0)


class Card(Gtk.Box):
    """One question. Whoever calls run() waits for the answer, and nothing else in the window reacts meanwhile, or the answer could come too late for
    what it is about. A card without run() is only a message: a click anywhere else puts it away, and that click then does what it always does."""
    __gsignals__ = {"response": (GObject.SignalFlags.RUN_LAST, None, (int,))}

    def __init__(self, title, app):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=BETWEEN, margin=EDGE)
        self.app, self.loop, self.answer, self.default, self.buttons, self.before = app, None, Gtk.ResponseType.DELETE_EVENT, None, [], None
        self.title = label(title, "page-title")
        self.pack_start(self.title, False, False, 0)
        self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.scroll = Fitting(hscrollbar_policy=Gtk.PolicyType.AUTOMATIC, propagate_natural_height=True)
        self.scroll.add(self.content)
        self.pack_start(self.scroll, False, True, 0)
        self.acts = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        self.hint = label("", "dim-label")
        self.pack_start(self.acts, False, False, 0)
        self.pack_start(self.hint, False, False, 0)
        self.connect("destroy", self._gone)
        self.connect("button-press-event", self._pressed)

    # -- the names of Gtk.Dialog -------------------------------------------

    def get_content_area(self):
        return self.content

    def get_action_area(self):
        return self.acts

    def add_button(self, text, answer):
        b = Gtk.Button(label=text, can_default=True)
        b.connect("clicked", lambda _b: self.response(answer))
        self.acts.pack_start(b, False, False, 0)
        self.buttons.append((b, answer))
        return b

    def add_buttons(self, *pairs):
        for text, answer in zip(pairs[::2], pairs[1::2], strict=True):
            self.add_button(text, answer)

    def set_default_response(self, answer):
        """Which button Enter presses."""
        self.default = next((b for b, a in self.buttons if a == answer), None)
        if answer == Gtk.ResponseType.OK and self.default:
            self.default.get_style_context().add_class("suggested-action")

    def set_default_size(self, *_size):
        """The left window always keeps its size, so there is nothing to choose."""

    def response(self, answer):
        self.answer = answer
        if self.loop:
            self.loop.quit()
        self.emit("response", answer)

    def show_all(self):
        Gtk.Box.show_all(self)
        self.app.open_card(self)

    def run(self):
        """Wait for the answer and return it."""
        self.loop = GLib.MainLoop()
        self.show_all()
        self.loop.run()
        self.loop = None
        return self.answer

    # -- the way out ---------------------------------------------------------

    def can_leave(self):
        """Whether it can be put away. Not while its work is under way: then its button Close is there, but grey."""
        ends = [b for b, a in self.buttons if a in CANCELS]
        return any(b.get_sensitive() for b in ends) or not ends

    def leave(self):
        """Esc, Back or Close: the same as its own button Cancel."""
        if self.can_leave():
            self.response(next((a for b, a in self.buttons if a in CANCELS), Gtk.ResponseType.CANCEL))
        else:
            self.hint.set_text("This is still at work. It can be closed as soon as it is done.")

    def _pressed(self, _w, ev):
        """While a card is open it gets every click in the program's window."""
        at = Gtk.get_event_widget(ev)
        if at is None or at is self or at.is_ancestor(self):
            return False
        if self.app.debug_pressed_through(at):  # the question itself can be what the report is about, so it stays open
            return True
        if any(at is b or at.is_ancestor(b) for b in (self.app.back, self.app.leave)):
            self.leave()
        elif self.loop or not self.can_leave():
            self.hint.set_text("Please answer this first. Esc or Cancel leaves everything as it is." if self.can_leave() else "This is still at work. It can be closed as soon as it is done.")
        else:
            self.response(Gtk.ResponseType.CLOSE)
            Gtk.main_do_event(ev)               # nothing is in its way now, so the click arrives where it was meant for
        return True

    def _gone(self, _w):
        """Also when the whole program closes: whoever waits must not wait for ever."""
        if self.loop:
            self.loop.quit()
        self.app.close_card(self)


class FileCard(Card):
    """Choose a file or a folder, with GTK's own list of files."""

    def __init__(self, title, app, action=Gtk.FileChooserAction.OPEN, select_multiple=False):
        super().__init__(title, app)
        self.files = Gtk.FileChooserWidget(action=action, select_multiple=select_multiple, vexpand=True)
        self.content.pack_start(self.files, True, True, 0)
        self.files.connect("file-activated", lambda _w: self.response(Gtk.ResponseType.OK))
        for name in ("get_filenames", "set_current_folder", "set_current_name", "add_filter"):
            setattr(self, name, getattr(self.files, name))

    def response(self, answer):
        """Choose on a folder opens it, when a file is wanted."""
        path = self.files.get_filename()
        if answer == Gtk.ResponseType.OK and self.files.get_action() == Gtk.FileChooserAction.OPEN and path and os.path.isdir(path):
            self.files.set_current_folder(path)
            return
        if answer == Gtk.ResponseType.OK and self.files.get_action() == Gtk.FileChooserAction.SAVE and not (self.files.get_current_name() or "").strip():
            self.hint.set_text("Type a name for the file first.")          # GTK gives no path then, and the caller would take that for Cancel and say nothing
            return
        Card.response(self, answer)

    def get_filename(self):
        """The chosen path. When a file is to be saved and a folder is marked in the list, GTK gives that folder instead of a file: its own dialog handles this, but the
        list alone does not. The person means a file in that folder, so its name is added. Without this, the work was done and then could not be stored under
        the name of a folder."""
        path, name = self.files.get_filename(), self.files.get_current_name() if self.files.get_action() == Gtk.FileChooserAction.SAVE else ""
        return os.path.join(path, name.strip()) if name and path and os.path.isdir(path) else path


def _app_of(widget):
    """The program's window that a widget is in, or None for a widget in another window, such as an XML editor that the person took out of the page."""
    top = widget.get_toplevel()
    return top if hasattr(top, "open_card") else None


def ask_card(title, parent, **kw):
    """A card in the left window. From another window it is a dialog of that one."""
    app = _app_of(parent)
    return Card(title, app) if app else Gtk.Dialog(title=title, transient_for=parent.get_toplevel(), modal=True, **kw)


def file_card(title, parent, action=Gtk.FileChooserAction.OPEN, **kw):
    """The same for files."""
    app = _app_of(parent)
    return FileCard(title, app, action, **kw) if app else Gtk.FileChooserDialog(title=title, transient_for=parent.get_toplevel(), action=action, **kw)


def yes_or_cancel(dlg, yes, look="suggested-action", enter=Gtk.ResponseType.OK, other=""):
    """Give a question its buttons, in the same order everywhere: Cancel, then other, when there is a third answer, then yes. Returns the button yes.

    look: how the button yes is coloured, "destructive-action" when it takes something away. enter: the answer that the Enter key gives, or None
    when the question should not have one that is chosen already."""
    dlg.add_button("Cancel", Gtk.ResponseType.CANCEL)
    if other:
        dlg.add_button(other, Gtk.ResponseType.NO)
    b = dlg.add_button(yes, Gtk.ResponseType.OK)
    b.get_style_context().add_class(look)
    if enter is not None:
        dlg.set_default_response(enter)
    return b


def _all_in(widget, kind):
    """Every widget of a kind below another one, also those that GTK keeps for itself."""
    found = [widget] if isinstance(widget, kind) else []
    if isinstance(widget, Gtk.Container):
        widget.forall(lambda w: found.extend(_all_in(w, kind)))
    return found


def _folder_icon(_col, cell, model, it, _data=None):
    """Give a .zip the icon of a folder, since it opens like one. GTK has set the icon of the file already, and that stays for all others. The name is in GTK's first column."""
    name = model.get_value(it, 0)
    if isinstance(name, str) and name.lower().endswith(".zip"):
        cell.set_property("icon-name", "folder")


def equal_sides(files, beside):
    """Give the list of files and the widget beside it the same width, whatever the window's size and the length of the names. GTK's own list of files keeps the most of the width
    and has no option for that, so this goes to the box around both. If another GTK is built differently, all stays as GTK does it."""
    lists = [v for v in _all_in(files, Gtk.TreeView) if not v.is_ancestor(beside)]
    around = beside.get_parent()                # GTK's own box for a preview
    both = around and around.get_parent()
    if not lists or not isinstance(both, Gtk.Box) or not lists[0].is_ancestor(both):
        return
    both.set_homogeneous(True)
    both.set_child_packing(around, True, True, 0, Gtk.PackType.START)
    for view in lists:
        view.set_has_tooltip(False)             # GTK has one of its own, which only tells something about files that were searched for. Both work after the next line
        full_names(view)
        holder = view.get_ancestor(Gtk.ScrolledWindow)
        if holder:                              # or the list could not get narrower than all its columns
            holder.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        for col in view.get_columns()[1:-1]:    # half the width has room for the name and the date
            col.set_visible(False)
            # GTK shows them again with each folder that it reads
            col.connect("notify::visible", lambda c, _p: c.get_visible() and c.set_visible(False))
        for cell in view.get_columns()[0].get_cells():
            if isinstance(cell, Gtk.CellRendererPixbuf):        # the only place where GTK lets a program change the icons of its list
                view.get_columns()[0].set_cell_data_func(cell, _folder_icon)
    for stack in _all_in(files, Gtk.Stack):     # these also keep the width of what they don't show, such as the field for a search
        stack.set_hhomogeneous(False)


def choose_path(title, parent, yes="Choose", action=Gtk.FileChooserAction.SELECT_FOLDER, folder=None, name="", several=False, beside=None, hidden=False):
    """Let the person choose a file or a folder. Returns None after Cancel, else its path, or "" when nothing was marked. several: a list of paths, which
    is empty in both cases.

    yes: what the button says. folder: where to begin, when that is there. name: the suggested name of a file that is to be saved.
    beside: a widget for the space beside the files. Its offer(path) says whether it has something to show for the file that has the cursor.
    hidden: show hidden files as well."""
    dlg = file_card(title, parent, action, **({"select_multiple": True} if several else {}))
    dlg.add_buttons("Cancel", Gtk.ResponseType.CANCEL, yes, Gtk.ResponseType.OK)
    if folder and os.path.isdir(folder):
        dlg.set_current_folder(folder)
    if name:
        dlg.set_current_name(name)
    files = getattr(dlg, "files", dlg)          # the card has the list of files inside, and a dialog is that list itself
    before = files.get_show_hidden()
    if hidden:
        files.set_show_hidden(True)
    if beside:
        files.set_preview_widget(beside)
        files.set_use_preview_label(False)
        files.connect("update-preview", lambda w: w.set_preview_widget_active(bool(beside.offer(w.get_preview_filename()))))
        files.set_preview_widget_active(bool(beside.offer("")))
        equal_sides(files, beside)
    ok = dlg.run() == Gtk.ResponseType.OK
    found = (dlg.get_filenames() if ok else []) if several else (dlg.get_filename() or "") if ok else None
    if hidden:
        files.set_show_hidden(before)           # GTK remembers it at the end for the windows of all programs, and that is not ours to change
    dlg.destroy()
    return found


class CardPlace:
    """A part of the program's window: where the cards show."""
    cards = ()                                  # those that are open, the one that shows last

    def make_layers(self, main):
        """The contents of the left window's frame: the pages and displays, and in their place a card."""
        self.layers = Gtk.Stack(hexpand=True, vexpand=True)
        self.card_slot = Gtk.Box()
        self.layers.add_named(main, "main")
        self.layers.add_named(self.card_slot, "card")
        main.show()
        self.card_slot.show()
        return self.layers

    def open_card(self, card):
        if card in self.cards:
            return
        pane = getattr(self.visible_view(), "pane", None)
        if getattr(pane, "locked", False):      # or the mouse would stay with a VM that is not to be seen
            pane.lock(False)
        card.before = self.get_focus()
        card.set_margin_top(100 if self.full else 28)           # in full screen, the bar at the top would cover its first line
        self.cards = (*self.cards, card)
        self.card_slot.pack_start(card, True, True, 0)
        # Text and lists that want all the height get it. A short question has its buttons right below it.
        self.card_slot.child_set_property(card, "expand", True)
        card.child_set_property(card.scroll, "expand", any(c.get_vexpand() or card.content.child_get_property(c, "expand") for c in card.content.get_children()))
        self._top_card()
        first = card.default or next((b for b, _a in reversed(card.buttons)), None)
        if card.default:
            self.set_default(card.default)
        if not self._first_field(card.content) and first:
            first.grab_focus()

    def _first_field(self, box):
        """Put the cursor in the first entry of a card, as a dialog does."""
        for w in box.get_children():
            if isinstance(w, Gtk.Entry) and w.get_mapped() and w.get_sensitive():
                w.grab_focus()
                return True
            if isinstance(w, Gtk.Container) and not isinstance(w, (Gtk.FileChooserWidget, Gtk.TreeView)) and self._first_field(w):
                return True
        return False

    def close_card(self, card):
        """A card was destroyed. What was there before comes back, with the keyboard where it was."""
        if card not in self.cards:
            return
        card.grab_remove()
        self.cards = tuple(c for c in self.cards if c is not card)
        if self.in_destruction():
            return
        self._top_card()
        self.set_default(self.cards[-1].default if self.cards else None)
        if card.before and card.before.get_toplevel() is self:
            card.before.grab_focus()

    def _top_card(self):
        """Only the newest card shows, and it gets all clicks."""
        for c in self.cards:
            c.set_visible(c is self.cards[-1])
            if c is not self.cards[-1]:
                c.grab_remove()
        self.layers.set_visible_child_name("card" if self.cards else "main")
        if self.cards:
            self.cards[-1].grab_add()
        self.queue_draw()
