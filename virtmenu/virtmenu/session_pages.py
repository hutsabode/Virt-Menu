"""The remote session: everything about one MeshCentral computer, and what can be done there, while its screen stays one click away.

It looks like the screen of a VM. The large window has the computer's screen, and the list beside it has the categories, with what is known below each, as VM Info has the hardware of a VM. A click on a
category opens it in the large window, and the first line brings the screen back, which stays connected meanwhile. Every computer has the same categories in the same order, whatever system it runs.

session.py asks the computer. That happens when its screen or one of these pages opens, and not when the cursor only passes it in the list: whoever sits there may be told, and the MeshCentral server
writes down each question. After that, only Ask again asks, because a page that changes under one's eyes can't be read."""
import time

from gi.repository import Gdk, Gtk

from . import __version__, in_vm, mesh_list, notebook, session
from .debug import log
from .menu import SESSION_PAGES
from .ui import Facts, Page, Scroll, Sunken, Table, button, label, make_menu, row, slim

try:
    from . import mesh, session_terminal
except ImportError:                             # python3-websocket is missing, and then there is no computer of MeshCentral either
    mesh = session_terminal = None

# The categories: (key, title, what its page says). Terminal, Drives and Notes are pages of their own and stand among them, see session_rows()
CATEGORIES = (("health", "Health check", "What usually goes wrong, in one look. What needs attention is marked. Click a line for more about it."),
              ("hardware", "Hardware", "What the computer is and what is built in."),
              ("disks", "Disks", "The disks, how healthy they are, and how much room is left."),
              ("network", "Network", "Its connections and addresses."),
              ("tasks", "Tasks", "What runs there now, the busiest first."),
              ("services", "Services", "What runs in the background, and whether it starts with the computer. Those that failed come first."),
              ("terminal", "Terminal", ""),
              ("drives", "Drives", ""),
              ("programs", "Programs", "What is installed there."),
              ("updates", "Updates", "What waits to be installed, as far as the computer knew when it last looked."),
              ("log", "Errors in the log", "What the system and its services reported as errors in the last 24 hours, the newest first. One that comes back again and again tells more than a single one."),
              ("people", "People there", "Who is signed in, and a message to them."),
              ("notes", "Notes", ""),
              ("power", "Power", "These reach a computer at which somebody may be working."))
ABOUT, FILES = 10, 13                           # MeshCentral's numbers for the parts of its page about a computer, its "viewmode"
OTHERS = 25                                     # so many computers stand in the menu for changing to another one. The page that lists all of them has a search
OWN = {"terminal", "drives", "notes"}           # these have a page that isn't made here
SHELLS = ((1, "Administrator"), (8, "Person signed in"))                 # MeshCentral's numbers, see session_terminal.py
WINDOWS_SHELLS = ((6, "PowerShell, administrator"), (1, "Command Prompt, administrator"), (9, "PowerShell, person signed in"), (8, "Command Prompt, person signed in"))
MAC = "virtual-virtman can't ask a Mac about itself yet. Its screen and the terminal work."


def when(seconds):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(seconds)) if seconds else ""


def by_number(table, column, key):
    """Let a click on this heading sort by the number behind the words. GTK would put 10 before 9. key: takes what the line carries."""
    def order(store, a, b, _data):
        x, y = (key(store[i][table.n] or {}) for i in (a, b))
        return (x > y) - (x < y)
    table.store.set_sort_func(column, order)


class SessionPages:
    """A part of the main window."""
    session_facts = {}                          # computer -> its session.Facts, as long as virtual-virtman runs
    session_why = {}                            # computer -> why it could not be asked, until it works
    session_asked = frozenset()                 # the computers that are being asked now

    # -- the list of categories ----------------------------------------------

    def session_rows(self, sid, node, title):
        """The column beside the list, for a computer of MeshCentral: [(id, text, icon)]. A row with an icon has its first line in bold, see lean_tree()."""
        at, known = f"{sid}|{node}", self.session_facts.get(node)
        yield f"mesh|{at}", f"{title}\nShow its screen", "computer-symbolic"
        for key, name, _why in CATEGORIES:
            under, page = known.short(key) if known else [], f"meshsee|{at}|{key}"
            if key == "health" and not known:
                under = ["Asking…" if node in self.session_asked else "Could not be asked" if node in self.session_why else "Not asked yet"]
            elif key == "terminal":
                page = f"meshterm|{at}|{self.session_shells(sid, node)[0][0]}"
            elif key == "drives":               # made elsewhere. The row is there as soon as that is
                if not hasattr(self, "page_meshdrives"):
                    continue
                page, under = f"meshdrives|{at}", [x for x in [getattr(self, "mesh_drives_line", lambda *_: "")(sid, node)] if x]
            elif key == "notes":
                about = notebook.about(f"mesh:{node}")
                page, under = f"meshnotes|{at}", [x[:60] for x in (about["client"], about["text"].strip().split("\n")[0]) if x]
            yield page, "\n".join([name, *under]), "computer-symbolic"

    def session_column(self, sid, node, title):
        """The whole column for a computer: its categories, and below them what belongs to MeshCentral as a whole."""
        rows = list(self.session_rows(sid, node, title))
        yield rows[0]
        yield "session", "Choose another client", ""        # right below the name of this one, where somebody looks who wants to leave it
        yield from rows[1:]
        yield "sep-session", "", ""
        if hasattr(self, "page_far"):           # windows of this computer there, see far_pages.py
            yield "far", "Move Programs there", ""
        yield f"meshserver|{sid}", "Settings of its server", ""
        yield from (r for r in self.mesh_links() if r[0] != "session")      # that row stands at the top here

    def session_open(self):
        """The same for the computer whose page is open, or [] without one. It counts while the cursor in the list is on a group or a server, or the list shows another group: the computer isn't in the
        list then, and its categories were gone although its screen was still there."""
        kind, *args = (self.current or "").split("|")
        c = self.mesh_computer(*args[:2]) if kind in SESSION_PAGES else None
        return list(self.session_column(args[0], c.id, f"{c.name}  ({'on' if c.on else 'off'})")) if c else []

    def session_others(self, sid, node):
        """The menu of the button with the computer's name: [(text, function)], those that are on first. The same category opens there, so that one can look at the services of several computers in a
        row."""
        kind, *rest = (self.current or "").split("|")
        rest = rest[2:] if kind != "meshterm" else None         # the kinds of terminal differ between Windows and Linux

        def there(s, c):
            self.go("|".join([kind, s, c.id, *rest]) if rest is not None else f"meshterm|{s}|{c.id}|{self.session_shells(s, c.id)[0][0]}")
        found = [(s["id"], c, mesh_list.named(c, server.computers)) for s in self.cfg["mesh"] for server in (self.mesh_servers.get(s["id"]),) for c in (server.computers if server else ()) if (s["id"], c.id) != (sid, node)]
        found.sort(key=lambda x: (not x[1].on, x[1].name.casefold()))
        return [(f"{name}  ({'on' if c.on else 'off'})", lambda s=s, c=c: there(s, c)) for s, c, name in found[:OTHERS]] + ([None] if found else []) + [("All clients…", self.session_list)]

    def session_shells(self, sid, node):
        c = self.mesh_computer(sid, node)
        return WINDOWS_SHELLS if c and session.far_mesh.windows(c) else SHELLS

    def session_mark(self, kind, args):
        """Which row of that column belongs to the open page, or None."""
        return f"meshterm|{'|'.join(args[:2])}|{self.session_shells(*args[:2])[0][0]}" if kind == "meshterm" else None

    # -- below the large window: the buttons, and this computer's programs --------

    session_strip = None                        # the widget, while a page about a computer of MeshCentral is open

    def session_place(self, node):
        """A page opens: put the buttons below it when it is about a computer of MeshCentral, and take them away otherwise."""
        kind, *args = node.split("|")
        if kind in SESSION_PAGES:
            self.session_bar(*args[:2])
        else:
            self.session_bar_away()

    def session_bar(self, sid, node):
        """What MeshCentral can do with this computer, as buttons below the large window. They are the same in the same place on every page about it and for every system, whether it is on or not, so
        that the hand finds them without looking. What can't work now says so after the click."""
        self.session_bar_away()
        c = self.mesh_computer(sid, node)
        if not c:
            return
        page = f"mesh|{sid}|{node}"
        web = lambda part: lambda: Gtk.show_uri_on_window(self, self.session_link(sid, node, part), Gdk.CURRENT_TIME)

        def type_it():
            view = self.panes.get(page)
            if view and view.pane:
                self.type_copied(view)
            else:                               # letters can only be typed where one sees where they go
                self.go(page)
                self.say("Its screen opens. Click where the text shall go, then press Type text again")
        server = lambda: self.mesh_servers[sid]
        # Made at the click, because computers come and go while the page is open
        which = button(f"Computer: {c.name}  ▾", lambda: make_menu(self.session_others(sid, node), which).popup_at_widget(which, Gdk.Gravity.NORTH_WEST, Gdk.Gravity.SOUTH_WEST, None),
                       tip="Change to another computer. The same page opens for that one")
        buttons = row(which,
            button("Screen", lambda: self.go(page), tip="See and control its screen"),
            button("Terminal", lambda: self.go(f"meshterm|{sid}|{node}|{self.session_shells(sid, node)[0][0]}"), tip="A command line there, as administrator"),
            button("Files", web(FILES), tip="Its files, on MeshCentral's own page in your web browser: look, copy there and back, rename and delete"),
            button("Message", lambda: self.go(f"meshsee|{sid}|{node}|people"), tip="Show a message on its screen"),
            button("Type text", type_it, tip="Type what you copied here, letter by letter. That works at a sign-in screen, too"),
            button("Copy to it", lambda: self.mesh_clip_put(self.panes.get(page), server(), c), tip="What you copied here can then be pasted there"),
            button("Copy from it", lambda: self.mesh_clip_get(server(), c), tip="What was copied there can then be pasted here"),
            button("Wake up", lambda: self.mesh_power(sid, c, "wake"), tip="Turn it on over the network. It has to be set up for that, and another computer with an agent has to be on near it"),
            button("Restart…", lambda: self.mesh_power(sid, c, mesh.RESTART)), button("Sleep…", lambda: self.mesh_power(sid, c, mesh.SLEEP)),
            button("Shut down…", lambda: self.mesh_power(sid, c, mesh.OFF)),
            button("Web page", web(ABOUT), tip="This computer on MeshCentral's own page, with everything that isn't here"), spacing=4)
        buttons.get_style_context().add_class("below-drawing")
        self.fold_strip_of(buttons, 3, self.report_buttons(list, lambda _app, _uri: self.session_report(sid, c)))          # the computer's name, Screen and Terminal stay in every window, see folding.py
        self.session_strip = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin_start=8, margin_end=8, margin_top=4, no_show_all=True)
        self.session_strip.pack_start(buttons, False, False, 0)
        buttons.show_all()
        self.notes.pack_start(self.session_strip, True, True, 0)
        self.session_strip.set_visible(not self.full)
        self.fold_strip()

    def session_link(self, sid, node, part):
        """The address of one part of MeshCentral's page about a computer. It wants the computer's number without what kind it is and its domain: node/domain/number."""
        return f"{self.mesh_settings(sid)['url']}?viewmode={part}&gotonode={node.split('/', 2)[2]}"

    def session_icons(self, sid, node):
        """Put the Move screen for this one computer below its screen and the buttons: the monitors of this computer with the icons of its programs, and beside them those of the client. A click on a
        program and one on the client's monitor sends it there, and dragging works as well. It is the Move screen itself, so that both look and work alike, see ProgramsPages.page_programs()."""
        if not self.session_strip or in_vm.SHOWN_IN:        # in there, this virtual-virtman is inside another one's screen. Programs are moved in the first one
            return
        p = self.page_programs(mesh=True, only=(sid, node))
        box = p.box                             # without the page around it, which would scroll inside of the part that scrolls already
        box.get_parent().remove(box)
        p.destroy()
        box.set_property("margin", 0)
        box.set_margin_top(4)
        slim(box)
        self.session_strip.pack_start(box, True, True, 0)
        box.show_all()
        self.fold_strip()

    def session_bar_away(self):
        """Another page opens."""
        if self.session_strip:
            strip, self.session_strip = self.session_strip, None
            strip.destroy()

    # -- asking ---------------------------------------------------------------

    def session_ask(self, sid, node, again=False):
        """Ask the computer about itself in the background. again: also when its answer is there already."""
        c, server = self.mesh_computer(sid, node), self.mesh_servers.get(sid)
        if not c or not c.on or not session.known(c) or node in self.session_asked or not again and (node in self.session_facts or node in self.session_why):
            return
        self.session_asked = self.session_asked | {node}

        def over():
            self.session_asked = self.session_asked - {node}
            self.rebuild_parts()
            kind, *args = (self.current or "").split("|")
            if kind == "meshsee" and args[1] == node and args[2] not in ("tasks", "services", "programs", "people"):     # those have their own lists, or a field in which something may be typed
                self.go(self.current)

        def got(facts):
            self.session_facts = {**self.session_facts, node: facts}
            self.session_why = {k: v for k, v in self.session_why.items() if k != node}
            over()

        def failed(e):
            self.session_why = {**self.session_why, node: str(e)}
            over()
        self.rebuild_parts()
        self.bg(lambda: session.facts(server, c), got, failed=failed)

    # -- the pages -------------------------------------------------------------

    def page_session(self):
        """The button Remote Session, when no computer is chosen: all that can be reached."""
        p = Page("Choose a client", "These are all computers of MeshCentral. Open one, and its screen appears here, and the list beside it has everything about it: health, hardware, tasks, services, a terminal and more.")
        rows = [(s, c) for s in self.cfg["mesh"] for server in (self.mesh_servers.get(s["id"]),) for c in (server.computers if server else ())]
        if not rows:
            p.add_row(label("No computer is there yet. They come from a MeshCentral server, with a small program on each computer."))
            p.add_row(row(button("MeshCentral", lambda: self.go("meshes"), "suggested-action")))
            return p
        rows.sort(key=lambda x: (not x[1].on, x[1].name.casefold()))
        t = Table(["Computer", "State", "Last on", "Belongs to", "System", "Group"], [((c.name, "on" if c.on else "off", "now" if c.on else when(c.last), notebook.about(f"mesh:{c.id}")["client"], c.system, c.group or mesh_list.NO_GROUP), f"mesh|{s['id']}|{c.id}") for s, c in rows],
                  on_open=self.go)
        t.select(0)
        p.add_row(t, True)
        p.add_row(row(button("Open", lambda: self.go(t.selected) if t.selected else self.say("Click a computer in the list first."), "suggested-action")))
        return p

    def session_button(self):
        """The button Remote Session below the lists: to the computer that is chosen in the list of MeshCentral. Otherwise, and when a session is open already, the page that lists them, because somebody
        who presses it then wants another one. It went to the last computer by itself once, and nobody saw how to get to the others."""
        at = self.chosen() if self.listing == "mesh" else None
        if at and at.startswith("mesh|") and (self.current or "").split("|")[0] not in SESSION_PAGES:
            self.go(at)
        else:
            self.session_list()

    def session_list(self):
        """All computers, to choose one."""
        self.show_list("mesh")
        self.retry_mesh()
        self.go("session")

    def session_begin(self, sid, node):
        """The screen or a page of a computer opens."""
        self.session_ask(sid, node)

    def session_gone(self, sid):
        """Why a computer isn't there. Without a connection to the server nobody knows whether it is gone, so then the server's trouble is said."""
        server = self.mesh_servers.get(sid)
        return "This computer is not on the server any more." if server and server.connected and server.listed else self.mesh_says(server, sid in self.mesh_off)

    def page_meshsee(self, sid, node, what):
        """One category of a computer."""
        c, title, why = self.mesh_computer(sid, node), *next((t, w) for k, t, w in CATEGORIES if k == what)
        if not c:
            return Page("MeshCentral", self.session_gone(sid))
        self.session_begin(sid, node)
        p = Page(f"{title}: {c.name}", why)
        known = self.session_facts.get(node)
        if not c.on:
            p.add_row(label(f"{c.name} is off, or its agent has no connection." + (" What stands here is from before." if known and what not in ("tasks", "services", "programs") else ""), "caution"))
            if what != "power":
                p.add_row(row(button("Wake it up", lambda: self.mesh_power(sid, c, "wake"))))
        if what in ("tasks", "services", "programs", "people", "power"):
            getattr(self, f"see_{what}")(p, sid, c)
            return p
        if not session.known(c):
            p.add_row(label(MAC, "caution"))
        elif node in self.session_asked:
            p.add_row(label(f"Asking {c.name}… This takes some seconds." if not known else "Asking again…"))
        elif node in self.session_why:
            p.add_row(label(self.session_why[node], "caution"))
        text = lambda: ""
        if known:
            text = getattr(self, f"see_{what}")(p, known, sid, c)
            p.add_row(label(f"{c.name} said this at {when(known.at)}.", "dim-label"))
        self.session_low(p, sid, c, lambda: self.session_ask(sid, node, True) or self.go(self.current), text)
        return p

    def session_low(self, p, sid, c, again, text):
        """The line of buttons that ends every one of these pages: the same four in the same order. text: a function that gives the page as text, for a message to the client or a ticket."""
        def copy():
            words = text()
            if words:
                Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(f"{p.title}\n{words}\n", -1)
            self.say("Copied" if words else "There is nothing to copy yet")
        save, report = self.report_buttons(list, lambda _app, _uri: self.session_report(sid, c))
        report.set_tooltip_text("Copy a short report about this computer and what it answered, to paste into a chat. It has its name, addresses and serial numbers in it")
        p.add_row(row(button("Ask again", again, "suggested-action"), button("Copy", copy, tip="Copy this page as text"), report, save))

    def session_report(self, sid, c):
        """What is needed to find a fault in these pages. It is made here and returned as a function, because report_buttons() wants it so."""
        known, server = self.session_facts.get(c.id), self.mesh_servers.get(sid)
        out = [f"Remote session report, virtual-virtman {__version__}", f"Page: {(self.current or '').split('|')[0]} {(self.current or '').split('|')[-1]}",
               f"Computer: {c.name}, {c.system or 'system unknown'}, agent kind {c.kind}, caps {c.caps}, {'on' if c.on else 'off'}", f"Server: {'connected' if server and server.connected else self.mesh_says(server)}",
               self.volume_text(self.volume_of(f"mesh|{sid}|{c.id}")),
               f"Last question: {session.LATEST.get(c.id, 'none yet')}", f"Last failure: {self.session_why.get(c.id, 'none')}"]
        if known:
            out += [f"Facts from {when(known.at)}", *(f"  {'! ' if bad else '  '}{a}: {b}" for a, b, bad, _p in known.health()), "Hardware", *(f"  {a}: {b}" for a, b in known.hardware()),
                    "Not answered: " + ("; ".join(" ".join(m) for m in known.missing) or "nothing"), "What came: " + ", ".join(f"{k} {len(v)}" for k, v in known.got.items())]
        return lambda: "\n".join(out)

    # -- pages out of the facts. Each fills the page and returns a function for its text

    def see_health(self, p, known, sid, c):
        rows, n = known.health(), known.troubles()
        p.add_row(label(f"{session.many(n, 'thing')} to look at." if n else "All good.", "caution" if n else ""))
        p.add_row(Facts([(a, b, lambda page=page: self.go(f"meshsee|{sid}|{c.id}|{page}"), bad) for a, b, bad, page in rows]))
        return lambda: "\n".join(f"{'! ' if bad else '  '}{a}: {b}" for a, b, bad, _page in rows)

    def see_hardware(self, p, known, _sid, _c):
        rows = known.hardware()
        p.add_row(Facts([(a, b, None, False) for a, b in rows]))
        return lambda: "\n".join(f"{a}: {b}" for a, b in rows)

    def see_disks(self, p, known, _sid, _c):
        drives, volumes = known.disk_rows()
        p.heading("Room")
        p.add_row(Facts([(a, b, None, bad) for a, b, bad in volumes]))
        p.heading("Disks")
        p.add_row(Facts([(a, b, None, bad) for a, b, bad in drives]))
        if not known.smart:
            p.add_row(label("The disks can't say how healthy they are, because the program smartmontools is not installed there.", "dim-label"))
        return lambda: "\n".join(f"{'! ' if bad else '  '}{a}: {b}" for a, b, bad in volumes + drives)

    def see_network(self, p, known, _sid, _c):
        rows = []
        for name, what, mac, state, speed, at, router in known.nets:
            rows.append((f"{name}  {what}".strip(), ", ".join(filter(None, [state, at, speed, f"router {router}" if router else "", f"hardware address {mac}" if mac else ""]))))
        rows.append(("Name servers", ", ".join(known.dns) or "none found"))
        p.add_row(Facts([(a, b, None, False) for a, b in rows]))
        return lambda: "\n".join(f"{a}: {b}" for a, b in rows)

    def see_updates(self, p, known, _sid, _c):
        if known.restart:
            p.add_row(label(f"{known.restart}: a restart.", "caution"))
        if not known.asks_updates:
            p.add_row(label("This computer could not say which updates wait.", "caution"))
        elif not known.updates:
            p.add_row(label("No update is waiting."))
        else:
            rows = sorted(known.updates, key=lambda u: (not u[3], u[0].casefold()))
            p.add_row(Table(["Update", "Now", "New", "Security"], [((a, b, n, "yes" if s else ""), a) for a, b, n, s in rows], height=300), True)
        if known.looked:
            p.add_row(label(f"It last looked for updates at {when(known.looked)}.", "dim-label"))
        return lambda: "\n".join(f"{a} {b} {'->' if b else ''} {n}{'  (security)' if s else ''}" for a, b, n, s in known.updates) or "No update is waiting."

    def see_log(self, p, known, _sid, _c):
        if not known.errors:
            p.add_row(label("The log could not be read." if "nosystemd" in known.got else "No errors in the last 24 hours."))
        else:
            grave = known.grave()
            if grave:
                p.add_row(label(f"{session.many(len(grave), 'error')} may mean trouble with a disk, the hardware or a crash of the system. These stand at the top.", "caution"))
            # Those first, and within both parts the newest first
            lines = grave + [e for e in known.errors if e not in grave]
            full = label("Click a line to read all of it.")
            t = Table(["When", "From", "What"], [((when(at), who, what), (at, who, what)) for at, who, what in lines], height=300, on_select=lambda e: full.set_text(f"{when(e[0])}  {e[1]}\n{e[2]}" if e else ""))
            p.add_row(t, True)
            p.add_row(full)
        return lambda: "\n".join(f"{when(at)}  {who}  {what}" for at, who, what in known.errors) or "No errors in the last 24 hours."

    # -- lists that are asked for when their page opens

    def session_table(self, p, sid, c, columns, ask, cells, words, acts=None, seen=None):
        """A page with a long list: a field to search in it, the list, and the usual buttons. ask: a function(server, c) that fetches it. cells: what a line shows of one thing.
        words: the text in which the search looks. acts: a function(the list, again) that gives the buttons for the marked line. seen: gets the whole list when it has come. Returns the table."""
        have, state = [], label(f"Asking {c.name}…")
        find = Gtk.SearchEntry(placeholder_text="Search", width_chars=24, halign=Gtk.Align.START)
        find.get_accessible().set_name("Search in this list")
        t = Table(columns, [], height=320)
        here = self.current

        def shown():
            """What the search leaves of the list. The Copy button takes the same, so that what is copied is what stands there."""
            wanted = find.get_text().casefold().split()
            return [x for x in have if all(w in words(x).casefold() for w in wanted)]

        def fill(*_):
            t.fill([(cells(x), x) for x in shown()])

        def got(new):
            if seen:
                seen(new)
            if self.current != here or not t.get_toplevel().is_toplevel():     # another page is open now, or this one anew
                return
            have[:] = new
            state.set_text(f"{len(new)} in the list, at {time.strftime('%H:%M:%S')}")
            fill()

        def failed(e):
            if self.current == here and t.get_toplevel().is_toplevel():
                state.set_text(str(e))

        def again():
            if c.on and session.known(c):
                state.set_text(f"Asking {c.name}…")
                self.bg(lambda: ask(self.mesh_servers[sid], c), got, failed=failed)
            else:
                state.set_text(MAC if c.on else "")
        find.connect("search-changed", fill)
        p.add_row(find)
        p.add_row(t, True)
        p.add_row(state)
        if acts:
            p.add_row(row(*acts(t, again)))
        self.session_low(p, sid, c, again, lambda: "\n".join("  ".join(filter(None, map(str, cells(x)))) for x in shown()))
        again()
        return t

    def session_do(self, sid, c, one, doing, what, again):
        """Do something with one line in the background, and fetch the list anew, also when it failed: it may be gone by now. one: what the person was asked about. Another line can be marked
        by the time of the answer. what: a function(server, one)."""
        server = self.mesh_servers.get(sid)
        log.info("Remote session: %s", doing.split(" ")[0])
        self.bg(lambda: what(server, one), lambda _r: again(), f"{doing} on {c.name}", lambda e: (again(), self.message(f"{doing} on {c.name} did not work.", str(e))))

    def see_tasks(self, p, sid, c):
        win = session.far_mesh.windows(c)

        def end(t, again, hard):
            one = t.selected
            if not one:
                self.say("Click a task in the list first.")
                return
            own = "\n\nThis is MeshCentral's agent. Without it, you can't reach this computer any more until it is restarted." if session.lifeline(one["name"]) or "meshagent" in one["command"].casefold() else ""
            soft = not hard and not win
            if self.ask(f"{'Ask' if soft else 'Force'} {one['name']} to end?" if soft else f"End {one['name']} at once?", f"Its number is {one['pid']}, and it runs as {one['user'] or 'somebody unknown'}.\n{one['command'][:300]}\n\n" +
                        ("It can still save and clean up, or refuse." if soft else "What is not saved in it is lost. If the system needs it, that computer can stop working.") + own, "End it", danger=True):
                self.session_do(sid, c, one, f"Ending {one['name']}", lambda server, x: session.end_task(server, c, x, hard), again)
        t = self.session_table(p, sid, c, ["Task", "Busy", "Memory", "As", "Number", "Command"], session.tasks,
                               lambda x: (x["name"], f"{x['busy']:.1f} %", session.size(x["memory"]), x["user"], str(x["pid"]), x["command"]), lambda x: f"{x['name']} {x['user']} {x['pid']} {x['command']}",
                               lambda t, again: (button("End", lambda: end(t, again, False), tip="Ask the marked task to end"), button("End at once", lambda: end(t, again, True), "destructive-action", tip="End it without letting it save")))
        for n, key in ((1, "busy"), (2, "memory"), (4, "pid")):
            by_number(t, n, lambda x, key=key: x.get(key, 0))

    def see_services(self, p, sid, c):
        names = {"start": "Starting", "stop": "Stopping", "restart": "Restarting", "automatic": "Starting with the computer from now on:", "by hand": "Starting only by hand from now on:"}

        def do(t, again, what):
            one = t.selected
            if not one:
                self.say("Click a service in the list first.")
                return
            if what not in ("start", "automatic"):
                risk = "\n\nThis computer may need it for its connection. Then you can't reach it any more until somebody there restarts it." if session.lifeline(one["name"], one["title"]) else ""
                later = what == "by hand"
                if not self.ask(f"{'Start' if later else what.capitalize()} {one['title']}{' only by hand' if later else ''}?", f"Its name is {one['name']}. " +
                                ("It runs on for now, and does not start by itself with the computer any more." if later else "What uses it is interrupted, and services that depend on it can stop, too.") + risk,
                                {"stop": "Stop it", "restart": "Restart it"}.get(what, "Only by hand"), danger=True):
                    return
            self.session_do(sid, c, one, f"{names[what]} {one['title']}", lambda server, x: session.act(server, c, x["name"], what), again)

        def read(t):
            one, server = t.selected, self.mesh_servers.get(sid)
            if one:
                self.bg(lambda: session.service_log(server, c, one["name"]), lambda text: self.session_text(f"The log of {one['title']}", text or "It wrote nothing."), f"Reading the log of {one['title']}")
            else:
                self.say("Click a service in the list first.")
        def seen(new):
            """This list is newer than what the health check and the column beside it know about services that failed."""
            known = self.session_facts.get(c.id)
            if known:
                known.failed = [(x["name"], x["title"]) for x in new if x["state"] == "failed"]
                known.idle = [x["name"] for x in new if x.get("idle")]
                self.rebuild_parts()
        acts = lambda t, again: (*(button(text, lambda w=w: do(t, again, w), tip=tip) for w, text, tip in (
            ("start", "Start", None), ("stop", "Stop", None), ("restart", "Restart", None), ("automatic", "Automatic", "It starts with the computer from now on"),
            ("by hand", "By hand", "It does not start by itself any more"))), button("Its log", lambda: read(t), tip="What this service wrote last"))
        self.session_table(p, sid, c, ["Service", "State", "Starts", "Name"], session.services, lambda x: (x["title"], x["state"], x["start"], x["name"]), lambda x: " ".join(x.values()), acts, seen)

    def see_programs(self, p, sid, c):
        self.session_table(p, sid, c, ["Program", "Version", "Maker", "Installed"], session.programs, lambda x: x, " ".join)

    def session_text(self, title, text):
        """A longer text in a window of its own, which can stay open beside the page."""
        w = Gtk.Window(title=title, transient_for=self, default_width=900, default_height=520)
        view = Gtk.TextView(editable=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR, left_margin=8, right_margin=8, top_margin=6, bottom_margin=6)
        view.get_buffer().set_text(text)
        inside, box = Scroll(vexpand=True), Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=10)
        inside.add(view)
        box.pack_start(Sunken(inside), True, True, 0)
        box.pack_start(row(button("Copy", lambda: Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(text, -1)), button("Close", w.destroy)), False, False, 0)
        w.add(box)
        w.connect("key-press-event", lambda _w, e: e.keyval == Gdk.KEY_Escape and (w.destroy() or True))
        w.show_all()

    # -- people and power

    def see_people(self, p, sid, c):
        known = self.session_facts.get(c.id)
        if known:
            rows = [(who, since if not since.isdigit() else f"since {when(int(since))}", None, False) for who, since in known.people]
            p.add_row(Facts(rows or [("Nobody is signed in", "", None, False)]))
        elif c.on and session.known(c):
            p.add_row(label("Press Ask again in a moment to see who is signed in."))
        p.heading("Show a message there")
        words = Gtk.Entry(placeholder_text="For example: I restart this computer in five minutes. Please save your work.", hexpand=True)
        words.get_accessible().set_name("Message")

        def send(*_):
            text = words.get_text().strip()
            if not text:
                self.say("Type the message first.")
                return
            server = self.mesh_servers.get(sid)
            self.bg(lambda: session.say_there(server, c, "Message from your computer service", text), lambda _r: (words.set_text(""), self.say(f"Sent to {c.name}. Nobody can say from here whether it was read")), "Sending the message")
        words.connect("activate", send)
        p.add_row(words)
        p.add_row(row(button("Show it there", send)))
        if not session.far_mesh.windows(c) and session.known(c):
            p.add_row(label("On Linux, MeshCentral's agent shows it with zenity or kdialog. Where neither is installed, nothing appears.", "dim-label"))
        self.session_low(p, sid, c, lambda: self.session_ask(sid, c.id, True) or self.say(f"Asking {c.name}…"), lambda: "\n".join("  ".join(x) for x in known.people) if known else "")

    def see_power(self, p, sid, c):
        known = self.session_facts.get(c.id)
        if known:
            p.add_row(Facts([(a, b, None, bad) for a, b, bad, page in known.health() if page == "power"]))
        p.add_row(row(button("Restart…", lambda: self.mesh_power(sid, c, mesh.RESTART)), button("Put to sleep…", lambda: self.mesh_power(sid, c, mesh.SLEEP)),
                      button("Shut down…", lambda: self.mesh_power(sid, c, mesh.OFF), "destructive-action"), button("Wake it up", lambda: self.mesh_power(sid, c, "wake"))))
        p.add_row(label("After a restart, its screen comes back here by itself.", "dim-label"))
        self.session_low(p, sid, c, lambda: self.session_ask(sid, c.id, True) or self.say(f"Asking {c.name}…"), lambda: "\n".join(f"{a}: {b}" for a, b, _bad, page in known.health() if page == "power") if known else "")

    # -- the terminal

    def page_meshterm(self, sid, node, use):
        """A command line there. Each kind has a display of its own, so several can be open at a time."""
        page, c = f"meshterm|{sid}|{node}|{use}", self.mesh_computer(sid, node)
        if not c or not c.on:
            self.panes[page].shut() if page in self.panes else None
            return Page("Terminal", f"{c.name} is off, or its agent has no connection." if c else self.session_gone(sid))
        self.session_begin(sid, node)
        kinds = self.session_shells(sid, node)

        def leave():
            self.panes[page].shut()
            self.go(f"mesh|{sid}|{node}")
        # The button of the kind that is open stands there as well, so that the row is the same in each
        choices = [(text, lambda n=n: self.go(f"meshterm|{sid}|{node}|{n}")) for n, text in kinds]
        name = next((t for n, t in kinds if str(n) == use), "")
        self.show_view(page, f"{c.name}: {name}", lambda end, _mode: session_terminal.MeshTerminal(end, self.mesh_servers[sid], node, int(use)), [*choices, ("Disconnect", leave)])
        return None
