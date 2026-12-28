"""The page "Firmware and TPM" of a VM. Every VM has it in the same place with the same choices. What is special about a choice for this
VM shows only after the choice was made, and what could stop its system from starting is asked about before anything is saved."""
import xml.etree.ElementTree as ET

from gi.repository import Gtk

from . import firmware, gpu
from .details import system_of
from .ui import Options, Page, button, clear, label, row

# level: (the mark before a note, its style), as on the page of the warnings
MARKS = {"bad": ("✗  ", "bad"), "caution": ("!  ", "caution"), "good": ("✓  ", "good"), "note": ("", "dim-label")}


class FirmwarePages:
    """What a VM has before its system starts."""

    def page_firmware(self, uri, uuid):
        """BIOS, UEFI or Secure Boot, and the TPM. The choices show what the VM has now, as libvirt says it."""
        h = self.hosts[uri]
        root = h.xml(uuid)
        eleven = system_of(root)[0] == "windows11"
        p = Page("Firmware and TPM", "The firmware is what runs in the VM before its system does. The VM keeps the settings of its earlier firmware, so you can go back to it here.")
        self.next_start_note(p, uri, uuid)
        p.heading("Firmware")
        # The star is only for Windows 11, which asks for it. For any other VM the best firmware is the one that its system was installed with.
        fw = p.add_row(Options([(firmware.UEFI, "UEFI", "for current systems, best for passthrough", False),
                                (firmware.SECURE, "UEFI with Secure Boot", "Windows 11 needs it", eleven),
                                (firmware.BIOS, "BIOS", "for old systems", False)], firmware.kind(root)))
        p.heading("TPM")
        has = firmware.tpm(root)
        chips = [(firmware.TPM2, "TPM 2.0", "Windows 11 needs it", eleven), (firmware.NONE, "No TPM", "", False)]
        if has == firmware.OTHER:               # an old one, or this computer's own. It can stay, but nobody gets it here
            chips.append((firmware.OTHER, "Another TPM", "what it has now", False))
        chip = p.add_row(Options(chips, has))
        box = p.add_row(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6))
        state = dict(disks=None)                # what is on the VM's disks, once that is known

        def said():
            """The notes about what is chosen now."""
            plan = self.gpu_plans().get(uuid) if uri == gpu.URI else None

            def direct(x):
                return gpu.needs_link(ET.tostring(x, encoding="unicode"))
            return firmware.notes(root, fw.value, chip.value, state["disks"], firmware.is_windows(root), plan, direct)

        def show():
            clear(box)
            for level, text in said():
                mark, style = MARKS[level]
                box.pack_start(label(mark + text, style), False, False, 0)
            box.show_all()

        def looked(disks):
            state["disks"] = disks
            if box.get_parent():                # the person may be on another page by now
                show()

        def save():
            if (fw.value, chip.value) == (firmware.kind(root), has):
                self.say("Nothing was changed.")
                return
            if state["disks"] is None:
                self.say("Virt Menu is still looking at the VM's disks. Try again in a moment.")
                return
            if h.dom(uuid).hasManagedSaveImage(0):
                # libvirt would go on with the saved state, whose memory belongs to the old firmware
                self.message("This VM was saved while it ran.", "Run it and shut it down first, or discard the saved state on its page Power. Then change its firmware.", Gtk.MessageType.INFO)
                return
            try:                                # what is impossible is said now, and not after the questions
                firmware.change(h.xml(uuid), fw.value, chip.value, uri.endswith("/system"))
            except firmware.CannotChange as e:
                self.message("This VM can't have Secure Boot.", str(e), Gtk.MessageType.INFO)
                return
            risks = [text for level, text in said() if level == "bad"]
            if risks and not self.ask("Change it all the same?", "\n\n".join(risks), "Change it", danger=True):
                return
            self.approve_settings(uri, uuid, "Firmware and TPM", lambda r: firmware.change(r, fw.value, chip.value, uri.endswith("/system")))
        fw.picked = chip.picked = show
        p.add_row(row(button("Save", save, "suggested-action")))
        # Without an answer nothing is known, which counts as a disk that can't be read, so the person is warned
        self.bg(lambda: h.look_at_disks(uuid), looked, failed=lambda _e: looked(firmware.together([None])))
        return p
