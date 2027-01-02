"""The two drawings of the page that arranges screens: the desk with all monitors, and below it the rows with everything that they can show. What they mean is in wall.py.

Both draw everything themselves, because GTK has nothing for things that are dragged freely. While the mouse button is held, all movements go to the drawing where
it went down, also outside of it. So the rows tell the desk where the pointer is, and both draw the screen in the hand, each as much as lies within it.

Nothing needs dragging, which is hard for some people: a click on a screen and then one on a monitor does the same, and so do the list and the buttons between the two."""
import math
from collections import namedtuple

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, GLib, Gtk, Pango, PangoCairo  # noqa: E402

from . import own_monitors, wall  # noqa: E402
from .look import highlight  # noqa: E402
from .ui import point_with, round_box  # noqa: E402

TALL, LEAST = 460, 300                          # the desk's height: at most, and at least, in units of the window
SIDE = 0.2                                      # the part of the width that the monitors beside the desk get
ROOM = 150                                      # pixels that its words need at least
NEAR = 60                                       # how far beside a monitor a screen can be let go and still goes there, in pixels
STILL = 6                                       # a hand that shakes this much has clicked, and not dragged
TILE, FLAT, GAP = 224, 74, 10                   # one screen in the rows
SHOT = 126                                      # the height of the small picture on it: 16 to 9, as most screens are
COLOURS = ((0.16, 0.45, 0.80), (0.72, 0.33, 0.08), (0.18, 0.52, 0.28), (0.52, 0.27, 0.68), (0.70, 0.18, 0.36), (0.10, 0.50, 0.54), (0.46, 0.42, 0.10), (0.36, 0.36, 0.62))
ARROWS = {Gdk.KEY_Left: (-1, 0), Gdk.KEY_Right: (1, 0), Gdk.KEY_Up: (0, -1), Gdk.KEY_Down: (0, 1)}


class Drawing(Gtk.DrawingArea):
    """What both have in common."""

    def __init__(self, name):
        super().__init__(can_focus=True, hexpand=True)
        E = Gdk.EventMask
        self.add_events(E.BUTTON_PRESS_MASK | E.BUTTON_RELEASE_MASK | E.POINTER_MOTION_MASK | E.KEY_PRESS_MASK | E.LEAVE_NOTIFY_MASK)
        for signal, fn in (("draw", self._draw), ("button-press-event", self._press), ("motion-notify-event", self._motion), ("button-release-event", self._release), ("key-press-event", self._key),
                           ("grab-broken-event", self._lost), ("size-allocate", self._sized)):
            self.connect(signal, fn)
        self.connect("focus-in-event", lambda *_: self.queue_draw())
        self.connect("focus-out-event", lambda *_: self.queue_draw())
        self.get_accessible().set_name(name)
        self.asked = 0

    def _sized(self, _w, a):
        """The height goes by the width. It is asked for a moment later, because GTK doesn't take it while it hands out the room."""
        high = self.high_for(a.width)
        if high != self.asked:
            self.asked = high
            GLib.idle_add(lambda: self.set_size_request(-1, high) and False)

    def ink(self):
        return self.get_style_context().get_color(Gtk.StateFlags.NORMAL)

    def hand(self, name):
        point_with(self, name)

    def box(self, cr, at, fill, frame=None, thick=1, dashes=()):
        """One rounded rectangle. fill, frame: colours with four numbers."""
        x, y, w, h = at
        round_box(cr, x, y, w, h, min(8, w / 6, h / 6))
        cr.set_source_rgba(*fill)
        cr.fill_preserve()
        cr.set_source_rgba(*(frame or fill))
        cr.set_line_width(thick)
        cr.set_dash(list(dashes))
        cr.stroke()
        cr.set_dash([])

    def words(self, cr, at, lines, ink):
        """Lines of text in the middle of a rectangle, the first one bold.

        A text that is too wide goes on in a second line, because in a narrow window a name cut to "V…0" says nothing. When that makes it too high,
        the size goes first. Then the last texts go back to one line, and are left out only after that, because the first ones matter most."""
        x, y, w, h = at
        made = []
        for n, text in enumerate(t for t in lines if t):
            one = self.create_pango_layout("")          # in the size that the person chose for all text
            one.set_markup(f"<b>{GLib.markup_escape_text(text)}</b>" if not n else GLib.markup_escape_text(text))
            one.set_width(max(1, int(w - 10)) * Pango.SCALE)
            one.set_ellipsize(Pango.EllipsizeMode.MIDDLE)       # names of VMs often differ only at the end
            one.set_wrap(Pango.WrapMode.WORD_CHAR)
            one.set_height(-2)                                  # Pango counts lines with a negative number: two at most, and "…" if that isn't enough
            one.set_alignment(Pango.Alignment.CENTER)
            made.append(one)

        def too_high():
            return sum(m.get_pixel_size()[1] for m in made) > h - 6
        if too_high() and len(made) > 2:        # the third text is only the size. It shows in full when the mouse rests on the monitor
            made.pop()
        for one in reversed(made):
            if too_high():
                one.set_height(-1)
        while len(made) > 1 and too_high():
            made.pop()
        top = y + (h - sum(m.get_pixel_size()[1] for m in made)) / 2
        cr.save()
        cr.rectangle(*at)
        cr.clip()
        for one in made:
            cr.set_source_rgba(*ink)
            cr.move_to(x + 5, top)
            PangoCairo.show_layout(cr, one)
            top += one.get_pixel_size()[1]
        cr.restore()

    def picture(self, cr, at, shot):
        """The small picture of a screen, as large as fits, in the middle of a rectangle. What stays free is black, as on the VM's page. Its words come over it."""
        x, y, w, h = at
        wide, high = shot.get_width(), shot.get_height()
        k = min(w / wide, h / high)
        cr.save()
        cr.rectangle(*at)
        cr.clip()
        cr.set_source_rgb(0, 0, 0)
        cr.paint()
        cr.translate(x + (w - wide * k) / 2, y + (h - high * k) / 2)
        cr.scale(k, k)
        cr.set_source_surface(shot)
        cr.paint()
        cr.restore()

    def band(self, cr, at, lines, colour):
        """The words at the lower end of a small picture, on a ground of their own, because the picture below them can have any colour."""
        fill, ink = self.filled(colour)
        lines = [t for t in lines if t][:2]
        high = min(at[3], len(lines) * self.line() + 8)
        low = (at[0], at[1] + at[3] - high, at[2], high)
        cr.set_source_rgba(*fill[:3], 0.92)
        cr.rectangle(*low)
        cr.fill()
        self.words(cr, low, lines, ink)

    def line(self):
        """The height of one line of text, which the person can make larger."""
        return self.create_pango_layout("Xg").get_pixel_size()[1]

    def filled(self, colour):
        """(colour of an area, a text colour that can be read on it)."""
        fill, ink = highlight(colour)
        return (*fill[:3], 1), (*ink[:3], 1)


class Desk(Drawing):
    """All monitors, to scale. on_place(key, (x, y)): a VM's monitor was put somewhere. on_pick(key): one was clicked. on_own(piece, (x, y) or None): one of this
    computer's shall stand there. None: it is the only one, so there is nothing to move it beside."""

    def __init__(self, on_place, on_pick, on_own, on_clear=lambda key: None, on_menu=lambda key, e: None):
        """on_clear(key): the Delete key was pressed on this monitor. on_menu(key, event): its menu is wanted, by a right click or, with None as the event, by the keyboard."""
        super().__init__("Your monitors")
        self.on_place, self.on_pick, self.on_own, self.on_clear, self.on_menu = on_place, on_pick, on_own, on_clear, on_menu
        self.found, self.texts, self.chosen, self.drag, self.over = [], {}, None, None, None
        # What a drag of a monitor moves. None: the monitor itself, in the step about the layout. Otherwise what it shows, with the keys of the monitors that something was put on
        self.carries, self.on_carry = None, lambda key, to, out: None       # on_carry(key, key of the monitor below the pointer or None, whether it was let go outside of this drawing)
        self.scale, self.origin, self.places = 1, (0, 0), {}        # places: {key: rectangle in this drawing}
        self.set_has_tooltip(True)              # small monitors have no room for all of their text, so it shows in full when the mouse rests on one
        self.connect("query-tooltip", self._tip)
        self.shots = {}                         # {key: small picture of what the monitor shows}
        self.ghost = None                       # a screen from the rows that is in the hand above here: (x, y, its texts, colour, small picture or None)

    aside = ["Drag these", "into place"]        # above the monitors that wait beside the desk
    spare = 0.5, 1                              # room for how many more monitors on each side: usually, and while some wait beside the desk

    def high_for(self, width):
        return round(max(LEAST, min(TALL, width * 0.45)))

    @staticmethod
    def beside(width):
        """How wide the part at the right is, for the monitors that wait. In a small window it takes more than its share, or its words would be cut off."""
        return min(max(width * SIDE, ROOM), width * 0.45)

    def show(self, found, texts):
        """found: wall.pieces(). texts: {key: (lines, colour or None)}, what each monitor shows. During a drag nothing may jump, so it waits until the next look then."""
        if self.drag and self.drag[4]:
            return
        if (found, texts) != (self.found, self.texts):
            self.found, self.texts = found, texts
            if self.chosen not in {p.key for p in found}:
                self.chosen = None
            self.get_accessible().set_description("; ".join(self.said(p) for p in found) + ". The arrow keys choose one. With Shift they move it. Delete clears it.")
            self.queue_draw()

    def said(self, p):
        """One monitor in words, for a screen reader."""
        return f"{p.name}, {'waits for its place' if p.where is None else f'at {p.where[0]}, {p.where[1]}'}, shows {self.texts.get(p.key, (('nothing',), None))[0][0]}"

    def room(self):
        """The part of the drawing that the monitors can use: something with a width and a height, from the upper left corner. All of it, unless a page needs a part for something else."""
        return self.get_allocation()

    def lay(self):
        """Work out the scale and where everything is. The desk is on the left. What waits for its place is on the right, as large as there is room for."""
        a = self.room()
        waiting = [p for p in self.found if p.where is None]
        side = self.beside(a.width) if waiting else 0
        # With some that wait, there must be room on the desk for one that comes from the side
        x, y, w, h = wall.bounds(self.found, self.spare[bool(waiting)])
        self.scale = min((a.width - side - 16) / w, (a.height - 16) / h)
        self.origin = 8 + (a.width - side - 16 - w * self.scale) / 2 - x * self.scale, 8 + (a.height - 16 - h * self.scale) / 2 - y * self.scale
        self.places = {p.key: self.rect(wall.area(p)) for p in self.found if p.where is not None}
        if waiting:
            across = math.ceil(len(waiting) / 4)                # more of them stand in several columns
            down = math.ceil(len(waiting) / across)
            room = (side - 24) / across, (a.height - 68) / down
            for n, p in enumerate(waiting):
                s = min((room[0] - 8) / p.size[0], (room[1] - 8) / p.size[1], self.scale * 1.2)
                w, h = p.size[0] * s, p.size[1] * s
                self.places[p.key] = (a.width - side + 12 + n % across * room[0] + (room[0] - w) / 2, 60 + n // across * room[1] + (room[1] - h) / 2, w, h)
        return side

    def rect(self, area):
        return self.origin[0] + area[0] * self.scale, self.origin[1] + area[1] * self.scale, area[2] * self.scale, area[3] * self.scale

    def at(self, x, y):
        """The monitor at this place, or None."""
        return next((p for p in reversed(self.found) if (r := self.places.get(p.key)) and r[0] <= x < r[0] + r[2] and r[1] <= y < r[1] + r[3]), None)

    def near(self, x, y):
        """The monitor that a screen from the rows goes to when it is let go here: the one below the pointer, or else the closest one when the pointer is not far from it. The gaps between
        small monitors are easy to hit, and a screen that was let go there went nowhere, without a word."""
        a = self.get_allocation()
        if (p := self.at(x, y)) or not (0 <= x < a.width and 0 <= y < a.height):
            return p
        away = lambda r: math.hypot(max(r[0] - x, 0, x - r[0] - r[2]), max(r[1] - y, 0, y - r[1] - r[3]))
        close = min(((away(r), n) for n, p in enumerate(self.found) if (r := self.places.get(p.key))), default=(NEAR, 0))
        return self.found[close[1]] if close[0] < NEAR else None

    def landing(self):
        """Where the monitor in the hand would go: (x, y) on the desk, or None beside it."""
        p, x, y = self.drag[0], self.drag[2], self.drag[3]
        a = self.get_allocation()
        if not (0 <= x < a.width and 0 <= y < a.height) or p.where is None and x > a.width - self.beside(a.width):
            return None
        w, h = p.size
        left, top = (x - self.origin[0]) / self.scale - w * self.drag[1][0], (y - self.origin[1]) / self.scale - h * self.drag[1][1]
        if p.mine:                              # beside another one of this computer's, because its desktop is in one piece. A VM's monitor there makes room
            return own_monitors.beside((left, top, w, h), self.own_others(p))
        return wall.snap((left, top, w, h), [wall.area(o) for o in self.found if o.where is not None and o.key != p.key])

    def own_others(self, p):
        return [wall.area(o) for o in self.found if o.mine and o.key != p.key]

    # -- the mouse and the keys

    def _tip(self, _w, x, y, _keyboard, tip):
        """All that is written on the monitor under the mouse, in full. GTK asks for it. Nothing during a drag, because it would cover the target."""
        p = None if self.drag or self.ghost else self.at(x, y)
        if not p:
            return False
        tip.set_text("\n".join(t for t in (p.name, *self.texts.get(p.key, ((), None))[0]) if t))
        return True

    def _press(self, _w, e):
        """drag: [monitor, which part of it the pointer holds, pointer x and y, whether it has really moved, where it began]."""
        if e.button == 3 and e.type == Gdk.EventType.BUTTON_PRESS and not self.drag and (p := self.at(e.x, e.y)):
            self.grab_focus()
            self.chosen = p.key                 # so that the frame shows which one the menu is about. Not pick(), because that would put down a screen that waits for its second click
            self.queue_draw()
            self.on_menu(p.key, e)
        elif e.button == 1 and e.type == Gdk.EventType.BUTTON_PRESS:
            self.grab_focus()
            p = self.at(e.x, e.y)
            if p:
                x, y, w, h = self.places[p.key]
                self.drag = [p, ((e.x - x) / w, (e.y - y) / h), e.x, e.y, False, (e.x, e.y)]
        return True

    def _motion(self, _w, e):
        if self.drag:
            self.drag[2:4] = e.x, e.y
            if not self.drag[4] and max(abs(e.x - self.drag[5][0]), abs(e.y - self.drag[5][1])) >= STILL:
                self.drag[4] = True
            if self.drag[4] and self.carries is not None:       # mark where it would go, like for a screen from the rows
                self.over = (p := self.near(e.x, e.y)) and p.key
            self.queue_draw()
        self.hand("grabbing" if self.drag and self.drag[4] else "grab" if self.at(e.x, e.y) else "default")
        return True

    def _release(self, _w, e):
        if not self.drag or e.button != 1:
            return True
        p, moved, spot = self.drag[0], self.drag[4], self.landing()
        a, on = self.get_allocation(), self.near(e.x, e.y)
        self.drag = self.over = None
        self.queue_draw()
        if not moved:
            self.pick(p.key)
        elif self.carries is not None:
            self.on_carry(p.key, on and on.key, not (0 <= e.x < a.width and 0 <= e.y < a.height))
        elif p.mine:
            self.chosen = p.key
            if spot or not self.own_others(p):
                self.on_own(p, spot)
        elif spot:
            self.chosen = p.key
            self.on_place(p.key, spot)
        return True

    def _lost(self, *_):
        self.drag = self.over = None
        self.queue_draw()
        return False

    def pick(self, key):
        self.chosen = key
        self.queue_draw()
        self.on_pick(key)

    def _key(self, _w, e):
        """The arrows go from monitor to monitor. With Shift they move the chosen one by one line of the grid. Delete clears the chosen one, and the
        menu key, or Shift+F10 on a keyboard without one, opens the menu of a right click."""
        if self.chosen in {p.key for p in self.found}:
            if e.keyval in (Gdk.KEY_Delete, Gdk.KEY_KP_Delete, Gdk.KEY_BackSpace):
                self.on_clear(self.chosen)
                return True
            if e.keyval == Gdk.KEY_Menu or e.keyval == Gdk.KEY_F10 and e.state & Gdk.ModifierType.SHIFT_MASK:
                self.on_menu(self.chosen, None)
                return True
        way = ARROWS.get(e.keyval)
        if not way or not self.found:
            return False
        p = next((p for p in self.found if p.key == self.chosen), None)
        if e.state & Gdk.ModifierType.SHIFT_MASK and p:
            if p.mine:
                self._own_key(p, way)
                return True
            others = [wall.area(o) for o in self.found if o.where is not None and o.key != p.key]
            here = p.where or (max((o[0] + o[2] for o in others), default=0) - way[0], min((o[1] for o in others), default=0))
            grid = wall.step(others)
            for n in range(1, 200):             # past another monitor, one step can end where it began. Then a longer one is tried
                spot = wall.snap((here[0] + way[0] * grid[0] * n, here[1] + way[1] * grid[1] * n, *p.size), others)
                if (spot[0] - here[0]) * way[0] + (spot[1] - here[1]) * way[1] > 0:
                    self.on_place(p.key, spot)
                    break
            return True
        keys = [q.key for q in self.found]
        self.pick(keys[(keys.index(p.key) + sum(way)) % len(keys)] if p else keys[0])
        return True

    def _own_key(self, p, way):
        """One step further for a monitor of this computer: the next place in that direction where it touches another one."""
        others = self.own_others(p)
        x, y, w, h = wall.area(p)
        for n in range(1, 40):
            spot = own_monitors.beside((x + way[0] * w * n // 8, y + way[1] * h * n // 8, w, h), others)
            if spot is None or (spot[0] - x) * way[0] + (spot[1] - y) * way[1] > 0:
                self.on_own(p, spot)
                break

    # -- the picture

    def _draw(self, _w, cr):
        side, a, ink = self.lay(), self.room(), self.ink()
        thin = (ink.red, ink.green, ink.blue, 0.10)
        self.box(cr, (1, 1, a.width - side - 2, a.height - 2), (ink.red, ink.green, ink.blue, 0.03), thin)
        self._grid(cr, a.width - side, a.height, thin)
        if side:
            self.words(cr, (a.width - side + 4, 2, side - 8, 56), self.aside, (ink.red, ink.green, ink.blue, 1))
        carried = self.drag[0].key if self.drag and self.drag[4] and self.carries is not None else None
        held = self.drag[0] if self.drag and self.drag[4] and self.carries is None else None
        for p in self.found:
            if held is None or p.key != held.key:
                self._monitor(cr, p, self.places[p.key])
        if held:
            x, y, w, h = self.places[held.key]
            spot = self.landing()
            if spot:                            # where it will be, so that nobody has to aim well
                self.box(cr, self.rect((*spot, *held.size)), (ink.red, ink.green, ink.blue, 0.12), (ink.red, ink.green, ink.blue, 0.8), 2, (6, 4))
                w, h = held.size[0] * self.scale, held.size[1] * self.scale
            self._monitor(cr, held, (self.drag[2] - w * self.drag[1][0], self.drag[3] - h * self.drag[1][1], w, h))
        if carried in (self.carries or ()):     # the monitor stays where it is, and only what it shows is in the hand
            lines, colour = self.texts.get(carried, ((), None))
            self.tile(cr, self.drag[2], self.drag[3], lines[:1], colour or (0.25, 0.25, 0.25), self.shots.get(carried))
        if self.ghost:
            self.tile(cr, *self.ghost)
        return False

    def tile(self, cr, x, y, lines, colour, shot=None):
        fill, ink = self.filled(colour)
        if shot:
            at = x - TILE / 2, y - SHOT / 2, TILE, SHOT
            self.picture(cr, at, shot)
            self.band(cr, at, lines, colour)
            return
        self.box(cr, (x - TILE / 2, y - FLAT / 2, TILE, FLAT), fill, ink, 2)
        self.words(cr, (x - TILE / 2, y - FLAT / 2, TILE, FLAT), lines, ink)

    def _grid(self, cr, right, bottom, colour):
        """Its lines meet the edges of the monitors, because snap() counts from the same corner."""
        areas = [wall.area(p) for p in self.found if p.where is not None]
        if not areas:
            return
        across, down = (s * self.scale for s in wall.step(areas))
        left, top = self.origin[0] + min(a[0] for a in areas) * self.scale, self.origin[1] + min(a[1] for a in areas) * self.scale
        cr.set_source_rgba(*colour)
        cr.set_line_width(1)
        if min(across, down) < 4:               # with very many monitors the lines would become one grey area
            return
        for start, gap, end, across_ in ((left % across, across, right, True), (top % down, down, bottom, False)):
            while start < end - 2:
                at = round(start) + 0.5
                cr.move_to(*((at, 2) if across_ else (2, at)))
                cr.line_to(*((at, bottom - 2) if across_ else (right - 2, at)))
                start += gap
        cr.stroke()

    def _monitor(self, cr, p, at):
        lines, colour = self.texts.get(p.key, ((), None))
        ink = self.ink()
        ground = self.get_style_context().lookup_color("theme_bg_color")
        ground = ground[1] if ground[0] else Gdk.RGBA(1, 1, 1, 1)
        fill, text = self.filled(colour) if colour else (tuple(g * 0.88 + i * 0.12 for g, i in zip((ground.red, ground.green, ground.blue), (ink.red, ink.green, ink.blue))) + (1,), (ink.red, ink.green, ink.blue, 1))
        chosen, target = p.key == self.chosen, self.over == p.key
        # A broken line says that it is not one of this computer's. The thick one is the chosen one, or where the screen in the hand would go
        self.box(cr, (at[0] + 2, at[1] + 2, at[2] - 4, at[3] - 4), fill, (ink.red, ink.green, ink.blue, 1 if chosen or target else 0.6), 5 if target else 4 if chosen else 1.5, () if p.mine or chosen else (6, 4))
        shot = self.shots.get(p.key)
        if shot:                                # inside of the frame, which goes on saying whose monitor it is and whether it is chosen
            inner = at[0] + 6, at[1] + 6, at[2] - 12, at[3] - 12
            self.picture(cr, inner, shot)
            # What it shows is worth more than the name of the monitor when there is room for one line. On a very small one the words would cover all of the picture. They show when the mouse rests on it
            rows = int(inner[3] / self.line() - 2)
            if rows > 0:
                self.band(cr, inner, [p.name, *lines] if rows > 1 else [t for t in lines if t][:1], colour or (0.25, 0.25, 0.25))
            return
        self.words(cr, at, [p.name, *lines], text)


Folder = namedtuple("Folder", "place")          # where a double click leads, as mesh_list.py says it


class Rows(Drawing):
    """Everything that a monitor can show: one row for this computer, for each VM and for each MeshCentral server.

    groups: [(title, colour, [(source, name, note)])]. on_drop(source, key of the monitor), on_take(source or None): a click chose a screen for the next click on a monitor.

    Hundreds of MeshCentral computers would bury everything else, so those rows lead from the servers to a server's groups, and to a group's computers. Such a tile has a
    Folder in place of a source. A double click or Enter goes in: on_open(place). None as the source is only a text."""

    def __init__(self, desk, on_drop, on_take, on_open=lambda place: None):
        super().__init__("Screens to show")
        self.desk, self.on_drop, self.on_take, self.on_open = desk, on_drop, on_take, on_open
        self.groups, self.taken, self.drag, self.tiles, self.focus = [], None, None, [], 0
        self.tall, self.shots = frozenset(), {}

    def show(self, groups, tall=frozenset()):
        """tall: the sources with room for a small picture, whether it is there yet or not. Otherwise all below would jump when it comes. self.shots has the pictures: {source: picture}."""
        if (groups, tall) != (self.groups, self.tall):
            self.groups, self.tall = groups, tall
            self.get_accessible().set_description("; ".join(f"{title}: {', '.join(n for _s, n, _t in tiles)}" for title, _c, tiles in groups) + ". The arrow keys choose one, and Enter takes it for a monitor.")
            self.asked = 0
            self._sized(self, self.get_allocation())
            self.queue_draw()

    def blocks(self):
        """The groups as they are drawn. Most VMs have one screen, and a row for each would make a long page with little on it. So the screens of all VMs stand side by side, each with the
        name of its VM: first those that run, with their small pictures, and then the others."""
        ours = [g for g in self.groups if g[2] and all(isinstance(s, str) and s.startswith("vm|") for s, _n, _t in g[2])]
        if len(ours) < 2:
            return [(title, [(*t, colour) for t in tiles]) for title, colour, tiles in self.groups]
        on, off = [], []
        for title, colour, tiles in ours:
            name, _gap, state = title.partition("  (")
            for source, screen, note in tiles:
                (on if source in self.tall else off).append((source, name, ", ".join(t for t in (screen if len(tiles) > 1 else "", note, state.rstrip(")")) if t), colour))
        out = []
        for g in self.groups:
            if g not in ours:
                out.append((g[0], [(*t, g[1]) for t in g[2]]))
            elif g is ours[0]:
                out += [(title, tiles) for title, tiles in (("Screens of the VMs", on), ("VMs that are not running", off)) if tiles]
        return out

    def lay(self, width):
        """Fill self.tiles with (rectangle, source, name, note, colour), and return the headings with their places and the height of all."""
        flat, y, heads, tiles = max(FLAT, self.line() * 3), 0, [], []
        fits = max(1, int((width + GAP) // (TILE + GAP)))
        for title, screens in self.blocks():
            heads.append((y, title))
            y += self.line() + 6
            high = SHOT + 2 * self.line() + 14 if any(t[0] in self.tall for t in screens) else flat        # the same for a whole group, so that its rows stay straight
            for n, (source, name, note, colour) in enumerate(screens):
                tiles.append(((n % fits * (TILE + GAP), y + n // fits * (high + GAP), TILE, high), source, name, note, colour))
            y += math.ceil(len(screens) / fits) * (high + GAP) + 8
        return tiles, heads, y

    def high_for(self, width):
        return max(FLAT, math.ceil(self.lay(width)[2]))

    def at(self, x, y):
        return next((t for t in self.tiles if t[0][0] <= x < t[0][0] + t[0][2] and t[0][1] <= y < t[0][1] + t[0][3]), None)

    def take(self, source):
        self.taken = source
        self.queue_draw()
        self.on_take(source)

    def open(self, folder):
        """Go in, or back out. The keyboard then begins at the way back, which is always the first tile there."""
        self.on_open(folder.place)
        self.tiles = self.lay(self.get_allocated_width())[0]
        self.focus = next((n for n, t in enumerate(self.tiles) if isinstance(t[1], Folder)), 0)

    def _press(self, _w, e):
        t = self.at(e.x, e.y)
        if t and not isinstance(t[1], str):     # nothing that a monitor could show
            if e.button == 1:
                self.grab_focus()
                self.focus = self.tiles.index(t)
                self.queue_draw()
                if e.type == Gdk.EventType.DOUBLE_BUTTON_PRESS and isinstance(t[1], Folder):
                    self.open(t[1])
            return True
        if e.button == 1 and e.type == Gdk.EventType.BUTTON_PRESS:
            self.grab_focus()
            self.drag = [t, e.x, e.y, False, (e.x, e.y)] if t else None
            if not t:
                self.take(None)
        return True

    def _motion(self, _w, e):
        """The screen follows the pointer, also over the desk above, and the page moves along when the desk is out of sight."""
        if self.drag:
            self.drag[1:3] = e.x, e.y
            if not self.drag[3] and max(abs(e.x - self.drag[4][0]), abs(e.y - self.drag[4][1])) >= STILL:
                self.drag[3] = True
                GLib.timeout_add(30, self._scroll)
            self._tell_desk()
            self.queue_draw()
        self.hand("grabbing" if self.drag and self.drag[3] else "default" if not (t := self.at(e.x, e.y)) or t[1] is None else "grab" if isinstance(t[1], str) else "pointer")
        return True

    def _tell_desk(self):
        """Let the desk draw its part of what is in the hand, and mark the monitor below it. Returns that monitor or None."""
        desk, p = self.desk, None
        ghost = None
        if self.drag and self.drag[3]:
            x, y = self.translate_coordinates(desk, round(self.drag[1]), round(self.drag[2])) or (-9999, -9999)
            _at, source, name, _note, colour = self.drag[0]
            ghost, p = (x, y, [name], colour, self.shots.get(source)), desk.near(x, y)
        if (ghost, p and p.key) != (desk.ghost, desk.over):
            desk.ghost, desk.over = ghost, p and p.key
            desk.queue_draw()
        return p

    def _scroll(self):
        """While the pointer is held at the upper or lower end of what is visible, the page goes on in that direction."""
        if not self.drag or not self.get_mapped():
            return False
        page = self.get_ancestor(Gtk.ScrolledWindow)
        if page:
            y = (self.translate_coordinates(page, 0, round(self.drag[2])) or (0, 100))[1]
            up, high = page.get_vadjustment(), page.get_allocated_height()
            step = -14 if y < 40 else 14 if y > high - 40 else 0
            before = up.get_value()
            up.set_value(before + step)
            if up.get_value() != before:        # the drawing moved below a pointer that stands still
                self.drag[2] += up.get_value() - before
                self._tell_desk()
                self.queue_draw()
        return True

    def _release(self, _w, e):
        if not self.drag or e.button != 1:
            return True
        (_at, source, *_rest), moved = self.drag[0], self.drag[3]
        on = self._tell_desk()
        self.drag = None
        self._tell_desk()
        self.queue_draw()
        if not moved:
            self.focus = next((n for n, t in enumerate(self.tiles) if t[1] == source), 0)
            self.take(None if self.taken == source else source)
        else:                                   # on: None when no monitor was near. The page says so, or it would look as if it had worked
            self.on_drop(source, on and on.key)
        return True

    def _lost(self, *_):
        self.drag = None
        self._tell_desk()
        self.queue_draw()
        return False

    def _key(self, _w, e):
        way = ARROWS.get(e.keyval)
        if way and self.tiles:
            self.focus = max(0, min(len(self.tiles) - 1, self.focus + sum(way)))
            self.queue_draw()
            return True
        if e.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_space) and self.tiles:
            source = self.tiles[min(self.focus, len(self.tiles) - 1)][1]
            if not isinstance(source, str):
                if source:
                    self.open(source)
                return True
            self.take(None if self.taken == source else source)
            return True
        return False

    def _draw(self, _w, cr):
        self.tiles, heads, _high = self.lay(self.get_allocated_width())
        ink = self.ink()
        for y, title in heads:
            one = self.create_pango_layout("")
            one.set_markup(f"<b>{GLib.markup_escape_text(title)}</b>")
            cr.set_source_rgba(ink.red, ink.green, ink.blue, 1)
            cr.move_to(0, y)
            PangoCairo.show_layout(cr, one)
        for n, (at, source, name, note, colour) in enumerate(self.tiles):
            fill, text = self.filled(colour)
            taken = source is not None and source == self.taken
            ring = taken or self.has_focus() and n == self.focus
            self.box(cr, (at[0] + 3, at[1] + 3, at[2] - 6, at[3] - 6), fill, (ink.red, ink.green, ink.blue, 1) if ring else fill, 5 if taken else 3 if ring else 1)
            shot = self.shots.get(source)
            if shot:                            # above its words, not below them, so that all of it can be seen
                self.picture(cr, (at[0] + 8, at[1] + 8, at[2] - 16, SHOT), shot)
                self.words(cr, (at[0], at[1] + SHOT + 6, at[2], at[3] - SHOT - 8), [name, note], text)
            else:
                self.words(cr, at, [name, note], text)
        if self.drag and self.drag[3]:
            self.desk.tile(cr, self.drag[1], self.drag[2], [self.drag[0][2]], self.drag[0][4], self.shots.get(self.drag[0][1]))
        return False
