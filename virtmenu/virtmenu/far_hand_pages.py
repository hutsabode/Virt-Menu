"""The page for adding a computer to Move Programs that has no MeshCentral agent. far_hand.py says how it works.

There are two ways on one page, and both are the same for every system: SSH, where one press does everything, and a folder that the person carries over. Once it is added, such a computer stands on the Mesh
screen of Move Programs like the others."""
import re

from gi.repository import Gtk

from . import cards, core, far, far_hand
from .debug import log
from .far_pages import bar_picture
from .ui import Form, Page, button, label, narrow, row

OVER_SSH = "The other computer needs an SSH server. The account must be root, or may use sudo. The password is used once and not kept."
BY_FOLDER = ("1. Save the folder on a stick or a share.\n2. On the other computer, open the folder and run as root:\n    sh install.sh\n    In Windows, right-click install.cmd and run it as administrator.\n"
             "3. Bring the folder back, and read the answer.")
WHAT = ("A helper is installed there, with the system's rights. Then this computer, and no other, can show its programs there. Whoever sits there only sees them, until you allow more.")
AWAY = "To take the helper away there, run as root:  virtual-virtman-helper off\nIn Windows, run remove.cmd of the folder."


class FarHandPages:
    far_hand_busy = ""                          # what is being done now. One computer at a time

    def far_hand_kit(self, replace=False):
        """What goes to the other computer: (our address list, our name, the files). Call it in the main thread, because it draws. The rest is done by the function that it returns."""
        whose, vms = self.far_whose(), self.far_vms()
        bar = bar_picture(whose)

        def make():
            at = far.addresses()
            return at, whose, far_hand.files(far.settings_for(far.Keys().make(), whose, at, bar, replace), vms)
        return make

    def far_hand_added(self, got, name, ssh, at, whose, old=""):
        """The answer of a computer is here. got: far_hand.understood(). old: the number of the computer that was to be updated, which may have a new key now. Returns its number."""
        number = far.mark(got["cert"])
        before = {k: v for k, v in self.cfg["far"].items() if k not in (old, number)}
        known = self.cfg["far"].get(number) or self.cfg["far"].get(old) or {}
        if known and not far_hand.is_by_hand(known):       # MeshCentral put this helper in, and goes on looking after it
            self.cfg["far"] = {**self.cfg["far"], number: {**known, "version": got["version"] or known.get("version", ""), "whose": whose, "at": at}}
        else:
            self.cfg["far"] = {**before, number: {**known, "name": name or got["name"] or "Computer", "sid": "", "node": far_hand.NODE + number, "cert": far.base64.b64encode(got["cert"]).decode(),
                                                  "system": got["system"], "windows": got["system"].startswith("Windows"), "version": got["version"], "whose": whose, "at": at, "first": False, "ssh": ssh}}
            if old and old != number and self.far_lines:
                self.far_lines.forget(old)
        self.save()
        self.start_lending()
        self.start_far()
        r = self.cfg["far"][number]
        self.far_said = f"The helper is on {r['name']}. It connects in a moment. Then turn on Move, and drag a program onto it."
        log.info("Move Programs: %s (%s) was added without MeshCentral, helper %s", r["name"], r["system"], r["version"])
        return number

    def far_hand_remove(self, number):
        r = self.cfg["far"][number]
        if self.ask(f"Remove {r['name']}?", f"Your windows there come back to this computer, and its helper can't connect here any more.\n\n{AWAY}", "Remove it"):
            self.cfg["far"] = {k: v for k, v in self.cfg["far"].items() if k != number}
            if self.far_lines:
                self.far_lines.forget(number)
            self.save()
            self.far_said = f"{r['name']} is removed here. {AWAY}"
            log.info("Move Programs: %s was removed. Its helper is still installed there", r["name"])

    def page_farhand(self, old=""):
        """old: the number of a computer whose helper gets a newer version or other settings."""
        r = self.cfg["far"].get(old, {})
        was = r.get("ssh") or {}
        p = Page(f"Update the helper on {r['name']}" if r else "Add a computer without Mesh", "" if r else WHAT)
        f = Form()
        f.entry("name", "Name", r.get("name", ""), "As you want to call it. Empty: its own name")
        said = label("", no_show_all=True, selectable=True)

        def tell(text):
            if said.get_parent():               # the page may have been left meanwhile
                said.set_text(text)
                said.set_visible(bool(text))

        def done(got):
            at, whose, answer, ssh = got
            self.far_hand_busy = ""
            try:
                self.far_hand_added(answer, f["name"].strip(), ssh, at, whose, old)
            finally:
                if (self.current or "").split("|")[0] == "farhand":
                    self.go("far")              # where it stands now, and where a program can go to it

        def connect(replace=False):
            if self.far_hand_busy:
                tell(self.far_hand_busy)
                return
            a = f.answers()
            address, account, password, port = a["address"].strip(), a["account"].strip(), a["password"], a["port"]
            if not re.fullmatch(r"[\w.:%-]+", address) or address.startswith("-") or not account or account.startswith("-"):       # neither may look like an option of ssh
                tell("Type the address of the other computer and the account there.")
                return
            self.far_hand_busy = f"{address} is being connected. NetBSD takes some minutes the first time, because it fetches the Linux libraries."
            tell(self.far_hand_busy)
            make = self.far_hand_kit(replace)

            def work():
                at, whose, kit = make()
                return at, whose, far_hand.over_ssh(address, account, password, port, kit, replace), {"address": address, "account": account, "port": port}

            def failed(e):
                self.far_hand_busy = ""
                log.info("Move Programs: %s was not added over SSH: %s", address, e)
                if isinstance(e, far_hand.Taken) and not replace and self.ask(f"{address} belongs to {e.name} already.", f"It shows the programs of {e.name}'s computer, and can do that for one computer "
                                                                              "only. If you take it over, theirs can't show anything there any more.", "Take it over", danger=True):
                    connect(True)
                    return
                tell(str(e))
            self.bg(work, done, failed=failed)

        def save():
            folder = cards.choose_path("Where shall the folder go?", self, "Save it here")
            if not folder:
                return
            make = self.far_hand_kit()
            self.bg(lambda: far_hand.save(folder, make()[2]), lambda at: tell(f"Saved: {at}"), failed=lambda e: tell(f"The folder can't be saved: {e}"))

        def read():
            path = cards.choose_path("The file answer-… in the folder", self, "Read it", Gtk.FileChooserAction.OPEN)
            if not path:
                return
            try:
                with open(path, encoding="utf-8", errors="replace") as file:
                    answer = far_hand.understood(file.read(1 << 16))
            except far_hand.Taken as e:
                tell(f"It belongs to {e.name} already. To take it over, run there:  sh install.sh replace\nIn Windows, run remove.cmd first.")
            except (OSError, core.HostError) as e:
                tell(str(e))
            else:
                done((far.addresses(), self.far_whose(), answer, was))
        f.entry("address", "Address", was.get("address", ""), "Its name or number on the network")
        f.entry("account", "Account there", was.get("account", "root"))
        f.entry("password", "Password", "", "Empty: this computer's SSH key", secret=True).connect("activate", lambda _w: connect())
        f.spin("port", "SSH port", was.get("port", 22), 1, 65535)
        p.add_row(f)
        p.add_row(said)
        p.heading("Over SSH")
        p.add_row(label(OVER_SSH))
        p.add_row(narrow(row(button("Update it" if r else "Connect", connect, "suggested-action"))))
        p.heading("With a folder")
        p.add_row(label(BY_FOLDER))
        p.add_row(narrow(row(button("Save the folder", save), button("Read the answer", read))))
        p.add_row(narrow(row(button("Debug report", self.open_debug, tip="Collect what matters when something does not work"))))
        if self.far_hand_busy:
            tell(self.far_hand_busy)
        return p
