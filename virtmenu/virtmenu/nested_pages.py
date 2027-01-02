"""The page that lets a VM run VMs of its own."""
from gi.repository import Gtk

from . import compare, core, drivers, gpu, guest, hyperv_updates, nested
from .ui import Options, Page, button, clear, label, row

SAVED = "This VM was saved while it ran. It goes on without the change until it is shut down fully, or until you discard the saved state on its page Power."
ON, OFF, MOVE, STAY = "on", "off", "virtio", "sata"
# level: (the mark before a line, its style), as on the page of the firmware
MARKS = {"good": ("✓  ", "good"), "caution": ("!  ", "caution"), "bad": ("✗  ", "bad"), "note": ("", "dim-label")}


class InsidePages:
    """The page that explains what a VM needs for VMs of its own, and turns it on or off after approval."""
    def page_inside(self, uri, uuid):
        """Let a VM run VMs of its own, and hand its card on."""
        h, v = self.hosts[uri], self.vm(uri, uuid)
        root = h.xml(uuid)
        p = Page("Nested Virtualization", f"VMs inside {v['name']}. Here you prepare this VM for VMs of its own. With a virtual IOMMU it can also hand its graphics card on to one of them, for example to try virtual-virtman in it.")
        if uri != gpu.URI:
            p.add_row(label("This works only for VMs on this computer."))
            return p
        self.next_start_note(p, uri, uuid)
        # For a Windows VM: what it needs for VMs inside it, or that its release can't have any. Nothing on the page is locked because of that.
        about = p.add_row(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6))
        known = self.cfg.setdefault("systems", {})

        def found():
            """The Windows in the VM, as far as it is known: from the guest agent, now or earlier, else from the last look into the VM's disk (see the page
            Windows drivers), else from the VM's definition."""
            return nested.release(root, known.get(uuid) or nested.from_disk(root, drivers.seen().get(uuid)))

        versions = self.cfg.setdefault("windows_versions", {})

        def version():
            """The exact version of that Windows, from the agent or from its disk, whichever was read later. {} when nobody has read it."""
            return max(versions.get(uuid) or {}, drivers.seen().get(uuid, {}).get("version") or {}, key=lambda x: x.get("read", ""))

        def updates():
            """What the list of Windows updates that broke Hyper-V says about this VM. Nothing for other systems, and for a Windows without Hyper-V."""
            now = found()
            return hyperv_updates.lines(hyperv_updates.load(), version(), "Server" in now[0], root) if now and now[1] is not False else []

        def tell_system():
            """Show what fits the system in the VM."""
            clear(about)
            for level, text in nested.windows_note(found()):
                about.pack_start(label(MARKS[level][0] + text, MARKS[level][1]), False, False, 0)
            about.show_all()

        def heard(says):
            """The agent has answered. Its answer is kept, because the edition can't be asked for while the VM is off."""
            says = {k: says[k] for k in ("id", "pretty-name", "version-id", "variant-id", "machine") if says.get(k)}
            if says and known.get(uuid) != says:
                known[uuid] = says
                self.save()
            if says and about.get_parent():     # the person may be on another page by now
                tell_system()
                hv_show()
            if says.get("id") == "mswindows":
                self.bg(lambda: guest.Agent(h.dom(uuid)).windows_version(), version_read, failed=lambda _e: None)

        def version_read(got):
            """Keep the version, for the time when the VM is off. An empty answer never replaces one that was read before."""
            if got and versions.get(uuid) != got:
                versions[uuid] = got
                self.save()
            if about.get_parent():
                hv_show()
            return bool(got)
        tell_system()
        if v["state"] == "running":             # without an agent there is no answer, and then the definition has to do
            self.bg(lambda: guest.Agent(h.dom(uuid)).call("guest-get-osinfo", 5), heard, failed=lambda _e: None)
        for level, text in nested.look(root):
            p.add_row(label(MARKS[level][0] + text, MARKS[level][1]))
        cards = [d.name for d in self.vm_gpus(uri, uuid)]
        p.add_row(label("The card that it can hand on: " + ", ".join(cards) if cards else "It has no graphics card of its own yet. You find that under Hardware passthrough."))

        def limits(on):
            def then(_r):
                if on and gpu.current_text(nested.CONF) == nested.TEXT or not on and gpu.current_text(nested.CONF) is None:
                    self.go(f"inside|{uri}|{uuid}")
                    return
                shown = compare.Change(nested.CONF, gpu.current_text(nested.CONF), nested.TEXT if on else "", lambda t: "" if t in (nested.TEXT, "") else "This file is written exactly as shown. Undo your edit, or cancel.", "sh")
                if compare.review(self, "Allow cards more pieces of memory?" if on else "Go back to Linux's own limit?",
                                  "Linux limits into how many pieces a card's memory may be cut. A VM with a virtual IOMMU can need more. The startup images are made again after that.", [shown], "Approve"):
                    self.root_steps("Changing the limit", [(["inside", "on" if on else "off"], None)], lambda _out: self.go(f"inside|{uri}|{uuid}"))
                else:
                    self.go(f"inside|{uri}|{uuid}")
            return then
        # Before the virtual IOMMU, because it is all that Windows needs, and changes much less.
        p.heading("Hyper-V in Windows")
        hv_now = ON if nested.hyperv(root) else OFF
        hv = p.add_row(Options([(ON, "On", "for Hyper-V in a Windows VM", False), (OFF, "Off", "for VirtualBox, for QEMU/KVM in a Linux VM, and for all other VMs", False)], hv_now))
        hv_box = p.add_row(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6))

        def hv_show():
            """The notes about the present choice, and the next steps in Windows once it is on."""
            clear(hv_box)
            lines = nested.hyperv_warnings(root, hv.value == ON, found()) + (updates() if hv.value == ON else [])
            if hv.value == hv_now == ON:
                lines.append(("note", "1.  Start the VM, and see that Windows works. If it hangs, shut it down and choose Off.\n2.  In Windows, open Turn Windows features on or off, tick Hyper-V, and restart.\n"
                              "3.  Open Hyper-V Manager, and create a VM.\n" + nested.RESCUE))
            for level, text in lines if hv.value != hv_now or hv_now == ON else ():
                hv_box.pack_start(label(MARKS[level][0] + text, MARKS[level][1]), False, False, 0)
            hv_box.show_all()

        def hv_save():
            on = hv.value == ON
            if on == (hv_now == ON):
                self.say("Nothing was changed.")
                return
            risks = [text for level, text in nested.hyperv_warnings(root, on, found()) + (updates() if on else []) if level != "note"]
            if h.dom(uuid).hasManagedSaveImage(0):
                risks.append(SAVED)
            if risks and not self.ask("Change it all the same?", "\n\n".join(risks), "Change it", danger=True):
                return
            self.approve_settings(uri, uuid, "Hyper-V in Windows", nested.hyperv_on if on else nested.hyperv_off)

        def read_version():
            """Ask the VM's guest agent, or look into the disk of a VM that is off. Only root may read the disk, so that goes the same way as under Windows drivers."""
            if v["state"] == "running":
                self.bg(lambda: guest.Agent(h.dom(uuid)).windows_version(),
                        lambda got: self.say("The version was read." if version_read(got) else "The guest agent did not say which version of Windows this is."),
                        "Reading the Windows version", failed=lambda e: self.say(f"The guest agent in the VM does not answer: {e}"))
            else:
                self.root_steps(f"Looking into {v['name']}", [(["drivers-look", uuid], None)], lambda _o: self.go(f"inside|{uri}|{uuid}"))

        def get_list():
            def got(newer):
                self.say("A newer list is here." if newer else "The list that is here is the newest one.")
                if about.get_parent():
                    hv_show()
            self.bg(hyperv_updates.get, got, "Getting the list of Windows updates", failed=lambda e: self.say(str(e)))
        hv.picked = hv_show
        hv_show()
        p.add_row(row(button("Show the changes for Hyper-V", hv_save, "suggested-action"), button("Backups…", lambda: self.go(f"backups|{uri}|{uuid}"))))
        p.add_row(row(button("Read the Windows version", read_version), button("Get the newest list", get_list)))
        # The same choice for every VM, and never locked. What is special about this VM shows only after On or Off was picked, and what could keep it
        # from starting is asked about before anything is saved.
        p.heading("Virtual IOMMU")
        now = ON if nested.iommu(root) else OFF
        want = p.add_row(Options([(ON, "On", "the VM can hand its graphics card on", False), (OFF, "Off", "as in most VMs", False)], now))
        disks = Options([(MOVE, "Move to VirtIO", "Windows starts only if it has used the driver before" if nested.is_windows(root) else "needed with a virtual IOMMU",
                           not nested.is_windows(root)), (STAY, "Stay on SATA", "the VM can crash", False)])
        # Only for a Windows VM that an older version of virtual-virtman left with its disks on VirtIO, see nested.left_behind()
        stranded = nested.left_behind(root)
        back = Options([(STAY, "Back to SATA", "Windows can always start from there", True), (MOVE, "Leave on VirtIO", "if Windows starts from there", False)])
        # The box is filled by show(). It holds the question about the disks, for a VM that has some on SATA, and the notes.
        box = p.add_row(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6))
        notes = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)

        def said():
            """What there is to know about the present choice."""
            return nested.warnings(root, want.value == ON, disks.value == MOVE, back.value == STAY)

        def tell():
            clear(notes)
            for level, text in said():
                notes.pack_start(label(MARKS[level][0] + text, MARKS[level][1]), False, False, 0)
            notes.show_all()

        def show():
            for old in box.get_children():      # only taken out, because both come back with the next choice
                box.remove(old)
            if want.value == ON and nested.on_sata(root):
                box.pack_start(label("Its disks and disc drives"), False, False, 0)
                box.pack_start(disks, False, False, 0)
            if want.value == OFF and stranded:
                box.pack_start(label("Its disks and disc drives, which are on VirtIO"), False, False, 0)
                box.pack_start(back, False, False, 0)
            box.pack_start(notes, False, False, 0)
            tell()
            box.show_all()

        def save():
            on, move = want.value == ON, disks.value == MOVE
            # Already on: then only the disks can be left to do. Already off: then only something can be left over, an IOMMU of another kind or old settings.
            left = move and nested.sata(root) if on else root.find("devices/iommu") is not None or nested.kept(root) is not None or stranded
            if on == (now == ON) and not left:
                self.say("Nothing was changed.")
                return
            risks = [text for level, text in said() if level == "bad"]
            if h.dom(uuid).hasManagedSaveImage(0):
                # libvirt goes on with the hardware of the saved state, so the change would seem to do nothing
                risks.append(SAVED)
            if risks and not self.ask("Change it all the same?", "\n\n".join(risks), "Change it", danger=True):
                return
            # Linux's limit is one for all VMs. It goes back only when no other VM here needs it any more.
            others = [x for x in core.listed(self.data, uri) if x["uuid"] != uuid and nested.iommu(h.xml(x["uuid"]))]
            then = limits(on) if on or not others else lambda _r: self.go(f"inside|{uri}|{uuid}")
            self.approve_settings(uri, uuid, "Nested Virtualization", lambda r: nested.change(r, gpu.scan(), on, move, back.value == STAY), then)
        want.picked, disks.picked, back.picked = show, tell, tell
        if now == ON and nested.sata(root) or now == OFF and stranded:      # the warnings lead here for that, so the way out shows at once
            show()
        p.add_row(row(button("Show the changes for the IOMMU", save, "suggested-action")))
        p.add_row(label("You see every change to the VM before it is saved. Off also puts back what On had changed. The virtual IOMMU is a part of the VM's hardware, like its processor. "
                        "So it is added here, and no program inside the VM can add it, not even virtual-virtman's helper.", "dim-label"))
        p.heading("Afterwards, in a Linux VM")
        p.add_row(label("1.  Start the VM and install virtual-virtman inside it.\n2.  There, open Check this computer. The line IOMMU says On.\n"
                        "3.  Create a VM in it and give it the card, as on a real computer."))
        p.heading("Good to know")
        p.add_row(label("•  Sound of the VMs inside goes through this VM's sound card, best an ICH9 with PipeWire. virtual-virtman inside this VM checks its part under Check this computer.\n"
                        "•  The card's HDMI sound leaves the VM, because devices of one group cannot share a virtual IOMMU.\n"
                        "•  The virtual screen has to stay on. The VM needs it for its own desktop when the card goes to the VM inside.\n"
                        "•  VMs inside a VM are slower than on the real computer.\n"
                        "•  This worked with a real Radeon card on an AMD Ryzen computer. It was not tried with an NVIDIA card yet."))
        return p
