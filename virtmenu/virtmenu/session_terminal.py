"""A command line on a MeshCentral computer, inside the window. It goes through the MeshCentral server, as the computer's screen does, so it needs no SSH and no open port there.

MeshCentral's agent opens the shell. It has four kinds: with the rights of the system or as the person who is signed in there, and in Windows each of them as PowerShell or as Command Prompt. What
goes over the line follows MeshCentral's own page (agent-redir-ws-0.1.1.js) in version 1.3.3: first the size of the window, then the number of the kind, and from then on the plain bytes of a terminal."""
import json
import threading
import time

import gi
import websocket

gi.require_version("Vte", "2.91")
from gi.repository import GLib, Vte  # noqa: E402

from . import mesh
from .debug import log
from .displays import FIT, Pane, terminal_keys

ADMIN, POWER_ADMIN, PERSON, POWER_PERSON = 1, 6, 8, 9       # MeshCentral's numbers for these shells
QUIET = 20                                      # seconds between two signs of life. Proxies cut a line on which nothing is said
SETTLE = 200                                    # milliseconds without another change until the new size of the window is told


class MeshTerminal(Pane):
    """One shell on one computer. It ends with its page or when somebody types "exit"."""
    can_send_keys = can_screenshot = False
    modes = (FIT,)

    dressed = None                              # the colours that it has now

    def __init__(self, on_end, server, node, use):
        super().__init__(on_end)
        self.line, self.use, self.sizing = mesh.Screen(server, node, lambda *_: None), use, None
        t = self.term = Vte.Terminal(hexpand=True, vexpand=True)
        t.set_scrollback_lines(10000)
        self.pack_start(t, True, True, 0)
        terminal_keys(t)
        t.connect("style-updated", lambda *_: self.dress_terminal())
        self.dress_terminal()
        t.connect("commit", lambda _t, text, _n: self.send(text.encode()))
        t.connect("size-allocate", self.sized)
        t.connect("destroy", lambda *_: self.line.close())      # whoever throws the page away must not leave a shell open there
        threading.Thread(target=self.run, daemon=True, name="MeshCentral terminal").start()

    def dress_terminal(self):
        """The desktop's own colours for text and ground, also after a switch between light and dark. Vte would take white on black always. Programs there still choose colours of their own."""
        style = self.term.get_style_context()
        (ok, text), (also, ground) = style.lookup_color("theme_text_color"), style.lookup_color("theme_base_color")
        if ok and also and (now := (text.to_string(), ground.to_string())) != self.dressed:
            self.dressed = now                  # set_colors() can update the style, which would call this again without end
            self.term.set_colors(text, ground, None)

    # -- from the thread ------------------------------------------------------

    def run(self):
        """Open the line, and bring what comes to the window until it ends."""
        why = "The terminal was closed there."
        try:
            self.line.join(self.use)
            ws, began, opened = self.line.ws, time.monotonic(), False
            if self.line.over:
                return
            ws.settimeout(QUIET)
            while not self.line.over:
                try:
                    kind, got = ws.recv_data()
                except websocket.WebSocketTimeoutException:
                    if not opened and time.monotonic() - began > 3 * QUIET:
                        raise mesh.MeshError("The agent on this computer does not answer.") from None
                    self.control(type="ping")
                    continue
                if kind == websocket.ABNF.OPCODE_CLOSE or not got:
                    break
                if not opened:
                    if got in (b"c", b"cr"):        # cr: the server records the session
                        opened = self.line.live = True
                        GLib.idle_add(self.begin, got == b"cr")
                    continue
                if kind == websocket.ABNF.OPCODE_TEXT and got.startswith(b"{") and b'"ctrlChannel"' in got:
                    self.told(got)
                else:
                    GLib.idle_add(self.show, got)
            if not opened:
                why = "The agent there did not open a terminal. Your account on the MeshCentral server may not be allowed to use one on this computer."
        except mesh.MeshError as e:
            why = str(e)
        except (websocket.WebSocketException, OSError) as e:
            why = "The connection to this computer broke off."
            log.info("A terminal through MeshCentral ended: %s", e)
        if not self.line.over:
            GLib.idle_add(self.end, self.said or why)

    said = ""                                   # what the agent told about why it opens no shell, such as that nobody is signed in

    def told(self, got):
        """A note of the agent beside the terminal."""
        try:
            m = json.loads(got)
        except ValueError:
            return
        if m.get("type") == "ping":
            self.control(type="pong")
        elif m.get("type") == "console":
            self.said = str(m.get("msg") or "")
            if self.said:
                GLib.idle_add(self.show, f"\r\n{self.said}\r\n".encode())

    # -- in the window --------------------------------------------------------

    def begin(self, recorded):
        """The line is there. The size goes first, or the shell would start with 80 columns and draw its first lines for those."""
        if self.ended:
            return False
        self.hide_note()
        self.control(type="options", cols=self.term.get_column_count(), rows=self.term.get_row_count(), xterm=True)
        self.line.post(str(self.use))
        if recorded:
            self.show(b"The server records this session.\r\n")
        return False

    def show(self, data):
        if not self.ended:
            self.term.feed(data)
        return False

    def send(self, data):
        self.line.post(data)

    def control(self, **what):
        self.line.post(json.dumps({"ctrlChannel": "102938", **what}))

    def sized(self, *_):
        """The window changes its size in many small steps. The shell there hears of the last one."""
        if self.sizing:
            GLib.source_remove(self.sizing)
        self.sizing = GLib.timeout_add(SETTLE, self.tell_size)

    def tell_size(self):
        self.sizing = None
        if not self.ended:
            self.control(type="termsize", cols=self.term.get_column_count(), rows=self.term.get_row_count())
        return False

    def settling(self):
        return False                            # a terminal fills its room from the start

    def grab(self):
        self.term.grab_focus()

    def close(self):
        super().close()
        if self.sizing:
            GLib.source_remove(self.sizing)
            self.sizing = None
        self.line.close()
