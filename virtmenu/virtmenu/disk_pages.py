"""The questions about disks and hardware that two VMs have in common: before a start, before a disk is given to a second VM, and for a copy of its own. What is found out, and
the words for it, are in disk_use.py. Here is only what the person sees and chooses.

While another VM that runs, or this computer, has the thing, there is no button to start anyway, and there must never be one: see the top of disk_use.py."""
import os

from gi.repository import Gtk

from . import core, debug, disk_use, gpu, host_drives, in_vm, usb
from .cards import ask_card, yes_or_cancel
from .distro import HOST
from .pick_drive import DrivePicker
from .ui import button, label, row

GO, COPY, ANYWAY, ALWAYS, WHO, AGAIN, UNMOUNT, BARE = range(1, 9)     # the answers of the question before a start


class DiskPages:
    """A part of the window, see App."""

    def with_titles(self, uri, uses):
        """The person knows the VMs by their titles, libvirt by their names."""
        for u in uses:
            u.name = (self.vm(uri, u.uuid) or {}).get("name", u.name) if u.uuid else u.name
        return uses

    def ask_disks(self, uri, uuid, uses, again):
        """Before a VM starts, or after it was refused: something of it is in use. True: go on with the start, which is only possible when nobody who runs has it. A list: go on without
        these USB devices. False: not now. Then this has done what the person chose, and calls again() when the way is free. uses: from disk_use.look(), never empty."""
        me = self.vm(uri, uuid)["name"]
        self.with_titles(uri, uses)
        title, text = disk_use.words(me, uses)
        firm, here = [u for u in uses if u.firm], [u for u in uses if u.how == "host"]
        running = {} if here else {u.uuid: u.name for u in uses if u.how == "runs"}
        both = {u.path for u in uses if u.how in ("runs", "based") and u.what == "hard disk"}
        mine = in_vm.SHOWN_IN in running        # this window is on a monitor of the VM that has to go off
        if mine:
            text = f"You are looking at this window on a monitor of {running[in_vm.SHOWN_IN]}. It goes away when that VM shuts down.\n\n{text}"
        # A copy is only offered for one hard disk that is a file. For more, the page Hardware has the same button at each of them
        # When something else is in common as well, a copy of the disk would not help
        can_copy = len(both) == 1 and all(u.path in both for u in firm) and not next(iter(both)).startswith("/dev/") and not mine
        dlg = ask_card(title, self)
        dlg.get_content_area().add(label(text + (f"\n\nTo have both on at once, give {me} a copy of the disk." if can_copy and running else "")))
        dlg.add_button("Cancel", Gtk.ResponseType.CANCEL)
        if can_copy:
            dlg.add_button("Give it a copy…", COPY)
        if firm and all(u.what == "USB device" and u.ids[0] for u in firm):
            dlg.add_button("Start without it", BARE)
        if uri == gpu.URI and firm and all(u.how == "program" and not u.pids for u in firm):
            dlg.add_button("Find out which program…", WHO)
        if firm and all(u.how == "program" for u in firm):
            dlg.add_button("Try again", AGAIN)
        if here and all(map(disk_use.can_unmount, here)):
            dlg.add_button("Unmount it and start", UNMOUNT).get_style_context().add_class("suggested-action")
        if not firm:                            # nobody who runs has it, so here the person decides
            if any(u.how == "based" for u in uses):
                dlg.add_button("Start, and don't ask again", ALWAYS)
            dlg.add_button("Start anyway", ANYWAY).get_style_context().add_class("destructive-action")
        if running:
            dlg.add_button("Shut down and start", GO).get_style_context().add_class("suggested-action")
        # Enter never does what can destroy something, and never shuts down the VM that shows this window
        dlg.set_default_response(GO if running and not mine else Gtk.ResponseType.CANCEL)
        said = dlg.run()
        dlg.destroy()
        debug.log.info("In use at the start of %s: %s Chosen: %s", me, " ".join(disk_use.plain(uses, me)),
                       {GO: "shut down first", COPY: "a copy", ANYWAY: "start anyway", ALWAYS: "start, don't ask again", WHO: "find out which program", AGAIN: "try again",
                        UNMOUNT: "unmount it", BARE: "start without it"}.get(said, "nothing"))
        if said == ALWAYS:
            self.cfg["builds_ok"] = [*self.cfg.get("builds_ok", []), uuid]
            self.save()
        elif said == COPY:
            self.ask_copy(uri, uuid, next(iter(both)), again)
        elif said == WHO:
            self.root_steps("Looking for the program", [(["disk-users", u.path], None) for u in firm[:1]],
                            lambda out: self.message(f"{os.path.basename(firm[0].path)} is open in", f"{out.strip()}\n\nWhen that has ended, start {me} again.", Gtk.MessageType.INFO))
        elif said == GO and mine:               # this program ends with that VM, so the window on the computer itself does the rest
            self.far.start_after(uuid, list(running))
        elif said == GO:
            self.start_after(uri, me, list(running.items()), again)
        elif said == AGAIN:
            again()
        elif said == UNMOUNT:
            # What still has files open keeps its folder, and then the start asks again and says so
            self.bg(lambda: [usb.eject(u.drives) for u in here], lambda _r: again(), f"Unmounting {' and '.join(f for u in here for _p, f in u.drives['mounted'])}")
        elif said == BARE:
            return sorted({u.ids for u in firm})
        return said in (ANYWAY, ALWAYS)

    def ask_copy(self, uri, uuid, path, then=None):
        """Give this VM a full copy of a disk that it has in common with another one. then: called when it has the copy, for a start that waits for it."""
        me, h = self.vm(uri, uuid)["name"], self.hosts[uri]

        def found():
            """What the copy needs, and which running VMs would change the disk while it is read. That goes by all VMs, also by this one."""
            on = {d.UUIDString(): d.name() for d in h.open().listAllDomains(core.libvirt.VIR_CONNECT_LIST_DOMAINS_ACTIVE)}
            return disk_use.copy_facts(h, uuid, path), {u: n for u, n in on.items() if u == uuid or u in disk_use.sharers(h, uuid, path)}

        def ask(got):
            facts, on = got
            if not facts:
                self.message(f"{path} can't be copied from here.", "It is not in a storage pool. Add its folder as a pool under Settings, Storage and files, then try again.")
                return
            on = {u: (self.vm(uri, u) or {}).get("name", n) for u, n in on.items()}
            names = " and ".join(on.values())
            text = (f"{me} gets a full copy of {os.path.basename(path)} in the same folder, called {facts['name']}. It needs about {core.human(facts['needs'])}, and {core.human(facts['free'])} "
                    f"are free there.{' That may not be enough.' if facts['free'] < facts['needs'] else ''}\n\nAfter that, {me} uses only the copy, and the other VM keeps the disk that is there now, so both can "
                    "be on at once. They begin with the same system and files. What you change in one later does not show up in the other. Both also have the same computer name inside, which you "
                    "may want to change in one of them.")
            if facts["snapshots"]:
                text += f"\n\nThe snapshots of {me} are in the old file. They don't come along, and {me} can't go back to them any more."
            if facts["saved"]:                  # it goes on with the disk that it had when it was saved
                text += f"\n\n{me} is saved, and its saved state only fits the old disk. So the copy discards that state: {me} starts fresh, and work that was open in it is lost. To keep it, press " \
                        f"Cancel, start {me} and shut it down normally first."
            text += "\n\nLeave the VMs that use this disk off until the copy is done." + (f" {names} must shut down first, because a copy of a disk that changes meanwhile is damaged. Save your work there." if on else "")
            if not self.ask(f"Give {me} a copy of the disk?", text, "Shut down and copy" if on else "Discard the state and copy" if facts["saved"] else "Copy", danger=facts["saved"]):
                return

            def copied(new):
                debug.log.info("%s now uses %s in place of %s", me, new, path)
                self.say(f"{me} has a disk of its own now: {os.path.basename(new)}")
                if then:
                    then()
                else:
                    self.go(self.current)
            self.start_after(uri, f"The copy for {me}", list(on.items()), lambda: self.do(f"Copying {os.path.basename(path)}", lambda: disk_use.copy(h, uuid, path, facts["name"]), copied))
        self.bg(found, ask, failed=lambda e: self.message("The disk can't be copied.", str(e)))

    def ask_second(self, uri, uuid, path, go):
        """Before a VM gets a file or drive that others have already: say what that means, then go(). uuid: the VM, or "" for one that does not exist yet."""
        h = self.hosts[uri]

        def ask(others):
            names = " and ".join((self.vm(uri, u) or {}).get("name", n) for u, n in others.items())
            if not others or self.ask("Use this disk in two VMs?", f"{names} {'use' if len(others) > 1 else 'uses'} {path} already.\n\n" + disk_use.shared_words(path), "Use it in both"):
                go()
        if path:
            self.bg(lambda: disk_use.sharers(h, uuid, path), ask, failed=lambda _e: go())       # what is wrong with the path is said by what comes next
        else:
            go()

    def ask_drive(self, path, name, go, fills=False):
        """Before a new VM gets a real drive of this computer: say what is on it and what can happen to it, then go(whether the VM may start right away). For an image file, and for
        anything else that is no drive of this computer, go(True) comes at once. fills: the drive is written over for sure, because the system is installed by itself.
        go() then gets what the build has to know: the name that survives the erasing, and the mark of the very drive that was approved."""
        if not host_drives.is_drive(path):
            go({} if fills else True)
            return

        def ask(places):
            # Looked at again now: since the list was filled, the drive may have been mounted, or sda may have become another one
            p = host_drives.at(places, path)
            if p is None and fills:             # never erase what can't be named in the question
                self.message("Nothing was started.", f"{path} is not among the hard drives of this computer. Choose the drive again.")
                return
            if p is None:                       # an LVM volume or a RAID that was typed in. What comes next says it when it isn't there
                go(True)
                return
            sure = dict(disk_path=host_drives.lasting(p, path), drive_mark=host_drives.mark(p.path)) if fills else True
            what = f"{p.short}, {p.drive}, {core.human(p.size)}" if p.whole else f"the partition {p.short} on {p.drive}, {core.human(p.size)}"
            has = host_drives.inside(p)
            text = f"{name} gets {what}.\n\nOn it now: {has or 'nothing that ' + HOST + ' knows'}.\n\n"
            text += "All of it is erased, and can't be brought back." if fills else "The VM can change and erase all of it, and an installer usually does. What it erases can't be brought back."
            if fills and sure["disk_path"] != path:
                text += f" That goes for its UUID and label, too, so the VM gets it as {os.path.basename(sure['disk_path'])}."
            if not p.used:
                if self.ask(f"Erase {p.short} and install {name} on it?" if fills else f"Give {name} the real drive {p.short}?", text, f"Erase {p.short}" if fills else "Give it the drive", danger=True):
                    go(sure)
                return
            text += f"\n\n{HOST} itself uses it now, as {p.used_as}. As long as that is so, no VM can start with it, because two systems that write to one drive destroy what is on it."
            if not fills:                       # a VM may have it in its settings all the same. Its start then offers to unmount it, where that is possible
                if self.ask(f"Give {name} a drive that {HOST} uses?", text + f" {name} is created, but not started.", "Create it without starting", danger=True):
                    go(False)
            elif disk_use.can_unmount(disk_use.Use(path, "hard disk", "host", drives=p.use)):
                if self.ask(f"Unmount {p.short}, erase it and install {name} on it?", text, "Unmount and erase", danger=True):
                    self.bg(lambda: usb.eject(p.use), lambda _r: self.bg(host_drives.find, lambda places: still(places, sure), failed=lost), f"Unmounting {p.used_as}")
            else:
                self.message(f"{HOST} can't let go of {p.short}.", text + "\n\nChoose another drive, or choose “I click through the installer” under System. The VM can then be created without "
                             "starting it.")

        def still(places, sure):
            """After the unmounting: go on only if it worked."""
            p = host_drives.at(places, path)
            if p is not None and p.used:
                self.message(f"{HOST} still uses {p.short}, as {p.used_as}.", "A program may have files open there. Close it, then try again. Nothing was erased.")
            else:
                go(sure)

        def lost(e):
            self.message("The drives can't be looked at, so nothing was done.", str(e))
        self.bg(host_drives.find, ask, "Looking at the drive", lost)

    def pick_drive(self, take):
        """The list of hard drives as a card, for a field that takes the path of a disk image or a drive. take(path) gets the choice."""
        dlg = ask_card("Hard drives of this computer", self)
        yes = yes_or_cancel(dlg, "Use this one")
        picker = DrivePicker(self, changed=lambda: yes.set_sensitive(bool(picker.get())))
        yes.set_sensitive(False)
        dlg.get_content_area().add(picker)
        path = picker.get() if dlg.run() == Gtk.ResponseType.OK else ""
        dlg.destroy()
        if path:
            take(path)

    def shared_note(self, uri, uuid, path):
        """For a hard disk among the VM's hardware: a line that says who else has it, with the way to a copy. Empty and without height for any other disk."""
        h, box = self.hosts[uri], Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)

        def show(others):
            if box.in_destruction() or not others:
                return
            names = " and ".join((self.vm(uri, u) or {}).get("name", n) for u, n in others.items())
            box.pack_start(label(f"{names} {'use' if len(others) > 1 else 'uses'} this disk, too. {disk_use.shared_words(path)}", "caution"), False, False, 0)
            if not path.startswith("/dev/"):
                box.pack_start(row(button("Give this VM a copy…", lambda: self.ask_copy(uri, uuid, path))), False, False, 0)
            box.show_all()
        self.bg(lambda: disk_use.sharers(h, uuid, path), show, failed=lambda _e: None)
        return box
