"""The numbers of a computer's monitors, and what tells the monitors themselves apart.

A VM numbers its monitors anew when one comes or goes, and another computer may do so at each start. So a choice is kept together with a mark of the
monitor itself: its name and its card for a VM, its place for a computer in MeshCentral and for this one, which say nothing else about it. The number only
decides where the mark can't."""
import itertools

ALL = {"all": True}                             # the choice "all monitors in one picture", as it is kept in the settings


def kept(number, mark):
    """What the settings keep of a choice. number: of the monitor, None for all of them. mark: what tells it from the others, None when that isn't known yet."""
    return dict(ALL) if number is None else {"number": number, "mark": list(mark or ())}


def read(said):
    """(number, mark) of such a choice, number None for all. None when it is no choice at all: the file can have been changed by hand."""
    if not isinstance(said, dict):
        return None
    if said.get("all"):
        return None, ()
    number, mark = said.get("number"), said.get("mark")
    return (number, tuple(mark) if isinstance(mark, list) else ()) if type(number) is int and number >= 0 else None


def found(number, mark, marks):
    """The number that the chosen monitor has now, or None when it is not there. marks: {number: mark} of those that are there.

    Two monitors of one kind have the same mark. Then the old number decides if it is one of them, and else the first."""
    if not mark:
        return number if number in marks else None
    same = [n for n in sorted(marks) if marks[n] == mark]
    return number if number in same else same[0] if same else None


AWAY = 100                                      # from here on count monitors that are not there while a known one has their number


def renumbered(known, now):
    """What became of the numbers of a VM's monitors: ({old number: new one} where it changed, what to remember from now on).

    known, now: {number: mark}. The arrangement and full screen name a VM's screens by number, in the settings and while they show, so this says how to bring them along. A monitor that is
    gone keeps its number while that is free, and gets one from AWAY on when another known monitor has taken it. It finds its way back from there. A monitor that nobody has seen
    before takes over the number that it got: somebody has put a new one in the old one's place."""
    new, free = {n: n for n, mark in known.items() if now.get(n) == mark}, set(now)
    free -= set(new)
    for n in sorted(set(known) - set(new)):
        at = next((i for i in sorted(free) if now[i] == known[n]), None)
        if at is not None:
            new[n] = at
            free.discard(at)
    for n in sorted(set(known) - set(new)):
        if n in now and now[n] in known.values():
            new[n] = next(k for k in itertools.count(AWAY) if k not in known and k not in new.values())
        else:
            new[n] = n
    return {n: k for n, k in new.items() if n != k}, {**{k: known[n] for n, k in new.items()}, **now}


def steady(marks, count):
    """Whether these marks can tell the numbers: every monitor has said its name, and none shows the same as another, because two then count as one with both names."""
    return 0 < count <= len(marks) and not any(" + " in name for _card, name in marks.values())


def marks_in(screens):
    """{number: mark} of a VM's screens, for those that have said it. screens: {number: its memory}."""
    return {n: (m.adapter(), m.monitor_name() or "") for n, m in screens.items() if m.adapter()}
