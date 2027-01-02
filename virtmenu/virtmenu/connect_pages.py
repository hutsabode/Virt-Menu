"""The page Connect: the computers on the network, one login for all that are chosen, and what became of each one. And the page that finds out what is wrong with a
connection. connect.py does the work."""
import getpass
import os

from gi.repository import Gdk, GLib, Gtk

from . import connect, core, home_pages, in_vm, network_scan, pairing, show_code, ssh_there
from .cards import Card, file_card, yes_or_cancel
from .connect_terminal import StepsTerminal
from .debug import log
from .share_others_pages import firewall_on
from .ssh_server import PAIRING_NOTE
from .ui import Form, Page, Table, button, clear, label, make_menu, open_menu, row

# What the person is asked for a computer that refused the login, in place of the plain failure
ASKS_LOGIN = ("login", "sudo")
CLOSES = 2500               # milliseconds between the last step that worked and the end of its terminal, to read it


class ConnectPages:
    """A part of the window."""
    net_found = None                            # the computers of the last look at the network, None before the first
    net_looking = False
    net_ticked = ()                             # the addresses of those that are ticked
    net_known = {}                              # {address: the connection that leads there already}
    net_busy = False                            # something is being done. Not while a terminal waits for the person at its prompt
    taking = False                              # computers that others have added are being taken over
    net_page = None                             # the parts of the open page: (table, the line about the search)
    # A round: the chosen computers one after the other, each in a terminal of its own, see page_connsteps(). A job is (target, password, what the person has agreed to there).
    net_queue = ()                              # the jobs that still wait
    net_now = None                              # the job whose terminal is open
    net_term = None                             # that terminal
    net_total = 0                               # how many computers the round has
    net_made = ()                               # those that worked
    net_failed = {}                             # {address: the job that failed}, for the next click on Connect. Its password is in memory only, until it worked or the window closes
    net_how = True, "", None                    # share, instead and then, see net_run()
    net_command = ""                            # what the person can run on that computer when it takes no passwords, see connect.by_hand()
    net_line = None                             # the line above the terminal

    # -- the button below the list

    def net_button(self):
        """A click on Connect. What failed the last time gets a new attempt, with the same login. Otherwise look at the network, and open the page only when there is a
        computer that could be added. If there is none, a line at the bottom says so, and the connections that are lost are tried again."""
        if self.net_busy:                       # the person wants to see how far it is
            self.go("connsteps")
            return
        if self.net_term and self.net_term.at_prompt:       # the person has put something right there
            self.net_attempt(self.net_now)
            return
        if self.net_failed:
            self.net_run(list(self.net_failed.values()), self.net_how[0])
            return
        self.net_look(self.net_new_or_not)

    def net_new(self):
        """The computers that are new: with SSH, not connected yet, and not left out by the person before. VMs don't count, because those of a connected computer are
        in the list anyway. The page has them all."""
        return [c for c in self.net_found or () if c["ssh"] and not c["vm"] and c["address"] not in self.net_known and (c["card"] or c["address"]) not in self.cfg["connect_not"]]

    def net_new_or_not(self):
        """The network was looked at after a click on the button."""
        new = self.net_new()
        if new:
            self.go("connect")
            return
        self.poll_now()
        n = len([u for u in self.cfg["connections"] if "+ssh" in u])
        self.say("No new computers on the network. " + (f"{n} connected" if n else "Right-click Connect for all that were found, or to add one outside this network"))

    def net_menu(self, event=None, widget=None):
        """The right-click menu of that button."""
        m = make_menu([("Choose computers on this network…", lambda: self.go("connect"), True), ("Add computers outside this network…", lambda: self.go("connect|outside"), True),
                       ("Add screens (VNC), USB devices and calling home to all connected computers…", lambda: self.go("pieces"), True), ("Add a computer that has only VNC…", lambda: self.go("newremote|vnc"), True),
                       ("Let a Windows computer call home, from anywhere…", lambda: self.go("winhome"), True), None,
                       ("Settings…", lambda: self.go("connections"), True)], widget or self)
        if event:
            open_menu(m, event, widget)
        else:
            m.popup_at_widget(widget, Gdk.Gravity.NORTH_WEST, Gdk.Gravity.SOUTH_WEST, None)
        self.open_menu = m

    # -- the page

    def page_connect(self, outside=""):
        """Choose computers, type one login, and press Connect. outside: only for computers that are not on the local network, so without the list."""
        p = Page("Computers outside this network", "Shows the VMs of computers elsewhere, such as at another house or a rented server. Each one needs an SSH server that can be reached from here, for example through a "
                 "port that its router passes on, or through a VPN. The first login trusts the computer that answers at that address, so type the address with care.") if outside else Page("Connect", "Shows the VMs of other computers in the list on the right, beside those of this one. Tick the computers and type a login. You need it only once: "
                 "virtual-virtman then makes an SSH key, puts it in place on each computer, and sets up what is missing there. The password is not saved.")
        self.net_page = None
        table = None if outside else Table(["", "Computer", "Address", "What it is", "Status"], [], ticks={0: self.net_tick}, on_open=lambda c: self.net_tick(c, c["address"] not in self.net_ticked), height=200)
        line = label("", "dim-label")
        if table:
            p.add_row(table)
            p.add_row(row(button("Look again", self.net_look), line))
        f = p.add_row(Form())
        f.entry("more", "Addresses", "", "Several with a space between them. A port goes behind a colon. Examples: office.example.com, 203.0.113.7:2222") if outside else f.entry("more", "Another computer", "", "One that is not in the list: its name or address. Several with a space between them. Examples: tower, 192.168.1.20, tower:2222")
        f.entry("account", "User name", self.cfg.get("connect_account") or getpass.getuser(), "An account on those computers. Where it is another one, virtual-virtman asks again for that computer.")
        f.entry("password", "Password", "", "Nothing of virtual-virtman has to be installed there. Only computers that have it can do without the password: leave it empty, and they show a code to type here. When nobody is logged in to the desktop there, run virtmenu-pair in a terminal on it first.", secret=True)
        f.combo("manager", "Manage their VMs as", [("virtmenu", "virtmenu, an account only for this"), ("root", "root, with access to everything"), ("", "The account above")], self.cfg["connect_as"],
                "virtual-virtman logs in with the account above, which has to be root or may use sudo. It creates the account virtmenu there, which only lets a key in and may only manage VMs. "
                "That is still a lot: whoever has the key can give a VM that computer's disks. To undo it there: sudo pkill -u virtmenu; sudo userdel -r virtmenu")
        f.check("screen", "Show their own screens, too", self.cfg.get("connect_screen", True),
                "A click on a computer's line then shows its desktop, with mouse and keyboard, also while it is locked. virtual-virtman puts a small VNC server there for it, which only answers through SSH: no port "
                "is opened. Whoever manages its VMs can use its desktop, too. For a port for other viewers, right-click Connect.")
        f.check("usb", "Use their USB devices, too", self.cfg.get("connect_usb", True), connect.PIECES["usb"].what)
        home_pages.add_rows(self, f)
        f.check("share", "Let all connected computers see each other's VMs, and those of this one", self.cfg.get("connect_share", True),
                "Every computer then shows the same list in its own virtual-virtman. Each of them can also log in to all others, so somebody who breaks into one gets into all." + (" A computer outside can be seen by the others, but can't reach into this network, so it sees none of them." if outside else ""))
        go = button("Connect", lambda: self.net_start(f), "suggested-action")
        p.add_row(row(go, button("Connections…", lambda: self.go("connections"), tip="The computers that are connected, and this computer's key")))
        for grid_child in f.get_children():     # Enter in the password field is the same as the button
            if isinstance(grid_child, Gtk.Entry) and not grid_child.get_visibility():
                grid_child.connect("activate", lambda _e: go.clicked())
                self.net_secret = grid_child
        self.net_page = table, line
        p.after_show = [self.net_show]
        if self.net_found is None and not outside:
            self.net_look()
        return p

    def net_open(self):
        """The parts of the page while it is open, else None. The work goes on without it."""
        return self.net_page if (self.current or "").split("|")[0] == "connect" else None

    def page_connsteps(self):
        """The terminal of the computer that is being connected, with every step. There is no field for a login here: once it is typed, the page Connect has done its part."""
        p = Page("Connecting", "virtual-virtman connects one computer after the other, and shows every step here. After a success the terminal closes by itself. When a step fails, you get a prompt there to put "
                 "it right. The command exit checks whether everything is configured and closes the terminal. Then the next computer follows.")
        self.net_line = p.add_row(label(""))
        term = self.net_term
        if term:
            if term.get_parent():               # this page is open already and is made anew, so the terminal still stands in the old one
                term.get_parent().remove(term)
            p.add_row(term, True)
        if self.net_command:
            p.add_row(row(button("Copy the command", lambda: (Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(self.net_command, -1), self.say("Copied. Run it on the other computer")), "suggested-action"),
                          button("Save it as a file…", self.net_save_command, tip="To carry it to the other computer, for example on a USB stick")))
        p.add_row(row(button("Close this terminal", self.net_close, tip="The same as the command exit at its prompt")))
        # The page goes when another one opens, but the terminal and the prompt in it stay
        p.connect("destroy", lambda _p: term and term.get_parent() is p.box and p.box.remove(term))
        p.after_show = [self.net_show, lambda: term and term.at_prompt and term.grab_focus()]
        return p

    def net_show(self):
        """Bring the open page in line with what is known."""
        if self.current == "connsteps" and self.net_line:
            if self.net_now:
                at = self.net_total - len(self.net_queue)
                wait = ", ".join(t.name or t.address for t, *_x in self.net_queue)
                t = self.net_now[0]
                self.net_line.set_text((f"Computer {at} of {self.net_total}: " if self.net_total > 1 else "") + (t.name or t.address) + (f". Then {wait}" if wait else "") +
                                       (". It is not connected yet. The terminal shows why" if self.net_term and self.net_term.at_prompt else ""))
            else:
                self.net_line.set_text("All together")
            return
        if not self.net_open():
            return
        table, line = self.net_page
        found = self.net_found or []
        if table:
            table.fill([(("1" if c["address"] in self.net_ticked else "0", c["name"].removesuffix(".local") or self.cfg["computers"].get(self.net_known.get(c["address"])) or "No name", c["address"],
                      ("A VM" if c["vm"] else "A computer") + (f" with {c['system']}" if c["system"] else ""),
                      "Connected" if c["address"] in self.net_known else "Ready, with a code" if c.get("code") else "Ready to connect" if c["ssh"] else "No SSH server"), c) for c in found])
        line.set_text("Looking for computers…" if self.net_looking else f"{len(found)} found on the local network" + self.net_first_step(found) if found else "No other computer answered. Type its name or address below.")

    def net_first_step(self, found):
        """What has to be done by hand on computers without an SSH server. It is the only thing, because nothing gets in there before that. A plain desktop system has none."""
        return ". Where it says No SSH server, run this there once: sudo apt install openssh-server" if any(not c["ssh"] and not c["vm"] and not c.get("code") for c in found) else ""

    def net_tick(self, c, on):
        """A click on a box, or a double click on the line."""
        self.net_ticked = {*self.net_ticked, c["address"]} if on else {a for a in self.net_ticked if a != c["address"]}
        if on and not c["ssh"]:
            self.say(f"{c['name'] or c['address']} has no SSH server yet. On that computer: sudo apt install openssh-server")
        for r in self.net_page[0].store:        # only the box: filling the list anew would scroll it back to its start
            if r[self.net_page[0].n]["address"] == c["address"]:
                r[0] = "1" if on else "0"

    def net_look(self, then=None):
        """Look at the network, in the background. It takes a few seconds. then: a function for the end."""
        if self.net_looking:
            return
        self.net_looking = True
        uris = list(self.cfg["connections"])

        def look():
            return network_scan.look(), {ssh_there.reaches(u)[1]: u for u in uris if "+ssh" in u}

        def done(got):
            self.net_looking = False
            self.net_found, self.net_known = got
            self.net_show()
            if then:
                then()

        def failed(e):
            self.net_looking = False
            self.net_show()
            self.message("The network could not be searched.", str(e))
        self.bg(look, done, "Looking for computers on the network", failed)
        self.net_show()

    # -- a round

    def net_start(self, f):
        """The button Connect."""
        if self.net_busy:
            self.say("The last computers are still being connected")
            return
        a = f.answers()
        account = a["account"].strip()
        if not account:
            self.message("Type a user name first.")
            return
        manager = a["manager"] or account
        try:
            targets = [connect.typed(x, account, manager) for x in a["more"].replace(",", " ").split()]
        except core.HostError as e:
            self.message("That is no computer.", str(e))
            return
        by = {c["address"]: c for c in self.net_found or ()}
        ticked = self.net_ticked if self.net_page[0] else ()        # the page for computers outside has no list
        chosen = [connect.Target(x, by[x]["name"].removesuffix(".local") if x in by else "", account, manager) for x in sorted(ticked)]
        targets = [*chosen, *(t for t in targets if t.address not in ticked)]
        if not targets:
            self.message("Tick a computer in the list first, or type its name." if self.net_page[0] else "Type the address of a computer first.")
            return
        if ticked:                              # those that were left out are not new any more, so the button does not open this page for them again
            self.cfg["connect_not"] = [c["card"] or c["address"] for c in self.net_found if c["address"] not in ticked and c["address"] not in self.net_known]
        home = home_pages.chosen(self, a)
        if home is False:
            return
        self.cfg.update(connect_account=account, connect_as=a["manager"], connect_share=a["share"], connect_screen=a["screen"], connect_usb=a["usb"])
        self.save()
        self.net_secret.set_text("")            # it is on its way now, and not needed on the screen any more
        self.net_run([(t, a["password"], frozenset([n for n in ("screen", "usb") if a[n]] + ([home] if home else []))) for t in targets], a["share"])

    def net_run(self, jobs, share, instead="", then=None):
        """Set up these computers, one after the other, so that the person can follow each one and put it right. share: let them all see each other at the end. instead: the
        connection that a repair is about. then: a function for the end."""
        self.net_queue, self.net_total, self.net_made, self.net_failed = list(jobs), len(jobs), [], {}
        self.net_how = share, instead, then
        self.net_shut()                         # one from before, whose prompt was left open
        self.go("connsteps")
        self.net_next()

    def net_next(self):
        """The next computer, in a new terminal. After the last one, let them see each other."""
        self.net_shut()
        self.net_command = ""
        if self.net_queue:
            self.net_attempt(self.net_queue.pop(0))
        elif self.net_how[0] and self.net_made:
            self.net_now = None
            self.net_share(self.net_made)
        else:
            self.net_over()

    def net_open_term(self):
        """A new terminal, on the page if that is open. A person who has gone to another page meanwhile is left alone there."""
        self.net_term = StepsTerminal(self.net_left)
        if self.current == "connsteps":
            self.go("connsteps")

    def net_shut(self):
        """The terminal goes. Not at once, because this can be called while it still tells of its end."""
        term, self.net_term = self.net_term, None
        if term:
            term.stop()
            term.hide()
            GLib.idle_add(lambda: term.destroy() and False)

    def net_step(self, term, kind, text):
        """Show a step, if that terminal is still the open one. The log keeps it, too, because the terminal closes."""
        log.info("Connect: %s: %s", kind, text)
        if term is self.net_term and term:
            term.step(kind, text)

    def net_attempt(self, job):
        """Try one computer. What it lacks is asked for, and then this goes on in the same terminal, until it works or the person gives up."""
        t, _password, _may = job
        instead = self.net_how[1]
        self.net_now, self.net_busy, self.net_command = job, True, ""
        if self.net_term:                       # again: after an answer, or after the person has put something right
            self.net_term.stop()
            self.net_term.step("head", "A new attempt")
        else:
            self.net_open_term()
        self.net_failed = {a: j for a, j in self.net_failed.items() if a != t.address}
        self.net_show()
        term, got = self.net_term, []

        def work():
            connect.connect_all([job], lambda _t, _text: None, lambda _t, what: got.append(what),
                                lambda _t, kind, text: GLib.idle_add(lambda: self.net_step(term, kind, text) and False))
            return self.net_known_as(got[0], instead) if isinstance(got[0], connect.Made) else ""

        def done(uri):
            if uri:
                self.net_worked(got[0], uri)
                return
            more = self.ask_for_more([(job, got[0])])
            if more:
                self.net_attempt(more[0])
            else:
                self.net_give_up(job, got[0])
        self.bg(work, done, f"Connecting {t.name or t.address}", lambda e: self.net_give_up(job, connect.Trouble("other", str(e))))

    def net_save_command(self):
        """The command as a script, for a computer to which nothing can be pasted."""
        dlg = file_card("Save the command", self, Gtk.FileChooserAction.SAVE)
        yes_or_cancel(dlg, "Save")
        dlg.set_current_name("virtmenu-connect.sh")
        path = dlg.get_filename() if dlg.run() == Gtk.ResponseType.OK else ""
        dlg.destroy()
        if path:
            try:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(f"#!/bin/sh\n# Lets the virtual-virtman of another computer manage the VMs here. Run it once on the computer to be connected: sh {os.path.basename(path)}\n{self.net_command}\n")
            except OSError as e:
                self.message("The file could not be saved.", str(e))
                return
            self.say(f"Saved. On the other computer: sh {os.path.basename(path)}")

    def net_known_as(self, made, instead):
        """The connection for a computer: an older one that leads to the same place, or the new one. Looks up names, so not for the thread of the window."""
        have = {ssh_there.reaches(u): u for u in self.cfg["connections"] if "+ssh" in u and u != instead}
        return have.get(ssh_there.reaches(made.uri), made.uri)

    def net_worked(self, made, uri):
        """A computer is connected: it shows in the list at once, and its terminal closes a moment later."""
        self.net_made = [*self.net_made, made]
        self.net_add(made, uri, self.net_how[1])
        GLib.timeout_add(CLOSES, lambda: self.net_next() and False)

    def net_give_up(self, job, trouble):
        """A step failed: the person gets a prompt, and until that is closed the other computers wait."""
        t, password, _may = job
        self.net_busy = False
        self.net_failed = {**self.net_failed, t.address: job}
        self.net_step(self.net_term, "bad", str(trouble))
        if trouble.kind == "nopassword":
            self.net_command = connect.by_hand(t, ssh_there.make_key()[0])
            if self.current == "connsteps":     # anew, with the buttons for it
                self.go("connsteps")
        self.net_term.prompt(t, password, trouble, self.net_command)
        self.net_show()
        GLib.idle_add(lambda: self.say(f"{t.name or t.address} is not connected. The terminal on the page Connect shows why") and False)       # after the line about the work itself

    def net_left(self):
        """The person typed exit at the prompt. When everything is configured now, this computer is done. If not, it stays as failed until the next click on Connect. Either
        way the next one follows, and nobody is held at a prompt that they have just left."""
        job, term, instead = self.net_now, self.net_term, self.net_how[1]
        self.net_busy = True
        self.net_show()

        def work():
            made = connect.is_set_up(job[0], lambda _text: None, lambda kind, text: GLib.idle_add(lambda: self.net_step(term, kind, text) and False))
            return made, self.net_known_as(made, instead)

        def done(got):
            self.net_failed = {a: j for a, j in self.net_failed.items() if a != job[0].address}
            self.net_worked(*got)

        def failed(e):
            self.net_step(term, "bad", f"Not connected: {e}")
            GLib.timeout_add(2 * CLOSES, lambda: self.net_next() and False)
        self.bg(work, done, f"Checking {job[0].name or job[0].address}", failed)

    def net_close(self):
        """The button Close this terminal."""
        if self.net_term and self.net_term.at_prompt:
            self.net_term.stop()
            self.net_left()
        else:
            self.say("This computer is still being set up. The terminal closes when that is done")

    def net_over(self):
        """The round is over: back to the VMs, which are what the person wanted to see."""
        self.net_busy, self.net_now = False, None
        self.net_shut()
        then = self.net_how[2]
        if self.current == "connsteps":
            self.go(self.first_page())
        worked = ", ".join(m.name for m in self.net_made)
        failed = ", ".join(t.name or t.address for t, *_x in self.net_failed.values())
        GLib.idle_add(lambda: self.say(" ".join(x for x in (f"Connected: {worked}." if worked else "", f"Not connected: {failed}. Connect makes a new attempt." if failed else "") if x)) and False)
        if then:
            then()

    def net_add(self, m, uri, instead):
        """Take a computer that works into the list. uri: its connection, which can be an older one that leads to the same place."""
        self.cfg["computers"] = {**self.cfg["computers"], uri: m.name}
        self.cfg["logins"] = {**self.cfg["logins"], uri: m.target.account}
        if m.target.account != "root":          # the login that worked is the best suggestion for the next one. Root's password works nowhere on Ubuntu
            self.cfg["connect_account"] = m.target.account
        now = [uri if u == instead else u for u in self.cfg["connections"]]
        self.set_connections(list(dict.fromkeys([*now, uri])), None)
        self.net_known = {**self.net_known, m.way["address"]: uri}
        self.net_ticked = {a for a in self.net_ticked if a not in (m.target.address, m.way["address"])}

    def ask_for_more(self, failed):
        """Ask the person for what a computer lacked: the right to install programs or to change its settings, or another login. failed: [(job, Trouble)].
        Returns the jobs to try again. Whatever the person declines stays as it failed, with its reason in the terminal."""
        again = []
        for (t, password, may), e in failed:
            name = t.name or t.address
            if e.kind in ("missing", "python") and "install" not in may:
                what = "libvirt and QEMU, which run the VMs," if e.kind == "missing" else "Python, which the setup needs,"
                if self.ask(f"Install programs on {name}?", f"{what} are missing there.".replace("Python, which the setup needs, are", "Python, which the setup needs, is") +
                            f" virtual-virtman can install them now from that system's own sources. That can take several minutes and downloads some hundred megabytes.\n\nWithout them, {name} can't show any VMs.", "Install"):
                    again.append((t, password, may | {"install"}))
            elif e.kind == "root" and "root" not in may:
                said = self.ask(f"Let root log in on {name}?", f"The settings of its SSH server refuse every login as root. virtual-virtman can allow it with a key, in a file of its own: /etc/ssh/sshd_config.d/00-virtmenu.conf. "
                                f"Root's password stays refused.\n\nWhat may happen: somebody who gets hold of this computer's key can do anything on {name}. Deleting that file takes it back.\n\n"
                                f"The other way is to manage the VMs as {t.account}, without root.", "Allow root", other=f"Use {t.account}" if t.account != "root" else "")
                if said == "other":
                    again.append((t._replace(manager=t.account), password, may))
                elif said:
                    again.append((t, password, may | {"root"}))
            elif e.kind == "code":
                got = self.ask_code(e.asker.name, e)
                if got == "login":              # the next attempt fails for lack of a password, and then the window asks for the login
                    again += self.ask_for_more([((t, password, may), connect.Trouble("login", ""))])
                elif got:
                    again.append((t, password, frozenset(m for m in may if not isinstance(m, pairing.Answer)) | {pairing.Answer(e.asker, got)}))
            elif e.kind in ASKS_LOGIN:
                usual = self.cfg.get("connect_account") or "root"
                # Not root again when root was refused: Ubuntu refuses root's password, also the right one, so the question would come back for ever
                suggested = t.account if t.account != "root" else usual if usual != "root" else getpass.getuser()

                def fill(f, e=e, suggested=suggested):
                    text = label(str(e))
                    f.attach(text, 0, -1, 2, 1)
                    f.entry("account", "User name", suggested, "" if e.kind == "login" else "An account that may use sudo there.")
                    secret = f.entry("password", "Password", "", secret=True)
                    secret.connect("activate", lambda w: w.get_ancestor(Card).response(Gtk.ResponseType.OK))       # Enter is the same as the button
                a = self.ask_form(f"Log in to {name}" + (" with a normal account" if t.account == "root" else ""), fill, "Log in")
                if a and a["account"].strip():
                    account = a["account"].strip()
                    again.append((t._replace(account=account, manager=account if t.manager == t.account != "root" else t.manager), a["password"], may))
        return again

    def ask_code(self, name, trouble):
        """Ask for the code that a computer shows now. Returns the code, "login" when the person rather logs in, or "". The code itself is never shown on this side, because
        typing it proves that the person can see the other screen."""
        dlg = Card(f"Type the code that {name} shows", self)
        box = dlg.get_content_area()
        box.add(label((str(trouble) + "\n\n" if str(trouble) else "") + f"It is in a window on the desktop of {name}, which also shows over VNC, RDP or MeshCentral, or in the terminal where "
                      "virtmenu-pair runs."))
        code = Gtk.Entry(input_purpose=Gtk.InputPurpose.DIGITS, max_length=pairing.DIGITS + 3, width_chars=12, halign=Gtk.Align.START, margin_top=14)
        code.connect("activate", lambda _w: dlg.response(Gtk.ResponseType.OK))
        box.add(code)
        yes_or_cancel(dlg, "Connect", other="Log in with a password")
        dlg.show_all()
        code.grab_focus()
        said, text = dlg.run(), code.get_text()
        dlg.destroy()
        if said == Gtk.ResponseType.OK and text.strip():
            return text
        trouble.asker.close()                   # takes the code off the other screen
        return "login" if said == Gtk.ResponseType.NO else ""

    def net_share(self, made, asked=False):
        """Let all connected computers see each other. Those that were connected before take part, too. asked: the person has agreed that this computer takes part."""
        new = {m.way["address"] for m in made}
        uris = {u: self.cfg["logins"].get(u, "") for u in self.cfg["connections"] if "+ssh" in u}
        self.net_busy = True
        if not self.net_term:
            self.net_open_term()
        self.net_show()
        term = self.net_term
        self.net_step(term, "head", "Letting the computers see each other's VMs")

        def work():
            others = [connect.target_of(u, who) for u, who in uris.items() if ssh_there.reaches(u)[1] not in new]
            return connect.share(made, others, lambda _address, kind, text: GLib.idle_add(lambda: self.net_step(term, kind, text) and False))

        def done(wrong):
            lacks = wrong.pop(connect.HERE, "")
            if lacks and not asked and self.ask("Share the VMs of this computer, too?", "The other computers can only show the VMs of this one when they can log in here. virtual-virtman creates the account virtmenu "
                                                "for that, installs and starts an SSH server if there is none, and lets SSH through the firewall if one is on. It also opens port " + str(pairing.PORT) + " there for local networks, so that more computers can be connected with a code that this one shows.\n\nWhat may happen: with an SSH server, everyone on your network can try to log in here with the name "
                                                "and password of an account, so good passwords matter. And whoever has the key of one of the other computers can manage your VMs, "
                                                "and can see and use this computer's own screen. The page Reach this computer turns that last part off.\n\n"
                                                "Without it, you see their VMs, but they don't see yours.", "Share them"):
                self.net_over()
                self.root_steps("Sharing this computer's VMs", [(["share-vms", "on", ssh_there.make_key()[0]], None)], lambda _out: (show_code.keep_running(), self.go("connsteps"), self.net_share(made, True)))
                return
            names = {t.address: n for u, n in self.cfg["computers"].items() if (t := connect.target_of(u))}
            bad = [f"{names.get(address, address)}: {why}" for address, why in wrong.items()]
            if lacks and asked:                 # without the question, or after a no, nothing went wrong
                bad.append(f"This computer: {lacks}")
            for text in bad:
                self.net_step(term, "bad", text)
            if not bad:
                self.net_step(term, "ok", "You see the others' VMs. They don't see those of this computer, as you chose" if lacks else "The computers see each other's VMs")

            def end():
                self.net_over()
                if bad:
                    self.message("Connected, but not every computer sees the others yet.", "\n".join(bad) + "\n\nThe next time that you connect a computer, these are tried again.", Gtk.MessageType.WARNING)
            GLib.timeout_add(CLOSES, lambda: end() and False)

        def failed(e):
            self.net_over()
            self.message("The computers could not be shown to each other.", str(e))
        self.bg(work, done, "Letting the computers see each other", failed)

    # -- while the window is open

    def ask_about_port(self):
        """Once, on a computer that shares its VMs since a version before the codes: its firewall keeps the question for a code out. An update never opens a port by itself,
        so the person decides. Where sharing was turned on with this version, the question about sharing named the port already, and the note is there."""
        if self.cfg["pairing_asked"] or not pairing.shares() or os.path.exists(PAIRING_NOTE) or self.asking_sound or self.busy_for_sound():
            return
        if not firewall_on():                   # nothing is in the way. Asked again only if a firewall is turned on later
            return
        self.cfg["pairing_asked"] = True        # before the question, because the next look at the VMs comes while it is open
        self.save()
        if self.ask("Let other computers ask this one for a code?", f"This computer shares its VMs. Other computers can now be connected to it with a short code that it shows, in place of a login. Its firewall "
                    f"keeps that question out until port {pairing.PORT} is opened, for local networks only.\n\nWhat may happen: any computer on your network can then make a window with a code appear here. It gets in "
                    "only when somebody types that code there.\n\nWithout it, other computers can still be connected with a user name and password.", "Open the port"):
            self.root_steps("Opening the port for codes", [(["open-pairing"], None)], lambda _out: self.say("Other computers can ask this one for a code now"))

    def look_for_shared(self):
        """Another computer may have added itself to this one's list, through the settings, see ssh_there.add_connections()."""
        if self.taking or in_vm.SHOWN_IN:
            return
        self.ask_about_port()
        ways = [w for w in ssh_there.on_board() if w not in self.cfg["shared_seen"]]
        if ways:                                # from our own account here, see ssh_there.board()
            self.taking = True

            def done(uris):
                self.taking = False
                have = {ssh_there.reaches(u) for u in self.cfg["connections"] if "+ssh" in u}
                new = {u: w["title"] for u, w in zip(uris, ways) if u not in self.cfg["connections"] and ssh_there.reaches(u) not in have}
                self.cfg["shared_seen"] = [*self.cfg["shared_seen"], *ways]
                self.cfg["computers"] = {**self.cfg["computers"], **new}
                if new:
                    self.say(f"Connected by another computer: {', '.join(new.values())}")
                self.set_connections([*self.cfg["connections"], *new], None)
            self.bg(lambda: ssh_there.add_ways(ways), done)
        now = core.changed_outside("connections")
        if now is not None and now != self.cfg["connections"]:
            self.cfg["computers"] = {**self.cfg["computers"], **(core.changed_outside("computers") or {})}
            self.set_connections(now, None)

    # -- the menu of a computer in the list

    def computer_menu(self, uri, event=None, widget=None, rect=None):
        """The same entries for every computer."""
        name = self.hosts[uri].label
        m = make_menu([("Create a virtual machine", lambda: self.go(f"create|{uri}"), True), ("Show its own screen", lambda: self.go(f"there|{uri}"), "+ssh" in uri), ("About this computer", lambda: self.go(f"host|{uri}"), True),
                       ("Networks", lambda: self.go(f"nets|{uri}"), True), ("Storage", lambda: self.go(f"pools|{uri}"), True), None,
                       ("Find what's wrong", lambda: self.go(f"connfault|{uri}"), True), ("Connect more computers", lambda: self.go("connect"), True), None,
                       ("Disconnect…", lambda: self.disconnect_from(uri, name), True)], widget or self)
        m.connect("selection-done", lambda *_: self._mark_quietly())
        open_menu(m, event, widget, rect)
        self.open_menu = m

    def disconnect_from(self, uri, name):
        """Take a computer out of the list."""
        if self.ask(f"Remove {name} from the list?", "Its VMs go on running, and nothing on that computer changes. This computer's key stays allowed there, so connecting it again needs no password. "
                    "To take the key back from all computers at once, run this there: sudo pkill -u virtmenu; sudo userdel -r virtmenu", "Remove"):
            self.set_connections([u for u in self.cfg["connections"] if u != uri], None)
            self.net_known = {a: u for a, u in self.net_known.items() if u != uri}
            self.go(self.first_page())

    def stop_sharing(self):
        """The button Stop sharing: the account for the other computers goes."""
        if not connect.set_up_already():
            self.say("The VMs of this computer are not shared with others")
        elif self.ask("Stop sharing this computer's VMs?", "This removes the account virtmenu here, so no other computer can manage these VMs any more. You still see the VMs of the others. Every VM goes on running, and the "
                      "SSH server stays on, because you may use it for something else.", "Stop sharing"):
            self.root_steps("Removing the account virtmenu", [(["share-vms", "off"], None)], lambda _out: self.say("This computer's VMs are not shared any more"))

    # -- this computer's key

    def renew_key(self):
        """The button New key."""
        targets = [t for u in self.cfg["connections"] if (t := connect.target_of(u))]
        here = [connect.Target(connect.HERE, "", getpass.getuser(), ssh_there.ACCOUNT)] if connect.set_up_already() else []      # this computer lets the key in, too
        if not self.ask("Make a new SSH key?", (f"It replaces this computer's key on {len(targets)} connected computer{'' if len(targets) == 1 else 's'}. " if targets else "") +
                        "Do that when somebody else may have had the old one. A computer that is off now goes on accepting the old key, until you make a new one again while it is on.", "Make a new key"):
            return

        def done(wrong):
            self.message("The new key is in use." if not wrong else "The new key is in use, but not everywhere.", "\n".join(f"{a}: {why}" for a, why in wrong) or "The old one is not accepted any more.",
                         Gtk.MessageType.INFO if not wrong else Gtk.MessageType.WARNING)
        self.bg(lambda: connect.new_key([*targets, *here]), done, "Making a new SSH key")

    # -- what is wrong

    def page_connfault(self, uri):
        """Goes through the connection step by step and offers to mend what it finds."""
        name = self.hosts[uri].label if uri in self.hosts else uri
        p = Page(f"What is wrong with {name}?", "virtual-virtman tries every step of the connection, from the name to the list of VMs, and stops at the first one that fails.")
        steps = p.add_row(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8))
        steps.pack_start(label("Looking…"), False, False, 0)
        node = f"connfault|{uri}"

        def show(rows):
            if self.current != node:
                return
            clear(steps)
            way = ""
            for fine, what, text, way in rows:
                steps.pack_start(label(f"{'✓' if fine else '✗'}  {what}: {text}", *([] if fine else ["caution"])), False, False, 0)
            again = button("Look again", lambda: self.go(node))
            if all(r[0] for r in rows):
                steps.pack_start(label("The connection works."), False, False, 0)
                self.poll_now()
            kinds = {"repair": ("Repair", lambda: self.net_repair(uri)), "trust": ("Trust its new key", lambda: self.net_trust(uri)),
                     "moved": ("Use its new address", lambda: self.net_repair(uri, way.partition("|")[2]))}
            mend = kinds.get(way.partition("|")[0])
            steps.pack_start(row(*([button(mend[0], mend[1], "suggested-action")] if mend else []), again), False, False, 0)
            steps.show_all()
        self.bg(lambda: list(connect.check(uri)), show, failed=lambda e: show([(False, "The check", str(e), "")]))
        return p

    def net_repair(self, uri, address=""):
        """Set a computer up again. It asks for a password only when the key is refused. address: where the computer is now, when that has changed."""
        if self.net_busy:
            self.say("Another computer is still being connected")
            return
        t = connect.target_of(uri, self.cfg["logins"].get(uri, ""))._replace(name=self.hosts[uri].label, **({"address": address} if address else {}))

        def then():
            if self.net_failed:                 # its prompt was closed, and Connect tries again
                return
            now = next((u for u in self.cfg["connections"] if u == uri), None) or next((u for u in reversed(self.cfg["connections"]) if "+ssh" in u), None)
            if now:
                self.go(f"connfault|{now}")
            self.say("Repaired")
        self.net_run([(t, "", frozenset())], False, uri, then)

    def net_trust(self, uri):
        """The computer proves itself with another key than before."""
        t = connect.target_of(uri)
        if self.ask(f"Trust the new key of {self.hosts[uri].label}?", "Do this only when you know why it changed, for example because its system was installed anew. If you don't, another computer may pretend to be this one. "
                    "It would get the password that you type next.", "Trust it", danger=True):
            self.bg(lambda: connect.trust_again(t), lambda _r: self.net_repair(uri), "Forgetting the old key")
