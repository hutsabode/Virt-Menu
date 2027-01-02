"""The list of MeshCentral computers: signing in to a server, the page of each computer, and which ones the Pause key stops at.

The settings keep for each server what is no secret: its address, the fingerprint of a certificate that the person accepted, and the choices on its
page. The name and password that virtual-virtman signs in with are in the desktop's keyring, see keep_secret.py, and never in the settings or the log.

A page of a computer is called mesh|<server>|<computer>. The server's part is a made-up number that stays, so that removing one server does not
make the others change their names."""
import json
import secrets
import time
import urllib.parse

from gi.repository import Gdk, GLib, Gtk

from . import distro, flip, keep_secret, mesh_list, mesh_setup, notebook
from .cards import ask_card
from .debug import log
from .share_options_pages import note, only_when
from .screens import shut_screens
from .ui import Form, Page, Table, button, label, row

try:
    from . import mesh, mesh_pane
except ImportError as e:                        # python3-websocket is missing, for example when the package was put in by force
    log.warning("MeshCentral is not available: %s", e)
    mesh = None

ON, OFF = "media-playback-start-symbolic", "media-playback-stop-symbolic"      # as for VMs, so that a computer that is on is green as well
UP = "go-previous-symbolic"                    # the row that leads out of a server or a group
NEXT_STOPS = "Stops of the Next key"            # which computers of a group the key for the next VM goes to, see page_meshgroup()
MISSING = f"virtual-virtman needs the package {distro.package('python3-websocket')} for this. Put it in with: {distro.how_to_install('python3-websocket')}"
SPEEDS = [(100, "Up to 10 pictures a second, for a slow connection"), (50, "Up to 20 pictures a second"), (33, "Up to 30 pictures a second"), (16, "Up to 60 pictures a second, for your own network")]
DEFAULTS = {"quality": 60, "pause": 50, "by_number": False, "skip": [], "auto": True}


def ask_code(app, sent):
    """The code of the second step, or None. sent: the server's word about a code that it sent, if it did."""
    dlg = ask_card("Two-step sign-in", app)
    dlg.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Sign in", Gtk.ResponseType.OK)
    dlg.set_default_response(Gtk.ResponseType.OK)
    code, box = Gtk.Entry(activates_default=True, width_chars=16, halign=Gtk.Align.START), dlg.get_content_area()
    box.set_spacing(10)
    box.add(label(sent or "Type the code that your authenticator app shows for MeshCentral now."))
    box.add(code)
    dlg.show_all()
    code.grab_focus()
    out = code.get_text().replace(" ", "") if dlg.run() == Gtk.ResponseType.OK else None
    dlg.destroy()
    return out or None


def mesh_row(place):
    """The id of the row that leads to a place, see mesh_list.py. A name of a group can have any sign in it, so it stands last."""
    return "|".join(("meshin", *place))


def mesh_place(row):
    return tuple(row.split("|", 2)[1:])


class MeshPages:
    """The part of the main window that has to do with MeshCentral."""
    mesh_shown = (None,) * 5                    # what the open page of a computer was made for, see mesh_state()
    mesh_typed = {}                             # what the form for a new server starts with, once
    mesh_servers = {}                           # number of a server in the settings -> its mesh.Server, while there is a sign-in for it
    mesh_off = frozenset()                      # numbers of the servers that the person has disconnected, see mesh_switch()

    # -- the connections ---------------------------------------------------

    def start_mesh(self):
        """Connect to every server that was set up, to all of them at once, except those that the person wants to connect to by hand. The keyring may be locked
        and wait for a password, so it is asked in the background."""
        self.mesh_servers, self.mesh_secrets = {}, {}
        self.mesh_off = {s["id"] for s in self.cfg["mesh"] if not s.get("auto", True)}     # not connected because the person wants it so
        if mesh:
            for s in self.cfg["mesh"]:
                if s["id"] not in self.mesh_off:
                    self.connect_mesh(s)

    def connect_mesh(self, s):
        """s: the server's settings. Its name and password come from this session's memory, or from the keyring."""
        def got(kept):
            if s not in self.cfg["mesh"] or s["id"] in self.mesh_off:      # removed or disconnected meanwhile
                return
            old = self.mesh_servers.pop(s["id"], None)
            if old:
                old.close()
            if kept:
                who = json.loads(kept)
                self.mesh_servers[s["id"]] = mesh.Server(s["url"], who.get("key", ""), s.get("mark", ""), who["user"], who["password"],
                                                         lambda: GLib.idle_add(self.mesh_news, s["id"])).start()
            self.mesh_news(s["id"])
        self.bg(lambda: self.mesh_secrets.get(s["id"]) or keep_secret.find("mesh:" + s["id"]), got)

    def mesh_switch(self, s, on):
        """The buttons Connect and Disconnect of one server. The others go on as they are."""
        if on:
            self.mesh_off.discard(s["id"])
            self.connect_mesh(s)
            self.go("meshes")                   # which says how it goes
            return
        self.mesh_off.add(s["id"])
        self.end_mesh(s)
        self.mesh_news(s["id"])
        self.go(f"meshserver|{s['id']}")        # has the button Connect now

    def retry_mesh(self):
        """The person looks at the list, so a server that is waiting for its next try is tried now, and so is one whose sign-in the keyring did not give, for
        example because it was still locked."""
        for s in self.cfg["mesh"] if mesh else ():
            if s["id"] not in self.mesh_servers and s["id"] not in self.mesh_off:
                self.connect_mesh(s)
        for server in self.mesh_servers.values():
            if not server.connected and not server.refused:
                server.again()

    def stop_mesh(self):
        for server in self.mesh_servers.values():
            server.close()

    def mesh_news(self, sid):
        """Computers came or went, or the connection did. The menu follows, and so does an open page that is about it."""
        if self.naming is not None:             # a title is being typed in the list, which must not change now, see App.take()
            GLib.timeout_add(1000, self.mesh_news, sid)
            return False
        server, s = self.mesh_servers.get(sid), self.mesh_settings(sid)
        if s and server and server.account and s.get("account") != server.account:
            s["account"] = server.account       # kept, so that signing in again finds this entry, also when its sign-in is no longer valid
            self.save()
        self.join_mesh()
        self.rebuild_tree()
        kind, *args = self.current.split("|")
        if kind == "mesh" and args[0] == sid:
            now, shown, view = self.mesh_state(*args), self.mesh_shown, self.panes.get(self.current)
            self.mesh_shown = now
            # It came on, so its screen opens by itself, also after a restart that was asked for here. Or the page says something else now. A
            # display that ended while the computer stayed on is left alone: it may have ended because the person there wanted that.
            if now != shown and (not view or not view.pane and now[2] and not shown[2]):
                self.go(self.current)
        elif kind == "meshes":
            self.go(self.current)
        return False

    def join_mesh(self):
        """Make one entry of two that are the same account on the same server. Until version 1.45, connecting to a server a second time made a second entry, and
        all its computers stood in the list twice and were two stops each on the way through the screens. Two accounts on one server stay apart, since
        each can have computers of its own."""
        works = lambda s: bool((server := self.mesh_servers.get(s["id"])) and server.connected and server.account)
        for s in list(self.cfg["mesh"]):
            server = self.mesh_servers.get(s["id"])
            # One from before 1.46 whose sign-in is refused. Whose it was can't be known any more, but nothing can be done with it, and another one works.
            if server and server.refused and not s.get("account") and any(x is not s and x["url"] == s["url"] and works(x) for x in self.cfg["mesh"]):
                log.info("MeshCentral: an entry that the server refuses goes, because another one for the same server works")
                self.forget_mesh(s)
        first = {}
        for s in list(self.cfg["mesh"]):
            server = self.mesh_servers.get(s["id"])
            if not s.get("account") or not (works(s) or server and server.refused):
                continue                        # who it is has to be sure, and that it is not just connecting
            one = first.setdefault((s["url"], s["account"]), s)
            if one is s:
                continue
            # Keep one that works, and rather the one whose page is open, so that nothing closes under the person's hands. The choices are the older one's.
            keep = max((one, s), key=lambda x: (works(x), self.current.split("|")[1:2] == [x["id"]]))
            drop = s if keep is one else one
            # A computer that has its tick in one of the two stays a stop: people take one away because it came twice.
            choices = {**{k: one[k] for k in ("name", "quality", "pause", "by_number") if k in one}, "skip": [c for c in one.get("skip", ()) if c in s.get("skip", ())]}
            if keep is s:                       # in the older one's place in the list
                self.cfg["mesh"].remove(s)
                self.cfg["mesh"].insert(self.cfg["mesh"].index(one), s)
            keep.update(choices)
            first[(s["url"], s["account"])] = keep
            log.info("MeshCentral: two entries were the same account on the same server. Now there is one")
            self.forget_mesh(drop)

    def mesh_settings(self, sid):
        return next((s for s in self.cfg["mesh"] if s["id"] == sid), None)

    def mesh_computer(self, sid, node):
        server = self.mesh_servers.get(sid)
        return server and server.computer(node)

    @staticmethod
    def mesh_says(server, off=False):
        """Why the computers of a server are not there. off: the person disconnected it."""
        return "Disconnected." if off else "virtual-virtman is not signed in to this server." if not server else server.problem or "Connecting…"

    def mesh_state(self, sid, node):
        """What the page of a computer depends on."""
        c, server = self.mesh_computer(sid, node), self.mesh_servers.get(sid)
        return (c and c.name, c and c.on, c and c.shows, server and server.connected, server and server.problem)

    # -- the menu, and the way through the screens ---------------------------

    def mesh_links(self):
        """What there is about MeshCentral as a whole, for the column beside the list: [(id, label, icon)]. It is not in the list, so that the list has nothing
        but computers."""
        yield "meshes", "MeshCentral", "network-workgroup-symbolic"
        yield "session", "Choose a client", ""  # a session has this row at its top instead, see session_column()
        yield "newmesh", "Connect to another server" if self.cfg["mesh"] else "Connect to a server", ""
        for s in self.cfg["mesh"]:
            yield f"meshserver|{s['id']}", f"Settings of {s['name']}", ""
        yield "meshsetup", "Set up a server here", ""
        yield "work", "Work done", ""
        place = self.mesh_place_now()
        if place and len(place) == 2:           # What the key for the next VM does here. Without an open group it has nowhere to go. It was "Next in" the group and stood at the top, and was taken for
            yield mesh_row(place).replace("meshin", "meshgroup", 1), NEXT_STOPS, ""        # the way to another client

    def mesh_lines(self, node):
        """What there is to know about a computer, for the page beside the list: [(what, value)]. Without one, how many each server has."""
        kind, *args = node.split("|")
        c = self.mesh_computer(*args) if kind == "mesh" else None
        if c:
            return [("State", "on" if c.on else "off, or its agent has no connection"), *([("Last on", time.strftime("%Y-%m-%d %H:%M", time.localtime(c.last)))] if c.last and not c.on else []),
                    ("Group", c.group or "none"), ("System", c.system or "unknown"), ("Server", self.mesh_settings(args[0])["name"]),
                    *notebook.lines(notebook.key_of(node))]
        return [(s["name"], f"{sum(c.on for c in server.computers)} of {len(server.computers)} computers are on" if server and server.connected else self.mesh_says(server, s["id"] in self.mesh_off))
                for s in self.cfg["mesh"] for server in (self.mesh_servers.get(s["id"]),)]

    def mesh_rows(self):
        """The rows of the list of MeshCentral computers: what stands at the place where the list is, see mesh_list.py. While something is typed in the search
        field, those that fit stand there instead, from everywhere."""
        settings = self.cfg["mesh"]
        self.mesh_at, title, rows = mesh_list.look(settings, self.mesh_servers, self.mesh_at)
        self.mesh_title = title or ("Server" if settings else "Name")
        if not settings:
            yield "newmesh", None, "Connect to a server", ""
            return
        if self.seeking.split():
            self.mesh_title = "Found"
            rows = mesh_list.find(settings, self.mesh_servers, self.seeking, lambda c: notebook.words_of(f"mesh:{c.id}"))
            if not rows:
                yield "meshes", None, "Nothing found", ""
                return
        for r in rows:
            if r.kind == "computer":
                yield f"mesh|{r.sid}|{r.computer.id}", None, f"{r.name}  ({'on' if r.on else 'off'})", ON if r.on else OFF
            elif r.kind == "note":              # its server's settings say more, and what to do about it
                yield f"meshserver|{r.sid}", None, r.name, ""
            elif r.kind == "up":
                yield mesh_row(r.place), None, f"‹  Back to {r.name}", UP
            else:
                yield mesh_row(r.place), None, f"{r.name}  ({r.note or f'{r.on} of {r.of} on'})", ""

    def mesh_enter(self, row):
        """A double click or Enter on a server or a group shows what is in it, and on the first row what is around it. The cursor then stands on the first
        thing inside, or on what one came out of, so that the arrow keys go on from there. No computer hears of any of this."""
        before, place = self.mesh_at, mesh_place(row)
        if self.mesh_at == place:
            return False
        self.mesh_at = place
        self.shape = None                       # another place is another list, also when it should have the same rows
        self.rebuild_tree()
        inside = [n for n in self.nodes if self.store[self.nodes[n].get_path()][2] != UP]
        at = mesh_row(before[:len(place) + 1])
        self.point(at if len(before) > len(place) and at in self.nodes else inside[0] if inside else next(iter(self.nodes)))
        self._mark_quietly()
        self.tree.grab_focus()
        if self.pointed in inside[:1]:          # GTK scrolls just far enough for the cursor, and the way back above it would be out of sight
            GLib.idle_add(lambda: self.tree.get_vadjustment().set_value(0) and False)
        return False

    def mesh_up(self):
        """One step out, with the Backspace key. Returns whether there was one."""
        if self.listing != "mesh" or not self.mesh_at or self.seeking:
            return False
        self.mesh_enter(mesh_row(self.mesh_at[:-1]))
        return True

    def mesh_show(self, sid, node):
        """The list goes to where this computer stands, because its screen opens, such as with Pause."""
        place = mesh_list.place_of(self.mesh_servers, sid, node)
        if place and place != self.mesh_at:
            self.mesh_at = place
            if not self.seeking:
                self.rebuild_tree()

    def mesh_place_now(self):
        """The group of MeshCentral computers that the person is looking at: (server, group), (server,) or () while no group is open, or None when they aren't in MeshCentral at all.
        What fills the monitor counts before the list, because in full screen the list isn't there to be seen."""
        kind, *at = (self.full.view.node if self.full and hasattr(self.full.view, "node") else self.current or "").split("|")
        if kind == "mesh":
            return mesh_list.place_of(self.mesh_servers, *at[:2])
        if self.full or self.listing != "mesh":
            return None
        kind, *at = (self.pointed or "").split("|")
        if kind == "mesh":                      # also one that the search has found, whose group is not the open one
            return mesh_list.place_of(self.mesh_servers, *at[:2])
        return mesh_place(self.pointed) if kind == "meshin" and len(mesh_place(self.pointed)) == 2 else self.mesh_at

    def group_stops(self, place):
        """The key for the next VM while a MeshCentral computer shows: it goes round among the computers of that group and never leaves it. [(page, name, whether it can show a screen now)].
        All of the group, also those that are off, because the way can start at any page."""
        s, server = self.mesh_settings(place[0]), self.mesh_servers.get(place[0])
        return [(f"mesh|{place[0]}|{c.id}", c.name, c.shows and c.id not in s.get("skip", ())) for c in (server.computers if s and server else ()) if c.group == place[1]]

    def turn_table(self, s, server, group=None):
        """A table with a tick for each computer that the key stops at, and the buttons for all and none. group: only this one."""
        mine = lambda: [c for c in (server.computers if server else ()) if group is None or c.group == group]

        def rows():
            return [(("0" if c.id in s.get("skip", ()) else "1", c.name, c.group, c.system, "on" if c.on else "off"), c.id) for c in mine()]

        def set_to(on, nodes):
            s["skip"] = [x for x in s.get("skip", ()) if x not in nodes] + ([] if on else list(nodes))
            self.save()
            table.fill(rows())
        table = Table(["Stop here", "Name", "Group", "System", "State"], rows(), ticks={0: lambda node, on: set_to(on, [node])}, on_open=lambda node: self.go(f"mesh|{s['id']}|{node}"))
        return table, row(button("All", lambda: set_to(True, [c.id for c in mine()])), button("None", lambda: set_to(False, [c.id for c in mine()])))

    def page_meshgroup(self, sid, *group):
        """Which computers of a group the key stops at. The name of a group can have the sign in it that stands between the parts of a page's name."""
        s, server, group = self.mesh_settings(sid), self.mesh_servers.get(sid), "|".join(group)
        if not s:
            return self.page_meshes()
        name = group or mesh_list.NO_GROUP
        p = Page(f"Next computer in {name}", f"{flip.ways(self.cfg)} goes to the next computer of this group that is on, in the window and in full screen, and from the last one to the first again. It stays in the "
                 f"group whose computer shows, or whose list is open. The VMs have a round of their own. When a screen opens, MeshCentral may tell the person who sits there.")
        for part in self.turn_table(s, server, group):
            p.add_row(part)
        p.add_row(row(button("The key and the wheel", lambda: self.go("next"))))
        return p

    # -- pages ---------------------------------------------------------------

    def page_meshes(self):
        """All servers, and the two ways to get one."""
        p = Page("MeshCentral", "MeshCentral reaches computers wherever they are, through a small program on each of them. Their screens open here like those of your VMs, and "
                 "the key for the next VM goes round among those of one group while you look at it. You can have as many servers as you like. virtual-virtman is connected to all of them at the same time, and "
                 "connects again by itself at every start.")
        if not mesh:
            p.add_row(label(MISSING, "caution"))
            return p
        for s in self.cfg["mesh"]:
            server = self.mesh_servers.get(s["id"])
            p.heading(s["name"])
            p.add_row(label(f"{sum(c.on for c in server.computers)} of {len(server.computers)} computers are on." if server and server.connected else self.mesh_says(server, s["id"] in self.mesh_off)))
            p.add_row(row(*([button("Connect", lambda s=s: self.mesh_switch(s, True), "suggested-action")] if s["id"] in self.mesh_off else []), button("Settings", lambda s=s: self.go(f"meshserver|{s['id']}"))))
        p.add_row(row(button("Connect to another server" if self.cfg["mesh"] else "Connect to a server", lambda: self.go("newmesh"), "suggested-action"), button("Set up a server on this computer", lambda: self.go("meshsetup"))))
        return p

    def page_newmesh(self):
        return self.mesh_form(None)

    def mesh_form(self, s, intro=""):
        """The sign-in. s: the settings of a server that is there already, None for a new one."""
        p = Page(f"Sign in to {s['name']}" if s else "Connect to a MeshCentral server", intro or "virtual-virtman signs in with your password once. The server then gives it a sign-in of its own, "
                 "which you can take back on the server's page under My Account. Your password is not kept. From then on virtual-virtman connects by itself."
                 + (f" Your other {'servers stay' if len(self.cfg['mesh']) > 1 else 'server stays'} connected." if self.cfg["mesh"] and not s else ""))
        if not mesh:
            p.add_row(label(MISSING, "caution"))
            return p
        f = p.add_row(Form())
        known, self.mesh_typed = {} if s else self.mesh_typed, {}
        f.entry("url", "Address", s["url"] if s else known.get("url", ""), "For example mesh.example.com")
        f.entry("user", "User name", known.get("user", ""))
        f.entry("password", "Password", secret=True)
        go = p.add_row(row(button("Sign in", lambda: self.mesh_sign_in(s, f.answers(), go), "suggested-action")))
        for key in ("url", "user", "password"):
            f.rows[key][1].connect("activate", lambda _e: go.get_sensitive() and self.mesh_sign_in(s, f.answers(), go))
        return p

    def mesh_sign_in(self, s, a, go, mark=None, code=""):
        """Try to sign in, and ask for whatever the server wants besides. a: what was typed. go: the button, which waits meanwhile. mark: the fingerprint
        that was accepted. code: that of the second step."""
        try:
            url, key = mesh.address(a["url"])
        except mesh.MeshError as e:
            self.message(str(e))
            return
        if not a["user"] or not a["password"]:
            self.message("Type your user name and password for MeshCentral.")
            return
        mark = mark if mark is not None else s.get("mark", "") if s and s["url"] == url else ""

        def work():
            """The expected refusals are answers, not faults, so they do not go through the log as such."""
            try:
                return mesh.first_time(url, key, mark, a["user"], a["password"], code)
            except mesh.MeshError as e:
                return e

        def done(got):
            go.set_sensitive(True)
            if isinstance(got, mesh.Unknown):
                if self.ask("Trust this server?" if not got.changed else "The server's certificate has changed. Trust the new one?",
                            f"{got} This is usual for a server in your own network. For one on the internet it can mean that somebody else answers in its place, who would then get your "
                            f"password.\n\nIts fingerprint is:\n{got.mark}", "Trust it", danger=True):
                    self.mesh_sign_in(s, a, go, got.mark, code)
            elif isinstance(got, mesh.NeedsCode):
                typed = ask_code(self, got.sent)
                if typed:
                    self.mesh_sign_in(s, a, go, mark, typed)
            elif isinstance(got, mesh.MeshError):
                self.message("Signing in did not work.", str(got))
            else:
                self.mesh_signed_in(s or self.mesh_known(url, a["user"]), url, key, mark, *got)
        go.set_sensitive(False)
        self.bg(work, done, "Signing in to MeshCentral", failed=lambda e: (go.set_sensitive(True), self.message("Signing in did not work.", str(e))))

    def mesh_known(self, url, user):
        """The entry that is there already for this account, or None. It then gets the new sign-in, instead of standing in the list twice."""
        return next((s for s in self.cfg["mesh"] if s["url"] == url and s.get("account", "").split("/")[-1] == user.strip().lower()), None)

    def mesh_signed_in(self, s, url, key, mark, user, password, token):
        """It worked: keep what is needed for the next time. token: whether the sign-in is one of our own and not the person's password."""
        if s is None:
            at = urllib.parse.urlsplit(url)     # with the port only if there is one of this name already, or they could not be told apart
            name = at.netloc if any(x["name"] == at.hostname for x in self.cfg["mesh"]) else at.hostname
            s = {"id": secrets.token_hex(4), "name": name, **DEFAULTS, "skip": []}
            self.cfg["mesh"].append(s)
        s.update(url=url, mark=mark)
        self.save()
        kept = json.dumps({"user": user, "password": password, "key": key})
        self.mesh_secrets[s["id"]] = kept       # also when the keyring takes it, which then need not be asked again
        self.bg(lambda: keep_secret.keep("mesh:" + s["id"], s["name"], kept, "sign-in to MeshCentral on"),
                lambda ok: ok or self.message("The sign-in could not be stored.", "The keyring of your desktop did not take it, so virtual-virtman will ask you again after the next start.",
                                              Gtk.MessageType.WARNING))
        if not token:
            log.info("MeshCentral gives no tokens, so the password itself is in the keyring")
            self.message("Your password itself is in the keyring.", "This server gives no login tokens, so virtual-virtman had to keep the password. The keyring of your desktop protects it.", Gtk.MessageType.INFO)
        self.mesh_off.discard(s["id"])
        self.mesh_at = (s["id"],)               # the list shows what the new server has
        self.connect_mesh(s)
        self.go("meshes")

    def page_meshserver(self, sid):
        """The settings of one server, or its sign-in while there is none."""
        s, server = self.mesh_settings(sid), self.mesh_servers.get(sid)
        if not s:
            return self.page_meshes()
        if server is None and sid in self.mesh_off and mesh:
            p = Page(s["name"], f"{s['url']}\n{self.mesh_says(None, True)}")
            f = p.add_row(Form())
            f.check("auto", "Connect by itself when virtual-virtman starts", s.get("auto", True))
            f.rows["auto"][1].connect("toggled", lambda b: (s.update(auto=b.get_active()), self.save()))
            p.add_row(row(button("Connect", lambda: self.mesh_switch(s, True), "suggested-action"), button("Remove this server", lambda: self.remove_mesh(s), "destructive-action")))
            return p
        if not server or server.refused:        # without python3-websocket there is never one, and the form says so
            p = self.mesh_form(s, server.problem if server else "")
            p.add_row(row(button("Remove this server", lambda: self.remove_mesh(s), "destructive-action")))
            return p
        p = Page(s["name"], s["url"] + (f"\n{server.problem}" if server and server.problem else ""))
        f = p.add_row(Form())
        f.entry("name", "Name in the menu", s["name"])
        f.spin("quality", "Picture quality", s.get("quality", 60), 1, 100, 5, "In percent. More looks sharper and needs a faster connection.")
        f.combo("pause", "Speed", SPEEDS, s.get("pause", 50))
        f.check("by_number", "Send letters as keys, not as characters", s.get("by_number"), "Some games need this. The other computer then goes by its own keyboard layout, "
                "so letters can come out wrong if it is not the same as yours.")

        f.check("auto", "Connect by itself when virtual-virtman starts", s.get("auto", True), "When it is off, you connect with the button on this page.")

        def save():
            a = f.answers()
            s.update(auto=a["auto"], name=a["name"].strip() or s["name"], quality=a["quality"], pause=int(a["pause"]), by_number=a["by_number"])
            self.save()
            self.rebuild_tree()
            for node, view in self.panes.items():       # what is open gets it at once
                if node.startswith(f"mesh|{sid}|") and view.pane:
                    view.pane.link.set_picture(s["quality"], s["pause"])
                    view.pane.typing.by_number = s["by_number"]
            self.say(f"Saved the settings of {s['name']}")
        p.add_row(row(button("Save", save, "suggested-action")))
        p.heading("Which computers the key for the next VM stops at")
        p.add_row(label("It goes round within one group, and stops only at those that are on. When it does, their screen opens, and MeshCentral may tell the person who sits there.", "dim-label"))

        for part in self.turn_table(s, server):
            p.add_row(part)
        p.heading("This server")
        page = lambda: Gtk.show_uri_on_window(self, s["url"], Gdk.CURRENT_TIME)
        p.add_row(row(button("Open its web page", page, tip="To add computers, among other things"), button("Disconnect", lambda: self.mesh_switch(s, False), tip="Until the next start, or until you press Connect here"), button("Remove this server", lambda: self.remove_mesh(s), "destructive-action")))
        return p

    def remove_mesh(self, s):
        """Forget a server. Nothing changes on the server itself."""
        if not self.ask(f"Remove {s['name']} from virtual-virtman?", "The server and its computers stay as they are. The sign-in that virtual-virtman got there stays valid until you delete it on the "
                        "server's page, under My Account.", "Remove it", danger=True):
            return
        self.forget_mesh(s)
        self.rebuild_tree()
        self.go("meshes")

    def end_mesh(self, s):
        """Close the screens that are open through a server, then the connection to it. Whether it may connect again is up to whoever calls this."""
        for kind in ("mesh", "meshterm"):
            shut_screens(self.panes, f"{kind}|{s['id']}|")
        server = self.mesh_servers.pop(s["id"], None)
        if server:
            server.close()

    def forget_mesh(self, s):
        """Take a server out of the settings, with its open screens, its connection and its sign-in."""
        self.end_mesh(s)
        self.mesh_secrets.pop(s["id"], None)
        self.bg(lambda: keep_secret.forget("mesh:" + s["id"]))
        self.cfg["mesh"].remove(s)
        self.save()

    # -- one computer --------------------------------------------------------

    def page_mesh(self, sid, node):
        """The screen of a computer. When it can't be shown, a page that says why and what can be done."""
        page, c, server = f"mesh|{sid}|{node}", self.mesh_computer(sid, node), self.mesh_servers.get(sid)
        self.mesh_shown = self.mesh_state(sid, node)
        if c and c.on:
            self.session_begin(sid, node)
        if page in self.panes:
            view = self.show_view(page, "", None)
            if not view.pane and c and c.shows: # it had ended, and the person comes back to it
                view.start()
            self.session_icons(sid, node)
            return None
        if c and c.shows:
            self.open_mesh(sid, c)
            self.session_icons(sid, node)
            return None
        if not c:
            return Page("MeshCentral", "This computer is not on the server any more." if server and server.connected and server.listed else self.mesh_says(server, sid in self.mesh_off))
        if c.on:
            p = Page(c.name, "Its agent says that it can't show a screen. That is so for computers without a desktop, and for some kinds of Linux desktop.")
            p.add_row(row(button("Try anyway", lambda: self.open_mesh(sid, c), "suggested-action")))
            return p
        p = Page(c.name, f"{c.name} is off, or its agent has no connection. Its screen opens here by itself when it comes on." if server.connected else server.problem)
        p.add_row(row(button("Wake it up", lambda: self.mesh_power(sid, c, "wake"), "suggested-action")))
        p.add_row(label("Waking works only if the computer is set up for it (Wake-on-LAN), and another computer with an agent is on in the same network.", "dim-label"))
        return p

    def open_mesh(self, sid, c):
        """Open the display of a computer, with the buttons that go with it."""
        page, s, server = f"mesh|{sid}|{c.id}", self.mesh_settings(sid), self.mesh_servers[sid]

        def make(on_end, mode):
            """Look the connection up each time: signing in again makes a new one."""
            def ended(why=""):
                """When the computer only fell silent, the screen comes back by itself as soon as it can be reached again."""
                lost = pane.lost
                on_end(f"{why} virtual-virtman connects again when it is back." if lost else why)
                if lost:
                    self.mesh_again(page, time.monotonic() + 600)
            pane = mesh_pane.MeshPane(ended, mode, self.mesh_servers[sid], c.id, c.mac, s.get("quality", 60), s.get("pause", 50), s.get("by_number", False), c.here)
            return pane

        def leave():
            self.panes[page].shut()
            self.go(f"meshserver|{sid}")
        view = self.show_view(page, c.name, make, [("Disconnect", leave)])
        view.pane_items = [None, ("Notes", lambda: self.go(f"meshnotes|{sid}|{c.id}")), ("Type the copied text", lambda: self.type_copied(view)),
                           (f"Copy my text to {c.name}", lambda: self.mesh_clip_put(view, server, c)), (f"Copy the text from {c.name}", lambda: self.mesh_clip_get(server, c)),
                           None, ("Restart it…", lambda: self.mesh_power(sid, c, mesh.RESTART)), ("Put it to sleep…", lambda: self.mesh_power(sid, c, mesh.SLEEP)),
                           ("Shut it down…", lambda: self.mesh_power(sid, c, mesh.OFF))]
        view.dress()

    def mesh_again(self, page, until):
        """The computer of this page fell silent. Try it every few seconds until its screen is back, or until the person did something else about it. A try is
        a connection of its own that nobody sees, so that the page does not flicker. until: when to give up, so that nothing goes on for ever."""
        _kind, sid, node = page.split("|", 2)

        def reached(ok):
            view = self.panes.get(page)
            if not view or view.pane or time.monotonic() > until:      # closed, or connected by hand or by mesh_news()
                return
            if ok:
                log.info("MeshCentral: a computer that had stopped answering is back")
                view.start()
            else:
                GLib.timeout_add(5000, look)

        def look():
            view, c, server = self.panes.get(page), self.mesh_computer(sid, node), self.mesh_servers.get(sid)
            if view and not view.pane:
                if c and c.shows:
                    self.bg(lambda: mesh.Screen(server, node, lambda *_: None).reaches(), reached, failed=lambda _e: reached(False))
                else:
                    reached(False)
            return False
        look()

    def mesh_power(self, sid, c, what):
        """Ask first, because these reach a computer at which somebody else may be working."""
        words = {mesh.OFF: ("Shut down", "Afterwards it can be reached again only when somebody turns it on, or when it can be woken over the network."),
                 mesh.RESTART: ("Restart", "It comes back when its system has started."), mesh.SLEEP: ("Put to sleep", "Afterwards it can be reached again only when it wakes up.")}
        if what in words and not self.ask(f"{words[what][0]} {c.name}?", f"Whatever is not saved there can be lost. {words[what][1]}", words[what][0], danger=True):
            return
        self.bg(lambda: self.mesh_servers[sid].power(c.id, what), lambda _r: self.say(f"Asked for: {'wake up' if what == 'wake' else words[what][0].lower()}, {c.name}"))

    def type_copied(self, view):
        """Type what was copied here, letter by letter. That works everywhere, also at a sign-in screen, where nothing can be pasted."""
        def got(_c, text):
            if text and view.pane:
                view.pane.type(text)
                view.pane.grab()
            elif not text:
                self.say("There is no copied text")
        Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).request_text(got)

    def mesh_clip_put(self, view, server, c):
        def got(_c, text):
            if not text:
                self.say("There is no copied text")
                return
            self.bg(lambda: server.put_copied(c.id, text), lambda _r: (self.say(f"The text can be pasted on {c.name} now"), view and view.pane and view.pane.grab()), f"Copying to {c.name}")
        Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).request_text(got)

    def mesh_clip_get(self, server, c):
        def got(text):
            if text:
                Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(text, -1)
            self.say(f"The text from {c.name} can be pasted here now" if text else f"No text is copied on {c.name}")
        self.bg(lambda: server.copied(c.id), got, f"Copying from {c.name}")

    # -- a server of one's own -------------------------------------------------

    def page_meshsetup(self):
        """Set up MeshCentral on this computer, behind its web server."""
        p = Page("Set up a MeshCentral server here", "For a computer that runs the web server nginx already. MeshCentral gets a web address of its own there, for example mesh.example.com. Your other "
                 "sites are not changed.")
        f = p.add_row(Form())
        f.entry("name", "Web address", "", "Add it first where you manage your domain, leading to the same place as your other site.")
        f.entry("user", "Name for your account", "", "Only you can sign in. Nobody else can make an account. Leave it empty if the server or its database has accounts already.")
        f.entry("password", "Password for it", "", "At least 10 characters.", secret=True)
        f.entry("again", "The same once more", "", secret=True)
        f.check("replace", "Replace the site, if nginx has one for this address already", False, "Your file is kept, and taking the server off puts it back. When it is off, the setup stops at such a site.")
        # Only root may read the settings of a server that is here, so this page can't show them. Everything that can be changed later therefore starts with
        # "as it is now", and only what the person chooses is changed. A tick would have to claim something, and would turn it back on by accident.
        f.combo("two_step", "Two-step sign-in", [("", "As it is now (a new server: required)"), ("on", "Required"), ("off", "Not required")], "",
                "A code from an authenticator app besides the password. The app takes the secret as text, too, without a camera. You can change this later: fill in this page again with the same address.")
        note(f, "two_step", mesh_setup.RISK, lambda c: c == "off")
        f.combo("wayland", "Wayland desktops of Linux computers", [("", "As it is now (a new server: shown)"), ("project", "Shown, by MeshCentral's own newer agent"),
                                                                            ("off", "Not shown, the older agent")], "",
                "Ubuntu 26.04 has one. The server hands out a newer agent for that, and computers that have another one get it by themselves. MeshCentral's own can end when a screen is opened and closed quickly. Computers that Connect set up start it again by themselves. A server with the agent that virtual-virtman had changed keeps it until you choose here. You can change this later, too.")
        note(f, "wayland", mesh_setup.TRIAL, lambda c: c != "off")
        f.combo("updates", "Updates of the server", [("", "As it is now (a new server: only by you)"), ("button", "Only by you, on its page My Server"), ("auto", "By itself, at night"), ("off", "None")], "",
                "MeshCentral's own updates. You can change this later, too.")
        note(f, "updates", mesh_setup.LOCKED, lambda c: c == "off")
        # Its database. Each choice brings its own fields and its own warning, so the page stays short for those who don't care.
        f.combo("store", "Database", [("", "As it is now (a new server: built-in)"), ("existing", "MySQL or MariaDB: a database that exists"), ("new", "MySQL: make a new database on this computer"),
                                      ("builtin", "Go back to the built-in one")], "", "Where the accounts and computers are kept. An empty database gets everything that this server has now, after a copy was put aside.")
        f.entry("db_host", "Computer with the database", "127.0.0.1", "127.0.0.1 is this one.")
        f.spin("db_port", "Port", 3306, 1, 65535)
        f.entry("db_name", "Name of the database", "meshcentral")
        f.entry("db_user", "User of the database", "meshcentral", "Not your own account, but the one that MeshCentral signs in to the database with.")
        f.entry("db_password", "Password of that user", "", secret=True)
        f.check("take", "Use what is in the database, if it has a MeshCentral already", False, "Its accounts and computers take the place of this server's. This server's stay in its folder. "
                "When it is off, the setup stops if both have accounts.")
        only_when(f, "store", ("db_host", "db_port", "db_user", "db_password", "take"), lambda c: c == "existing")
        only_when(f, "store", ("db_name",), lambda c: c in ("existing", "new"))
        note(f, "store", mesh_setup.KEYS, lambda c: c == "existing")
        note(f, "store", mesh_setup.BACK, lambda c: c == "builtin")
        p.add_row(label("The server can then be reached from the internet, and whoever gets into your account controls all of its computers. So choose a password that you use "
                        "nowhere else.", "caution"))

        def go():
            a = f.answers()
            name = a["name"].strip().lower().removeprefix("https://").strip("/")
            if not name:
                self.message("Fill in the web address.")
            elif a["password"] and not a["user"]:
                self.message("Fill in the name for your account, too, or leave its password empty.")
            elif a["password"] != a["again"]:
                self.message("The two passwords are not the same.")
            elif a["user"] and len(a["password"]) < 10:
                self.message("The password needs at least 10 characters.")
            else:
                who, more = {"user": a["user"].strip(), "password": a["password"]}, ["--replace"] if a["replace"] else []
                for key, option in (("two_step", "--two-step"), ("wayland", "--wayland"), ("updates", "--updates")):
                    more += [option, a[key]] if a[key] else []
                if a["store"]:
                    more += ["--database", a["store"], *(["--take"] if a["take"] and a["store"] == "existing" else [])]
                    who["database"] = {"database": a["db_name"]}
                    if a["store"] == "existing":        # the password exactly as typed: it was made elsewhere, and a form cuts off spaces at its ends
                        who["database"].update(host=a["db_host"], port=a["db_port"], user=a["db_user"], password=f.fields["db_password"]())
                who = json.dumps(who).encode()  # over standard input, where no other program can read it
                self.root_steps("Setting up MeshCentral", [(["mesh-setup", "install", name, "--stdin", *more], who)], lambda _out: done(name, a))

        def done(name, a):
            """virtual-virtman connects by itself to the server that it has just set up. That only fails when something is left to do there, such as the second step."""
            url = mesh and mesh.address(name)[0]
            there = next((s for s in self.cfg["mesh"] if s["url"] == url), None)
            if there:                           # it was changed and not made, and has started anew
                self.mesh_off.discard(there["id"])
                self.connect_mesh(there)
                self.message("Your MeshCentral server is running.", "virtual-virtman connects to it again by itself.", Gtk.MessageType.INFO)
                self.go("meshes")
                return

            def by_hand(why=""):
                if why:
                    log.info("MeshCentral: the new server has to be connected by hand: %s", why)
                Gtk.show_uri_on_window(self, f"https://{name}/", Gdk.CURRENT_TIME)
                self.message("Your MeshCentral server is running.", f"Its page opens in your browser. Sign in there once{', and set up the second step if it asks for one' if a['two_step'] != 'off' else ''}. "
                             f"Then connect virtual-virtman to {name}.", Gtk.MessageType.INFO)
                self.mesh_typed = {"url": name, "user": a["user"]}
                self.go("newmesh")

            def signed_in(got):
                if isinstance(got, mesh.MeshError):
                    by_hand(got)
                    return
                self.mesh_signed_in(None, url, "", "", *got)
                self.message("Your MeshCentral server is running.", f"virtual-virtman is connected to {name}, and connects by itself from now on. To add computers, open its web page from its settings.", Gtk.MessageType.INFO)

            def work():
                try:
                    return mesh.first_time(url, "", "", a["user"], a["password"])
                except mesh.MeshError as e:
                    return e
            if mesh and a["user"] and a["password"]:
                self.bg(work, signed_in, "Connecting to the new server", failed=by_hand)
            else:
                by_hand()

        def take_away():
            if self.ask("Take the MeshCentral server off this computer?", "Its site and program go away. Its accounts and its list of computers stay, and a new setup goes on with them.",
                        "Take it off", danger=True):
                self.root_steps("Taking MeshCentral away", [(["mesh-setup", "remove"], None)], lambda _out: self.say("The MeshCentral server is gone"))
        p.add_row(row(button("Set it up", go, "suggested-action"), button("Take it off this computer", take_away, "destructive-action")))
        return p
