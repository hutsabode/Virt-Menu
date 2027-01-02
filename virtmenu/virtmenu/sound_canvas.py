"""The patchbay: a qjackctl-style graph of every device, app, VM and JACK client. This is graphview.py of Patchwire 2.2.0, by the same person as virtual-virtman, line by line in GTK
and cairo in the place of Qt. All sizes, colours and mouse actions are Patchwire's, and should stay so: the person wants this graph to be a copy of that one.

* Drag from a port to a port to connect them.
* Drag from a port onto a box to connect every matching channel at once.
* Double-click a cable (or select it and press Delete) to disconnect it.
* Right-click boxes, ports and cables for more.
* Drag the background to move the view. With Shift, that selects boxes.
"""
import math
import time
from types import SimpleNamespace

import cairo
from gi.repository import Gdk, GLib, Gtk, Pango, PangoCairo

from . import patch_layout, sound_graph

W = 230
HEAD = 46
ROW = 19
RADIUS = 5
GAP = 16                                        # the least distance between two boxes
GRID = 40
SLOW_FOR, SLOW_EVERY = 60, 2                    # seconds: for how long the meters move seldom after the desktop was slow to take a drawing, and how often they move then, see set_peaks()
TIDY_SECONDS = 0.3                              # the longest that Auto-arrange may move boxes off cables. It runs on the window's thread, so the window stands still meanwhile
MIN_Z, MAX_Z = 0.1, 4.0
METER = (8, 37, W - 16, 5)                      # where the level is shown in a box: left, top, width, height
FONT, SMALL = 9.5, 8                            # points


def rgb(text):
    return tuple(int(text[i:i + 2], 16) / 255 for i in (1, 3, 5))


COL = {k: rgb(v) for k, v in {
    "bg": "#1e2127", "grid": "#262a31", "box": "#2c313a", "box_sel": "#3a4150", "border": "#4b5263", "text": "#e6e6e6", "dim": "#9aa1ad", "audio": "#7ec16e", "midi": "#e06c75", "other": "#c8a2e0",
    "monitor": "#5d8a55", "sink": "#4a90d9", "source": "#d19a66", "stream": "#56b6c2", "jack": "#c678dd", "virtual": "#98c379", "fx": "#e5c07b", "mute": "#e06c75", "solo": "#e5c07b",
    "default": "#61afef", "well": "#15171b"}.items()}


def lighter(c, by=1.5):
    """What Qt's QColor.lighter() gives: brighter, and when that is no longer possible, paler."""
    top, low = max(c), min(c)
    if not top:
        return c
    full, new = (top - low) / top, top * by
    pale = max(full - max(new - 1, 0), 0)
    new = min(new, 1)
    return tuple(new * (1 - pale * ((top - x) / (top - low) if top > low else 0)) for x in c)


def darker(c, by=1.3):
    return tuple(x / by for x in c)


def port_name(item, side, channel):
    """What stands at a port."""
    c = channel.removeprefix(sound_graph.MIDI)
    return f"monitor {c}" if side == "out" and channel in item.copies and item.group == "out" else c


class Canvas(Gtk.DrawingArea):
    """The drawing. page: the window's part, which is told what the person does, see SoundGraphPages in sound_graph_page.py."""

    def __init__(self, page):
        super().__init__(can_focus=True, hexpand=True, vexpand=True, height_request=240)
        self.page = page
        self.boxes, self.cables, self.places = {}, {}, {}       # as sound_items.picture() gives them, and {key: (x, y)}
        self.selected = set()                   # the keys of boxes and cables
        self.hover = None                       # the port or cable below the mouse, as hit() gives it
        self.zoom, self.shift = 1.0, (0.0, 0.0)
        self.fitted = self.own_view = self.by_hand = False
        self.act = None                         # what the mouse is doing: ("cable", key, side, channel), ("box", x, y, {key: place before}), ("view", x, y, whether it moved) or ("select", x, y)
        self.mouse = (0, 0)
        self.still = None                       # the picture of all but the levels, with its size, see _draw()
        self.levels = {}                        # node -> [peak of each channel]
        self.solo = None                        # the key of the box that is heard alone
        self.soon, self.size = 0, (0, 0)
        self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK | Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.SCROLL_MASK | Gdk.EventMask.SMOOTH_SCROLL_MASK |
                        Gdk.EventMask.KEY_PRESS_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        for name, fn in (("draw", self._draw), ("button-press-event", self._press), ("button-release-event", self._release), ("motion-notify-event", self._move), ("scroll-event", self._scroll),
                         ("key-press-event", self._key), ("size-allocate", self._sized), ("leave-notify-event", lambda _w, _e: self._over(None))):
            self.connect(name, fn)
        self.get_accessible().set_name("Sound graph. The panel beside it shows the selected box")

    # --------------------------------------------------------- sync with the model

    @staticmethod
    def height(item):
        return HEAD + max(len(item.ins), len(item.outs), 1) * ROW + 6

    def spot(self, key, side, channel):
        """Where a port is in the drawing."""
        x, y = self.places[key]
        names = list(self.boxes[key].ins if side == "in" else self.boxes[key].outs)
        return x + (0 if side == "in" else W), y + HEAD + (names.index(channel) if channel in names else 0) * ROW + ROW / 2

    def show_world(self, boxes, cables, places):
        """New contents. Boxes stay where they are."""
        self.boxes, self.cables = boxes, cables
        first = not self.places
        self.by_hand = bool(places)
        self.places.update({k: tuple(v) for k, v in places.items() if k not in self.places})
        if first and boxes and not places:
            self.arrange(tell=False)
        for k, item in boxes.items():
            if k not in self.places:
                self.places[k] = self._free_spot(item)
        # New boxes, boxes that grew, or restored positions must not overlap. Not while the person holds one, which may pass over others
        if not (self.act and self.act[0] == "box"):
            self.settle()
        self.selected &= {*boxes, *cables}
        if not self.fitted:
            self.fit()
        self.queue_draw()

    def _free_spot(self, item):
        """Where a box goes that came just now: below those of its kind. Patchwire always takes the columns that it starts with, but after Auto-arrange those are somewhere else, and the new box could be
        outside of the window. So it goes where the others of its kind are now, if there are any."""
        col = 0 if item.group == "in" else 1 if item.group == "play" or item.colour == "jack" and item.group != "out" else 2 if item.group == "record" or item.colour == "fx" else 3 if item.group == "out" else 1
        x, y = col * (W + 110), 0.0
        x = next((self.places[k][0] for k, i in self.boxes.items() if k != item.key and k in self.places and item.group and i.group == item.group), x)
        for k, (px, py) in self.places.items():
            if k != item.key and k in self.boxes and abs(px - x) < W:
                y = max(y, py + self.height(self.boxes[k]) + 24)
        return x, y

    # ---- keeping boxes apart ----

    def _hits(self, x, y, h, others):
        return any(x - GAP < ox + W and ox < x + W + GAP and y - GAP < oy + oh and oy < y + h + GAP for ox, oy, oh in others)

    def nearest_free(self, x, y, h, others):
        """The free spot closest to where the box is now, at least GAP away from every other box."""
        if not self._hits(x, y, h, others):
            return x, y
        xs, ys = {x}, {y}
        for ox, oy, oh in others:
            xs.update((ox - W - GAP - 1, ox + W + GAP + 1))
            ys.update((oy - h - GAP - 1, oy + oh + GAP + 1))
        for _far, nx, ny in sorted(((nx - x) ** 2 + (ny - y) ** 2, nx, ny) for nx in xs for ny in ys):
            if not self._hits(nx, ny, h, others):
                return nx, ny
        return x, max(oy + oh for _ox, oy, oh in others) + GAP + 1

    def settle(self, last=()):
        """Move boxes so none overlap. Boxes in `last` (the ones just dropped) give way; otherwise the newest box gives way."""
        placed = []
        for k in sorted(self.boxes, key=lambda k: k in last):
            h = self.height(self.boxes[k])
            x, y = self.places[k] = self.nearest_free(*self.places[k], h, placed)
            placed.append((x, y, h))

    def arrange(self, tell=True):
        """Auto-arrange for the fewest crossing cables, in the shape of the window, then centre and fit."""
        a = self.get_allocation()
        ids = {k: (i.node, k) for k, i in self.boxes.items()}       # in the order of their numbers, as in Patchwire
        items = {}
        for k, i in self.boxes.items():
            ports = {(k, side, c): SimpleNamespace(pos=lambda n=n: SimpleNamespace(y=lambda: HEAD + n * ROW + ROW / 2)) for side, names in (("in", i.ins), ("out", i.outs)) for n, c in enumerate(names)}
            x, y = self.places.get(k, (0, 0))
            node = SimpleNamespace(is_stream=i.group in ("play", "record"), is_sink=i.group == "out", is_source=i.group == "in", label=i.label)
            items[ids[k]] = SimpleNamespace(ports=ports, height=self.height(i), node=node, pos=lambda x=x, y=y: SimpleNamespace(x=lambda: x, y=lambda: y))
        links = {c: SimpleNamespace(out_node=ids[c[0]], in_node=ids[c[2]], out_port=(c[0], "out", c[1]), in_port=(c[2], "in", c[3])) for c in self.cables if c[0] in ids and c[2] in ids}
        shape = a.width / max(a.height, 1) if a.width > 50 and a.height > 50 else 1.0
        got, before, after = patch_layout.arrange(items, SimpleNamespace(links=links), target=shape, seconds=TIDY_SECONDS)
        self.places.update({k: got[i] for k, i in ids.items()})
        self.settle()
        self.fit()
        if tell:
            under = patch_layout.LAST
            self.page.say(f"Arranged {len(got)} boxes in {len({round(x) for x, _y in got.values()})} columns: crossing cables {before} → {after}" +
                          (f", cables behind boxes {under['covered_before']} → {under['covered_after']}" if under["covered_before"] else ""))

    def _sized(self, *_):
        """The window has another size. As long as nobody has placed a box or moved the view, both follow it."""
        a = self.get_allocation()
        if (a.width, a.height) == self.size:
            return
        self.size = a.width, a.height
        if not self.own_view:
            self.fit()
        if self.boxes and not self.by_hand and not self.own_view and not self.soon:

            def now():
                self.soon = 0
                if self.get_mapped() and not self.act and not self.by_hand and not self.own_view:
                    self.arrange(tell=False)
                return False
            self.soon = GLib.timeout_add(200, now)      # once, when the border of the window rests, and not at each step

    # --------------------------------------------------------- the view

    def one(self):
        """The zoom that is called 100 %. Like Qt, it follows the size that the desktop gives to text, and GTK itself does the rest on a monitor with a scale."""
        return max(self.get_screen().get_resolution(), 48) / 96

    def bounds(self):
        """The room that all boxes take: (left, top, right, bottom)."""
        at = [(*self.places[k], self.height(i)) for k, i in self.boxes.items()]
        return (min(x for x, _y, _h in at) - 8, min(y for _x, y, _h in at) - 2, max(x for x, _y, _h in at) + W + 8, max(y + h for _x, y, h in at) + 2) if at else (0, 0, W, 100)

    def set_zoom(self, z, around=None):
        """z: 1.0 for 100 %. around: the place in the window that stays, the middle if None."""
        a = self.get_allocation()
        x, y = around or (a.width / 2, a.height / 2)
        new = min(max(z, MIN_Z), MAX_Z) * self.one()
        self.shift = x - (x - self.shift[0]) * new / self.zoom, y - (y - self.shift[1]) * new / self.zoom
        self.zoom, self.own_view = new, True
        self.page.sound_zoomed(self.zoom / self.one())
        self.queue_draw()

    def center(self):
        """Centre the drawing in the window without changing the zoom."""
        a, (x0, y0, x1, y1) = self.get_allocation(), self.bounds()
        self.shift = a.width / 2 - (x0 + x1) / 2 * self.zoom, a.height / 2 - (y0 + y1) / 2 * self.zoom
        self.queue_draw()

    def fit(self):
        """Show everything, not larger than 100 %."""
        a, (x0, y0, x1, y1) = self.get_allocation(), self.bounds()
        if a.width < 50 or not self.boxes:
            return
        self.zoom = max(min(a.width / (x1 - x0 + 80), a.height / (y1 - y0 + 80), self.one()), MIN_Z * self.one())
        self.fitted, self.own_view = True, False
        self.page.sound_zoomed(self.zoom / self.one())
        self.center()

    # --------------------------------------------------------- drawing

    def queue_draw(self):
        """Something changed, so everything is drawn anew. The levels alone need less, see set_peaks()."""
        self.still = None
        super().queue_draw()

    def set_peaks(self, levels):
        """New levels. Only the meters that look different are drawn."""
        keeper = getattr(self.get_toplevel(), "keeper", None)       # Direct Access was in this window once, so GTK draws it with OpenGL from then on, see unseen_window.py
        if keeper:
            # When the desktop was slow to take a drawing within the last minute, the meters move seldom, so that they leave it the time. The keeper alone is not enough here: in the window that has the keyboard, it
            # tries full speed again after 1.5 seconds, and with meters that want to be drawn twenty times a second, each of those tries was another second in which the program stood still
            now = time.monotonic()
            if keeper.pace.stops and now - keeper.pace.since < SLOW_FOR and now - keeper.pace.drew < SLOW_EVERY:
                return
        old, self.levels = self.levels, levels
        for k, i in self.boxes.items():
            if i.node and [self._long(p) for p in old.get(i.node, ())] != [self._long(p) for p in levels.get(i.node, ())]:
                if keeper:
                    # All of the window or nothing: for a part of it, GTK can draw straight into the picture that is on the screen, when XWayland gives the older ones back late, and the graph may come and go.
                    # It is no more work, as GTK hands over the whole window in any case
                    self.get_toplevel().queue_draw()
                    return
                x, y = self.places[k]
                self.queue_draw_area(int((x + METER[0]) * self.zoom + self.shift[0]) - 1, int((y + METER[1]) * self.zoom + self.shift[1]) - 1, int(METER[2] * self.zoom) + 3, int(METER[3] * self.zoom) + 3)

    def _long(self, peak):
        """How long the bar of a level is, in pixels of the screen. sqrt: closer to perceived loudness."""
        return round(METER[2] * min(1.0, peak ** 0.5) * self.zoom * self.get_scale_factor())

    def _draw(self, _w, cr):
        """The drawing is kept as a picture. The levels go on top of it, twenty times a second, without drawing every box and letter again."""
        a, k = self.get_allocation(), self.get_scale_factor()
        if self.still is None or self.still[1:] != (a.width, a.height, k):
            # Made by cairo itself. The window's own create_similar_image_surface() fails on Ubuntu 24.04, whose Python does not know one of cairo's formats
            picture = cairo.ImageSurface(cairo.FORMAT_RGB24, a.width * k, a.height * k)
            picture.set_device_scale(k, k)
            self._still(cairo.Context(picture))
            self.still = picture, a.width, a.height, k
        cr.set_source_surface(self.still[0], 0, 0)
        cr.paint()
        cr.translate(*self.shift)
        cr.scale(self.zoom, self.zoom)
        for key, i in self.boxes.items():
            peaks = self.levels.get(i.node)
            if not peaks or not i.node:
                continue
            x, y, h = self.places[key][0] + METER[0], self.places[key][1] + METER[1], METER[3] / len(peaks)
            for n, pk in enumerate(peaks):
                cr.set_source_rgb(*COL["dim" if i.muted else "audio" if pk < 0.7 else "solo" if pk < 0.95 else "mute"])
                cr.rectangle(x, y + n * h, METER[2] * min(1.0, pk ** 0.5), max(1.0, h - 0.5))
                cr.fill()
        # A box that lies on top of another one, because it is being moved, covers that one's meter only with the next full drawing, and that comes with every move
        return False

    def _text(self, cr, words, x, y, wide, high, size=FONT, bold=False, side="left", cut="end"):
        """A line of text in the middle of the height of a rectangle. It ends with … where there is no more room."""
        look = self.create_pango_layout(words)
        font = self.get_style_context().get_font(Gtk.StateFlags.NORMAL).copy()
        font.set_absolute_size(size * 96 / 72 * Pango.SCALE)
        font.set_weight(Pango.Weight.BOLD if bold else Pango.Weight.NORMAL)
        look.set_font_description(font)
        look.set_width(int(wide * Pango.SCALE))
        look.set_ellipsize(Pango.EllipsizeMode.START if cut == "start" else Pango.EllipsizeMode.END)
        look.set_alignment({"left": Pango.Alignment.LEFT, "right": Pango.Alignment.RIGHT, "middle": Pango.Alignment.CENTER}[side])
        cr.move_to(x, y + (high - look.get_size()[1] / Pango.SCALE) / 2)
        PangoCairo.show_layout(cr, look)
        cr.new_path()

    @staticmethod
    def _round(cr, x, y, w, h, r):
        cr.new_sub_path()
        for cx, cy, turn in ((x + w - r, y + r, -0.5), (x + w - r, y + h - r, 0), (x + r, y + h - r, 0.5), (x + r, y + r, 1)):
            cr.arc(cx, cy, r, turn * math.pi, (turn + 0.5) * math.pi)
        cr.close_path()

    @staticmethod
    def _curve(p1, p2):
        """The four points of a cable."""
        dx = max(60.0, abs(p2[0] - p1[0]) * 0.5)
        return p1, (p1[0] + dx, p1[1]), (p2[0] - dx, p2[1]), p2

    def way(self, cable):
        a, ca, b, cb = cable
        return self._curve(self.spot(a, "out", ca), self.spot(b, "in", cb))

    def port_colour(self, key, channel):
        i = self.boxes[key]
        return COL["midi" if channel.startswith(sound_graph.MIDI) else "monitor" if channel in i.copies else "audio"]

    def _still(self, cr):
        a = self.get_allocation()
        cr.set_source_rgb(*COL["bg"])
        cr.paint()
        cr.save()
        cr.translate(*self.shift)
        cr.scale(self.zoom, self.zoom)
        cr.set_source_rgb(*COL["grid"])
        cr.set_line_width(1)
        (left, top), (right, bottom) = (((x - self.shift[0]) / self.zoom, (y - self.shift[1]) / self.zoom) for x, y in ((0, 0), (a.width, a.height)))
        for n in range(math.floor(left / GRID), math.ceil(right / GRID) + 1):
            cr.move_to(n * GRID, top)
            cr.line_to(n * GRID, bottom)
        for n in range(math.floor(top / GRID), math.ceil(bottom / GRID) + 1):
            cr.move_to(left, n * GRID)
            cr.line_to(right, n * GRID)
        cr.stroke()
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        for cable, state in self.cables.items():
            if cable[0] in self.boxes and cable[2] in self.boxes:
                c, marked = self.port_colour(cable[0], cable[1]), cable in self.selected or self.hover == ("cable", cable)
                c = darker(c, 1.6) if state != "on" else c      # muted, or an end isn't here
                cr.set_source_rgb(*(lighter(c) if marked else c))
                cr.set_line_width(3.2 if marked else 2.0)
                p = self.way(cable)
                cr.move_to(*p[0])
                cr.curve_to(*p[1], *p[2], *p[3])
                cr.stroke()
        cr.set_line_cap(cairo.LINE_CAP_BUTT)
        for key, item in self.boxes.items():
            self._box(cr, key, item)
        if self.act and self.act[0] == "cable" and self.act[1] in self.boxes:
            _what, key, side, channel = self.act
            ends = (self.spot(key, side, channel), self.mouse)
            p = self._curve(*(ends if side == "out" else ends[::-1]))
            cr.set_source_rgb(*COL["text"])
            cr.set_line_width(2)
            cr.set_dash([8, 4])
            cr.move_to(*p[0])
            cr.curve_to(*p[1], *p[2], *p[3])
            cr.stroke()
            cr.set_dash([])
        if self.act and self.act[0] == "select":
            x, y = self.act[1:3]
            cr.rectangle(x, y, self.mouse[0] - x, self.mouse[1] - y)
            cr.set_source_rgba(*COL["sink"], 0.2)
            cr.fill_preserve()
            cr.set_source_rgb(*COL["sink"])
            cr.set_line_width(1 / self.zoom)
            cr.stroke()
        cr.restore()

    @staticmethod
    def buttons(item):
        """The small buttons in the head of a box: {name: (x, y, width, height)}."""
        out, x = {}, W - 8
        for name in ((["default"] if item.group in ("out", "in") else []) + ["solo", "mute"]) if item.loud and item.here else ():
            x -= 20
            out[name] = (x, 6, 18, 16)
        return out

    def _box(self, cr, key, item):
        x, y = self.places[key]
        chosen, accent, high = key in self.selected, COL[item.colour], self.height(item)
        cr.save()
        cr.translate(x, y)
        if not item.here:
            cr.push_group()
        self._round(cr, 0, 0, W, high, 6)
        cr.set_source_rgb(*COL["box_sel" if chosen else "box"])
        cr.fill_preserve()
        cr.set_source_rgb(*(accent if chosen else COL["border"]))
        cr.set_line_width(2 if chosen else 1)
        cr.stroke()
        self._round(cr, 0, 0, W, 4, 2)          # coloured header strip
        cr.set_source_rgb(*accent)
        cr.fill()
        rects = self.buttons(item)
        cr.set_source_rgb(*COL["text"])
        self._text(cr, item.label, 8, 6, W - 16 - 20 * len(rects), 16, bold=True)
        cr.set_source_rgb(*COL["dim"])
        self._text(cr, item.words + (f" · {item.channels} ch" if item.channels else "") + (f" · {round(item.volume * 100)}%" if item.loud else ""), 8, 21, W - 16, 13, SMALL)
        for name, (bx, by, bw, bh) in rects.items():
            on = {"mute": item.muted, "solo": self.solo == key, "default": item.default}[name]
            self._round(cr, bx, by, bw, bh, 3)
            if on:
                cr.set_source_rgb(*COL[name])
                cr.fill_preserve()
            cr.set_source_rgb(*COL[name if on else "border"])
            cr.set_line_width(1)
            cr.stroke()
            cr.set_source_rgb(*COL["bg" if on else "dim"])
            self._text(cr, {"mute": "M", "solo": "S", "default": "★"}[name], bx, by, bw, bh, SMALL, side="middle")
        cr.set_source_rgb(*COL["well"])         # level meter
        cr.rectangle(*METER)
        cr.fill()
        half = W / 2 - 14
        for side, names in (("in", item.ins), ("out", item.outs)):
            for n, c in enumerate(names):
                py = HEAD + n * ROW + ROW / 2
                words = self.page.sound_rules["ports"].get(f"{item.base}\t{side}\t{c}") or port_name(item, side, c)
                cr.set_source_rgb(*COL["dim" if c in item.copies and item.group == "out" and side == "out" else "text"])
                self._text(cr, words, 12 if side == "in" else W - 12 - half, py - ROW / 2, half, ROW, side="left" if side == "in" else "right", cut="end" if side == "in" else "start")
                colour, over = COL["midi" if c.startswith(sound_graph.MIDI) else "monitor" if side == "out" and c in item.copies else "audio"], self.hover == ("port", key, side, c)
                cr.arc(0 if side == "in" else W, py, RADIUS + (1.5 if over else 0), 0, 2 * math.pi)
                cr.set_source_rgb(*(lighter(colour, 1.3) if over else colour))
                cr.fill_preserve()
                cr.set_source_rgb(*(lighter(colour) if over else darker(colour)))
                cr.set_line_width(1.5)
                cr.stroke()
        if not item.here:
            cr.pop_group_to_source()
            cr.paint_with_alpha(0.5)
        cr.restore()

    # --------------------------------------------------------- the mouse and the keyboard

    def at(self, e):
        """The place of a mouse event in the drawing."""
        return (e.x - self.shift[0]) / self.zoom, (e.y - self.shift[1]) / self.zoom

    def hit(self, x, y):
        """What is there: ("port", key, side, channel), ("button", key, name), ("box", key), ("cable", cable) or None. What is drawn last lies on top."""
        for key in reversed(list(self.boxes)):
            item, (bx, by) = self.boxes[key], self.places[key]
            for side, names in (("out", item.outs), ("in", item.ins)):
                for c in names:
                    px, py = self.spot(key, side, c)
                    if max(abs(px - x), abs(py - y)) <= RADIUS + 3:
                        return "port", key, side, c
            if bx <= x <= bx + W and by <= y <= by + self.height(item):
                for name, (rx, ry, rw, rh) in self.buttons(item).items():
                    if rx <= x - bx <= rx + rw and ry <= y - by <= ry + rh:
                        return "button", key, name
                return "box", key
        for cable in self.cables:
            if cable[0] in self.boxes and cable[2] in self.boxes:
                p = self.way(cable)
                if not min(q[0] for q in p) - 5 <= x <= max(q[0] for q in p) + 5 or not min(p[0][1], p[3][1]) - 5 <= y <= max(p[0][1], p[3][1]) + 5:
                    continue
                last = p[0]
                for i in range(1, 41):          # the distance from each short piece of the curve
                    t, m = i / 40, 1 - i / 40
                    now = tuple(m ** 3 * p[0][j] + 3 * m * m * t * p[1][j] + 3 * m * t * t * p[2][j] + t ** 3 * p[3][j] for j in (0, 1))
                    dx, dy = now[0] - last[0], now[1] - last[1]
                    part = min(max(((x - last[0]) * dx + (y - last[1]) * dy) / (dx * dx + dy * dy or 1), 0), 1)
                    if math.hypot(last[0] + part * dx - x, last[1] + part * dy - y) <= 5:
                        return "cable", cable
                    last = now
        return None

    def _over(self, found):
        """The mouse is above something else now."""
        new = found if found and found[0] in ("port", "cable") else None
        if new != self.hover:
            self.hover = new
            if self.get_window():
                self.get_window().set_cursor(Gdk.Cursor.new_from_name(self.get_display(), "crosshair") if new and new[0] == "port" else None)
            self.queue_draw()

    def select(self, *keys):
        self.selected = set(keys)
        self.queue_draw()
        self.page.sound_mixer()

    def _press(self, _w, e):
        self.grab_focus()
        x, y = self.mouse = self.at(e)
        found = self.hit(x, y)
        if e.type == Gdk.EventType.DOUBLE_BUTTON_PRESS and e.button == 1 and found and found[0] == "cable":
            self.act = None
            self.page.sound_unplug(found[1])
            return True
        if e.type != Gdk.EventType.BUTTON_PRESS:
            return True
        what = found[1] if found else None
        if e.button == 3:
            if found and what not in self.selected and found[0] != "port":
                self.select(what)
            self.page.sound_popup(found, e)
        elif e.button == 2:
            self.act = ("view", e.x, e.y, True)
        elif e.button == 1 and not found:
            self.act = ("select", x, y) if e.state & Gdk.ModifierType.SHIFT_MASK else ("view", e.x, e.y, False)
        elif e.button == 1 and found[0] == "port":
            self.act = ("cable", *found[1:])
        elif e.button == 1 and found[0] == "button":
            self.page.sound_button(what, found[2])
        elif e.button == 1:
            if e.state & Gdk.ModifierType.CONTROL_MASK:
                self.select(*self.selected ^ {what})
            elif what not in self.selected:
                self.select(what)
            if found[0] == "box" and what in self.selected:
                self.act = ("box", x, y, {k: self.places[k] for k in self.selected if k in self.boxes})
        return True

    def _move(self, _w, e):
        self.mouse = self.at(e)
        if self.act is None:
            self._over(self.hit(*self.mouse))
            return True
        if self.act[0] == "box":
            _what, x, y, before = self.act
            for k, (px, py) in before.items():
                if k in self.boxes:
                    self.places[k] = px + self.mouse[0] - x, py + self.mouse[1] - y
        elif self.act[0] == "view":
            _what, x, y, moved = self.act
            if not moved and abs(e.x - x) + abs(e.y - y) < 4:
                return True
            self.shift, self.own_view = (self.shift[0] + e.x - x, self.shift[1] + e.y - y), True
            self.act = ("view", e.x, e.y, True)
        elif self.act[0] == "cable":
            found = self.hit(*self.mouse)
            self.hover = found if found and found[0] == "port" else None
        self.queue_draw()
        return True

    def _release(self, _w, e):
        act, self.act = self.act, None
        if act is None:
            return True
        x, y = self.at(e)
        if act[0] == "view" and not act[3]:
            self.select()                       # a plain click on the background
        elif act[0] == "select":
            x0, x1, y0, y1 = min(act[1], x), max(act[1], x), min(act[2], y), max(act[2], y)
            self.select(*(k for k, i in self.boxes.items() if self.places[k][0] < x1 and x0 < self.places[k][0] + W and self.places[k][1] < y1 and y0 < self.places[k][1] + self.height(i)))
        elif act[0] == "box" and any(self.places.get(k) != p for k, p in act[3].items()):
            self.settle(last=act[3])            # one dropped on another snaps to the nearest free place
            self.by_hand = True
            self.page.sound_places({k: [round(v) for v in p] for k, p in self.places.items()})
        elif act[0] == "cable":
            goal = self.hit(x, y)
            self.dropped(act[1:], goal)
        self.queue_draw()
        return True

    def dropped(self, start, goal):
        """A cable was drawn from a port to what lies below the mouse."""
        key, side, channel = start
        if goal and goal[0] == "port" and goal[1:] != start:
            if goal[2] != side:
                (a, _s, ca), (b, _t, cb) = (start, goal[1:]) if side == "out" else (goal[1:], start)
                self.page.sound_plug(a, b, [(ca, cb)])
        elif goal and goal[0] in ("box", "button") and goal[1] != key:
            self.page.sound_plug(*((key, goal[1]) if side == "out" else (goal[1], key)))

    def _scroll(self, _w, e):
        """The wheel zooms around the mouse."""
        ok, _dx, dy = e.get_scroll_deltas()
        step = -dy if ok else {Gdk.ScrollDirection.UP: 1, Gdk.ScrollDirection.DOWN: -1}.get(e.direction, 0)
        if step:
            self.set_zoom(self.zoom / self.one() * 1.0015 ** (120 * step), (e.x, e.y))
        return True

    def _key(self, _w, e):
        key, ctrl = e.keyval, e.state & Gdk.ModifierType.CONTROL_MASK
        if e.state & Gdk.ModifierType.MOD1_MASK:
            return False
        if key in (Gdk.KEY_Delete, Gdk.KEY_BackSpace) and not ctrl:
            for cable in [c for c in self.selected if isinstance(c, tuple)]:
                self.page.sound_unplug(cable)
        elif key == Gdk.KEY_H and not ctrl:
            self.page.sound_show_all()
        elif key == Gdk.KEY_h and not ctrl:
            self.page.sound_hide([k for k in self.selected if isinstance(k, str)])
        elif ctrl and key in (Gdk.KEY_plus, Gdk.KEY_equal, Gdk.KEY_KP_Add, Gdk.KEY_minus, Gdk.KEY_KP_Subtract):
            self.set_zoom(self.zoom / self.one() * (1 / 1.2 if key in (Gdk.KEY_minus, Gdk.KEY_KP_Subtract) else 1.2))
        elif ctrl and key in (Gdk.KEY_0, Gdk.KEY_KP_0):
            self.set_zoom(1.0)
        elif key == Gdk.KEY_f:                  # with Ctrl and without
            self.fit()
        elif ctrl and key == Gdk.KEY_l:
            self.page.sound_arrange()
        else:
            return False
        return True
