"""The pages for notebook.py: the notes on one computer, the same for every kind of computer, and the page with everything that was done for all clients."""
import os

from gi.repository import Gdk, GLib, Gtk, Pango

from . import debug, notebook
from .cards import Card, choose_path, yes_or_cancel
from .here import computer
from .ui import Form, Page, Scroll, Sunken, Table, beside, button, label, row

PRIVATE = "Only you see this. It is in a file on this computer and not in the VM or on a server. The file is not encrypted, so better keep passwords elsewhere."
WAIT = 800                                      # milliseconds after the last letter until it is saved


class NotebookPages:
    """A part of the main window."""
    work_shown = ("", "month", "")              # what the page work was set to: the client's line in the list, the period and the words, for the next time

    half_written = {}                           # key of a computer -> what stood in the field "What did you do?" when the page was left
    notes_open = None                           # what saves the fields of the open page Notes, see keep_notes()

    def keep_notes(self):
        """Save what was typed on the page Notes, because another page opens or the window closes. Whoever leaves right after the last letter loses nothing."""
        save, self.notes_open = self.notes_open, None
        if save:
            save()

    # -- the notes on one computer ------------------------------------------

    def page_notes(self, uri, uuid):
        return self.notes_page(f"notes|{uri}|{uuid}", self.vm(uri, uuid)["name"])

    def page_meshnotes(self, sid, node):
        return self.notes_page(f"meshnotes|{sid}|{node}", self.names_now().get(f"mesh:{node}") or "this computer")

    def page_herenotes(self):
        return self.notes_page("herenotes", computer())

    def names_now(self):
        """{key: name} of every computer that is known now."""
        return {notebook.HERE: computer(), **{f"mesh:{c.id}": c.name for s in self.mesh_servers.values() for c in s.computers},
                **{f"vm:{v['uuid']}": v["name"] for d in self.data.values() if isinstance(d, dict) for v in d["vms"]}}

    def notes_node(self, key):
        """The page with the notes on a computer that something was done on, or None when it is not there any more."""
        kind, _colon, at = key.partition(":")
        if key == notebook.HERE:
            return "herenotes"
        if kind == "vm":
            return next((f"notes|{uri}|{at}" for uri in self.hosts if self.vm(uri, at)), None)
        return next((f"meshnotes|{sid}|{at}" for sid, s in self.mesh_servers.items() if s.computer(at)), None)

    def note_it(self, change, *args, **kw):
        """Save something in the notes. Returns whether that worked, and says why when it did not."""
        try:
            change(*args, **kw)
            return True
        except (OSError, notebook.Unreadable) as e:
            self.message("Your notes could not be saved.", str(e))
            return False

    def notes_page(self, node, name):
        """Whose a computer is, what is good to know about it, and what was done there."""
        key, p = notebook.key_of(node), Page(f"Notes on {name}", PRIVATE)
        a = notebook.about(key)
        f = p.add_row(Form())
        client = f.combo("client", "Client or owner", notebook.clients(), a["client"], free=True)
        text = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, accepts_tab=False, left_margin=8, right_margin=8, top_margin=6, bottom_margin=6)
        text.get_buffer().set_text(a["text"])
        text.get_accessible().set_name("Good to know")
        scroll = Scroll(min_content_height=110, hexpand=True)
        scroll.add(text)
        f._add("text", "Good to know", Sunken(scroll), "What runs there, who to call, what to be careful with. It is saved while you type.")
        f.rows["text"][0].set_yalign(0)
        waiting, kept = [], [(a["client"], a["text"])]

        def save():
            """Save what is in the two fields, if it is something else than before."""
            if waiting:
                GLib.source_remove(waiting.pop())
            b = text.get_buffer()
            now = (f["client"].strip(), b.get_text(*b.get_bounds(), True).rstrip())
            if now != kept[0]:
                kept[0] = now                   # also when it fails, or the message about that would come again with every letter
                if self.note_it(notebook.keep, key, name, *now):
                    self.say("Notes saved")
            return False

        def soon(*_):
            if waiting:
                GLib.source_remove(waiting.pop())
            waiting.append(GLib.timeout_add(WAIT, lambda: waiting.clear() or save()))
        client.connect("changed", soon)
        text.get_buffer().connect("changed", soon)
        p.heading("What was done here")
        what = self.done_fields(p, key, name, save)
        what.set_text(self.half_written.get(key, ""))

        def left():
            """The page is left. A line that was not written down yet stands there again when the person comes back."""
            save()
            self.half_written = {**self.half_written, key: what.get_text()}
        self.notes_open = left
        p.add_row(row(button("What was done for all clients", lambda: (save(), self.go("work")))))
        return p

    def done_fields(self, p, key, name, save):
        """The fields to write down what was done, and the list of it. save: what saves the fields above, so that a new line knows the client. Returns the field for what was done."""
        what = Gtk.Entry(placeholder_text="What did you do?", hexpand=True, width_chars=20)
        what.get_accessible().set_name("What did you do?")
        day, minutes = Gtk.Entry(width_chars=11, max_width_chars=11), Gtk.SpinButton.new_with_range(0, 6000, 5)
        minutes.set_tooltip_text("How long it took, if you count that. 0 leaves it out")
        day.set_tooltip_text("Year, month and day, such as 2026-12-27. -1 is yesterday")
        editing = []                            # the line that is being changed, while it is

        def fill():
            table.fill([((d["day"], notebook.time_words(d["minutes"]), d["what"]), d) for d in notebook.done(key)])

        def fresh():
            """Empty fields for the next line."""
            editing.clear()
            what.set_text("")
            day.set_text(notebook.day_of(""))
            minutes.set_value(0)
            write.set_label("Write it down")
            cancel.hide()

        def go(*_):
            minutes.update()                    # a number that was typed counts for GTK only when the field is left
            when = notebook.day_of(day.get_text())
            if not what.get_text().strip():
                self.say("Say in a few words what you did, then press the button again.")
                what.grab_focus()
            elif not when:
                self.say("Write the day as year, month and day, such as 2026-12-27.")
                day.grab_focus()
            else:
                save()
                if self.note_it(notebook.write_down, key, name, what.get_text(), when, minutes.get_value_as_int(), editing[0]["id"] if editing else None):
                    self.say("Written down")
                    fresh()
                    fill()
                    what.grab_focus()

        def change():
            d = table.selected
            if not d:
                self.say("Click a line in the list first.")
                return
            editing[:] = [d]
            what.set_text(d["what"])
            day.set_text(d["day"])
            minutes.set_value(d["minutes"])
            write.set_label("Save the change")
            cancel.show()
            what.grab_focus()

        def delete():
            d = table.selected
            if not d:
                self.say("Click a line in the list first.")
            elif self.ask("Delete this line?", f"{d['day']}: {d['what']}\n\nIt can't be brought back.", "Delete", danger=True) and self.note_it(notebook.take_out, d["id"]):
                if editing and editing[0]["id"] == d["id"]:
                    fresh()                     # it can't be changed any more
                fill()
        write, cancel = button("Write it down", go, "suggested-action"), button("Cancel", lambda: fresh())
        cancel.set_no_show_all(True)
        for w in (what, day):
            w.connect("activate", go)
        p.add_row(what)
        p.add_row(row(label("Day"), day, label("Minutes"), minutes, write, cancel))
        table = Table(["Day", "Time", "What"], [], height=150, on_open=lambda _d: change())
        wrap_last(table)
        p.add_row(beside(table, button("Change", change), button("Delete", delete, "destructive-action")))
        fresh()
        fill()
        return what

    # -- everything that was done -------------------------------------------

    def page_work(self):
        """What was done on all computers, for one client or for all, in a month or at any time."""
        p = Page("Work done", "Everything that you wrote down on the pages Notes, for example to tell a client what you did this month.")
        names, everyone = self.names_now(), notebook.clients()
        # The ids are numbers, so that no client's name can be the same as one of the two other lines
        choices = [("all", "All clients"), *((str(i), c) for i, c in enumerate(everyone)), ("none", notebook.NOBODY)]
        was, when, words = self.work_shown
        f = p.add_row(Form())
        who = f.combo("client", "Client", choices, next((i for i, t in choices if t == was), "all"))
        time = f.combo("period", "When", notebook.PERIODS, when)
        find = f.entry("words", "Find", words, "Words in what was done or in a computer's name")
        rows = []

        def fill(*_):
            a = f.answers()
            self.work_shown = (dict(choices)[a["client"]], a["period"], a["words"])
            since, until = notebook.period(a["period"])
            client = {"all": None, "none": ""}[a["client"]] if a["client"] in ("all", "none") else everyone[int(a["client"])]
            rows[:] = notebook.done(client=client, since=since, until=until, words=a["words"], names=names)
            # The client stands below the computer, and only while there can be several. A column of its own would take the room of what was done.
            place = lambda d: f"{d['name']}\n{d['client']}" if a["client"] == "all" and d["client"] else d["name"]
            table.fill([((d["day"], place(d), notebook.time_words(d["minutes"]), d["what"]), d) for d in rows])
            minutes = sum(d["minutes"] for d in rows)
            total.set_text((f"{len(rows)} line{'s' if len(rows) != 1 else ''}" + (f", {notebook.time_words(minutes)} hours together" if minutes else "") + ".") if rows
                           else "Nothing here. You write down what you did on the page Notes of a computer: right-click it in the list, or More below its screen.")

        def opened(d):
            node = d and self.notes_node(d["key"])
            if node:
                self.go(node)
            else:
                self.say("That computer is not in virtual-virtman any more, or its server is not connected." if d else "Click a line in the list first.")

        def copy():
            if rows:
                Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(notebook.as_text(rows), -1)
            self.say("Copied. Paste it into a message or a document." if rows else "There is nothing to copy.")

        def rename():
            a = f.answers()["client"]
            if a in ("all", "none"):
                self.say("Choose a client first.")
                return
            old = everyone[int(a)]
            new = self.ask_name(f"Another name for {old}", old)
            if not new or new == old or new in everyone and not self.ask(
                    "Put the two together?", f"There is a client {new} already. The computers and the work of both would be under that name, and they can't be told apart again.", "Put together"):
                return
            if self.note_it(notebook.rename, old, new):
                self.work_shown = (new, *self.work_shown[1:])
                self.go("work")
        table = Table(["Day", "Computer", "Time", "What"], [], height=300, on_open=opened)
        wrap_last(table)
        p.add_row(beside(table, button("Open its notes", lambda: opened(table.selected)), button("Copy as text", copy, tip="Everything in the list, for a message"),
                         button("Save as a table…", lambda: self.save_work(rows), tip="Everything in the list, for a spreadsheet"), button("Rename the client…", rename)))
        total = p.add_row(label(""))
        for w, signal in ((who, "changed"), (time, "changed"), (find, "changed")):
            w.connect(signal, fill)
        fill()
        return p

    def ask_name(self, title, name, why="It changes on all computers of this client, and in what was done.", yes="Rename", empty=False):
        """Ask for a name. None when the person cancels. empty: whether no name is an answer as well."""
        dlg = Card(title, self)
        field = Gtk.Entry(text=name, width_chars=36, activates_default=True)
        dlg.get_content_area().add(label(why))
        dlg.get_content_area().add(field)
        yes_or_cancel(dlg, yes)
        dlg.show_all()
        said, new = dlg.run(), field.get_text().strip()
        dlg.destroy()
        return new if said == Gtk.ResponseType.OK and (new or empty) else None

    def save_work(self, rows):
        """Save the list for a spreadsheet, where the person chooses."""
        if not rows:
            self.say("There is nothing to save.")
            return
        path = choose_path("Save the work as a table", self, "Save", Gtk.FileChooserAction.SAVE,
                           os.path.expanduser("~"), f"work-{notebook.day_of('')}.csv")      # without that folder it would begin where the program was started from
        if not path or os.path.exists(path) and not self.ask("Write over that file?", f"{path} is there already. What it has now would be gone.", "Write over it", danger=True):
            return
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as f:        # with a mark in front, without which Excel spoils letters such as é
                f.write(notebook.as_table(rows))
            self.say(f"Saved as {os.path.basename(path)}")
        except OSError as e:
            debug.log.info("The table was not saved: %s", e)
            self.message("The table could not be saved.", str(e))


def wrap_last(table):
    """Let the last column of a table take several lines, because what was done can be a whole sentence. It gets the width that the others leave, and no more than
    that, or the ends of the lines would be out of sight. GTK needs the width of the text in pixels, so that follows the column's."""
    col = table.view.get_columns()[-1]
    cell = col.get_cells()[0]
    cell.set_property("wrap-mode", Pango.WrapMode.WORD_CHAR)
    cell.set_property("wrap-width", 160)
    col.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
    col.set_fixed_width(120)
    col.set_expand(True)
    for c in table.view.get_columns():          # the short ones stay at the top of a line that is higher than one
        c.get_cells()[0].set_property("yalign", 0)

    def fit():
        wide = max(col.get_width() - 2 * cell.get_property("xpad") - 4, 80)
        if abs(wide - cell.get_property("wrap-width")) > 2:
            cell.set_property("wrap-width", wide)
            col.queue_resize()
            for r in table.store:               # their heights were worked out for the width before
                table.store.row_changed(r.path, r.iter)
        return False
    table.view.connect("size-allocate", lambda *_: GLib.idle_add(fit) and None)
