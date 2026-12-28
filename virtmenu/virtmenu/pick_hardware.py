"""The list of this computer's hardware on the page of a new VM, for both ways to build one: graphics cards, and below them everything else that is
wired in, such as drives, network cards and USB controllers."""
from gi.repository import Gtk

from . import gpu, vital
from .distro import HOST
from .ui import label


class HardwarePicker(Gtk.Box):
    """One tick for each device. The motherboard wires some devices together, and such an IOMMU group can only go to a VM as a whole. So a tick takes
    the whole group: the others in the list get their tick by themselves, and what is not in the list is named below it.

    Nothing is grey. What Ubuntu needs itself can be ticked, too, and the page then warns about it, see Draft.warn_vital()."""

    def __init__(self, devs, chosen=(), held=None, changed=lambda: None, every=False, has=()):
        """devs: from gpu.scan(). chosen: the addresses that are ticked at first. held: {address: VM} for what a running VM has. changed: called
        once after each click, however many ticks it moved. every: also list what few people give away, such as parts of the chipset and pieces of a
        network card (SR-IOV). has: what the VM has already. That is only marked, and does not count as ticked."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.devs, self.held, self.has, self.changed, self.quiet, self.ticks = devs, held or {}, set(has), changed, False, {}
        cards, rest = gpu.gpus(devs), [d for d in devs.values() if not d.is_gpu and not d.is_bridge] if every else gpu.others(devs)
        for d in cards:
            self._add(d, self, f" ({HOST}'s screen uses it now)" if d.displays or d.boot_vga else "")
        if not cards:
            self.pack_start(label("There is no graphics card that a VM could have."), False, False, 0)
        # Few people need these, and there can be many, so they are folded. They open by themselves when one of them is ticked already.
        self.more = Gtk.Expander(label="Other hardware: USB controllers, network cards, drives, sound")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_start=12, margin_top=6)
        for kind in sorted({d.kind for d in rest}):
            box.pack_start(label(kind, "section"), False, False, 0)
            for d in rest:
                if d.kind == kind:
                    # The address, because a computer often has several with the same name. The group shows before the click what goes together
                    self._add(d, box, f" ({d.addr}{f', group {d.group}' if d.group else ''})" + (f", {said}" if (said := vital.note(d)) else ""))
        self.more.add(box)
        if rest:
            self.pack_start(self.more, False, False, 0)
        self.along = label("")                  # which groups go as a whole, and what else comes along
        self.pack_start(self.along, False, False, 0)
        # In the order of the list, so that a group which is chosen already is completed: it may have changed since the choice was kept
        for a in chosen:
            if a in self.ticks:
                self._tick(a, True)
        self._say()

    def _add(self, d, box, more):
        if d.addr in self.has:
            box.pack_start(label(f"✓  {d.name} ({d.addr}): this VM has it already", "dim-label"), False, False, 0)
            return
        text = d.name + (f" ({self.held[d.addr]} has it now)" if d.addr in self.held else more)
        w = self.ticks[d.addr] = Gtk.CheckButton(label=text)
        w.get_child().set_line_wrap(True)       # a long name must not make the whole window wider
        w.get_child().set_xalign(0)
        w.get_style_context().add_class("framed")
        w.connect("toggled", self._toggled, d.addr)
        box.pack_start(w, False, False, 0)

    def _tick(self, addr, on):
        """Tick or untick a device and everything that has to share its place. When one leaves, the whole group leaves, because the rest could not go
        to the VM without it."""
        whole = lambda a: set(gpu.expand(self.devs, [a])[0])
        same = whole(addr) if on else {addr} | {a for a, w in self.ticks.items() if w.get_active() and whole(a) & whole(addr)}
        self.quiet = True                       # the ticks below are ours and no clicks
        for a in same & set(self.ticks) | {addr}:
            self.ticks[a].set_active(on)
        self.quiet = False

    def _toggled(self, w, addr):
        if self.quiet:
            return
        self._tick(addr, w.get_active())
        self._say()
        self.changed()

    def _say(self):
        self.along.set_text("\n".join(gpu.together(self.devs, self.chosen())))
        if any(not self.devs[a].is_gpu for a in self.chosen()):
            self.more.set_expanded(True)        # what is ticked has to be seen

    def chosen(self):
        """The ticked addresses."""
        return [a for a, w in self.ticks.items() if w.get_active()]

    def cards(self):
        """Those of them that are graphics cards."""
        return [a for a in self.chosen() if self.devs[a].is_gpu]

    def others(self):
        """And those that are not."""
        return [a for a in self.chosen() if not self.devs[a].is_gpu]

    def names(self):
        """All of them in a few words, for the overview."""
        return ", ".join(self.devs[a].name for a in self.chosen()) or "none"
