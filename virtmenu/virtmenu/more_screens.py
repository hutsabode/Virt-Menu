"""One more screen for a VM, added by hand.

A VM has as many screens as its graphics cards have monitors, and one virtual screen, which its desktop leaves alone while the card has a monitor. So a VM whose card has one cable
offers only one screen to put on the monitors under "Arrange". More can be had without a cable: first the virtual screen, which only has to join the desktop, and then
further virtual graphics cards. Each of those brings one more screen, for Windows and Linux alike, and the helper sends it like any other."""
import time
import xml.etree.ElementTree as ET

from gi.repository import GLib, Gtk

from . import display, gpu, virtual_screen
from .debug import log
from .names import ADD_HELPER
from .picture_memory import HEADS

WAIT = 25                                       # seconds for the VM's display to open, and the helper in it to answer


def _model(video):
    model = video.find("model")
    return "" if model is None else model.get("type")


def virtual(root):
    """How many virtual screens a definition has."""
    return sum(_model(v) != "none" for v in root.findall("devices/video"))


def add(root):
    """One more virtual screen. A VM whose virtual screen was turned off gets that one back first, because it carries the picture while the VM starts."""
    if virtual_screen.state(root) != virtual_screen.ON:
        virtual_screen.change(root, virtual_screen.ON)
        return
    # Always this model: it is the one that may stand beside others in every kind of machine. Windows needs its driver, which the VM has when its first one is like this
    ET.SubElement(ET.SubElement(root.find("devices"), "video"), "model", type=display.VIRTIO, heads="1")


class MoreScreens:
    """The button on the page with the drawn monitors."""

    def add_screen(self, uri, uuid):
        """Whatever is the next step for this VM. Everything can be tried. What may not work is said before."""
        name, root = self.vm(uri, uuid)["name"], self.hosts[uri].xml(uuid)
        if not self.sends_main(uri, uuid) and not self.ask(
                f"Add a screen to {name} without Direct Access?", f"{name} gets the screen, but virtual-virtman can show only the first one over SPICE and VNC. For more of them, the VM needs its "
                "own graphics card and Direct Access.", "Add it anyway"):
            return
        if self.vm_gpus(uri, uuid) and virtual_screen.state(root) == virtual_screen.ON and uuid not in self.cfg.get("both_screens", []):
            self.use_virtual_too(uri, uuid)
            return
        if virtual(root) >= HEADS - 1:
            self.message(f"{name} has all the screens that virtual-virtman can show.", f"The helper sends up to {HEADS}. You can still add video cards under Display and sound.", Gtk.MessageType.INFO)
            return

        def saved(*_):
            self.cfg["both_screens"] = [*(u for u in self.cfg.get("both_screens", []) if u != uuid), uuid]      # or the helper would take it off the desktop again
            self.save()
            log.info("%s gets one more virtual screen", name)
            if self.vm(uri, uuid)["state"] not in ("running", "paused"):
                self.say(f"{name} has one more screen from its next start")
            elif self.ask(f"Restart {name} now?", f"The new screen is there after {name} was off once. It is shut down and started again. Save your work in it first.", "Restart it"):
                self.start_afresh(uri, uuid)
            else:
                self.say(f"{name} has one more screen after it was shut down and started again")
        self.approve_settings(uri, uuid, f"One more screen for {name}", add, saved)

    def join(self, uuid):
        """Tell the helper to bring the virtual screen onto the desktop, when it can be told. Returns whether it was."""
        view = self.panes.get(f"gpuview|{gpu.URI}|{uuid}")
        pane = view and view.pane
        if not (pane and hasattr(pane, "use_virtual") and pane.monitors[0] and pane.memory.can_only()):
            return False
        view.use_virtual(True)                  # it says so itself when the screen doesn't come
        self.say(f"{self.vm(gpu.URI, uuid)['name']} gets its virtual screen as one more. It appears in a few seconds")
        return True

    def join_later(self):
        """For VMs that were off when the person chose it. Windows remembers which screens it used, so the setting alone would not bring the screen back."""
        if not isinstance(self.data.get(gpu.URI), dict):    # the list of VMs isn't here yet, and without it every VM looks like one that was deleted
            return not self.closed
        for uuid in list(self.cfg["joins"]):
            if not self.vm(gpu.URI, uuid) or self.join(uuid):
                self.cfg["joins"] = [u for u in self.cfg["joins"] if u != uuid]
                self.save()
        return not self.closed

    def use_virtual_too(self, uri, uuid):
        """The virtual screen that the VM has already joins its desktop, at once and without a restart. Only the display in Direct Access can tell that to the helper, so it is opened."""
        name, until = self.vm(uri, uuid)["name"], time.monotonic() + WAIT
        self.cfg["both_screens"] = [*self.cfg.get("both_screens", []), uuid]
        self.save()
        if self.vm(uri, uuid)["state"] != "running":
            self.cfg["joins"] = [*(u for u in self.cfg["joins"] if u != uuid), uuid]
            self.save()
            self.say(f"{name} uses its virtual screen as one more when its screen is opened after the next start")
            return
        node = f"gpuview|{uri}|{uuid}"
        if not (self.panes.get(node) and self.panes[node].pane):
            self.go(f"screen|{uri}|{uuid}")

        def look():
            if self.join(uuid):
                return False
            if self.closed or time.monotonic() > until:
                if not self.closed:
                    self.message(f"The new screen of {name} did not come yet.", f"The helper in the VM did not answer over Direct Access. Open the VM's screen with Direct Access. If that shows no "
                                 f"picture, press {ADD_HELPER} below it.", Gtk.MessageType.INFO)
                return False
            return True
        GLib.timeout_add(500, look)
