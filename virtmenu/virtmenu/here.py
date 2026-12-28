"""This computer as one more stop on the way through the VMs: VM, VM, this computer, and the first VM again.

Its screen is the real desktop and not a picture of it. A picture would show Virt Menu, which shows the picture, and so on without an end. So at this
computer's turn, Virt Menu's window gets out of the way.

The way back needs the key while Virt Menu is not in front. With Wayland no program sees the keys of another one, so only the desktop can listen for
it. GNOME takes a shortcut of its own for that, which calls this window over D-Bus. Three rules keep that from being a nuisance:
- The shortcuts are there only while Virt Menu runs and is not in front. In front it sees the key itself, and with it how long it stays down.
- A key that already does something on this desktop is left alone, and the page Next VM says so.
- What a crash left behind is taken away at the next start.
The click with the wheel belongs to the desktop's programs there. The person can have it taken from them, see WheelHere and wheel_root.py."""
import os
import socket
import time

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

from . import flip, identify, in_vm, mesh_list, share, share_options, wheel_root  # noqa: E402
from .debug import log  # noqa: E402

HERE = "here"                                   # stands for this computer among the pages of the other stops
NAME, PATH = "org.virtmenu.Window", "/org/virtmenu/Window"
INTERFACE = f"<node><interface name='{NAME}'><method name='Next'/></interface></node>"
MEDIA = "org.gnome.settings-daemon.plugins.media-keys"
OWN = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/virtmenu-next-{}/"
OTHERS = ("org.gnome.desktop.wm.keybindings", "org.gnome.shell.keybindings", "org.gnome.mutter.keybindings", "org.gnome.mutter.wayland.keybindings", MEDIA)
# busctl is part of systemd and answers in a few milliseconds, where a second Virt Menu would take a second to start. Nothing is started when the
# window is gone.
COMMAND = f"busctl --user --auto-start=no call {NAME} {PATH} {NAME} Next"
LOOK = 400                                      # milliseconds between two looks at whether Virt Menu is in front


def computer():
    """The name of this computer, as its lists and labels have it."""
    return socket.gethostname().split(".")[0]


def accelerator(key):
    """A key from the settings in GNOME's way of writing it, such as "<Primary>F10". Empty when this keyboard has no name for it."""
    _ok, keyval, *_rest = Gdk.Keymap.get_for_display(Gdk.Display.get_default()).translate_keyboard_state(key["code"] + flip.X_KEYCODES, 0, 0)
    mods = 0
    for role, bit, _c, _w in share_options.MODIFIERS:
        mods |= int(flip.GTK_MODIFIERS[role]) if key["mods"] & bit else 0
    return Gtk.accelerator_name(keyval, Gdk.ModifierType(mods)) if keyval else ""


def same(a, b):
    """Whether two ways of writing a shortcut mean the same one. "<Primary>" and "<Control>" do, for example."""
    a, b = Gtk.accelerator_parse(a), Gtk.accelerator_parse(b)
    return bool(a.accelerator_key) and tuple(a) == tuple(b)


def settings(schema, path=None):
    """GNOME's settings of this kind, or None on a desktop that does not have them. Asking for a missing one would end the whole program."""
    source = Gio.SettingsSchemaSource.get_default()
    if not source or not source.lookup(schema, True):
        return None
    return Gio.Settings.new_with_path(schema, path) if path else Gio.Settings.new(schema)


class Shortcuts:
    """The key and Ctrl+F11 as shortcuts of the desktop, while they are needed."""

    def __init__(self):
        self.there = False
        # The settings can be there without the desktop that follows them, because other desktops use parts of GNOME.
        self.media = settings(MEDIA) if "GNOME" in os.environ.get("XDG_CURRENT_DESKTOP", "").split(":") else None
        self.put([])                            # a crash may have left them

    def own(self, path):
        return path.startswith(OWN.split("{")[0])

    def taken_by(self, key):
        """What this shortcut does on the desktop already, in the desktop's own words. Empty when it is free."""
        for schema in OTHERS:
            s = settings(schema)
            for name in s.list_keys() if s else ():
                value = s.get_value(name)
                if value.get_type_string() in ("as", "s") and name != "custom-keybindings" and any(same(k, key) for k in (value.unpack() if value.get_type_string() == "as" else [value.unpack()])):
                    return name.replace("-", " ")
        for path in self.media.get_strv("custom-keybindings") if self.media else ():
            s = settings(MEDIA + ".custom-keybinding", path)
            if not self.own(path) and s and same(s.get_string("binding"), key):
                return s.get_string("name")
        return ""

    def put(self, keys):
        """Have these shortcuts and no others. Each gets a place of its own in GNOME's list, which keeps the person's own ones as they are."""
        self.there = bool(keys)
        if not self.media:
            return
        old = self.media.get_strv("custom-keybindings")
        paths = [OWN.format(i) for i in range(len(keys))]
        for path, key in zip(paths, keys, strict=True):
            s = settings(MEDIA + ".custom-keybinding", path)
            s.set_string("name", "Virt Menu: next screen")
            s.set_string("command", COMMAND)
            s.set_string("binding", key)
        new = [p for p in old if not self.own(p)] + paths
        if new != old:
            self.media.set_strv("custom-keybindings", new)
        for path in set(old) - set(new):        # nothing of a shortcut stays behind once it is off the list
            s = settings(MEDIA + ".custom-keybinding", path)
            for name in ("name", "command", "binding"):
                s.reset(name)
        Gio.Settings.sync()                     # or the end of the program could come before it is written


class WheelHere:
    """The click with the wheel on the desktop, while Virt Menu is not in front. The service of wheel_root.py takes it away from the mouse for as long as we are
    connected, and sends a byte for each click. If Virt Menu ends in whatever way, the connection ends with it, and the click is back with the desktop."""

    def __init__(self, clicked):
        """clicked: what to do at each click."""
        self.clicked, self.line, self.watch, self.said = clicked, None, 0, False

    @staticmethod
    def ready():
        """Whether the service runs, and for this person."""
        try:
            return os.stat(wheel_root.SOCKET).st_uid == os.getuid()
        except OSError:
            return False

    def want(self, on):
        """Take the click, or give it back. Asked at every look, so a service that started again is found by itself."""
        if on and not self.line:
            line = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM | socket.SOCK_CLOEXEC | socket.SOCK_NONBLOCK)
            try:
                line.connect(wheel_root.SOCKET)
            except OSError as why:
                line.close()
                if not self.said:               # once, and not at every look
                    log.warning("The click with the wheel cannot be taken from the desktop: %s", why)
                self.said = True
                return
            self.line, self.said = line, False
            self.watch = GLib.io_add_watch(line.fileno(), GLib.PRIORITY_DEFAULT, GLib.IOCondition.IN | GLib.IOCondition.HUP | GLib.IOCondition.ERR, self.heard)
        elif not on and self.line:
            GLib.source_remove(self.watch)
            self.close()

    def close(self):
        self.line.close()
        self.line, self.watch = None, 0

    def heard(self, _fd, _what):
        """A click, or the end of the service. Several clicks at once count as one: they came while this window was busy, and the person saw nothing move."""
        try:
            data = self.line.recv(64)
        except BlockingIOError:
            return True
        except OSError:
            data = b""
        if not data:
            log.info("The service for the wheel ended")
            self.close()
            return False
        self.clicked()
        return True


class Here:
    """The part of the main window that goes to this computer's screen and comes back from it."""
    shortcuts = bus_name = None

    def start_here(self):
        """Listen for the shortcut's call, and put it on the desktop whenever Virt Menu is not in front."""
        self.shortcuts = Shortcuts()
        self.wheel_here = WheelHere(self.from_desktop)
        if in_vm.SHOWN_IN:                      # on the monitors of a VM. The desktop's shortcuts belong to the first window
            return

        def called(_bus, _who, _path, _interface, _method, _args, answer):
            answer.return_value(None)
            GLib.idle_add(lambda: self.from_desktop() and False)

        def got(bus, _name):
            bus.register_object(PATH, Gio.DBusNodeInfo.new_for_xml(INTERFACE).interfaces[0], called, None, None)
        # A second Virt Menu does not get the name, and the shortcut then goes on calling the first one.
        self.bus_name = Gio.bus_own_name(Gio.BusType.SESSION, NAME, Gio.BusNameOwnerFlags.DO_NOT_QUEUE, got, None, None)
        self.looking = GLib.timeout_add(LOOK, self.look_front)
        self.connect("destroy", self.stop_here)

    def stop_here(self, *_):
        """The window closes. No look may follow, or it would find Virt Menu not in front and put the shortcuts back for good."""
        GLib.source_remove(self.looking)
        self.closed = True
        self.shortcuts.put([])
        self.wheel_here.want(False)
        Gio.bus_unown_name(self.bus_name)

    def in_front(self):
        """Whether the keys come to Virt Menu now: to one of its windows, or to FreeRDP inside of it."""
        if time.monotonic() - self.leaving < 1:
            return False                        # on its way out, see to_desktop()
        if any(w.is_active() for w in Gtk.Window.list_toplevels()):
            return True
        pane = self.visible_view().pane if self.showing_screen() else None
        try:
            return bool(getattr(pane, "x", None) and pane.has_keyboard())
        except Exception:                       # the session of Remote Desktop is just closing
            return False

    def wanted_shortcuts(self):
        """[(shortcut, what it does on this desktop already)] for the ways back."""
        keys = [accelerator(flip.key_of(self.cfg)), "<Primary>F11", "<Primary><Super>F11"]
        return [(k, self.shortcuts.taken_by(k)) for i, k in enumerate(keys) if k and not any(same(k, other) for other in keys[:i])]

    def look_front(self):
        """Virt Menu came to the front or left it: take the shortcuts off the desktop, or put them there."""
        if self.closed:                         # to_desktop() asks for a look of its own, which can come late
            return False
        try:
            want = self.cfg["next_here"] and not self.in_front()
            if want != self.shortcuts.there:
                self.shortcuts.put([k for k, other in self.wanted_shortcuts() if not other] if want else [])
            # While the mouse is on another computer or in a VM of the shared mouse, the click belongs there.
            self.wheel_here.want(want and self.cfg["next_wheel_here"] and not share.running().get("inside"))
        except Exception:                       # the next look can work. GLib would end the timer
            if not self.look_failed:
                log.exception("The shortcuts for the way back from the desktop")
            self.look_failed = True
        return True

    look_failed = closed = False
    away = False                                # whether the window got out of the way for the desktop, see to_desktop()
    leaving = -10.0                             # when the window last began to get out of the way

    def stops(self):
        """Every stop on the way of Next VM, in its order: [(page that shows its screen, name, whether it is on)]. The VMs come first, as in the lists, then
        this computer. One that is off is passed by, but it keeps its place, so that the way can begin at its page. MeshCentral computers have a round of their own, see stops_from()."""
        vms = [(f"screen|{uri}|{v['uuid']}", v["name"], v["state"] == "running") for uri in self.hosts if isinstance(self.data.get(uri), dict) for v in self.data[uri]["vms"]
               if v["uuid"] != in_vm.SHOWN_IN or self.own_shown]          # not the VM that shows this very window
        vms += [(f"dos|{m['uuid']}", m["name"], on) for m, on in self.dos]       # as they stand in the list
        return [*vms, *([(HERE, computer(), True)] if self.cfg["next_here"] else [])]

    def stops_from(self, page):
        """The stops of the round that this page is in: those of its group for a MeshCentral computer, and otherwise the VMs with this computer."""
        if page and page.startswith("mesh|"):
            place = mesh_list.place_of(self.mesh_servers, *page.split("|")[1:3])
            return self.group_stops(place) if place else []
        return self.stops()

    def stop_of(self, node):
        """The stop that a page or a display belongs to. Everything of a VM counts as its screen, whatever kind of page or display it is."""
        vm = node.split("|")[1:3]
        if node == "desk":                      # its picture in the window, see desk_pane.py
            return HERE
        return "|".join(["screen", *vm]) if len(vm) == 2 and self.vm(*vm) else node

    def marked_stop(self):
        """The stop that is highlighted in the list on the right, or None."""
        node = self.chosen()                    # without a click in the list, it is the computer that the open page is about
        return node.replace("vm|", "screen|", 1) if node and node.split("|")[0] in ("vm", "mesh", "dos", HERE) else None

    def mark_stop(self, page):
        """The highlight goes along with the key, so that the list always says where the next press goes on from. The page beside the list stays as it is, because what the key
        shows can be on another monitor, or be the desktop."""
        node = page.replace("screen|", "vm|", 1)
        if node in self.nodes:                  # not when the list has other computers now, such as those of MeshCentral
            self.pointed = node
            if node.startswith("vm|"):
                self.vm_now = self.vm_of(node)
            self.rebuild_parts()
            self._mark_quietly()

    def to_desktop(self):
        """The window goes out of the way with everything that belongs to it, and stays in full screen if it was. That is for the button, and for a full screen that covers the only monitor.
        Otherwise this computer's turn is a picture in the window, because the person doesn't want it minimized."""
        if in_vm.SHOWN_IN:
            self.say("This computer's own desktop shows only on its own monitors.")
            return
        log.info("Next is this computer")
        area = self.get_display().get_monitor_at_window(self.get_window()).get_geometry()
        if self.full:
            self.full.away()                    # the bar is a window of its own, and would stay
        self.iconify()
        self.away = True
        # The desktop needs a moment to take the keyboard away from here. The shortcuts do not wait for that, or a quick second press would be lost.
        self.leaving = time.monotonic()
        self.look_front()
        ways = [k for k, other in self.wanted_shortcuts() if not other] if self.shortcuts.media else []
        way = f"{flip.ways(self.cfg)}: next VM" if ways and same(ways[0], accelerator(flip.key_of(self.cfg))) else f"{flip.FIXED}: next VM" if ways else "Virt Menu is in the dock"
        self.unlabel()
        self.labels = [identify.Label(self, computer(), ["This computer", way], lambda: (area.x, area.y, area.width, area.height),
                                      self.full.height if self.full else 0)]      # in the same place as on the VMs
        self.labels_clock = GLib.timeout_add(2500, self.desktop_label_over)

    def desktop_label_over(self):
        self.labels_clock = None
        self.unlabel()
        return False

    def from_desktop(self):
        """The shortcut was pressed on the desktop: on to the first VM, and the window comes back."""
        if self.in_front():                     # it came to the front in the same moment
            self.next_vm("the desktop's shortcut")
        else:
            self.time_the_way(time.monotonic())
            away, going = self.away, self.round
            self.next_vm("the desktop's shortcut", HERE if away else None)
            if not away and not going:          # the window was only behind others, and still shows what it did
                self.come_back()

    def time_the_way(self, began):
        """Write into the log how long it takes until the window is back with the keyboard. That depends on the desktop and the VM's display, so only
        the log of the computer itself can tell why it is slow there."""
        def came(_w, _what):
            if self.is_active():
                self.disconnect(there)
                log.info("Back from the desktop after %.2f seconds", time.monotonic() - began)
        there = self.connect("notify::is-active", came)

    def close_overview(self):
        """Close GNOME's overview, if it is open. Other desktops have nobody by this name, and then nothing happens: the answer is not waited for, so that
        a desktop that is slow or missing cannot hold up the window."""
        try:
            bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            bus.call("org.gnome.Shell", "/org/gnome/Shell", "org.freedesktop.DBus.Properties", "Set",
                     GLib.Variant("(ssv)", ("org.gnome.Shell", "OverviewActive", GLib.Variant("b", False))),
                     None, Gio.DBusCallFlags.NO_AUTO_START, 1000, None, None)
        except GLib.Error as why:               # no session bus at all
            log.info("The desktop's overview could not be closed: %s", why)

    def come_back(self, tries=6):
        """Bring the window to the front. GNOME gives the keyboard only to a window that can say that the person asked for it after they last did
        something elsewhere, so it needs the time of right now.

        While GNOME shows its overview (the Super key, or the pointer in the top left corner), it leaves every window where it is, so the overview is
        closed first. That takes a moment, so this looks again a little later. tries: how often it still may, so that a desktop that refuses is not
        asked for ever."""
        self.leaving, self.away = -10.0, False
        self.close_overview()
        gdk = self.get_window()
        self.deiconify()
        try:
            gi.require_version("GdkX11", "3.0")
            from gi.repository import GdkX11
            self.present_with_time(GdkX11.x11_get_server_time(gdk))
        except (ImportError, ValueError, TypeError):    # not a window of the X server
            self.present()

        def there():
            if not self.closed and tries and (self.get_window().get_state() & Gdk.WindowState.ICONIFIED or not self.in_front()):
                log.info("The window did not come back from the desktop, so it is asked again")
                self.come_back(tries - 1)
            return False
        GLib.timeout_add(250, there)
