"""The page that adds something to all connected computers at once, such as their own screens over VNC. virtual-virtman need not be installed there: connect.py sends what is needed
through SSH, see connect.PIECES and ssh_there.put_part()."""
import getpass

from gi.repository import GLib

from . import connect, home_pages, reach
from .ui import Form, Page, Table, button, label, row


OUTSIDE = "vnc_port", "vnc_name", "vnc_password"        # the fields that only matter with a port for other viewers


class PiecePages:
    """A part of the window."""

    pieces_page = None                          # the parts of the page while it is open: (its table, its line of text)
    pieces_said = {}                            # {connection: what happened there last}
    pieces_look = {}                            # {connection: connect.look_parts()}
    pieces_old = frozenset()                    # the connections whose part is not the one of this virtual-virtman, see connect.older()
    pieces_ticked = None                        # the computers that are chosen, None for all
    pieces_busy = False

    def pieces_uris(self):
        return [u for u in self.cfg["connections"] if "+ssh" in u and u in self.hosts]

    def page_pieces(self):
        """Choose what to add, type one login, and every connected computer gets it."""
        p = Page("Add to all connected computers", "Adds this to the computers below in one go. virtual-virtman need not be installed on them, and nothing has to be done there: it sends what is needed through the "
                 "connection that Connect has made.")
        table = p.add_row(Table(["", "Computer", "What it has", "Status"], [], ticks={0: self.pieces_tick}, on_open=lambda u: self.go(f"there|{u}"), height=180))
        line = label("", "dim-label")
        p.add_row(row(button("Look again", self.pieces_find), line))
        f = p.add_row(Form())
        for name, piece in connect.PIECES.items():
            if name == "mesh":                  # it needs to know where to call
                home_pages.add_rows(self, f)
                continue
            f.check(name, piece.title, True, piece.what)
            if name == "screen":
                # Without a port there is nothing to ask, because the key of Connect is the login. So the rest shows only with this tick
                out = f.check("vnc_out", "Also open a port for access from outside virtual-virtman", self.cfg.get("vnc_out", False),
                              "For other VNC viewers. Without it, no port is open, and one that virtual-virtman has opened there before is closed again.")
                f.spin("vnc_port", "Port", self.cfg.get("vnc_port", reach.PORT), 1024, 65535, hint="The same on all of these computers. It must be free there. The VMs' own screens take the ports from 5900 on.")
                f.entry("vnc_name", "VNC name", self.cfg.get("vnc_name", ""), "The login for viewers such as Remmina or a phone. It becomes the same on all of these computers. virtual-virtman itself does not ask for it.")
                vnc = f.entry("vnc_password", "VNC password", "", "Whoever has it can use those computers as if they sat in front of them, so take another one than that of an account. A firewall "
                              "that is on there lets only local networks through to the port. One that is off lets everybody through who can reach the computer.", secret=True)
                out.connect("toggled", lambda _w: f.show_rows(f["vnc_out"], *OUTSIDE))
                f.show_rows(f["vnc_out"], *OUTSIDE)
        f.entry("account", "Administrator there", self.cfg.get("connect_account") or getpass.getuser(), "An account that may use sudo on them. Where it is another one, untick that computer and do it in a second round.")
        secret = f.entry("password", "Its password", "", "Used once, and not saved.", secret=True)
        go = button("Add", lambda: self.pieces_start(f, (secret, vnc)), "suggested-action")
        secret.connect("activate", lambda _e: go.clicked())
        p.add_row(row(go, button("Take off…", lambda: self.pieces_start(f, (secret, vnc), off=True), tip="Removes what is ticked above from the computers, and what virtual-virtman has put there for it")))
        self.pieces_page = table, line
        p.connect("destroy", lambda _p: self.pieces_page and self.pieces_page[0] is table and setattr(self, "pieces_page", None))
        p.after_show = [self.pieces_show, self.pieces_find]
        return p

    def pieces_show(self):
        """Bring the open page in line with what is known."""
        if not self.pieces_page:
            return
        table, line = self.pieces_page
        uris, rows = self.pieces_uris(), []
        for u in uris:
            look = self.pieces_look.get(u)
            has = ", ".join(piece.title.split(",")[0].removeprefix("Their ").capitalize() for piece in connect.PIECES.values() if look and piece.on(look))
            if look and u in self.pieces_old:
                has += ", from another version. Add replaces it"
            if look and look.get("port"):
                has += f", port {look['port']} open for other viewers"
            rows.append((("1" if self.pieces_ticked is None or u in self.pieces_ticked else "0", self.hosts[u].label, has or ("Nothing yet" if look else "Not known"), self.pieces_said.get(u, "")), u))
        table.fill(rows)
        line.set_text("" if uris else "No computer is connected yet. The button Connect does that.")

    def pieces_tick(self, uri, on):
        now = set(self.pieces_uris()) if self.pieces_ticked is None else self.pieces_ticked
        self.pieces_ticked = now | {uri} if on else now - {uri}
        self.pieces_show()

    def pieces_find(self):
        """Ask every computer what it has. In the background, and each one shows when it has answered."""
        for u in self.pieces_uris():
            def ask(u=u):
                look = connect.look_parts(connect.target_of(u))
                return look, any(connect.older(look, n) for n in connect.PIECES)

            def done(got, u=u):
                look, old = got
                self.pieces_look = {**self.pieces_look, u: look}
                self.pieces_old = self.pieces_old | {u} if old else self.pieces_old - {u}
                self.pieces_show()

            def failed(e, u=u):
                self.pieces_look = {a: b for a, b in self.pieces_look.items() if a != u}
                self.pieces_said = {**self.pieces_said, u: str(e)}
                self.pieces_show()
            self.bg(ask, done, failed=failed)

    def pieces_start(self, f, secrets, off=False):
        """The buttons Add and Take off."""
        a = f.answers()
        names = [n for n in connect.PIECES if a[n]]
        uris = [u for u in self.pieces_uris() if self.pieces_ticked is None or u in self.pieces_ticked]
        if self.pieces_busy:
            self.say("The last round is not over yet")
            return
        if not names or not uris:
            self.message("Tick what to add, and at least one computer.")
            return
        vnc = {"name": a["vnc_name"], "password": a["vnc_password"], "port": a["vnc_port"]} if a["vnc_out"] else {}
        if vnc and not off and "screen" in names and (wrong := reach.wrong_with(vnc)):
            self.message("That VNC login does not work.", wrong)
            return
        home = None if off else home_pages.chosen(self, a)
        if home is False:
            return
        if off and not self.ask("Take it off these computers?", f"{', '.join(self.hosts[u].label for u in uris)}\n\nWhoever looks at one of them now loses its screen at once, and a VM that uses a USB device from there loses it. One that calls home stops doing that. It can then only be reached from here if SSH gets through, and its line in MeshCentral stays until you remove it there. The VMs there and their "
                                "connection stay as they are.", "Take off"):
            return
        account = a["account"].strip()
        self.cfg["connect_account"] = account
        self.cfg["vnc_out"] = a["vnc_out"]
        if vnc:
            self.cfg.update(vnc_name=vnc["name"], vnc_port=vnc["port"])
        self.save()
        for w in secrets:                       # they are on their way now, and not needed on the screen any more
            w.set_text("")
        self.pieces_busy, self.pieces_said = True, {}

        def tell(uri, words, _done):
            GLib.idle_add(lambda: self.pieces_told(uri, words) and False)

        def done(wrong):
            self.pieces_busy = False
            self.pieces_said = {**self.pieces_said, **{u: str(e) for u, e in wrong.items()}}
            self.pieces_ticked = set(wrong) if wrong else None     # what is left for a second round, for example with another login
            for u in uris:                      # a screen that has said why it shows nothing may be right now
                view = self.panes.get(f"there|{u}")
                if u not in wrong and view and not view.pane:
                    view.shut()
            self.pieces_show()
            self.pieces_find()
            if wrong and self.current != "pieces":
                self.go("pieces")
            self.say(f"Done on {len(uris) - len(wrong)} of {len(uris)} computers." + (" The page says what is wrong with the others" if wrong else "" if off else " A click on a computer's line shows its screen"))
        self.bg(lambda: connect.add_to_all(uris, names, account, a["password"], tell, off, vnc, home), done, "Taking it off the computers" if off else "Adding to the connected computers",
                lambda e: (setattr(self, "pieces_busy", False), self.message("That did not work.", str(e))))

    def pieces_told(self, uri, words):
        self.pieces_said = {**self.pieces_said, uri: words}
        self.pieces_show()
