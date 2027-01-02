"""A command line inside a VM, which needs no screen, no network and no password.

Linux gets a real terminal: the guest agent starts a shell on the VM's serial port, and virsh connects this window to it.
Windows gets a command prompt: every line is run by the guest agent, and what it prints comes back. The same is used for a
Linux VM without a serial port. Windows' own SSH server, which can be set up from here, gives it a full one. DOS can move its own prompt to the serial port with CTTY.
"""
import base64
import os
import re
import threading
import time
import xml.etree.ElementTree as ET

from gi.repository import GLib, Gtk, Vte

from . import bootlog, core, debug, drivers, guest, winssh
from .displays import FIT, Pane, SerialPane, terminal_keys
from .distro import HOST
from .gpu import GpuError
from .names import HELPER_DISC
from .ui import Form, Page, button, label, row
from .virtual_screen import dotted

CHANNEL = "org.qemu.guest_agent.0"
MARK = "@@virtmenu@@"
YOUNG = 90                                      # seconds after a start in which the VM's guest agent may still be on its way
LONG = 30                                       # seconds without an answer, after which the waiting page says what can be done
WIN = r"C:\Windows\System32\cmd.exe"
WIN_FOLDER = f"C:\\Program Files\\{guest.WIN_DIR}\\terminal"    # only administrators may write there

# $1 the port, $2 rows, $3 columns. A sign-in prompt that is on the port already waits meanwhile.
LINUX = r"""
[ -c "$1" ] || exit 40
unit=serial-getty@${1#/dev/}.service
case $(systemctl show -p ActiveState -p Job "$unit" 2>/dev/null | tr '\n' ' ') in
    *ActiveState=active*|*Job=[1-9]*) was=active; systemctl stop "$unit";;     # it runs, or is about to while Linux starts
esac
exec 3<>"$1"
stty sane rows "$2" cols "$3" <&3 2>/dev/null
cd /root 2>/dev/null || cd /
shell=$(command -v bash || echo /bin/sh)
export TERM=xterm-256color HOME=/root USER=root LOGNAME=root SHELL="$shell" LANG="${LANG:-C.UTF-8}"
unset INVOCATION_ID JOURNAL_STREAM
printf '\033c' >&3                              # a clean page
setsid -c "$shell" -l <&3 >&3 2>&3 3>&-          # not in the background, where Ctrl+C would be switched off
[ "$was" = active ] && systemctl start "$unit"
exit 0
"""
LINE = 'exec 2>&1; cd "$1" 2>/dev/null; eval "$2"; echo; echo "' + MARK + '$PWD"'


def port_of(root):
    """The name that the VM's first text console has in Linux, or '' without one."""
    c = root.find("devices/console")
    if c is None:
        return ""
    t = c.find("target")
    kind, n = (t.get("type", "serial"), t.get("port", "0")) if t is not None else ("serial", "0")
    return {"serial": f"/dev/ttyS{n}", "virtio": "/dev/hvc0"}.get(kind, "")


def old_machine(root):
    return "q35" not in root.find("os/type").get("machine", "")


def has_channel(root):
    return any(t.get("name") == CHANNEL for t in root.findall("devices/channel/target"))


def age(name):
    """Seconds since this VM of this computer was started. Unknown counts as long ago."""
    try:
        return time.time() - os.stat(f"/run/libvirt/qemu/{name}.pid").st_mtime
    except OSError:
        return float("inf")


def signs_in(uuid):
    """Whether the VM's system has a console on its serial port, where one can sign in without the guest agent."""
    try:
        return bootlog.speaks(bootlog.read(uuid)[0])
    except OSError:
        return False


def without_agent(line, seen, young, console):
    """What Terminal shows when no guest agent answers: "wait", "console" or "help". The help is a warning, and it is only right when something is
    missing in the VM, not when it is just not awake yet. line: guest.agent_line(). seen: it answered before. young: the VM was started just now.
    console: signs_in()."""
    if line == "connected" or line and (seen or young):
        return "wait"
    return "console" if console else "help"


class LinuxPane(SerialPane):
    """A root shell on the VM's serial port."""

    def __init__(self, on_end, uri, uuid, dom, port):
        super().__init__(on_end, uri, uuid)
        self.agent, self.port, self.pid, self.size, self.timer = guest.Agent(dom), port, None, None, 0
        GLib.timeout_add(700, self._begin)      # virsh is connected by then
        self.term.connect("size-allocate", lambda *_: self._later())

    def _run(self, *args):
        return self.agent.call("guest-exec", path=args[0], arg=list(args[1:]))["pid"]

    def _begin(self):
        """Start the shell, once the terminal has its real size, and then ask every second whether it still runs. The shell belongs to the guest
        agent, so nothing else would tell us that it ended."""
        if self.ended:
            return False
        self.size = (self.term.get_row_count(), self.term.get_column_count())

        def work():
            try:
                self.pid = self._run("/bin/sh", "-c", LINUX, "sh", self.port, *map(str, self.size))
                while not self.ended:
                    time.sleep(1)
                    s = self.agent.call("guest-exec-status", pid=self.pid)
                    if s["exited"]:
                        code, self.pid = s.get("exitcode"), None
                        self.end("The VM's Linux has no serial port for it." if code == 40 else "The terminal was closed. Reconnect opens a new one.")
            except (core.libvirt.libvirtError, KeyError) as e:
                debug.log.info("Terminal: %s", e)
                self.end("The VM or its guest agent stopped answering.")
        threading.Thread(target=work, daemon=True).start()
        return False

    def _later(self):
        if self.timer:
            GLib.source_remove(self.timer)
        self.timer = GLib.timeout_add(400, self._resized)

    def _resized(self):
        """Tell the VM's serial port the new size. A serial port cannot carry that by itself, and without it long lines and editors would be drawn
        for the old width."""
        self.timer = 0
        size = (self.term.get_row_count(), self.term.get_column_count())
        if self.pid and size != self.size:
            self.size = size

            def work():
                try:
                    self._run("/bin/stty", "-F", self.port, "rows", str(size[0]), "cols", str(size[1]))
                except (core.libvirt.libvirtError, KeyError) as e:
                    debug.log.info("Terminal size: %s", e)
            threading.Thread(target=work, daemon=True).start()
        return False

    def close(self):
        pid, self.pid = self.pid, None
        super().close()
        if pid:                                 # do not leave a root shell behind on the port
            try:
                self._run("/bin/sh", "-c", 'kill -HUP $(cat "/proc/$1/task/$1/children")', "sh", str(pid))
            except core.libvirt.libvirtError as e:
                debug.log.info("Terminal: %s", e)


def split(out, cwd):
    """(what a command printed, the folder it ended in)"""
    text, mark, where = out.rpartition(MARK)
    if not mark:
        return out, cwd
    return re.sub(r"\r?\n\Z", "", text), where.strip() or cwd


class Lines:
    """What is typed at a prompt: one line with a history. Knows nothing of the terminal but the text to print."""

    def __init__(self, show):
        self.show, self.text, self.at, self.past, self.n, self.rest = show, "", 0, [], 0, ""

    def _put(self, text, at=None):
        """Replace the line that is on the screen."""
        back = f"\x1b[{self.at}D" if self.at else ""
        self.text, self.at = text, len(text) if at is None else at
        self.show(back + "\x1b[K" + text + (f"\x1b[{len(text) - self.at}D" if len(text) > self.at else ""))

    def type(self, keys):
        """Take what was typed or pasted. Yields each finished line. "\\x03" stands for Ctrl+C."""
        keys = self.rest + keys
        self.rest = ""
        while keys:
            m = re.match(r"\x1b(\[|O)([0-9;]*)([A-Za-z~])", keys)
            c, keys = (m[0], keys[m.end():]) if m else (keys[0], keys[1:])
            if m:
                move = m[3] if m[3] != "~" else {"1": "H", "7": "H", "4": "F", "8": "F", "3": "del"}.get(m[2], "")
                if move in ("A", "B") and self.past:
                    self.n = max(0, min(len(self.past), self.n + (-1 if move == "A" else 1)))
                    self._put(self.past[self.n] if self.n < len(self.past) else "")
                elif move == "C" and self.at < len(self.text):
                    self._put(self.text, self.at + 1)
                elif move == "D" and self.at:
                    self._put(self.text, self.at - 1)
                elif move in ("H", "F"):
                    self._put(self.text, 0 if move == "H" else None)
                elif move == "del":
                    self._put(self.text[:self.at] + self.text[self.at + 1:], self.at)
            elif c in "\r\n":
                line, self.text, self.at = self.text, "", 0
                if line.strip() and self.past[-1:] != [line]:
                    self.past.append(line)
                self.n = len(self.past)
                self.show("\r\n")
                self.rest, keys = keys, ""      # what is left waits until the command is done
                yield line
            elif c in "\x7f\x08":
                if self.at:
                    self._put(self.text[:self.at - 1] + self.text[self.at:], self.at - 1)
            elif c == "\x03":
                self.text, self.at, self.rest, self.n = "", 0, "", len(self.past)
                yield "\x03"
            elif c >= " ":
                self._put(self.text[:self.at] + c + self.text[self.at:], self.at + 1)


class LinePane(Pane):
    """A prompt whose lines the guest agent runs one at a time."""
    can_send_keys = can_screenshot = False
    modes = (FIT,)

    def __init__(self, on_end, dom, system, name):
        """on_end: called when it is over. dom: the VM. system: "windows" or something else. name: shown on the first line.

        The guest agent starts a new process for each line, so the folder that the person is in is remembered here."""
        super().__init__(on_end)
        self.agent, self.win, self.pid, self.busy = guest.Agent(dom), system == "windows", None, False
        self.cwd = "C:\\" if self.win else "/root"
        self.file = f"{WIN_FOLDER}\\{time.monotonic_ns():x}.cmd"
        t = self.term = Vte.Terminal(hexpand=True, vexpand=True)
        t.set_scrollback_lines(10000)
        self.hide_note()
        self.pack_start(t, True, True, 0)
        terminal_keys(t)
        self.lines = Lines(self.show_text)
        t.connect("commit", lambda _t, text, _n: self.typed(text))
        self.show_text(f"{name}\r\n\r\n")
        self.prompt()

    def show_text(self, text):
        self.term.feed(text.encode())

    def prompt(self):
        self.show_text(f"{self.cwd}{'>' if self.win else '# '}")

    def grab(self):
        self.term.grab_focus()

    def typed(self, keys):
        """Take what the person typed or pasted. While a command runs, keys are kept for afterwards, except Ctrl+C, which stops it. A few commands
        are done here, because they are about the window and not about the VM. Only one line is started at a time, and the rest follows when it
        is done."""
        if self.ended:
            return
        if self.busy:
            if "\x03" in keys:
                self.lines.rest = ""
                self.stop()
            else:
                self.lines.rest += keys
            return
        for line in self.lines.type(keys):
            if line == "\x03":
                self.show_text("^C\r\n")
                self.prompt()
            elif line.strip().lower() in ("clear", "cls"):
                self.term.reset(True, True)
                self.prompt()
            elif line.strip().lower() == "exit":
                self.end("The command prompt was closed. Reconnect opens a new one.")
            elif line.strip():
                self.start(line)
                return
            else:
                self.prompt()
            rest, self.lines.rest = self.lines.rest, ""
            if rest:
                self.typed(rest)
            return

    def start(self, line):
        """Run one line in the VM, in a thread, since it can take any time. Then show what it printed and go on with what was typed meanwhile."""
        self.busy = True

        def work():
            try:
                out, self.cwd = split(self.run(line), self.cwd)
            except (core.libvirt.libvirtError, KeyError, GpuError) as e:
                out = f"The VM's guest agent did not run this: {e}"
            GLib.idle_add(done, out)

        def done(out):
            self.busy = False
            if not self.ended:
                out = re.sub(r"\r?\n", "\r\n", out)
                self.show_text(out + ("\r\n" if out and not out.endswith("\n") else ""))
                self.prompt()
                rest, self.lines.rest = self.lines.rest, ""
                if rest:
                    self.typed(rest)
            return False
        threading.Thread(target=work, daemon=True).start()

    def run(self, line):
        """Run one line and return what it printed. Quotes stay as they were typed."""
        if self.win:
            self.agent.run(WIN, "/c", "mkdir", WIN_FOLDER, wait=20)
            text = f'@echo off\r\nchcp 65001 >nul\r\ncd /d "{self.cwd}"\r\n{line}\r\necho.\r\necho {MARK}%cd%\r\n'
            self.agent.write(text.encode(), self.file)
            args = (WIN, "/d", "/c", self.file)
        else:
            args = ("/bin/sh", "-c", LINE, "sh", self.cwd, line)
        self.pid = self.agent.call("guest-exec", path=args[0], arg=list(args[1:]), **{"capture-output": True})["pid"]
        pause = 0.1
        while not self.ended:
            s = self.agent.call("guest-exec-status", pid=self.pid)
            if s["exited"]:
                self.pid = None
                err, out = (base64.b64decode(s.get(k, "")).decode("utf-8", "replace") for k in ("err-data", "out-data"))
                if s.get("out-truncated") or s.get("err-truncated"):
                    err += "\nThe rest was too long to show.\n"
                text, mark, where = out.rpartition(MARK)
                if not mark:                    # it ended the shell itself, or was stopped
                    text = where
                return "\n".join(x.rstrip("\r\n") for x in (text, err) if x.strip()) + ("\n" + mark + where if mark else "")
            time.sleep(pause)
            pause = min(1, pause * 1.5)
        return ""

    def stop(self):
        """Stop the running command together with everything that it started, or those would go on in the VM without anyone seeing them."""
        pid = self.pid
        if pid:
            def work():
                try:
                    if self.win:
                        self.agent.run(r"C:\Windows\System32\taskkill.exe", "/t", "/f", "/pid", str(pid), wait=20)
                    else:
                        self.agent.run("/bin/sh", "-c", 'for p in $(ps -o pid= --ppid "$1"); do kill $p; done; kill "$1"', "sh", str(pid), wait=20)
                except (core.libvirt.libvirtError, GpuError) as e:
                    debug.log.info("Terminal: %s", e)
            threading.Thread(target=work, daemon=True).start()

    def close(self):
        """Stop what runs, and delete the small file on Windows that the lines were run with."""
        super().close()
        self.stop()
        if self.win:
            try:
                self.agent.call("guest-exec", path=WIN, arg=["/c", "del", self.file])
            except core.libvirt.libvirtError:
                pass


class SshPane(SerialPane):
    """ssh to the VM, over the network."""

    def __init__(self, on_end, user, host, options=()):
        self.command = ["/usr/bin/ssh", "-o", "ConnectTimeout=15", *options, "-l", user, "--", host]
        super().__init__(on_end, "", "")


# letters, digits and what else a DOS command needs, as (Linux key number, with Shift)
KEYS = {**{c: (n, False) for row_, first in (("qwertyuiop", 16), ("asdfghjkl", 30), ("zxcvbnm", 44), ("1234567890", 2)) for n, c in enumerate(row_, first)},
        " ": (57, False), "\n": (28, False), ":": (39, True), "\\": (43, False), ".": (52, False), "-": (12, False)}


def type_into(dom, text):
    """Press the keys of an American keyboard in the VM."""
    for c in text.lower():
        code, shift = KEYS[c]
        keys = [42, code] if shift else [code]
        dom.sendKey(0, 60, keys, len(keys), 0)
        time.sleep(0.12)


class TerminalPages:
    """The terminal as a page. It is one of the displays, so it has the same place and the same buttons."""
    def page_terminal(self, uri, uuid):
        """Opens the screen area with the terminal in it."""
        self.page_screen(uri, uuid, "terminal")

    def show_terminal(self, uri, uuid, desk, name):
        """Find out which kind of command line this VM can have, and open the best one."""
        node = f"terminalview|{uri}|{uuid}"
        if node in self.panes:
            self.show_view(node, name, None, desk=desk)
            return
        if desk.asking:
            return
        desk.asking = True
        self.terminal_head(uri, uuid, desk, name)
        p = Page("Terminal", "Opening it…")
        desk.put_page("terminal", p)
        h = self.hosts[uri]

        full = self.cfg.get("winssh", {}).get(uuid)
        seen, helper = uuid in self.cfg.get("agents", ()), self.helper_in(uuid)[0]       # None: none as far as we know

        def look():
            dom = h.dom(uuid)
            system = guest.patient_system(dom)
            way = "" if system else without_agent(guest.agent_line(dom), seen, h.local and age(name) < YOUNG, h.local and signs_in(uuid))
            there = guest.answers(dom) if way == "help" and h.local and helper is None else helper
            return system, ET.fromstring(dom.XMLDesc(0)), next(iter(h.addresses(uuid)), "") if system and system[0] == "windows" and full else "", way, there

        def got(result):
            desk.asking = False
            (system, root, address, way, there) = result
            if system and not seen:             # from now on, silence means that it is not awake yet
                self.cfg["agents"] = sorted({*self.cfg.get("agents", ()), uuid})
                self.save()
            if desk.kind != "terminal":
                return                          # the person went on to another page
            if address:
                self.open_terminal(uri, uuid, desk, name, "ssh", (full, address, winssh.options(uuid)), windows=True)
            elif system:
                port = port_of(root) if system[0] == "linux" else ""
                self.open_terminal(uri, uuid, desk, name, "linux" if port else "lines", (system, port), windows=system[0] == "windows")
            elif old_machine(root) and port_of(root):
                self.open_terminal(uri, uuid, desk, name, "serial", dos=True)
            elif way == "console" and port_of(root) == "/dev/ttyS0":
                self.open_terminal(uri, uuid, desk, name, "serial")
                view = self.panes.get(f"terminalview|{uri}|{uuid}")

                def enter():
                    """The sign-in was written before this window was connected. Enter brings it again."""
                    if view and view.pane and not view.pane.ended:
                        view.pane.term.feed_child(b"\r")
                    return False
                GLib.timeout_add(1000, enter)
            elif way == "wait":
                self.terminal_wait(uri, uuid, desk, name, seen)
            else:
                p = self.terminal_help(uri, uuid, desk, name, root, helper=there)
                desk.put_page("terminal", p)
                self.await_agent(uri, uuid, desk, name, p)

        def failed(e):
            desk.asking = False
            if desk.kind == "terminal":
                desk.put_page("terminal", Page("Terminal", str(e)))
        self.bg(look, got, failed=failed)

    def terminal_wait(self, uri, uuid, desk, name, seen):
        """The guest agent is in the VM, or may be, and is not awake yet. No warning, the terminal opens by itself."""
        p = Page("Terminal", "Waiting for the VM's system. The terminal opens here by itself.")
        more = p.add_row(label(""))
        more.set_no_show_all(True)
        desk.put_page("terminal", p)
        began = time.monotonic()

        def silent():
            """Nothing yet. Returns whether to go on waiting."""
            if time.monotonic() - began < LONG or age(name) < YOUNG:
                return True
            if not seen and guest.agent_line(self.hosts[uri].dom(uuid)) != "connected":
                self.show_terminal(uri, uuid, desk, name)       # so it was never there, and now the page says what to do
                return False
            more.set_text("The guest agent is in this VM, but it has not answered for a while. The VM may be busy. If it stays like this, restart the agent in the VM. "
                          "Linux: sudo systemctl restart qemu-guest-agent. Windows: restart the service QEMU Guest Agent. “Other ways…” has a terminal without it.")
            more.show()
            return True
        self.await_agent(uri, uuid, desk, name, p, silent)

    def await_agent(self, uri, uuid, desk, name, page, silent=lambda: True):
        """Open the terminal as soon as the guest agent answers, as long as this page shows. silent: called after each look without an answer. It
        returns whether to go on."""
        shows = lambda: desk.pages.get("terminal") is page and desk.kind == "terminal" and not page.in_destruction()

        def got(system):
            if not shows():
                return
            if system:
                self.show_terminal(uri, uuid, desk, name)
            elif silent():
                again()

        def look():
            if shows():
                dom = self.hosts[uri].dom(uuid)
                self.bg(lambda: guest.agent_line(dom) == "connected" and guest.Agent(dom).system(), got, failed=lambda e: debug.log.info("Terminal: %s", e))
            return False

        def again():
            GLib.timeout_add_seconds(2, look)
        again()

    def terminal_head(self, uri, uuid, desk, name, windows=False, full=False, dos=False):
        """The one line above the terminal."""
        for c in desk.head.get_children():
            c.destroy()
        dom = self.hosts[uri].dom(uuid)
        left = [button("Back to the screen", lambda: self.go(f"screen|{uri}|{uuid}"))]
        if windows and not full:
            left.append(button("Get a full prompt…", lambda: self.full_prompt(uri, uuid, desk, name),
                               tip="This prompt runs one line at a time. A full one also runs programs that ask questions or fill the window."))
        if dos:
            left.append(button("Bring the DOS prompt here", lambda: self.bg(lambda: type_into(dom, "\nctty com1\n"), lambda _r: None, "Moving the DOS prompt here"),
                               "suggested-action", tip="Types ctty com1 in the VM. It has to stand at its prompt. ctty con moves it back to its screen."))
        for w in left:
            desk.head.pack_start(w, False, False, 0)
        for w in (button("Full screen", self.toggle_fullscreen, tip="F11"),
                  button("Other ways…", lambda: self.other_terminals(uri, uuid, desk, name), tip="The text console, SSH, and what to do without the guest agent")):
            desk.head.pack_end(w, False, False, 0)
        for w in desk.head.get_children():
            w.show_all()
        desk.dress()

    def full_prompt(self, uri, uuid, desk, name):
        """Set up Windows' own SSH server, after asking."""
        h = self.hosts[uri]
        if not h.local:
            self.message("This works for VMs on this computer.")
            return

        def users(found):
            if not found:
                self.message("Windows did not name an account that can sign in.")
                return
            who = found[0]
            if not self.ask(f"Turn on the SSH server in {name}?",
                            "It is a part of Windows, made by Microsoft, and it gives you a full command prompt here. virtual-virtman does this in the VM:\n\n"
                            "1. Installs OpenSSH Server if it is not there. Windows downloads it from Microsoft, which can take some minutes.\n"
                            "2. Starts it now and with Windows.\n"
                            "3. Lets only this computer reach it through the VM's firewall.\n"
                            f"4. Lets this account of {HOST} sign in as {who} without a password, with a key that stays on this computer.", "Set it up"):
                return

            def ready(_r):
                self.cfg.setdefault("winssh", {})[uuid] = who
                self.save()
                view = self.panes.get(f"terminalview|{uri}|{uuid}")
                if view:
                    view.shut()
                if self.current == f"terminal|{uri}|{uuid}":
                    self.go(self.current)
            self.bg(lambda: winssh.set_up(h.dom(uuid), uuid, who, h.addresses(uuid)), ready, f"Setting up the full prompt in {name}")
        self.bg(lambda: winssh.accounts(h.dom(uuid)), users)

    def open_terminal(self, uri, uuid, desk, name, how, what=None, windows=False, dos=False):
        """how: "linux", "lines", "serial" or "ssh"."""
        dom, node = self.hosts[uri].dom(uuid), f"terminalview|{uri}|{uuid}"
        self.terminal_head(uri, uuid, desk, name, windows, how == "ssh", dos)

        def make(on_end, _mode):
            if how == "linux":
                return LinuxPane(on_end, uri, uuid, dom, what[1])
            if how == "lines":
                return LinePane(on_end, dom, *what[0])
            if how == "ssh":
                return SshPane(on_end, *what)
            return SerialPane(on_end, uri, uuid)
        self.show_view(node, name, make, desk=desk)

    def other_terminals(self, uri, uuid, desk, name):
        """Close this one and offer all the ways."""
        node = f"terminalview|{uri}|{uuid}"
        view = self.panes.get(node)
        if view:
            view.shut()
        root = ET.fromstring(self.hosts[uri].dom(uuid).XMLDesc(0))
        desk.put_page("terminal", self.terminal_help(uri, uuid, desk, name, root, chosen=True))

    def terminal_help(self, uri, uuid, desk, name, root, chosen=False, helper=None):
        """The ways to a command line in a VM that has no guest agent running. helper: the version of virtual-virtman's helper in it, None without one."""
        h, old = self.hosts[uri], old_machine(root)
        again = lambda *_: self.show_terminal(uri, uuid, desk, name)
        what = "It is the small program that opens a terminal without a screen, a network or a password."
        # A new helper's disc brings the guest agent, too, so for a VM with an old helper this is one and the same step
        outdated = helper is not None and helper < guest.our_version(guest.likely_system(h.dom(uuid)))
        p = Page("Terminal", "" if chosen else f"The helper in this VM is an older one{f' ({dotted(helper)})' if helper else ''}. Update it, and the terminal works: the update also "
                 "brings the QEMU guest agent, which opens it." if outdated else "The QEMU guest agent is missing in this VM. " + what)
        if not has_channel(root) and has_channel(h.xml(uuid)):
            p.heading("Connect the guest agent")
            p.add_row(label("The connection for the guest agent is added. The VM has it from its next start."))
            p.add_row(row(button("Shut down and start again", lambda: self.start_afresh(uri, uuid), "suggested-action")))
        elif not has_channel(root):
            p.heading("Connect the guest agent")
            p.add_row(label("The VM has no connection for the guest agent yet."))
            p.add_row(row(button("Add it…", lambda: self.approve_settings(uri, uuid, "Guest agent", add_channel), "suggested-action")))
        p.heading("With the guest agent" if chosen else "Update the helper" if outdated else "Install the guest agent")
        if not chosen and h.local and not old:
            p.add_row(label("virtual-virtman puts its CD into the VM and shows you what to press there. It installs the guest agent" + (" and the new helper." if outdated else " and virtual-virtman's helper.")))
            p.add_row(row(button(HELPER_DISC, lambda: self.helper_disc(uri, uuid), "suggested-action")))
        if not chosen:
            p.add_row(label("Or only the guest agent, in Ubuntu and Debian:"))
            p.add_row(Gtk.Label(label="sudo apt install qemu-guest-agent", xalign=0, selectable=True)).get_style_context().add_class("monospace")
            p.add_row(label("The terminal then opens here by itself."))
        acts = [button("Open the terminal" if chosen else "Try again", again, *(["suggested-action"] if chosen else []))]
        if h.local and drivers.disc() and not old:
            acts.append(button("Put in the driver disc", lambda: self.do("Putting in the driver disc", lambda: h.insert_disc(uuid, drivers.disc()))))
        p.add_row(row(*acts))
        if port_of(root):
            p.heading("Text console")
            p.add_row(label("The VM's serial port. Linux shows a sign-in there if it was set up for that. Otherwise it stays empty."))
            bar = [button("Open the text console", lambda: self.open_terminal(uri, uuid, desk, name, "serial"))]

            def dos():
                self.open_terminal(uri, uuid, desk, name, "serial", dos=True)
                dom = h.dom(uuid)
                GLib.timeout_add(1500, lambda: self.bg(lambda: type_into(dom, "\nctty com1\n"), lambda _r: None, "Moving the DOS prompt here") and False)
            if old:
                bar.append(button("Bring the DOS prompt here", dos))
            p.add_row(row(*bar))
            if old:
                p.add_row(label("DOS: virtual-virtman types ctty com1 into the VM, which moves the prompt from its screen to this window. It has to stand at the prompt. "
                                "ctty con moves it back.", "dim-label"))
        p.heading("Over the network, with SSH")
        f = p.add_row(Form())
        saved = self.cfg.get("ssh", {}).get(uuid, {})
        box = f.combo("host", "Address", [saved["host"]] if saved.get("host") else [], saved.get("host", ""), free=True, hint="Needs an SSH server in the VM.")
        f.entry("user", "User name", saved.get("user", ""))

        def found(ips):
            if not p.get_parent():              # the person left while the VM was being asked, and the fields went with the page
                return
            for ip in ips:
                box.append(ip, ip)
            if ips and not f["host"]:
                box.get_child().set_text(ips[0])
            if not ips:                         # the VM may still be starting
                GLib.timeout_add_seconds(4, lambda: ask() and False)

        known = [x for x in [self.cfg.get("rdp", {}).get(uuid, {}).get("host")] if x]

        def ask():
            self.bg(lambda: h.addresses(uuid) or known, found, failed=lambda e: None)
        ask()

        def ssh():
            a = f.answers()
            if not a["host"] or not a["user"]:
                missing = " and ".join(w for k, w in (("host", "the VM's address"), ("user", "your user name in the VM")) if not a[k])
                self.message(f"Type {missing} first.", "" if a["host"] else "virtual-virtman fills the address in by itself when it finds it. Windows shows it under Settings, Network and internet.",
                             Gtk.MessageType.INFO)
                return
            self.cfg.setdefault("ssh", {})[uuid] = a
            self.save()
            self.open_terminal(uri, uuid, desk, name, "ssh", (a["user"], a["host"]))
        p.add_row(row(button("Connect", ssh)))
        return p


def add_channel(root):
    ch = ET.SubElement(root.find("devices"), "channel", type="unix")
    ET.SubElement(ch, "target", type="virtio", name=CHANNEL)
