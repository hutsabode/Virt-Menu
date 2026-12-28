"""The page that lets a VM run VMs of its own."""
from gi.repository import Gtk

from . import compare, gpu, nested
from .ui import Options, Page, button, clear, label, row

ON, OFF, MOVE, STAY = "on", "off", "virtio", "sata"
# level: (the mark before a line, its style), as on the page of the firmware
MARKS = {"good": ("✓  ", "good"), "caution": ("!  ", "caution"), "bad": ("✗  ", "bad"), "note": ("", "dim-label")}


class InsidePages:
    """The page that explains what a VM needs for VMs of its own, and turns it on or off after approval."""
    def page_inside(self, uri, uuid):
        """Let a VM run VMs of its own, and hand its card on."""
        h, v = self.hosts[uri], self.vm(uri, uuid)
        root = h.xml(uuid)
        p = Page(f"VMs inside {v['name']}", "This VM can run VMs of its own. With a virtual IOMMU it can also hand its graphics card on to one of them, for example to try Virt Menu in it.")
        if uri != gpu.URI:
            p.add_row(label("This works only for VMs on this computer."))
            return p
        self.next_start_note(p, uri, uuid)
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
        # The same choice for every VM, and never locked. What is special about this VM shows only after On or Off was picked, and what could keep it
        # from starting is asked about before anything is saved.
        p.heading("Virtual IOMMU")
        now = ON if nested.iommu(root) else OFF
        want = p.add_row(Options([(ON, "On", "the VM can hand its graphics card on", False), (OFF, "Off", "as in most VMs", False)], now))
        disks = Options([(MOVE, "Move to VirtIO", "needed with a virtual IOMMU", True), (STAY, "Stay on SATA", "the VM can crash", False)])
        # The box is filled by show(). It holds the question about the disks, for a VM that has some on SATA, and the notes.
        box = p.add_row(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6))
        notes = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)

        def said():
            """What there is to know about the present choice."""
            return nested.warnings(root, want.value == ON, disks.value == MOVE)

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
            box.pack_start(notes, False, False, 0)
            tell()
            box.show_all()

        def save():
            on, move = want.value == ON, disks.value == MOVE
            # Already on: then only the disks can be left to do. Already off: then only something can be left over, an IOMMU of another kind or old settings.
            left = move and nested.sata(root) if on else root.find("devices/iommu") is not None or nested.kept(root) is not None
            if on == (now == ON) and not left:
                self.say("Nothing was changed.")
                return
            risks = [text for level, text in said() if level == "bad"]
            if h.dom(uuid).hasManagedSaveImage(0):
                # libvirt goes on with the hardware of the saved state, so the change would seem to do nothing
                risks.append("This VM was saved while it ran. It goes on without the change until it is shut down fully, or until you discard the saved state on its page Power.")
            if risks and not self.ask("Change it all the same?", "\n\n".join(risks), "Change it", danger=True):
                return
            # Linux's limit is one for all VMs. It goes back only when no other VM here needs it any more.
            others = [x for x in (self.data.get(uri) or {}).get("vms", ()) if x["uuid"] != uuid and nested.iommu(h.xml(x["uuid"]))]
            then = limits(on) if on or not others else lambda _r: self.go(f"inside|{uri}|{uuid}")
            self.approve_settings(uri, uuid, "VMs inside this VM", lambda r: nested.change(r, gpu.scan(), on, move), then)
        want.picked, disks.picked = show, tell
        if now == ON and nested.sata(root):     # the warnings lead here for that, so the way out shows at once
            show()
        p.add_row(row(button("Show the changes", save, "suggested-action")))
        p.add_row(label("You see every change to the VM before it is saved. Off also puts back what On had changed. The virtual IOMMU is a part of the VM's hardware, like its processor. "
                        "So it is added here, and no program inside the VM can add it, not even Virt Menu's helper.", "dim-label"))
        p.heading("Afterwards")
        p.add_row(label("1.  Start the VM and install Virt Menu inside it.\n2.  There, open Check this computer. The line IOMMU says On.\n"
                        "3.  Create a VM in it and give it the card, as on a real computer."))
        p.heading("Good to know")
        p.add_row(label("•  Sound of the VMs inside goes through this VM's sound card, best an ICH9 with PipeWire. Virt Menu inside this VM checks its part under Check this computer.\n"
                        "•  The card's HDMI sound leaves the VM, because devices of one group cannot share a virtual IOMMU.\n"
                        "•  The virtual screen has to stay on. The VM needs it for its own desktop when the card goes to the VM inside.\n"
                        "•  VMs inside a VM are slower than on the real computer.\n"
                        "•  This worked with a real Radeon card on an AMD Ryzen computer. It was not tried with an NVIDIA card yet."))
        return p
