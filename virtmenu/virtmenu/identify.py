"""Identify: which of the VM's screens is which.

For a few seconds, a label stands on each screen that virtual-virtman shows, with the name of the VM, because it is easy to have another one open
than one thinks, and with its number, the monitor's own name, the graphics card and the resolution. It is the same for every VM and every display, in the window and in full screen.

What a label says is worked out by plain functions without GTK, so that it can be tested. What monitor hangs on which card can only be known
inside the VM once a card belongs to it, so all of it comes from the helper there, see pic_names() in helper/picture.h.
"""
import re
import textwrap
import time

import cairo
import gi

gi.require_version("PangoCairo", "1.0")
from gi.repository import GLib, Gtk, Pango, PangoCairo  # noqa: E402

from .names import ADD_HELPER  # noqa: E402

SECONDS = 5                                     # long enough to read four short lines, and then they are out of the way again
MAKERS = {"amdgpu": "AMD", "radeon": "AMD", "nvidia": "NVIDIA", "nouveau": "NVIDIA", "i915": "Intel", "xe": "Intel"}    # Linux names cards by their driver
FULL = {"AMD": "Advanced Micro", "NVIDIA": "NVIDIA", "Intel": "Intel"}     # how the list of PCI devices begins their names


def card_name(adapter, cards=()):
    """What to call a card. adapter: what the VM calls it. cards: the names of the VM's cards in this computer's list.

    Windows gives a readable name. Linux gives its driver, such as "amdgpu", so the name comes from this computer, if only one card can be meant."""
    maker = MAKERS.get(adapter.strip().lower())
    if not maker:
        return adapter.strip()
    names = {n for n in cards if n.startswith(FULL[maker])}
    model = re.search(r"\[([^\]]+)\]$", names.pop()) if len(names) == 1 else None      # "... Navi 21 [Radeon RX 6800/6800 XT / 6900 XT]"
    return f"{maker} {model.group(1)}" if model else f"{maker} graphics card"


def screen_lines(number, size, adapter, monitor, simulated=False, main=False, cards=()):
    """The lines of one label. The first one is written larger.

    size: (width, height), or None. monitor: its own name, "" when it does not say one, None when the helper is too old to tell."""
    lines = [f"Screen {number}" + (", main" if main else "")]
    if simulated:
        lines.append("Simulated screen, no real monitor")
    else:
        lines.append(monitor or ("Monitor without a name" if monitor == "" else f"{ADD_HELPER} brings the monitor's name"))
        lines.append(card_name(adapter, cards) or "Graphics card not known")
    return lines + ([f"{size[0]} x {size[1]}"] if size else [])


def of_picture(pane, cards=()):
    """{monitor from 0: lines} for all screens of the VM that Direct Access knows, also those that it does not show now."""
    order, out = pane.order(), {}
    for h in pane.heads:
        s = h.memory.state()
        if h.index in order and s and s[1] and s[2]:
            out[h.index] = screen_lines(order.index(h.index) + 1, s[1:3], h.memory.adapter(), h.memory.monitor_name(), h.index in pane.simulated,
                                        pane.chief == h.index + 1, cards)
    return out


def of_other(kind, size, main, known, has_card, helper):
    """The lines for a display that shows one screen: QEMU's own, SPICE, VNC or RDP, or the boot screen in Direct Access.

    main: whether VNC shows the VM's main screen, and not the simulated one. known: of_picture(), when the helper has told about the screens.
    has_card: whether the VM has a graphics card of its own. helper: whether the helper in the VM answers."""
    if kind == "rdp":
        # A session of Remote Desktop can have a size of its own and is on no monitor, so none is named.
        return ["Remote Desktop", "Sent by the system in the VM, not taken from a monitor"] + ([f"{size[0]} x {size[1]}"] if size else [])
    if kind.startswith("mesh|"):                # only the resolution is known. The name of the computer stands above it
        return ["Through MeshCentral"] + ([f"{size[0]} x {size[1]}"] if size else [])
    if main:
        return next((lines for lines in known.values() if lines[0].split(",")[0] == "Screen 1"), ["Screen 1"] + ([f"{size[0]} x {size[1]}"] if size else []))
    lines = next((lines for lines in known.values() if "Simulated" in lines[1]), None) or \
        ["Simulated screen" if has_card else "Screen 1, main", "No real monitor" if has_card else "Simulated screen, no real monitor"] + \
        ([f"{size[0]} x {size[1]}"] if size else [])
    # Without the helper nobody can say more, and the person has to know that the others exist.
    return lines + (["The others are not known, because virtual-virtman's helper in the VM does not answer"] if has_card and not helper else [])


class Label(Gtk.Window):
    """One label. It is a small window of its own, because RDP draws over everything inside virtual-virtman's window. The mouse goes through it.

    It is almost transparent, so that the VM's screen stays visible behind it. That screen can be light or dark, so the letters are white with a
    dark outline, which can be read on both. GTK's own labels cannot have an outline, so the text is drawn here."""
    MARGIN, GROUND, SOLID = 14, 0.12, 0.85      # pixels around the text, and how solid the ground is: normally, and on a desktop that has no transparency
    AWAY = 12                                   # pixels that stay free between a label in the corner and what is next to it
    # Where a label in the corner stands, seen from the upper left corner of the screen. Ubuntu has its dock at the left, up to about 90 pixels wide, and
    # its bar at the top, and a VM with Ubuntu shows its own in the same places. The label stands clear of both everywhere, so that it never jumps.
    ASIDE, BELOW = 140, 62

    def __init__(self, app, vm, lines, place, corner=None):
        """vm: its name, which comes first. lines: see screen_lines(). place: a function that gives (x, y, width, height) of the screen that it belongs to, on the monitor, or None when that is gone.
        corner: None for the middle of it. A number for its upper left corner, where that many pixels at the top belong to something else."""
        super().__init__(type=Gtk.WindowType.POPUP, transient_for=app, accept_focus=False, can_focus=False, app_paintable=True)
        self.place, self.corner = place, corner
        visual = self.get_screen().get_rgba_visual()
        self.clear = bool(visual and self.get_screen().is_composited())
        if self.clear:
            self.set_visual(visual)
        _x, _y, wide, high = place()
        texts = [vm, *broken(lines)]
        # As large as is comfortable to read, but what is behind it has to stay visible. So it takes at most a quarter of the screen that it is on.
        # Three screens side by side are small, and there the letters shrink with them, down to a size that can still be read.
        for large in range(24, 9, -1):
            self.text = [self._text(t, large if i == 1 else max(9, large * 0.65), i < 2) for i, t in enumerate(texts)]
            sizes = [t.get_pixel_size() for t in self.text]
            self.size = max(w for w, _h in sizes) + 2 * self.MARGIN, sum(h for _w, h in sizes) + 2 * self.MARGIN
            if self.size[0] * self.size[1] <= wide * high / 4 and self.size[0] <= wide * 0.8:
                break
        self.set_size_request(*self.size)
        self.connect("draw", self._draw)
        # An empty area takes no clicks. GTK has to know it, not only the X window: when the window shows, GTK sets the area to what it knows, and
        # the label then caught every click in the middle of the screen as long as it was there.
        self.input_shape_combine_region(cairo.Region())
        self.follow()
        self.show()

    def _text(self, text, points, bold):
        """A line ready to be measured and drawn. It can have line breaks of its own."""
        layout = self.create_pango_layout(text)
        font = Pango.FontDescription()
        font.set_size(int(points * Pango.SCALE))
        if bold:
            font.set_weight(Pango.Weight.BOLD)
        layout.set_font_description(font)
        layout.set_alignment(Pango.Alignment.CENTER if self.corner is None else Pango.Alignment.LEFT)
        return layout

    def _draw(self, _w, cr):
        """The ground, and the lines from top to bottom: first the outline of the letters, then the letters on top of it."""
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0.05, 0.1, 0.2, self.GROUND if self.clear else self.SOLID)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        y = self.MARGIN
        for layout in self.text:
            w, h = layout.get_pixel_size()
            cr.move_to((self.size[0] - w) / 2 if self.corner is None else self.MARGIN, y)
            PangoCairo.layout_path(cr, layout)
            cr.set_source_rgba(0, 0, 0, 0.9)
            cr.set_line_width(3)
            cr.stroke_preserve()
            cr.set_source_rgb(1, 1, 1)
            cr.fill()
            y += h
        return True

    def follow(self):
        """Stay in the middle of the screen, or in its corner, also when the window moves or goes to full screen. False when the screen is not there any more."""
        at = self.place()
        if not at:
            return False
        self.resize(*self.size)
        if self.corner is None:
            self.move(round(at[0] + (at[2] - self.size[0]) / 2), round(at[1] + (at[3] - self.size[1]) / 2))
        else:
            # A very narrow screen has no room for that, and there the whole text matters more.
            aside = max(self.AWAY, min(self.ASIDE, at[2] - self.size[0] - self.AWAY))
            self.move(round(at[0] + aside), round(at[1] + max(self.BELOW, self.corner + self.AWAY)))
        return True


def broken(lines):
    """Long lines broken here and not by Pango, which would need to be told a width that fits every VM and every font."""
    return [lines[0]] + ["\n".join(textwrap.wrap(line, 34)) for line in lines[1:]]


class Identify:
    """The entry "Identify" for the window of virtual-virtman."""
    labels, labels_until, labels_clock = (), 0.0, None

    def identify(self, view):
        """Put the labels on what this display shows now. Pressed again, the time starts anew."""
        self.unlabel()
        pane = view.pane
        if not pane:
            return
        kind, _, at = view.node.partition("view|")
        uri, _, uuid = at.partition("|")
        cards = [d.name for d in self.vm_gpus(uri, uuid)] if uri in self.hosts else []
        # Direct Access knows all screens, and often waits unseen behind SPICE and VNC, which know nothing about them.
        source = pane if kind == "gpu" else getattr(self.panes.get(f"gpuview|{at}"), "pane", None)
        # Once the person has chosen one of those, it is closed, but the desk has kept what it said.
        desk = view.desk
        known = of_picture(source, cards) if hasattr(source, "heads") and source.main.moving else getattr(desk, "known", {}) if source is None else {}
        if kind == "gpu" and not pane.settling() and known:
            for head, *_rest in pane.area.laid:
                if head.index in known:
                    self._label(view, known[head.index], lambda i=head.index: next(
                        (on_monitor(pane.area, *r) for h, *r in pane.area.laid if h.index == i), None))
        else:
            # In Direct Access this is the boot screen, which is the simulated one.
            size = pane.source_size() if kind != "gpu" else None
            size = size if size and min(size) > 0 else None         # a display says 0 x 0 before it has a picture
            helper = bool(known) or not getattr(desk, "no_helper", False)
            self._label(view, of_other(kind, size, getattr(pane, "main", None) is True, known, bool(cards), helper), lambda: on_monitor(pane))
        self.labels_until = time.monotonic() + SECONDS
        self.labels_clock = GLib.timeout_add(100, self._labels_tick, view, pane)

    def show_note(self, view, lines, corner=None):
        """A label with something else to say about this display, for as long as the others. corner: where it stands, see Label."""
        self.unlabel()
        if view.pane:
            self._label(view, lines, lambda: on_monitor(view.pane) if view.pane else None, corner)
            self.labels_until = time.monotonic() + SECONDS
            self.labels_clock = GLib.timeout_add(100, self._labels_tick, view, view.pane)

    def _label(self, view, lines, place, corner=None):
        if view.get_mapped() and place():
            self.labels = [*self.labels, Label(self, view.title, lines, place, corner)]

    def _labels_tick(self, view, pane):
        """Keep the labels on their screens, and take them away when the time is over or something else shows."""
        if time.monotonic() < self.labels_until and view.pane is pane and view.get_mapped() and all([w.follow() for w in self.labels]):
            return True
        self.labels_clock = None
        self.unlabel()
        return False

    def unlabel(self):
        """Take all labels away now."""
        if self.labels_clock:
            GLib.source_remove(self.labels_clock)
            self.labels_clock = None
        for w in self.labels:
            w.destroy()
        self.labels = ()


def on_monitor(widget, x=0, y=0, width=None, height=None):
    """(x, y, width, height) of this part of a widget, on the monitor. None while the widget is not to be seen."""
    top = widget.get_toplevel()
    if not widget.get_mapped() or not top.get_window():
        return None
    a = widget.get_allocation()
    left, up = widget.translate_coordinates(top, 0, 0)
    _ok, ox, oy = top.get_window().get_origin()
    return ox + left + x, oy + up + y, a.width if width is None else width, a.height if height is None else height
