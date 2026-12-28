"""The grid where the screens are put in place: this computer in the middle, the VMs and other computers around it."""
import math

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, GLib, Gtk, Pango, PangoCairo  # noqa: E402

from . import share  # noqa: E402
from .distro import HOST  # noqa: E402
from .look import highlight  # noqa: E402
from .share_options import HERE  # noqa: E402
from .ui import Scroll, make_menu, open_menu, point_with, round_box  # noqa: E402

BELOW = 14                                      # between the grid and the empty computer, as between all rows of a page
WIDE, HIGH = 150, 84                            # a spot at its largest, unless the text needs more
ARROWS = {Gdk.KEY_Left: "left", Gdk.KEY_Right: "right", Gdk.KEY_Up: "top", Gdk.KEY_Down: "bottom"}
ENTER = (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_space)
DELETE = (Gdk.KEY_Delete, Gdk.KEY_KP_Delete)


class Grid(Gtk.DrawingArea):
    """Drag a screen to another spot. On a spot that is taken, the two change places. The arrow keys move the chosen one.
    on_move(uuid, spot) hears about it. There is always a free row and column around what is there, and more come while a screen is held
    at the edge. The spots shrink so that all of it stays in the window, as far as the names stay readable. Then it scrolls.
    "frame" is what goes on the page. Below it go "remover", the button that removes the chosen screen, and "spare", the empty computer, which is
    dragged from there into a free spot.

    An empty square in the grid is a VM or computer that is still to be set up. A click on it opens that."""

    def __init__(self, vms, on_move, chosen=None, on_new=None, on_open=None, on_remove=None, on_edit=None):
        """vms: {id: dict with name and spot}, for the screens around this computer. on_move: called with (id, spot) after the person moved one.
        chosen: the one that is marked at first. on_new: called with the spot where the person dropped the empty computer. on_open: called with
        the id of an empty square that was clicked. on_remove: called with the id of what the person wants out of the grid.
        on_edit: called with the id whose settings are wanted, share_options.HERE for this computer, or "" for those of all screens.

        The area draws everything itself and is in a scrolled window, .frame, because the grid can become larger than the page."""
        super().__init__(can_focus=True, halign=Gtk.Align.START, valign=Gtk.Align.START)
        self.vms, self.on_move, self.chosen, self.drag, self.over = vms, on_move, chosen, None, None
        self.on_new, self.on_open, self.on_remove, self.on_edit = on_new, on_open, on_remove, on_edit
        self.held = None                        # the empty computer is in the hand: where the pointer holds it, seen from its corner
        self.sizes, self.inside = {}, None
        self.spare = Spare(self)
        # One large button with the name on it, not a small cross in each square, which would be hard to see and to hit, and easy to hit by mistake.
        # It is there from the start, so that nobody has to know about it, and nothing on the page jumps when something is chosen.
        # The same goes for the settings, which are behind the right mouse button as well.
        self.editor, self.remover = (Gtk.Button(halign=Gtk.Align.START) for _ in range(2))
        self.buttons = Gtk.Box(spacing=10)      # both side by side, for the page
        for b, act in ((self.editor, self.edit), (self.remover, self.remove)):
            b.set_size_request(200, 48)         # easy to hit also for someone who does not see well
            b.add(Gtk.Label(ellipsize=Pango.EllipsizeMode.MIDDLE, max_width_chars=40))
            b.connect("clicked", lambda *_, act=act: act())
            self.buttons.pack_start(b, False, False, 0)
        self.choose(chosen)
        self.page, self.listens = None, 0       # see _find_page()
        self.room = {"left": share.ACROSS, "right": share.ACROSS, "top": share.UP_DOWN, "bottom": share.UP_DOWN}
        self.wide, self.timer, self.waited, self.placed = WIDE, 0, 0, False
        self.set_property("has-tooltip", True)
        self.connect("query-tooltip", self._tell)
        self.frame = Scroll(vscrollbar_policy=Gtk.PolicyType.AUTOMATIC, overlay_scrolling=False)
        self.frame.add(self)
        self.frame.connect("size-allocate", self._sized)
        self.frame.connect("map", self._find_page)
        self.fit()
        self.connect("unrealize", lambda *_: self._stop())
        self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK | Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.KEY_PRESS_MASK)
        for signal, fn in (("draw", self._draw), ("button-press-event", self._press), ("motion-notify-event", self._motion),
                           ("button-release-event", self._release), ("key-press-event", self._key)):
            self.connect(signal, fn)
        self.get_accessible().set_name("Where the screens are")
        self._describe()

    def show_state(self, sizes, inside):
        """Which ones are connected, {uuid: (width, height)}, and which has the mouse."""
        if (sizes, inside) != (self.sizes, self.inside):
            self.sizes, self.inside = sizes, inside
            self.queue_draw()

    def _describe(self):
        def where(x, y):
            return ", ".join(t for t in (f"{abs(x)} {'left' if x < 0 else 'right'}" if x else "", f"{abs(y)} {'up' if y < 0 else 'down'}" if y else "") if t)
        self.get_accessible().set_description("Press Enter for the settings of the chosen one, and Delete to remove it. Seen from this computer: " + ("; ".join(f"{v['name']}: {where(*v['spot'])}" for v in self.vms.values()) or "nothing yet"))

    def choose(self, uuid):
        """Mark this one, or none. The button below the grid says what it would remove."""
        self.chosen = uuid if uuid in self.vms else None
        name = self.vms[self.chosen]["name"] if self.chosen else ""
        self.remover.get_child().set_text("Click a computer in the grid to remove it" if not name else
                                          "Remove the empty square" if self.chosen.startswith(share.EMPTY) and name == share.NEW else f"Remove {name}")
        self.remover.set_sensitive(bool(name))
        self.editor.get_child().set_text(self._edit_text())
        self.queue_draw()

    def _edit_text(self):
        """What the edit button and the menu say. With nothing chosen they are about this computer, which cannot be dragged or removed."""
        if not self.chosen:
            return "Edit this computer"
        return "Set up the empty square" if self.chosen.startswith(share.EMPTY) else f"Edit {self.vms[self.chosen]['name']}"

    def edit(self):
        """Open the settings of the chosen one, or go on with the setup of an empty square."""
        if (self.chosen or "").startswith(share.EMPTY):
            self.on_open(self.chosen)
        elif self.on_edit:
            self.on_edit(self.chosen or HERE)

    def _menu(self, e):
        """The menu of the right mouse button, for the screen below it. On a free place it has only what is for all."""
        spot = self.spot_at(e.x, e.y)
        self.choose(self.at(spot))
        entries = [(self._edit_text() + "…", self.edit)] if self.chosen or spot == share.HERE else []
        entries += [(self.remover.get_child().get_text(), self.remove)] if self.chosen else []
        self.menu = make_menu([*entries, ("Settings for all screens…", lambda: self.on_edit and self.on_edit(""))], self)          # kept, or Python would throw it away while it is open
        open_menu(self.menu, e)

    def remove(self):
        """Ask for the chosen one to be taken out. The page does it, because it knows what else belongs to it."""
        if self.chosen in self.vms and self.on_remove:
            self.on_remove(self.chosen)

    # -- how large it is

    def fit(self):
        """Make room around everything. What was there stays until the page is opened again, so that nothing jumps."""
        for side, (right, down) in share.SIDES.items():
            most = max((v["spot"][0] * right + v["spot"][1] * down for v in self.vms.values()), default=0)
            self.room[side] = min(max(self.room[side], most + 1), share.FARTHEST)
        self._sized()

    def columns(self):
        return self.room["left"] + self.room["right"] + 1

    def rows(self):
        return self.room["top"] + self.room["bottom"] + 1

    @property
    def high(self):
        return self.wide * HIGH / WIDE

    def _smallest(self):
        """The narrowest spot that still shows two lines of text, in the size that the person chose for all text."""
        wide, high = self.create_pango_layout("1920×1200").get_pixel_size()
        return max(wide + 12, math.ceil((2 * high + 10) * WIDE / HIGH))

    def _find_page(self, *_):
        """The page that the grid is on scrolls, and is what limits its height. That changes with the window, so the
        grid listens to the page from the moment it is there. Both go away together."""
        self.page = self.page or self.frame.get_parent() and self.frame.get_parent().get_ancestor(Gtk.ScrolledWindow)
        if self.page and not self.listens:
            self.listens = self.page.connect("size-allocate", self._sized)
            self._sized()

    def _height(self):
        """How much of the page there is for the grid and the empty computer below it, without the button between the two, from the grid's upper edge to the end of what can be seen.
        When much stands above the grid, the person has to scroll anyway, so not more than a third of the page is taken off for that."""
        if not self.page or (page := self.page.get_allocated_height()) <= 1:
            return 500                          # not on the screen yet
        above = self.frame.translate_coordinates(self.page.get_child(), 0, 0)
        above = above[1] + self.page.get_vadjustment().get_value() if above else 0
        return page - min(above, page / 3) - 2 * BELOW - self.remover.get_preferred_height()[1] - BELOW

    def _sized(self, *_):
        """As large as fits into the width of the page and into its height, together with the empty computer below the grid. If that were out of
        sight, nobody would find it, and it could not be dragged from there. When the squares cannot get any smaller, the grid scrolls."""
        width, both = self.frame.get_allocated_width() - 2, self._height()
        least = self._smallest()
        self.wide = max(least, min(max(WIDE, least), int((both - BELOW) / (self.rows() + 1) * WIDE / HIGH), width // self.columns() if width > 1 else WIDE))
        tall = max(both - self.high - BELOW, 2 * self.high)     # two rows are the least that something can be dragged in
        need = self.columns() * self.wide, math.ceil(self.rows() * self.high)
        seen = min(need[1], int(tall)) + 2 + (self.frame.get_hscrollbar().get_preferred_height()[1] if need[0] > width else 0)
        if (*self.get_size_request(), self.frame.get_size_request()[1]) != (*need, seen):
            GLib.idle_add(self._ask, need, seen)
            self.spare.fit()
        elif width > 1 and not self.placed:     # this computer in the middle of what can be seen
            self.placed = True
            GLib.idle_add(self._to_middle)
        self.queue_draw()

    def _ask(self, need, seen):
        self.set_size_request(*need)
        self.frame.set_size_request(-1, seen)
        return False

    def bars(self):
        return self.frame.get_hadjustment(), self.frame.get_vadjustment()

    def _show(self, spot, seen):
        """What was seen stays where it is, except that all of this spot has to be there."""
        if self.in_destruction() or None in self.bars():        # the page was left in the meantime
            return False
        for bar, value, at, size in zip(self.bars(), seen, self._corner(spot), (self.wide, self.high)):
            bar.set_value(value)
            bar.clamp_page(at, at + size)
        return False

    def _to_middle(self):
        """Scroll so that this computer is in the middle, where the person expects it."""
        if self.in_destruction() or None in self.bars():
            return False
        for bar, at, size in zip(self.bars(), self._corner(share.HERE), (self.wide, self.high)):
            bar.set_value(at + size / 2 - bar.get_page_size() / 2)
        return False

    def _at_edge(self):
        """Ten times a second while a screen is dragged. At the edge of what can be seen it scrolls, and at the grid's own edge the grid grows."""
        end = False
        for i, (bar, size) in enumerate(zip(self.bars(), (self.wide, self.high))):
            now, seen, last = bar.get_value(), bar.get_page_size(), bar.get_upper() - bar.get_page_size()
            at, sides = self.drag[2 + i] - now, ("left", "right") if i == 0 else ("top", "bottom")
            step = -size / 4 if at < size / 2 and now > 0 else size / 4 if at > seen - size / 2 and now < last - 1 else 0
            if step:
                bar.set_value(now + step)
                d = list(self.drag)             # the grid moves below the pointer, which is still at the same place of the screen
                d[2 + i] += bar.get_value() - now
                self.drag = tuple(d)
                self.over = self.spot_at(*d[2:])
                self.queue_draw()
                continue
            for side in sides:
                if self.over and sum(a * b for a, b in zip(self.over, share.SIDES[side])) == self.room[side] < share.FARTHEST:
                    end = True
                    if self.waited >= 5:
                        self.grow(side)
        self.waited = self.waited + 1 if end and self.waited < 5 else 0
        return True

    def grow(self, side):
        """One more row or column there, during a drag."""
        if self.held:                           # it has no place in the grid yet, so only the grid changes
            self.room[side] += 1
            self._sized()
            self.over = self.spot_at(*self.drag[2:])
            return
        old, spot = self.wide, self.vms[self.chosen]["spot"]
        corner = self._corner(spot)
        self.room[side] += 1
        self._sized()
        new, much = self._corner(spot), self.wide / old
        x, y, *now = self.drag                  # the screen stays with the pointer, held at the same place
        self.drag = new[0] + (x - corner[0]) * much, new[1] + (y - corner[1]) * much, *now
        self.over = self.spot_at(*now)

    def _stop(self):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0

    def _state(self, uuid):
        if uuid.startswith(share.EMPTY):
            return "click to set up"
        if uuid in share.doubles(self.vms, self.sizes):
            return "twice"
        size = self.sizes.get(uuid)
        return "has the mouse" if uuid == self.inside else "not in line" if uuid in share.out_of_reach(self.real()) else f"{size[0]}×{size[1]}" if size else "offline"

    def _tell(self, _w, x, y, _keyboard, tip):
        """The whole name, for which a square can be too small."""
        spot = self.spot_at(x, y)
        uuid = self.at(spot)
        if self.drag or not uuid and spot != share.HERE:
            return False
        tip.set_text(f"{self.vms[uuid]['name']}\n{self._state(uuid)}" if uuid else "This computer")
        tip.set_tip_area(self._area(spot))
        return True

    def _area(self, spot):
        area = Gdk.Rectangle()
        left, top = self._corner(spot)
        area.x, area.y, area.width, area.height = int(left), int(top), int(self.wide), int(self.high)
        return area

    # -- hands

    def spot_at(self, x, y):
        """The spot under the pointer, or None outside the grid."""
        spot = math.floor(x / self.wide) - self.room["left"], math.floor(y / self.high) - self.room["top"]
        return spot if self._has(spot) else None

    def _has(self, spot):
        return -self.room["left"] <= spot[0] <= self.room["right"] and -self.room["top"] <= spot[1] <= self.room["bottom"]

    def real(self):
        """Everything but what the pointer passes over: the empty squares, and a second square of a VM that is there already."""
        twice = share.doubles(self.vms, self.sizes)
        return {u: v for u, v in self.vms.items() if not u.startswith(share.EMPTY) and u not in twice}

    def carry(self, x, y, held):
        """The empty computer is dragged over the grid, or next to it. x, y: the pointer, seen from the grid's corner. held: where it holds the
        square. Next to what can be seen of the grid nothing lights up, and nothing scrolls or grows."""
        self.held, self.drag = held, (x, y, x, y)
        seen = all(bar.get_value() <= at < bar.get_value() + bar.get_page_size() for bar, at in zip(self.bars(), (x, y)))
        self.over = self.spot_at(x, y) if seen else None
        if not seen:
            self._stop()
        elif not self.timer:
            self.timer, self.waited = GLib.timeout_add(100, self._at_edge), 0
        self.queue_draw()

    def drop(self):
        """The empty computer is let go. It stays only in a free square."""
        spot, self.held, self.drag, self.over = self.over, None, None, None
        self._stop()
        self.queue_draw()
        if self._free(spot):
            self.on_new(spot)

    def _free(self, spot):
        return spot is not None and spot != share.HERE and not self.at(spot)

    def at(self, spot):
        return next((u for u, v in self.vms.items() if tuple(v["spot"]) == spot), None)

    def move(self, uuid, spot):
        """Put a screen on another place. If there is one already, the two change places, so that none can get lost behind another.

        The grid may grow at the top or on the left by that. It is then scrolled by as much, so that the squares stay where the eye is."""
        if spot is None or spot == share.HERE or tuple(self.vms[uuid]["spot"]) == spot:
            return
        if other := self.at(spot):
            self.vms[other]["spot"] = self.vms[uuid]["spot"]
        self.vms[uuid]["spot"] = list(spot)
        room, seen = dict(self.room), [bar.get_value() for bar in self.bars()]
        self.fit()
        more = (self.room["left"] - room["left"]) * self.wide, (self.room["top"] - room["top"]) * self.high
        GLib.idle_add(self._show, spot, [a + b for a, b in zip(seen, more)], priority=GLib.PRIORITY_LOW)
        self._describe()
        self.queue_draw()
        self.on_move(uuid, spot)

    def _press(self, _w, e):
        """Take hold of a screen. A click on a free place lets go of the chosen one. The right button opens a menu for the screen below it."""
        if e.button == 3 and e.type == Gdk.EventType.BUTTON_PRESS and not self.drag:
            self._menu(e)
            return True
        if e.button == 1 and e.type == Gdk.EventType.BUTTON_PRESS:
            self.grab_focus()
            self.choose(self.at(self.spot_at(e.x, e.y)))
            self.drag = (e.x, e.y, e.x, e.y) if self.chosen else None
            self.over = None
            self.queue_draw()
        return True

    def _motion(self, _w, e):
        """The screen follows the mouse, and the square below it lights up. At the edge a timer makes the grid grow, also while the mouse is held
        still."""
        if self.drag:
            self.drag = (*self.drag[:2], e.x, e.y)
            self.over = self.spot_at(e.x, e.y)
            if not self.timer:
                self.timer, self.waited = GLib.timeout_add(100, self._at_edge), 0
            self.queue_draw()
        point_with(self, "grabbing" if self.drag else "grab" if self.at(self.spot_at(e.x, e.y)) else "default")
        return True

    def _release(self, _w, e):
        """Let the screen go in the square below the mouse."""
        if self.drag and e.button == 1:
            still = max(abs(e.x - self.drag[0]), abs(e.y - self.drag[1])) < 6       # a click, with a hand that shakes a little
            self.drag, self.over = None, None
            self._stop()
            self.queue_draw()
            if still and self.chosen.startswith(share.EMPTY) and self.on_open:
                self.on_open(self.chosen)
                return True
            self.move(self.chosen, self.spot_at(e.x, e.y))
        return True

    def _key(self, _w, e):
        """The arrows move the chosen one. Without one, they go on to the next widget as everywhere. Enter opens its settings, or the
        setup of an empty square, and Delete removes the chosen one."""
        if e.keyval in DELETE and self.chosen:
            self.remove()
            return True
        if e.keyval in ENTER and self.chosen:
            self.edit()
            return True
        side = ARROWS.get(e.keyval)
        if not side or self.chosen not in self.vms:
            return False
        (x, y), (right, down) = self.vms[self.chosen]["spot"], share.SIDES[side]
        spot = x + right, y + down
        if spot == share.HERE:                  # over this computer
            spot = spot[0] + right, spot[1] + down
        if self._has(spot):
            self.move(self.chosen, spot)
        return True

    # -- the picture

    def _colours(self):
        """(the text's colour, the colour of what is chosen, a function for the colours of one square). They come from the theme, and those of the
        text are worked out for enough contrast on whatever is below them."""
        look = self.get_style_context()
        ink = look.get_color(Gtk.StateFlags.NORMAL)
        found, blue = look.lookup_color("theme_selected_bg_color")
        if not found:
            blue = Gdk.RGBA(0.21, 0.52, 0.89, 1)
        found, page = look.lookup_color("theme_bg_color")
        if not found:
            page = Gdk.RGBA(1, 1, 1, 1)

        def shade(colour, strength):            # on the page, and as readable as all other text
            return highlight(tuple(c * strength + p * (1 - strength) for c, p in zip((colour.red, colour.green, colour.blue), (page.red, page.green, page.blue))))
        return ink, blue, shade

    def _draw(self, _w, cr):
        """First the free squares, then this computer, then the others with the chosen one on top, and last the empty computer in the hand."""
        ink, blue, shade = self._colours()
        for x in range(-self.room["left"], self.room["right"] + 1):
            for y in range(-self.room["top"], self.room["bottom"] + 1):
                self._box(cr, *self._corner((x, y)))
                strong = self.drag and (x, y) == self.over and (self._free(self.over) if self.held else (x, y) != share.HERE)
                cr.set_source_rgba(*((blue.red, blue.green, blue.blue, 0.25) if strong else (ink.red, ink.green, ink.blue, 0.05)))
                cr.fill()
        self._screen(cr, *self._corner(share.HERE), "This computer", f"{HOST}", *shade(blue, 0.9))
        # The chosen one is on top. Its frame is always there, not only with the keyboard on the grid: the buttons below are about this one, and after
        # Add Deskflow it shows which one is new.
        for uuid, v in sorted(self.vms.items(), key=lambda i: i[0] == self.chosen):
            left, top = self._corner(v["spot"])
            if self.drag and not self.held and uuid == self.chosen:
                left, top = left + self.drag[2] - self.drag[0], top + self.drag[3] - self.drag[1]
            self._screen(cr, left, top, v["name"], self._state(uuid), *(shade(blue, 0.3) if uuid == self.inside else shade(ink, 0.18 if uuid in self.sizes else 0.09)),
                         blue if uuid == self.chosen else None, uuid.startswith(share.EMPTY))
        if self.held:
            self.empty_one(cr, self.drag[2] - self.held[0], self.drag[3] - self.held[1], True)
        return False

    def empty_one(self, cr, left, top, ring=False):
        """The empty computer, also in the strip below the grid. ring: it is in the hand or has the keyboard."""
        ink, blue, shade = self._colours()
        self._screen(cr, left, top, share.NEW, "drag me", *shade(ink, 0.09), blue if ring else None, True)

    def _corner(self, spot):
        return (spot[0] + self.room["left"]) * self.wide, (spot[1] + self.room["top"]) * self.high

    def _box(self, cr, left, top):
        """The outline of one square with round corners. It only makes the path. The caller fills or draws it."""
        gap = self.wide * 8 / WIDE
        x, y, w, h, r = left + gap / 2, top + gap / 2, self.wide - gap, self.high - gap, gap
        round_box(cr, x, y, w, h, r)

    def _screen(self, cr, left, top, name, below, fill, ink, ring=None, empty=False):
        """One screen with its name and its state. fill, ink: the colours of the area and the text. ring: the colour of a frame around the chosen
        one. empty: with a broken line around it, because nothing is behind it yet."""
        self._box(cr, left, top)
        cr.set_source_rgb(*fill)
        cr.fill_preserve()
        cr.set_source_rgba(*((ring.red, ring.green, ring.blue, 1) if ring else (*ink, 0.45)))
        cr.set_line_width(4 if ring else 1.5 if empty else 1)
        cr.set_dash([6, 4] if empty else [])
        cr.stroke()
        lines = [self.create_pango_layout(text) for text in (name, below)]      # in the size that the person chose for all text
        for words in lines:
            words.set_width((self.wide - 12) * Pango.SCALE)
            words.set_wrap(Pango.WrapMode.WORD_CHAR)
            words.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
            words.set_height(-1)
            words.set_alignment(Pango.Alignment.CENTER)
        one = lines[1].get_pixel_size()[1]
        if self.high - 8 < 3 * one and lines[0].is_ellipsized():     # the name matters more. The colour and a touch of the pointer tell the rest
            lines.pop()
        lines[0].set_height(-2)                 # names of VMs often differ only at the end
        y = top + (self.high - sum(words.get_pixel_size()[1] for words in lines)) / 2
        for words in lines:
            cr.set_source_rgba(*ink, 1)
            cr.move_to(left + 6, y)
            PangoCairo.show_layout(cr, words)
            y += words.get_pixel_size()[1]


class Spare(Gtk.DrawingArea):
    """The empty computer below the grid, with a text that says what it is for. The person drags it into a free square, and it is set up there.

    While the button is held, the mouse stays with this strip, also over the grid. So the strip tells the grid where the pointer is. Both draw the
    square in the hand, each as much as lies within it, and together that looks like one square on its way."""

    PURPOSE = "Add a VM or another computer: drag this square into a free place in the grid. Its setup opens when you let go."

    def __init__(self, grid):
        super().__init__(can_focus=True, halign=Gtk.Align.FILL)
        self.grid, self.held, self.at = grid, None, (0, 0)
        self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK | Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.KEY_PRESS_MASK)
        for signal, fn in (("draw", self._draw), ("button-press-event", self._press), ("motion-notify-event", self._motion),
                           ("button-release-event", self._release), ("key-press-event", self._key), ("grab-broken-event", self._lost)):
            self.connect(signal, fn)
        self.get_accessible().set_name("New computer")
        self.get_accessible().set_description("Drag it into a free square of the grid, or press Enter to put it into the first free one.")

    def fit(self):
        """As high as the squares of the grid, which change with the window."""
        GLib.idle_add(lambda: self.set_size_request(math.ceil(self.grid.wide), math.ceil(self.grid.high)) and False)

    def _on_it(self, e):
        return 0 <= e.x < self.grid.wide and 0 <= e.y < self.grid.high

    def _press(self, _w, e):
        if e.button == 1 and e.type == Gdk.EventType.BUTTON_PRESS and self._on_it(e):
            self.grab_focus()
            self.held = self.at = e.x, e.y
            self.queue_draw()
        return True

    def _motion(self, _w, e):
        if self.held:
            self.at = e.x, e.y
            if there := self.translate_coordinates(self.grid, int(e.x), int(e.y)):
                self.grid.carry(*there, self.held)
            self.queue_draw()
        point_with(self, "grabbing" if self.held else "grab" if self._on_it(e) else "default")
        return True

    def _release(self, _w, e):
        if self.held and e.button == 1:
            self.held = None
            self.queue_draw()
            self.grid.drop()
        return True

    def _lost(self, *_):
        """Something else took the mouse in the middle of it, such as the desktop. Then nothing is dropped anywhere."""
        if self.held:
            self.held, self.grid.over = None, None
            self.queue_draw()
            self.grid.drop()
        return False

    def _key(self, _w, e):
        """Without a mouse: Enter puts it into the first free square, and the arrows can move it from there."""
        if e.keyval not in ENTER:
            return False
        self.grid.on_new(tuple(share.free_spot(self.grid.vms)))
        return True

    def _draw(self, _w, cr):
        """The text stands beside the square, and the square in the hand goes over it."""
        words, left = self.create_pango_layout(self.PURPOSE), self.grid.wide + 14
        words.set_width(int(max(self.get_allocated_width() - left, 80)) * Pango.SCALE)
        words.set_wrap(Pango.WrapMode.WORD_CHAR)
        ink = self.get_style_context().get_color(Gtk.StateFlags.NORMAL)
        cr.set_source_rgba(ink.red, ink.green, ink.blue, 1)
        cr.move_to(left, max((self.get_allocated_height() - words.get_pixel_size()[1]) / 2, 0))
        PangoCairo.show_layout(cr, words)
        x, y = (self.at[0] - self.held[0], self.at[1] - self.held[1]) if self.held else (0, 0)
        self.grid.empty_one(cr, x, y, self.held or self.has_focus())
        return False
