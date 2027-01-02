"""Copied text for the screens that carry it themselves: other computers over VNC and MeshCentral.

copying.py decides when text goes over, and its Copies treats every screen alike: text goes there when the screen gets the keyboard, and comes back when it loses it. Here is only how one screen
sends and asks. Remote Desktop and SPICE need nothing of this, because their programs do the copying by themselves, and in the VMs of this computer virtual-virtman's helper does it."""
import ctypes
import threading
import time
import unicodedata

from gi.repository import Gdk, GLib

from . import share
from .debug import log

EACH = 20                                       # milliseconds from one typed letter to the next. Some servers lose keys that come all at once


class Screen:
    """What Copies wants to know of the other side. One belongs to each display, for as long as that is open."""
    sock, left = True, float("-inf")            # sock: there is a connection. left: when the screen last lost the keyboard

    def __init__(self, pane, take):
        """take: a function(self, text) for what was copied there, see Copies.take()."""
        self.pane, self.take = pane, take
        self.uuid = self                        # Copies remembers by this what both sides have already

    def alive(self):
        return not self.pane.ended

    def text(self, data):
        """Text that was copied here. It can be pasted there afterwards."""

    def nothing(self):
        """The screen has the keyboard, and no text is copied here."""

    def leave(self, _texts):
        """The screen loses the keyboard. What was copied there is wanted now."""


# Signs that are common in copied text and that VNC can't carry, with what everybody reads the same
LIKE = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201a": ",", "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-", "\u2022": "*",
                      "\u2026": "...", "\u20ac": "EUR", "\u2192": "->", "\u2190": "<-", "\u200b": "", "\ufeff": ""})


def for_vnc(text):
    """(the text as VNC carries it, whether something in it had to change). The protocol has only the letters of western Europe, Latin-1."""
    text = text.replace("\r\n", "\n").replace("\0", "")
    try:
        return text.encode("latin-1"), False
    except UnicodeEncodeError:
        pass
    out = []
    for c in text.translate(LIKE):
        if ord(c) > 255:                        # a letter without its accent is still better than a question mark
            c = "".join(x for x in unicodedata.normalize("NFKD", c) if ord(x) < 256) or "?"
        out.append(c)
    return "".join(out).encode("latin-1"), True


def from_vnc(data):
    """The other way round. Some servers send UTF-8 against the rules, and Latin-1 is hardly ever valid UTF-8 by chance."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    return text.replace("\r\n", "\n")


HEARD = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_char_p, ctypes.c_void_p)


class Raw:
    """GTK's VNC display hands copied text on byte by byte, in the letters of the protocol. Python takes the bytes for UTF-8: "ü" arrived there as two wrong letters, and one that came ended in an
    error. So these two functions are called without Python's own way to them."""

    def __init__(self, vnc, heard):
        """heard: a function(bytes), called for each text that comes."""
        self.lib, objects = ctypes.CDLL("libgtk-vnc-2.0.so.0"), ctypes.CDLL("libgobject-2.0.so.0")
        self.lib.vnc_display_client_cut_text.argtypes = ctypes.c_void_p, ctypes.c_char_p
        self.lib.vnc_display_client_cut_text.restype = None
        objects.g_signal_connect_data.argtypes = ctypes.c_void_p, ctypes.c_char_p, HEARD, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int
        objects.g_signal_connect_data.restype = ctypes.c_ulong
        self.vnc = vnc
        # It has to live as long as the display, which would otherwise call something that is gone
        vnc.heard_text = HEARD(lambda _vnc, data, _more: heard(data or b""))
        objects.g_signal_connect_data(hash(vnc), b"vnc-server-cut-text", vnc.heard_text, None, None, 0)       # hash() of a GTK object is its address

    def send(self, data):
        self.lib.vnc_display_client_cut_text(hash(self.vnc), data)


class Vnc(Screen):
    """The server sends each copied text by itself, at once. It is kept until the person leaves the screen, so that the other computer can't change what is copied here at any other time."""

    def __init__(self, pane, take, say):
        """say: shows a line at the bottom of the window."""
        super().__init__(pane, take)
        self.new, self.gone, self.say = None, False, say        # what came and was not handed over yet, and whether the person has left the screen
        self.raw = Raw(pane.vnc, self._came)

    def text(self, data):
        self.gone = False
        data, changed = for_vnc(data.decode())
        self.raw.send(data)
        if changed:
            self.say("VNC can't carry some letters of the copied text, so similar ones went over")

    def nothing(self):
        self.gone = False

    def _came(self, data):
        self.new = from_vnc(data)
        if self.gone and time.monotonic() - self.left < share.SILENT:       # copied just before the click outside
            self._hand_over()

    def leave(self, _texts):
        self.gone = True
        GLib.idle_add(self._hand_over)          # Copies has to note first that it asked

    def _hand_over(self):
        if self.new is not None and self.alive():
            text, self.new = self.new, None
            self.take(self, text)
        return False


NOT_THERE = "The agent there took it, but nothing can be pasted. On Linux that computer needs xclip, or wl-clipboard with a Wayland desktop, and somebody has to be signed in."


class Mesh(Screen):
    """MeshCentral's agent takes and gives text when it is asked. The answer needs a moment, or never comes, so all of it happens in the background, one after the other."""

    def __init__(self, pane, take, say):
        """say: shows a line at the bottom of the window."""
        super().__init__(pane, take)
        self.say, self.turn = say, threading.Lock()
        self.sure = False                       # whether text has arrived there once. The agent on Linux says that it took a text even when it could do nothing with it
        self.trouble = ""                       # why the last text did not go over. "Copy and paste…" shows it

    def _soon(self, work, done=lambda _r: None, quiet=False):
        """Run work() in the background, then done(result) in the window's thread. quiet: silence is no fault, as the agent says nothing when nothing is copied there."""
        def run():
            try:
                with self.turn:
                    got = work()
            except Exception as e:              # MeshError, or the connection went away
                log.info("MeshCentral: copied text: %s", e)
                if not quiet:
                    GLib.idle_add(self._failed, str(e))
                return
            GLib.idle_add(lambda: self.alive() and done(got) and False)
        threading.Thread(target=run, daemon=True).start()

    def _failed(self, why):
        if not self.trouble and self.alive():   # once for each screen, or it would come at every click
            self.say(f"Copied text did not go over. {why}")
        self.trouble = why
        return False

    def _went(self, _r):
        self.trouble = ""

    def text(self, data):
        def put():
            self.pane.server.put_copied(self.pane.node, data.decode())
            if not self.sure:                   # look once whether it is really there
                time.sleep(.4)
                try:
                    self.sure = bool(self.pane.server.copied(self.pane.node))
                except Exception as e:          # mesh.MeshError. That file is not imported here, because it needs a package that the program for the shared mouse does without
                    raise RuntimeError(NOT_THERE) from e
        self._soon(put, self._went)

    def nothing(self):
        """Look what is copied there already. Otherwise it would count as new when the person leaves, and replace a picture that is copied here."""
        self._soon(lambda: self.pane.server.copied(self.pane.node), lambda text: self.take(self, text, True), quiet=True)

    def leave(self, _texts):
        def came(text):
            self.left = time.monotonic()        # it is the answer to this very question, however long it took
            self.take(self, text)
        self._soon(lambda: self.pane.server.copied(self.pane.node), came, quiet=True)


# ------------------------------------------------ typing, for a server that takes no text

def presses(text, keymap):
    """The keys for a text: [[names of the keys to hold together, as numbers]]. A capital letter needs Shift, and @ on many keyboards AltGr, as on the keyboard of this computer."""
    out = []
    for c in text.replace("\r\n", "\n"):
        key = {"\n": Gdk.KEY_Return, "\t": Gdk.KEY_Tab}.get(c) or Gdk.unicode_to_keyval(ord(c))
        ok, places = keymap.get_entries_for_keyval(key)
        level = min(((p.group, p.level) for p in places), default=(0, 0))[1] if ok else 0
        out.append([*([Gdk.KEY_Shift_L] if level & 1 else []), *([Gdk.KEY_ISO_Level3_Shift] if level & 2 else []), key])
    return out


def type_over_vnc(pane, text):
    """Type it letter by letter, until it is done or the display closes."""
    left = iter(presses(text, Gdk.Keymap.get_for_display(pane.get_display())))

    def one():
        keys = next(left, None)
        if keys is None or pane.ended:
            return False
        pane.vnc.send_keys(keys)
        return True
    GLib.timeout_add(EACH, one)
