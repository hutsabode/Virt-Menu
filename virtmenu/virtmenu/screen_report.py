"""The button Debug in the title bar: one press copies a report about the screen that is open now, to be pasted into a chat.

The whole Debug report is about everything and has grown to hundreds of thousands of characters, which is far too much to paste. This one has the open page's own part first, then what every
fault needs (versions, monitors, computers and VMs), and the newest lines of the log. Which parts a page gets is in AREAS: a new page needs its name there and nothing else, and without that it still
gets everything but a part of its own.

Nobody waits for it. What only the window's thread may read is taken down first and at once. The rest runs beside the window, every part in a thread of its own, and a part that doesn't answer
is left out with a word about it: this is pressed when something hangs.

It is there while virtual-virtman is being tested. To turn it off: Settings > virtual-virtman itself > "Notes, the back arrow and the log", or BUTTON below. To take it out: delete this file, and every line that
names screen_report, ScreenReport, sound_debug, self.report or debug_… (app.py, cards.py, screens.py, sound_graph_page.py, tuning.py, and tests/test_screen_report.py)."""
import difflib
import os
import re
import threading
import time
import traceback
import urllib.parse

import cairo
from gi.repository import Gdk, GLib, Gtk

from . import __version__, cores, debug, distro, gpu, notebook, permission, programs_report, redraw, sound_graph, sound_keeper

BUTTON = True                                   # whether the button is there at all
WAIT = 25                                       # seconds until a part that doesn't answer is left out
MOST, PART = 60000, 14000                       # characters of the whole report, and of one part. The general report of Move Programs may have twice as much
LINES, FAULTS = 180, 50                         # the newest lines of the log, and lines of errors from further back
BEFORE = 60                                     # the last lines of the run before this one
STARTED = re.compile(r"(?m)^\d{4}-\S+ \S+ INFO virtual-virtman \S+ started, ")       # the first line of each run, see debug.start()
FILE_MOST = 4 << 20                             # bytes that are read of one log file, from its end
CUT = {"Log": 20000, "The run before this one": 10000}      # characters of parts that have another limit than PART
COMMON = "", "virtmenu", "qemu", "libvirt", "admin", "administrator"     # accounts that say nothing about the person, and whose names are parts of many paths
LARGE, STAYS = 80, 1800                         # the size of the word that says how it went, in points, and for how many milliseconds it stays
ROWS = 60                                       # lines of one list on the screen
PRIVATE = "private"                             # the style class of a widget whose text never gets into a report, such as a code that lets somebody in
NOTES = ("notes", "herenotes", "meshnotes", "work")     # the person's own notes, which are in no report, see README.md
SECRET = re.compile(r"(?i)pass|secret|token|key|code|login|user|mark|serial")      # settings whose names have this are left out
WORDS = "Debug", "Wait…", "Copied", "Failed"       # what the button says: before, while it collects, and how it went. Short, because a narrow window has little room there

# Pages -> the parts that they get, each a method of ScreenReport named part_…, in this order. A page of a VM always gets "vm" first
VM_PAGES = {
    "gpu": ("gpu",), "picture": ("move",), "fromhere": ("move",), "invm": ("services",), "inside": ("cores",), "backups": ("backups",), "snapshots": ("snapshots",), "share": ("sharing",),
    "vmrdp": ("net",), "hardware": ("cards",), "addhardware": ("cards",), "facts": ("cards",)}
AREAS = {
    ("soundgraph", "soundrecord", "soundshare"): ("sound",),
    ("programs", "desk", "wall", "far", "farhand", "layout", "square", "moveit"): ("move",),
    ("mesh", "meshsee", "meshterm", "meshnotes", "meshdrives"): ("mesh_computer", "mesh", "far"),
    ("meshes", "meshgroup", "meshserver", "meshsetup", "newmesh"): ("mesh",),
    ("nets", "net", "netxml", "newnet"): ("net",),
    ("pools", "pool", "newpool", "poolxml", "files", "images", "imagejob", "convert", "virtualbox"): ("storage",),
    ("allbackups", "inbackup"): ("backups",),
    ("gpu-home", "gpu-auto", "gpu-single", "gpu-multi", "gpu-custom", "gpu-groups", "gpu-board", "gpu-status", "gpu-files", "gpu-undo", "gpu-elsewhere", "awake", "drivers"): ("gpu",),
    ("cores", "speed", "host"): ("cores",),
    ("sharing", "options", "others", "next", "hotkey"): ("sharing",),
    ("connect", "connections", "connfault", "connsteps", "hosterr", "remotes", "remote", "remoteset", "newremote", "pieces", "winhome", "reach", "here", "there"): ("connections", "services", "net"),
    ("create", "configure", "build", "building", "part", "clone", "edit"): ("drafts", "cards", "storage"),
    ("dosbox", "dos", "dosset", "dosconf", "dosmass", "newdos"): ("dosbox",),
    ("ai", "ask"): ("ai",)}


class Word(Gtk.Window):
    """One very large word in the middle, which says how it went without anybody having to look for it or to read small text. It takes no clicks and no keys, and goes by itself."""

    def __init__(self, near, whole):
        """near: the button that was pressed. whole: whether the word goes into the middle of the monitor, because the button is in the bar of full screen and not in the window."""
        top = near.get_toplevel()
        super().__init__(type=Gtk.WindowType.POPUP, transient_for=top, accept_focus=False, can_focus=False)
        self.label = Gtk.Label(margin=40)
        box = Gtk.EventBox()                    # a popup of its own style, because the theme's colours may have too little contrast
        box.add(self.label)
        look = Gtk.CssProvider()
        look.load_from_data(b"* { background: #000; color: #fff; }")
        box.get_style_context().add_provider(look, Gtk.STYLE_PROVIDER_PRIORITY_USER)
        self.add(box)
        gdk = top.get_window()
        _, x, y = gdk.get_origin()
        at = top.get_display().get_monitor_at_window(gdk).get_geometry()
        self.middle = (at.x + at.width // 2, at.y + at.height // 2) if whole else (x + gdk.get_width() // 2, y + gdk.get_height() // 2)

    def show_word(self, word, milliseconds=0):
        """milliseconds: how long it stays. 0 stays until the next word."""
        self.label.set_markup(f'<span font_desc="Sans Bold {LARGE}">{GLib.markup_escape_text(word)}</span>')
        self.get_child().show_all()
        wide, high = self.get_preferred_size()[1].width, self.get_preferred_size()[1].height
        self.resize(wide, high)
        self.move(self.middle[0] - wide // 2, self.middle[1] - high // 2)
        self.show()
        self.input_shape_combine_region(cairo.Region())     # clicks go to what is below
        if milliseconds:
            GLib.timeout_add(milliseconds, lambda: self.destroy() and False)


# ---------------------------------------------------------------- what the screen shows

def grey(w):
    return "" if w.get_sensitive() else " (grey)"


def hidden_field(w):
    """Whether a field holds something that nobody else may see: one with dots, and one for a password or a code, also while its text shows."""
    return not w.get_visibility() or w.get_style_context().has_class(PRIVATE) or w.get_input_purpose() in (Gtk.InputPurpose.PASSWORD, Gtk.InputPurpose.PIN, Gtk.InputPurpose.DIGITS)


def table(view):
    """The lines of a list as they show, with the chosen one marked. Each cell is asked for its text, so this also has what the list only puts together while it draws."""
    model, out, chosen = view.get_model(), [], view.get_selection()
    if model is None:
        return out

    def walk(it, deep):
        while it is not None and len(out) <= ROWS:
            path, cells = model.get_path(it), []
            for column in filter(Gtk.TreeViewColumn.get_visible, view.get_columns()):
                column.cell_set_cell_data(model, it, False, False)
                for cell in column.get_cells():
                    if isinstance(cell, Gtk.CellRendererText) and cell.get_visible() and cell.get_property("text"):
                        cells.append(cell.get_property("text").replace("\n", " / "))
                    elif isinstance(cell, Gtk.CellRendererToggle) and cell.get_visible():
                        cells.append("[x]" if cell.get_active() else "[ ]")
            out.append(f"{'> ' if chosen.iter_is_selected(it) else '- '}{'  ' * deep}{' | '.join(cells)}")
            if model.iter_has_child(it) and view.row_expanded(path):
                walk(model.iter_children(it), deep + 1)
            it = model.iter_next(it)
    walk(model.get_iter_first(), 0)
    return [*out[:ROWS], "(more lines are left out)"] if len(out) > ROWS else out


def kids(w):
    """What is in a container, in the order in which people read it. GTK gives the cells of a grid from the last one to the first."""
    found = []
    w.forall(found.append)
    if isinstance(w, Gtk.Grid):
        place = lambda c: [w.child_get_property(c, x) for x in ("top-attach", "left-attach")]      # noqa: E731
        rows = {}
        for c in sorted(found, key=place):
            rows.setdefault(place(c)[0], []).append(c)
        return list(rows.values())
    return [[c] for c in found]


def seen(w):
    """What a widget and everything in it shows now, as lines of text. Text that the person writes, such as notes, and what is in a terminal stay out, and so does every secret."""
    if not w.get_mapped():
        return []
    if w.get_style_context().has_class(PRIVATE):
        return ["(private, left out)"]
    if isinstance(w, Gtk.Label):
        return [w.get_text()] if w.get_text().strip() else []
    if isinstance(w, Gtk.Entry):                # also a field for a number
        return [f"<{'hidden, left out' if hidden_field(w) else w.get_text()}>{grey(w)}"]
    if isinstance(w, Gtk.TextView):
        return [f"(a text of {w.get_buffer().get_char_count()} characters, left out)"]
    if isinstance(w, Gtk.TreeView):
        return table(w)
    if isinstance(w, Gtk.ComboBoxText):
        return [f"<{w.get_active_text() or ''} ▾>{grey(w)}"]
    if isinstance(w, Gtk.Switch):
        return [f"({'on' if w.get_active() else 'off'}){grey(w)}"]
    if isinstance(w, Gtk.Scale):
        return [f"(slider at {w.get_value():g} of {w.get_adjustment().get_upper():g}){grey(w)}"]
    if isinstance(w, Gtk.FileChooserWidget):
        return ["(a list of files)"]
    inside = []
    if isinstance(w, Gtk.Container):
        each = []
        for cells in kids(w):                   # more than one only in a row of a grid, where they belong on one line
            texts = [x for x in map(seen, cells) if x]
            each += [[" | ".join(x[0] for x in texts)]] if len(texts) > 1 and all(len(x) == 1 for x in texts) else texts
        # What stands side by side is one line, as long as each of them is only one
        beside = isinstance(w, Gtk.Orientable) and not isinstance(w, Gtk.Paned) and w.get_orientation() == Gtk.Orientation.HORIZONTAL and all(len(x) == 1 for x in each)
        inside = [" | ".join(x[0] for x in each)] if beside and each else [line for x in each for line in x]
    if isinstance(w, Gtk.ToggleButton) and (isinstance(w, Gtk.CheckButton) and w.get_mode()):
        return [f"{'[x]' if w.get_active() else '[ ]'} {' '.join(inside)}{grey(w)}"]
    if isinstance(w, Gtk.Button):
        text = " ".join(inside) or w.get_tooltip_text() or "a button without words"
        return [f"[{text}]{' (pressed)' if isinstance(w, Gtk.ToggleButton) and w.get_active() else ''}{grey(w)}"]
    return inside


def without_notes(text):
    """Take out what the person wrote in the notes, which also stands on other pages, such as the client whom a computer belongs to."""
    now = notebook.read()
    written = [x for c in now["computers"].values() for x in (c.get("client", ""), *c.get("text", "").splitlines())] + [x for d in now["done"] for x in (d.get("client", ""), *d.get("what", "").splitlines())]
    for x in sorted({x.strip() for x in written}, key=len, reverse=True):       # the longest first, because a short one can be a part of it
        if len(x) > 2:
            text = re.sub(rf"(?<!\w){re.escape(x)}(?!\w)", "(a note)", text)
    return text


def strangers(uris, remotes):
    """[(what must not be in a report, what stands there instead)] for the other computers that the person connects to: their names and the accounts there."""
    out = []
    for i, (who, _at, host) in enumerate([urllib.parse.urlsplit(u).netloc.rpartition("@") for u in uris] + [(r.get("user") or "", "@", r.get("host") or "") for r in remotes]):
        out += [(re.sub(r":\d+$", "", host), f"(computer {i + 1})"), (who, "(user)")]
    return [(word, instead) for word, instead in out if word.lower() not in COMMON]


def plain(value):
    """A setting without what lets somebody in: whatever has such a name is left out, at every depth."""
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items() if not SECRET.search(str(k))}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    return value if isinstance(value, (bool, int, float, type(None))) else str(value)[:120]


# ---------------------------------------------------------------- putting it together

def short(text, most):
    """The beginning and the end of a text that is too long."""
    half = most // 2
    return text if len(text) <= most else f"{text[:half]}\n(… {len(text) - 2 * half} characters are left out here …)\n{text[-half:]}"


def made(make):
    """One part of the report. Where it fails, the reason is the finding, with the last steps to it. It doesn't go into the log as well, or the next report would be full of this one's."""
    try:
        return str(make() or "(nothing)")
    except Exception as e:
        return f"This part could not be made: {type(e).__name__}: {e}\n{''.join(traceback.format_tb(e.__traceback__)[-2:])}"


def collect(parts, wait=None):
    """[(title, function)] -> [(title, text)]. All at once, each in a thread of its own, and for no longer than wait seconds together. The threads don't keep the program from closing."""
    found, began, wait = {}, time.monotonic(), WAIT if wait is None else wait

    def work(i, make):
        found[i] = made(make)
    threads = [threading.Thread(target=work, args=(i, make), daemon=True) for i, (_title, make) in enumerate(parts)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(max(0, wait - (time.monotonic() - began)))
    return [(title, found.get(i, f"(no answer within {wait:g} seconds)")) for i, (title, _make) in enumerate(parts)]


def recent_log(text=None):
    """The newest lines of the log, and errors from before those."""
    lines = (debug.tail(debug.LOG, 3000) if text is None else text).splitlines()
    new, old = lines[-LINES:], "\n".join(lines[:-LINES])
    faults = programs_report.log_parts(old)[1][-FAULTS:]
    return "\n".join([*(["Errors from before:", *faults, "", "The newest lines:"] if faults else ()), *(x[:600] for x in new)])


def log_files():
    """This window's log, back to where the run before the present one began, which can be in an older file: a full log is put aside as virtmenu.log.1, and so on."""
    text = ""
    for path in (debug.LOG, *(f"{debug.LOG}.{i + 1}" for i in range(debug.LOG_KEPT))):
        try:
            with open(path, "rb") as f:
                f.seek(max(0, os.path.getsize(path) - FILE_MOST))
                text = f.read().decode("utf-8", "replace") + text
        except OSError:                         # no older one
            break
        if len(STARTED.findall(text)) > 1:
            break
    return text


def crash_of(began, text):
    """What Python wrote when the run that started at this time broke down in a library, or "". text: all of crash.log, where each start has a line of its own, written just before the one in the log."""
    runs = re.split(r"(?m)^-- started (\S+ \S+)$", text)
    mine = [body for at, body in zip(runs[1::2], runs[2::2]) if at <= began]
    return mine[-1].strip() if mine else ""


def run_before(text=None, crashes=None):
    """How the run before this one ended. When the window hangs, people start it again and only then press the button, and a hang often leaves no error. So here are that run's first line, which has its
    version, and its last ones."""
    lines = (log_files() if text is None else text).splitlines()
    starts = [i for i, x in enumerate(lines) if STARTED.match(x)]
    if not starts:
        return "(The log doesn't go back to the start of this run.)"
    now, before = starts[-1], starts[-2] if len(starts) > 1 else None
    run = lines[before or 0:now]
    if not run:
        return "(There is none in the log.)"
    out = [f"It began: {run[0]}" if before is not None else "(Its first line, with the version, is no longer in the log.)", f"The next start: {lines[now][:19]}"]
    last = run[1:][-BEFORE:] if before is not None else run[-BEFORE:]
    if last and now - len(last) >= len(lines) - LINES:          # they are in the part "Log" anyway
        out.append("Its last lines are in the log below.")
    else:
        out += ["Its last lines:", *(x[:600] for x in last)]
    crash = crash_of(run[0][:19], debug.tail(os.path.join(debug.FOLDER, "crash.log"), 3000) if crashes is None else crashes) if before is not None else ""
    return "\n".join([*out, *(["It broke down:", crash] if crash else ())])


def root_part(vm, wanted):
    """What only root may read, out of the same program that makes its part of the Debug report. Only when that needs no password now: nobody expects that question from a button that copies something.
    vm: the real name of a VM, or "". wanted: the titles of other sections."""
    if not (os.geteuid() == 0 or permission.keeper.has() or permission.never()):
        return "(Left out, because it needs the administrator's password. It is there after virtual-virtman has asked for the password once, and always in the whole Debug report.)"
    r = permission.run("report", capture_output=True, text=True, errors="replace", stdin=-3, timeout=WAIT * 2)       # -3 is subprocess.DEVNULL
    if r.returncode:
        return f"(missing: {r.stderr.strip()})"
    return chosen_sections(r.stdout, vm, wanted)


def chosen_sections(text, vm, wanted):
    """The sections of a report that matter here. Of a VM's, only what comes after its definition, which the report has already."""
    cut = re.split(r"(?m)^===== (.*) =====$", text)
    out = []
    for title, body in zip(cut[1::2], cut[2::2]):
        if vm and title == f"VM {vm}":
            out.append("QEMU log:" + body.partition("\nQEMU log:")[2].rstrip())
        elif title in wanted:
            out.append(f"{title}:\n{short(body.strip(), PART // 2)}")
    return "\n\n".join(out) or "(nothing)"


def definitions(dom):
    """A VM's definition for its next start, and how the running one differs."""
    later = dom.XMLDesc(2)                      # libvirt leaves out its passwords by itself
    if not dom.isActive():
        return later
    changes = difflib.unified_diff(later.splitlines(), dom.XMLDesc(0).splitlines(), "next start", "running now", lineterm="", n=0)
    return f"{later}\nIt runs. What is different now:\n" + short("\n".join(changes), PART // 2)


def graph(world, rules, canvas):
    """The sound graph as text: PipeWire's boxes with their channels, the cables, and what the drawing makes of it. Names of songs and web pages are not in it."""
    out = [f"Drawing: {'zoom {:.2f}, {} boxes, {} cables'.format(canvas.zoom, len(canvas.boxes), len(canvas.cables)) if canvas else 'not open'}",
           f"Usual devices: {world.default}", "Boxes (key, name, kind, nodes, channels out and in, volume):"]
    for b in world.boxes.values():
        out.append(f"  {b.key} | {b.label} | {b.kind} | nodes {b.nodes} | out {list(b.outs)} in {list(b.ins)} | {b.volume:.0%}{' muted' if b.muted else ''}{'' if b.here else ', not there now'}{', recorded' if b.taped else ''}")
    out += ["Cables:", *(f"  {a} -> {b}: {sorted(pairs, key=str)}" for (a, b), pairs in world.cables().items())]
    out += [f"Streams, by node: {({n: {k: v for k, v in f.items() if k != 'media'} for n, f in world.facts.items()})}", f"Told to WirePlumber: {world.targets}",
            "Rules: " + str({k: plain(v) for k, v in rules.items() if k != "places"})]
    return "\n".join(out)


class ScreenReport:
    """The part of the window with the button and with what each area knows."""
    debug_busy = False

    def debug_button(self, node=None):
        """The button. node: a function that gives the page that it is about, for a place that isn't the window's own, such as the bar in full screen. None: the open page."""
        b = Gtk.Button(label=WORDS[0], no_show_all=not BUTTON, tooltip_text="Copies everything about the open screen for finding a fault. Then paste it into the chat with Ctrl+V. Passwords and keys are left out")
        b.get_child().set_width_chars(max(map(len, WORDS)))    # it says what it does at the same place, and its neighbours don't move
        b.connect("clicked", lambda _b: self.debug_here(b, node and node()))
        return b

    def debug_in_bar(self):
        """The one in the title bar. It is there on every page, in a small window too, and costs the page no room."""
        self.debug_top = self.debug_button()
        return self.debug_top

    def debug_pressed_through(self, at):
        """A question is open and gets all clicks. This button works all the same, because a question or an error can be what the report is about. at: what was clicked. Returns whether it was this button."""
        if not (at is self.debug_top or at.is_ancestor(self.debug_top)):
            return False
        self.debug_here(self.debug_top)
        return True

    def debug_here(self, b, node=None):
        """Collect the report and put it into the clipboard. b: the button, which says how it goes."""
        if self.debug_busy:
            return
        self.debug_busy, node = True, node or self.current or "home"
        b.set_label(WORDS[1])
        said = Word(b, b.get_toplevel() is not self or self.covers_all())
        waits = GLib.timeout_add(600, lambda: said.show_word(WORDS[1]) and False)      # most reports are there sooner

        def ended(word):
            self.debug_busy = False
            b.set_label(word)
            if GLib.main_context_default().find_source_by_id(waits):
                GLib.source_remove(waits)
            said.show_word(word, STAYS)
            GLib.timeout_add(4000, lambda: self.debug_busy or b.set_label(WORDS[0]) and False)

        def done(text):
            Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(text, -1)
            ended(WORDS[2])
            self.say(f"The report about this screen is copied, {len(text) // 1000 + 1} thousand characters. Paste it into the chat with Ctrl+V")

        def failed(e):
            ended(WORDS[3])
            self.message("The report could not be made.", str(e))
        try:
            rest = self.screen_report(node)     # before the word shows, so that it is about what the person saw
        except Exception as e:                  # this is for the time when something is broken, so it has to work again the next time
            debug.log.exception("The report about the screen could not be made")
            failed(e)
            return
        self.bg(rest, done, failed=failed)

    def screen_report(self, node):
        """Called on the window's own thread: takes down what only that one may read, and returns the function that does the rest and gives the text."""
        kind, *args = node.split("|")
        mine = [("What the screen shows", self.part_screen(kind))]
        for name in self.debug_areas(kind, args):
            try:
                mine += getattr(self, f"part_{name}")(*args)
            except Exception as e:              # the other parts are of use without it
                debug.log.exception("A part of the report could not be made")
                mine.append((name, lambda e=e: f"This part could not be made: {type(e).__name__}: {e}"))
        others = strangers(self.hosts, self.cfg["remotes"])
        common = [("This window and computer", self.part_common()), ("The run before this one", run_before), ("Log", recent_log)]

        def rest():
            words, at = [*debug.names(), *others], len(mine)
            # Cleaned before it is cut to its length, or half of a secret could stay where the cut is
            found = [debug.section(title, short(debug.clean(text, words), PART * 2 if title == MOVE else CUT.get(title, PART))) for title, text in collect(mine + common)]
            own, end = "".join(found[:at]), "".join(found[at:])
            head = debug.clean(f"virtual-virtman {__version__}, report about the screen {node}, {time.strftime('%F %T')}\n", words)
            return head + short(own, max(MOST - len(end), MOST // 2)) + end
        return rest

    def debug_areas(self, kind, args):
        """Which parts a page gets."""
        found = next((areas for kinds, areas in AREAS.items() if kind.replace("_", "-") in kinds), ())
        if len(args) >= 2 and not found and self.vm(*args[:2]):         # a VM's pages, and its screens in full screen
            found = "vm", *VM_PAGES.get(kind, ())
        return found

    # -- the parts. Each gets what stands behind the page's name, and returns [(title, function that gives the text away from the window's thread)]

    def part_screen(self, kind):
        """The texts, buttons, fields and lists that the person sees now."""
        if kind in NOTES:
            return lambda: "(The notes on this page are private and left out.)"
        try:
            card = self.cards[-1] if self.cards else None
            out = [f"A question or message is open: {' / '.join(seen(card))}"] if card else []
            out += seen(self.main) or ["(the page is covered)"]
            out += ["", "Beside it:", *(seen(self.side) or ["(hidden)"]), f"Status line: {self.status_text.get_text()}"]
        except Exception as e:
            debug.log.exception("What the screen shows")
            out = [f"This could not be read: {type(e).__name__}: {e}"]
        return lambda: without_notes("\n".join(out))

    def part_common(self):
        """What every fault can depend on."""
        d, (wide, high) = self.get_display(), self.get_size()
        out = [f"Session {os.environ.get('XDG_SESSION_TYPE')}, desktop {os.environ.get('XDG_CURRENT_DESKTOP')}, drawn through {os.environ.get('GDK_BACKEND') or type(d).__name__}, GTK 3.{Gtk.get_minor_version()}.{Gtk.get_micro_version()}",
               f"Window {wide} x {high}, {'maximized, ' if self.is_maximized() else ''}{'full screen, ' if self.covers_all() else ''}{self.columns} columns fit, {'low, ' if self.low else ''}text {self.cfg['text_size']}, work under way: {self.jobs}"]
        if debug.redraw:                        # a window that is no longer drawn looks like a program that hangs
            out.append(f"{debug.redraw.said(self)}. {redraw.held()}")
        for i in range(d.get_n_monitors()):
            m = d.get_monitor(i)
            r = m.get_geometry()
            out.append(f"Monitor {m.get_model()}: {r.width} x {r.height} at {r.x}, {r.y}, scale {m.get_scale_factor()}, {m.get_refresh_rate() / 1000:g} Hz{', main' if m.is_primary() else ''}")
        for uri, data in ((u, self.data.get(u)) for u in self.hosts):
            out.append(f"{uri}: " + ("not asked yet" if data is None else str(data) if not isinstance(data, dict) else ", ".join(f"{v['name']} {v['state']}{' (crashed)' if v.get('crashed') else ''}" for v in data["vms"]) or "no VMs"))
        out.append(f"Small settings that were changed: {plain(self.cfg['tuned'])}")
        out.append("Settings: " + str({k: plain(v) for k, v in sorted(self.cfg.items()) if isinstance(v, (bool, int, float, str, type(None))) and not SECRET.search(k)}))
        return lambda: "\n".join([*out, distro.HOST, debug.sh("uname", "-r"), debug.sh("uptime"), debug.sh("free", "-m"), debug.sh(*distro.versions_command())])

    def part_vm(self, uri, uuid, *_):
        h, v, desk = self.hosts[uri], self.vm(uri, uuid), self.desks.get(f"{uri}|{uuid}")
        facts, shown, plan = self.screen_facts(uri, uuid), self.pictures_say(), (self.gpu_plans().get(uuid) or {}) if uri == gpu.URI else {}
        said = self.volume_text(self.volume_of_vm(uri, uuid))
        usb = "\n".join(str(plain(r)) for r in desk.usb.rows) if desk else "(its screen was not opened)"
        out = [("The VM and its screen", lambda: f"{facts()}\n{said}"), ("Open pictures", shown), ("The helper's log in the VM", lambda: programs_report.helper_log(h.dom(uuid))),
               ("Definition", lambda: definitions(h.dom(uuid))), ("Passthrough setup", lambda: str(plain(plan) or "none")), ("USB devices as the list has them", lambda: usb)]
        if uri == gpu.URI:
            out.append(("QEMU's log and boot messages", lambda: root_part(v["real"], ("When a VM broke down",))))
        return out

    def part_gpu(self, *_):
        root = "Passthrough log", "Readiness", "Kernel messages"
        return [*self.part_cards(), ("Passthrough setup", lambda: debug.tail(gpu.PLANS, 300)), ("PCI devices", debug.pci_devices), ("Kernel's command line", lambda: debug.tail("/proc/cmdline")),
                ("Administrator's part", lambda: root_part("", root))]

    def part_cards(self, *_):
        return [("Graphics cards", lambda: "\n".join(f"{d.addr} group {d.group} driver {d.driver} integrated {d.integrated} boot {d.boot_vga} monitors {d.displays}  {d.name}" for d in gpu.gpus(gpu.scan())))]

    def part_move(self, *_):
        return [(MOVE, programs_report.gather(self, gpu.URI))] if gpu.URI in self.hosts else []

    def part_sound(self, *_):
        world, rules, canvas, wrong = self.sound_world, dict(self.sound_rules), self.sound_canvas, dict(self.sound_wrong)
        if canvas is None:                      # only the graph itself keeps an eye on PipeWire
            drawn = lambda: graph(sound_graph.read_world(sound_graph.dump()), rules, None)      # noqa: E731
        else:
            said = made(lambda: graph(world, rules, canvas))      # now, because the drawing belongs to the window's thread
            drawn = lambda: said                # noqa: E731
        return [("Sound graph", drawn), ("What doesn't run", lambda: str(wrong)), ("Whether PipeWire keeps up now", debug.sound_now), ("The service that keeps the cables", lambda: str(plain(sound_keeper.status()) or "it does not run")),
                ("PipeWire's own list", lambda: debug.sh("wpctl", "status"))]

    def answering(self):
        """{address: host} of the connections that answer. Another one would hold up the rest or fail it, and what is wrong with it stands under "This window and computer"."""
        return {u: h for u, h in self.hosts.items() if isinstance(self.data.get(u), dict)}

    def part_net(self, *_):
        hosts = self.answering()

        def nets():
            return "\n".join(f"{uri}: {n.name()}, {'on' if n.isActive() else 'off'}\n{n.XMLDesc(0)}" for uri, h in hosts.items() for n in h.open().listAllNetworks())
        return [("Network cards of this computer", lambda: "\n".join([debug.sh("ip", "-br", "link"), debug.sh("ip", "-br", "address"), debug.sh("ip", "route")])),
                ("Networks of the VMs", nets), ("Network cards of the VMs that run", debug.vm_cards)]

    def part_storage(self, *_):
        hosts = self.answering()

        def pools():
            return "\n".join(f"{uri}: {p.name()}, {'on' if p.isActive() else 'off'}, starts by itself {p.autostart()}, size, used and free {p.info()[1:]}\n{p.XMLDesc(0)}" for uri, h in hosts.items() for p in h.open().listAllStoragePools())
        return [("Storage", pools), ("Drives", lambda: debug.sh("lsblk", "-o", "NAME,SIZE,TYPE,FSTYPE,MOUNTPOINTS,MODEL")), ("Free space", lambda: debug.sh("df", "-h", "-x", "tmpfs", "-x", "squashfs"))]

    def part_snapshots(self, uri, uuid, *_):
        h = self.hosts[uri]
        return [("Snapshots", lambda: "\n".join(s.getXMLDesc(0).partition("<domain")[0] for s in h.dom(uuid).listAllSnapshots()) or "none")]

    def part_backups(self, *_):
        from . import backup                    # only for these pages, and the window doesn't need it otherwise
        return [("Backups", lambda: f"Settings: {plain(backup.settings())}\nDone: {plain(backup.history())}\nNow: {backup.running()}"),
                ("Timer", lambda: debug.sh("systemctl", "--user", "list-timers", "virtmenu*", "--all", "--no-pager")),
                ("Log of the backups", lambda: debug.tail(os.path.join(debug.FOLDER, "virtmenu-backup.log"), 150))]

    def part_cores(self, *_):
        return [("Cores: where programs and VMs run now", cores.report), ("Processor", lambda: debug.sh("lscpu").split("Vulnerab")[0])]

    def part_sharing(self, *_):
        from . import share
        return [("Mouse and keyboard for VMs", lambda: f"{debug.tail(share.config_path())}\nNow: {share.running() or 'the background program does not run'}\n{debug.tail(os.path.join(debug.FOLDER, 'share.log'), 120)}")]

    def part_connections(self, *_):
        said = [f"{uri}: {'answers' if isinstance(self.data.get(uri), dict) else self.data.get(uri) or 'not asked yet'}" for uri in self.hosts]
        remotes = plain(self.cfg["remotes"])
        return [("Connections", lambda: "\n".join([*said, f"Saved remote desktops: {remotes}", "Ports that wait for calls:", debug.sh("ss", "-ltn")]))]

    def part_services(self, *_):
        return [("virtual-virtman's services", lambda: "\n".join([debug.sh("systemctl", "--user", "list-units", "virtmenu*", "--all", "--no-pager"), debug.sh("systemctl", "list-units", "virtmenu*", "virt*d.s*", "libvirtd*", "--all", "--no-pager")])),
                ("Log of virtual-virtman on a VM's monitors", lambda: debug.tail(os.path.join(debug.FOLDER, "virtmenu-in-vm.log"), 100))]

    def part_mesh(self, *_):
        out = []
        for s in self.cfg["mesh"]:
            server = self.mesh_servers.get(s["id"])
            out.append(f"Server {s['id'][:6]}: {'connected' if server and server.connected else self.mesh_says(server)}")
        return [("MeshCentral servers", lambda: "\n".join(out) or "none")]

    def part_mesh_computer(self, sid, node, *_):
        c = self.mesh_computer(sid, node)
        return [("This computer", self.session_report(sid, c)), ("Open pictures", self.pictures_say())] if c else [("This computer", lambda: "MeshCentral doesn't list it now.")]

    def part_far(self, *_):
        said = self.far_text()
        return [("Programs on MeshCentral computers", lambda: said)]

    def part_drafts(self, *_):
        said = "\n".join(f"{which}: part {d.now}, {plain(getattr(d, 'given', {}))}, warned of: {getattr(d, 'vital', '')}" for which, d in self.drafts.items())
        return [("New VMs that are being put together", lambda: said or "none")]

    def part_dosbox(self, uuid="", *_):
        from . import dosbox
        out = [("DOSBox programs", lambda: str(dosbox.programs())), ("Machines", lambda: str(plain(dosbox.every())))]
        if uuid in [m["uuid"] for m in dosbox.every() if "uuid" in m]:
            out += [("This machine", lambda: f"state {dosbox.state(uuid)}\n{dosbox.output(uuid)}"), ("Its settings", lambda: dosbox.conf(uuid))]
        return out

    def part_ai(self, *_):
        e = self.engine
        said = f"Model {self.cfg['ai_model']}, " + (f"engine {e.size}, {'runs' if e.process and e.process.poll() is None else 'rests'}" if e else "no engine yet")
        return [("AI", lambda: f"{said}\n{debug.tail(debug.LOG + '.ai', 80)}")]


MOVE = "Programs, monitors and helpers"
