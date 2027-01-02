"""The terminal of one computer that is being connected. First it shows each step of the setup while it happens. When a step fails, it becomes a real terminal that is
logged in on that computer, so that the person can put things right there. The command exit closes it."""
import getpass
import os
import pwd
import re
import signal
import time

from gi.repository import Gdk, GLib, Vte

from . import connect
from .displays import terminal_keys

# How each kind of step looks, see ssh_there.step(): (what stands in front, the colour as a terminal's number)
LOOKS = {"head": ("\r\n", "1;36"), "out": ("  ", "0"), "ok": ("✓ ", "32"), "note": ("", "33"), "bad": ("✗ ", "1;31")}
NO_LOGIN = ("name", "off", "refused", "changed", "login", "code", "nocode", "nopassword", "closed", "slow")        # with these failures nobody gets in there, so the prompt is one on this computer
QUICK = 15                                      # seconds. When ssh ends with an error before that, it never got in


def colour(text):
    c = Gdk.RGBA()
    c.parse(text)
    return c


class StepsTerminal(Vte.Terminal):
    """It stays while the person looks at other pages, see ConnectPages.page_connsteps()."""

    def __init__(self, on_exit):
        """on_exit: called when the person has left the prompt."""
        super().__init__(hexpand=True, vexpand=True, input_enabled=False)
        self.on_exit, self.pid, self.at_prompt, self.other = on_exit, 0, False, None
        self.last = ""
        self.who = ""                           # the prompt in front of the commands, made of what the other computer said last
        self.set_scrollback_lines(20000)
        self.set_colors(colour("#e6e6e6"), colour("#101010"), None)
        self.set_size_request(-1, 300)
        terminal_keys(self)
        self.connect("child-exited", self.ended)
        self.connect("destroy", lambda *_: self.stop())
        self.show()

    def step(self, kind, text):
        """Show one step. The text can come from another computer, so whatever could steer the terminal is taken out."""
        text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", "", text.replace("\t", "    ")).strip("\n").replace("\n", "\r\n  ")       # a terminal needs both to begin a new line
        if kind == "bad" and text == self.last:     # the reason stands there already
            return
        self.last = text
        if kind == "note" and (m := re.match(r"(?:Logged in|Going on) as (\S+) on (\S+)$", text)):
            self.who = f"{m[1]}@{m[2]}"
        if kind in ("cmd", "here"):             # here: a command on this computer
            who = f"{getpass.getuser()}@{os.uname().nodename.split('.')[0]}" if kind == "here" else self.who
            line = f"\x1b[1;32m{who}\x1b[0m{'#' if who.startswith('root@') else '$'} {text}"
        else:
            front, look = LOOKS.get(kind, LOOKS["out"])
            line = f"{front}\x1b[{look}m{text}\x1b[0m"
        self.feed((line + "\r\n").encode())

    def prompt(self, target, password, trouble, command=""):
        """After a failure: log in there and leave the person at the prompt. password: goes to ssh as in connect.ssh_run(), so nobody types it again. Without one, ssh asks here.
        command: what the person can run on that computer when only that helps, see connect.by_hand()."""
        there = trouble.kind not in NO_LOGIN
        name = target.name or target.address
        self.step("head", f"You are on {name} now, as {target.account}." if there else f"There is no way into {name} yet, so this is a prompt on this computer.")
        if command:
            self.step("head", f"Run this once on {name}. It installs libvirt if that is missing, creates the account {target.manager} if there is none, and lets this computer's key in. "
                              "There is no secret in it. The buttons below copy it or save it as a file.")
            self.step("cmd", command)
            self.step("note", "Then press Connect, below the list of VMs, or type exit here. virtual-virtman gets in with its key from then on.")
        else:
            self.step("note", "Put it right here. Then press Connect, below the list of VMs, and virtual-virtman goes on with the setup. If you have done everything yourself, type exit: virtual-virtman then only checks it.")
        if there:
            cmd, more = connect.login(target.address, target.account, password or None, target.port, by_hand=True)
            # Without a password in hand, the same login as by hand: ssh tries the keys and then asks here
            self.spawn(cmd, more, lambda: self.prompt(target, password, connect.Trouble("off", "")))
        else:
            self.spawn([pwd.getpwuid(os.getuid()).pw_shell or "/bin/bash"], {}, None)

    def spawn(self, cmd, more, other):
        """Start a program in the terminal. other: what to do when it ends at once with an error."""
        self.at_prompt, self.other, self.since = True, other, time.monotonic()
        self.set_input_enabled(True)

        def started(_term, pid, error, *_):
            if pid and pid > 0:
                self.pid = pid
                if not self.at_prompt:          # a new attempt began in the meantime
                    self.hang_up()
            elif error:
                self.step("bad", str(error))
        self.spawn_async(Vte.PtyFlags.DEFAULT, os.path.expanduser("~"), cmd, [f"{k}={v}" for k, v in {**os.environ, "TERM": "xterm-256color", **more}.items()],
                         GLib.SpawnFlags.SEARCH_PATH, None, None, -1, None, started)
        self.grab_focus()

    def ended(self, _term, status):
        """The program in the terminal is over: the person typed exit, or the connection was lost."""
        self.pid = 0
        if not self.at_prompt:                  # stopped by stop()
            return
        self.at_prompt = False
        self.set_input_enabled(False)
        if self.other and os.waitstatus_to_exitcode(status) == 255 and time.monotonic() - self.since < QUICK:       # 255 is ssh's own error, not that of the shell there
            self.other()
        else:
            self.on_exit()

    def hang_up(self):
        try:
            os.kill(self.pid, signal.SIGHUP)
        except ProcessLookupError:
            pass

    def stop(self):
        """End the prompt without calling on_exit, for a new attempt or when the terminal goes."""
        self.at_prompt = False
        if self.pid:
            self.hang_up()
        self.set_input_enabled(False)
