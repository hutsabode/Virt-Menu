"""The page that lets this computer's mouse and keyboard cross over to a VM."""
import xml.etree.ElementTree as ET

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

from . import __version__, gpu, share, virtual_screen  # noqa: E402
from .distro import HOST  # noqa: E402
from .names import ADD_HELPER  # noqa: E402
from .ui import Page, button, label, row  # noqa: E402

HOW = (f"•  Push the pointer against the edge of {HOST}'s screens where the VM is in the grid. It comes out on the VM's monitor, and the keyboard goes with it. From there "
       "it goes back, or on to the next screen in the grid.\n"
       "•  Scroll Lock keeps the mouse in the VM, for games. Press it again to let go.\n"
       "•  While a VM is in full screen, the edges of all your monitors stay closed, so that F11 and all other keys stay with the VM. Press F11 first to go to another screen of the grid. Only monitors that you put in place under Arrange the screens of all VMs can be reached in full screen, too. The corners of the screens always stay closed, so that you can reach the buttons of a large window.\n"
       f"•  Super+Shift+Escape always brings the mouse back to {HOST}. If a VM hangs, it comes back by itself after about three seconds.\n"
       f"•  {HOST} asks at every start if virtual-virtman may do this. Turn on the switch in that window, then click Share. On the page with the grid, turn on Start without {HOST}'s question, and it does not ask.\n"
       "•  Quit Deskflow, Input Leap or Synergy on both sides, so that two programs don't fight over the mouse.")


def state_text(status, uuid, name, on):
    """(kind of line, text) for what the program in the background says about one VM."""
    size, state = (status.get("vms") or {}).get(uuid), status.get("state")
    if not status:
        return "caution", f"!  The program in the background does not run. {ADD_HELPER} starts it again."
    if state == "refused":
        return "caution", f"!  {HOST} was told not to share the mouse and keyboard. Click Ask again, turn on the switch in {HOST}'s window and click Share."
    if state == "broken":
        return "bad", f"✗  {HOST} does not hand over the mouse: " + (status.get("trouble") or "no reason was given")
    if not on:
        return "", f"Starts to work when {name} is on."
    if not size:
        return "caution", f"!  Waiting for the helper in {name}. It answers soon after the VM's desktop is up."
    if state in ("starting", "waiting"):        # nothing to click: the question is switched off, or did not come up yet
        return "caution", f"!  Connecting to {HOST}'s desktop."
    if state != "ready":
        return "caution", f"!  {HOST} asks for your permission now. Turn on the switch in its window, then click Share."
    if status.get("inside") == uuid:
        return "good", f"✓  The mouse is in {name} now" + (", locked with Scroll Lock." if status.get("locked") else ".")
    return "good", f"✓  Ready. {name} has {size[0]} x {size[1]} pixels."


class SharePages:
    """The mouse and keyboard of one VM. It writes the settings, and share_agent.py acts on them."""
    def page_share(self, uri, uuid):
        """Shows whether the VM has the mouse connection and how it goes at the moment. The places of all screens are on the page Mouse and keyboard for all. Setting up needs
        root, for the VM's extra network card and the helper in its disk, so it asks first."""
        v = self.vm(uri, uuid)
        p = Page("Mouse and keyboard", f"Use this computer's mouse and keyboard on the VM's own monitor, as if it stood next to {HOST}'s. virtual-virtman's own helper does the work of Deskflow.")
        if not v or uri != gpu.URI:
            p.add_row(label("This works only for VMs on this computer."))
            return p
        name, on = v["name"], v["state"] != "shut off"
        config, xml = share.load(), self.hosts[uri].dom(uuid).XMLDesc(3)
        mine, address = config["vms"].get(uuid), share.address_in(xml)
        done = bool(mine and address == mine["address"])
        if config["off"]:                       # what the program in the background says about the VM would only confuse then, as it does not run
            self.off_rows(p)
        elif done:
            line = p.add_row(label(""))
            again = p.add_row(row(button("Ask again", self.ask_desktop_again, "suggested-action")))
            again.set_no_show_all(True)

            def look():
                status = share.running()
                kind, text = state_text(status, uuid, name, on)
                if line.get_text() != text:
                    line.set_text(text)
                    for c in ("good", "caution", "bad"):
                        (line.get_style_context().add_class if c == kind else line.get_style_context().remove_class)(c)
                if status.get("state") in ("refused", "broken"):
                    again.show()
                    again.get_children()[0].show()
                else:
                    again.hide()
                return True
            look()
            self.every(1, look)
        elif mine and not address:
            p.add_row(label(f"!  {name} lost the network card that brings it the mouse. Click {ADD_HELPER}.", "caution"))
        # One grid holds the screens of all VMs and computers, so it has one page. Its node names this VM, which is then marked in the grid.
        p.add_row(row(button("Open the grid", lambda: self.go(f"others|{uuid}")), label(
            f"Drag {name} there to where its monitor stands. The switch for copied text and the setup for Deskflow and Barrier are there, too." if mine else
            "All VMs and computers are there. If this VM runs the program Deskflow or Barrier itself, set it up there."), spacing=14))
        root = ET.fromstring(xml)
        if virtual_screen.state(root) == virtual_screen.ON and self.vm_gpus(uri, uuid):
            p.add_row(label(virtual_screen.two_monitors(root), "caution"))

        def save():
            self.helper_added(uuid, name)

        def set_up():
            if gpu.link_way() != "6d" and gpu.no_link(xml):
                self.message("This VM cannot share the mouse", gpu.INNER_SHARE)
                return
            self.add_helper(uri, uuid)          # the same as everywhere else

        def give_square():
            """The card is there, so only the grid does not know the VM. This needs no password and changes nothing in the VM."""
            save()
            if not self.show_in_grid(uuid):
                self.go(f"share|{uri}|{uuid}")

        if address and not done:
            p.add_row(label(f"!  {name} is not in the grid yet, so the mouse cannot go there. It has the network card for this already.", "caution"))
            p.add_row(row(button(f"Put {name} in the grid", give_square, "suggested-action")))
        if done:
            p.add_row(row(button(ADD_HELPER, set_up), button("Turn off", lambda: self.share_off(uri, uuid))))
        else:
            p.add_row(row(button(ADD_HELPER, set_up, "suggested-action")))
            if uuid in gpu.load_shares() and not mine:
                p.add_row(label("The VM still has the network card for this. All Shot and the picture of the VM's graphics card can use it too.", "dim-label"))
                p.add_row(row(button("Take the card out", lambda: self.root_steps(
                    "Taking the card out", [(["share-off", uuid], None)], lambda _out: self.go(f"share|{uri}|{uuid}")))))
        p.heading("Using it")
        p.add_row(label(HOW))
        return p

    def connect_vm(self, uri, uuid, then=lambda _connected: None, more=""):
        """Give a VM only its card on the private network, and leave the helper in it alone. then(whether it is connected now) comes at the end, but not after an error, which
        root_steps() has shown already. more: what it is needed for, in a sentence of its own.

        The helper can also come from the Deskflow CD, and nothing made this card then. Move Programs and the mouse need it: both go over this network."""
        name, xml = self.vm(uri, uuid)["name"], self.hosts[uri].xml(uuid)
        if gpu.link_way() != "6d" and gpu.no_link(xml):
            self.message(f"{name} can't be connected", gpu.INNER_SHARE)
            then(False)
            return
        if not self.ask(f"Connect {name} to this computer?", (more + " " if more else "") + gpu.CARD_WORDS, "Connect"):
            then(False)
            return

        def made(out):
            if hasattr(self, "wall_addresses"):
                self.wall_addresses.pop(uuid, None)     # the old answer, that it has none, would count for some seconds more
            if "RESTART" not in out.split():
                then(True)
            elif self.ask(f"Restart {name} now?", f"The card couldn't go into {name} while it runs, so it has to be off once. It is shut down and started again. Save your work in it first.", "Restart it"):
                self.finish_picture(uri, uuid, False, "start it again")
            else:
                self.message("Not finished yet", f"It works after {name} was shut down fully and started again.", Gtk.MessageType.INFO)
        self.root_steps(f"Connecting {name}", [(["share", uuid], None)], made)

    def ask_desktop_again(self):
        config = share.load()
        config["asked"] += 1
        share.save(config)
        share.keep_running(__version__)

    def share_off(self, uri, uuid):
        """Stop sharing with this VM. Its network card and helper stay, since the picture may use them too."""
        share.take_out(uuid, __version__)
        self.go(f"share|{uri}|{uuid}")
