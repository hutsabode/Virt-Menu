"""The real computers in the list of VMs, with their own screens: each connected computer, and those that are reached only over VNC. own_screens.py makes the connections.

The computers with VNC only are the saved connections of the page Saved Remotes. There is no second list of them. Each one has a tick for whether it also stands among the VMs."""
import getpass

from gi.repository import GLib, Gtk

from . import displays, keep_secret, own_screens
from .cards import Card
from .debug import log
from .ui import label, make_menu, open_menu

WAYS = ("vnc", "VNC"), ("rdp", "RDP")
HINTS = {"vnc": "The exact picture. Best in the same house.",
         "rdp": "Several pictures ahead, and packed smaller. Best over a long or slow line. A moving picture is a little coarse and gets sharp when it rests. If RDP ends, VNC takes over by itself."}


def in_list(r):
    """Whether a saved connection also stands in the list of VMs. Without a choice of the person, those over VNC do."""
    return r.get("in_list", r["type"] == "vnc")


class OwnScreenPages:
    """A part of the window."""

    # -- the lines in the list

    def there_row(self, uri):
        """The line of a connected computer itself, after its VMs, as this computer has one: [(id, text, state)]."""
        return [(f"there|{uri}", f"{self.hosts[uri].label}  (real computer)", "running")] if "+ssh" in uri else []

    def remote_rows(self):
        """The lines of the computers that are reached only over a remote desktop: [(id, None, text, icon name or "")]."""
        for i, r in enumerate(self.cfg["remotes"]):
            if in_list(r):
                yield f"remote|{i}", None, f"{r['name'] or r['host']}  ({'open' if self.own_shows(f'remote|{i}') else r['type'].upper()})"

    def own_shows(self, node):
        """Whether that screen is connected now, and not only its last words are there."""
        view = self.panes.get(node)
        return bool(view and view.pane)

    def own_menu(self, node, event=None, widget=None, rect=None):
        """The right-click menu of such a line."""
        kind, at = node.split("|", 1)
        shut = ("Disconnect", lambda: self.own_shut(node), node in self.panes)
        if kind == "there":
            plain = ("Encrypt its picture again", lambda: self.own_plain(at, False), True) if at in self.cfg.get("plain_screens", ()) else ("Send its picture without encryption…", lambda: self.own_plain(at, True), True)
            entries = [("Show its screen", lambda: self.go(node), True), shut, None,
                       *((f"Show it over {text}", lambda way=way: self.own_pick(at, way), True) for way, text in WAYS if way != self.own_way(at)), plain, None, *((text, lambda to=page: self.go(to), True) for text, page in self.there_links(at))]
        else:
            entries = [("Show its screen", lambda: self.own_open(int(at)), True), shut, None, ("Settings…", lambda: self.go(f"remoteset|{at}"), True),
                       ("Take it out of this list", lambda: self.own_hide(int(at)), True), ("Remove…", lambda: self.own_remove(int(at)), True)]
        m = make_menu(entries, widget or self)
        m.connect("selection-done", lambda *_: self._mark_quietly())
        open_menu(m, None if rect else event, widget, rect)
        self.open_menu = m

    @staticmethod
    def there_links(uri):
        """[(text, page)] of what else there is about a connected computer."""
        return [("About this computer", f"host|{uri}"), ("Networks", f"nets|{uri}"), ("Storage", f"pools|{uri}"), ("Find what's wrong", f"connfault|{uri}")]

    # -- the screens

    def page_there(self, uri):
        """The own screen of a connected computer. It opens by itself, like the screen of a VM."""
        def not_plain():
            self.say(f"{self.hosts[uri].label}: the picture can't come without encryption, so it comes through SSH. A firewall there is probably in the way")

        def door(rdp=False):
            return own_screens.to_connected(uri, uri in self.cfg.get("plain_screens", ()), lambda: GLib.idle_add(lambda: not_plain() and False), rdp)
        node = f"there|{uri}"
        choice = [] if node in self.panes else [(self.own_choice(uri), None)]        # an open screen has its buttons already
        self.own_view(node, self.hosts[uri].label, door, [*choice, ("Find what's wrong", lambda: self.go(f"connfault|{uri}"))], self.first_page,
                      lambda repair: self.own_offers(uri, repair), lambda: self.own_way(uri) == "rdp")

    # VNC or RDP for a connected computer. Both show the same screen, and both work without a login. RDP is the one for a long or narrow line, see rdp_there.py

    own_radio = {}                              # {id of the line: {way: its button below the screen}}
    own_fallen = frozenset()                    # the screens that go on over VNC this one time, because RDP has ended

    def own_way(self, uri):
        """What the person has chosen for this computer."""
        return "rdp" if uri in self.cfg.get("rdp_screens", ()) else "vnc"

    def own_choice(self, uri):
        """The two buttons below the screen, like those above a VM's screen."""
        box, first, node = Gtk.Box(), None, f"there|{uri}"
        box.get_style_context().add_class("linked")
        found = {}
        for way, text in WAYS:
            b = found[way] = Gtk.RadioButton.new_with_label_from_widget(first, text)
            b.set_mode(False)                   # looks like a button
            b.set_tooltip_text(HINTS[way])
            b.set_active(way == self.own_way(uri))
            b.connect("toggled", lambda b, way=way: b.get_active() and not getattr(b, "quiet", False) and self.own_pick(uri, way))
            first = first or b
            box.pack_start(b, False, False, 0)
        self.own_radio = {**self.own_radio, node: found}
        return box

    def own_mark_way(self, node, way):
        """Show which one it is now. After RDP has ended by itself, that is not what the person has chosen."""
        for k, b in self.own_radio.get(node, {}).items():
            b.quiet = True                      # this is no click
            b.set_active(k == way)
            b.quiet = False

    def own_pick(self, uri, way):
        """The person wants this way. It is kept for this computer, and an open screen changes at once."""
        self.cfg["rdp_screens"] = [u for u in self.cfg.get("rdp_screens", ()) if u != uri] + [uri] * (way == "rdp")
        self.save()
        node = f"there|{uri}"
        self.own_fallen -= {node}
        view = self.panes.get(node)
        if view:
            view.start()
        if self.current != node:
            self.go(node)

    def own_fall(self, node, title, view, door, message):
        """RDP has ended without the person: go on over VNC, and say so. When that computer can't be reached at all, VNC says why, and Connect again begins with RDP."""
        if self.panes.get(node) is not view or view.pane:
            return                              # closed, or somebody has connected again meanwhile
        self.own_fallen |= {node}
        view.start()
        self.say(f"{title}: RDP has ended, so its screen comes over VNC now")

        def told(why):
            log.info("RDP of %s ended: %s", title, why or message)
            if why:
                self.say(f"{title}: over VNC now, because RDP has ended. {' '.join(why.split())[:200]}")
        self.bg(door.why if door else lambda: message, told, failed=lambda _e: None)

    def own_plain(self, uri, plain):
        """For a slow computer: let the pictures of its screen pass SSH by, see own_screens.PLAIN. Or take that back. It holds for this one computer."""
        name, node = self.hosts[uri].label, f"there|{uri}"
        if plain and not self.ask(f"Send the picture of {name} without encryption?", "This saves a slow computer the work of encrypting it. The login, the mouse and what you type still go through SSH, "
                                  "encrypted.\n\nWhat may happen: whoever can listen on the network between the two computers sees everything that is on that screen, and could show you a false picture. "
                                  "Use it only in a network that you trust.\n\nWhile the connection begins, a port that the system chooses is open there for some seconds. If a firewall there blocks it, the "
                                  "picture comes through SSH as before.", "Send it without encryption"):
            return
        now = [u for u in self.cfg.get("plain_screens", ()) if u != uri]
        self.cfg["plain_screens"] = [*now, uri] if plain else now
        self.save()
        if self.own_shows(node):                # it counts from the next connection on, so an open one is made anew
            self.panes[node].shut()
            self.go(node)
        self.say(f"{name}: the picture comes " + ("without encryption" if plain else "encrypted, through SSH"))

    def own_offers(self, uri, repair):
        """The button that mends why a connected computer shows no screen, see own_screens.Fault: [(text, function)]."""
        return [("Turn it on there", lambda: self.own_turn_on(uri, repair == "admin"))] if repair else []

    def own_turn_on(self, uri, admin=False):
        """Share the screen of a connected computer from here, and then show it. admin: ask for the login of an administrator there first."""
        name, node, login = self.hosts[uri].label, f"there|{uri}", {}
        if admin:
            def fill(f):
                f.attach(label(f"An administrator of {name}. The password is used once and not kept."), 0, -1, 2, 1)
                f.entry("account", "User name", self.cfg.get("connect_account") or getpass.getuser(), "An account that may use sudo there.")
                f.entry("password", "Password", "", secret=True).connect("activate", lambda w: w.get_ancestor(Card).response(Gtk.ResponseType.OK))      # Enter is the same as the button
            got = self.ask_form(f"Turn on the screen of {name}", fill, "Turn it on")
            if not got or not got["account"].strip():
                return
            login = {"account": got["account"].strip(), "password": got["password"]}

        def done(_r):
            view = self.panes.get(node)
            if view and not view.pane:          # its page may have been closed meanwhile
                view.start()

        def failed(e):
            view, repair = self.panes.get(node), getattr(e, "repair", "")
            if view and not view.pane:
                view.ended(str(e), self.own_offers(uri, repair))
            if repair == "admin" and not admin and self.current == node:       # the person has pressed the button already, so the question comes at once
                self.own_turn_on(uri, True)
        self.bg(lambda: own_screens.turn_on(uri, **login), done, f"Turning on the screen of {name}", failed)

    def own_view(self, node, title, door, extra, after, offers=lambda _repair: [], rdp=lambda: False):
        """Show a screen through one of the doors in own_screens.py. door: makes a new one, also for Connect again. after: the page after Disconnect.
        offers: gives the buttons that mend what a door has told, see own_offers(). rdp(): whether RDP is wanted. Then door() takes rdp=True."""
        def make(on_end, mode):
            over_rdp = rdp() and node not in self.own_fallen
            self.own_fallen -= {node}
            self.own_mark_way(node, "rdp" if over_rdp else "vnc")
            GLib.idle_add(lambda: self.own_news() and False)         # once the display is in its place. Connect again comes only by here
            if over_rdp:
                last = []                       # the door of this session. FreeRDP opens it only when our window is there

                def fd():
                    last[:] = [door(rdp=True)]
                    return last[0].take()

                def rdp_ended(message=""):
                    on_end(message)
                    view = self.panes.get(node)
                    if view:                    # a moment later, because the old display is still being taken away
                        GLib.idle_add(lambda: self.own_fall(node, title, view, last[0] if last else None, message) and False)
                return displays.RealRdpPane(rdp_ended, mode, fd)
            way = door()

            def ended(message=""):
                """The display only knows that it is over. The door knows why, a moment later."""
                on_end(message)
                self.own_news()
                view = self.panes.get(node)
                self.bg(way.why, lambda why: why and self.panes.get(node) is view and view and not view.pane and view.ended(why, offers(way.repair)), failed=lambda _e: None)
            return displays.VncPane(ended, mode, get_fd=way.take, takes_text=False)     # its server is ours, see Viewer in reach_serve.py

        def leave():
            self.own_shut(node)
            self.go(after() if callable(after) else after)
        self.show_view(node, title, make, [("Disconnect", leave), *extra])
        self.own_news()

    def own_news(self):
        """A screen has opened or ended: bring its line in the list up to date, and then the column beside the list, which takes its text from there."""
        self.rebuild_tree()
        self.rebuild_parts()
        self.place_warnings()                   # the screen has that button itself, so the one below the form before it goes

    def own_shut(self, node):
        """Close a screen. When it is the open page, the main page takes its place, or it would open again at once."""
        if node in self.panes:
            self.panes[node].shut()
        if self.current == node:
            self.go(f"remoteset|{node.split('|')[1]}" if node.startswith("remote|") else self.first_page())
        self.own_news()

    def own_open(self, i, given=None, by_itself=False):
        """Open a saved connection. given: the password, if the person has just typed it. Otherwise it comes from the keyring, or is asked for when the server wants one.
        by_itself: the cursor only came to its line, so a computer that is off gives a line at the bottom and no question."""
        node, r = f"remote|{i}", self.cfg["remotes"][i]
        if self.own_shows(node) and not given:
            self.go(node)
            return
        if node in self.panes:                  # it has ended, or the person has typed another password: what it was made of may be out of date
            self.panes[node].shut()

        def look():
            """The keyring and the network both can take their time."""
            password = given or (keep_secret.find(self.own_key(r)) if r.get("remember") else "") or ""
            # Known from the last time, so it is not asked. Some servers count each question as a failed login
            return password, r["type"] == "vnc" and (bool(r.get("proof")) or own_screens.has_login(r["host"], r["port"]))

        def show(got):
            password, login = got
            if self.cfg["remotes"][i:i + 1] != [r] or node in self.panes:        # it was removed or changed meanwhile
                return
            user, title = r.get("user", ""), r["name"] or r["host"]
            if login and not (user and password):
                asked = displays.ask_password(self, f"Log in to {title}", True, user)
                if not asked:
                    return
                user, password = asked
                r["user"] = user                 # the password is not kept unless the person ticks that
                self.save()
            self.current = node                 # the screen is this page, see page_remote()
            self._mark(node)
            settings = ("Settings", lambda: self.go(f"remoteset|{i}"))
            if login:
                known = lambda proof: GLib.idle_add(lambda: self.own_known(r, proof) and False)
                self.own_view(node, title, self.own_login(r, title, user, password, known), [settings], f"remoteset|{i}")
            else:
                self.open_remote(node, title, r["type"], {**r, "password": password, "domain": r.get("domain", ""), "trust": r.get("trust", False)}, back=lambda: self.go(f"remoteset|{i}"))
                self.own_news()

        def failed(e):
            if by_itself:
                self.say(f"{r['name'] or r['host']}: {e}")
            else:
                self.message(f"{r['name'] or r['host']} can't be reached.", str(e))
        self.bg(look, show, f"Connecting {r['name'] or r['host']}", failed)

    def own_login(self, r, title, user, password, known):
        """What makes the doors to a computer with a login. After a refused login, Connect again asks for another one. The same one would only be refused again, and
        some servers lock out an address after a few wrong ones."""
        login, last = (user, password), None

        def door():
            nonlocal login, last
            if last and last.refused:
                asked = displays.ask_password(self, f"Log in to {title}", True, login[0])
                if not asked:                   # last stays, so the next Connect again asks once more
                    return own_screens.Door().begin(lambda: "No login was given, so nothing was sent. Connect again asks once more.")
                login = asked
                r["user"] = login[0]
                self.save()
                if r.get("remember"):           # or the wrong one would come out of the keyring the next time
                    key, name = self.own_key(r), r["name"] or r["host"]
                    self.bg(lambda: keep_secret.keep(key, name, login[1]), lambda _ok: None)
            last = own_screens.with_login(r["host"], r["port"], *login, r.get("proof", ""), known)
            return last
        return door

    def own_known(self, r, proof):
        """Remember the certificate that a computer had at the first login."""
        r["proof"] = proof
        self.save()

    @staticmethod
    def own_key(r):
        """The name under which the keyring has the password of a saved connection. It holds the address, so a password never goes to another computer after a change."""
        return f"remote:{r['type']}:{r.get('user', '')}@{r['host']}:{r['port']}"

    # -- changes

    def own_hide(self, i):
        """It stays under Saved Remotes."""
        self.cfg["remotes"][i]["in_list"] = False
        self.pointed = None
        self.save()
        self.rebuild_tree()
        self.say("It is still under Saved Remotes. The tick there brings it back")

    def own_remove(self, i):
        r = self.cfg["remotes"][i]
        if self.ask(f"Remove {r['name'] or r['host']}?", "This forgets its address and its login. Nothing changes on that computer.", "Remove"):
            for n in [n for n in self.panes if n.startswith("remote|")]:       # all of them, because their numbers shift
                self.panes[n].shut()
            del self.cfg["remotes"][i]
            self.bg(lambda: keep_secret.forget(self.own_key(r)), lambda _r: None)
            self.pointed = None
            self.save()
            self.go("remotes")
            self.rebuild_tree()

    def own_trust(self, i):
        """Forget the certificate, because the person knows why it has changed."""
        self.cfg["remotes"][i].pop("proof", None)
        self.save()
        self.go(f"remoteset|{i}")
        self.say("Forgotten. The next connection trusts the computer that answers then")
