"""The page "Move Programs": all monitors as lines on a grid, as they stand under Arrange, and on them the windows of the programs that run on this computer, each with its name.

Dragging a window in the drawing changes nothing yet. Only "Move" does it, all at once, and while that is on, each one goes as soon as it is dropped. For a monitor at a VM's card, virtual-virtman first makes that monitor a part of this computer's desktop,
see desk_more.py, and then the window goes there like to any other monitor. The program goes on running here.

Blue is where a monitor stands in the room, as Arrange has it. It stays blue whatever happens to the programs on it. What can be dragged has solid black lines. The colours are the same with a light and
a dark desktop, because black lines can only be seen on something light."""
import time

from gi.repository import Gdk, GLib, Gtk, Pango, PangoCairo

from . import app_icons, core, depth_gadget, desk_more, drag, far, first_click, gpu, guest, in_vm, jpeg, lend, look, programs, programs_report, start_program, virtual_screen, window_places
from .debug import log
from .lend_pages import DESK
from .names import ADD_HELPER, HELPER_DISC, WARNINGS
from .programs import Goal
from .ui import BETWEEN, Page, Scroll, button, label, menu_button, narrow, row, shows_state
from .virtual_screen import dotted
from .wall_board import LEAST, STILL, Desk

TITLE = "Move Programs"
LOW = 190                                       # the least height of the drawing below a client's screen: enough for the icons and one window under them
SMALL = 46, 26                                  # a window in the drawing is at least this wide and high, so that a hand can take it. Its name can make it wider
CHOICE = 60                                     # seconds until a chosen program isn't chosen any more, when no click sends it. Long enough for somebody who has to look for the monitor first
PATIENCE = 12                                   # seconds until a monitor at a VM has to be a part of the desktop
JOINING = 30                                    # seconds for a VM that was just connected until its helper has called: it gets an address first, and looks for this computer every few seconds
BLACK, WHITE = (0, 0, 0), (1, 1, 1)
BLUE, LIGHT = (0.20, 0.46, 0.80), (0.80, 0.90, 1)       # a monitor, and the place that a window leaves, when the desktop names no colours
MOVES = 1, 0.88, 0.35                           # a program that shall move. The others are white
ICON = 46, 72                                   # how large a program's icon is on its monitor: at least, when there aren't too many of them, and at most, in a large window
ROOT = 0.65, 0.05, 0.05                         # the mark on the icon of a program with the administrator's rights
MESH_TIP = "On: what you chose in the drawing goes to the other computers, and from then on each program goes as soon as you choose its monitor. The programs go on running on this computer. Whoever sits " \
           "there sees them, and can only use those that you allow.\n\nOff: every program comes home from these computers. Your VMs have a Move button of their own, on the other screen."
# Everything that explains is in the tips of the buttons. The page itself only says what needs attention now: the texts that stood here were long, and nobody read them
MOVE_TIP = "On: the monitors of all running VMs are a part of this computer's desktop. What you dragged in the drawing goes there, and from then on each program goes as soon as you drop it. You can also " \
           "drag any window there with the mouse. The programs go on running on this computer, with their sound.\n\n" \
           "Off: every program comes back to where it was before, and the VMs get their monitors back. It stays off, also at the next start, until you press it again.\n\n" \
           "This is still new, so save your work first: if the desktop itself should fail while it gets the extra monitors, it ends, and all open programs with it. Each VM can see what is on its monitors, " \
           "and a harmful program in it could use the programs there with its mouse and keys, unless you turn off VM mouse and keys."
UNSEEN = {"locked": "the screen is locked, and its lock screen covers the programs. Move the mouse in that VM and sign in. They are there then.",      # see virtual_screen.unseen()
          "nobody": "nobody is signed in there, so programs can't be seen. Sign in at that VM.",
          "dark": "the screen has turned itself off. Move the mouse in that VM."}
WINDOWS_FROM = {"windows": (2, 25, 100), "linux": (2, 25, 103)}       # the first helper that can make a real window for each program. Those with 2.25.1xx came with a fork of virtual-virtman, where this was tried out
# What can be on or off, as one button each: (the setting, its text, its value when the button is pressed, its value otherwise, what the button does when pressed, and what happens otherwise).
# Each was a row with two buttons beside each other, and three were tick boxes before that. In a dark desktop theme the pressed one of two looked like mere text, and the rows made the page long. Clicks beside
# a tick box changed it. They stood below the drawing for a while, which made that page long again, so they are on a page of their own now, see page_moveit(). The ones that are used most come first.
SWITCHES = (
    ("desk_around", "VM desktop", True, False,
     "The VM's own desktop stays in sight around the programs. Beside them, this computer's mouse and keyboard work in the VM: click there first",
     "the programs get the whole monitor, with this computer's own background. That gives more room, and other windows can be dragged there with the mouse"),
    ("desk_front", "Click to Front", "", "own",
     "A click on a window of the VM brings it in front of this computer's programs there, and a click on one of the programs brings them back, all of them together. If a VM's window "
     "hides them completely, choose one of them here, for example with Alt+Tab. In Linux VMs this works only with Separate windows, because the desktops there don't let other windows between",
     "the VM's windows stay behind this computer's programs, whatever is clicked. A film, for example, then stays in sight while you work in the VM"),
    ("desk_keys", "Capture Alt-Tab", "", "own",
     "While the mouse is on a VM's monitor, Alt+Tab, the Super key, Print Screen, Ctrl+Alt+Delete, Ctrl+Alt+Backspace and Ctrl+Alt+F1 to F12 go to that VM, and the keyboard with them. A click on a "
     "program brings the keyboard back to it. To switch to a program that the VM's windows hide, move the mouse to one of this computer's own screens first. While you work in the VM itself, "
     "all other shortcuts go there, too, except Ctrl+Print for All Shot, Super+L, which locks this computer, and the keys for sound and brightness. Alt+F4 in a program closes that program",
     "this computer's desktop keeps its shortcuts, wherever the mouse is"),
    ("desk_new", "New windows at mouse", "", "own",
     "A program that you start opens where the mouse is, as GNOME does it, also on a VM's monitor",
     "a program that is started while the mouse is on a VM's monitor opens on this computer's main monitor. You can still move it afterwards. Dialogs stay with their window"),
    ("desk_input", "VM mouse and keys", True, False,
     "The VM's own mouse and keyboard work in this computer's programs there, too",
     "only this computer's mouse and keyboard work there. Then no program in the VM can click or type on this computer"),
    ("desk_card", "Windows gfx", True, False,
     "New, to try out. This computer still draws the programs and sends their pictures. The VM's graphics card then puts them on the monitor. Saves the VM's processor some copying of pictures, through Direct3D in Windows. Linux VMs draw as before. It counts at once, also for monitors that show something already. "
     "If the monitor stays black or flickers, turn it off again. The Debug report says who draws and how long it takes",
     "the VM's processor copies the pictures to the monitor"),
    ("desk_windows", "Separate windows", True, False,
     "The VM treats each program as a window of its own: it stands in the taskbar or panel and in Alt+Tab with its own icon, a click brings it in front by itself, and snap layouts and tiling "
     "work. This needs the helper 2.26.0 or newer in the VM",
     "all programs on a monitor are one picture above the VM's desktop, as before 1.121.0"))
OLD_PART = "Sign out of Ubuntu and in again once, so that all of this works."      # GNOME still runs the part of virtual-virtman from before the last update. Starting virtual-virtman anew is not enough


def strongest(ground, wanted=None):
    """The colour for words on this ground: wanted, if it can be read well there, or else black or white, whichever is stronger. White on Ubuntu's orange is too weak, for example."""
    return wanted if wanted and look.contrast(wanted, ground) >= 4.5 else max((BLACK, WHITE), key=lambda c: look.contrast(c, ground))


class ProgramDesk(Desk):
    """The desk of Arrange with windows on it. Here the monitors stay where they are, and the windows are dragged."""

    def __init__(self, on_goal, on_pick):
        """on_goal(id, Goal): a window was let go there, or sent there with two clicks, see clicked(). on_pick(Window or None): the next click sends this one, or none any more."""
        super().__init__(lambda *_: None, lambda _key: None, lambda *_: None)
        self.on_goal, self.on_choice = on_goal, on_pick
        self.picked = self.pressed = self.below = None     # picked: the id of the chosen program. pressed: where the button went down. below: the Goal of a click where the mouse is now
        self.ends = 0                           # the timer that ends a choice
        self.connect("focus-out-event", lambda *_: self.choose_it(None))
        self.connect("destroy", lambda _w: self.ends and GLib.source_remove(self.ends))
        self.pictures, self.hover = {}, None        # pictures: {(name, icon) of a program: its picture}. hover: the window whose icon is under the mouse
        self.connect("leave-notify-event", lambda *_: self.over_icon(None))
        self.widths = {}                        # {name of a program: how wide it is written}
        self.windows, self.goals, self.taken, self.hold = [], {}, None, None       # windows: [(Window, key of its monitor, part_of())]. hold: [id, what part of it is held, x, y, whether it moved, where it began]
        self.get_accessible().set_name("Your monitors and programs")

    aside = ["No place", "in Arrange yet"]      # a window can go to these all the same
    # The ground, the lines, a window, one that is minimized, the place that a window leaves, a monitor, and the words on it. These are only for a desktop that doesn't name its own, see desktop_colours()
    paper, line_colour, tile, tile_away, tile_left, accent, accent_text = WHITE, BLACK, WHITE, (0.82,) * 3, LIGHT, BLUE, WHITE
    spare = 0.05, 0.05                          # no monitor is moved here, so the drawing needs no free room around them

    def high_for(self, _width):
        """What it needs at least. The page gives it all the height that is left."""
        return LEAST

    def fill(self, found, texts, windows, goals):
        """windows: see above, the lowest one first. goals: {id: Goal} of those that shall move. During a drag nothing may jump."""
        if self.hold and self.hold[4]:
            return
        self.show(found, texts)
        if (windows, goals) != (self.windows, self.goals):
            self.windows, self.goals = windows, dict(goals)
            self.queue_draw()
        if self.picked and not self.one(self.picked):           # it was closed meanwhile
            self.choose_it(None)

    def spot(self, key, part, name=""):
        """A window's rectangle in this drawing, or None when its monitor isn't there. name: what has to fit in."""
        at = self.places.get(key)
        if not at:
            return None
        x, y, w, h = part
        wide, high = min(max(w * at[2], SMALL[0], self.width_of(name)), at[2]), min(max(h * at[3], SMALL[1], self.line() + 10), at[3])
        return at[0] + min(max(x, 0) * at[2], at[2] - wide), at[1] + min(max(y, 0) * at[3], at[3] - high), wide, high

    def width_of(self, name):
        """How wide a name is with some room around it."""
        if name not in self.widths:
            one = self.create_pango_layout("")
            one.set_markup(f"<b>{GLib.markup_escape_text(name)}</b>")
            self.widths[name] = one.get_pixel_size()[0] + 16
        return self.widths[name]

    def now(self, one):
        """Where a window is drawn: where it shall go, or else where it is."""
        w, key, part = one
        goal = self.goals.get(w.id)
        return self.spot(goal.key, (*goal.part, *self.size_on(goal.key, one)), w.app) if goal else self.spot(key, part, w.app)

    def size_on(self, key, one):
        """The size of a window as a part of another monitor. It keeps its pixels, and one that fills its monitor fills that one, too."""
        w, old, part = one
        sizes = {p.key: p.size for p in self.found}
        if w.large or key not in sizes or old not in sizes:
            return part[2:]
        return min(1, part[2] * sizes[old][0] / sizes[key][0]), min(1, part[3] * sizes[old][1] / sizes[key][1])

    def order(self):
        """From the lowest to the topmost, with those that shall move above the others. virtual-virtman's own window lies at the bottom: it is always in front when this page is open, and would
        cover what the person looks for."""
        return sorted(self.windows, key=lambda one: (one[0].id in self.goals, not one[0].own, not one[0].hidden, one[0].id == self.taken, one[0].id == self.hover))

    def key_now(self, one):
        """The monitor that a window stands on in the drawing: where it shall go, or else where it is."""
        goal = self.goals.get(one[0].id)
        return goal.key if goal else one[1]

    def icons(self):
        """[(window, rectangle of its icon)]. The icons of all programs stand at the top of their monitor, over the windows there, so one sees and reaches each program however many lie on top of each
        other. They keep their order whatever lies on top, because they would change places at each click otherwise."""
        on = {}
        for one in sorted(self.windows, key=lambda one: (one[0].app.lower(), one[0].title, one[0].id)):
            on.setdefault(self.key_now(one), []).append(one)
        out = []
        for key, some in on.items():
            if key in self.places:
                x, y, w, h = self.places[key]
                size, across, _rows = programs.shelf(len(some), w, h * 0.8, min(max(ICON[0], h * 0.14), ICON[1]))
                out += [(one, (x + 5 + n % across * (size + 4), y + 5 + n // across * (size + 4), size, size)) for n, one in enumerate(some)]
        return out

    def icon_at(self, x, y):
        """The window whose icon is here, or None."""
        return next((one for one, r in self.icons() if r[0] <= x < r[0] + r[2] and r[1] <= y < r[1] + r[3]), None)

    def picture_of(self, w):
        """The program's own icon. It is read once, in a size that stays sharp on an enlarged desktop, too."""
        which = w.app, w.icon
        if which not in self.pictures:
            self.pictures[which] = app_icons.picture("virtual-virtman" if w.own else w.app, w.icon or (app_icons.OWN if w.own else ""), 2 * ICON[1])
        return self.pictures[which]

    def window_at(self, x, y):
        """An icon goes before the windows. It can be dragged like its window."""
        return self.icon_at(x, y) or next((one for one in reversed(self.order()) if (r := self.now(one)) and r[0] <= x < r[0] + r[2] and r[1] <= y < r[1] + r[3]), None)

    # -- the mouse. A click chooses a program and the next one says where it goes, because dragging needs a steady hand and good eyes. Dragging works as well

    def one(self, number):
        return next((one for one in self.windows if one[0].id == number), None)

    def monitor_at(self, x, y):
        return next((k for k, r in self.places.items() if r[0] <= x < r[0] + r[2] and r[1] <= y < r[1] + r[3]), None)

    def choose_it(self, one):
        """one: which program the next click sends, or None. A forgotten choice would send a program away with some later click, so it ends by itself after CHOICE, and with the focus."""
        now = one and one[0].id
        if now == self.picked:
            return
        self.picked = self.taken = now
        self.below = None
        if self.ends:
            GLib.source_remove(self.ends)
        self.ends = GLib.timeout_add_seconds(CHOICE, self._end) if now else 0
        self.queue_draw()
        self.on_choice(one and one[0])

    def _end(self):
        self.ends = 0
        self.choose_it(None)
        return False

    def clicked(self, x, y):
        """The first click chooses a program, by its icon or its window. Then a click on another monitor sends it there, also when a window covers all of that monitor. So another program is only
        chosen instead by its icon. A click anywhere else takes the choice back: on the chosen one itself, on a free place of its own monitor, or beside all monitors."""
        now, icon = self.picked and self.one(self.picked), self.icon_at(x, y)
        if not now:
            self.choose_it(self.window_at(x, y))
        elif icon and icon is not now:
            self.choose_it(icon)
        else:
            goal = None if icon else self.goal_at(now, x, y)
            self.choose_it(None)
            if goal:
                self.on_goal(now[0].id, goal)

    def goal_at(self, one, x, y):
        """Where a click here sends this program: its middle is where the click was. None on its own monitor and beside all of them."""
        key = self.monitor_at(x, y)
        if key is None or key == self.key_now(one):
            return None
        size, at = self.size_on(key, one), self.places[key]
        return Goal(key, programs.snapped(((x - at[0]) / at[2] - size[0] / 2, (y - at[1]) / at[3] - size[1] / 2), size))

    def _press(self, _w, e):
        if e.button == 1 and e.type == Gdk.EventType.DOUBLE_BUTTON_PRESS:
            self.pressed = None                 # the second half of a double click is not another click: it would take back or send what the first half chose
        if e.button == 1 and e.type == Gdk.EventType.BUTTON_PRESS:
            self.grab_focus()
            one, self.pressed = self.window_at(e.x, e.y), (e.x, e.y)
            self.taken = self.picked or one and one[0].id       # a choice stays until the button is up again
            if one:
                x, y, w, h = self.now(one)
                part = tuple(min(max(v, 0.0), 1.0) for v in ((e.x - x) / w, (e.y - y) / h))      # an icon can lie beside its window
                self.hold = [one, part, e.x, e.y, False, (e.x, e.y)]
            self.queue_draw()
        return True

    def _motion(self, _w, e):
        if self.hold:
            self.hold[2:4] = e.x, e.y
            if max(abs(e.x - self.hold[5][0]), abs(e.y - self.hold[5][1])) >= STILL:
                self.hold[4] = True
            self.queue_draw()
        one = self.picked and not (self.hold and self.hold[4]) and not self.icon_at(e.x, e.y) and self.one(self.picked)
        below = self.goal_at(one, e.x, e.y) if one else None
        if below != self.below:
            self.below = below
            self.queue_draw()
        self.hand("grabbing" if self.hold and self.hold[4] else "pointer" if below else "grab" if self.window_at(e.x, e.y) else "default")
        self.over_icon(None if self.hold else self.icon_at(e.x, e.y))
        return True

    def over_icon(self, one):
        """The window whose icon is under the mouse lies on top in the drawing for that long, so that one sees which one it is and where."""
        now = one and one[0].id
        if now != self.hover:
            self.hover = now
            self.queue_draw()

    def aim(self):
        """Where the window in the hand would go: a Goal, or None beside all monitors."""
        one, (px, py), x, y = self.hold[0], *self.hold[1:4]
        p = self.near(x, y)
        if not p:
            return None
        size, at = self.size_on(p.key, one), self.places[p.key]
        return Goal(p.key, programs.snapped(((x - at[0]) / at[2] - px * size[0], (y - at[1]) / at[3] - py * size[1]), size))

    def _release(self, _w, e):
        if e.button != 1 or not self.pressed:
            return True
        at, self.pressed = self.pressed, None
        if self.hold and self.hold[4]:
            one, goal = self.hold[0], self.aim()
            self.hold = None
            self.queue_draw()
            self.choose_it(None)                # the other way was used
            if goal:
                self.on_goal(one[0].id, goal)
        else:
            self.hold = None
            self.clicked(*at)
        return True

    def _lost(self, *_):
        self.hold = self.pressed = None
        self.queue_draw()
        return False

    def _tip(self, _w, x, y, _keyboard, tip):
        one = None if self.hold else self.window_at(x, y)
        if not one:
            return super()._tip(_w, x, y, _keyboard, tip)
        w, more = one[0], []
        if w.title and w.title != w.app:
            more.append(w.title)
        if programs.is_root(w):
            more.append("It has the administrator's rights")
        if w.hidden:
            more.append("It is minimized or on another workspace")
        # In large letters, because it is the one place where a hidden window says what it is
        tip.set_markup(f"<span size='x-large'><b>{GLib.markup_escape_text(w.app)}</b>" + "".join(f"\n{GLib.markup_escape_text(t)}" for t in more) + "</span>")
        if at := next((r for o, r in self.icons() if o is one and self.icon_at(x, y) is one), None):      # a new tip for the next icon, and not the old one beside it
            area = Gdk.Rectangle()
            area.x, area.y, area.width, area.height = (round(v) for v in at)
            tip.set_tip_area(area)
        return True

    def _key(self, _w, e):
        """Esc takes the choice back. With the keyboard alone, the list beside the drawing does the same as clicks."""
        if e.keyval == Gdk.KEY_Escape and self.picked:
            self.choose_it(None)
            return True
        return False

    # -- the picture

    def ink(self):
        """The grid and all other lines have the colour of the desktop's text."""
        return Gdk.RGBA(*self.line_colour, 1)

    def colours(self, p):
        """(ground, outline, words) of a monitor."""
        return (self.accent, look.mix(self.accent, self.line_colour, 0.5), self.accent_text) if p.where is not None else (self.paper, self.accent, self.line_colour)

    def desktop_colours(self):
        """Take the colours of the desktop, light or dark, with its accent colour for the monitors. Only the yellow of what shall move is always the same, because it says something. They are read each
        time: GTK draws anew when the person changes them, so a switch to dark or another accent colour counts at once."""
        style = self.get_style_context()

        def named(name, otherwise):
            found, c = style.lookup_color(name)
            return (c.red, c.green, c.blue) if found else otherwise
        text, base = named("theme_text_color", BLACK), named("theme_base_color", WHITE)
        self.accent = named("theme_selected_bg_color", BLUE)
        self.accent_text = strongest(self.accent, named("theme_selected_fg_color", WHITE))
        self.paper, self.line_colour, self.tile = named("theme_bg_color", base), text, base
        self.tile_away, self.tile_left = look.mix(base, text, 0.25), look.mix(self.accent, base, 0.6)

    def _monitor(self, cr, p, at):
        """In the accent colour where it stands in the room. One without a place in Arrange has only the outline in it. The name is along the lower edge, where windows seldom are."""
        target = self.hold and self.hold[4] and (goal := self.aim()) and goal.key == p.key
        (ground, edge, ink), thick = self.colours(p), 6 if target else 3
        inner = at[0] + thick / 2, at[1] + thick / 2, at[2] - thick, at[3] - thick
        self.box(cr, inner, (*ground, 1), (*edge, 1), thick)
        lines, high = [p.name, *self.texts.get(p.key, ((), None))[0]], self.line()
        room = min(at[3], high * min(2, len(lines)) + 10)
        self.words(cr, (at[0], at[1] + at[3] - room - 2, at[2], room), lines[:2], (*ink, 1))

    def _draw(self, w, cr):
        self.desktop_colours()
        cr.set_source_rgb(*self.paper)
        cr.paint()
        super()._draw(w, cr)
        held = self.hold[0] if self.hold and self.hold[4] else None
        # Three layers, so that no line runs through a name: this program's own large window, then the places that windows leave with the lines from there, then all other windows
        rest = [one for one in self.order() if one is not held]
        for one in rest:
            if one[0].own and one[0].id not in self.goals and (at := self.now(one)):
                self.window(cr, one[0], at, False)
        ways = [(old, at) for one in rest if one[0].id in self.goals and (old := self.spot(one[1], one[2], one[0].app)) and (at := self.now(one))]
        for old, _at in ways:
            self.box(cr, old, (*self.tile_left, 1), (*self.line_colour, 1), 1.5)
        for old, at in ways:
            self.arrow(cr, old, at)
        for one in rest:
            if (one[0].id in self.goals or not one[0].own) and (at := self.now(one)):
                self.window(cr, one[0], at, one[0].id in self.goals)
        for one, at in self.icons():
            self.icon(cr, one[0], at)
        if held:
            goal = self.aim()
            old, at = self.now(held), goal and self.spot(goal.key, (*goal.part, *self.size_on(goal.key, held)), held[0].app)
            if old:
                self.box(cr, old, (*self.paper, 0), (*self.line_colour, 1), 1.5)
            if at:                              # where it will be, so that nobody has to aim well
                self.box(cr, at, (*MOVES, 0.4), (*BLACK, 1), 2)
            wide, high = (at or old or (0, 0, *SMALL))[2:]
            self.window(cr, held[0], (self.hold[2] - wide * self.hold[1][0], self.hold[3] - high * self.hold[1][1], wide, high), True)
        elif self.picked and (one := self.one(self.picked)):
            # A broad yellow frame with black edges around the chosen program's icon and window, and around the monitor under the mouse. Yellow is the colour of what shall move
            for r in [r for other, r in self.icons() if other is one] + [self.now(one), self.below and self.places.get(self.below.key)]:
                for thick, colour in ((10, BLACK), (6, MOVES)) if r else ():
                    self.box(cr, (r[0] + 4, r[1] + 4, r[2] - 8, r[3] - 8), (*colour, 0), (*colour, 1), thick)
            if self.below and (at := self.spot(self.below.key, (*self.below.part, *self.size_on(self.below.key, one)), one[0].app)):      # where a click puts it, as during a drag
                self.box(cr, at, (*MOVES, 0.6), (*BLACK, 1), 2)
                self.words(cr, at, [one[0].app], (*BLACK, 1))
        return False

    def window(self, cr, w, at, moves):
        """One program, always with a solid line in the colour of the text: on the desktop's ground for text, yellow when it shall move, and greyer when it is minimized or on another workspace."""
        self.box(cr, (at[0] + 2, at[1] + 2, at[2] - 4, at[3] - 4), (*(MOVES if moves else self.tile_away if w.hidden else self.tile), 1), (*self.line_colour, 1), 4 if w.id == self.taken else 2.5)
        self.words(cr, at, [w.app, w.title if w.title != w.app else ""], (*(BLACK if moves else self.line_colour), 1))       # yellow is light on every desktop

    def icon(self, cr, w, at):
        """A program's icon on a tile in the colour of its window, because an icon can have any colour, and so has the monitor. The chosen one has a thick line around it."""
        x, y, size, _high = at
        self.box(cr, at, (*(MOVES if w.id in self.goals else self.tile_away if w.hidden else self.tile), 1), (*self.line_colour, 1), 4 if w.id in (self.taken, self.hover) else 1)
        if shot := self.picture_of(w):
            k = (size - 8) / max(shot.get_width(), shot.get_height())
            cr.save()
            cr.translate(x + (size - shot.get_width() * k) / 2, y + (size - shot.get_height() * k) / 2)
            cr.scale(k, k)
            Gdk.cairo_set_source_pixbuf(cr, shot, 0, 0)
            cr.paint_with_alpha(0.55 if w.hidden else 1)
            cr.restore()
        if programs.is_root(w):                 # a terminal for root often has the same icon as the person's own. A bar with a word, and not only a colour
            mark = self.create_pango_layout("root")
            font = self.get_pango_context().get_font_description().copy()
            font.set_absolute_size(size * 0.28 * Pango.SCALE)
            font.set_weight(Pango.Weight.BOLD)
            mark.set_font_description(font)
            wide, high = mark.get_pixel_size()
            cr.set_source_rgb(*ROOT)
            cr.rectangle(x + 1, y + size - high - 1, size - 2, high)
            cr.fill()
            cr.set_source_rgb(*WHITE)
            cr.move_to(x + (size - wide) / 2, y + size - high - 1)
            PangoCairo.show_layout(cr, mark)

    def arrow(self, cr, a, b):
        """A line from the middle of one place to the middle of the other. The window at its end is drawn over it."""
        cr.set_source_rgb(*self.line_colour)
        cr.set_line_width(2)
        cr.set_dash([])
        cr.move_to(a[0] + a[2] / 2, a[1] + a[3] / 2)
        cr.line_to(b[0] + b[2] / 2, b[1] + b[3] / 2)
        cr.stroke()


def one_of(name, ways, now, chosen):
    """[what they are about, unless a heading says it, a button for each way], of which one button is always pressed. ways: [(what it stands for, its text, its tip)]. chosen(what): another one was pressed.
    The buttons stand apart from each other, like those below a VM's screen."""
    out, first = [label(name)] if name else [], None
    for what, text, tip in ways:
        b = Gtk.RadioButton.new_with_label_from_widget(first, text)
        b.set_mode(False)                       # looks like a button, without the round mark
        b.set_tooltip_text(tip)
        b.set_active(what == now)
        shows_state(b)
        b.connect("toggled", lambda b, what=what: b.get_active() and chosen(what))
        first = first or b
        out.append(b)
    return out


class ProgramsPages:
    """The person's side of it. The drawing has the whole window, like the sound graph: the lists beside it go when this page opens, and come back with the next page."""

    programs_started = ()                       # [((server, computer), start_program.Awaited)]: what Browse… started and where it goes
    programs_lists = False                      # whether the lists were hidden for this page and have to come back

    def programs_alone(self):
        """Hide the lists. This comes after the page before has gone, because that one may just have brought them back."""
        if self.menu_toggle.get_active():
            self.programs_lists = True
            self.menu_toggle.set_active(False)

    def programs_left(self):
        """The page closed, or a live screen took its place. F9 may have brought the lists back already."""
        if self.current in ("programs", "far") or not self.programs_lists:      # it only opened anew, or the other Move screen came
            return
        self.programs_lists = False
        if self.sound_page():                   # that one hides them as well, and brings them back when it closes
            self.sound_lists = True
        else:
            self.menu_toggle.set_active(True)

    def programs_why(self, m):
        """Why nothing can go to this monitor now, or "". m: one of wall.pieces()."""
        if m.mine or (m.owner, m.number) in self.desk_extras().values():
            return ""
        if far.is_far(m.owner):
            return self.far_why(m.owner) if m.number is None else ""
        v = self.vm(gpu.URI, m.owner) if m.owner else None
        if not v:
            return f"{m.name} is at a graphics card that no VM has now, so nothing can show there."
        if self.far_meshed(m.owner):            # its monitors are known, see wall_guests(), but its helper takes programs only over the other line
            return f"{v['name']} uses MeshCentral now, so programs go there from the Mesh screen. Remove beside {v['name']} there brings its monitors back to this one."
        if m.number is None:
            return self.card_why(m.owner, m.key) or f"{m.name} belongs to {v['name']}, which doesn't answer now. It has to run, with virtual-virtman's helper in it."
        return ""

    def programs_unlinked(self, m):
        """Whether only the private network is missing for this VM's monitor, which virtual-virtman can make itself. That is so when the helper came from the CD."""
        if far.is_far(m.owner):
            return False
        v = self.vm(gpu.URI, m.owner) if m.owner else None
        known = self.wall_addresses.get(m.owner)        # None: libvirt wasn't asked yet, so nothing is known
        return bool(v and v["state"] == "running" and m.number is None and known and not known[1])

    def programs_slow(self, m):
        """What to know about this VM's monitor before a film goes there, or "". It is only said about a monitor that was chosen, and it stops nothing."""
        if m.mine or not m.owner:
            return ""
        if far.is_far(m.owner):
            return self.far_slow(m.owner)
        try:
            link = gpu.slow_link(self.hosts[gpu.URI].xml(m.owner))
        except (KeyError, core.HostError, core.libvirt.libvirtError):
            return ""                           # it can be shown without this
        return f"{m.name} is fine for most programs, but slow for films: {self.vm(gpu.URI, m.owner)['name']} has a simulated {link[1]} on the private network. How to change that is under {WARNINGS}." if link else ""

    about_vms = {}                              # {uuid: (its system, its address on the private network)}. Replaced, never changed
    about_asked = {}                            # {uuid: when libvirt was asked for that}

    def programs_about(self, uuid):
        """("windows" or "linux", the VM's address on the private network), or ("", "") while nobody knows. Asked for every second while Move Programs is on, so libvirt is asked in the background:
        while it starts a VM it doesn't answer, and the window stood still each time. Both hardly ever change, so what was found before serves until the next answer."""
        if time.monotonic() - self.about_asked.get(uuid, -100) > 20:
            self.about_asked = {**self.about_asked, uuid: time.monotonic()}

            def ask():
                return guest.likely_system(self.hosts[gpu.URI].dom(uuid)), self.in_vm_address(uuid)

            def told(found):
                self.about_vms = {**self.about_vms, uuid: found}
            self.bg(ask, told, failed=lambda _e: None)      # the VM is gone, or libvirt is. The next time can work
        return self.about_vms.get(uuid, ("", ""))

    def no_real_windows(self, uuid):
        """Whether the person chose real windows and this VM can't show them, because an older helper runs in it. The part of the helper that shows the programs has said what it can when
        it called, and that is the very thing that decides in lend.Loan._programs(). Its version is only asked for when it hasn't called: that answer comes later, or not at all."""
        if far.is_far(uuid):                    # its helper came from here, so it is new enough
            return False
        system, address = self.programs_about(uuid)
        there = self.lender and self.lender.guests.get(address)
        have, sure = self.helper_in(uuid)
        first = WINDOWS_FROM.get(system)        # None as long as nobody knows, and then nothing is said yet
        lacks = not there.can & lend.CAN_WINDOWS if there else sure and first and have < first
        return bool(lacks and self.cfg["desk_windows"] and first)

    def programs_lack(self, pieces):
        """What to say after programs were moved to these monitors, one text for each VM that shows no real windows. pieces: of wall.pieces(). A monitor's key is its model and serial number, so
        only owner says which VM has it. This computer's own monitors have none, and a VM can be gone by now."""
        return [self.programs_old(u) for u in sorted({m.owner for m in pieces if m.owner}) if self.vm(gpu.URI, u) and self.no_real_windows(u)]

    def programs_seen(self, uuids, then):
        """After programs went to these VMs: can anybody see them there? A lock screen covers them, and a VM whose mouse nobody moves locks itself after some minutes. then(text) is called only when
        there is something to say. What the VMs answer goes into the log in any case, for the Debug report."""
        names = {u: self.vm(gpu.URI, u)["name"] for u in sorted(set(uuids)) if not far.is_far(u) and self.vm(gpu.URI, u)}

        def look():
            out = {}
            for uuid, name in names.items():
                try:
                    out[name] = virtual_screen.unseen(self.hosts[gpu.URI].dom(uuid))
                except Exception as e:              # no guest agent, or a VM that is going down. The move itself went well, so this is no error
                    log.info("Move Programs: %s can't say what its screen shows: %s", name, e)
                    out[name] = None
            return out

        def told(found):
            log.info("Move Programs: what can be seen on the VMs' screens: %s", "; ".join(f"{name}: {UNSEEN.get(why, why) or 'the desktop'}" if why is not None else f"{name}: not known"
                                                                                          for name, why in found.items()))
            if text := " ".join(f"{name}: {UNSEEN[why]}" for name, why in found.items() if why):
                then(text)
        if names:
            self.bg(look, told, failed=lambda e: log.info("Move Programs: the VMs' screens were not looked at: %s", e))

    def programs_old(self, uuid):
        """What to say about a VM whose helper can't show the real windows that the person chose, or "". Nothing else about an older helper is said: it works, and being asked for a new one after
        every version made people install it again and again. What is used and needs a newer one says so itself."""
        if far.is_far(uuid):
            return ""
        have, sure = self.helper_in(uuid)
        if not self.no_real_windows(uuid):
            return ""
        self.ask_version(uuid)                  # again and again while it is too old, so that the line goes once the new one runs
        first = WINDOWS_FROM[self.programs_about(uuid)[0]]
        return (f"{self.vm(gpu.URI, uuid)['name']} shows no real windows yet: its helper is too old{f', {dotted(have)}' if sure and have else ''}, and they need {dotted(first)} or newer. "
                f"Until then, its programs are one picture in front of the desktop. {ADD_HELPER} puts it in.")

    def programs_vms(self):
        """(uuid, …) of the VMs that take part in Move Programs: those with programs of this computer on a monitor, and those that something was dragged to. When there are none yet, all whose
        monitors could be used. For the warnings, see warned_vms()."""
        shown = {u for u, _n in self.desk_extras().values()} | self.programs_aimed
        return tuple(sorted((u for u in shown or self.programs_ready if not far.is_far(u) and self.vm(gpu.URI, u)), key=lambda u: self.vm(gpu.URI, u)["name"]))

    programs_aimed = programs_ready = frozenset()       # the VMs that something was dragged to, and those with a monitor that can be used, as the page drew them last

    def programs_monitor(self, m, told=False):
        """Make sure that this monitor belongs to this computer's desktop, or will in a moment. Returns why not, or "". told: the person has agreed to it already."""
        if why := self.programs_why(m):
            return why
        if m.mine:
            return ""
        # Before anything else, and also for a monitor that this desktop has already: one that was taken on the VM's page was taken as a whole, and kept this computer's wallpaper
        self.lent_around.add((m.owner, m.number))
        if self.lent.get((m.owner, m.number), (None, None))[0] == DESK:
            return ""
        guest = self.lender and self.lender.guests.get(self.in_vm_address(m.owner))
        if not guest or m.number >= len(guest.monitors):
            return f"The helper in {self.vm(gpu.URI, m.owner)['name']} doesn't answer now, so nothing can show on {m.name}."
        if self.lend_now(m.owner, self.vm(gpu.URI, m.owner)["name"], m.number, guest.monitors[m.number], DESK, again=True, told=told):
            return ""
        return self.lent_over.get((m.owner, m.number)) or f"{m.name} stays as it is."

    def programs_drag(self):
        """What to know about the chosen way of dragging, or ""."""
        way = self.cfg["desk_drag"]
        if way == drag.LIVE:
            return ""
        out = []
        old = sorted({v["name"] for u, _n in self.lent if (v := self.vm(gpu.URI, u)) and (g := self.lender.guests.get(self.in_vm_address(u))) and not (g.can & lend.CAN_MOVE and g.can & lend.CAN_PIECES)})
        if old:
            out.append(f"The helper in {', '.join(old)} is too old for it, so windows stay live there. Press {ADD_HELPER} on the VM's page.")
        return " ".join(out)

    def programs_behind(self, have):
        """What doesn't work until the next sign-in, because GNOME still runs the part of virtual-virtman from before an update, or "". have: what that part offers, see programs.offers(),
        or None while it isn't known. Only what is chosen counts."""
        if have is None:
            return ""
        lacks = [text for key, on, text in (("Drag", self.cfg["desk_drag"] != drag.LIVE, "frozen and Frame only don't work properly"),
                                            ("Away", self.cfg["desk_new"] != "", "new windows can't be kept off the VMs' monitors"),
                                            ("Covers", self.cfg["desk_front"] == "", "the VMs' windows can't come in front of the programs"),
                                            ("Keys", self.cfg["desk_keys"] == "" and self.cfg["desk_around"], "Alt+Tab and the like can't go to the VMs"),
                                            ("Snap", self.cfg["desk_windows"], "the programs have no real windows in the VMs"),
                                            ("Hold", True, "this computer's screens can't keep from flashing when VMs' monitors open or close"),
                                            ("Kept", True, "the window in front can vanish behind another one for a second then")) if on and key not in have]
        return f"Until then: {', and '.join(lacks)}." if lacks else ""

    def programs_around(self):
        """What is different on the VMs' monitors from how it should be, or "": the VM's own desktop with only the programs over it. The page shows it for as long as it is so."""
        taken = [(self.vm(gpu.URI, uuid)["name"], loan) for (uuid, n), (what, loan) in self.lent.items() if what == DESK and loan.on and (uuid, n) in self.lent_around]
        if not self.cfg["desk_around"]:         # the person wants it so, and the button VM desktop shows that
            return ""
        out = []
        for name, loan in taken:
            if loan.source and loan.source.older:
                return "The VMs' desktops are hidden until you sign out of Ubuntu and in again once."
            if loan.source and loan.source.refused:
                out.append(f"No program can be seen on the monitor of {name} now, because GNOME doesn't say where the windows are: {loan.source.refused}. virtual-virtman goes on asking.")
            if not loan.guest.can & lend.CAN_CUT:
                out.append(f"{name} has an older helper, so its desktop is hidden. Press {ADD_HELPER} on the VM's page.")
        return " ".join(sorted(set(out)))

    def page_moveit(self):
        """Under Settings: how Move Programs behaves. These buttons stood below its drawing, where hardly any of them is needed while programs are moved. Each one counts at once and is kept,
        also for monitors that show programs already, so there is no button Save."""
        p = Page("MoveIt", "How Move Programs behaves. Each button counts at once. Rest the mouse on one to read what it does.")
        first_click.guard(p)
        same, state = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL), {"offers": None, "gone": False, "stale": False}
        p.connect("destroy", lambda _w: state.update(gone=True))

        def line(*widgets):
            """A row of buttons, all as wide as the widest one, so that they stand in columns. What doesn't fit goes to one more line."""
            for w in widgets:
                same.add_widget(w)
            out = row(*widgets, spacing=4)
            out.get_style_context().add_class("below-drawing")
            return out

        def chosen(name, key, value, words):
            """Keep it. The log has it, because it changes what is seen in the VMs."""
            self.cfg[key] = value
            self.save()
            log.info("Move Programs: %s is %s now", name, words)
            notes()

        def switch(key, text, on, off, does, otherwise):
            """One of SWITCHES as a button."""
            b = shows_state(Gtk.ToggleButton(label=text, active=self.cfg[key] == on, tooltip_text=f"{does}.\n\nWhen it is off, {otherwise}."))
            b.connect("toggled", lambda b: chosen(text, key, on if b.get_active() else off, "on" if b.get_active() else "off"))
            return b

        def notes():
            """What is missing for the choices of now. Each line is only there while it has something to say."""
            if state["gone"]:
                return
            way, guests = self.cfg["desk_way"], list(self.lender.guests.values()) if self.lender else []
            missing = jpeg.way_note(way, [g.can & (lend.CAN_RFX if way == "rdp" else lend.CAN_JPEG) for g in guests]).removeprefix(jpeg.way_note(way, [], True, True)).strip()
            behind = self.programs_behind(state["offers"])
            for w, text in ((way_note, missing), (drag_note, self.programs_drag() if self.lender else ""), (old_note, OLD_PART if behind else "")):
                w.set_text(text)
                w.set_visible(bool(text))
            old_note.set_tooltip_text(behind)
        way_note, drag_note, old_note = (label("", no_show_all=True) for _n in range(3))
        p.add_row(old_note)
        by = {one[0]: switch(*one) for one in SWITCHES}
        p.add_row(line(*(by[k] for k in ("desk_around", "desk_keys", "desk_new", "desk_input", "desk_front", "desk_windows", "desk_card"))))
        way_now = self.cfg["desk_way"] if self.cfg["desk_way"] in jpeg.SHORT else ""
        p.heading("Pictures")
        p.add_row(line(*one_of("", [(way, jpeg.SHORT[way], f"{text}. {jpeg.way_note(way, [], True, True)}") for way, text in jpeg.WAYS], way_now,
                               lambda way: chosen("Pictures", "desk_way", way, jpeg.SHORT[way]))))
        p.add_row(way_note)
        p.heading("Dragging")
        p.add_row(line(*one_of("", drag.WAYS, self.cfg["desk_drag"], lambda way: chosen("Dragging", "desk_drag", way, way or "live"))))
        p.add_row(drag_note)
        # The button in the corner of this computer's own monitors. It is no part of Move Programs, but the same kind of thing: it is about windows, and a VM's monitor with programs has it as well
        p.heading("This computer's windows")
        depth_note = label("", no_show_all=True)
        depth = shows_state(Gtk.ToggleButton(label="AmigaGadget", tooltip_text="The front/back button: a small button in the upper right corner of each monitor, as the Amiga had one. Each click brings the next window there to the "
                                                                                     "front.\n\nWhen it is off, nothing of it is there."))
        more = button("Its settings", lambda: self.bg(depth_gadget.settings, failed=lambda _e: depth_said(programs.SIGN_IN, True)), tip="Where the button is and how large")

        def depth_said(how, on):
            """What GNOME answers, in words."""
            if state["gone"]:
                return
            text = ("This works only in the GNOME desktop." if how == programs.OTHER else "Sign out of Ubuntu and in again once. Then the button is there." if on and how != programs.READY else
                    "A new version of AmigaGadget is there. Sign out of Ubuntu and in again once, and GNOME uses it. Its settings open only then." if on and state["stale"] else "")
            depth_note.set_text(text)
            depth_note.set_visible(bool(text))

        def depth_pressed(b):
            on = b.get_active()
            self.bg(lambda: depth_gadget.switch(on), lambda how: depth_said(how, on), "AmigaGadget")

        def depth_seen(found):
            """The button shows what is so in GNOME, and counts only from then on: showing it must not turn anything on."""
            there, on, how, state["stale"] = found
            if state["gone"]:
                return
            depth.set_active(on)
            if there:
                depth.connect("toggled", depth_pressed)
            else:                               # nothing to turn on here. A press says why
                depth.connect("toggled", lambda b: b.get_active() and (b.set_active(False), depth_said(programs.OTHER, False)))
            depth_said(how if there else programs.READY, on)
        p.add_row(line(depth, more))
        p.add_row(depth_note)
        self.bg(lambda: (there := depth_gadget.there(), there and depth_gadget.is_on(), programs.how(depth_gadget.NAME) if there else programs.OTHER, there and depth_gadget.stale()), depth_seen, failed=lambda _e: None)
        # Here, too, because what one of these buttons does has to be tried out, and a report shouldn't need another page
        report, copy = self.report_buttons(self.programs_vms, programs_report.gather)
        p.heading("Testing")
        p.add_row(line(copy, report, button("Speed test", lambda: self.go("speed"), tip="How fast the ways for pictures are here, step by step, beside a premium computer")))
        notes()

        def offers():
            """What GNOME's part offers, or None when it can't be asked: without GNOME there is nothing to sign out for. Move Programs says what is missing then."""
            try:
                return programs.offers()
            except GLib.Error:
                return None
        self.bg(offers, lambda have: (state.update(offers=have), notes()), failed=lambda _e: None)
        return p

    def page_programs(self, mesh=False, only=None):
        """It follows what happens outside of it: windows, monitors and VMs. What the person has dragged stays until it is carried out or put back.

        mesh: the Move screen of the MeshCentral computers, see far_pages.page_far(). It is this same page with other monitors and a switch of its own, so that both look and work alike and a change
        here counts for both. What only concerns VMs isn't on it, and a click is enough there to choose a program and its monitor.

        only: (server, computer), for the Move screen below the screen of one Mesh computer, see SessionPages.session_icons(). It has this computer's monitors and those of that one, and fewer buttons,
        because there is little room."""
        def far_switch():
            """Whether the button Move is the one for the MeshCentral computers. Below the screen of a VM of this computer it is the VMs' one, because programs go there over the VM's own line: that is
            quicker, and the mouse goes on reaching the VM. It is asked each time, as the computer says which hardware it has only after the page is there."""
            return mesh and not (only and self.far_normal(only[1]))

        def opened():
            return self.far_is_open() if far_switch() else self.is_open()

        def wanted():
            return self.far_is_open() if far_switch() else self.open_wanted()

        def set_open(on):
            (self.far_set_open if far_switch() else self.set_open)(on)

        def monitors():
            """What the drawing shows, as wall.Piece."""
            if not mesh:
                return self.wall_pieces()
            own, uuid = self.wall_pieces(), only and self.far_normal(only[1])
            its = [m for m in own if m.owner == uuid and not m.mine] if uuid else self.far_pieces(only)
            return far_desk.beside([m for m in own if m.mine], its)
        p = Page(TITLE)
        first_click.guard(p)
        if in_vm.SHOWN_IN:
            p.add_row(label("Move programs in the first virtual-virtman window, on the computer itself."))
            return p
        self.start_lending()                    # the helpers in the VMs tell which monitors are at their cards
        state = {"goals": {}, "windows": [], "found": [], "how": None, "busy": False, "looks": False, "rows": None, "gone": False, "joining": False, "fresh": set()}       # fresh: the ids in goals that no move has taken up yet
        # No heading and narrow edges, so that the drawing gets the room
        p.box.set_property("margin", 8)
        p.box.set_spacing(8)
        heading = p.box.get_children()[0]
        heading.set_no_show_all(True)
        heading.hide()
        # The switch for all of this. open_wanted() and not is_open(): before its first use nothing opens by itself, so the button must not say that it is on
        go = shows_state(Gtk.ToggleButton(label="Move", active=wanted(), tooltip_text=MESH_TIP if mesh else MOVE_TIP))
        # On the same place on both screens, and its colour says which one this is
        other = shows_state(Gtk.ToggleButton(label="Mesh", active=mesh, tooltip_text="Back to the screen with your VMs' monitors" if mesh else
                                             "Your programs as windows on the computers of your MeshCentral servers. They have a Move screen of their own"))
        other.connect("toggled", lambda _b: GLib.idle_add(lambda: self.go("programs" if mesh else "far") and False))      # not while the button still handles the click, because it goes with the page
        if only:
            other = button("All computers", lambda: GLib.idle_add(lambda: self.go("far") and False), tip="The Move screen with all your Mesh computers")
        fix = button("Turn it on", lambda: turned_on(), "suggested-action")
        fix.set_no_show_all(True)
        by_list = shows_state(Gtk.ToggleButton(label="List", tooltip_text="Every program with the monitor that it is on. The same can be done there without dragging"))
        if mesh:
            from . import far_desk              # it is made from ProgramDesk, so it can't be known before this file is
        browse = button("Browse…", lambda: GLib.idle_add(lambda: start_one() and False), tip="Choose a program that isn't open yet, or a file. It starts on this computer and goes to the other one by itself")
        desk = (far_desk.MeshDesk if mesh else ProgramDesk)(lambda i, goal: aimed(i, goal), lambda w: tell(f"{w.app}: click the monitor where it shall go. Click the program again, or press Esc, to leave it." if w else ""))
        if only:
            desk.high_for = lambda _width: LOW  # the client's screen above it comes first. All height that is left goes to the drawing anyway
        # The whole report is too long for a chat, and a file has to be dragged there. This one is only pasted
        report, copy = self.report_buttons(self.programs_vms, programs_report.gather)
        arrange = button("Arrange", lambda: self.go("wall"), tip="Where your monitors stand")
        undo = button("Reset", lambda: reset(), tip="Forget what was chosen in the drawing. No window moves" if mesh else "Forget what was dragged in the drawing. No window moves")
        speed = button("Speed test", lambda: self.go("speed"), tip="How fast the ways for pictures are here, step by step, beside a premium computer")
        lists = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=BETWEEN)
        beside = Scroll(hscrollbar_policy=Gtk.PolicyType.NEVER, width_request=340)      # only when it is wanted, because it takes room from the drawing
        beside.add(lists)
        beside.set_no_show_all(True)
        by_list.connect("toggled", lambda b: (lists.show_all(), beside.get_child().show(), beside.set_visible(b.get_active())))
        def show(w, text):
            """A line that is only there while it has something to say."""
            w.set_text(text)
            w.set_visible(bool(text))

        def way_chosen(way):
            self.cfg.update(desk_way=way)
            self.save()
            show(films_note, way_said())

        def way_said():
            """What is missing for the chosen way, or "". What the way is like stands in the tip of its button."""
            way = self.cfg["desk_way"]
            return jpeg.way_note(way, [g.can & (lend.CAN_RFX if way == "rdp" else lend.CAN_JPEG) for g in list(self.lender.guests.values())] if self.lender else []).removeprefix(jpeg.way_note(way, [], True, True)).strip()

        def drag_chosen(way):
            self.cfg.update(desk_drag=way)
            self.save()
            tell(self.programs_drag())
            drag_said()

        def drag_said():
            """Right below the buttons for as long as it is true, because somebody who is told only once easily misses it. Live doesn't need the new part."""
            lacks = self.programs_behind(state.get("offers"))
            drag_note.set_text(OLD_PART)
            drag_note.set_tooltip_text(lacks)
            drag_note.set_visible(bool(lacks))
        way_now = self.cfg["desk_way"] if self.cfg["desk_way"] in jpeg.SHORT else ""
        drag_note = p.add_row(label(""))
        drag_note.set_no_show_all(True)
        around_note = p.add_row(label(""))
        around_note.set_no_show_all(True)

        def around_said():
            """Why something else than the programs covers a VM's desktop. It was only said after a move, so nobody knew it when windows were dragged with GNOME."""
            why = self.programs_around()
            if why != around_note.get_text():
                around_note.set_text(why)
            around_note.set_visible(bool(why))
        # The VMs with an older helper, each with the button that changes it. Above the drawing: below it, nobody saw it
        olds = p.add_row(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=BETWEEN))
        # Move stays off until it is pressed again, also after a new start, and only its colour said so. The person searched for a fault in the VMs for twenty minutes
        off_note = p.add_row(label("", "caution", no_show_all=True))

        def off_said():
            """Below the screen of one Mesh computer there is no room for it, and Browse… turns Move on by itself there."""
            show(off_note, "" if only or wanted() else f"Move is off, so no program goes to {'these computers' if mesh else 'a VM'}. Press Move to turn it on.")
        both = p.add_row(Gtk.Box(spacing=8), True)
        both.pack_start(desk, True, True, 0)
        both.pack_start(beside, False, False, 0)

        def switch(key, text, on, off, does, otherwise):
            """One of SWITCHES as a button. It counts at once, also for monitors that are lent already, and the log has it, because it changes what is seen in the VMs."""
            b = shows_state(Gtk.ToggleButton(label=text, active=self.cfg[key] == on, tooltip_text=f"{does}.\n\nWhen it is off, {otherwise}."))

            def turned(_b):
                self.cfg.update({key: on if b.get_active() else off})
                self.save()
                log.info("Move Programs: %s is %s now", text, "on" if b.get_active() else "off")
                drag_said()
                around_said()
            b.connect("toggled", turned)
            return b
        films_note = label("", no_show_all=True)
        show(films_note, way_said())
        # Below the drawing, in rows, as the buttons below a VM's screen are, and in the order of their importance. All are as wide as the widest one, so that they stand in columns
        same = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)

        def line(*widgets):
            """A row of them. What doesn't fit goes to one more line."""
            for w in widgets if not only else ():       # below a screen they stand in one line, which equal widths would make too long
                same.add_widget(w)
            out = row(*widgets, spacing=4)
            out.get_style_context().add_class("below-drawing")
            return out
        p.add_row(line(go, browse, fix, undo, by_list, other, copy, report) if only else line(go, other, fix, undo, by_list) if mesh else line(go, other, fix, arrange, undo))         # what one does every time
        *often, by_card, separate = (switch(*one) for one in SWITCHES)      # the last two are hardly ever changed, so they stand in the last row
        if not mesh:
            p.add_row(line(*often))             # how it behaves
        if not only:
            p.add_row(line(copy, report, self.advice.door()))               # when something is wrong: right here, because the report should be made while the fault can still be seen
        p.warns = True                          # so the line below the page doesn't need the button Messages, see AdvicePages.place_warnings()
        # What was done, and what is in the way. After the buttons that matter, so that they keep their place when the text gets longer
        # It always has its line. Otherwise the drawing would change its size between the first click and the second one, and the monitor would move away under the mouse
        said = p.add_row(label(""))
        if mesh:
            uses = p.add_row(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=BETWEEN))       # the windows that are there now, each with what may be done with it
            self.far_below(p, only)
        # What is seldom used. The Mesh screen goes by the same settings, which are under Settings, MoveIt, too
        rare = Page("") if mesh else p
        rare.add_row(line(*one_of("Pictures:", [(way, jpeg.SHORT[way], f"{text}. {jpeg.way_note(way, [], True, True)}") for way, text in jpeg.WAYS], way_now, way_chosen)))
        rare.add_row(films_note)
        rare.add_row(line(*one_of("Dragging:", drag.WAYS, self.cfg["desk_drag"], drag_chosen)))
        name = Gtk.Entry(placeholder_text="Name", width_chars=12)
        name.connect("activate", lambda _e: store())
        kept_row = rare.add_row(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=BETWEEN))
        # Answers from the background can come after the page has closed. Its buttons are gone by then, so everything that draws asks for this first. Moving programs goes on all the same
        desk.connect("destroy", lambda _w: (state.update(gone=True), self.programs_left()))
        p.after_show = [self.programs_alone]

        def name_of(key):
            m = next((m for m in state["found"] if m.key == key), None)
            v = m and m.owner and self.vm(gpu.URI, m.owner)
            return v["name"] if v and far.is_far(m.owner) else (m.name + (f" ({v['name']})" if v else "")) if m else "a monitor that is gone"

        def texts():
            """What stands on each monitor besides its name: whose it is, and what it shows now."""
            out = {}
            for m in state["found"]:
                v = self.vm(gpu.URI, m.owner) if m.owner else None
                shows = self.lent.get((m.owner, m.number), (None, None))[0]
                out[m.key] = ("this computer" if m.mine else self.far_through(m.owner) + ("" if m.number is not None else ", can't be reached now") if far.is_far(m.owner) else f"VM {v['name'] if v else 'a VM'}" + ("" if m.number is not None else ", can't be reached now") + (", part of this desktop" if shows == DESK else ""),), None
            return out

        def heard(got):
            """The windows and monitors as GNOME has them, brought to the monitors of the drawing."""
            state["looks"] = False
            if state["gone"]:
                return
            drag_said()
            found, screens = got
            extras = {name: next((m.key for m in state["found"] if (m.owner, m.number) == at), None) for name, at in self.desk_extras().items()}
            keys = {**{m.mine: m.key for m in state["found"] if m.mine}, **extras}
            state["windows"] = [(w, keys[on], programs.part_of(w.at, screens[on])) for w in found if (on := programs.screen_of(w.at, screens) or next(iter(screens), None)) and keys.get(on)]
            started(found)
            there = {w.id for w, _k, _p in state["windows"]}
            state["goals"] = {i: g for i, g in state["goals"].items() if i in there}        # it was closed meanwhile
            draw()

        def draw():
            if state["gone"]:
                return
            desk.fill(state["found"], texts(), state["windows"], state["goals"])
            monitors = tuple((m.key, name_of(m.key)) for m in state["found"])
            aims = {g.key for g in state["goals"].values()}
            vms = frozenset(m.owner for m in state["found"] if m.owner and not m.mine and m.key in aims), frozenset(m.owner for m in state["found"] if m.owner and not m.mine and m.number is not None)
            if vms != (self.programs_aimed, self.programs_ready):       # the button Messages has the colour of what is said about these
                self.programs_aimed, self.programs_ready = vms
                self.show_advice()
            now = monitors, tuple((w.id, w.app, w.title, key) for w, key, _p in state["windows"]), tuple(sorted((i, g.key) for i, g in state["goals"].items()))
            if now != state["rows"]:
                state["rows"] = now
                fill_lists(monitors)

        def fill_lists(monitors):
            """The same without dragging: one line for each window, with the monitor that it is on or goes to."""
            for w in lists.get_children():
                w.destroy()
            for one in sorted(state["windows"], key=lambda one: (one[0].app.lower(), one[0].title)):
                w, key, _part = one
                pick = Gtk.ComboBoxText()
                for k, name in monitors:
                    pick.append(k, name)
                goal = state["goals"].get(w.id)
                pick.set_active_id(goal.key if goal else key)
                pick.connect("changed", lambda c, one=one: chosen(one, c.get_active_id()))
                name = label(w.app + (f":  {w.title}" if w.title and w.title != w.app else ""))
                name.get_style_context().add_class("private")       # titles hold names of files and web pages, and are in no report
                pick.set_halign(Gtk.Align.START)
                one_of = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                one_of.pack_start(name, False, False, 0)
                one_of.pack_start(pick, False, False, 0)
                lists.pack_start(one_of, False, False, 0)
            lists.show_all()

        def start_one():
            """Browse… was pressed: choose a program, start it, and wait for its window, see started()."""
            m = next((m for m in state["found"] if not m.mine), None)
            name = name_of(m.key) if m else ""
            if not m:                           # there is no helper yet. It asks before it installs one, and says how it went in the line of this computer
                self.far_connect(*only)
                return
            if why := self.programs_why(m):
                tell(why)
                return
            what = start_program.choose(self, name)
            if not what:
                return

            def go_on(got):
                try:
                    name, key = start_program.start(what)
                except (GLib.Error, OSError, AttributeError) as e:      # the last one: no program is there for this kind of file
                    log.info("Move Programs: nothing was started: %s", e)
                    self.message("It did not start", "This computer has no program for that kind of file." if isinstance(e, AttributeError) else str(e))
                    return
                log.info("Move Programs: %s was started for %s", key or name or what, only[1])
                self.programs_started = [*self.programs_started, (only, start_program.Awaited(name, key, [w.id for w in got[0]], time.monotonic()))]
                tell(f"{name or 'The program'} is starting…")
                if not go.get_active():         # whoever starts a program for that computer wants it there
                    go.set_active(True)
            self.bg(programs.look, go_on, failed=failed)

        def started(found):
            """A window of a program that Browse… started goes to the other computer. This is kept outside of the page, so it goes on when the person comes back to it in time."""
            if not only or not self.programs_started:
                return
            goal, now = next((m for m in state["found"] if not m.mine and m.number is not None), None), time.monotonic()
            for which, one in self.programs_started:
                if which == only and goal and (i := one.find(found, now)):
                    if this := next((x for x in state["windows"] if x[0].id == i), None):
                        tell("")
                        chosen(this, goal.key)
                elif one.over(now) and not one.sent:
                    tell(f"No window of {one.name or 'that program'} came up, so nothing was sent.")
            self.programs_started = [x for x in self.programs_started if not x[1].over(now)]

        def chosen(one, key):
            w, now, part = one
            if key == now:
                state["goals"].pop(w.id, None)
            elif key:
                state["goals"][w.id] = Goal(key, programs.snapped(part[:2], desk.size_on(key, one)))
                at_once(w.id)
            GLib.idle_add(lambda: draw() and False)     # not while the list still handles the click, because it is made anew

        # -- places with a name: one press puts the programs where they were then

        def kept():
            got = self.cfg["program_places"]
            return got if isinstance(got, dict) else {}

        def fill_kept():
            for one in (*(() if mesh else (by_list,)), speed, by_card, separate, name):  # these stay, with what is typed in there. On the Mesh screen, List is in the first row
                if one.get_parent():
                    one.get_parent().remove(one)
            for w in kept_row.get_children():
                w.destroy()
            names = sorted(kept(), key=str.lower)
            kept_row.pack_start(line(*(() if mesh else (by_list,)), speed, by_card, separate, name, button("Save places", lambda: store(), tip="Write down which program is where now, at the VMs, too"),
                                    *([menu_button("Delete places", [(n, lambda n=n: drop(n)) for n in names])] if names else [])), False, False, 0)
            if names:
                kept_row.pack_start(narrow(row(*(button(n, lambda n=n: load(n), tip="Put the programs where they were when this was saved. It happens at once") for n in names))), False, False, 0)
            kept_row.show_all()

        def store():
            called = name.get_text().strip()
            if not called:
                tell("Type a name first, then press Save places.")
                name.grab_focus()
                return
            now = window_places.saved(state["windows"])
            if not now:
                tell("There is no window whose place could be saved.")
                return
            self.cfg["program_places"] = {**kept(), called: now}
            self.save()
            name.set_text("")
            fill_kept()
            tell(f"Saved as {called}.")

        def drop(called):
            self.cfg["program_places"] = {n: v for n, v in kept().items() if n != called}
            self.save()
            fill_kept()
            tell(f"{called} is deleted.")

        def load(called):
            if state["busy"]:
                tell("Programs are being moved now. Try again in a moment.")
                return
            goals, closed = window_places.found(kept().get(called), state["windows"])
            left_out = f"Not open now, so left out: {', '.join(closed)}." if closed else ""
            log.info("Move Programs: the places %s. %s", called, left_out or "All its programs are open")
            state["goals"] = goals
            draw()
            if goals:
                state["fresh"] = set(goals)
                if go.get_active():
                    carry_out(left_out)
                else:                           # turned() goes on with the move
                    state["note"] = left_out
                    go.set_active(True)
            else:
                tell(" ".join(["Every program that is open is at its place already.", left_out]).strip())

        def aimed(i, goal):
            state["goals"][i] = goal
            draw()
            m = next(m for m in state["found"] if m.key == goal.key)
            waits = "" if opened() else "Press Move to send it."       # a program that only turned yellow looked as if it had gone
            tell(" ".join(t for t in (self.programs_why(m) or self.programs_slow(m), waits) if t))
            at_once(i)

        def reset():
            state["goals"].clear()
            draw()
            tell("")

        def tell(text):
            state["told"] = text
            if state["gone"]:
                return
            said.set_text(text)

        def turned_on():
            state["how"] = programs.turn_on()
            fix.set_visible(False)
            tell("It is on." if state["how"] == programs.READY else "Sign out of Ubuntu and in again once.")

        def failed(e):
            """No windows. Say what is missing, once."""
            state["looks"] = False
            if state["gone"]:
                return
            how = programs.how()
            if how != state["how"]:
                state["how"] = how
                fix.set_visible(how in (programs.OFF, programs.SIGN_IN))
                tell({programs.OFF: "The part of virtual-virtman in GNOME is off.",
                      programs.SIGN_IN: "GNOME needs a small extension. Turn it on, then sign out and in again once.",
                      programs.OTHER: "This works only in GNOME so far."}.get(how, f"The windows can't be read: {e}"))
            draw()

        def seen():
            """What programs.look() finds, or why it finds nothing. Without GNOME or the extension that is the usual answer, once a second, so it must not fill the log as a failure would."""
            try:
                if len(state.get("offers") or ()) < 6:         # once it has all, it stays so
                    state["offers"] = programs.offers()
                return programs.look()
            except GLib.Error as e:
                return e

        def old_helpers():
            """A line for each VM that is away because of Use MeshCentral, and for each whose helper is too old for the real windows that were chosen. It is only drawn anew when it says something else, so
            that the button stays under the mouse."""
            away = self.far_away()              # first, because there nothing works at all
            lines = [*away, *((u, text) for u in self.programs_vms() if (text := self.programs_old(u)) and not any(u == one for one, _text in away))]
            if lines == state.get("olds", []):
                return
            state["olds"] = lines
            for w in olds.get_children():
                w.destroy()
            for u, text in lines:
                log.info("Move Programs: %s", text)
                if (u, text) in away:
                    olds.pack_start(row(label(text, "caution"), button("Bring it back", lambda u=u: self.far_back(u), "suggested-action",
                                                                       tip="Its normal line to this computer again, as before Use MeshCentral. Its monitors come back by themselves while Move is on")), False, False, 0)
                    continue
                olds.pack_start(row(label(text, "caution"), button(ADD_HELPER, lambda u=u: self.add_helper(gpu.URI, u), "suggested-action", tip="Put virtual-virtman's newest helper into this VM"),
                                    button(HELPER_DISC, lambda u=u: self.helper_disc(gpu.URI, u), tip="Put the disc with the newest helper into the VM. You start virtmenu-helper there yourself, and nothing restarts")), False, False, 0)
            olds.show_all()

        def look():
            if only and go.get_active() != wanted():        # it just turned out that this is a VM, and its button is another one
                go.handler_block_by_func(turned)
                go.set_active(wanted())
                go.handler_unblock_by_func(turned)
            off_said()
            if mesh:
                self.far_rows(uses, state)
            else:
                old_helpers()
                around_said()
            if not state["looks"] and not state["busy"]:
                state["looks"], state["found"] = True, monitors()
                self.bg(seen, lambda got: failed(got) if isinstance(got, Exception) else heard(got), failed=failed)
            return True

        def turned(b):
            """Move was pressed, or a saved set of places needs it on. On: the VMs' monitors open, and what was dragged in the drawing goes there. Off: everything comes home and it stays off."""
            if b.get_active() == wanted():
                return
            set_open(b.get_active())
            off_said()                          # at once, and not only when the page looks again
            state["fresh"] = set(state["goals"]) if b.get_active() else set()
            tell("")                            # the colour says it, and trouble follows when there is some
            carry_out(state.pop("note", ""))

        def at_once(i):
            """A program was dropped somewhere else in the drawing. While Move is on, it goes there without another press. When one move is under way, it follows right after it."""
            if go.get_active():
                state["fresh"].add(i)
                GLib.idle_add(lambda: carry_out() and False)        # it may ask something, and the drawing still has the mouse now
        go.connect("toggled", turned)

        def connect_first(m, note, asked):
            """The VM of this monitor lacks only its connection: offer to make it right here, and go on with the move by itself. Until 1.121 the page only said so in its text, where it
            was easy to miss, and the move seemed to hang. asked: the VMs this was offered for already, so that a "no" doesn't bring the same question again."""
            name, end = self.vm(gpu.URI, m.owner)["name"], [0.0]

            def wait():
                """Until the helper has called over the new network and told its monitors. look() fills state["found"] meanwhile."""
                now = next((x for x in state["found"] if x.key == m.key), None)
                if state["gone"] or not opened():     # the page was closed or Move turned off meanwhile. The VM stays connected, and nothing moves unseen
                    state["joining"] = False
                elif now and now.number is None and time.monotonic() < end[0]:
                    GLib.timeout_add(500, lambda: wait() and False)
                else:
                    state["joining"] = False
                    carry_out(note, asked)

            def connected(yes):
                if not yes:                     # the move goes on at once, and says what stays where it is
                    carry_out(note, asked)
                    return
                state["joining"], end[0] = True, time.monotonic() + JOINING
                tell(f"{name} is connected. Waiting for its monitors…")
                wait()
            self.connect_vm(gpu.URI, m.owner, connected, "Your programs can't get there without it.")

        def carry_out(note="", asked=frozenset()):
            """Every VM's monitor that is needed becomes a part of the desktop, and each window goes as soon as its own monitor is there. It doesn't wait for the others: one VM that is slow
            held up all programs for as long as PATIENCE. Each new monitor shifts the others, but GNOME takes the windows along, and work() looks whether each one is where it should be.
            note: what shall be said at the end besides."""
            goals = {i: g for i, g in state["goals"].items() if i in state["fresh"]}        # not those that would not go: they wait in the drawing until they are dragged again
            if not goals or state["joining"] or state["busy"] or not opened():        # the move that is under way, or waits for a VM, calls this again at its end
                return
            lacking = next((m for m in state["found"] if m.key in {g.key for g in goals.values()} and m.owner not in asked and self.programs_unlinked(m)), None)
            if lacking:
                connect_first(lacking, note, asked | {lacking.owner})
                return
            state["fresh"] = set()
            trouble, waits = [note] if note else [], {}             # waits: {key: [ids]} of the windows whose monitor isn't ready yet
            for key in {g.key for g in goals.values()}:
                m = next((m for m in state["found"] if m.key == key), None)
                why = "That monitor is gone." if not m else self.programs_monitor(m, told=True)     # who presses Move has decided it
                if why:
                    trouble.append(why)
                else:
                    waits[key] = [i for i, g in goals.items() if g.key == key]
            log.info("Move Programs: %s", "; ".join(f"window {i} to {name_of(g.key)}" for i, g in goals.items()))
            state["busy"], end = True, time.monotonic() + PATIENCE
            sizes = {w.id: (w.at[2], w.at[3], w.large) for w, _k, _p in state["windows"]}
            ours = {w.id for w, _k, _p in state["windows"] if w.own}
            if ours & set(goals):
                self.sent_away(False)

            def ready():
                """{key: what GNOME calls the monitor} of those that windows wait for and that are there."""
                extras = {at: name for name, at in self.desk_extras().items()}
                return {m.key: name for m in state["found"] if m.key in waits and (name := m.mine or extras.get((m.owner, m.number)))}

            def work(now):
                """Not in the window's thread, because each answer takes a moment."""
                _windows, screens = programs.look()
                for _ in range(10):             # until GNOME has the monitors where they stay
                    time.sleep(0.3)
                    before, (_windows, screens) = screens, programs.look()
                    if screens == before:
                        break
                left = {i: name for key, name in now.items() if name in screens for i in waits[key]}
                if self.more:                   # turning Move off brings them to where they are now. It goes before the first one moves
                    self.more.before.note(_windows, screens, desk_more.NAMES, {i for i, name in left.items() if name in desk_more.NAMES})
                done = set()
                for _ in range(3):              # and look afterwards whether each one is where it should be
                    for i, name in left.items():
                        g, (_x, _y, wide, high) = goals[i], screens[name]
                        size = (round(g.size[0] * wide), round(g.size[1] * high)) if g.size else sizes[i][:2]
                        if programs.place(i, programs.landing(size, g.part, screens[name])):
                            done.add(i)
                    time.sleep(0.3)
                    windows, screens = programs.look()
                    on = {w.id: programs.screen_of(w.at, screens) for w in windows}
                    left = {i: name for i, name in left.items() if name in screens and i in on and on[i] != name}
                    if not left:
                        break
                return [k for k, name in now.items() if name in screens], done - set(left), set(left)

            def came(got):
                keys, done, stayed = got
                for k in keys:
                    waits.pop(k)
                if ours & done:
                    self.sent_away(True)
                for i in done:
                    if state["goals"].get(i) == goals[i]:       # it can have got another one on the way, by a drop. That one comes next
                        state["goals"].pop(i)
                    state["moved"] = state.get("moved", 0) + 1
                if stayed:                      # they stay in the drawing as still to be moved
                    names = {w.id: w.app for w, _k, _p in state["windows"]}
                    trouble.append(f"{', '.join(sorted({names.get(i, 'A program') for i in stayed}))} would not go there.")
                if keys:
                    safely(step)
                elif time.monotonic() < end:    # GNOME doesn't know the monitors yet that it named
                    GLib.timeout_add(200, lambda: safely(step) and False)
                else:
                    over()

            def safely(do, *args):
                """Every part of a move goes through this. An error that nobody thought of would otherwise leave the page busy for good: it then took no window any more, and never said why."""
                try:
                    do(*args)
                except Exception as e:
                    log.exception("Move Programs: the move stopped")
                    waits.clear()               # over() would say of each that it came too late, which isn't the reason
                    over(e)

            def step():
                for key in list(waits):         # its loan has ended already, so there is nothing to wait for
                    m = next(m for m in state["found"] if m.key == key)
                    if not m.mine and self.lent.get((m.owner, m.number), (None, None))[0] != DESK:
                        waits.pop(key)
                        trouble.append(f"{name_of(key)}: {self.lent_over.get((m.owner, m.number)) or 'it was given back.'}")
                now = ready()
                if now:
                    self.bg(lambda: work(now), lambda got: safely(came, got), failed=over)
                elif waits and time.monotonic() < end:
                    GLib.timeout_add(200, lambda: safely(step) and False)
                else:
                    over()

            def over(e=None):
                for key in waits:               # its monitor never became a part of the desktop. The loan says why
                    trouble.append(f"{name_of(key)} did not become a part of this computer's desktop in time.")
                if e:
                    trouble.append(str(e))
                n, state["moved"], state["busy"] = state.pop("moved", 0), 0, False
                if not opened():                # Move was pressed again in the middle of it. That these didn't arrive is no trouble then, but what was wanted
                    log.info("Move Programs: the move ended, because it was turned off")
                    look()
                    return
                if why := self.programs_around():
                    trouble.append(why)
                to = {g.key for g in goals.values()}
                # Right where somebody looks for the real windows after moving a program
                if not e:                       # it asks libvirt and the helpers, and after an error the page has to become free in any case
                    trouble.extend(self.programs_lack([m for m in state["found"] if m.key in to]))
                # "No trouble" stood here while nobody could see the programs. This computer knows only that they are on the VM's part of the desktop, so the VM is asked as well
                log.info("Move Programs: %d moved. %s", n, " ".join(trouble) or "No trouble on this computer")
                said = " ".join(trouble)        # that the others moved can be seen
                tell(said)
                if n:
                    self.programs_seen([m.owner for m in state["found"] if m.key in to and m.owner], lambda why: tell(f"{said} {why}".strip()))
                if trouble and not n:           # the line on the page alone was overlooked, and the move seemed to hang
                    self.message("Nothing was moved", " ".join(trouble))
                look()
                if not state["gone"]:
                    carry_out()                 # what was dropped meanwhile
            safely(step)
        fill_kept()
        look()
        self.every(1, look)
        return p
