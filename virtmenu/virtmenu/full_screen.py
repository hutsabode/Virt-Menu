"""Tells the program that shares the mouse which monitors virtual-virtman's window fills.

That program hands over the mouse and the keyboard as soon as the pointer pushes against an edge of the screens. In full screen the VM's own edges
are there, and the pointer runs into them all the time: at a scroll bar, or at the button that closes a window. The keyboard went along then, so F11
and Alt+Tab reached another computer while the VM still filled this screen, and there seemed to be no way out."""
import json
import os

from gi.repository import Gdk

from . import share
from .debug import log


def watch(window, arranged=False):
    """Keep the file about full screen right for as long as this window is there. The desktop's own word counts, not what the program asked for,
    because the desktop can turn full screen on and off by itself. arranged: it is one of the arranged screens of several VMs. The mouse can then go on to the
    monitors at VMs' cards that stand beside this computer's, see share_desk.py."""
    if arranged:
        _arranged.add(window)
        window.connect("destroy", lambda w: _arranged.discard(w))
    def look(_w, e=None):
        # The event about a new state comes before the window knows it itself. A move to another monitor comes as a configure-event without one.
        state = e.new_window_state if e is not None and e.type == Gdk.EventType.WINDOW_STATE else window.get_window() and window.get_window().get_state()
        monitors = []
        # A window that is out of the way, see here.py, keeps the state of full screen, but fills nothing.
        if state and state & Gdk.WindowState.FULLSCREEN and not state & Gdk.WindowState.ICONIFIED:
            area = window.get_display().get_monitor_at_window(window.get_window()).get_geometry()
            monitors = [[area.width, area.height, area.x, area.y]]
        tell(window, monitors)
        return False
    window.connect("window-state-event", look)
    window.connect("configure-event", look)
    window.connect("destroy", lambda _w: tell(window, []))


def keep(areas):
    """The VM that fills the monitors takes the mouse to these places on the desk itself, see beyond.py, so the shared mouse must not go there as well. To every other monitor
    on the desk it may go. None: no VM's display is in full screen, and then all edges stay closed."""
    if areas != _keeps[0]:
        _keeps[0] = areas
        if _filled:
            say([m for some in _filled.values() for m in some])


_keeps = [None]
_arranged = set()                               # the windows of watch() with arranged
_filled, _said = {}, [None]                     # {window: the monitors that it fills}, and what was written last, with whether arranged screens were among them


def tell(window, monitors):
    """One window fills these monitors now. The file has those of all windows together, because the arranged screens, see wall_windows.py, have one for each
    monitor, and the last one that spoke must not wipe out the others."""
    _filled[window] = monitors
    if not monitors:
        del _filled[window]
    together = [m for some in _filled.values() for m in some]
    if (now := (together, bool(_arranged))) != _said[0]:
        _said[0] = now
        say(together)


def say(monitors):
    """Write them down, or remove the file when there are none. Failing here must not stop the window."""
    path = share.full_path()
    try:
        if monitors:
            share.write(path, json.dumps({"pid": os.getpid(), "monitors": monitors, "arranged": bool(_arranged), "keeps": _keeps[0]}) + "\n")
        elif share.read(path).get("pid") == os.getpid():        # not the one of a second virtual-virtman
            os.unlink(path)
    except OSError as e:
        log.warning("Full screen could not be told to the program that shares the mouse: %s", e)


class Upward:
    """How a bar at the upper edge of a monitor finds out what the pointer does. Both bars use it: the one of a VM's full screen, see screens.py, and those of the arranged screens, see
    wall_windows.py. With a monitor above, nothing stops the pointer at the edge. Someone who throws the mouse at the top is then past it at once, and with Wayland the X server doesn't even
    hear where the pointer went."""
    LEFT = 60                                   # pixels from the edge where a fast pointer was last seen before it went up through it
    reach = 0                                   # how far from the middle of the edge the bar can be called
    root = None                                 # the X server's own view of the screen, see pointer_here()

    def went_up(self, before, now, here):
        """Whether the pointer has just left through the middle of the upper edge. before, now: from the middle of that edge, at the last look and
        at this one. Over a Wayland program or the empty desktop above, the X server hears nothing more, so the place stays the same and it says
        that the pointer is not here. It has gone up then if it was last seen near the edge, or on its way up so fast that the next step would have
        led there. It counts only once."""
        if before and now[1] != before[1]:
            self.rise = before[1] - now[1]      # how far up it went between two looks, the last time that it moved
        gone, self.gone = self.gone, not here or now[1] < 0
        if before is None or gone or not self.gone or abs(before[0]) > self.reach:
            return False
        return now[1] < 0 <= before[1] or not here and 0 <= now[1] <= max(self.LEFT, self.rise * 2)

    rise = 0
    gone = False                                # whether the pointer was somewhere else at the last look

    def pointer_here(self):
        """Whether the X server has the pointer over any window. With Wayland it stops hearing of the pointer when that goes to a window
        of a Wayland program or to an empty desktop, for example on the next monitor, and then it goes on telling the place where the pointer left.
        That can be right at the edge, and the bar would think that it is still called. It then names no window, though, which GTK does not tell."""
        try:
            if self.root is None:
                from Xlib import display
                self.root = display.Display().screen().root
            return bool(self.root.query_pointer().child)
        except Exception as e:                  # an X server that says no, or none at all. Then GTK's answer has to do
            if self.root is not False:
                log.info("The bar of full screen cannot ask the X server for the pointer: %s", e)
            self.root = False
            return True

    def stop_asking(self):
        """Close the connection of pointer_here()."""
        root, self.root = self.root, False
        if root:
            root.display.close()
