"""The page that lets a VM run VMs of its own."""
from . import compare, gpu, nested
from .ui import Page, button, label, row


class InsidePages:
    """The page that explains what a VM needs for VMs of its own, and turns it on or off after approval."""
    def page_inside(self, uri, uuid):
        """Let a VM run VMs of its own, and hand its card on."""
        h, v = self.hosts[uri], self.vm(uri, uuid)
        root, off = h.xml(uuid), v["state"] == "shut off"
        p = Page(f"VMs inside {v['name']}", "This VM can run VMs of its own. With a virtual IOMMU it can also hand its graphics card on to one of them, for example to try Virt Menu in it.")
        if uri != gpu.URI:
            p.add_row(label("This works only for VMs on this computer."))
            return p
        said, can = nested.look(root)
        for level, text in said:
            p.add_row(label({"good": "✓  ", "caution": "!  ", "bad": "✗  "}[level] + text, level))
        cards = [d.name for d in self.vm_gpus(uri, uuid)]
        p.add_row(label("The card that it can hand on: " + ", ".join(cards) if cards else "It has no graphics card of its own yet. You find that under Hardware passthrough."))
        ready = nested.iommu(root) and not nested.sata(root)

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
        if not off and (can and not ready or nested.kept(root) is not None):
            p.add_row(label(f"Shut {v['name']} down first. The change needs a VM that is off.", "caution"))
        elif can and not ready:
            p.add_row(row(button("Show the changes", lambda: self.approve_settings(uri, uuid, "VMs inside this VM", lambda r: nested.to_virtio(r) if nested.iommu(r) else nested.turn_on(r, gpu.scan()),
                                                                                     limits(True)), "suggested-action")))
        if nested.kept(root) is not None and off:
            others = [x for x in (self.data.get(uri) or {}).get("vms", ()) if x["uuid"] != uuid and nested.kept(h.xml(x["uuid"])) is not None]
            p.add_row(row(button("Put the VM back as it was…", lambda: self.approve_settings(uri, uuid, "VMs inside this VM", nested.turn_off,
                                                                                         (lambda _r: self.go(f"inside|{uri}|{uuid}")) if others else limits(False)))))
        if nested.iommu(root) and nested.kept(root) is None:
            p.add_row(label("Virt Menu did not add this virtual IOMMU. If vm-in-vm.py did, that program also takes it out again, with the word back.", "dim-label"))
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
