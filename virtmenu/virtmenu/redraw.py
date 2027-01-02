"""The window must go on drawing, even when the desktop forgets to answer.

After each drawing, GTK 3 waits until the desktop says "_NET_WM_FRAME_DRAWN". Until then it draws nothing more in that window. There is no time limit. GNOME (mutter 50.1, meta-sync-counter.c) can forget
that answer: when it finds a drawing already finished that it never marked as drawn, it writes "Frame has assigned frame counter but no frame drawn time" into the system's log, throws the drawing away and
sends only the timings. The window then stays as it is until it is closed. Clicks still arrive and everything behind the window works, but nobody can see it, so the program looks dead. GNOME wrote that
line about virtual-virtman's window on 1 January 2027, and the window had to be closed by hand.

So Watch looks at the clock that GTK draws each window by. Once the clock has stood still for a moment, it is asked for one beat, which draws nothing. If that does not come, the window waits for an answer,
and after a while it gets one from here, in the desktop's words. An answer too many does no harm, because GTK ignores it when it does not wait."""
import ctypes
import time
import weakref

from gi.repository import Gdk, GLib, GObject, Gtk

from . import debug
from .debug import log

LOOK = 500                                      # milliseconds between two looks
LATE = 1.5                                      # seconds without the desktop's answer, from which on it is given here. GNOME takes a few thousandths, and a tenth for a window that is covered
LATEST = 12                                     # each answer from here that is followed by the same again doubles the time, up to this many seconds: the monitor may be off, and then the desktop draws nothing
CLICKS = 5                                      # seconds: a click into a VM's picture is in the log when none came for so long before it. All of them would fill it
SLOW = 0.3                                      # seconds from the mouse button to the program, from which on a click is in the log in any case


class Clock:
    """Finds out for one window whether its drawing stands still. beats: how often the window's clock has beaten so far."""
    def __init__(self, beats=0, now=0.0):
        self.beats, self.since, self.asked, self.sure, self.wait, self.helped = beats, now, None, False, LATE, 0

    def look(self, beats, now):
        """Returns "ask" when the clock should be asked for a beat, "help" when it doesn't get on without an answer, otherwise None."""
        if beats != self.beats:
            # It beats. When that is the beat that was asked for, there is nothing to find out until it has beaten again, and a window in which nothing happens isn't woken over and over
            if self.asked is None:
                self.sure = False
                if now - self.since < LOOK / 1000 * 1.5:
                    self.wait = LATE            # twice in a row without help: the desktop answers again
            else:
                self.sure, self.asked = True, None
            self.beats, self.since = beats, now
        elif self.asked is None:
            if not self.sure:
                self.asked = now
                return "ask"
        elif now - self.asked >= self.wait:
            self.asked, self.sure = None, False # ask again, to see whether the answer helped
            self.wait, self.helped = min(self.wait * 2, LATEST), self.helped + 1
            return "help"
        return None


class Answer(ctypes.Structure):
    """An XClientMessageEvent, the way Xlib has it in memory."""
    _fields_ = [("type", ctypes.c_int), ("serial", ctypes.c_ulong), ("send_event", ctypes.c_int), ("display", ctypes.c_void_p), ("window", ctypes.c_ulong), ("message_type", ctypes.c_ulong),
                ("format", ctypes.c_int), ("data", ctypes.c_long * 5), ("room", ctypes.c_long * 24)]     # Xlib copies a whole XEvent, which is as long as 24 numbers. The room makes sure that they are ours


class Watch:
    """Looks after all windows of the program, also those that open later."""
    def __init__(self):
        self.clocks = weakref.WeakKeyDictionary()       # by GTK window
        self.x = self.xlib = None               # a line of our own to the X server, made with the first answer
        self.click, self.newest, self.owner = 0.0, None, ""     # when a click came last, which one it was, and what held() said
        GLib.timeout_add(LOOK, self.look)
        GObject.add_emission_hook(Gtk.Widget, "button-press-event", self._clicked)

    def look(self):
        for top in Gtk.Window.list_toplevels():
            try:
                self._look_at(top, time.monotonic())
            except Exception:                   # GLib would end the timer, and then nobody looks after any window
                log.exception("Whether a window still draws")
        owner = held()
        if owner != self.owner:                 # also what is over before anybody clicks, because a hold that nobody meant is found by its beginning
            log.debug("Clicks: %s", owner)
            self.owner = owner
        return True

    def _look_at(self, top, now):
        win = top.get_window()
        if not (win and top.get_mapped() and hasattr(win, "get_xid")) or win.get_state() & (Gdk.WindowState.ICONIFIED | Gdk.WindowState.WITHDRAWN):
            self.clocks.pop(top, None)          # GTK stops the clock of a window that isn't on the screen, and starts it again by itself
            return
        ticker = top.get_frame_clock()
        clock = self.clocks.get(top)
        if clock is None:
            clock = self.clocks[top] = Clock(ticker.get_frame_counter(), now)
        what = clock.look(ticker.get_frame_counter(), now)
        if what == "ask":
            ticker.request_phase(Gdk.FrameClockPhase.UPDATE)
        elif what == "help":
            if clock.helped in (1, 2, 5) or clock.helped % 50 == 0:     # with a monitor that is off it goes on for hours
                log.warning("The desktop did not say that it has shown the window %r, so GTK stopped drawing it %.1f seconds ago. virtual-virtman answers in its place, for time number %d", top.get_title(),
                            now - clock.since, clock.helped)
            self.answer(win.get_xid())

    def answer(self, xid):
        """Tell GTK what the desktop should have said. It goes through the X server, because GTK has no function for it. Returns whether that was possible."""
        if not self.x:
            lib = self.xlib = ctypes.CDLL("libX11.so.6")
            lib.XOpenDisplay.restype, lib.XOpenDisplay.argtypes = ctypes.c_void_p, [ctypes.c_char_p]
            lib.XInternAtom.restype, lib.XInternAtom.argtypes = ctypes.c_ulong, [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
            lib.XSendEvent.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_long, ctypes.c_void_p]
            lib.XFlush.argtypes = [ctypes.c_void_p]
            self.x = lib.XOpenDisplay(Gdk.Display.get_default().get_name().encode())
            if not self.x:
                log.warning("No second line to the X server")
                return False
        # The numbers would be which drawing it was, and when it was shown. GTK finds no drawing with the number 0, and goes on all the same. The time has to be a likely one, because GTK plans the next drawing by it
        micro = time.monotonic_ns() // 1000
        said = Answer(type=33, window=xid, message_type=self.xlib.XInternAtom(self.x, b"_NET_WM_FRAME_DRAWN", 0), format=32)       # 33 is ClientMessage
        said.data[:] = [0, 0, micro & 0xffffffff, micro >> 32, 0]
        self.xlib.XSendEvent(self.x, xid, 0, 0, ctypes.byref(said))         # with no kind of event named, it goes to the program that made the window, which is this one
        self.xlib.XFlush(self.x)
        return True

    def _clicked(self, widget, event, *_):
        """Write down that a click arrived, where, how late, and how often the window has been drawn. The same number with the next click means that nobody could see what the first one did."""
        which = (event.time, event.button.button)
        if which != self.newest:                # GTK offers the same click to each widget from the innermost one outwards. The first one is the one that was clicked
            self.newest = which
            now = time.monotonic()
            quiet, self.click = now - self.click > CLICKS, now
            late = (round(now * 1000) - event.time & 0xffffffff) / 1000     # XWayland counts from the same moment as we do. Another X server may not, and then this is nonsense
            if quiet or 60 > late >= SLOW or not in_picture(widget):
                top = widget.get_toplevel()
                named = isinstance(top, Gtk.Window)
                log.debug("A click arrived in %r, for %s on the page %s%s. Clicks: %s. %s", top.get_title() if named else None, type(widget).__name__, getattr(top, "current", None),
                          f", {late:.2f} s late" if late < 60 else "", held(), self.said(top))
        return True                             # stay connected. The click goes on to where it belongs in any case

    def said(self, top):
        """For the log and the Debug report: when this window's clock beat last, and how often it needed help."""
        clock, ticker = self.clocks.get(top), top.get_frame_clock()
        if not (clock and ticker):
            return "Its drawing was not looked at yet"
        beats = ticker.get_frame_counter()
        return f"Drawing beats so far: {beats}, {'the last one within the last moment' if beats != clock.beats else f'none for {time.monotonic() - clock.since:.1f} s'}" \
               f"{', one is overdue' if clock.asked else ''}. The desktop forgot to answer {clock.helped} times"


def in_picture(widget):
    """Whether this is a part of a VM's screen, where clicks belong to the VM."""
    while widget and not hasattr(widget, "free_mouse"):         # a displays.Pane. That file needs libraries that not everybody has
        widget = widget.get_parent()
    return bool(widget)


def held():
    """Who keeps the mouse for itself. Clicks anywhere else come to nothing then, which looks like a program that hangs."""
    owner = Gtk.grab_get_current()              # GTK's own way, for questions and menus
    display = Gdk.Display.get_default()
    grabbed = display.device_is_grabbed(display.get_default_seat().get_pointer())     # the desktop's way, for the screens of VMs
    return f"{type(owner).__name__ if owner else 'nothing'} takes all clicks, and the mouse is {'' if grabbed else 'not '}held"


def start():
    """Begin to look after the windows, once GTK runs."""
    debug.redraw = Watch()
