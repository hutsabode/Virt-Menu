"""Where the programs' windows were, so that they can go back there. Two things need that:

Before: giving a VM's monitor back used to pile all its windows up on this computer's monitors, because GNOME only knows that their monitor has gone. Before writes down where each window
was while it still was on a real monitor, and desk_more.More puts it there again as soon as the VM's monitor is gone, whatever the reason for that is.

saved() and found() are for arrangements with a name: which program was on which monitor, where and how large. GNOME's numbers of windows don't outlive a program, so a window is known
again by its program, and by its title when a program has several."""
from collections import namedtuple
from difflib import SequenceMatcher

from .programs import Goal, screen_of

# monitor: what GNOME calls it. at: (x, y, width, height), counted from the monitor's own corner, because the corner gets other numbers whenever an extra monitor comes or goes
# or None when the window has no earlier place. came: whether it was on the monitor that goes, see Before.after()
Was = namedtuple("Was", "monitor at came", defaults=(False,))


class Before:
    """The places on this computer's own monitors. desk_more.More uses it with its `turn`, but Move Programs asks from another thread, so every change replaces the whole."""

    def __init__(self):
        self.was = {}                           # {number of the window: Was}

    def note(self, windows, screens, extras, only=None):
        """Write down where the windows are that are on a real monitor now. A window at a VM keeps what was written before it went there. extras: the names of the monitors at VMs.
        only: the numbers of the windows that count, or None for all."""
        now = {i: was for i, was in self.was.items() if i in {w.id for w in windows}}       # without those that were closed
        for w in windows:
            on = screen_of(w.at, screens)
            if on and on not in extras and not w.hidden and (only is None or w.id in only):
                now[w.id] = Was(on, (w.at[0] - screens[on][0], w.at[1] - screens[on][1], *w.at[2:]))
        self.was = now

    def after(self, windows, screens, gone=None):
        """{number: Was} of where the windows belong after a change of the monitors, from the lowest to the topmost. windows, screens: as they are before it. gone: the monitor that goes.
        One that was opened there has no earlier place, so GNOME decides where it stands. Minimized ones aren't in the answer, because moving one would open it.

        Those that come from there lie beneath the ones that stayed here. They were clicked last, so they used to come back on top, and buried what the person was working with on this computer."""
        out, came = {}, {}
        for w in windows:
            on = None if w.hidden else screen_of(w.at, screens)
            if on and on != gone:
                out[w.id] = Was(on, (w.at[0] - screens[on][0], w.at[1] - screens[on][1], *w.at[2:]))
            elif on:
                came[w.id] = self.was.get(w.id, Was("", None))._replace(came=True)
        return {**came, **out}

    @staticmethod
    def back(was, windows, screens):
        """[(number, (x, y, width, height))] of what has to be moved so that every window is where it belongs. was: from after(). One whose monitor is gone stays where GNOME has put it.
        Moving a window also raises it. So those above the lowest one that moves are named as well, and in the end they lie on each other as before. When this
        program opened its own window meanwhile, because the monitors come right at its start, that was in front of them, so it comes last and stays there."""
        at = {w.id: tuple(w.at) for w in windows}
        goals = [(i, (screens[w.monitor][0] + w.at[0], screens[w.monitor][1] + w.at[1], *w.at[2:]) if w.at else at[i]) for i, w in was.items() if i in at and (not w.at or w.monitor in screens)]
        first = next((n for n, (i, goal) in enumerate(goals) if at[i] != goal), None)
        # A window that stayed lies beneath one that came back: from the lowest such one on, all are named, and naming them raises them
        high = {w.id: n for n, w in enumerate(windows)}
        top = max((high[i] for i, _goal in goals if was[i].came), default=-1)
        under = next((n for n, (i, _goal) in enumerate(goals) if not was[i].came and high[i] < top), None)
        first = min((n for n in (first, under) if n is not None), default=None)
        if first is None:
            return []
        low = min(n for n, w in enumerate(windows) if w.id in {i for i, _goal in goals[first:]})
        return goals[first:] + [(w.id, at[w.id]) for w in windows[low:] if w.own and w.id not in was and not w.hidden]


def over(windows):
    """(virtual-virtman's own window, [those that cover a part of it]), or (None, []) when nothing does. windows: from the lowest to the topmost."""
    for n, w in enumerate(windows):
        if w.own and not w.hidden:
            x, y, a, b = w.at
            those = [o for o in windows[n + 1:] if not o.hidden and not o.own and o.at[0] < x + a and x < o.at[0] + o.at[2] and o.at[1] < y + b and y < o.at[1] + o.at[3]]
            if those:
                return w, those
    return None, []


def covered(windows):
    """(number, place) of virtual-virtman's own window when a part of it lies behind another one, or None. windows: as for over()."""
    w, _those = over(windows)
    return (w.id, tuple(w.at)) if w else None


def saved(windows):
    """What is written down under a name. windows: [(Window, key of its monitor, its part of it)], as the page Move Programs has them. Minimized ones have no place to remember."""
    return [{"app": w.app, "title": w.title, "key": key, "part": [round(p, 5) for p in part]} for w, key, part in windows if not w.hidden]


def found(kept, windows):
    """({number of the window: Goal}, [the programs that aren't open]) for a saved arrangement. windows: as for saved().

    Titles change, such as with the name of the open file. So each window of a program goes to the place whose title is most like its own, the best pair first."""
    kept = [k for k in kept if isinstance(k, dict) and isinstance(k.get("part"), list) and len(k["part"]) == 4] if isinstance(kept, list) else []
    pairs = sorted(((-SequenceMatcher(None, str(k.get("title")), w.title).ratio(), n, m) for n, k in enumerate(kept) for m, (w, _key, _part) in enumerate(windows) if k.get("app") == w.app))
    goals, used, taken = {}, set(), set()
    for _like, n, m in pairs:
        if n in used or m in taken:
            continue
        used.add(n)
        taken.add(m)
        k, (w, key, part) = kept[n], windows[m]
        if w.hidden or key != k.get("key") or any(abs(a - b) > 0.003 for a, b in zip(part, k["part"])):        # the others are there already. 0.003 is less than 6 pixels
            goals[w.id] = Goal(str(k.get("key")), tuple(k["part"][:2]), tuple(k["part"][2:]))
    return goals, sorted({str(k.get("app")) for n, k in enumerate(kept) if n not in used})
