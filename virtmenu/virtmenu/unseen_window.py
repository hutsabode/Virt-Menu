"""A window that nobody can see must not stop the program.

The Direct Access picture is drawn with OpenGL, and virtual-virtman runs through XWayland. XWayland lets a program have only a few pictures on the way at once. While the desktop shows the window, each
is taken within a moment. While the window is behind others, on another workspace or minimized, the desktop takes none, and XWayland frees one only once a second. So each new picture of the VM then
waited a whole second inside the graphics library, and with it every button and every other window of the program.

That holds for everything in the window and not only for the picture. Once a window has had an OpenGL area, GTK hands over each of its drawings in that way, for as long as the window is there: a
number that changes, or a VM's screen over VNC, long after the Direct Access picture was closed. So Keeper looks after the whole window and holds back all of its drawing.

No program is told that it is covered. But it can notice: a picture that took this long to hand over was not taken by the desktop. From then on, Pace lets so few through that none has to wait, until
something suggests that the window can be seen again.

For that, GNOME does give a hint. To each drawing of a GTK window it answers when it was shown and how often the monitor turns, and for one that nobody could see, it leaves both out. (mutter, meta-window-actor-x11.c:
send_frame_messages_timeout. Tried with a real mutter and covering windows with and without X.) So each of the few drawings also finds out whether the window is in sight, without a wait. A desktop without that
answer is tried at full speed now and then, and each of those tries costs a stop when the window is still hidden."""
import time

from gi.repository import Gdk, GLib

from . import debug
from .debug import log

WAITED = 0.5                                    # seconds to hand a picture over, from which on the window counts as hidden. In sight it takes a few thousandths
HIDDEN_EVERY = 1.5                              # seconds between two pictures while it is hidden. XWayland frees one a second, so there is always a free one
FRONT = 1.5                                     # the same while the window has the keyboard. It is hardly ever covered then, so the slow drawing was for another reason, such as a busy graphics card.
                                                # It takes two slow drawings in a row, and each try that fails then doubles it, up to TRY_AGAIN: with the keyboard and yet unseen, for example on a monitor that is off, every try costs a stop
TRY_AGAIN = 15                                  # seconds after which it is drawn at full speed again to find out, when the desktop doesn't say whether it shows the window. When it is still hidden, that costs one more stop
FREED = 1.1                                     # seconds after which a drawing surely needs no wait, because XWayland has freed a picture in the meantime
LOOK_EVERY = 0.25                               # seconds between two looks for a sign, which asks the X server


class Pace:
    """Decides for one window whether the next picture may be drawn now."""
    def __init__(self, signs, front=lambda: False, used=lambda: None):
        """signs(): anything that changes when the window may have come into sight, such as which window is active. front(): whether it has the keyboard. used(): what changes only when someone uses the window."""
        self.used, self.did, self.shown = used, None, None      # did: what used() said when the window was hidden. shown: whether the desktop showed the last slow drawing. None while it has not said
        self.front, self.fails = front, 0       # fails: how many slow drawings or failed tries in a row
        self.signs, self.hidden, self.began, self.since = signs, False, None, 0.0
        self.had, self.drew, self.looked, self.stops, self.said, self.warned = None, 0.0, 0.0, 0, False, False

    def drawing(self, now=None):
        """The window draws something now."""
        self.began = self.drew = time.monotonic() if now is None else now

    def handed_over(self, now=None):
        """All of the window was drawn and given to the desktop."""
        if self.began is None:                  # nothing was drawn
            return
        now = time.monotonic() if now is None else now
        took, self.began = now - self.began, None
        if took < WAITED:
            if not self.hidden and (self.fails == 1 or now - self.since > TRY_AGAIN):
                self.fails = 0                  # it was slow only once, or is drawn without a wait for long now: the next slow drawing has nothing to do with the last ones
            return
        self.fails += 1
        self.stops += 1
        self.since, front = now, self.front()
        if front and self.fails == 1:           # whoever uses the window sees it, and one slow drawing has many harmless reasons, such as the first picture of a VM. Holding
            return                              # the drawing back then would make the window look dead, so that takes two slow ones in a row
        self.hidden, self.had, self.did, self.shown = True, self.signs(), self.used(), None
        if front and not self.warned:           # the drawing of a window in use is held back: if that is ever wrong, the Debug report has to show it, and it lists warnings of earlier runs, too
            self.warned = True
            log.warning("The desktop took %.1f seconds to take what this window had drawn, again, although the window has the keyboard. It is drawn slowly until the desktop is quick again", took)
        elif not front and not self.said:       # each once for each window. The number of stops is in stats()
            self.said = True
            log.info("The desktop took %.1f seconds to take what this window had drawn, so the window seems to be out of sight. It is drawn slowly until it can be seen again", took)

    def may_draw(self, now=None):
        """Called with every beat of the window's clock."""
        if not self.hidden:
            return True
        now = time.monotonic() if now is None else now
        if now - self.looked >= LOOK_EVERY:
            self.looked = now
            pause = min(FRONT * 2 ** max(0, self.fails - 2), TRY_AGAIN)
            if self.shown is False and self.used() == self.did:
                # The desktop says that nobody sees it, so a try would only cost a stop. A sign, such as another window in front, makes the next drawing come at once, and the answer to that one tells
                signs = self.signs()
                if signs != self.had and now - self.drew >= FREED:
                    self.had = signs
                    return True
            elif self.used() != self.did or now - self.since > (pause if self.shown or self.front() else TRY_AGAIN) or self.signs() != self.had:
                self.hidden = False
                return True
        return now - self.drew >= HIDDEN_EVERY


class Keeper:
    """Looks after one window of the program that has, or had, an OpenGL area. One for each window, see of().

    While the window is hidden, GTK keeps its drawing back altogether and only remembers what changed. Every HIDDEN_EVERY seconds it may draw all of that at once, which the desktop can take without
    a wait. Buttons, timers and the other windows go on as always."""

    @classmethod
    def of(cls, top):
        """The keeper of this window. It is made with the first OpenGL area and stays for as long as the window, because GTK's way of drawing does, too."""
        if getattr(top, "keeper", None) is None:
            top.keeper = cls(top)
        return top.keeper

    def __init__(self, top):
        self.top, self.held, self.timer = top, None, 0      # held: the Gdk window whose drawing is kept back
        self.pace = Pace(lambda: signs_of(top), top.is_active, self._used)
        self.clock = top.get_frame_clock()
        # The picture is handed over at the end of "paint". The handlers are connected after GTK's own, so "layout" comes when GTK has done its layout and is about to draw. A beat can
        # do without a layout, and then the drawing begins with the beat
        self.ties = [self.clock.connect("before-paint", self._begins), self.clock.connect("layout", self._begins), self.clock.connect("after-paint", self._ends)]
        self.keys, self.mouse = 0, None         # keys: how many keys came and how often the window got the keyboard. mouse: where it was last in the window
        self.drawn, self.waiting = False, []    # drawn: whether anything was drawn in this beat. waiting: the numbers of the beats whose drawing the desktop has not answered yet
        top.connect("draw", self._draws)
        top.connect("notify::is-active", lambda *_: top.is_active() and self._key())
        top.connect("key-press-event", self._key)
        top.connect("unrealize", self._gone)

    def _key(self, *_):
        self.keys += 1
        return False                            # the key goes on to where it belongs

    def _used(self):
        """Changes with each key, with the keyboard coming to the window, and with the mouse moving in it. Not when the mouse leaves."""
        win = self.top.get_window()
        self.mouse = over(win, self.top.get_display().get_default_seat().get_pointer()) or self.mouse
        return self.keys, self.mouse

    def _draws(self, *_):
        self.drawn = True
        return False                            # GTK goes on and draws

    def _answers(self):
        """What the desktop says about the drawings since the window was hidden: True when it showed the last one, False when nobody could see it, None when it has not answered."""
        said = None
        for i in list(self.waiting):
            timing = self.clock.get_timings(i)
            if not timing or timing.get_complete():     # GTK forgets a beat after 16 others
                self.waiting.remove(i)
                said = timing.get_refresh_interval() > 0 if timing else said
        return said

    def _begins(self, _clock):
        if not self.held:
            self.pace.drawing()
            debug.drawing = self.pace.began     # a stop from here on is a wait for the desktop, and the log says so

    def _ends(self, _clock):
        debug.drawing = None
        before = self.pace.hidden
        self.pace.handed_over()
        if not before:                          # the answer to the drawing that waited can still be from before the window was covered
            self.waiting = []
        elif self.drawn:                        # a beat in which nothing was drawn is complete at once, and so is each one when the desktop doesn't answer at all. Neither says anything
            timing = self.clock.get_current_timings()
            if timing and not timing.get_complete():
                self.waiting.append(self.clock.get_frame_counter())
        self.drawn = False
        if self.pace.hidden and not self.held:
            self.held = self.top.get_window()
            self.held.freeze_updates()
            self.timer = self.timer or GLib.timeout_add(100, self._look)

    def _look(self):
        """While the window is hidden: is it time for the next drawing, or a reason to find out whether it can be seen again?"""
        try:
            said = self._answers() if self.pace.hidden else None
            if said is not None:
                self.pace.shown = said
            may = self.pace.may_draw()
        except Exception:                       # GLib would end this timer, and the window would never be drawn again. Better one that stops for a moment
            log.exception("Whether the window can be seen")
            may, self.pace.hidden = True, False
        if may:
            self._let_go()
        if self.held or self.pace.hidden:
            return True
        self.timer = 0
        return False

    def _let_go(self):
        held, self.held = self.held, None
        if held:
            held.thaw_updates()

    def _gone(self, _top):
        """The window closes, or gets another place on the screen to draw on. The next area in it makes a new keeper."""
        self._let_go()
        if self.timer:
            GLib.source_remove(self.timer)
        for t in self.ties:
            self.clock.disconnect(t)
        self.timer, self.ties, self.top.keeper, debug.drawing = 0, [], None, None


def signs_of(top):
    """What changes when a covered window comes into sight: the active window, the order of the windows, its own place and state, and the mouse coming to it or
    moving in it. The desktop tells a program about the mouse only where its window can be seen."""
    screen, win = top.get_screen(), top.get_window()
    active, mouse = screen.get_active_window(), top.get_display().get_default_seat().get_pointer()
    return (active.get_xid() if hasattr(active, "get_xid") else None, tuple(w.get_xid() for w in screen.get_window_stack() or () if hasattr(w, "get_xid")),
            win and (win.get_state(), win.get_origin()[1:], win.get_width(), win.get_height()), over(win, mouse))


def over(win, mouse):
    """Where the mouse is in the program's windows, or None when it is elsewhere."""
    at = Gdk.Device.get_window_at_position(mouse) if win and mouse else (None,)
    return tuple(at[1:]) if at[0] else None
