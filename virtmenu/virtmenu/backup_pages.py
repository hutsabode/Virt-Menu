"""The pages for backups: one for each VM, one for the whole computer, and one that shows the files in a backup. backup.py does the work, in a program of its own."""
import json
import os
import shutil
import subprocess
import threading
import time

from gi.repository import GLib, Gtk

from . import backup, core, debug, gpu, permission
from .distro import HOST
from .cards import ask_card, choose_path, yes_or_cancel
from .ui import Form, Page, Table, OnOff, beside, button, label, row

NAMES = {"backup": "Backing up", "restore": "Bringing back"}


def kind_words(b):
    """How a backup came about, in one or two words for the list."""
    return "automatic" if b.get("auto") else "by hand"


def state_words(b):
    """What the VM did at that moment. "calm" says that its system had written everything down."""
    return "off" if not b.get("live") else "on, prepared" if b.get("calm") else "on"


class Looker:
    """The connection to the root program that has a backup open, see inside_backup.py. One question at a time, answered on the window's thread."""

    def __init__(self, folder, answer):
        """answer: a function for each answer. It also gets {"error": …} when the program ends by itself."""
        self.answer, self.over = answer, False
        self.child = permission.popen("look-in", folder, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        threading.Thread(target=self._listen, daemon=True).start()

    def _listen(self):
        for line in self.child.stdout:
            try:
                said = json.loads(line)
            except ValueError:
                debug.log.info("Looking into a backup: %s", line.rstrip())
                continue
            GLib.idle_add(self._tell, said)
        wrong, code = self.child.stderr.read().strip(), self.child.wait()
        GLib.idle_add(self._tell, dict(error="The password was not entered." if code in (126, 127) else wrong[-600:] or "The program that reads the backup ended.", ended=True))

    def _tell(self, said):
        if not self.over:
            self.answer(said)
        return False

    def ask(self, **what):
        try:
            self.child.stdin.write(json.dumps(what) + "\n")
            self.child.stdin.flush()
        except OSError:
            pass                                # it ended, and _listen() says so

    def close(self):
        """The program ends when nobody asks any more."""
        self.over = True
        try:
            self.child.stdin.close()
        except OSError:
            pass


class BackupPages:
    looking_in = None                           # the backup whose files the page inbackup shows

    # -- one VM ------------------------------------------------------------

    def page_backups(self, uri, uuid):
        """The backups of a VM: make one, use one, and let them be made automatically. The same for every VM."""
        v = self.vm(uri, uuid)
        p = Page(f"Backups of {v['name']}", "A backup is a copy of the whole VM in another place. You can make one while the VM runs. "
                 "A snapshot is quicker, but it is inside the VM's own disk and is lost together with it.")
        if uri != gpu.URI:
            p.add_row(label("This VM is on another computer. virtual-virtman can only back up the VMs of the computer that it runs on, so open virtual-virtman there.", "caution"))
            return p
        s, mine = backup.settings(), backup.of_vm(uuid)
        level, words = backup.state_of(uuid)
        p.add_row(label(words, *(["caution"] if level != "good" else [])))
        self.progress_row(p, uuid, lambda: self.current == f"backups|{uri}|{uuid}" and self.go(self.current))
        p.add_row(row(button("Back up now", lambda: self.back_up(uri, uuid), "suggested-action", tip="Copies the VM's disks and settings. You can go on working in it")))
        self.folder_rows(p, s)
        p.heading("What there is")
        self.backup_list(p, lambda b: b["uuid"] == uuid, 160)
        p.heading("Automatic backups")
        f = p.add_row(Form())
        f.combo("days", "Make one", [(str(d), t) for d, t in backup.PERIODS], str(mine["days"]))
        f.combo("hour", "From", [(str(h), f"{h:02}:00") for h in range(24)], str(mine["hour"]),
                hint="One that was missed is made up for within an hour, when the computer is on, you are signed in and the drive is there. virtual-virtman's window need not be open.")
        f.spin("keep", "Keep the newest", mine["keep"], 1, 999, 1, "Older automatic ones are deleted after a new one has worked. Those that you make yourself always stay.")
        ticks = {}
        for t, d in backup.disks_of(self.hosts[uri].xml(uuid)):
            ticks[t] = f.check(f"disk-{t}", f"Copy the disk {t}: {backup.place_of(d)}", t not in mine["skip"],
                               "This is a whole drive or partition. All of it that isn't empty is copied." if backup.real_drive(d) else "", of_many=True)
        f.check("remind", "Remind me under Messages when this VM has no recent backup", not mine["quiet"])

        def save():
            a = f.answers()
            skip = [t for t in ticks if not a[f"disk-{t}"]]
            backup.keep_vm(uuid, days=int(a["days"]), hour=int(a["hour"]), keep=a["keep"], skip=skip, quiet=not a["remind"])
            debug.log.info("Backups of %s: %s", v["name"], backup.of_vm(uuid))
            if int(a["days"]) and not s["folder"] and not self.ask_backup_folder():
                self.message("Choose a folder, too", "The automatic backups begin as soon as there is a folder for them.", Gtk.MessageType.INFO)
            self.bg(backup.set_timer, lambda _r: (self.say("Saved"), self.show_advice()), failed=lambda e: self.message("Automatic backups could not be turned on or off.", str(e)))
        p.add_row(label("Without a tick, a disk is left out of every backup, also of those that you make yourself.", "dim-label"))
        p.add_row(row(button("Save", save, "suggested-action"), button("All backups on this computer", lambda: self.go("allbackups"))))
        return p

    def folder_rows(self, p, s):
        """Where the backups go, with what is to be said about that place."""
        where = p.add_row(label(""))
        notes = p.add_row(label("", "caution"))
        notes.set_no_show_all(True)
        p.add_row(row(button("Choose the folder…", lambda: self.ask_backup_folder() and self.go(self.current)),
                      *([button("Open the folder", lambda: self.open_folder(s["folder"]))] if s["folder"] else [])))

        def look():
            """Not on the window's thread: a drive that sleeps takes seconds to answer."""
            trouble = backup.folder_trouble(s["folder"], s["mount"])
            free = "" if trouble else core.human(shutil.disk_usage(s["folder"]).free)
            return trouble, free, [] if trouble else backup.folder_notes(s["folder"])

        def got(found):
            trouble, free, more = found
            if not where.get_parent():
                return
            where.set_text(f"They go to {self.short(s['folder'])}, which has {free} free." if free else f"They go to {self.short(s['folder'])}." if s["folder"] else "They need a folder, best on another drive than the VMs.")
            text = "\n".join([trouble] * bool(trouble and s["folder"]) + more)
            notes.set_text(text)
            notes.set_visible(bool(text))
        self.bg(look, got, failed=lambda e: got((str(e), "", [])))

    def ask_backup_folder(self):
        """Choose the folder. True when there is one afterwards."""
        s = backup.settings()
        folder = choose_path("A folder for backups", self, "Use this folder", folder=s["folder"])
        if not folder:
            return False
        trouble = backup.folder_trouble(folder)
        if trouble:
            self.message("That folder can't be used.", trouble)
            return False
        # The earlier folders stay known, so that the backups in them are still listed
        backup.keep_settings(folder=folder, mount=backup.mount_of(folder), folders=sorted({*s["folders"], s["folder"], folder} - {""}))
        debug.log.info("Backups go to %s", folder)
        return True

    @staticmethod
    def open_folder(folder):
        Gtk.show_uri_on_window(None, GLib.filename_to_uri(folder), Gtk.get_current_event_time())

    def backup_list(self, p, wanted, height, names=False):
        """The backups for which wanted(backup) is true, and what can be done with the chosen one."""
        table = Table([*(["VM"] if names else []), "When", "Made", "The VM was", "Size", "Compared"], [], height=height, on_open=lambda b: self.look_into(b))
        found = p.add_row(label("Looking…", "dim-label"))

        def got(backups):
            if not table.get_parent():
                return
            rows = [b for b in backups if wanted(b)]
            table.fill([((*([b["name"]] if names else []), backup.when(b["at"]), kind_words(b), state_words(b), core.human(b["size"]), "yes" if b.get("checked") else "no"), b) for b in rows])
            found.set_text(f"{len(rows)} backup{'s' * (len(rows) != 1)}, {core.human(sum(b['size'] for b in rows))} together." if rows else "None that can be reached now. A drive with older ones may not be connected.")
            if rows:
                table.select(0)

        def need(fn):
            return lambda: fn(table.selected) if table.selected else self.message("Select a backup in the list first.", kind=Gtk.MessageType.INFO)

        def delete(b):
            if self.ask(f"Delete the backup from {backup.when(b['at'])}?", f"It is a copy of {b['name']} and takes {core.human(b['size'])}. The VM itself does not change. The backup can't be brought back afterwards.", "Delete", danger=True):
                self.do("Deleting the backup", lambda: backup.remove(b["dir"]), "reload")
        p.add_row(beside(table, button("Get files out…", need(self.look_into), tip="Look into the backup and copy single files and folders out of it"),
                         button("Bring back…", need(self.ask_bring_back), tip="Make the whole VM from this backup"),
                         button("Show the files", need(lambda b: self.open_folder(b["dir"])), tip="Opens the folder of this backup in Files"),
                         button("Delete", need(delete), "destructive-action")))
        self.bg(backup.found, got, failed=lambda e: found.set_text(str(e)))
        return table

    # -- what runs ----------------------------------------------------------

    def progress_row(self, p, uuid=None, over=lambda: None):
        """How far the job is that runs now. It is there on each of these pages, also when another window or the timer began it. uuid: only the jobs of this VM have the button to stop.
        over: what to do when a job has ended."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, no_show_all=True)
        words, bar = label(""), Gtk.ProgressBar()
        end = button("Stop it", lambda: self.stop_backup(uuid), tip="What it has copied so far is thrown away. The VM does not change")
        for w in (words, bar, row(end)):
            w.show_all()
            box.pack_start(w, False, False, 0)
        p.add_row(box)
        was = []

        def look():
            now = backup.running()
            waits = [w for w in backup.waiting() if uuid in (None, w["uuid"])]
            box.set_visible(bool(now))
            mine = uuid in (None, now.get("uuid")) if now else False
            if now:
                rest = f"  {len(waits)} more wait{'s' * (len(waits) == 1)}." if waits else ""
                words.set_text(f"{NAMES.get(now['job'], '')} {now['name']}: {now['step']}…  {now['percent']:.0f}%{rest}")
                bar.set_fraction(min(1, now["percent"] / 100))
                end.set_visible(mine or bool(waits))
            if was and was[-1] and not mine:    # this one has just ended
                was.clear()
                GLib.idle_add(lambda: over() and False)
                return True                     # the page removes its timers itself when it is left
            was[:] = [mine]
            return True
        look()
        self.every(1, look)

    def stop_backup(self, uuid):
        now = backup.running()
        if not now or self.ask("Stop it?", "What it has copied so far is thrown away. The VM and the finished backups stay as they are.", "Stop"):
            self.bg(lambda: backup.stop(uuid), failed=lambda _e: None)

    def follow_job(self, child, title, done):
        """Wait for a job in the background and say how it ended. The window can close meanwhile. The job goes on without it."""
        def wait():
            out, wrong = child.communicate()
            lines = out.strip().splitlines()
            try:
                return json.loads(lines[-1])
            except (IndexError, ValueError):
                raise core.HostError(wrong.strip()[-600:] or "The backup program ended without an answer.") from None

        def got(said):
            self.poll()
            self.show_advice()
            if said.get("stopped"):
                self.say(f"{title}: stopped")
            elif "error" in said:
                self.message(f"{title} did not work.", said["error"])
            else:
                self.say(f"{title}: done")
                done(said)
        self.bg(wait, got, failed=lambda e: self.message(f"{title} did not work.", str(e)))

    def back_up(self, uri, uuid):
        """The button. Everything that can go wrong at once is asked or said here, before minutes pass."""
        s, name = backup.settings(), self.vm(uri, uuid)["name"]
        if not s["folder"]:
            if not self.ask_backup_folder():
                return
            s = backup.settings()
        if trouble := backup.folder_trouble(s["folder"], s["mount"]):
            self.message("No backup was made.", trouble)
            return
        if any(j and j["uuid"] == uuid for j in (backup.running(), *backup.waiting())):
            self.say(f"{name} is being backed up already.")
            return
        self.say(f"Backing up {name}…")
        self.follow_job(backup.start("run", uri, uuid), f"Backup of {name}", lambda _said: None)
        # The page shows the progress as soon as the program is up
        GLib.timeout_add(900, lambda: self.current in (f"backups|{uri}|{uuid}", "allbackups") and self.go(self.current) and False)

    def may_start(self, uri, uuid, name):
        """Before a VM starts. While a backup reads its disks because it was off, QEMU would refuse to start it. True when it can start now."""
        now = backup.running() if uri == gpu.URI else {}
        if not now or now["uuid"] != uuid or now.get("live"):
            return True
        if now["job"] == "restore":
            return self.message(f"{name} can start in a while.", f"Its disks are being brought back from a backup now ({now['percent']:.0f}%).", Gtk.MessageType.INFO)
        if not self.ask(f"Stop the backup and start {name}?", f"A backup is reading its disks ({now['percent']:.0f}% of this step), and the VM can't start until that ends. What it has copied so far would be thrown away. "
                        "A backup that begins while the VM runs does not get in its way.", "Stop the backup and start"):
            return False
        backup.stop(uuid)
        until = time.monotonic() + 10           # it needs a moment to let go of the disks
        while backup.running().get("uuid") == uuid and time.monotonic() < until:
            time.sleep(0.05)
            while Gtk.events_pending():
                Gtk.main_iteration()
        return True

    # -- the way back ---------------------------------------------------------

    def ask_bring_back(self, b):
        """Ask how a VM shall come back: beside the one that is there, or in its place."""
        v = self.vm(gpu.URI, b["uuid"])
        dlg = self.backup_card(f"Bring back {b['name']} from {backup.when(b['at'])}")
        box = dlg.get_content_area()
        box.set_spacing(10)
        beside_it = Gtk.RadioButton.new_with_label_from_widget(None, "As a new VM beside it" if v else "As a new VM")
        instead = Gtk.RadioButton.new_with_label_from_widget(beside_it, "In place of the present one" if v else "As the VM that it was, with its old name and identity")
        drop = OnOff("Then delete the disks that it has now")
        bare = OnOff("Leave out its real hardware, such as graphics cards and USB devices")
        if v:
            notes = ["The present VM does not change. The new one gets a name, a network address and an identity of its own, so Windows may ask to be activated again.",
                     f"{v['name']} becomes what it was then: its disks, its settings, its firmware's memory and its TPM. Everything that changed in it since then is no longer there. Its list of snapshots is emptied, and a saved state, from which it would have gone on, is deleted."
                     + ("" if v["state"] in ("shut off", "crashed") else f" It is {core.shown(v['state'])} now, so shut it down first.")]
        else:
            notes = ["It gets a name, a network address and an identity of its own, so Windows may ask to be activated again.", "This VM is not on this computer now, so nothing is in the way."]
        for w, text in ((beside_it, notes[0]), (instead, notes[1])):
            box.pack_start(w, False, False, 0)
            words = label(text, "dim-label")
            words.set_margin_start(28)
            box.pack_start(words, False, False, 0)
        if v:
            drop.set_margin_start(28)
            box.pack_start(drop, False, False, 0)
            warn = label("Without this tick they stay as files, and you can delete them later. With it, they are erased for good once the backup is in place.", "dim-label")
            warn.set_margin_start(52)
            box.pack_start(warn, False, False, 0)
        else:
            instead.set_active(True)
        box.pack_start(bare, False, False, 0)
        if b.get("left"):
            box.pack_start(label("Not in this backup: " + ", ".join(f"{d['target']} ({d['place']})" for d in b["left"]) + ". A new VM comes without them.", "caution"), False, False, 0)
        yes_or_cancel(dlg, "Bring it back", enter=None)
        dlg.show_all()
        ok = dlg.run() == Gtk.ResponseType.OK
        how = [*(["beside"] if beside_it.get_active() else []), *(["bare"] if bare.get_active() else []), *(["drop"] if v and instead.get_active() and drop.get_active() else [])]
        dlg.destroy()
        if not ok:
            return

        def done(said):
            uuid = said["uuid"]
            self.message(f"{b['name']} is back." if "beside" not in how else f"{b['name']} is back as a new VM.", "\n\n".join(["It is in the list and is off. Start it when you like.", *said["notes"]]), Gtk.MessageType.INFO)
            debug.log.info("Brought back as %s", uuid)
        self.follow_job(backup.start("restore", b["dir"], *how), f"Bringing back {b['name']}", done)
        GLib.timeout_add(900, lambda: (self.current or "").split("|")[0] in ("backups", "allbackups") and self.go(self.current) and False)

    def backup_card(self, title):
        dlg = ask_card(title, self)
        dlg.set_default_size(620, -1)
        return dlg

    # -- all VMs --------------------------------------------------------------

    def page_allbackups(self):
        """The backups of all VMs, also of those that were deleted."""
        p = Page("Backups", "Copies of your VMs in another place, for the day when a drive fails, a VM is damaged, or somebody needs back what they deleted.")
        self.progress_row(p, None, lambda: self.current == "allbackups" and self.go("allbackups"))
        s = backup.settings()
        self.folder_rows(p, s)
        p.heading("Your VMs")
        d = self.data.get(gpu.URI)
        rows = []
        for v in d["vms"] if isinstance(d, dict) else ():
            level, words = backup.state_of(v["uuid"])
            mine = backup.of_vm(v["uuid"], s)
            rows.append(((v["name"], dict(backup.PERIODS).get(mine["days"], ""), {"none": "None yet"}.get(level, words.removeprefix("Its last backup is ").removeprefix("from ").rstrip(".").capitalize())), v["uuid"]))
        table = Table(["Name", "Automatic", "Last backup"], rows, height=180, on_open=lambda u: self.go(f"backups|{gpu.URI}|{u}"))

        def need(fn):
            return lambda: fn(table.selected) if table.selected else self.message("Select a VM in the list first.", kind=Gtk.MessageType.INFO)
        p.add_row(beside(table, button("Back up now", need(lambda u: self.back_up(gpu.URI, u)), "suggested-action"), button("Its backups…", need(lambda u: self.go(f"backups|{gpu.URI}|{u}")))))
        p.heading("All backups")
        self.backup_list(p, lambda _b: True, 220, names=True)
        p.heading("How they are made")
        check = OnOff("Compare every backup with the VM's disk when it is done", active=s["verify"])
        check.connect("toggled", lambda w: backup.keep_settings(verify=w.get_active()))
        p.add_row(check)
        p.add_row(label("That takes about as long again, and finds a drive that stores wrong data. Without it, you would find out on the day when you need the backup.", "dim-label"))
        p.add_row(row(button("Add a folder that has backups…", self.add_backup_folder, tip="For example from an old computer, or a drive whose name has changed")))
        p.heading("Settings")
        p.add_row(label("The settings of virtual-virtman, passthrough and the definitions of all VMs have a small backup of their own, without the disks.", "dim-label"))
        p.add_row(row(button("Back up or restore all settings", lambda: self.go("stored"))))
        return p

    def add_backup_folder(self):
        """List the backups in one more folder, without storing new ones there."""
        folder = choose_path("A folder that has backups", self, "Look there")
        if not folder:
            return
        # The person may have picked the folder of a VM or of one backup instead of the one around them
        fits = next((f for f in (folder, os.path.dirname(folder), os.path.dirname(os.path.dirname(folder))) if backup.found([f])), None)
        if fits is None:
            self.message("No backups are in that folder.", "Choose the folder that has a folder for each VM in it.", Gtk.MessageType.INFO)
            return
        backup.keep_settings(folders=sorted({*backup.settings()["folders"], fits}))
        self.go(self.current)

    # -- the files in a backup --------------------------------------------------

    def look_into(self, b):
        self.looking_in = b
        self.go("inbackup")

    def page_inbackup(self):
        """The files in a backup. The person walks through them and copies out what they need."""
        b = self.looking_in
        if not b:
            return self.page_allbackups()
        p = Page(f"Files of {b['name']} from {backup.when(b['at'])}", "Open folders with a double click. Copy out what you need: a file, or a folder with everything in it. The backup itself does not change.")
        said = p.add_row(label(f"Opening the backup. This takes about 10 seconds, and needs your password, because {HOST} lets only the system read other systems' disks."))
        spin = p.add_row(Gtk.Spinner(halign=Gtk.Align.START))
        spin.start()
        f = p.add_row(Form())
        part = f.combo("part", "Drive", [])
        where = p.add_row(label("", "section"))
        table = Table(["Name", "Size", "Changed"], [], height=320, on_open=lambda e: opened(e))
        state = dict(parts=[], n=None, path="/", busy=True)

        def tell(text, bad=False):
            said.set_text(text)
            (said.get_style_context().add_class if bad else said.get_style_context().remove_class)("caution")

        def show(path):
            """Ask for a folder. The answer fills the list."""
            if state["n"] is None:
                return
            if state["busy"]:                   # one question at a time. This one comes next, or the list would show another drive than the one that is chosen
                state["next"] = path
                return
            state.update(busy=True, wanted=path)
            looker.ask(do="list", drive=state["n"], path=path)

        def opened(e):
            if e == "up":
                show(os.path.dirname(state["path"]))
            elif e and e["dir"]:
                show(os.path.join(state["path"], e["name"]))

        def chosen(*_):
            """Another drive was picked."""
            i = part.get_active_id()
            one = next((x for x in state["parts"] if str(x["n"]) == i), None)
            if one is None:
                return
            if one["why"]:
                state["n"] = None
                table.fill([])
                where.set_text("")
                tell(f"This drive can't be looked into: it is {one['why']}." + (" Bring the whole VM back as a new one instead, and take the file out of it there." if "encrypted" in one["why"] else ""), True)
                return
            state["n"] = one["n"]
            show("/")

        def copy():
            e = table.selected
            if not e or e == "up":
                self.message("Select a file or a folder in the list first.", kind=Gtk.MessageType.INFO)
                return
            if state["busy"]:
                return
            to = choose_path(f"Copy {e['name']} to", self, "Copy it here")
            if to:
                state.update(busy=True, to=to)
                tell(f"Copying {e['name']}…")
                spin.start()
                looker.ask(do="copy", drive=state["n"], paths=[os.path.join(state["path"], e["name"])], to=to)

        def answer(a):
            """What the root program says."""
            if not table.get_parent():
                return
            if "now" in a:
                tell(f"Copying… {a['now']['files']} files, {core.human(a['now']['bytes'])}")
                return
            spin.stop()
            state["busy"] = False
            if (then := state.pop("next", None)) is not None and not a.get("ended"):
                show(then)
                if "list" in a:                 # the answer to a question that no longer counts
                    return
            if "error" in a:
                tell(a["error"], True)
            elif "drives" in a:
                state["parts"] = a["drives"]
                for x in a["drives"]:
                    part.append(str(x["n"]), ", ".join(filter(None, (x["name"] or f"Drive {x['n'] + 1}", core.human(x["size"]), x["why"] or x["kind"]))))
                tell("Choose a drive, then the folder." if len(a["drives"]) > 1 else "")
                # the largest one that can be read has the person's files
                best = max((x for x in a["drives"] if not x["why"]), key=lambda x: x["size"], default=None) or next(iter(a["drives"]), None)
                if best is None:
                    tell("No files were found on the disks of this backup.", True)
                else:
                    part.set_active_id(str(best["n"]))
            elif "list" in a:
                state["path"] = state["wanted"]
                where.set_text(state["path"])
                rows = [((e["name"] + ("/" if e["dir"] else ""), "" if e["dir"] else core.human(e["size"]), backup.when(e["at"])), e) for e in a["list"]]
                table.fill([(("..  (back)", "", ""), "up")] * (state["path"] != "/") + rows)
            elif "copied" in a:
                c = a["copied"]
                tell(f"{c['files']} file{'s' * (c['files'] != 1)} copied to {self.short(state['to'])}, {core.human(c['bytes'])}." + (f" {len(c['left']) + c['more']} left out:\n" + "\n".join(c["left"][:8]) if c["left"] else ""), bool(c["left"]))
        part.connect("changed", chosen)
        p.add_row(beside(table, button("Copy it out…", copy, "suggested-action"), button("Folder above", lambda: opened("up")),
                         button("Open the copies", lambda: self.open_folder(state["to"]) if state.get("to") else self.message("Nothing was copied out yet.", kind=Gtk.MessageType.INFO))))
        looker = Looker(b["dir"], answer)
        p.connect("destroy", lambda _p: looker.close())
        return p
