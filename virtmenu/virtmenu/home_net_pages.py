"""The page that lets Windows computers call home, see home_net.py. It makes the file for WireGuard on Windows, says what to do with it there, and puts the computer into the list,
where a click opens its desktop over RDP. Such a computer is an ordinary saved remote desktop, so its login and its settings are where those of all others are."""
import json
import os

from gi.repository import Gtk

from . import home_net, keep_secret
from .cards import file_card, yes_or_cancel
from .distro import HOST
from .ui import Form, Page, Table, button, label, row

STEPS = f"""1. Install WireGuard from {home_net.SITE}  Take it from there only, where its makers offer the signed program.
2. Copy the file that you have saved here to that computer. In WireGuard, press Import tunnel(s) from file, choose it, and press Activate. From then on WireGuard connects by itself whenever Windows starts.
3. In Windows, open Settings > System > Remote Desktop and turn it on. Windows Home does not have it: there you need Windows Pro.
4. The account that you log in with there needs a password. A PIN is not enough.
5. Delete the file on both computers. Whoever has it can take that computer's place in the tunnel."""
# Said before the button is pressed, because virtual-virtman never opens a port without a word
OPENS = "Adding a computer opens this port in this computer's own firewall, if one is on. Removing the last one closes it again. "
ROUTER = ("Your router has to pass this port on to this computer, as UDP. Look in the router for port forwarding. Without that, no call from outside arrives. Nobody can use the open port without a file "
          "from here, and WireGuard does not answer strangers at all.")
SILENT = ("Windows' firewall can treat the tunnel as a public network. Then open Windows Security > Firewall & network protection > Allow an app through firewall there, and tick Remote Desktop for Public as well.")


def ago(seconds):
    return f"{seconds} seconds" if seconds < 120 else f"{seconds // 60} minutes" if seconds < 7200 else f"{seconds // 3600} hours"


class HomeNetPages:
    """A part of the window."""

    home_said = {}                              # {address: what the last look at that computer has shown}
    home_table = None                           # the table while the page is open

    def page_winhome(self):
        p = Page("Windows computers that call home", "Reach a Windows computer from anywhere, without opening a port at its end. It calls this computer through WireGuard, and its desktop shows here over RDP, "
                 "Windows' own Remote Desktop. Nothing of virtual-virtman runs there, only WireGuard's own signed program.")
        pcs = self.cfg.get("home_pcs", [])
        if pcs:
            table = p.add_row(Table(["Computer", "Address in the tunnel", "Status"], [], on_open=self.home_open, height=140))
            self.home_table = table
            p.connect("destroy", lambda _p: self.home_table is table and setattr(self, "home_table", None))
            self.home_show()
            chosen = lambda: table.selected or pcs[0]["address"]
            p.add_row(row(button("Open its desktop", lambda: self.home_open(chosen()), "suggested-action"), button("Has it called?", lambda: self.home_check(chosen())), button("Remove…", lambda: self.home_remove(chosen()))))
        p.add_row(label("Add a Windows computer", "heading"))
        f = p.add_row(Form())
        f.entry("name", "Its name", "", "As it shall stand in the list.")
        f.entry("host", "This computer's address on the internet", self.cfg.get("home_host", ""), "A name that leads to your router, such as the one of your web server, or the router's own address. If that address changes "
                "from time to time, take a name. It has to reach your router directly: a name behind a service such as Cloudflare's proxy does not work.")
        f.spin("port", "Port (UDP)", self.cfg.get("home_port", home_net.PORT), 1, 65535, hint=OPENS + ROUTER)
        go = button("Add it and save its file…", lambda: self.home_add(f), "suggested-action")
        go.set_halign(Gtk.Align.START)
        p.add_row(go)
        p.add_row(label("On the Windows computer", "heading"))
        p.add_row(label(STEPS))
        return p

    def home_show(self):
        if self.home_table:
            self.home_table.fill([((c["name"], c["address"], self.home_said.get(c["address"], "")), c["address"]) for c in self.cfg.get("home_pcs", ())])

    def home_add(self, f):
        """Make its keys, let its public one in as root, and save the file with the secret one."""
        a = f.answers()
        name, host, port = a["name"].strip(), a["host"].strip(), a["port"]
        if not name or not home_net.is_name(host):
            self.message("Type a name for the Windows computer, and this computer's address on the internet.", "Only the name or the number of the address, without https:// and without a port.")
            return
        pcs = self.cfg.get("home_pcs", [])
        if pcs and port != self.cfg.get("home_port") and not self.ask("Change the port for all of them?", "The files of the other Windows computers name the old port, so they can't call any more until you change it there, in "
                                                                      "WireGuard under Edit, at Endpoint.", "Change it"):
            return
        try:
            secret, public = home_net.new_keys()
        except home_net.Fault as e:
            self.message("That did not work.", str(e))
            return

        def done(out):
            made = home_net.told(out)
            self.cfg.update(home_host=host, home_port=port, home_pcs=[*pcs, {"name": name, "address": made["address"]}])
            self.cfg["remotes"].append({"type": "rdp", "host": made["address"], "port": home_net.RDP, "user": "", "domain": "", "trust": False, "name": name, "remember": False, "in_list": True})
            self.save()
            self.rebuild_tree()
            self.go("winhome")
            self.home_save(home_net.windows_file(secret, made, host), name, made["address"])
        self.root_steps(f"Letting {name} call home", [(["home-net", "add"], json.dumps({"name": name, "key": public, "port": port}).encode())], done)

    def home_save(self, text, name, address):
        """Write the file where the person wants it, and only for them to read. It exists nowhere else, so without it the computer has to be added again."""
        while True:
            dlg = file_card(f"Save the file for {name}", self, Gtk.FileChooserAction.SAVE)
            yes_or_cancel(dlg, "Save")
            dlg.set_current_name(home_net.file_name(name))
            dlg.set_do_overwrite_confirmation(True)
            path = dlg.get_filename() if dlg.run() == Gtk.ResponseType.OK else ""
            dlg.destroy()
            if not path:
                if self.ask("Go on without the file?", f"{name} can't call without it, and it can't be made again. You would have to remove {name} here and add it once more.", "Go on without it"):
                    return
                continue
            try:
                with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="ascii", newline="") as out:
                    os.fchmod(out.fileno(), 0o600)      # it may have been there before, with other rights
                    out.write(text)
            except OSError as e:
                self.message("The file could not be saved.", str(e))
                continue
            self.home_said = {**self.home_said, address: "Its file is saved"}
            self.home_show()
            self.say("Saved. The steps for the Windows computer are below on this page")
            return

    def home_at(self, address):
        """(its name, the number of its saved remote desktop or None)."""
        name = next((c["name"] for c in self.cfg.get("home_pcs", ()) if c["address"] == address), address)
        return name, next((i for i, r in enumerate(self.cfg["remotes"]) if r["host"] == address), None)

    def home_open(self, address):
        name, i = self.home_at(address)
        if i is None:                           # the person has removed it under Saved Remotes
            self.cfg["remotes"].append({"type": "rdp", "host": address, "port": home_net.RDP, "user": "", "domain": "", "trust": False, "name": name, "remember": False, "in_list": True})
            self.save()
            i = len(self.cfg["remotes"]) - 1
        if not self.cfg["remotes"][i].get("user"):       # the login is missing, and its settings ask for it
            self.go(f"remoteset|{i}")
            self.say(f"Type the login of {name} once, then press Connect")
            return
        self.own_open(i)

    def home_check(self, address):
        """First without root: whether its Remote Desktop answers. Only if not, ask WireGuard whether it has called at all, because that needs the password."""
        name, _i = self.home_at(address)

        def tell(words, more=""):
            self.home_said = {**self.home_said, address: words}
            self.home_show()
            if more:
                self.message(f"{name}: {words}", more)

        def called(out):
            when = (home_net.told(out) or {}).get(address)
            if when is None:
                tell("It has not called yet", f"Is WireGuard active there? If it is, the call does not arrive here.\n\n{ROUTER}")
            elif when > 180:                    # an active tunnel renews its keys at least every two minutes
                tell(f"Its last call was {ago(when)} ago", "It is off or asleep now, or has no internet.")
            else:
                tell("It calls, but Remote Desktop does not answer", f"Is Remote Desktop turned on there? {SILENT}")

        def looked(how):
            if how == "yes":
                tell("Connected, and Remote Desktop answers")
            else:
                self.root_steps(f"Looking whether {name} has called", [(["home-net", "show"], b"")], called)
        self.bg(lambda: home_net.answers(address), looked, f"Looking for {name}")

    def home_remove(self, address):
        name, i = self.home_at(address)
        pcs = [c for c in self.cfg.get("home_pcs", []) if c["address"] != address]
        if not self.ask(f"Remove {name}?", "Its file stops working at once, and its line here goes. " + ("" if pcs else f"It is the last one, so {HOST} also closes the port. ") +
                        "On the Windows computer you can remove the tunnel in WireGuard, or WireGuard itself.", "Remove"):
            return

        def done(_out):
            self.cfg["home_pcs"] = pcs
            if i is not None:
                for n in [n for n in self.panes if n.startswith("remote|")]:       # all of them, because their numbers shift
                    self.panes[n].shut()
                r = self.cfg["remotes"].pop(i)
                self.bg(lambda: keep_secret.forget(self.own_key(r)), lambda _r: None)
            self.pointed = None
            self.save()
            self.rebuild_tree()
            self.go("winhome")
        self.root_steps(f"Removing {name}", [(["home-net", "remove", address], b"")], done)
