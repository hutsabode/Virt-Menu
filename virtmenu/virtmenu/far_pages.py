"""Programs of this computer as windows on the computers of MeshCentral servers: connecting one, removing it again, and who may use which window there. far.py says how it works.

Such a computer stands on a Move screen of its own, which the button Mesh on Move Programs opens, as an owner of monitors whose number begins with far.PREFIX. It differs from a VM in what matters to people: somebody else may
sit there. So nothing goes there by itself, each window only shows until the person allows more, and it says there whose it is."""

import cairo
from gi.repository import Gio, GLib, Gtk, Pango, PangoCairo

from . import core, desk_more, far, far_hand, far_mesh, far_rules, gpu, guest, programs, virtual_screen, wall
from .debug import log
from .far_lines import RELAY, Lines
from .lend_pages import DESK
from .ui import BETWEEN, button, label, narrow, row, shows_state

CLOSE = "Close them"                            # on the bar there
WORDS = "Sans Bold 12"
WHAT = ("virtual-virtman's helper is installed on {name} by MeshCentral's agent there, as a service with the system's rights. From then on, this computer and no other can show its programs there as windows.\n\n"
        "Whoever sits at {name} sees them, with a bar above that says whose they are and a button that closes them all. They can only look until you allow more for a window. "
        "Nothing goes there by itself: you move a program there, or nothing shows.\n\nRemove takes the helper away again.")
FOR_DRIVES = "Connect for drives"               # the button at a VM of this computer
THIS_VM = ("Programs go there already, without MeshCentral, and that stays as it is: its monitors on the Move screen, the programs there, and the mouse. MeshCentral only adds its drives, for every program of this computer."
           "\n\nThe helper there starts anew for this, so programs on its monitors come home for a moment. Remove takes only the drives away again.")


def bar_picture(whose):
    """(width, height, where the button begins, the pixels) of the bar that the person there sees above our windows. It is drawn here, so that it has every letter of the name."""
    text = f"These windows come from {whose}"
    probe = PangoCairo.create_layout(cairo.Context(cairo.ImageSurface(cairo.FORMAT_RGB24, 1, 1)))
    probe.set_font_description(Pango.FontDescription(WORDS))

    def size(t):
        probe.set_text(t, -1)
        return probe.get_pixel_size()
    wide, high = size(text)
    shut = size(CLOSE)[0]
    pad, limit = 14, 900                        # a very long name is cut, so that the button is always there
    wide = min(wide, limit)
    w, h, button_at = wide + shut + 4 * pad, high + 12, wide + 2 * pad
    s = cairo.ImageSurface(cairo.FORMAT_RGB24, w, h)        # blue, green, red and an unused byte, as the helper wants it
    c = cairo.Context(s)
    c.set_source_rgb(1, 0.92, 0.55)             # black on yellow, and white on dark red: both can be read from afar
    c.paint()
    c.set_source_rgb(0.65, 0.08, 0.08)
    c.rectangle(button_at, 0, w - button_at, h)
    c.fill()
    for x, t, ink, most in ((pad, text, (0, 0, 0), wide), (button_at + pad, CLOSE, (1, 1, 1), shut)):
        one = PangoCairo.create_layout(c)
        one.set_font_description(Pango.FontDescription(WORDS))
        one.set_text(t, -1)
        one.set_width(most * Pango.SCALE)
        one.set_ellipsize(Pango.EllipsizeMode.END)
        one.set_single_paragraph_mode(True)
        c.set_source_rgb(*ink)
        c.move_to(x, 6)
        PangoCairo.show_layout(c, one)
    s.flush()
    stride, data = s.get_stride(), bytes(s.get_data())
    return w, h, button_at, b"".join(data[y * stride:y * stride + 4 * w] for y in range(h))


class FarPages:
    """The person's side of it, in the first window only."""
    far_lines = None                            # far_lines.Lines, while this computer listens for helpers and has a computer connected
    far_uses = far_rules.Uses()
    far_busy = {}                               # {(server, computer): what is being done there now}
    far_said = ""                               # what the page says about the last thing that was done

    # -- what the other pages ask

    @staticmethod
    def far_number(owner):
        return owner[len(far.PREFIX):]

    def far_vm(self, owner):
        """Such a computer in the shape in which App.vm() gives a VM, or None when it was removed. The way is a part of its name: a VM of this computer can be both, and messages, the log and the
        report have to say which of the two a window went to."""
        r = self.cfg["far"].get(self.far_number(owner))
        return r and {"name": r["name"] + (" (over the network)" if far_hand.is_by_hand(r) else " (through Mesh)"), "state": "running", "uuid": owner}

    def far_through(self, owner):
        """How such a computer is reached, in the words of the drawing."""
        return "over the network" if far_hand.is_by_hand(self.cfg["far"].get(self.far_number(owner), {})) else "through Mesh"

    def far_whose(self):
        return " ".join(self.cfg["far_name"].split()) or GLib.get_real_name().strip() or GLib.get_user_name()

    def far_pieces(self, only=None):
        """The monitors of these computers, for their Move screen. They have no place in Arrange, because they stand on other desks. only: (server, computer), when just that one is wanted."""
        out = []
        for number, r in self.cfg["far"].items():
            if only and (r["sid"], r["node"]) != only:
                continue
            if self.far_self(r["node"]) or far.is_beside(r) or self.far_of_vm(r):       # its monitors are in the drawing already, as this computer's own or as those of the VM
                continue
            g = self.lender and self.lender.guests.get(far.PREFIX + number)
            now = [[m.width, m.height, m.name] for m in g.monitors] if g else []
            if now and now != r.get("monitors"):
                r["monitors"] = now             # so that the computer stays in the drawing while it is away
                self.save()
            for n, (w, h, name) in enumerate(now or r.get("monitors") or [[1920, 1080, ""]]):
                several = len(now or r.get("monitors") or ()) > 1
                out.append(wall.Piece(f"{far.PREFIX}{number}:{name or n}:{n}", f"{r['name']} {n + 1}" if several else r["name"], None, (w, h), "", far.PREFIX + number, n if now else None, ""))
        return out

    def far_state(self, number):
        st = self.far_lines and self.far_lines.of(number)
        return (st.way, st.where, st.trouble) if st else ("", "", "virtual-virtman doesn't listen for it yet.")

    def far_why(self, owner):
        """Why nothing can show there now."""
        r = self.cfg["far"].get(self.far_number(owner))
        way, _where, trouble = self.far_state(self.far_number(owner))
        return f"{r['name']} can't show programs now. " + (trouble or "Its helper hasn't told its monitors yet.") if r else "That computer was removed."

    def far_slow(self, owner):
        """What to know before a program goes there."""
        number = self.far_number(owner)
        r, way = self.cfg["far"].get(number), self.far_state(number)[0]
        return (f"The way to {r['name']} goes through the MeshCentral server now, which is slower. The straight way needs port {far.PORT} of this computer to be reachable from there." if r and way == RELAY else "")

    # -- the lines

    def start_far(self):
        """Called with start_lending(), and again when the first computer is connected."""
        if self.far_lines or not self.cfg["far"] or not self.lender:
            return
        try:
            keys = far.Keys().make()
        except (OSError, far.subprocess.SubprocessError) as e:
            log.info("Mesh computers: there is no key: %s", e)
            self.far_said = f"The key for the line can't be made: {e}"
            return
        self.start_drives(keys)                 # before the lines, because one for files can be the first that comes
        self.far_lines = Lines(keys, lambda: self.cfg["far"], self.far_find, lambda: self.lender, self.lender.changed,
                               files=lambda *a: self.far_drives.came(*a), used=lambda: (self.current or "").split("|")[0] in ("far", "meshdrives", "mesh"), here=lambda number: GLib.idle_add(self.far_is_here, number),
                               own=lambda number: self.far_self(self.cfg["far"].get(number, {}).get("node")), silent=lambda number: GLib.idle_add(self.far_is_vm, number))
        GLib.timeout_add_seconds(1, self.far_watch)

    def far_is_here(self, number):
        """A connected computer is this very one. It stays on the page until its helper is taken away."""
        r = self.cfg["far"].get(number)
        if r:
            self.far_not(r["node"])
            self.far_said = f"{r['name']} is the computer that you are using now. Its monitors are yours already. Remove takes the helper away again."
        return False

    def far_vms(self):
        """The uuids of the VMs that the programs reach over the private network. Their helpers never use another line."""
        return tuple(v["uuid"] for v in core.listed(self.data, gpu.URI) if self.in_vm_address(v["uuid"]))

    far_asked = frozenset()

    def far_is_vm(self, number):
        """The helper there answers and shows nothing. Mostly nobody is signed in. But a VM of this computer has its own line already, and then this is no trouble at all."""
        if r := self.cfg["far"].get(number):
            self.far_ask_vm(r["sid"], r["node"])
        return False

    def far_ask_vm(self, sid, node):
        """Find out whether this MeshCentral computer is a VM of this one. It is only asked for the number of its hardware, and nothing changes there. Once, until virtual-virtman starts anew."""
        server, c = self.mesh_servers.get(sid), self.mesh_computer(sid, node)
        if not (server and server.connected and c and c.on) or node in self.far_asked or self.far_vm_at(node) or not self.far_vms():    # without VMs, or before their list is there, nothing could be compared
            return
        self.far_asked |= {node}

        def done(board):
            if found := board & set(self.far_vms()):
                self.far_vm_found(node, next(iter(found)))
            else:
                log.info("Mesh computers: %s is no VM of this computer: %s", c.name, ", ".join(sorted(board)) or "it doesn't say which hardware it has")
        self.bg(lambda: far_mesh.whose_hardware(server, c), done, failed=lambda e: log.info("Mesh computers: %s doesn't say which hardware it has: %s", c.name, e))

    def far_vm_found(self, node, uuid):
        """This MeshCentral computer is that VM. It is kept apart from cfg["far"], because it is true without a helper there, too, and after Remove."""
        self.cfg["far_vm"] = {**self.cfg["far_vm"], node: uuid}
        self.save()
        log.info("Mesh computers: a computer there is the VM %s of this computer, which has its own line", uuid)

    def far_vm_at(self, node):
        """The uuid of the VM of this computer that this MeshCentral computer is, or ""."""
        uuid = self.cfg["far_vm"].get(node) or next((r["vm"] for r in self.cfg["far"].values() if r["node"] == node and r.get("vm")), "")      # the latter: as it was written until 1.124.2.2
        return uuid if uuid and self.vm(gpu.URI, uuid) else ""

    def far_normal(self, node):
        """The uuid of the VM when programs go there over its own line, or "" when they go through far.py's: to a real computer, and to a VM with an older helper, see far_meshed()."""
        return "" if any(r["node"] == node and r.get("first") and not far.is_beside(r) for r in self.cfg["far"].values()) else self.far_vm_at(node)

    def far_meshed(self, uuid):
        """Under which number the helper of this VM answers since Use MeshCentral, or "". Helpers up to 2.32.0 gave up the VM's own line for that. Update ends it, and so does Bring it back."""
        return next((far.PREFIX + number for number, r in self.cfg["far"].items() if r.get("first") and not far.is_beside(r) and self.far_vm_at(r["node"]) == uuid), "")

    def far_of_vm(self, r):
        """The name of this computer's VM that this is, or ""."""
        uuid = self.far_normal(r["node"])
        return self.vm(gpu.URI, uuid)["name"] if uuid in self.far_vms() else ""

    def far_not(self, node):
        """Don't offer this computer any more: it is the one on which this runs."""
        self.cfg["far_here"] = {**self.cfg["far_here"], node: far.machine()}
        self.save()

    def far_self(self, node):
        """Whether this is known to be the computer on which this runs. Settings that came from another computer don't count, because it can be a computer like any other for this one."""
        return bool(self.cfg["far_here"].get(node)) and self.cfg["far_here"][node] == far.machine()

    def stop_far(self):
        self.stop_drives()
        if self.far_lines:
            self.far_lines.close()
            self.far_lines = None

    def far_find(self, r):
        server = self.mesh_servers.get(r["sid"])
        return server, server and server.computer(r["node"])

    def far_watch(self):
        """Once a second while windows show there: new windows of a program that may be used are learned, see far_rules.Uses.learn()."""
        if not self.far_lines:
            return False
        for r in self.cfg["far"].values():
            if r.get("first"):                  # a VM for which Use MeshCentral was pressed before this was written down. Without it, nobody knows whose monitors these are
                self.far_ask_vm(r["sid"], r["node"])
        for (owner, n), (_what, loan) in list(self.lent.items()):
            # A monitor that was taken for a window which then didn't go there would stay, with nothing to be seen of it
            if far.is_far(owner) and loan.source and not loan.source.had and loan.source.made_at and GLib.get_monotonic_time() / 1e6 - loan.source.begun > 30:
                loan.stop()
        places = {name: owner for name, (owner, _n) in self.desk_extras().items() if far.is_far(owner)}
        if places and not getattr(self, "far_looks", False):
            self.far_looks = True

            def look():
                windows, screens = programs.look()
                return {w.id: (w.key or w.app, places.get(programs.screen_of(w.at, screens))) for w in windows}

            def done(found):
                self.far_looks = False
                self.far_uses.learn(found)

            def failed(_e):                     # the screen is locked, for example
                self.far_looks = False
            self.bg(look, done, failed=failed)
        return True

    def far_manners(self, owner):
        """For one monitor there, see desk_more.Extra. What it calls comes from other threads."""
        try:                                    # "close,minimize:" has it on the left, and ":close" on the right
            left = "close" in Gio.Settings.new("org.gnome.desktop.wm.preferences").get_string("button-layout").split(":")[0] if programs.how() == programs.READY else False
        except GLib.Error:
            left = False
        return far_rules.Manners(self.far_whose(), lambda n: self.far_uses.may(n), lambda n: GLib.idle_add(self.far_bring_back, owner, n), left)

    def far_bring_back(self, owner, number):
        """The person there closed a window that only shows. It must not end the program, so the window comes back to this computer."""
        v = self.vm(gpu.URI, owner)

        def work():
            windows, screens = programs.look()
            own = [s for name, s in screens.items() if name not in desk_more.NAMES]
            w = next((w for w in windows if w.id == number), None)
            if w and own:
                programs.place(w.id, programs.landing(w.at[2:], (0.1, 0.1), own[0]))
            return w and w.app
        self.bg(work, lambda app: app and self.say(f"{app} was closed at {v['name'] if v else 'the other computer'}, so it is back here"), failed=lambda e: log.info("Mesh computers: a window didn't come back: %s", e))
        return False

    # -- the Move screen for these computers. It is page_programs() with other monitors, so that both look and work alike

    def page_far(self):
        return self.page_programs(mesh=True)

    def far_is_open(self):
        return self.cfg["far_open"]

    def far_set_open(self, on):
        """The button Move on this screen. It is another one than that for the VMs, so that showing a program to somebody far away doesn't open all VMs' monitors as well. On by itself sends nothing:
        a monitor there is only taken when a program goes to it. Off brings home everything that is at these computers, and leaves the VMs as they are."""
        self.cfg["far_open"] = on
        self.save()
        log.info("Mesh computers: Move turned %s", "on" if on else "off. All programs come home from there")
        if not on:
            for (owner, _n), (what, loan) in list(self.lent.items()):
                if what == DESK and far.is_far(owner):
                    loan.stop()

    def far_rows(self, box, state):
        """A line for each window at such a computer, with what may be done there. state: of page_programs(). Drawn anew only when it changed, so that a button stays under the mouse."""
        names = {m.key: self.cfg["far"][self.far_number(m.owner)]["name"] for m in state["found"] if far.is_far(m.owner) and self.far_number(m.owner) in self.cfg["far"]}
        now = tuple((w.id, w.app, names[key], self.far_uses.may(w.id)) for w, key, _p in state["windows"] if key in names)
        if now == state.get("far", ()):
            return
        state["far"] = now
        for w in box.get_children():
            w.destroy()
        for number, app, name, use in now:
            def turned(b, number=number, name=name):
                self.far_uses.say(number, b.get_active())
                log.info("Mesh computers: window %d at %s %s", number, name, "may be used" if b.get_active() else "only shows")
                GLib.idle_add(lambda: self.far_rows(box, state) and False)
            b = shows_state(Gtk.ToggleButton(label="Allow use", active=use, tooltip_text=f"On: the mouse and keys at {name} count in this window, and in those that it opens there. Whoever sits there can do everything in "
                                             f"{app} that you can, because it runs here, with your files and your rights.\n\nOff: the window only shows. It can still be pushed aside and closed there, which brings it back here."))
            b.connect("toggled", turned)
            box.pack_start(narrow(row(label(f"{app} at {name}:"), b, *([label("They can use your files with it.", "caution")] if use else []))), False, False, 0)
        box.show_all()

    def far_below(self, p, only=None):
        """Below the drawing: the computers, each with its buttons, and the name that is seen there. So everything about them is on one screen. only: (server, computer), when it is about that one."""
        said = p.add_row(label("", no_show_all=True))
        box = p.add_row(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=BETWEEN))
        name = Gtk.Entry(text=self.cfg["far_name"], placeholder_text=self.far_whose(), width_chars=24)
        name.set_tooltip_text("It stands in the bar above your windows there, and in their titles. Update beside a computer brings a new name there")

        def named(*_):
            if name.get_text() != self.cfg["far_name"]:
                self.cfg["far_name"] = name.get_text()
                self.save()
        name.connect("changed", named)
        if not only:                            # it holds for all of them, so it stands where all of them are
            p.add_row(narrow(row(label("Your name there:"), name)))
            p.add_row(narrow(row(button("Add a computer without Mesh", lambda: self.go("farhand"), tip="For a computer that has no MeshCentral agent, such as one with NetBSD"))))
        seen = [None]

        def draw():
            if not box.get_parent():            # the page has closed
                return False
            said.set_text(self.far_said)
            said.set_visible(bool(self.far_said))
            now = self.far_list(only)
            if now != seen[0]:                  # drawn anew only then, so that a button stays under the mouse
                seen[0] = now
                for w in box.get_children():
                    w.destroy()
                for text, buttons in now:
                    box.pack_start(narrow(row(label(text), *(button(t, lambda do=do, a=a: getattr(self, do)(*a), kind) for t, do, a, kind in buttons))), False, False, 0)
                box.show_all()
            return True
        draw()
        self.every(0.5, draw)

    def far_list(self, only=None):
        """[(text, ((what the button says, method, its arguments, style), …))], the connected computers first. only: (server, computer), for the line of that one alone. It stands below its screen, so
        the button that opens this screen isn't needed there."""
        if only:
            mine = (only[0], only[1]), (f"mesh|{only[0]}|{only[1]}",)
            number = next((n for n, r in self.cfg["far"].items() if (r["sid"], r["node"]) == only), None)
            self.far_ask_vm(*only)              # before anybody presses Browse there: a VM of this computer needs no helper for MeshCentral
            about = [line for line in self.far_list() if any(a in (mine[0], mine[1], (number,)) for _t, _do, a, _k in line[1])]
            busy = self.far_busy.get(only)      # then its line has no buttons by which it could be known
            return [(text, tuple(b for b in buttons if b[2] != mine[1])) for text, buttons in about] or ([(f"Now {busy}", ())] if busy else [])
        out, ours = [], {(r["sid"], r["node"]) for r in self.cfg["far"].values()}
        for number, r in self.cfg["far"].items():
            way, where, trouble = self.far_state(number)
            busy = self.far_busy.get((r["sid"], r["node"]))
            session = ("Session", "go", (f"mesh|{r['sid']}|{r['node']}",), "")          # the page with that computer's own screen, whether programs go there or not
            by_hand = far_hand.is_by_hand(r)    # it has no page of its own, because only MeshCentral shows a computer's screen
            buttons = [*(() if by_hand else (session,)), ("Remove", "far_remove", (number,), "")]
            if self.far_self(r["node"]):
                out.append((f"{r['name']}: " + (busy or "the computer that you are using now. The helper isn't needed here."), () if busy else tuple(buttons)))
                continue
            if vm := self.far_of_vm(r):
                if far.is_beside(r):
                    drives = (f"Drives: {self.mesh_drives_line(r['sid'], r['node']).lower()}", "go", (f"meshdrives|{r['sid']}|{r['node']}",), "")
                    update = (("Update", "far_connect", (r["sid"], r["node"]), ""),) if self.far_old(r) else ()
                    out.append((f"{r['name']}: " + (busy or f"your VM {vm}. Programs go there like to your other VMs. Only its drives use MeshCentral."), () if busy else (drives, *update, *buttons)))
                else:
                    out.append((f"{r['name']}: " + (busy or f"your VM {vm}. Programs go there without MeshCentral, like to your other VMs. This connection isn't needed."), () if busy else
                                ((FOR_DRIVES, "far_by_mesh", (r["sid"], r["node"]), ""), *buttons)))
                continue
            if self.far_old(r):
                buttons.insert(0, ("Update", "go", (f"farhand|{number}",), "") if by_hand else ("Update", "far_connect", (r["sid"], r["node"]), ""))
            buttons.insert(0, (f"Drives: {self.mesh_drives_line(r['sid'], r['node']).lower()}", "go", (f"meshdrives|{r['sid']}|{r['node']}",), ""))
            out.append((f"{r['name']} ({r.get('system') or 'system unknown'}): " + (busy or (f"connected, {where}" if way else f"not connected now. {trouble}")), () if busy else tuple(buttons)))
        off = 0
        for s in self.cfg["mesh"]:
            server = self.mesh_servers.get(s["id"])
            if not server or not server.connected:
                out.append((f"{s['name']}: {self.mesh_says(server, s['id'] in self.mesh_off)}", ()))
                continue
            for c in sorted(server.computers, key=lambda c: c.name.lower()):
                if (s["id"], c.id) in ours:
                    continue
                if self.far_self(c.id):
                    out.append((f"{c.name}: the computer that you are using now", ()))
                    continue
                if not c.on:
                    off += 1
                    continue
                busy = self.far_busy.get((s["id"], c.id))
                session = ("Session", "go", (f"mesh|{s['id']}|{c.id}",), "")
                if vm := self.far_of_vm({"node": c.id}):
                    out.append((f"{c.name}: " + (busy or f"your VM {vm}. Programs go there without MeshCentral, like to your other VMs."), () if busy else
                                ((FOR_DRIVES, "far_by_mesh", (s["id"], c.id), ""), session)))
                    continue
                out.append((f"{c.name} ({c.system or 'system unknown'}): {busy or 'not connected'}", () if busy else (("Connect", "far_connect", (s["id"], c.id), "suggested-action"), session)))
        if off:
            out.append((f"{off} more {'is' if off == 1 else 'are'} off now.", ()))
        if not self.cfg["mesh"]:
            out.append(("There is no MeshCentral server yet.", (("Connect to a server", "go", ("newmesh",), "suggested-action"),)))
        return out

    far_versions = {}                           # {whether for Windows: the version of the helper that this virtual-virtman brings}

    def far_brings(self, windows):
        if windows not in self.far_versions:
            self.far_versions[windows] = virtual_screen.dotted(guest.our_version("windows" if windows else "linux"))
        return self.far_versions[windows]

    def far_old(self, r):
        """Whether Update has something to do: there is a newer helper, another name for the bar, or this computer's address is another one now."""
        return r.get("version") != self.far_brings(r.get("windows")) or r.get("whose") != self.far_whose() or r.get("at") != far.addresses()

    def far_connect(self, sid, node, replace=False, first=None):
        """Ask, and then put the helper in. Also for a newer one, or other settings: the computer's key stays, so it stays the same computer here.
        first: it is a VM of this computer, and only its drives shall use MeshCentral. None: as it is set."""
        server, c = self.mesh_servers.get(sid), self.mesh_computer(sid, node)
        if not server or not c or (sid, node) in self.far_busy:
            return
        old = next((r for r in self.cfg["far"].values() if (r["sid"], r["node"]) == (sid, node)), {})
        known, first = bool(old), bool(old.get("first")) if first is None else first
        if not known and not replace and not self.ask(f"Install the helper on {c.name}?", WHAT.format(name=c.name), "Install it"):
            return
        self.far_busy = {**self.far_busy, (sid, node): "the helper is being installed…"}
        self.far_said, whose, windows = "", self.far_whose(), far_mesh.windows(c)
        bar, vms = bar_picture(whose), () if first else self.far_vms()

        def work():
            keys, at = far.Keys().make(), far.addresses()
            kind = "windows" if windows else "linux"
            with open(gpu.P(next(iter(guest.helper_files(kind).values()))), "rb") as f:
                helper = f.read()
            return at, *far_mesh.put_in(server, c, {kind: helper}, far.settings_for(keys, whose, at, bar, replace, first), vms)

        def done(got):
            at, cert, version = got
            self.far_busy = {k: v for k, v in self.far_busy.items() if k != (sid, node)}
            number = far.mark(cert)
            before = {k: v for k, v in self.cfg["far"].items() if (v["sid"], v["node"]) != (sid, node)}        # it was set up anew, and has another key now
            self.cfg["far"] = {**before, number: {**self.cfg["far"].get(number, {}), "name": c.name, "sid": sid, "node": node, "cert": far.base64.b64encode(cert).decode(), "system": c.system,
                                                  "windows": windows, "version": version, "whose": whose, "at": at, "first": first}}
            self.save()
            self.start_far()
            self.far_said = (f"The helper is on {c.name}. Press Drives to use its drives. Programs go there like to your other VMs." if first else
                             f"The helper is on {c.name}. It connects in a moment. Then turn on Move, and drag a program onto it.")
            log.info("Mesh computers: the helper %s is on %s", version, c.name)

        def failed(e):
            self.far_busy = {k: v for k, v in self.far_busy.items() if k != (sid, node)}
            log.info("Mesh computers: the helper is not on %s: %s", c.name, e)
            if isinstance(e, far_mesh.Taken):
                if self.ask(f"{c.name} belongs to {e.name} already.", f"It shows the programs of {e.name}'s computer, and can do that for one computer only. If you take it over, theirs can't show anything there any more.",
                            "Take it over", danger=True):
                    self.far_connect(sid, node, True)
                return
            if isinstance(e, far_mesh.OurVm):
                v = self.vm(gpu.URI, e.uuid)
                self.far_vm_found(node, e.uuid)
                # Below its screen, its monitors are in the drawing from now on, and there is nothing to decide. One without a card's monitor has none there, and is reached only through MeshCentral
                if self.current == f"mesh|{sid}|{node}" and any(p.owner == e.uuid for p in self.wall_pieces()):
                    self.far_said = f"{c.name} is your VM {v['name'] if v else ''}. Programs go there without MeshCentral."
                    return
                if self.ask(f"{c.name} is your VM {v['name'] if v else ''}.", THIS_VM, FOR_DRIVES):
                    self.far_connect(sid, node, replace, True)
                return
            if isinstance(e, far_mesh.Here):
                self.far_not(node)
                self.far_said = str(e)
                return
            self.far_said = f"{c.name} is not connected: {e}"
        self.bg(work, done, failed=failed)

    def far_by_mesh(self, sid, node):
        """The person wants to use the drives of a VM of this computer. Everything else of it stays on its own line."""
        c = self.mesh_computer(sid, node)
        if c and self.ask(f"{c.name} is your VM.", THIS_VM, FOR_DRIVES):
            self.far_connect(sid, node, first=True)

    def far_away(self):
        """[(uuid, what to say)] of this computer's running VMs whose helper gave up its normal line for Use MeshCentral. Programs can't go to their monitors then, and the normal Move screen says why."""
        out = []
        for v in core.listed(self.data, gpu.URI):
            if v["state"] == "running" and (owner := self.far_meshed(v["uuid"])):
                r = self.cfg["far"][self.far_number(owner)]
                busy = self.far_busy.get((r["sid"], r["node"]))
                out.append((v["uuid"], f"{v['name']}: " + ("it is coming back to its normal line…" if busy else "it uses MeshCentral now, so no program can go to its monitors from here.")))
        return out

    def far_back(self, uuid):
        """Bring it back: what Remove does on the Mesh screen, for somebody who never goes there."""
        owner = self.far_meshed(uuid)
        if owner and not self.far_busy.get(tuple(self.cfg["far"][self.far_number(owner)][k] for k in ("sid", "node"))):
            self.far_remove(self.far_number(owner))

    def far_remove(self, number):
        r = self.cfg["far"].get(number)
        if not r:
            return
        if far_hand.is_by_hand(r):
            self.far_hand_remove(number)
            return
        server, c = self.far_find(r)
        there = bool(server and server.connected and c and c.on)
        beside = far.is_beside(r)
        if beside and not self.ask(f"Take away the drives of {r['name']}?", "Its monitors, the programs there and the mouse don't use MeshCentral. The helper starts anew there, so programs on its monitors come home "
                                   "for a moment." if there else f"{r['name']} can't be reached through MeshCentral now. It is only forgotten here, and its helper can't connect to this computer that way any more.",
                                   "Take them away" if there else "Forget it"):
            return
        if r.get("first") and not beside and not self.ask(f"Bring {r['name']} back to its normal line?", "Its monitors and the programs there work as before Use MeshCentral. Programs on its Mesh monitors come home, and "
                                           "drives that it has through MeshCentral are taken away." if there else
                                           f"{r['name']} can't be reached through MeshCentral now, so its helper can't be told. It would be forgotten here, and go on waiting for a line that doesn't exist any "
                                           "more: nothing could go to its monitors. Connect to the MeshCentral server first, and start the VM.", "Bring it back" if there else "Forget it all the same",
                                           danger=not there):
            return
        if not r.get("first") and not self.ask(f"Remove the helper from {r['name']}?", "Your windows there come back to this computer, and the helper is taken away." if there else
                        f"{r['name']} can't be reached now, so the helper stays installed there. It is only forgotten here: it can't connect to this computer any more. "
                        "To take it away as well, wait until the computer is on.", "Remove it" if there else "Forget it"):
            return
        key = r["sid"], r["node"]

        def forget():
            self.far_busy = {k: v for k, v in self.far_busy.items() if k != key}
            self.cfg["far"] = {k: v for k, v in self.cfg["far"].items() if k != number}
            if self.far_lines:
                self.far_lines.forget(number)
            self.save()
        log.info("Mesh computers: Remove was pressed for %s, which %s", r["name"], "is there" if there else "can't be reached")
        if not there:
            forget()
            self.far_said = f"{r['name']} is forgotten here. Its helper is still installed."
            return
        self.far_busy = {**self.far_busy, key: "the helper is being removed…"}

        def done(gone):
            forget()
            log.info("Mesh computers: Remove for %s: %s", r["name"], "the helper is gone" if gone else "disconnected, and its helper started anew")
            self.far_said = f"The helper is gone from {r['name']}." if gone else f"{r['name']} is disconnected. The helper stays there, because it is also used for something else."

        def failed(e):
            self.far_busy = {k: v for k, v in self.far_busy.items() if k != key}
            self.far_said = f"The helper could not be removed from {r['name']}: {e}"
            log.info("Mesh computers: %s", self.far_said)
        self.bg(lambda: far_mesh.take_out(server, c), done, failed=failed)

    def far_text(self):
        """For the Debug report."""
        return self.far_lines.text() + (f"\n{self.far_drives.report()}" if self.far_drives else "") if self.far_lines else "no MeshCentral computer is connected"
