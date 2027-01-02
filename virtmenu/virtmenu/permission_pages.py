"""The page "Administrator's password" under Settings: how often virtual-virtman asks for it. permission.py does the work and explains the three ways."""
from gi.repository import Gtk

from . import in_vm, permission
from .distro import HOST
from .ui import Form, Page, button, label, row

NEVER = "never"                                 # the third way. It is not in the settings file, because the desktop's own rule is what counts
CHOICES = [(permission.OPEN, "Once, until virtual-virtman closes"), (permission.EACH, "Each time"), (NEVER, "Never again")]
# What the page says below the choice, only about the one that is chosen: (text, whether it is a warning)
ABOUT = {
    permission.OPEN: ("The first change that needs the password asks for it. After that, virtual-virtman keeps the permission until you close its window. Other programs don't get it.", False),
    permission.EACH: (f"{HOST} asks for each change, and usually remembers the password for about five minutes.", False),
    NEVER: ("This stays after a restart, for your account at this computer's own screen. It can't be limited to virtual-virtman's window: every program that you run, also a harmful one, can then use "
            "virtual-virtman's administrator part without asking you. That part changes system files, the network and disks, so such a program could take over this computer or destroy its data. The same goes "
            "for whoever uses a VM that may show virtual-virtman on its monitor. Other programs that need the administrator still ask for the password.", True)}


class PermissionPages:
    """A part of the window."""

    def page_rootpass(self):
        p = Page("Administrator's password", "Passthrough, networks, USB devices, disk images and some other things can only be changed by the administrator. Here you choose how often virtual-virtman asks for the password.")
        f = p.add_row(Form())
        now = NEVER if permission.never() else self.cfg["root_password"]
        w = f.combo("ask", "Ask for the password", CHOICES, now)
        # The wheel scrolls the page, and must not change this on its way
        w.connect("scroll-event", lambda w, _e: w.stop_emission_by_name("scroll-event"))
        about = p.add_row(label(""))

        def look(*_):
            text, warning = ABOUT.get(f["ask"], ("", False))
            about.set_text(text)
            style = about.get_style_context()
            (style.add_class if warning else style.remove_class)("caution")
        w.connect("changed", look)
        look()
        p.add_row(row(button("Save", lambda: self.save_rootpass(f["ask"]), "suggested-action"),
                      button("Give the permission back now", self.give_back_permission, tip="The next change asks for the password again")))
        if in_vm.SHOWN_IN:
            p.add_row(label("This window is on a VM's monitor. It asks each time, on this computer's own screen, unless you choose “Never again”.", "dim-label"))
        return p

    def save_rootpass(self, chosen):
        """Let the choice count at once. "Never" and the way back from it change a rule of the desktop, which only root can do."""
        def keep(_out=""):
            if chosen != NEVER:                 # "never" leaves the setting alone: it counts again where the rule does not, such as over the network
                self.cfg["root_password"] = chosen
                self.save()
                permission.keeper.on = chosen != permission.EACH and not in_vm.SHOWN_IN
                if chosen == permission.EACH:
                    permission.give_back()
            self.say("Saved")
        if (chosen == NEVER) != permission.never():
            self.root_steps("Changing when the password is asked for", [(["password", "never" if chosen == NEVER else "ask"], None)], keep)
        else:
            keep()

    def give_back_permission(self):
        permission.give_back()
        if permission.never():
            self.message("Your account is still never asked.", "To be asked again, choose another way above and press Save.", Gtk.MessageType.INFO)
        else:
            self.say("The next change asks for the password again")
