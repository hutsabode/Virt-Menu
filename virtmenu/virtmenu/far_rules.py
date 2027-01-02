"""What the person at another computer may do with the programs that show there, see far.py. No GTK and no connection here.

A program that is shown there still runs on this computer, with the rights of the person who sits here. Whoever can click and type in it can do whatever it can, such as opening files. So each
window only shows, until the person here says for that very window that it may be used, too. Three things follow from that:

    Uses      remembers what was said about each window
    Manners   stands between the other computer and GNOME, and lets through only what belongs to such a window
    shortcut  GNOME's own shortcuts, which never come through. Otherwise Ctrl+Alt+T typed there would open a terminal here, whatever window may be used"""
from .picture_memory import BUTTON, KEY, MOVE_TO, WHEEL

USUAL, SMALL, FOCUS = 2, 4, 8                   # PROGRAM_* in helper/show.h
MOVES = 1, 2                                    # ASKED_PLACE and ASKED_MOVE there. Pushing a window aside is always allowed: it may cover what somebody needs
CLOSE = 4                                       # ASKED_CLOSE
SHIFTS, CTRLS, ALTS = {42, 54}, {29, 97}, {56}  # Linux' numbers of the keys. The right Alt key is missing, because it makes letters on many keyboards
F4 = 62
TITLE, STILL = 44, 5                          # pixels: how high the title of a window is at most, and how far the mouse may move in a click
LAST = 111                                      # Delete. Behind it are the keys for sound, power and so on
ALSO = {117, 119, 121, 124}                     # = and Pause and the comma of the number block, and the Yen key
NEVER = {99}                                    # Print Screen
ALT_TAKES = {1, 15, 41, 57, *range(59, 69)}     # Esc, Tab, the key above Tab, the space bar, F1 to F10


def shortcut(code, down):
    """Whether this key belongs to this computer's desktop and not to a program. down: the keys that are down already."""
    if code in NEVER or code > LAST and code not in ALSO:          # the Super keys are 125 and 126
        return True
    if not down & ALTS or code in SHIFTS | CTRLS | ALTS:
        return False
    return bool(down & CTRLS) or code in ALT_TAKES and code != F4


class Uses:
    """{window: whether it may be used}. A window that nobody decided about only shows."""

    def __init__(self):
        self.said, self.seen = {}, set()

    def may(self, number):
        return self.said.get(number, False)

    def say(self, number, use):
        self.said = {**self.said, number: bool(use)}            # a new one each time, because other threads read it

    def learn(self, windows):
        """windows: {number: (program, the far monitor that it is on or None)} of all windows now.

        A program that may be used there opens windows of its own, such as the one for opening a file. Each of them would be dead there, and the person here would have to run after it. So a window
        that is quite new and begins on that monitor is treated as the others of its program there. One that was open before and is brought there is not: it was never spoken of."""
        fresh = set(windows) - self.seen if self.seen else set()
        for n in fresh:
            program, at = windows[n]
            if at and any(self.may(i) and windows[i] == (program, at) for i in windows if i != n):
                self.say(n, True)
        self.seen = set(windows)
        if gone := set(self.said) - self.seen:          # GNOME never uses a number again, but the list shall not grow for ever
            self.said = {n: use for n, use in self.said.items() if n not in gone}


class Manners:
    """For one monitor of another computer. desk_more.Extra asks it about everything that comes from there."""

    move = staticmethod(lambda _number, _place: None)       # puts a window at another place there. desk_more.Extra sets it

    def __init__(self, whose, may, back=lambda _number: None, left=False):
        """whose: the name that the person there sees. may(number): whether this window may be used. back(number): the person there closed a window that only shows, so it comes back here.
        left: whether this computer's windows have the button that closes them on the left side."""
        self.whose, self.may, self.back, self.left = whose, may, back, left
        self.drag = None                        # while a window that only shows is pushed aside by its title: [number, its place at first, where the button went down, whether it moved]
        self.at, self.buttons, self.keys = None, set(), set()          # where the pointer is there, and what is down there and was let through
        self.picked = True                      # whether the last click there was on something that may be used. GNOME's keys stay with the window before when it was not, and typing would go there

    def titled(self, them):
        """The windows with their titles as they are to be seen there. The name comes first, because a long title is cut."""
        return them and [(n, at, flags, f"({self.whose}) {title}" if flags & USUAL else title) for n, at, flags, title in them]

    def usable(self, them, at):
        """Whether what lies at this place may be used. them: as in Extra.each, the lowest one first."""
        if not them or at is None:
            return False
        for n, (x, y, w, h), flags, _title in reversed(them):
            if not flags & SMALL and x <= at[0] < x + w and y <= at[1] < y + h:
                # A menu is no window that could be chosen. It belongs to the program that has the keys, because that is the only one that can have a menu open
                return self.may(n) if flags & USUAL else self.typing(them)
        return False

    def typing(self, them):
        """Whether the window that gets the keys now is there and may be used. Often it is a window on this computer's own monitors, and then no key counts."""
        return any(flags & FOCUS and self.may(n) for n, _at, flags, _title in them or ())

    def over(self, them, at):
        """(number, place) of the window that a person would name there, or None."""
        return next(((n, place) for n, place, flags, _title in reversed(them or ()) if flags & USUAL and not flags & SMALL
                     and place[0] <= at[0] < place[0] + place[2] and place[1] <= at[1] < place[1] + place[3]), None)

    def title(self, what, a, b, them):
        """The title of a window that only shows still does two things: it moves the window, which may cover something, and its button for closing sends it back. The program draws its title itself
        and would do both, but it must not get the mouse, so this does it. Returns whether this event was for it."""
        if self.drag:
            n, (x, y, w, h), (px, py), _moved = self.drag
            if what == MOVE_TO and (self.drag[3] or max(abs(a - px), abs(b - py)) >= STILL):
                self.drag[3] = True
                self.move(n, (x + a - px, max(0, y + b - py), w, h))
            elif what == BUTTON and a == 1 and not b:
                edge = px - x if self.left else x + w - px
                if not self.drag[3] and edge < TITLE:
                    self.back(n)
                self.drag = None
            return what in (MOVE_TO, BUTTON)
        found = self.over(them, self.at) if what == BUTTON and a == 1 and b and self.at else None
        if found and not self.may(found[0]) and self.at[1] - found[1][1] < TITLE:
            self.drag = [*found, self.at, False]
            return True
        return False

    def let(self, kind, a, b, them):
        """What of this goes on to GNOME: [(kind, a, b)]. a, b: as in Extra.send()."""
        what, code = kind & 0xffff, kind >> 16
        if what == MOVE_TO:
            self.at = a, b
        if what == BUTTON and b:
            self.picked = self.usable(them, self.at)
        if self.title(what, a, b, them):
            return []
        if what == MOVE_TO:
            return [(kind, a, b)] if self.buttons or self.usable(them, self.at) else []
        if what == BUTTON:
            if not b:                           # whatever went down comes up again
                if a not in self.buttons:
                    return []
                self.buttons.discard(a)
                return [(kind, a, b)]
            if not self.picked:
                return []
            self.buttons.add(a)
            return [(MOVE_TO, *self.at), (kind, a, b)]      # the place again: this computer's own mouse may have moved the pointer since
        if what == WHEEL:
            return [(MOVE_TO, *self.at), (kind, a, b)] if self.usable(them, self.at) else []
        if what == KEY and code:
            if not b:
                if code not in self.keys:
                    return []
                self.keys.discard(code)
                return [(kind, a, b)]
            if shortcut(code, self.keys) or not self.typing(them):
                return []
            if not self.picked:
                return []
            self.keys.add(code)
            return [(kind, a, b)]
        return []

    def asked(self, number, what):
        """Whether this wish of somebody there about a window is carried out, see Extra.asked()."""
        if what in MOVES or self.may(number):
            return True
        if what == CLOSE:
            self.back(number)
        return False
