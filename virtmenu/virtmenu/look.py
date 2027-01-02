"""How large and how strong the text is: from the monitor that the window is on, the theme's colours and the person's setting."""
import colorsys
import os
import time

from gi.repository import Gdk, GLib, Gtk, GtkSource, Pango

from . import debug
from .spread import monitors_of
from .ui import GAP, SIDE, SLANT, XmlEditor, line_height
from .ui import monitors as every_monitor

LEAST = 7                   # contrast between text and background, the strictest level for the web (WCAG AAA)
STEPS = 2                   # text sizes above Ubuntu's own, until the person picks another
STEP = 1.0                  # points per text size
USUAL_WINDOW = 1500, 800    # in a window of this width and height, without its title bar, the text is exactly as large as chosen, see window_factor(). Lower than the one that place() opens
SMALLEST = 1.0              # text never gets smaller by itself than this part of the chosen size. A small window gives up columns and rows of buttons instead, see folding.py
LARGEST = 1.5               # and in a large window all text grows at most this many times
# How many times text grows at most on a monitor with very small dots, see monitor_factor(). 1 is not at all: the desktop knows best how large text should be, and all other programs
# go by it. Up to 1.87.2 this was 2, and on a KDE desktop with a 4K screen virtual-virtman's text was twice as large as that of the programs beside it.
DOTS = 1.0
LEAST_CHARS = 18            # a list never gets narrower than this, or names could no longer be told apart
PAGE = 42                   # the least width of the page in points of its text: less would cut off its buttons and long lines
AROUND = 2 * (SIDE + SLANT + 1 + GAP)       # what a list needs beside its text: the space in a line at both edges, the frame, and the panel around it
# Forty characters as they occur in the names of VMs and devices. Letters differ in width, so the width of a line has to come from an example.
SAMPLE = "ubuntu-studio-26.04 NVIDIA GeForce RTX 3"


def luminance(c):
    return sum(w * (x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4) for w, x in zip((0.2126, 0.7152, 0.0722), c))


def contrast(a, b):
    x, y = sorted((luminance(a), luminance(b)))
    return (y + 0.05) / (x + 0.05)


def rgb(text):
    return tuple(int(text[i:i + 2], 16) / 255 for i in (1, 3, 5))


def hexa(c):
    return "#" + "".join(f"{round(min(max(x, 0), 1) * 255):02x}" for x in c)


def readable(colour, backs, least=None):
    """The colour itself, or the nearest shade of it that stands out from all these backgrounds.
    On middle grays nothing can reach 7 to 1. Black or white then comes as near as possible."""
    least = LEAST if least is None else least
    worst = lambda c: min(contrast(c, b) for b in backs)
    if worst(colour) >= least:
        return colour
    ends = sorted(((0.0, 0.0, 0.0), (1.0, 1.0, 1.0)), key=worst, reverse=True)
    for i in range(1, 41):
        c = tuple(x + (e - x) * i / 40 for x, e in zip(colour, ends[0]))
        if worst(c) >= least:
            return c
    return ends[0]


def highlight(back, least=None):
    """A background for selected rows and its text. The background keeps its hue, and changes only if no text could stand out."""
    least = LEAST if least is None else least
    text = max(((0.0, 0.0, 0.0), (1.0, 1.0, 1.0)), key=lambda c: contrast(c, back))
    h, l, s = colorsys.rgb_to_hls(*back)
    while contrast(text, back) < least:
        l = l - 0.01 if text[0] else l + 0.01
        back = colorsys.hls_to_rgb(h, l, s)
    return back, text


# How the opening for a list is milled, in pixels: how round its corners are, as a round cutter leaves them, and
# how far the shadow falls on the list, which makes it look deep or shallow. How wide its slanted edge is stands in ui.py. Then how strong that shadow is, in a dark theme and in a light one.
ROUND, REACH = 8, 9
CAST = {True: 0.8, False: 0.4}
DARKNESS = 1.0              # times that: the person's own choice, see tuning.py


def mix(a, b, part):
    """The colour that lies between a and b. part: 0 for a itself, 1 for b."""
    return tuple(x + (y - x) * part for x, y in zip(a, b))


def frames(fg, bg, base):
    """The style of every list, see ui.Sunken: an opening milled out of the panel, which is like a sheet of metal.

    Light comes from above, as everywhere in GTK. So the upper edge of the opening is dark and throws a shadow on the list, and the lower
    edge faces the light and shines. No colour here is virtual-virtman's own: the list lies on the theme's colour for lists, and the edge is the
    theme's panel in more light or less, so that the frame fits every theme."""
    dark = luminance(bg) < luminance(fg)
    cast, reach, night = min(CAST[dark] * DARKNESS, 1), REACH, hexa(mix(bg, (0, 0, 0), 0.9))
    lit, dim = (fg, base) if dark else ((1, 1, 1), fg)          # what is lighter than the panel in this theme, and what is darker
    top, middle, low = (mix(bg, (0, 0, 0), 0.7), mix(bg, lit, 0.07), mix(bg, lit, 0.48)) if dark else (mix(bg, dim, 0.58), mix(bg, dim, 0.23), lit)
    top, middle, low = map(hexa, (top, middle, low))
    return f"""
.sunken {{ background-image: linear-gradient(to bottom, {top}, {middle} 35%, {middle} 65%, {low}); border-radius: {ROUND}px; padding: {SLANT}px;
  border: 1px solid; border-color: alpha({night}, {cast}) alpha({night}, {cast * 0.5}) alpha({low}, 0.4) alpha({night}, {cast * 0.5}); }}
.sunken.floor {{ background-image: none; background-color: {hexa(base)}; border: none; border-radius: {ROUND - SLANT}px; }}
.sunken.floor.shadow {{ background-color: transparent; box-shadow: inset 0 {reach // 2}px {reach}px alpha({night}, {cast}),
  inset {reach // 2}px 0 {reach}px -{reach // 3}px alpha({night}, {cast * 0.7}), inset -{reach // 2}px 0 {reach}px -{reach // 3}px alpha({night}, {cast * 0.5}); }}
.sunken list, .sunken treeview.view:not(:selected), .sunken scrolledwindow, .sunken viewport {{ background-color: {hexa(base)}; border: none; }}
.sunken treeview.view header button {{ background-color: {hexa(base)}; background-image: none; border-width: 0 0 1px 0; box-shadow: none; padding: 2px {SIDE}px; }}
"""


RED = (206 / 255, 32 / 255, 41 / 255)           # fire engine red, which the person chose for the cursor on a running VM


def over_running(accent):
    """The highlighted line on a running VM: (its colour, that of its text). It is red. On a desktop whose own accent colour is red, every
    highlighted line is red already, so there it is a gold. Ubuntu's orange is far enough from this red."""
    (own, _light, strong), (red, *_) = colorsys.rgb_to_hls(*accent), colorsys.rgb_to_hls(*RED)
    apart = abs(red - own)
    if strong > 0.2 and min(apart, 1 - apart) < 0.035:
        return highlight(colorsys.hls_to_rgb(0.13, 0.36, 0.65))
    return RED, (1.0, 1.0, 1.0)


BLUE = (0.0, 0.45, 0.9)     # Ubuntu's blue, for the names of VMs, see sheet()


def sheet(fg, bg, base, selected, chosen, said_so=None):
    """The style sheet for a theme with these colours. selected, chosen: the theme's background and text for what is chosen. said_so: its
    colours for good news, bad news and cautions.

    Every colour is the theme's. Text on the page only gets as much lighter or darker as it needs to stand out from what is behind it.
    What is chosen and the main buttons stay exactly as the desktop has them, because the person wants the desktop's own colours there.

    The one exception is the list of VMs, where the person wants blue names, green ones on a green bar for the VMs that run, and a
    contrasting colour where the highlighted line, the cursor, is on a running one. See ui.vm_look() and ui.watch_cursor()."""
    backs = (bg, base)
    said = lambda c, least=None: hexa(readable(c, backs, least))
    good, bad, caution = said_so or ((0.06, 0.61, 0.15), (0.78, 0.09, 0.17), (0.98, 0.61, 0.07))     # Ubuntu's, for a theme that names none
    soft, off = mix(fg, bg, 0.35), mix(fg, bg, 0.5)
    mark, on = map(hexa, (selected, chosen))
    bar = mix(base, good, 0.32 if luminance(bg) < luminance(fg) else 0.22)
    both, both_on = over_running(selected)
    down, down_on = map(hexa, pressed(fg, bg))
    vm = {"vm_off": said(BLUE), "vm_on": hexa(readable(good, (bar,))), "vm_bar": hexa(bar), "vm_both": hexa(both), "vm_both_on": hexa(both_on)}
    return frames(fg, bg, base) + "".join(f"@define-color {k} {v};\n" for k, v in vm.items()) + f"""
.good {{ color: {said(good)}; }} .bad {{ color: {said(bad)}; }} .caution {{ color: {said(caution)}; }}
.dim-label, .subtitle, label.dim-label {{ opacity: 1; color: {said(soft)}; }}
window label:disabled, window button:disabled label, dialog button:disabled label {{ opacity: 1; color: {said(off, 4.5)}; }}
treeview.view:selected, treeview.view:selected:focus, row:selected, list row:selected, selection, *:selected {{ background-color: {mark}; color: {on}; }}
list row:selected label {{ background-color: transparent; color: {on}; }}
row:selected .dim-label, row:selected .good, row:selected .bad, row:selected .caution {{ color: {on}; }}
list label.vm-off {{ color: @vm_off; }} list row:selected label.vm-off {{ color: {on}; }}
list row.vm-on:not(:selected) {{ background-color: @vm_bar; }}
list row.vm-on label {{ color: @vm_on; font-weight: bold; }} list row.vm-on:selected {{ background-color: @vm_both; }} list row.vm-on:selected label {{ color: @vm_both_on; }}
treeview.view.cursor-on-running:selected, treeview.view.cursor-on-running:selected:focus {{ background-color: @vm_both; color: @vm_both_on; }}
list row:selected button label {{ background-color: transparent; }}
list row:selected button:not(:disabled):not(.suggested-action):not(.destructive-action) label {{ color: {said(fg)}; }}
list row:selected button:disabled label {{ color: {said(off, 4.5)}; }}
@define-color placeholder_text_color {said(off, 4.5)};
button.lit:checked {{ background: {down}; border-color: {down}; box-shadow: inset 0 2px 3px alpha(black, 0.35); text-shadow: none; }}
button.lit:checked label, list row:selected button.lit:checked:not(:disabled) label {{ color: {down_on}; }}
button.lit:checked:disabled {{ opacity: 0.6; }} button.lit:checked:disabled label {{ color: {down_on}; }}
button.suggested-action:not(:disabled) label, button.destructive-action:not(:disabled) label {{ color: inherit; }}
"""


def pressed(fg, bg):
    """(colour, that of its text) for a button that is on, see ui.OnOff. The colour is all that says so, and the person wants "no neon signs". So text and background change places, a little softened:
    dark on a light page, bright on a dark one. On and off then differ in brightness as much as text and its background do, which also somebody who sees few colours can tell apart."""
    on = readable(mix(bg, fg, 0.72), (bg,))
    return on, max(((0.0, 0.0, 0.0), (1.0, 1.0, 1.0)), key=lambda c: contrast(c, on))


PATIENCE = 900                  # milliseconds until full screen that the desktop turned on is undone, see Look.unasked()
SETTLE = 2500                   # milliseconds after a change of the monitors until the desktop is done with moving windows
LEAST_WINDOW = 320, 200         # the window's contents never ask for more than this, see ui.Room. Nobody makes it smaller by hand, so a smaller size is a mistake, see Look.too_small()
LEAST_PAGE = 240, 120           # the same for the page alone, which shares the window with the lists
DRAGGED = 6                     # from this many places on, the window was dragged and not put somewhere
START = 3000                    # milliseconds from the first sight of the window until its size counts as the person's own choice


def monitor_factor(pixels, mm, dpi):
    """How much larger text must be on this monitor to look as large as on an ordinary one of 96 dots per inch.
    pixels and mm: width and height. dpi: what Ubuntu is set to already. Never smaller, because a large screen stands farther away.
    Never more than DOTS either, which is 1 until the person chooses more."""
    if min(*pixels, *mm) <= 0 or not 0.8 < (pixels[0] / pixels[1]) / (mm[0] / mm[1]) < 1.25 or mm[0] < 200:
        return 1.0              # monitors sometimes report nonsense, such as 160 x 90 mm for a television
    real = pixels[0] / (mm[0] / 25.4) / dpi
    return 1.0 if real < 1.15 else min(real, DOTS)


def window_factor(size, scale=1.0):
    """How much larger than chosen the text is in a window of this size: 1 in one of the usual size and in every smaller one, and more in a larger one.

    It once shrank in a small window as well, to four fifths, and somebody who doesn't see well could not read it any more. SMALLEST can bring that back.

    size: width and height. scale: how many times larger than on an ordinary monitor the text is here already, so a window needs that many times more room for the same words.
    What there is less of counts, width or height, or the lists would be cut off in a window that is wide and low.

    This works from the window alone and asks nothing about the desktop, so GNOME, KDE and all others get the same. It goes in steps of a twentieth, because each new size
    makes GTK lay out the whole window again, and a step that nobody sees is not worth that."""
    if not size or min(size) <= 0:
        return 1.0                              # the window is not there yet
    part = min(have / (usual * scale) for have, usual in zip(size, USUAL_WINDOW))
    return round(max(min(part, LARGEST), SMALLEST) * 20) / 20


def place(area, saved, factor=1.0):
    """(x, y, width, height) for the window: where it was, if that is on a monitor that is here, or a good part of this one.
    area: (x, y, width, height) that is free for windows, of each monitor, the main one first."""
    if saved and too_small(saved[2:4]):         # it was saved while something had squeezed the window together. Up to 1.124.2 that came back at the next start
        saved = None
    for ax, ay, aw, ah in area:
        if saved and ax <= saved[0] + saved[2] // 2 < ax + aw and ay <= saved[1] + 20 < ay + ah:
            w, h = min(saved[2], aw), min(saved[3], ah)
            if w >= aw * 0.95 and h >= ah * 0.95:
                area = [(ax, ay, aw, ah)]       # It fills the monitor without being maximized. Making a maximized window smaller again would then
                break                           # show no difference, so it gets the usual size, on the same monitor
            return min(max(saved[0], ax), ax + aw - w), min(max(saved[1], ay), ay + ah - h), w, h
    ax, ay, aw, ah = area[0]
    w, h = min(int(1500 * factor), int(aw * 0.92)), min(int(950 * factor), int(ah * 0.92))
    return ax + (aw - w) // 2, ay + (ah - h) // 2, w, h


def too_small(size):
    """Whether this size can't be what the person wants: so small that nothing of the window could be seen or taken with the mouse."""
    return size[0] < LEAST_WINDOW[0] or size[1] < LEAST_WINDOW[1]


def on_main(saved, monitors):
    """Where the window was, brought to the main monitor: the same distance from the corner there, and the same size. monitors: the area of each one, the main one first."""
    for x, y, w, h in monitors:
        if saved and x <= saved[0] + saved[2] // 2 < x + w and y <= saved[1] + 20 < y + h:
            return [saved[0] - x + monitors[0][0], saved[1] - y + monitors[0][1], *saved[2:4]]
    return None


def lists_width(wanted, least, total, page):
    """How wide the menu is, in GTK units, when its lists want this much. That is the same in every window, so only the page grows with it.

    least: the narrowest that the lists may be. total: what the page and the menu share. page: the narrowest that the page may be.
    Only in a small window the menu gives way, and not before the page is down to its least width or to two fifths of the window."""
    return max(min(wanted, total - max(page, total * 2 // 5)), least)


class Look:
    """The part of the window that fits its text, colours and size to the screen."""
    screen_now, scale, place_timer = None, 1.0, 0
    room, fit, room_timer = None, 1.0, 0        # the size of the window that the text was last fitted to, what window_factor() said about it, and the wait in resized()
    dots = 1.0                                  # what the desktop enlarges all text by, from its dots per inch
    dark = None                                 # whether the theme is a dark one
    drawn = None

    def look_up(self):
        """Once, before anything is shown."""
        s = Gtk.Settings.get_default()
        font = Pango.FontDescription(s.get_property("gtk-font-name") or "Sans 11")
        self.family, self.usual = font.get_family() or "Sans", font.get_size() / Pango.SCALE or 11
        line_height(self, self.family)
        GtkSource.StyleSchemeManager.get_default().append_search_path(os.path.join(os.path.dirname(__file__), "styles"))
        d = Gdk.Display.get_default()
        self.list_css = Gtk.CssProvider()       # the text size of the lists, see fit_text()
        self.top_css = Gtk.CssProvider()        # and that of the top row, see Screens.fit_top()
        for css in (self.list_css, self.top_css):
            Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
        saved = self.cfg.get("window") or {}
        monitors = every_monitor(d)
        main = d.get_primary_monitor() or (monitors[0] if monitors else None)
        monitors.sort(key=lambda m: m != main)
        # Each start is on the main monitor, also when the window was dragged to another one before: that was for that time, and it is looked for on the main one
        at = on_main(saved.get("at"), [(g.x, g.y, g.width, g.height) for g in (m.get_geometry() for m in monitors)])
        self.use_monitor(main)
        areas = [(a.x, a.y, a.width, a.height) for a in (m.get_workarea() for m in monitors)] or [(0, 0, 1280, 800)]
        x, y, w, h = place(areas[:1], at, self.scale)
        self.room = w, h                        # the size that it opens with, so that the first picture of the window has the right text already
        self.drawn = None                       # nothing is drawn yet that would have to be arranged anew
        self.fit_text()
        self.home, self.spots, self.shuffled = None, set(), -10.0
        self.keep_home((x, y, w, h))
        self.get_screen().connect("monitors-changed", self.monitors_changed)
        self.connect("notify::is-active", self.keys_changed)
        self.set_default_size(w, h)
        self.move(x, y)
        # The shadow around the window is known only once the window is made. Without this second move GTK would leave it out, and the window would
        # come a bit further right and down at every start.
        self.connect("realize", lambda *_: self.move(x, y))
        self.first = (x, y, w, h)
        # Up to 1.35.0 a maximized window came back at every start, and F11 did not make it smaller, so one could be stuck in it. What those
        # versions saved is therefore not followed. "kept" marks what this version saved, and that comes back as it was.
        self.wanted_large = bool(saved.get("maximized") and saved.get("kept"))
        if self.wanted_large:
            # Only once the window is there. GNOME puts a window that is maximized before that on the first monitor, wherever it was saved, and if
            # that one has no top bar, the window covers all of it and looks like full screen.
            self.connect_after("map", lambda *_: GLib.timeout_add(150, lambda: self.maximize() and False) and None)
        debug.log.info("Window: saved %s, opens at %s, %s, %s x %s. Free on the monitors: %s", saved or "nothing", *self.first, areas)
        self.connect("window-state-event", self.unasked)
        self.connect_after("map", lambda *_: GLib.timeout_add(START, self.opened) and None)
        self.connect("configure-event", self.moved)
        self.connect("configure-event", self.resized)
        self.connect("style-updated", lambda *_: self.fit_colours())

    # -- the monitor that the window belongs to: the main one, or the one that the person dragged it to

    def keep_home(self, at):
        """Write down where the window belongs: the name of its monitor, and the place there. Not the place on the whole desktop, because that changes when the monitors are arranged anew."""
        for name, (_n, (x, y, w, h)) in monitors_of(self.get_display()).items():
            if x <= at[0] + at[2] // 2 < x + w and y <= at[1] + 20 < y + h:
                self.home = name, at[0] - x, at[1] - y
                return True
        # On a VM's monitor that shows this desktop, see desk_more.py. The window stays there for as long as that lasts, and the desktop brings it back when the monitor goes
        if any(x <= at[0] + at[2] // 2 < x + w and y <= at[1] + 20 < y + h for _n, (x, y, w, h) in monitors_of(self.get_display(), True).values()):
            self.home = None
            return True
        return False

    def come_home(self, why):
        """Back to where the person had the window, if it is on another monitor now. Nothing but the person moves it to another one, so this is called after everything that can: full screen,
        monitors that went and came, and extensions of the desktop at the start. home is written down only for the normal window, see moved()."""
        w = self.get_window()
        S = Gdk.WindowState
        if not self.home and w and not self.closed and not w.get_state() & (S.FULLSCREEN | S.ICONIFIED | S.MAXIMIZED):
            self.keep_home((*self.get_position(), *self.get_size()))        # it was at a VM until now. Where it has come back to is its place again
        if self.closed or not w or not self.home or getattr(self, "full", None) or w.get_state() & (S.FULLSCREEN | S.ICONIFIED):
            return False
        monitors = monitors_of(self.get_display())
        name, dx, dy = self.home
        g = self.get_display().get_monitor_at_window(w).get_geometry()
        if name not in monitors or monitors[name][1] == (g.x, g.y, g.width, g.height):      # its monitor is off now, or all is well
            return False
        x, y = monitors[name][1][0] + dx, monitors[name][1][1] + dy
        debug.log.info("The window goes back to %s, at %s, %s: %s", name, x, y, why)
        large = bool(w.get_state() & S.MAXIMIZED)
        if large:                               # a maximized window can't be moved
            self.unmaximize()

        def go():
            self.move(x, y)
            if large:
                GLib.timeout_add(200, lambda: self.maximize() and False)
            return False
        GLib.timeout_add(150 if large else 0, go)
        return False

    def sent_away(self, there):
        """Move Programs puts this window somewhere else. there: False before that, True when it has got there. Until 1.104.0 the window took the new monitor for a disorder and went back to the
        old one a second later, because the monitors had just changed. It could be seen on both for a moment."""
        self.home = None
        if there:
            self.shuffled = -10.0               # what follows is the person's wish, so moved() writes the new place down
            self.moved()

    def monitors_changed(self, *_):
        """A monitor was switched on or off, or the layout changed. The desktop then moves windows, and may not bring them back when the monitor is there again."""
        now = time.monotonic()
        if now - self.shuffled > SETTLE / 1000:     # the first change of several. The later ones find what the first has already mixed up
            self.was_front = self.is_active() or now - self.keys_left < 3      # it can be too late already: this and the loss of the keys come at the same time when this program was busy
        self.shuffled = now
        GLib.timeout_add(SETTLE, self.come_home, "the monitors changed")
        for after in 1200, SETTLE + 1500:           # soon, so that hardly anybody sees it, and once more when all is quiet
            GLib.timeout_add(after, self.stay_front, now)
        GLib.timeout_add(SETTLE + 1500, self.tell_kept, now)

    keys_left = -10.0                               # when this window lost the keys last

    def keys_changed(self, *_):
        if not self.is_active():
            self.keys_left = time.monotonic()

    was_front = False                               # whether this window had the keys when the monitors began to change

    def stay_front(self, since):
        """Turning Move Programs on changes the monitors, and the person has just clicked in this window for it. Ubuntu's desktop icons are made anew after every such change, and then that extension
        activates the window that is the topmost at that moment. While we put all windows back that can be any of them, so this one was suddenly behind it. It is brought back if it had the keys before.
        Our extension prevents that by now, see Front there, because a second behind another window looked as if this program had vanished. This is for the extension from before an update, and for a monitor
        that the person switches on or off. since: which change this belongs to. Only the last one of several counts."""
        if since != self.shuffled or not self.was_front or self.closed or not self.get_visible():
            return False
        from . import programs
        from .window_places import over

        def look():
            """GNOME answers only with our extension. Without that, nothing here moves windows, either."""
            mine, those = over(programs.look()[0])
            if mine:
                debug.log.info("This window was in front before the monitors changed, and it comes back there. Above it: %s", ", ".join(w.app for w in those))
                programs.front(mine.id, mine.at)
        self.bg(look, failed=lambda e: debug.log.debug("Which windows are in front: %s", e))
        return False

    def tell_kept(self, since):
        """For the Debug report: what the extension did so that the window in front stayed there. Once after the last of several changes."""
        if since == self.shuffled and not self.closed:
            from . import programs
            self.bg(programs.kept, lambda those: those and debug.log.info("While the monitors changed, other windows came in front by themselves and were put back at once: %s", ", ".join(map(str, those))),
                    failed=lambda e: debug.log.debug("The window in front: %s", e))
        return False

    # Whether the start is over, see opened(), how often unasked() had to act, and whether it is about to
    settled, undone, waiting = False, 0, False

    def unasked(self, _w, e):
        """The desktop fills a monitor with the window while the program starts. Nobody can have asked for that so soon, so it is undone, and the
        window goes back to its place.

        It is not undone at once. An extension that remembers windows, such as Smart Auto Move, looks half a second later whether the window
        stayed as it put it, and does it again up to three times if not. That was a flicker which the extension won. Left alone for those moments
        it is content, and what comes after counts for it as the person's wish. Three times are enough, or two programs that keep undoing each
        other would make the window flicker for ever."""
        S = Gdk.WindowState
        filled = e.new_window_state & (S.FULLSCREEN | (0 if self.wanted_large else S.MAXIMIZED))
        if filled and e.changed_mask & filled and not self.settled and not self.waiting and self.undone < 3:
            self.undone, self.waiting = self.undone + 1, True
            debug.log.info("The desktop filled the monitor with the window at the start (%s). That is undone in a moment", ", ".join(e.new_window_state.value_nicks))
            GLib.timeout_add(PATIENCE, self.to_first_place)
        return False

    def to_first_place(self):
        """The size and the place that the window should have opened with. "stick" is the desktop's word for a window on every workspace."""
        self.waiting = False
        if getattr(self, "full", None):         # the person was faster and has a VM in full screen by now
            return False
        self.unfullscreen()
        self.unstick()
        if not self.wanted_large:
            self.unmaximize()

            def back():                         # a moment later, because GTK still counts without the shadow around the window until then
                if self.get_window() and not self.get_window().get_state() & (Gdk.WindowState.FULLSCREEN | Gdk.WindowState.MAXIMIZED):
                    self.resize(*self.first[2:])
                    self.move(*self.first[:2])
                return False
            GLib.timeout_add(200, back)
        return False

    def opened(self):
        """The start is over: from now on, a window that fills the monitor is what the person wants, and moved() writes down where it is. Before
        that nothing is written, or the desktop's idea would come back at every start as if it were a wish."""
        if len(self.spots) < DRAGGED:           # an extension that remembers windows puts it elsewhere in one jump. A person drags it through many places
            self.come_home("it was not dragged there at the start")
        self.settled = True
        w, least = self.get_window(), self.get_preferred_size()[0]
        debug.log.info("Window after the start: %s x %s at %s, %s, %s. It needs at least %s x %s", *self.get_size(), *self.get_position(),
                       ", ".join(w.get_state().value_nicks) if w else "gone", least.width, least.height)
        self.moved()
        return False

    def moved(self, *_):
        """The window was moved or resized: remember that, and fit the text to the monitor that it is on now."""
        if not self.settled:
            self.spots.add(tuple(self.get_position()))
        if self.place_timer:
            GLib.source_remove(self.place_timer)

        def later():
            self.place_timer = 0
            w = self.get_window()
            if not w or not self.settled or w.get_state() & (Gdk.WindowState.FULLSCREEN | Gdk.WindowState.ICONIFIED):
                return False
            m = self.get_display().get_monitor_at_window(w)
            large = bool(w.get_state() & Gdk.WindowState.MAXIMIZED)
            now = dict(self.cfg.get("window") or {}, maximized=large, kept=True)
            if too_small(self.get_size()):      # resized() is about to undo that
                return False
            if not large or not now.get("at"):
                now["at"] = [*self.get_position(), *self.get_size()]
            # What the desktop does by itself after a change of the monitors, or right after full screen, is no wish of the person
            if time.monotonic() - self.shuffled > SETTLE / 1000 + 1 and time.monotonic() - self.left_at > 1.5:
                g = m.get_geometry()
                at = now["at"]
                here = g.x <= at[0] + at[2] // 2 < g.x + g.width and g.y <= at[1] + 20 < g.y + g.height
                self.keep_home(at if here else (g.x + 40, g.y + 40, 0, 0))        # maximized on another monitor: "at" is from before
            if now != self.cfg.get("window"):
                self.cfg["window"] = now
                self.save()
            self.use_monitor(m)
            return False
        self.place_timer = GLib.timeout_add(500, later)
        return False

    def resized(self, *_):
        """The window may have another size now: fit the text to it, a moment after the person's hand stops. This event comes for every pixel, also when the window only moves."""
        if self.room_timer:
            GLib.source_remove(self.room_timer)

        def later():
            self.room_timer = 0
            w = self.get_window()
            # Full screen shows a VM and no text of this program that would have to fit. The text stays as it is, or everything would be laid out anew on the way in and out.
            # waiting: the desktop filled the monitor by itself, and that is about to be undone, see unasked()
            if self.closed or not w or self.waiting or getattr(self, "full", None) or w.get_state() & (Gdk.WindowState.FULLSCREEN | Gdk.WindowState.ICONIFIED):
                return False
            now = tuple(self.get_size())
            if too_small(now):
                return self.squeezed(now)
            if now != self.room:
                self.room = now
                if self.cfg["text_follows"] and window_factor(now, self.scale * self.dots) != self.fit:
                    self.fit_text()
            return False
        self.room_timer = GLib.timeout_add(150, later)
        return False

    def squeezed(self, now):
        """The window has become so small that it can't be seen any more. On 2027-01-01 it was 1 x 1 dot after somebody had pulled at its edge while a page needed more room than the monitor has.
        They took that for a crash. ui.Room keeps pages from doing this. Whatever else may lead here: the window gets the last size back that it really had, and the log says so."""
        debug.log.warning("The window was squeezed to %s x %s, page %s. It gets its size back: %s x %s", *now, getattr(self, "current", None), *self.room)
        self.resize(*self.room)
        return False

    def use_monitor(self, m):
        """The window came to another monitor, or the first one. The size of the text follows how small the dots of that monitor are. Moving about
        on the same monitor changes nothing."""
        if m is None:
            return self.fit_text()
        g, k = m.get_geometry(), m.get_scale_factor()
        now = (g.width * k, g.height * k, m.get_width_mm(), m.get_height_mm(), k)
        if now == self.screen_now:
            return None
        self.screen_now = now
        dpi = (Gtk.Settings.get_default().get_property("gtk-xft-dpi") or 96 * 1024) / 1024
        self.scale, self.dots = monitor_factor(now[:2], now[2:4], max(dpi, 72) * k), max(dpi / 96, 1.0)
        debug.log.info("Monitor: %s x %s pixels, %s x %s mm, scale %s, text %.2f times", *now, self.scale)
        return self.fit_text()

    def points(self):
        """The size of the text of the pages: the desktop's own and the person's choice, times what the monitor and the window make of it."""
        return max((self.usual + STEP * self.cfg["text_size"]) * self.scale * self.fit, 6)

    def fit_text(self):
        """Give every window of the program the chosen text size, and let it follow the size of the main window if the person wants that."""
        self.fit = window_factor(self.room, self.scale * self.dots) if self.cfg["text_follows"] else 1.0
        size = self.points()
        debug.log.info("Text: %.1f points, %.2f times for the window of %s, %.2f times for the monitor", size, self.fit, self.room, self.scale)
        Gtk.Settings.get_default().set_property("gtk-font-name", f"{self.family} {size:.1f}")
        # The headings of the list of VMs take the large size only for their words. The button around the words keeps the small one, which nobody can see:
        # GTK 3 loses memory each time the font of such a button changes, and it changes whenever the list turns from VMs to MeshCentral or back.
        small, large = f"font-size: {self.list_points():.1f}pt;", f"font-size: {size:.1f}pt;"
        self.list_css.load_from_data(f".menu-tree, .menu-tool, .menu-tree header button {{ {small} }} "
                                     f".menu-tree.large, .menu-tree.large header button label {{ {large} }}".encode())
        XmlEditor.extra = size - self.usual
        for e in list(XmlEditor.open):
            e.dress()
        if self.drawn and self.drawn != size:
            self.arrange()
        self.drawn = size

    def text_larger(self, step):
        """step: 1, -1, or 0 for the size that virtual-virtman starts with."""
        self.cfg["text_size"] = min(max(self.cfg["text_size"] + step, -2), 12) if step else STEPS
        self.save()
        self.fit_text()
        self.say(f"Text size: {self.points():.0f} points{' in a window of this size' if self.cfg['text_follows'] else ''}. Ctrl and + or - changes it, Ctrl and 0 goes back.")

    def list_points(self):
        """The size of the text in the menu's lists: Ubuntu's own, where the rest of the program is larger. Two lists of 40 characters in the
        larger text would take more than half of the window from the VM's screen. It follows the chosen text size upwards."""
        both = self.scale * self.fit
        return max(self.points() - STEP * STEPS * both, min(self.points(), self.usual * both))

    def char_width(self):
        """The width of an average character in the lists. It is measured, because every font has its own."""
        layout = self.create_pango_layout(SAMPLE)
        layout.set_font_description(Pango.FontDescription(f"{self.family} {self.list_points():.1f}"))
        return layout.get_pixel_size()[0] / len(SAMPLE)

    def side_width(self, chars=None):
        """The width of the menu with this many characters on a line, or as many as the person wants. All lists have the same width, so the
        list of VMs stays as it is when the hardware list appears beside it."""
        return self.lists_shown() * self.list_width(chars or self.cfg["list_chars"])

    def list_width(self, chars):
        """The width of one list with this many characters on a line, with the frame around it."""
        return round(AROUND + chars * self.char_width())

    def lists_shown(self):
        """For how many lists there is room beside each other: one tree, or the VMs and the hardware of the chosen one. A display always leaves
        the room of two, so a remote desktop has one wide list. See fit_side()."""
        if self.columns < 2:                    # a narrow window has one at a time, see folding.py
            return 1
        return 2 if self.parts_box.get_visible() or self.dos_screen() or self.shows_display() else 1

    def fit_colours(self):
        """Work out every colour of text from the background that it really has."""
        c = self.get_style_context()

        def named(name, other):
            ok, v = c.lookup_color(name)
            return (v.red, v.green, v.blue) if ok else other
        fg = c.get_color(Gtk.StateFlags.NORMAL)
        fg = (fg.red, fg.green, fg.blue)
        dark = luminance(fg) > 0.4
        bg = named("theme_bg_color", (0.2, 0.2, 0.2) if dark else (0.96, 0.96, 0.96))
        selected = named("theme_selected_bg_color", (0.2, 0.5, 0.9))
        news = [named(n, None) for n in ("success_color", "error_color", "warning_color")]
        now = (fg, bg, named("theme_base_color", bg), selected, named("theme_selected_fg_color", (1.0, 1.0, 1.0)), tuple(news) if all(news) else None)
        if now == getattr(self, "theme_now", None):
            return
        self.theme_now, self.dark = now, dark
        XmlEditor.dark = dark
        self.colours.load_from_data(sheet(*now).encode())
        for e in list(XmlEditor.open):
            e.dress()
