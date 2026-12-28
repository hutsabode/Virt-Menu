"""Takes the mouse and keyboard at an edge of the screen, the way Ubuntu's desktop offers it to programs: the InputCapture portal.

The desktop asks the person first. It hands over nothing until the pointer runs into one of our edges, and Super+Shift+Escape
always takes everything back. The events come through libei, which has no Python side, so it is called directly.
"""
import ctypes
import os
import secrets

from gi.repository import Gio, GLib

from .debug import log
from .share import CORNER, edge, still_open, without
from .share_options import ENDS
from .share_keys import Keys

NAME, PATH, INPUT = "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop", "org.freedesktop.portal.InputCapture"
# The part of GNOME that the portal itself uses, see Direct
MUTTER, MUTTER_PATH = "org.gnome.Mutter.InputCapture", "/org/gnome/Mutter/InputCapture"
REQUEST, SESSION = "org.freedesktop.portal.Request", "org.freedesktop.portal.Session"
KEYBOARD, POINTER = 1, 2
(CONNECT, DISCONNECT, SEAT, DEVICE, MODIFIERS) = (1, 2, 3, 5, 9)
MOTION, CLICK, SCROLL, SCROLL_STEPS, KEY = 300, 500, 600, 603, 700
CAPS = (1 << 0, 1 << 2, 1 << 4, 1 << 5)         # pointer, keyboard, scroll, button


def library():
    """The library for the desktop's input events, with the types of all functions that are used. Without the types, Python would cut pointers in
    half on a 64 bit computer."""
    ei = ctypes.CDLL("libei.so.1")
    p, i, u, d = ctypes.c_void_p, ctypes.c_int, ctypes.c_uint32, ctypes.c_double
    for name, result, *args in (
            ("ei_new_receiver", p, p), ("ei_configure_name", None, p, ctypes.c_char_p), ("ei_setup_backend_fd", i, p, i),
            ("ei_get_fd", i, p), ("ei_dispatch", None, p), ("ei_get_event", p, p), ("ei_unref", p, p), ("ei_event_unref", p, p),
            ("ei_event_get_type", i, p), ("ei_event_get_seat", p, p), ("ei_event_pointer_get_dx", d, p), ("ei_event_pointer_get_dy", d, p),
            ("ei_event_button_get_button", u, p), ("ei_event_button_get_is_press", ctypes.c_bool, p),
            ("ei_event_scroll_get_dx", d, p), ("ei_event_scroll_get_dy", d, p),
            ("ei_event_scroll_get_discrete_dx", ctypes.c_int32, p), ("ei_event_scroll_get_discrete_dy", ctypes.c_int32, p),
            ("ei_event_get_device", p, p), ("ei_device_keyboard_get_keymap", p, p), ("ei_keymap_get_fd", i, p), ("ei_keymap_get_size", ctypes.c_size_t, p),
            ("ei_event_keyboard_get_xkb_mods_depressed", u, p), ("ei_event_keyboard_get_xkb_mods_latched", u, p),
            ("ei_event_keyboard_get_xkb_mods_locked", u, p), ("ei_event_keyboard_get_xkb_group", u, p),
            ("ei_event_keyboard_get_key", u, p), ("ei_event_keyboard_get_key_is_press", ctypes.c_bool, p)):
        f = getattr(ei, name)
        f.restype, f.argtypes = result, args
    ei.ei_seat_bind_capabilities.restype = i
    return ei


class Capture:
    """on(what, ...) hears: ready(), refused(), broken(text), entered(side, along), entered_desk(side, x, y), taken_back(), moved(dx, dy), click(button, down),
    scrolled(right, down) in 120ths of a step, key(code, down, what, mask), the last two from share_keys.py."""

    def __init__(self, on):
        """on: called with what happens: ready, refused, broken, entered, moved, key, click, scrolled, taken_back.

        The portal answers later and in several steps, so there are flags for what is under way: asking (the person's question is open), setting
        (the edges are being sent) and armed (the desktop watches them)."""
        self.on, self.bus = on, Gio.bus_get_sync(Gio.BusType.SESSION)
        self.me = self.bus.get_unique_name()[1:].replace(".", "_")
        self.session = self.ei = self.activation = None
        self.zones, self.ways, self.sides, self.barriers, self.watches, self.asking = [], {}, set(), {}, [], False
        # GNOME takes a part of an edge. That is not known of other desktops, and one that refuses would leave no way out at all, so they get whole edges
        self.corner = CORNER if "GNOME" in os.environ.get("XDG_CURRENT_DESKTOP", "") else 0
        self.corners = None                     # {corner: pixels} when the person chose them, see share_options.py
        self.desk = ()                          # the pieces of edges that lead to a VM's monitor on the desk, see share_desk.py
        self.full, self.sent = set(), None      # monitors in full screen, and what the edges were worked out from the last time
        self.hit = None                         # where the pointer hit the edge the last time, on the desktop
        self.rest = [0.0, 0.0]
        self.stopping = self.armed = self.setting = False
        try:
            self.keys = Keys()
        except (OSError, AttributeError) as e:  # only Deskflow and Barrier need it
            log.warning("Sharing the mouse: no keyboard layout: %s", e)
            self.keys = None

    # -- D-Bus

    def _call(self, method, args, then, interface=INPUT, path=PATH, name=NAME, failed=None):
        """Call the desktop without waiting. then: called with the answer. An answer that comes after stop() is ignored. failed: called with the
        reason instead of giving up, for a call that may go wrong without harm."""
        def done(bus, result):
            try:
                answer, fds = bus.call_with_unix_fd_list_finish(result)
            except GLib.Error as e:
                if not self.stopping:
                    log.warning("Sharing the mouse: %s: %s", method, e.message)
                    (failed or self._broken)(e.message)
                return
            if not self.stopping:
                then(answer.unpack(), fds)
        self.bus.call_with_unix_fd_list(name, path, interface, method, args, None, Gio.DBusCallFlags.NONE, -1, None, None, done)

    def _ask(self, method, args, options, then, more=()):
        """A portal call whose answer comes later, as a signal. "more" comes after the options."""
        token = "virtmenu" + secrets.token_hex(6)

        def answered(_bus, _sender, _path, _interface, _signal, values):
            self.bus.signal_unsubscribe(watch)
            if not self.stopping:
                then(*values.unpack())
        watch = self.bus.signal_subscribe(NAME, REQUEST, "Response", f"{PATH}/request/{self.me}/{token}", None,
                                          Gio.DBusSignalFlags.NONE, answered)
        kinds, others = ("".join(k for k, _v in a) for a in (args, more))
        options = {"handle_token": GLib.Variant("s", token), **options}
        self._call(method, GLib.Variant(f"({kinds}a{{sv}}{others})", (*(v for _k, v in args), options, *(v for _k, v in more))), lambda *_: None)

    def _command(self, method, then=lambda *_: None, options=None):
        """One of the short orders to our session: Enable, Disable, Release and ConnectToEIS all look the same."""
        self._call(method, GLib.Variant("(oa{sv})", (self.session, options or {})), then)

    def _broken(self, text):
        self.stop()
        self.on("broken", text)

    # -- the session

    def start(self):
        """Ask for permission. The desktop shows its own question."""
        self.asking = True
        # Else the question would come from an unknown program. Desktops from before this existed say no, which is fine.
        self.bus.call(NAME, PATH, "org.freedesktop.host.portal.Registry", "Register", GLib.Variant("(sa{sv})", ("virtmenu", {})), None,
                      Gio.DBusCallFlags.NONE, -1, None, lambda *_: self.stopping or self._ask(
                          "CreateSession", [("s", "")], {"session_handle_token": GLib.Variant("s", "virtmenu" + secrets.token_hex(6)),
                                                         "capabilities": GLib.Variant("u", KEYBOARD | POINTER)}, self._created))

    def _created(self, code, results):
        """The person answered the desktop's question. After a yes, listen to what the desktop reports, and ask for the connection that carries the
        events."""
        self.asking = False
        if code:
            self.stop()
            self.on("refused")
            return
        self.session = results["session_handle"]
        for signal, heard in (("Activated", self._activated), ("Deactivated", self._deactivated), ("Disabled", self._disabled),
                              ("ZonesChanged", lambda _o: self._look())):
            self.watches.append(self.bus.signal_subscribe(
                NAME, INPUT, signal, PATH, None, Gio.DBusSignalFlags.NONE,
                lambda _b, _s, _p, _i, _n, values, heard=heard: values[0] == self.session and not self.stopping and heard(values[1])))
        self.watches.append(self.bus.signal_subscribe(NAME, SESSION, "Closed", self.session, None, Gio.DBusSignalFlags.NONE,
                                                      lambda *_: self.stopping or self._broken("The desktop ended it.")))
        self._command("ConnectToEIS", self._connected)

    def _connected(self, answer, fds):
        """The desktop gave us that connection. Hand it to libei and start watching the edges."""
        try:
            lib = library()
        except (OSError, AttributeError) as e:
            self._broken(f"libei is missing: {e}")
            return
        self.lib, self.ei = lib, lib.ei_new_receiver(None)
        lib.ei_configure_name(self.ei, b"Virt Menu")
        if lib.ei_setup_backend_fd(self.ei, fds.get(answer[0])):
            self._broken("The desktop's input connection could not be used.")
            return
        self.source = GLib.io_add_watch(lib.ei_get_fd(self.ei), GLib.PRIORITY_HIGH, GLib.IOCondition.IN | GLib.IOCondition.HUP, self._events)
        self._look()
        self.on("ready")

    def _look(self):
        self._ask("GetZones", [("o", self.session)], {}, self._zones)

    def _zones(self, code, results):
        if not code:
            self.zones, self.zone_set = list(results["zones"]), results["zone_set"]
            self._set_ways()

    def use(self, sides, full=(), corners=None, desk=()):
        """The sides on which a VM waits now. full: the monitors that a VM fills, whose edges stay closed. corners: {corner: pixels that stay closed},
        or None for what this desktop needs. desk: share_desk.Desk.ways_out(), which stay open whatever the others say."""
        desk = tuple(sorted(desk))
        if set(sides) != self.sides or set(full) != self.full or corners != self.corners or desk != self.desk:
            self.sides, self.full, self.corners, self.desk = set(sides), set(full), corners, desk
            if self.session and self.zones and self.activation is None:
                self._set_ways()

    def _basis(self):
        """What the edges depend on. When it is not what was sent last, they have to be sent anew."""
        return self.zone_set, frozenset(self.sides), frozenset(self.full), frozenset((self.corners or {}).items()), self.desk

    def closed(self, side):
        """How much of the two ends of this edge stays closed."""
        return self.corner if self.corners is None else tuple(self.corners.get(c, 0) for c in ENDS[side])

    def pieces(self):
        """[(what it leads to, piece)] of all edges to watch, and self.ways on the way. What it leads to is a side for the grid, or ("desk", side). Where both would want the
        same place, the desk has it, because it is known exactly what stands there."""
        self.ways, out = {}, []
        for side in sorted(self.sides):
            parts, self.ways[side] = edge(self.zones, side)
            out += [(side, p) for p in without(still_open(parts, self.full, self.closed(side)), [q for s, q in self.desk if s == side])]
        for side, p in self.desk:               # it is open to its ends, as between two monitors of this computer, unless the person chose dead corners
            whole = edge(self.zones, side)[0]
            dead = without(whole, still_open(whole, (), self.closed(side))) if self.corners else []
            out += [(("desk", side), q) for q in without([p], dead)]
        return out

    def along(self, side, pixels):
        """What part of this whole edge so many pixels are."""
        a, b = self.ways.get(side, (0, 1000))
        return pixels / max(b - a, 1)

    def _set_ways(self):
        """Tell the desktop the edges. It takes new ones only while it does not watch the old ones."""
        if self.setting:                        # _ways_set looks again
            return
        self.setting = True
        if self.armed:
            self.armed = False
            self._command("Disable", lambda *_: self._send_ways())
        else:
            self._send_ways()

    def _send_ways(self):
        """Tell the desktop which edges to watch. One side can consist of several pieces, when the monitors are not equally high. The numbers of
        the pieces are ours, so that we know the side again later."""
        barriers, self.barriers, self.sent = [], {}, self._basis()
        for n, (side, part) in enumerate(self.pieces(), 1):
            self.barriers[n] = side
            barriers.append({"barrier_id": GLib.Variant("u", n), "position": GLib.Variant("(iiii)", part)})
        self._ask("SetPointerBarriers", [("o", self.session)], {}, self._ways_set, [("aa{sv}", barriers), ("u", self.zone_set)])

    def _ways_set(self, code, results):
        """The desktop took the edges, or some of them. When the wishes or the monitors changed meanwhile, they are sent again. Otherwise watching
        begins."""
        self.setting = False
        if failed := results.get("failed_barriers"):
            log.warning("Sharing the mouse: the desktop did not take the edges %s", [self.barriers.get(n) for n in failed])
        if self.sent != self._basis():
            self._set_ways()
        elif not code and len(failed or ()) < len(self.barriers):
            self.armed = True
            self._command("Enable")

    def _activated(self, options):
        """The pointer hit one of our edges, and from now on the mouse and keyboard come to us. Work out how far along the edge it was, from 0 to
        1, so that it comes out at the same height."""
        self.activation = options.get("activation_id", 0)
        if self.keys:
            self.keys.let_go()
        self.hit = x, y = options.get("cursor_position", (0, 0))
        side = self.barriers.get(options.get("barrier_id"))
        if isinstance(side, tuple):
            self.rest = [0.0, 0.0]
            self.on("entered_desk", side[1], x, y)
            return
        if side is None:                        # older desktops do not say which
            side = min(self.ways, default=None, key=lambda s: min(
                (abs((x if s in ("left", "right") else y) - p[0 if s in ("left", "right") else 1]) for p in edge(self.zones, s)[0]), default=1e9))
        if side is None:
            self.release()
            return
        a, b = self.ways[side]
        self.rest = [0.0, 0.0]
        self.on("entered", side, min(max(((y if side in ("left", "right") else x) - a) / (b - a), 0.0), 1.0))

    def release(self, side=None, along=0.0, at=None):
        """Give the mouse and keyboard back to Ubuntu, with the pointer next to the edge, or at this place of its screens."""
        if self.activation is None or not self.session:
            return
        options = {"activation_id": GLib.Variant("u", self.activation)}
        self.activation = None
        parts = edge(self.zones, side)[0] if side else []
        if at:
            options["cursor_position"] = GLib.Variant("(dd)", at)
        if parts:
            a, b = edge(self.zones, side)[1]    # it may come back on another side than it went out
            at, n = a + along * (b - a), 1 if side in ("left", "right") else 0
            part = min(parts, key=lambda p: max(p[n] - at, at - p[n + 2], 0))       # monitors of different heights leave gaps
            at = min(max(at, part[n]), part[n + 2])
            line = part[1 - n] + {"left": 2, "top": 2, "right": -3, "bottom": -3}[side]
            options["cursor_position"] = GLib.Variant("(dd)", (line, at) if n else (at, line))
        self._command("Release", options=options)
        if self.sent != self._basis():
            self._set_ways()

    def _deactivated(self, _options):
        """The desktop took the mouse back. When that was not our doing, the person pressed its emergency keys. GNOME stops watching the edges then,
        without saying so, and the pointer could never go out again. So the edges are always sent anew."""
        if self.activation is not None:         # not our doing: Super+Shift+Escape
            self.activation = None
            self.on("taken_back")
            self._set_ways()

    def _disabled(self, _options):
        self.armed = False
        self._deactivated(_options)
        # The screen was locked, or the monitors changed. Carry on when that is over.
        GLib.timeout_add_seconds(2, lambda: bool(self.session and not self.stopping and self._look()))

    # -- what the hands do

    def _events(self, _fd, _condition):
        """Hand on what the mouse and keyboard did. Movements that wait together are added up and sent as one, so that a slow receiver does not
        fall behind. They go out before a click or a key, or the click would land in the wrong place."""
        lib, dx, dy = self.lib, 0.0, 0.0
        if self.stopping or not self.ei:
            return False
        lib.ei_dispatch(self.ei)
        while self.ei and (e := lib.ei_get_event(self.ei)):
            kind = lib.ei_event_get_type(e)
            if kind == MOTION:
                dx += lib.ei_event_pointer_get_dx(e)
                dy += lib.ei_event_pointer_get_dy(e)
            else:
                if dx or dy:
                    self.on("moved", dx, dy)
                    dx = dy = 0.0
                if kind == KEY:
                    code, down = lib.ei_event_keyboard_get_key(e), lib.ei_event_keyboard_get_key_is_press(e)
                    self.on("key", code, down, *(self.keys.key(code, down) if self.keys else (0, 0)))
                elif kind == CLICK:
                    self.on("click", lib.ei_event_button_get_button(e), lib.ei_event_button_get_is_press(e))
                elif kind == SCROLL_STEPS:
                    self.on("scrolled", lib.ei_event_scroll_get_discrete_dx(e), lib.ei_event_scroll_get_discrete_dy(e))
                elif kind == SCROLL:            # a touchpad. One step of a wheel is 15 of these
                    self.rest[0] += lib.ei_event_scroll_get_dx(e) * 8
                    self.rest[1] += lib.ei_event_scroll_get_dy(e) * 8
                    right, down = int(self.rest[0]), int(self.rest[1])
                    self.rest[0] -= right
                    self.rest[1] -= down
                    if right or down:
                        self.on("scrolled", right, down)
                elif kind == SEAT:
                    lib.ei_seat_bind_capabilities(ctypes.c_void_p(lib.ei_event_get_seat(e)), *(ctypes.c_int(c) for c in CAPS), ctypes.c_void_p(None))
                elif kind == DEVICE and self.keys:
                    self._layout(lib.ei_event_get_device(e))
                elif kind == MODIFIERS and self.keys:
                    self.keys.held(*(getattr(lib, "ei_event_keyboard_get_xkb_" + n)(e) for n in ("mods_depressed", "mods_latched", "mods_locked", "group")))
                elif kind == DISCONNECT:
                    lib.ei_event_unref(e)
                    self._broken("The desktop closed the input connection.")
                    return False
            lib.ei_event_unref(e)
        if dx or dy:
            self.on("moved", dx, dy)
        return True

    def _layout(self, device):
        """The layout comes as a file with the keyboard."""
        if layout := self.lib.ei_device_keyboard_get_keymap(device):
            size = self.lib.ei_keymap_get_size(layout)
            if not self.keys.layout(os.pread(self.lib.ei_keymap_get_fd(layout), size, 0).rstrip(b"\0")):
                log.warning("Sharing the mouse: the keyboard layout could not be read")

    def stop(self):
        self.stopping, self.asking = True, False
        for w in self.watches:
            self.bus.signal_unsubscribe(w)
        self.watches = []
        if self.ei:
            GLib.source_remove(self.source)
            self.lib.ei_unref(self.ei)
            self.ei = None
        if self.session:
            self._close()
            self.session = None

    def _close(self):
        """Tell the desktop that we are done. Nobody waits for the answer, because the program may be on its way out."""
        self.bus.call(NAME, self.session, SESSION, "Close", None, None, Gio.DBusCallFlags.NONE, -1, None, None)


class Direct(Capture):
    """The same without Ubuntu's question, for a person who chose that in Virt Menu.

    The portal shows its window at every start of this program, and GNOME 50 in Ubuntu 26.04 cannot remember the answer (GNOME 51 can). Behind the
    portal stands this interface of GNOME's Mutter. It serves every program of the person that runs outside a sandbox, so using it changes no
    setting and opens nothing that was closed before. Super+Shift+Escape works as before, because Mutter itself looks after that.

    GNOME calls the interface private, so it can change with a new version. When it is not there or does not do as expected, "broken" comes before
    "ready", and share_agent.py goes back to the portal and its question."""

    def start(self):
        self._call("CreateSession", GLib.Variant("(u)", (KEYBOARD | POINTER,)), self._made, MUTTER, MUTTER_PATH, MUTTER)

    def _command(self, method, then=lambda *_: None, options=None):
        """Mutter's orders go to the session itself, and only Release takes options. Mutter says no to an order that comes too late, such as Release
        when the person pressed Super+Shift+Escape in the same moment. The portal hides that. Here it goes to the log, and the next step follows."""
        args = GLib.Variant("(a{sv})", ({k: v for k, v in (options or {}).items() if k == "cursor_position"},)) if method == "Release" else None
        self._call(method, args, then, MUTTER + ".Session", self.session, MUTTER, None if method == "ConnectToEIS" else lambda _why: then())

    def _made(self, answer, _fds):
        """The session is there. Mutter's signals carry bare values in a fixed order, so they are put into the shape that the portal gives them."""
        self.session = answer[0]
        for signal, heard in (
                ("Activated", lambda way, turn, place: self._activated({"barrier_id": way, "activation_id": turn, "cursor_position": place})),
                ("Deactivated", lambda _turn: self._deactivated({})), ("Disabled", lambda: self._disabled({})), ("ZonesChanged", self._moved),
                ("Closed", lambda: self._broken("The desktop ended it."))):
            self.watches.append(self.bus.signal_subscribe(
                MUTTER, MUTTER + ".Session", signal, self.session, None, Gio.DBusSignalFlags.NONE,
                lambda _b, _s, _p, _i, _n, values, heard=heard: self.stopping or heard(*values.unpack())))
        self._command("ConnectToEIS", self._connected)

    def _moved(self):
        """The monitors changed. Mutter forgets the edges and stops watching by itself then, and does not say so."""
        self.armed = False
        self._deactivated({})
        self._look()

    def _look(self):
        self._command("GetZones", lambda *found: found and self._zones(0, {"zone_set": found[0][0], "zones": found[0][1]}))

    def _send_ways(self):
        """Tell Mutter the edges, one at a time. It gives each piece a number of its own, so those are kept to know the side again. An edge that it
        does not take is left out, like the portal does it."""
        self.barriers, self.sent = {}, self._basis()
        parts = self.pieces()

        def add(*_):
            if not parts:
                self._ways_set(0 if self.barriers else 1, {})
                return
            side, piece = parts.pop()

            def taken(answer, _fds):
                self.barriers[answer[0]] = side
                add()
            self._call("AddBarrier", GLib.Variant("(u(iiii))", (self.zone_set, piece)), taken, MUTTER + ".Session", self.session, MUTTER, add)
        self._command("ClearBarriers", add)

    def _close(self):
        self.bus.call(MUTTER, self.session, MUTTER + ".Session", "Close", None, None, Gio.DBusCallFlags.NONE, -1, None, None)
