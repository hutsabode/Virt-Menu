"""The page that shows where every setting is stored, with the backup of all of them, and the page of a restore. settings_backup.py does the work."""
import os
import time

from gi.repository import GLib, Gtk, Pango

from . import core, settings_backup
from .cards import ask_card, choose_path, yes_or_cancel
from .ui import Facts, Form, Page, Scroll, Table, button, label, row

STATES = {"missing": "Only in the backup", "differs": "Differs", "same": "The same on both"}


class SettingsPages:
    """These two pages of the main window."""

    restoring = None                            # the backup that is open for a restore: {"backup", "items", "keys"}, see page_restore()

    def page_stored(self):
        """Where everything is, and the two buttons that save it and bring it back."""
        p = Page("Back up settings", "One backup holds all settings of virtual-virtman, passthrough, the definitions of your VMs, their networks and storage, SSH keys and saved passwords. "
                 "One restore brings them back, also after an uninstall or on a computer that was installed anew.")
        p.add_row(row(button("Back up all settings…", self.back_up_settings, "suggested-action"), button("Restore settings…", self.open_settings_backup)))
        p.add_row(label("The disks of the VMs are never in it, and DOSBox machines only if you choose it. An uninstall touches neither. VMs have backups of their own.", "dim-label"))
        p.heading("Where they are stored")
        p.add_row(label("A click on a line opens its folder.", "dim-label"))
        p.add_row(Facts([(what, f"{where}\n{settings_backup.IN_IT[inside]}. After an uninstall: {after}.", lambda w=where: self.open_stored(w), False)
                         for what, where, inside, after in settings_backup.places()]))
        return p

    def open_stored(self, where):
        """Show the folder of a line in Files. Some lines name several files or a place that is no folder."""
        path = os.path.expanduser(where.split(",")[0].split(" and ")[0])
        while path.startswith("/") and not os.path.isdir(path):
            path = os.path.dirname(path)
        if not path.startswith("/"):
            self.message("This is no folder.", f"It is in {where}.", Gtk.MessageType.INFO)
            return
        if not os.access(path, os.R_OK | os.X_OK):
            self.message("Only the administrator can look into this folder.", f"{path}\nIts content is in the backup all the same, if the list says so.", Gtk.MessageType.INFO)
            return
        Gtk.show_uri_on_window(self, "file://" + path, 0)

    # -- the backup -----------------------------------------------------------

    def ask_settings_password(self, title, text, yes, twice, dosbox=0):
        """(a password for a backup or "" for none, whether DOSBox machines go in), or None after Cancel. twice: it is a new one, so it has to be typed twice.
        dosbox: how much the DOSBox machines have. With 0 there are none to ask about."""
        while True:
            dlg = ask_card(title, self)
            dlg.set_default_size(560, -1)
            dlg.get_content_area().add(label(text))
            f = Form()
            f.entry("password", "Password", "", secret=True)
            if twice:
                f.entry("again", "Password again", "", secret=True)
            if dosbox:
                f.check("dosbox", f"DOSBox machines with their discs, too ({core.human(dosbox)})")
            dlg.get_content_area().add(f)
            yes_or_cancel(dlg, yes)
            dlg.show_all()
            said, got, also = dlg.run(), (f["password"], f["again"] if twice else f["password"]), bool(dosbox and f["dosbox"])
            dlg.destroy()
            if said != Gtk.ResponseType.OK:
                return None
            if got[0] == got[1]:
                return got[0], also
            self.say("The two passwords are not the same")

    def back_up_settings(self):
        answer = self.ask_settings_password(
            "Back up all settings", "The backup holds SSH keys, the login for this computer's screen and your saved passwords. Whoever gets the file and can open it can use them. "
            "With a password here, the file is encrypted, and nobody can open it without that password, you included. Without one, anybody who has the file can read all of it.", "Choose where…", True, settings_backup.dosbox_size())
        if answer is None:
            return
        password, dosbox = answer
        path = choose_path("Save the backup", self, "Save", Gtk.FileChooserAction.SAVE, name=settings_backup.usual_name(), folder=os.path.expanduser("~"))
        if not path:
            return
        if os.path.lexists(path) and not self.ask("Replace this file?", f"{path}\n\nThere is one with this name already. It is replaced once the new backup is complete.", "Replace", danger=True):
            return

        def done(got):
            size, notes = got
            self.message("The backup of all settings is ready.", "\n\n".join([f"{path}  ({core.human(size)})", *notes, "Keep it on another drive, too. A copy on this one is lost together with it."]),
                         Gtk.MessageType.WARNING if notes else Gtk.MessageType.INFO)
        step = [""]

        def tell(text):
            """From the other thread: the step in the line at the bottom. Copying tells of every piece, so only a changed text goes on."""
            if text != step[0]:
                step[0] = text
                GLib.idle_add(self.say, text)
        self.bg(lambda: settings_backup.make(path, password, dosbox=dosbox, tell=tell), done, "Backing up all settings", failed=lambda e: self.message("There is no backup.", str(e)))

    # -- the restore ----------------------------------------------------------

    def open_settings_backup(self):
        """Choose a backup, open it and compare it with this computer."""
        path = choose_path("A backup of all settings", self, "Open", Gtk.FileChooserAction.OPEN, folder=os.path.expanduser("~"))
        if not path:
            return
        try:
            answer = self.ask_settings_password("Open the backup", "This backup has a password.", "Open", False) if settings_backup.is_locked(path) else ("", False)
        except OSError as e:
            self.message("This file can't be read.", str(e))
            return
        if answer is None:
            return

        def work():
            backup, conns = settings_backup.Backup(path, answer[0]), settings_backup.connections()
            try:
                return backup, settings_backup.look(backup, conns)
            finally:
                for c in conns.values():
                    c.close()

        def opened(got):
            backup, items = got
            self.restoring = dict(backup=backup, items=items, keys={i.key for i in items if i.take})
            self.go("restore")
        self.bg(work, opened, "Comparing the backup with this computer", failed=lambda e: self.message("This backup can't be opened.", str(e)))

    def page_restore(self):
        """The backup beside this computer, line by line. The person ticks what is to be as in the backup."""
        now = self.restoring
        if not now:
            return self.page_stored()
        backup, items = now["backup"], now["items"]
        by, about = {i.key: i for i in items}, backup.about
        p = Page("Restore settings", f"Backup of {about['host']}, {time.strftime('%Y-%m-%d %H:%M', time.localtime(about['at']))}. What is ticked becomes as it is in the backup. "
                 "What is not ticked stays as it is here. Nothing that is only on this computer is removed.")

        def tick(key, on):
            (now["keys"].add if on else now["keys"].discard)(key)
            fill()

        def rows():
            return [(("" if i.state == "same" else "1" if i.key in now["keys"] else "0", STATES[i.state], i.what + (f". {i.note}" if i.note else "")), i.key) for i in items]

        def fill():
            table.fill(rows())

        def all_of(on):
            now["keys"] = {i.key for i in items if i.take} if on else set()
            fill()

        def need(fn):
            return lambda: fn(table.selected) if table.selected else self.message("Select a line in the list first.", kind=Gtk.MessageType.INFO)
        table = Table(["Restore", "Compared", "What"], rows(), height=380, ticks={0: tick}, on_open=lambda k: self.show_both(by[k]))
        # The last column wraps, and the buttons are below and not beside, because a note such as "Its disk is not here" has to be read before restoring.
        text_cell = table.view.get_column(2).get_cells()[0]
        text_cell.set_property("wrap-mode", Pango.WrapMode.WORD_CHAR)
        text_cell.set_property("wrap-width", 340)
        p.add_row(table)
        p.add_row(row(button("Show both…", need(lambda k: self.show_both(by[k]))), button("Tick all", lambda: all_of(True)), button("Tick none", lambda: all_of(False))))
        for text in settings_backup.not_coming(backup):
            p.add_row(label(text, "caution"))
        if any(i.key == "ssh" and i.state != "same" for i in items):
            p.add_row(label("If the computer that this backup comes from is still in use, both have the same SSH key after this. That works, but New SSH key on one of them then locks the other one out.", "dim-label"))
        p.add_row(row(button("Restore what is ticked", self.restore_settings, "suggested-action"), button("Another backup…", self.open_settings_backup)))
        return p

    def show_both(self, item):
        """The two versions of one line, with the differences marked by - and +."""
        dlg = ask_card(item.what, self)
        dlg.set_default_size(900, 620)
        view = Gtk.TextView(editable=False, monospace=True, margin=10)
        buf = view.get_buffer()
        # The colours of the other comparison, see compare.Side. Dark text on a light line, so that it can be read in a dark theme as well
        for name, color in (("-", "#fbdfe0"), ("+", "#d9f2dd")):
            buf.create_tag(name, paragraph_background=color, foreground="#1d1d1d")
        for line in settings_backup.difference(item).splitlines(True):
            tag = line[:1] if item.state == "differs" and line[:1] in "-+" else None
            if tag:
                buf.insert_with_tags_by_name(buf.get_end_iter(), line, tag)
            else:
                buf.insert(buf.get_end_iter(), line)
        sw = Scroll(vexpand=True)
        sw.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        sw.add(view)
        if item.state == "differs":
            dlg.get_content_area().pack_start(label("Lines with - are how it is on this computer. Lines with + are how it is in the backup."), False, False, 0)
        dlg.get_content_area().pack_start(sw, True, True, 0)
        dlg.add_button("Close", Gtk.ResponseType.CLOSE)
        dlg.connect("response", lambda d, _r: d.destroy())
        dlg.show_all()

    def restore_settings(self):
        """Root's part first, because nothing has changed yet when the password is not entered. Then everything that belongs to the person."""
        now = self.restoring
        backup, keys = now["backup"], [i.key for i in now["items"] if i.key in now["keys"]]
        if not keys:
            self.message("Nothing is ticked.", kind=Gtk.MessageType.INFO)
            return
        replaced = [i.what for i in now["items"] if i.key in now["keys"] and i.state == "differs"]
        if replaced and not self.ask("Replace what is here?", "These differ, and become as they are in the backup:\n\n" + "\n".join(replaced) +
                                     "\n\nWhat they are now is kept aside, except passwords.", "Restore", danger=True):
            return
        text = settings_backup.root_ask(backup, keys)

        def rest(said):
            def work():
                conns = settings_backup.connections()
                try:
                    return settings_backup.bring(backup, keys, conns)
                finally:
                    for c in conns.values():
                        c.close()
            self.bg(work, lambda got: self.restored(got[0], [x[5:] for x in said.splitlines() if x.startswith("NOTE ")] + got[1], "REBOOT" in said.splitlines()), "Bringing the settings back")
        if text:
            self.root_steps("Bringing the settings back", [(["settings-in"], text.encode())], rest)
        else:
            rest("")

    def restored(self, done, notes, reboot):
        """Say what came of it. The window has read its settings long ago, so it has to start again to use those that came back."""
        self.restoring = None
        if reboot:
            notes = [*notes, "Restart this computer, so that passthrough works again."]
        text = "\n\n".join(notes) or "Everything that you ticked is back."
        if "settings" in done:
            if self.ask("The settings are back", text + "\n\nvirtual-virtman has to start again to use them. Your VMs keep running.", "Start again"):
                self.start_newer()
                return
        else:
            self.message("The settings are back", text, Gtk.MessageType.INFO)
        self.poll()
        self.go("stored")
