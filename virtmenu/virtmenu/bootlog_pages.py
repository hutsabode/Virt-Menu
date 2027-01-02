"""Shows a VM while it starts, from its BIOS on: beside the wait for the card's picture, and on a page of its own."""
import os
import pty
import queue
import re
import subprocess
import threading
import time
import tty

from gi.repository import Gdk, GLib, Gtk, Vte

from . import bootlog, connect, core, debug, gpu, guest
from .displays import terminal_keys
from .miniatures import decoded
from .ui import Page, Scroll, button, clear, label, row

F_NAMES = {**{58 + n: f"F{n}" for n in range(1, 11)}, 87: "F11", 88: "F12"}      # by their Linux numbers
DARK = bytes(range(41))
MODIFIERS = {29, 97, 42, 54, 56, 100, 125, 126}         # Ctrl, Shift, Alt and Super, by their Linux numbers
DOWN, ENTER = 108, 28
F2 = 60                                         # opens the setup of the BIOS, by its Linux number
CLEARED = re.compile(rb"(?:\x1b(?:\[[0-9;=?]*[A-Za-z]?)?|\s)+\Z")
ANSWERS = re.compile(r"\x1b\[\??[\d;]*[Rcn]|\x1b\[\?[\d;]*\$y|\x1b[P\]].*?(?:\x1b\\|\x07)", re.S)
IN_SETUP = 60                                   # the same, while the BIOS setup is open. The virtual screen shows it, too
WIPE = b"\x1b[H\x1b[2J\x1b[3J"                  # empties the box. In the order of the text, while reset() can come before what was fed a moment ago
SILENT = 4                                      # seconds without a word on the serial port, after which the screen is worth a look
NOT_KEPT = "The messages of this VM are not kept yet. “Keep them” changes that from its next start."


def colour(text):
    c = Gdk.RGBA()
    c.parse(text)
    return c


class Messages(Vte.Terminal):
    """Follows what a VM writes to its serial port. As a list, every line stays and errors are red. Otherwise it looks as the BIOS
    and the system drew it."""

    def __init__(self, uuid, on_new=None, as_list=False, far=None):
        """uuid: the VM. on_new: called after something new came. as_list: whole lines with the faulty ones in red, instead of a terminal that
        shows what the system draws. far: a bootlog.There, when the VM runs on another computer. It is closed together with this.

        The terminal is looked after 25 times a second so that typing feels direct. The list has time."""
        super().__init__(hexpand=True, vexpand=True, input_enabled=False)
        self.as_list, self.held, self.speaks, self.tail = as_list, b"", False, b""
        self.uuid, self.on_new, self.at, self.start, self.problem = uuid, on_new, 0, None, ""
        self.far = far
        self.set_scrollback_lines(20000)
        self.set_colors(colour("#e6e6e6"), colour("#000000"), None)
        terminal_keys(self)
        self.look()
        self.timer = GLib.timeout_add(500 if as_list else 40, self.look)
        self.connect("destroy", lambda *_: (GLib.source_remove(self.timer), far and far.close()))

    def look(self):
        """Show what the VM has written since the last look. libvirt keeps it in a file, which begins anew at each start of the VM. That shows in a
        file that got shorter or in another start time, and everything is then forgotten and read from the beginning."""
        try:
            data, end = self.far.read(self.at) if self.far else bootlog.read(self.uuid, self.at)
        except FileNotFoundError:
            data, end, problem = b"", 0, bootlog.NOT_YET
        except OSError as e:
            data, end, problem = b"", 0, e.strerror if self.far else f"The messages cannot be read: {e.strerror}. Your account must be in the group libvirt. Sign in again after adding it."
        else:
            problem = self.far.problem if self.far else ""
        start = self.far.which() if self.far else bootlog.which(self.uuid)
        if end < self.at or start and self.start and start[0] != self.start[0]:     # the VM was started again
            self.reset(True, True)
            self.held, self.speaks, self.tail = b"", False, b""
            data = b""
            end = 0                             # all of it, at the next look
        changed = bool(data) or problem != self.problem or end < self.at
        self.at, self.start, self.problem = end, start, problem
        if data:
            if self.shown:                      # the reason for the empty box is not true any more
                self.feed(WIPE)
                self.shown = ""
            self.speaks = bootlog.speaks(self.tail + data, self.speaks)
            self.tail = (self.tail + data)[-4000:]
            self.show_more(self.held + data)
        if changed and self.on_new:
            self.on_new()
        if problem != self.shown and self.as_list and not self.at:
            # An empty black box looks like a fault, so the reason stands in it, too
            self.feed(WIPE + f"\x1b[2m{problem}\x1b[0m\r\n".encode())
            self.shown = problem
        return True

    shown = ""                                  # the reason that stands in the box now

    def is_console(self):
        """Is this where the VM shows itself now? Not if it says nothing here and could be busy on its screen."""
        quiet = bootlog.silent_for(self.uuid)
        # The setup waits for a key without a word. What it wrote is still there after it started a system, so only the last thing started counts.
        return self.speaks or bool(self.tail) and quiet < (IN_SETUP if bootlog.in_setup(self.tail.rpartition(b"BdsDxe: starting")[2]) else SILENT)

    def show_more(self, data):
        """Show new text. In the list, a line that is not complete waits for its end, because half a line cannot be judged.

        In the terminal, the BIOS clears the screen just before the system starts, which would leave it empty for a while. What comes from there
        on is held back until more follows."""
        if self.as_list:
            data, mark, self.held = data.rpartition(b"\n")       # whole lines
            for x in bootlog.plain(data + mark):
                known, other = bootlog.found([x])
                self.feed((f"\x1b[1;91m{x}\x1b[0m\r\n" if known or other else f"{x}\r\n").encode())
            return
        end = None if self.speaks else CLEARED.search(data)              # what was on the screen stays until there is something new to show
        self.held = data[end.start():] if end else b""
        self.feed(data[:len(data) - len(self.held)])


class NoWay:
    """In place of a bootlog.There, when the other computer is not reached through SSH."""
    problem = "The messages are kept on the computer that runs the VM. They come here only through a connection over SSH, and this one is of another kind."

    def read(self, _start=0):
        raise OSError(0, self.problem)

    def which(self):
        return None

    def close(self):
        pass


class SerialKeys:
    """What is typed goes to the VM's serial port. The way there opens with the first key, so that it does not close a text console
    that is open elsewhere before somebody types here."""

    def __init__(self, uri, uuid):
        self.command = ["/usr/bin/virsh", "--connect", uri, "console", uuid, "--force"]
        self.todo, self.child, self.port = queue.SimpleQueue(), None, None
        threading.Thread(target=self._work, daemon=True).start()

    def send(self, data):
        self.todo.put(data)

    def close(self):
        self.todo.put(None)

    def _open(self):
        """Connect to the VM's serial port with virsh, so that what is typed gets there. It waits until virsh says that it is connected, because
        what is typed before that is lost."""
        self._shut()
        ours, its = pty.openpty()                       # virsh wants a terminal to read from
        tty.setraw(its)
        try:
            self.child = subprocess.Popen(self.command, stdin=its, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
        finally:
            os.close(its)
        self.port, ready, out = ours, threading.Event(), self.child.stdout

        def drain():                                    # the log has it already, but a port that nobody reads stops the VM
            seen = b""
            while data := os.read(out.fileno(), 65536):
                if not ready.is_set():
                    seen += data
                    if b"Escape character" in seen:
                        ready.set()
            ready.set()
            out.close()
        threading.Thread(target=drain, daemon=True).start()
        ready.wait(10)

    def _shut(self):
        """End virsh, which frees the port for other programs."""
        if self.child:
            self.child.terminate()
            self.child.wait()
            os.close(self.port)
            self.child = None

    def _work(self):
        """Send the typed keys, in a thread of its own, since connecting takes a moment. The connection is made with the first key, so that merely
        looking at the messages does not occupy the port."""
        while (data := self.todo.get()) is not None:
            try:
                if not self.child or self.child.poll() is not None:     # not yet, or the VM was off meanwhile
                    self._open()
                os.write(self.port, data)
            except OSError as e:
                debug.log.info("The VM's serial port did not take a key: %s", e)
        self._shut()


class BootScreen(Gtk.Box):
    """The VM's console: a terminal with what the BIOS and the system write to the serial port, where one can type. A system that writes
    only to its screen is shown as a picture of that, with the way to change it."""

    def __init__(self, host, uuid, as_text=None, uri=gpu.URI):
        """host, uuid: the VM. as_text: called when the person wants the system's messages as text. uri: the connection, for virsh.

        It has two faces, of which one shows: the terminal with the serial port, and a picture of the VM's virtual screen. The picture needs no
        setup in the VM, and the terminal can take text and has a history."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.host, self.uuid, self.asking, self.pixbuf, self.timer = host, uuid, False, None, 0
        self.switch_console = lambda code: self.key(code, {29, 56})     # Ctrl+Alt+F1 and the like
        self.on_picture = lambda: None
        self.set_size_request(320, 180)              # small, so that a small window can keep the area for the display as it is
        self.image = Gtk.DrawingArea(hexpand=True, vexpand=True)
        self.image.connect("draw", self._draw)
        self.note = label("")
        self.line = row(self.note, *([button("Show it as text…", as_text, tip="Lets the system write to a terminal here")] if as_text and host.local else []))
        self.line.set_halign(Gtk.Align.CENTER)
        self.line.show_all()
        self.line.set_no_show_all(True)
        self.stack = Gtk.Stack()
        self.serial = SerialKeys(uri, uuid) if host.local else None
        self.text = Messages(uuid) if host.local else Gtk.Label()
        if host.local:
            self.text.set_input_enabled(True)
            self.text.connect("key-press-event", self._console_key)
            self.text.connect("commit", self._typed)
        self.keys = queue.SimpleQueue()
        threading.Thread(target=self._send_keys, daemon=True).start()
        self.stack.add_named(self.text, "text")
        self.stack.add_named(self.image, "image")
        self.pack_start(self.stack, True, True, 0)
        self.pack_start(self.line, False, False, 4)     # below, like all information about a display
        self.show_all()
        self.line.hide()
        self.connect("destroy", self._gone)
        self.look()

    def _gone(self, *_):
        """The page closed. Without this the timer would go on with a widget that no longer exists, and virsh would keep the port."""
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        self.keys.put(None)
        if self.serial:
            self.serial.close()

    @property
    def is_text(self):
        return self.stack.get_visible_child_name() == "text"

    @property
    def speaks(self):
        """Does the VM's system use the serial port as a console?"""
        return self.host.local and self.text.speaks

    def _typed(self, _t, text, _size):
        text = ANSWERS.sub("", text)            # the terminal answers questions in the text, and for old text nobody waits for that
        if text:
            self.serial.send(text.encode())

    def _console_key(self, _t, e):
        """A key was pressed in the terminal. Ctrl+Alt+F1 and the like go to the VM and not to this computer. Everything else goes over the serial
        port when the system listens there, and else as a key of the VM's keyboard."""
        if e.state & Gdk.ModifierType.CONTROL_MASK and e.state & Gdk.ModifierType.MOD1_MASK and e.hardware_keycode - 8 in F_NAMES:
            self.switch_console(e.hardware_keycode - 8)
            return True
        if self.speaks:
            return False                        # the terminal makes text of it, for the serial port
        # The BIOS knows other codes for F10 and the like than a terminal sends, but it also listens to the VM's keyboard.
        mask = Gdk.ModifierType
        self.key(e.hardware_keycode - 8, {code for bit, code in ((mask.CONTROL_MASK, 29), (mask.SHIFT_MASK, 42), (mask.MOD1_MASK, 56)) if e.state & bit})
        return True

    def take_keys(self):
        """On a page of its own, nothing else hands the picture's keys over."""
        self.held = set()

        def pressed(_w, e):
            code, down = e.hardware_keycode - 8, e.type == Gdk.EventType.KEY_PRESS
            if e.keyval == Gdk.KEY_F11 or not 0 < code < 248:
                return False                    # full screen, handled by the window
            (self.held.add if down else self.held.discard)(code)
            if down:
                self.key(code, self.held)
            return True
        w = self.image
        w.set_can_focus(True)
        w.add_events(Gdk.EventMask.KEY_PRESS_MASK | Gdk.EventMask.KEY_RELEASE_MASK | Gdk.EventMask.BUTTON_PRESS_MASK)
        w.connect("key-press-event", pressed)
        w.connect("key-release-event", pressed)
        w.connect("focus-out-event", lambda *_: self.held.clear())
        w.connect("button-press-event", lambda w, _e: w.grab_focus())
        for w in (self.text, self.image):
            w.connect("map", lambda w: GLib.idle_add(lambda: w.get_mapped() and w.grab_focus() and False))
        return self

    def key(self, code, held):
        """A key was pressed. It goes to the keyboard that every VM has, which also works in the BIOS and on a text console."""
        if code not in MODIFIERS:
            self.keys.put([*sorted(MODIFIERS & set(held)), code])

    def _send_keys(self):
        """Press keys on the VM's own keyboard, in a thread. libvirt can take long to answer while a VM starts."""
        while codes := self.keys.get():         # one after the other, and never in the window's way
            try:
                self.host.dom(self.uuid).sendKey(core.libvirt.VIR_KEYCODE_SET_LINUX, 40, codes, len(codes), 0)
            except core.libvirt.libvirtError as e:
                debug.log.info("The VM did not take a key: %s", e)

    def look(self):
        """Find out which of the two faces has something to show, and ask for the next look.

        A text console wins, since one can type there. Otherwise a picture is taken in the background. A screen that is dark but for a cursor
        counts as empty. The next look comes soon when something shows, and late when nothing does, because every picture costs the VM some
        time."""
        self.timer = 0
        if self.asking:
            return False
        if self.host.local and self.text.is_console() or not self.get_mapped() and self.pixbuf is not None:
            self._show("text" if self.host.local and self.text.is_console() else self.stack.get_visible_child_name())
            return self._again(500)
        self.asking = True

        def work():
            try:
                data = self.host.picture(self.uuid)
            except core.libvirt.libvirtError:
                data = b""                      # no virtual screen, or the VM is off
            GLib.idle_add(got, data)

        def got(data):
            self.asking = False
            if self.in_destruction():
                return False
            self.pixbuf = None
            if data:
                try:
                    self.pixbuf = decoded(data)
                except GLib.Error as e:
                    debug.log.info("The VM's screen could not be read: %s", e)
            drawn = self.pixbuf is not None and len(self.pixbuf.get_pixels().translate(None, DARK)) > 1500       # more than a cursor
            self._show("image" if drawn else "text")
            self.image.queue_draw()
            self._again(100 if drawn else 1000)
            return False
        threading.Thread(target=work, daemon=True).start()
        return False

    def _again(self, ms):
        if not self.timer:
            self.timer = GLib.timeout_add(ms, self.look)
        return False

    def _show(self, name):
        """Bring one face to the front and say in the line below what is missing. The keyboard must go along when it was in the terminal, or the
        next keys would go nowhere."""
        if name != self.stack.get_visible_child_name():
            had = self.host.local and self.text.has_focus()
            self.stack.set_visible_child_name(name)
            if had:
                self.on_picture()
        text = self._missing(name)
        if text != self.note.get_text():
            self.note.set_text(text)
        self.line.set_visible(bool(text))

    def _missing(self, name):
        """Why this is not a terminal, or not all of the start. A black window without a word looks like a fault."""
        if name == "image":
            return "The VM's system writes only to its screen, so this is a picture of it."
        if not self.host.local:
            return "The VM has no virtual screen, and its console can be read only on the computer that runs it."
        if self.text.is_console():
            return ""
        if self.text.problem:
            return "This VM runs without its console being kept. Open Boot messages under Display, press “Keep them” and start the VM again. Then its start shows here, from the BIOS on."
        if self.text.tail:
            return "The BIOS has started the VM's system, which writes no text here. The monitor on the VM's own card may show more." if bootlog.silent_for(self.uuid) > 3 * SILENT else ""
        return "The VM has not written anything yet."

    def _draw(self, w, cr):
        """The picture as large as fits, in the middle, with its proportions kept. Around it shows the window's own colour."""
        if self.pixbuf:
            a, p = w.get_allocation(), self.pixbuf
            k = min(a.width / p.get_width(), a.height / p.get_height())
            cr.translate((a.width - p.get_width() * k) / 2, (a.height - p.get_height() * k) / 2)
            cr.scale(k, k)
            Gdk.cairo_set_source_pixbuf(cr, p, 0, 0)
            cr.paint()
        return True


def press_for_setup(host, uuid, at):
    """Press F2 until the BIOS setup is open. True or False, or None if the VM's messages are not kept and nobody can tell."""
    began, there, chosen = time.monotonic(), None, False

    def press(code):
        host.dom(uuid).sendKey(core.libvirt.VIR_KEYCODE_SET_LINUX, 40, [code], 1, 0)
        time.sleep(0.25)
    while time.monotonic() - began < (15 if there is None else 40):
        if chosen:
            time.sleep(0.25)
        else:
            press(F2)
        if host.local:
            try:
                data, end = bootlog.read(uuid, at)
            except OSError:
                continue
            there = bootlog.in_setup(data) if end > at or there is not None else None
            if there:
                break
            entry = None if chosen else bootlog.setup_in_menu(data)
            if entry is not None:
                chosen = True
                time.sleep(0.5)                 # it is still being drawn
                for code in [DOWN] * entry + [ENTER]:
                    press(code)
    return there


class BootPages:
    """The start of a VM: its page, and the red line that tells when a start goes wrong."""
    boots = None                                # {uuid: (which start, titles that were told)}

    def boot_screen(self, uri, uuid):
        return BootScreen(self.hosts[uri], uuid, lambda: self.boot_as_text(uri, uuid), uri)

    def page_bootlog(self, uri, uuid):
        """What went wrong on top, in plain words with what to do, then all messages. Known faults are explained once, also when they fill many
        lines. Other lines with the word error are folded away, because a healthy system writes many of those."""
        h, v = self.hosts[uri], self.vm(uri, uuid)
        p = Page("Boot messages", "What this VM writes from the moment it is switched on: its BIOS first, then its system. Its last start stays here, also when the VM is off.")
        state = p.add_row(label(""))
        bad = p.add_row(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6))
        told = [None]

        def judge():
            try:
                data = (far.read() if far else bootlog.read(uuid))[0]
            except OSError:
                data = b""
            lines = bootlog.plain(data)
            known, other = bootlog.found(lines)
            now = (screen.problem, bootlog.how_it_went(lines), [x["line"] for x in known], other)
            if now == told[0]:
                return
            told[0] = now
            state.set_text(NOT_KEPT if screen.problem and not self.boot_kept(uri, uuid) else screen.problem or bootlog.how_it_went(lines) or
                           ("" if known or other else "No problem so far."))
            state.set_visible(bool(state.get_text()))
            clear(bad)
            for title in dict.fromkeys(x["title"] for x in known):
                same = [x for x in known if x["title"] == title]
                bad.pack_start(label(title, "section"), False, False, 0)
                for text in (same[0]["why"], "•  " + same[0]["fix"]):
                    bad.pack_start(label(text), False, False, 0)
                line = label("\n".join(x["line"] for x in same[-6:]), "dim-label")
                line.set_selectable(True)
                bad.pack_start(line, False, False, 0)
            if other:
                more = Gtk.Expander(label=f"{len(other)} other line{'s' if len(other) > 1 else ''} with an error, often harmless")
                text = label("\n".join(other), "dim-label")
                text.set_selectable(True)
                more.add(text)
                bad.pack_start(more, False, False, 0)
            bad.show_all()
        # From another computer they come through SSH. Without a way there, such as with a connection over TLS, the box says why it stays empty
        way = None if h.local else connect.target_of(uri)
        far = None if h.local else bootlog.There(uuid, *connect.login(way.address, way.manager, None, way.port)) if way else NoWay()
        screen = Messages(uuid, lambda: GLib.idle_add(lambda: not p.in_destruction() and judge() and False), as_list=True, far=far)
        frame = Scroll(height_request=380)
        frame.add(screen)
        p.add_row(row(button("Keep them…", lambda: self.keep_boot(uri, uuid), tip="Lets libvirt keep what the VM writes to its serial port"),
                      button("Set up in the VM…", lambda: self.boot_inside(uri, uuid), tip="Lets the VM's system report errors from its first moment"),
                      button("Ask the system", lambda: self.ask_boot(uri, uuid, answer), tip="Reads what the VM's system noted about its last starts"),
                      button("Start into BIOS setup", lambda: self.start_into_bios(uri, uuid), tip="Starts the VM and opens its BIOS setup"),
                      button("Type here", lambda: self.type_at_boot(uri, uuid), tip="Opens the serial port as a text console, for the BIOS setup or an emergency prompt")))
        answer = p.add_row(label("", "monospace"))
        answer.set_selectable(True)
        answer.set_no_show_all(True)
        p.add_row(frame, True)
        p.add_row(label("If the VM has a virtual screen, SPICE and VNC show its BIOS as a picture from the first moment, too.", "dim-label"))
        p.after_show = [judge]
        if v["state"] not in ("running", "paused"):
            p.add_row(self.power_row(uri, v))
        return p

    def boot_kept(self, uri, uuid):
        try:
            return bootlog.is_kept(self.hosts[uri].xml(uuid))
        except core.libvirt.libvirtError:
            return False

    def keep_boot(self, uri, uuid):
        """Let libvirt keep the messages. It changes the VM's definition, so the person sees and approves it like every other change."""
        if not self.hosts[uri].local:
            self.message("This works for VMs on this computer.")
        elif self.boot_kept(uri, uuid):
            self.message("The messages of this VM are kept already", "They begin anew with each start of the VM.", Gtk.MessageType.INFO)
        else:
            self.approve_settings(uri, uuid, "Boot messages", bootlog.keep)

    def boot_as_text(self, uri, uuid):
        """Both halves of it: libvirt keeps what comes over the serial port, and the system writes there."""
        if not self.boot_kept(uri, uuid):
            self.keep_boot(uri, uuid)
        self.boot_inside(uri, uuid)

    def boot_inside(self, uri, uuid):
        """Let the VM's system write its start to the serial port. That changes files inside the VM, so it says first what they are and how to undo
        it."""
        name = self.vm(uri, uuid)["name"]
        if not self.ask(f"Let the system in {name} report its start?", "In a Linux VM, virtual-virtman brings its helper up to date and adds one line to the VM's GRUB settings, so that its start "
                        "and a sign-in also come as text over the serial port. The VM then shows text instead of a logo while it starts. It counts from the next start. Removing the helper undoes it.", "Set it up"):
            return
        dom = self.hosts[uri].dom(uuid)
        self.bg(lambda: bootlog.set_up_inside(guest.Agent(dom)), lambda text: self.message(name, text, Gtk.MessageType.INFO), f"Setting up {name}")

    def ask_boot(self, uri, uuid, answer):
        """Ask the system itself what it noted about its last starts. It knows more than it writes to the screen, but it must run and have the
        guest agent. answer: the label for the result."""
        if self.vm(uri, uuid)["state"] != "running":
            self.message("Start the VM first.", "Only a system that runs can tell what it noted.")
            return
        answer.set_text("Asking…")
        answer.show()
        dom = self.hosts[uri].dom(uuid)

        def failed(e):
            if not answer.in_destruction():
                answer.set_text(f"It did not answer: {e}")
        self.bg(lambda: bootlog.ask_system(guest.Agent(dom)), lambda text: answer.in_destruction() or answer.set_text(text), "Asking the VM's system", failed)

    def type_at_boot(self, uri, uuid):
        """Open the serial port as a text console. The terminal page would choose the best kind of terminal by itself, so it is told to leave that
        alone this time."""
        v = self.vm(uri, uuid)
        if v["state"] not in ("running", "paused"):
            self.message("Start the VM first.")
            return
        desk, node = self.desk_of(uri, uuid), f"terminalview|{uri}|{uuid}"
        if node in self.panes:
            self.panes[node].shut()
        desk.asking = True                      # the page would look for the best terminal by itself
        self.go(f"terminal|{uri}|{uuid}")
        desk.asking = False
        self.open_terminal(uri, uuid, desk, v["name"], "serial")

    def start_into_bios(self, uri, uuid):
        """Start the VM, or start it again, and press the key for its BIOS setup until that is open."""
        h, v = self.hosts[uri], self.vm(uri, uuid)
        name, on = v["name"], v["state"] == "running"
        if not on and v["state"] not in ("shut off", "crashed", "no state"):
            self.message(f"{name} is {core.shown(v['state'])}.", "Resume it or turn it off first.")
            return
        if not bootlog.has_setup(h.xml(uuid)):
            self.message(f"{name} has the old BIOS, which has no setup.", "Its order of starting is on its page Hardware, Boot Options. Only VMs with UEFI have a setup of their own.", Gtk.MessageType.INFO)
            return
        if not on and h.dom(uuid).hasManagedSaveImage(0):
            self.message(f"{name} has a saved state.", "It would go on from there and not pass its BIOS. Run it and shut it down, or discard the saved state, then try again.")
            return
        if on and self.cfg["confirm"] and not self.ask(f"Reset {name} and open its BIOS setup?", "The VM restarts at once, as if you pressed the reset button. Unsaved work in it is lost.",
                                                       "Reset", danger=True):
            return
        if not on and not self.confirm_hand_over(uri, v, lambda: self.start_into_bios(uri, uuid)):
            return
        at = bootlog.end(uuid) if on and h.local else 0         # what it wrote before does not count

        def started(_result=None):
            if self.desk_of(uri, uuid).picked in ("rdp", "terminal"):       # these show nothing before the system is up
                self.type_at_boot(uri, uuid)
            else:
                self.go(f"screen|{uri}|{uuid}")
            self.bg(lambda: press_for_setup(h, uuid, at), told, f"Opening the BIOS setup of {name}")

        def told(there):
            self.say({True: f"{name} is in its BIOS setup.", False: f"The BIOS setup of {name} did not open. “Boot messages” shows how far it came.",
                      None: f"The key for the BIOS setup was pressed while {name} started."}[there])
        if on:
            self.bg(lambda: h.power(uuid, "reset"), started, f"Resetting {name}")
        else:
            self.launch(uri, uuid, started)

    def watch_boots(self):
        """Say it when a VM meets a known problem while it starts, on whichever page the person is."""
        self.boots = {}

        def look():
            d = self.data.get(gpu.URI)
            for v in d["vms"] if isinstance(d, dict) else ():
                if v["state"] != "running":
                    continue
                try:
                    start = (bootlog.which(v["uuid"]) or (0,))[0]
                    before, at, said = self.boots.get(v["uuid"], (start, 0, ()))
                    if before != start:
                        at, said = 0, ()
                    data, end = bootlog.read(v["uuid"], at)
                except OSError:
                    continue
                if end == at:
                    continue
                new = [x for x in bootlog.found(bootlog.plain(bootlog.read(v["uuid"])[0]))[0] if x["title"] not in said]
                self.boots[v["uuid"]] = start, end, (*said, *(x["title"] for x in new))
                if new:
                    self.say(f"{v['name']}: {new[0]['title']}. See “Boot messages” under its Display.")
            return True
        GLib.timeout_add_seconds(3, look)
