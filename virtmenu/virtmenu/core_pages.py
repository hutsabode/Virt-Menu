"""Cores of its own for a VM, in the window: the choice on the page CPUs, which every VM has, and the page that divides the cores among several VMs at
once. What the choice means and how it works is in cores.py.

Nothing is refused here. Where a choice can slow the computer down, a line says what may happen, and only once it is made."""
import copy
import xml.etree.ElementTree as ET

from gi.repository import Gtk

from . import compare, cores
from .details import thread_count
from .distro import HOST
from .ui import Facts, Form, Page, button, label, pretty, row


def count(cs, kinds=False):
    """ "6 cores with 12 threads" for these cores. kinds: the computer has fast and slower ones, so tell how many of each."""
    n, fast = len(cs), sum(c.fast for c in cs)
    each = " and ".join(f"{k} {word}" for k, word in ((fast, "fast"), (n - fast, "slower")) if k) if kinds and n else str(n)
    return f"{each} core{'' if n == 1 else 's'} with {thread_count(len(cores.threads(cs)))}"


def two_kinds(cs):
    """Whether these are fast and slower cores."""
    return len({c.fast for c in cs}) > 1


def heading(mine, found):
    """What stands above the tick boxes of cores that are alike and share a cache, or "" when all cores of the computer do."""
    if len({(c.group, c.fast) for c in found}) == 1:
        return ""
    several, size = len({c.group for c in found}) > 1, mine[0].cache
    name = ", ".join(x for x in (f"group {mine[0].group + 1}" if several else "", ("fast" if mine[0].fast else "slower") + " cores" if two_kinds(found) else "") if x)
    cache = "" if not several else f", with {size / 1024:g} MB of fast cache" if size else ", without the large, fast cache" if any(c.cache for c in found) else ", with a fast cache of their own"
    return f"{name[0].upper()}{name[1:]}: {count(mine)}{cache}"


def which(cs):
    """The numbers of these cores in words, such as "cores 6-8"."""
    return f"core{'' if len(cs) == 1 else 's'} {cores.text(c.number for c in cs).replace(",", ", ")}" if cs else "none"


class CoreChoice:
    """The part of the page CPUs about the VM's cores. The number of threads above it follows the ticks, and can still be changed afterwards."""

    def __init__(self, page, form, uuid, root, changed, told):
        """page: where it goes. form: the values of the fields above it, by name. root: the VM's definition. changed(numbers): puts {"now", "max", "topology"} into those fields.
        told(): called after every change that the person makes here."""
        self.uuid, self.root, self.changed, self.told, self.ready = uuid, root, changed, told, False
        self.first = dict(now=form["now"], max=form["max"], topology={k: form[k] for k in ("sockets", "cores", "threads")} if form["topology"] else None)
        page.heading("Where it runs")
        self.form = page.add_row(Form())
        self.own = self.form.combo("own", "Cores", [("", "All cores, shared with everything else"), ("own", "Cores of its own")], "own" if cores.pinned(root) else "")
        self.box = page.add_row(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8))
        self.wait = page.add_row(label("Loading…", "dim-label"))
        self.ticks = {}                         # {Core: its tick box}
        self.own.connect("changed", lambda _w: (self.turned(), self.told()))

    def load(self, found, vms, amd, runs, away):
        """The cores are known now. found: [Core, …]. vms: [(name, uuid, definition)] of all VMs on that computer. runs: the uuids of those that are on.
        away: the VM is on another computer."""
        self.cores, self.amd, self.ready = found, amd, True
        self.others = [(n, cores.pinned(r), cores.alone(r)) for n, u, r in vms if u != self.uuid and cores.pinned(r)]
        self.beside = len({u for _n, u, r in vms if u in runs or cores.pinned(r)} | {self.uuid})     # how many VMs share the computer, this one included
        self.wait.destroy()
        self.kinds = two_kinds(found)
        for group, fast in sorted({(c.group, c.fast) for c in found}, key=lambda x: (x[0], not x[1])):
            mine = [c for c in found if (c.group, c.fast) == (group, fast)]
            if heading(mine, found):
                self.box.pack_start(label(heading(mine, found), "dim-label"), False, False, 0)
            grid = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True, min_children_per_line=3, max_children_per_line=3, column_spacing=6, row_spacing=2)
            for c in mine:
                users = [n for n, cpus, _off in self.others if cpus & set(c.cpus)]
                w = Gtk.CheckButton(active=bool(set(c.cpus) & cores.pinned(self.root)))
                words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
                name = f"Core {c.number}" + ((", fast" if c.fast else ", slower") if self.kinds else "")
                words.add(label(name))
                words.add(label(f"thread{'' if len(c.cpus) == 1 else 's'} {', '.join(map(str, c.cpus))}", "dim-label"))
                for n in users:
                    words.add(label(n, "dim-label"))
                w.add(words)
                w.get_accessible().set_name(name + (f", also of {', '.join(users)}" if users else ""))
                w.connect("toggled", lambda _w: (self.ticked(), self.told()))
                place = Gtk.FlowBoxChild(can_focus=False)       # the Tab key goes to the tick box itself, not to the place around it, too
                place.add(w)
                grid.add(place)
                self.ticks[c] = w
            self.box.pack_start(grid, False, False, 0)
        self.total = label("", "dim-label")
        self.box.pack_start(self.total, False, False, 0)
        f = Form()
        self.more = f
        f.check("alone", f"Keep {HOST} off these cores while this VM runs", cores.alone(self.root) or not cores.pinned(self.root),
                f"Its programs then use the other cores, and so do VMs without cores of their own. When this VM is off, {HOST} has them back. No restart of the computer is needed." +
                (" That other computer needs virtual-virtman for this." if away else ""))
        f.combo("qemu", "QEMU's own work", [(cores.HOST, f"On {HOST}'s cores"), (cores.OWN, "On this VM's cores"), (cores.ANY, "Anywhere")],
                cores.qemu_place(self.root) if cores.pinned(self.root) else cores.HOST, "Disks, network and pictures of the VM.")
        f.rows["alone"][1].connect("toggled", lambda _w: (self.look(), self.told()))
        f.rows["qemu"][1].connect("changed", lambda _w: self.told())
        self.box.pack_start(f, False, False, 0)
        self.trouble = label("", "caution")
        self.trouble.set_no_show_all(True)
        self.box.pack_start(self.trouble, False, False, 0)
        self.box.show_all()
        self.box.set_no_show_all(True)
        self.look()

    def chosen(self):
        """The cores with a tick."""
        return [c for c, w in self.ticks.items() if w.get_active()]

    def on(self):
        """Whether the VM is to have cores of its own."""
        return self.form["own"] == "own"

    def turned(self):
        """The person chose between shared cores and own ones. The fields above get what suits that."""
        if not self.ready:
            return
        if self.on() and not self.chosen():
            taken = set().union(*(cpus for _n, cpus, _off in self.others))
            for c in cores.propose(self.cores, self.beside, taken):
                self.ticks[c].set_active(True)      # ticked() then does the rest
        elif self.on():
            self.ticked()
        else:
            self.changed(cores.before(self.root) or self.first)
            self.look()

    def ticked(self):
        """The person ticked a core or took a tick away: the VM gets as many processors as these cores have threads."""
        if self.chosen():
            n = len(cores.threads(self.chosen()))
            self.changed(dict(now=n, max=n, topology=cores.shape(self.chosen())))
        self.look()

    def look(self):
        """Show what fits the choice, and what can go wrong with it."""
        self.box.set_visible(self.on())
        mine = self.chosen()
        left = [c for c in self.cores if c not in mine]
        self.total.set_text(f"This VM: {count(mine, self.kinds)}. Everything else: {count(left, self.kinds)}.")
        words = cores.warnings(mine, self.cores, self.others, self.more["alone"])
        self.trouble.set_text("\n".join(words))
        self.trouble.set_visible(bool(words))

    def missing(self):
        """Why this can't be saved yet, or ""."""
        if not self.ready:
            return "" if not self.on() else "The cores of the computer are not known yet. Wait a moment, then save again."
        return "Tick at least one core, or choose “All cores, shared with everything else”." if self.on() and not self.chosen() else ""

    def alter(self, was):
        """A function that puts this choice into a definition. was: the definition before the fields above it were put in."""
        if not self.ready:
            return lambda r: r
        on, mine, alone, qemu = self.on(), self.chosen(), self.more["alone"], self.more["qemu"]

        def work(r):
            if on:
                return cores.give(r, mine, self.cores, alone, qemu, self.amd, fit=False, had=was)
            if cores.pinned(r):
                put = copy.deepcopy(r)          # the number of processors is what the fields say, and all else is what it was before
                cores.take_back(r)
                cores.same_count(r, put)
            return r
        return work


class CorePages:
    """The window's part."""

    def core_facts(self, uri):
        """(the cores, [(name, uuid, definition)] of all VMs, whether it is an AMD). It asks libvirt a lot, so it is for the background."""
        h = self.hosts[uri]
        caps = ET.fromstring(h.open().getCapabilities())
        return cores.layout(caps, cores.slow_here() if h.local else ()), [(v["name"], v["uuid"], h.xml(v["uuid"])) for v in self.data[uri]["vms"]], cores.splits_threads(caps)

    def core_choice(self, p, f, uri, uuid, root, changed, told):
        """Put the choice of cores on the page CPUs."""
        part = CoreChoice(p, f, uuid, root, changed, told)
        runs = {v["uuid"] for v in self.data[uri]["vms"] if v["state"] != "shut off"}
        self.bg(lambda: self.core_facts(uri), lambda x: part.wait.get_parent() and part.load(*x, runs, not self.hosts[uri].local),
                failed=lambda e: part.wait.get_parent() and part.wait.set_text(f"The cores of the computer could not be read: {e}"))
        return part

    def page_cores(self, uri):
        """Divide the computer's cores among several VMs, in one go."""
        p = Page("Divide the cores", f"Each ticked VM gets cores of its own, and {HOST} stays off them while that VM runs. {HOST} keeps a large part, because it moves "
                                     "the VMs' pictures and does the work for their disks and network.")
        wait = p.add_row(label("Loading…", "dim-label"))

        def show(found):
            if wait.get_parent() is None:       # the person has gone to another page
                return
            wait.destroy()
            self.core_plan(p, uri, *found)
            p.box.show_all()
        self.bg(lambda: self.core_facts(uri), show, failed=lambda e: wait.get_parent() and wait.set_text(f"The cores of the computer could not be read: {e}"))
        return p

    def core_plan(self, p, uri, found, vms, amd):
        """The rest of that page, once everything is known."""
        states = {v["uuid"]: v["state"] for v in self.data[uri]["vms"]}
        p.heading("VMs")
        ticks = {}
        for name, uuid, root in vms:
            own = [c for c in found if set(c.cpus) & cores.pinned(root)]
            w = Gtk.CheckButton(label=f"{name}  ({'has ' + which(own) if own else 'shares all cores'})", active=bool(own) or states[uuid] != "shut off")
            w.connect("toggled", lambda w: ticked(w))
            ticks[uuid] = p.add_row(w)
        f = p.add_row(Form())
        keep = f.spin("keep", f"Cores that {HOST} keeps", cores.host_share(found, sum(w.get_active() for w in ticks.values())), 0, len(found), hint="The ticked VMs get equal parts of the others.")
        kinds, state = two_kinds(found), dict(own=False, quiet=False)       # own: the person has chosen that number, so it no longer follows the ticks

        def number_changed(_w):
            if not state["quiet"]:
                state["own"] = True
                look()
        keep.connect("value-changed", number_changed)

        def ticked(_w):
            """Another number of VMs. The proposal for the computer itself depends on it."""
            if not state["own"]:
                state["quiet"] = True
                keep.set_value(cores.host_share(found, sum(w.get_active() for w in ticks.values())))
                state["quiet"] = False
            look()
        p.heading("Proposal")
        lines = p.add_row(Facts())
        trouble = p.add_row(label("", "caution"))
        trouble.set_no_show_all(True)

        def split():
            """What the choice comes to: (the computer's cores, [(name, uuid, its cores)])."""
            mine = [(n, u) for n, u, _r in vms if ticks[u].get_active()]
            host, parts = cores.divide(found, len(mine), f["keep"])
            return host, [(n, u, own) for (n, u), own in zip(mine, parts, strict=True)]

        def look():
            host, parts = split()
            lines.fill([(HOST, f"{count(host, kinds)} ({which(host)})", None, False), *((n, f"{count(own, kinds)} ({which(own)})", None, False) for n, _u, own in parts)])
            lines.show_all()
            words = []
            rest = [(n, cores.pinned(r), cores.alone(r)) for n, u, r in vms if not ticks[u].get_active() and cores.pinned(r)]
            for n, _u, own in parts:            # each warning once, however many VMs it is about
                words += cores.warnings(own, found, [*rest, *((m, cores.threads(o), True) for m, _v, o in parts if m != n)])
            trouble.set_text("\n".join(dict.fromkeys(words)))
            trouble.set_visible(bool(words))

        def give():
            _host, parts = split()
            if not parts:
                self.message("No VM is ticked.", "Tick the VMs that should get cores of their own.")
                return
            own = {u: c for _n, u, c in parts}
            self.core_save(uri, [(n, u, r, lambda x, c=own[u]: cores.give(x, c, found, amd=amd)) for n, u, r in vms if u in own])

        def share():
            had = [(n, u, r, cores.take_back) for n, u, r in vms if cores.pinned(r)]
            if not had:
                self.say("All VMs share all cores already.")
                return
            self.core_save(uri, had)
        p.add_row(row(button("Give each VM its cores", give, "suggested-action"), button("Share all cores again", share)))
        p.add_row(label("You see the changes before they are saved. A VM that is on gets its cores after it is fully shut down and started again. "
                        "To choose single cores, open Processor in the VM's list of hardware.", "dim-label"))
        look()
        if self.hosts[uri].local:
            self.core_use(p, found, vms)

    def core_use(self, p, found, vms):
        """Where everything really runs at this moment, so that one sees whether the division works."""
        p.heading("What runs where now")
        lines = p.add_row(Facts())

        def on(cpus):
            """These threads as cores, in words."""
            mine = [c for c in found if set(c.cpus) & cpus]
            return "all cores" if len(mine) == len(found) else which(mine)

        def show(now):
            if lines.get_parent() is None:
                return
            host = now[""]
            rows = [(f"{HOST}'s programs", f"{on(host.may)}, busy just now: {on(host.used)}", None, False)]
            for name, uuid, root in vms:
                if uuid not in now:
                    continue
                own, qemu = now[uuid]
                text = f"{on(own.may)}, busy just now: {on(own.used)}"
                waits = cores.pinned(root) and own.may != cores.pinned(root)        # it still runs with an earlier definition
                mixed = not waits and cores.alone(root) and own.may & host.may
                text += f". It gets {on(cores.pinned(root))} after a full shutdown" if waits else f". {HOST} still uses them, too" if mixed else ""
                rows += [(name, text, None, bool(mixed)), (f"QEMU's work for {name}", f"{on(qemu.may)}, busy just now: {on(qemu.used)}", None, False)]
            lines.fill(rows)
            lines.show_all()

        def again():
            self.bg(cores.use_now, show, failed=lambda e: lines.get_parent() and lines.fill([("This could not be read", str(e), None, True)]))
        p.add_row(row(button("Look again", again)))
        again()

    def core_save(self, uri, work):
        """Show the change of every VM, and save them all when the person agrees. work: [(name, uuid, definition, function that changes one)]."""
        h, changes = self.hosts[uri], []
        for name, uuid, root, alter in work:
            old = pretty(ET.tostring(root, encoding="unicode"))
            new = pretty(ET.tostring(alter(copy.deepcopy(root)), encoding="unicode"))
            if new != old:
                changes.append(compare.Change(name, old, new, compare.check_xml, "xml", "The VM's definition in libvirt.", key=uuid))
        if not changes:
            self.say("Nothing was changed.")
            return
        if compare.review(self, "Save these changes?", "“Now” is what each VM has. “After your approval” is what it gets, and you can still edit it.", changes, "Approve and save", tick=True):
            self.do("Saving", lambda: [h.define(ET.fromstring(c.text)) for c in changes if not c.skipped], "reload")
