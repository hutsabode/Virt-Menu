"""Live VM screens that fill the right side of the window: VNC, SPICE, RDP, serial."""
import os
import re
import shutil
import socket
import subprocess
import urllib.parse

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GtkVnc", "2.0")
gi.require_version("SpiceClientGLib", "2.0")
gi.require_version("SpiceClientGtk", "3.0")
gi.require_version("Vte", "2.91")
from gi.repository import (Gdk, GLib, GObject, Gtk, GtkVnc, Pango, SpiceClientGLib, SpiceClientGtk, Vte)  # noqa: E402

from . import distro, screen_text
from .cards import ask_card
from .debug import log  # noqa: E402
from .ui import Scroll, make_menu, open_menu  # noqa: E402

# SPICE objects define their own connect(), which hides the signal method.
on = GObject.GObject.connect

FIT, GUEST, ACTUAL = "fit", "guest", "actual"
MODES = [(FIT, "Scale to window"), (GUEST, "Resize VM to window"), (ACTUAL, "Actual size")]
KEYS = {"Ctrl+Alt+Delete": ["Control_L", "Alt_L", "Delete"],
        "Ctrl+Alt+Backspace": ["Control_L", "Alt_L", "BackSpace"],
        **{f"Ctrl+Alt+F{n}": ["Control_L", "Alt_L", f"F{n}"] for n in range(1, 13)},
        "Print Screen": ["Print"]}


class HoldKeys:
    """While the pointer is over the picture of a VM that has the keyboard, every key goes there. Else this computer's desktop acts on some
    of them, too: the Super key opened its own menu, which then swallowed the next press. A click elsewhere always ends it, because the
    window or the picture loses the focus then. SPICE's widget does this by itself."""

    def __init__(self, widget):
        """widget: the display that should get all keys, also those that the desktop would take, while the mouse is over it."""
        self.w, self.over, self.held, self.pause, self.timer = widget, False, False, False, 0
        widget.add_events(Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK | Gdk.EventMask.FOCUS_CHANGE_MASK)
        widget.connect("enter-notify-event", self._crossed, True)
        widget.connect("leave-notify-event", self._crossed, False)
        widget.connect("motion-notify-event", self._moved)      # XWayland leaves out some crossings
        for name in ("focus-in-event", "focus-out-event"):
            widget.connect_after(name, lambda *_: self.look())
        for name in ("unmap", "unrealize"):
            widget.connect(name, lambda *_: self.release())

    def _crossed(self, _w, event, over):
        if event.mode == Gdk.CrossingMode.NORMAL:       # not the ones that a grab makes up
            self.over = over
            self.look()
        return False

    def _moved(self, *_):
        if not self.over:
            self.over = True
            self.look()
        return False

    def look(self, again=False):
        """Take the keyboard or give it back, as it should be now. "again": something else may have ended it."""
        top = self.w.get_toplevel()
        want = self.over and not self.pause and self.w.has_focus() and isinstance(top, Gtk.Window) and top.is_active()
        if want and (again or not self.held):
            self.held = self._seat().grab(self.w.get_window(), Gdk.SeatCapabilities.KEYBOARD, True, None, None, None) == Gdk.GrabStatus.SUCCESS
            if self.held and not self.timer:
                self.timer = GLib.timeout_add(200, self._check)
        elif not want:
            self.release()
        return False

    def _check(self):
        """While the keyboard is held, XWayland does not say that another window became the active one. The desktop does."""
        if self.held and not self._in_front():
            self.over = False
            self.release()
        if not self.held:
            self.timer = 0
        return self.held

    def _in_front(self):
        active, mine = self.w.get_screen().get_active_window(), self.w.get_toplevel().get_window()
        if not hasattr(mine, "get_xid"):                # without XWayland, the desktop says it itself
            return self.w.get_toplevel().is_active()
        return bool(active) and active.get_xid() == mine.get_xid()

    def release(self):
        if self.held:
            self.held = False
            self._seat().ungrab()

    def _seat(self):
        return self.w.get_display().get_default_seat()


class Shaped(Gtk.Bin):
    """Holds a live screen and gives it an area with exactly the picture's proportions: at the top in the window, right below the buttons,
    and in the middle in full screen.

    VNC and SPICE paint everything black that their picture does not cover. With this, there is nothing around the picture that they could
    paint, and the window's own colour shows there. They also find the mouse by themselves, whatever area they get."""

    def __init__(self):
        """At first the screen fills everything, until the picture's size is known."""
        super().__init__()
        self.set_has_window(False)
        self.ratio = None

    def take(self, ratio):
        """ratio: width by height of the picture, or None to fill everything."""
        if ratio != self.ratio:
            self.ratio = ratio
            self.queue_resize()

    def do_get_preferred_width(self):
        """GTK asks for the least and the best width. SPICE wants 640 x 480 at least, which would keep a small window from getting smaller and
        narrow the lists beside it. A picture that is scaled can be smaller. In its real size it scrolls, and needs what it asks for."""
        least, best = Gtk.Bin.do_get_preferred_width(self)
        return (min(least, 240), best) if self.ratio else (least, best)

    def do_get_preferred_height(self):
        """The same for the height."""
        least, best = Gtk.Bin.do_get_preferred_height(self)
        return (min(least, 160), best) if self.ratio else (least, best)

    def do_size_allocate(self, a):
        """GTK tells how much room there is. The screen gets the largest part of it that has the right proportions."""
        self.set_allocation(a)
        child, r = self.get_child(), Gdk.Rectangle()
        if not child or not child.get_visible():
            return
        wide, high = a.width, a.height
        if self.ratio:
            wide, high = min(wide, round(high * self.ratio)), min(high, round(wide / self.ratio))
        r.width, r.height = max(wide, 1), max(high, 1)
        full = self.get_toplevel().get_style_context().has_class("vm-full")         # see Screens.toggle_fullscreen()
        r.x, r.y = a.x + (a.width - r.width) // 2, a.y + ((a.height - r.height) // 2 if full else 0)
        child.size_allocate(r)


class Pane(Gtk.Box):
    """Base class. on_end(message) is called once when the session is over."""
    can_send_keys = can_screenshot = True
    modes = (FIT, GUEST, ACTUAL)

    def __init__(self, on_end, mode=FIT):
        """on_end: called with the reason when the display closes. mode: how it follows the size of the window."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.on_end, self.mode, self.ended = on_end, mode, False
        self.note = Gtk.Label(label="Connecting…", vexpand=True)
        self.pack_start(self.note, True, True, 0)
        self.scroll = self.shaped = None

    aim = None                                  # puts the mouse right in a VM with several screens, see aim.py. None where that isn't needed

    def aim_with(self, aim):
        """Let it have the mouse of this display. It leaves what it doesn't need. SPICE has no picture to watch before its first connection, so show_widget() asks for this again."""
        self.aim = aim
        if self.shaped and self.shaped.get_child():
            aim.watch(self.screen)

    locked = False                              # whether the mouse is held in this picture
    free_key = "Ctrl+Alt"                       # what gives it back
    tells = True                                # whether the window says so each time. Who doesn't know it takes the program for dead, because no click reaches anything else

    def free_mouse(self):
        """Give the mouse back to this computer, if this display holds it. Until then, every click anywhere goes to the VM, and the rest of the program seems to hang. It is called when the display leaves the
        window or the full screen, whatever took its place, so it has to work at any time and more than once."""
        if self.locked:
            self.lock(False)

    def _free_when_gone(self):
        """For a display whose library holds the mouse with a click: another page, another display of the same VM, another window and the end of the display all unmap it first."""
        self.connect("unmap", lambda *_: self.free_mouse())

    def _holds(self, on):
        """The display took the mouse, or gave it back."""
        if on != self.locked:
            self.locked = on
            log.info("The mouse is %s", f"held in a VM's picture ({type(self).__name__})" if on else f"free again ({type(self).__name__})")
            say = getattr(self.get_toplevel(), "say", None)
            if on and self.tells and say:
                say(f"This VM holds the mouse now. {self.free_key} gives it back")

    def carrier(self, _take, _say):
        """What brings copied text to this screen and back, see screen_text.py. None where another way does it, or none."""

    def show_widget(self, w):
        """Put the live screen in place of the note "Connecting"."""
        if self.scroll is None:
            self.scroll = Scroll()
            self.scroll.get_style_context().add_class("vm-screen")
            self.pack_start(self.scroll, True, True, 0)
            self.shaped = Shaped()
            self.scroll.add_with_viewport(self.shaped)
        old = self.shaped.get_child()
        if old:
            self.shaped.remove(old)
        w.set_hexpand(True)
        w.set_vexpand(True)
        self.shaped.add(w)
        self.screen = w
        if self.aim:
            self.aim.watch(w)
        self.hide_note()
        self.scroll.show_all()
        self.set_mode(self.mode)

    def source_size(self):
        """(width, height) of the VM's screen in pixels, or None when that is not known. Each kind of display asks its own connection.
        Terminals fill all of their room, so they leave it at None."""

    def shape(self):
        """(width, height) whose proportions the area for this picture should have, or None when it fills any area. At actual size and
        when the VM follows the window there is nothing to fit."""
        size = self.source_size() if self.mode == FIT else None
        return size if size and min(size) > 0 else None

    def room(self):
        """(width, height) of the area that the picture could use now."""
        a = (self.scroll or self).get_allocation()
        return a.width, a.height

    def settling(self):
        """Whether the picture is not there yet, so that nothing can be said about its proportions."""
        return self.note.get_visible()

    def reshape(self):
        """Bring the area in line with the picture. Called often, because a VM can change its resolution at any time."""
        if self.shaped:
            size = self.shape()
            self.shaped.take(size and size[0] / size[1])

    def hide_note(self):
        self.note.set_no_show_all(True)
        self.note.hide()

    def set_mode(self, mode):
        self.mode = mode
        if self.scroll:
            p = Gtk.PolicyType.AUTOMATIC if mode == ACTUAL else Gtk.PolicyType.NEVER
            self.scroll.set_policy(p, p)
            # At actual size the screen gets no more room than its picture has, or it would paint the rest black.
            align = Gtk.Align.CENTER if mode == ACTUAL else Gtk.Align.FILL
            self.screen.set_halign(align)
            self.screen.set_valign(align)
            self.reshape()

    def end(self, message=""):
        if not self.ended:
            self.ended = True
            GLib.idle_add(self.on_end, message)

    def grab(self):
        pass

    def redraw(self):
        """Draw everything again, not only what the VM changed."""
        self.queue_draw()

    def close(self):
        self.ended = True
        if self.aim:
            self.aim.close()
            self.aim = None


SOUNDING = []                                   # the SPICE connections of this window that play something now, in the order in which they began to


def sounds(session, on):
    """One of them begins to play, or stops. volume.py finds its stream in PipeWire by this order, because there all of them have the name and the one client of this program. That works because the SPICE library
    opens a stream each time a VM begins to play, and closes it when the VM stops."""
    if session in SOUNDING:
        SOUNDING.remove(session)
    if on:
        SOUNDING.append(session)


def follow_sound(session, channel):
    """Keep SOUNDING up to date for this connection, from the moment its channel for sound is there."""
    on(channel, "playback-start", lambda *_: sounds(session, True))
    on(channel, "playback-stop", lambda *_: sounds(session, False))


class SpiceSound:
    """Only the sound and the clipboard of a SPICE session, for use beside another picture."""

    def __init__(self, get_fd):
        """The sound of a VM without its picture, for displays that carry none. It also shares the clipboard."""
        self.audio, self.get_fd, self.ended = None, get_fd, False
        s = self.session = SpiceClientGLib.Session()
        self.gtk_session = SpiceClientGtk.GtkSession.get(s)
        self.gtk_session.set_property("auto-clipboard", True)
        on(s, "channel-new", self._channel)
        on(s, "disconnected", self._gone)
        s.open_fd(get_fd())

    def _channel(self, session, ch):
        on(ch, "open-fd", lambda c, _tls: c.open_fd(self.get_fd()))
        if isinstance(ch, SpiceClientGLib.PlaybackChannel) and self.audio is None:
            self.audio = SpiceClientGLib.Audio.get(session, None)
            follow_sound(session, ch)

    def _gone(self, *_):
        self.ended = True
        sounds(self.session, False)

    def close(self):
        self.session.disconnect()


class Beside(Pane):
    """A picture that does not come over SPICE, with the VM's sound and the clipboard over SPICE next to it, if the VM has that."""
    sound = get_sound = None

    def talk(self, on):
        """SPICE serves one window at a time, so this stops while another picture of the VM shows."""
        if self.sound and (not on or self.sound.ended):
            self.sound.close()
            self.sound = None
        if on and not self.sound and self.get_sound:
            try:
                self.sound = SpiceSound(self.get_sound)
            except Exception:                   # silence is no reason to go without a picture
                log.info("No sound: SPICE is not reachable")

    @property
    def session(self):
        return self.sound and self.sound.session

    def usb_dialog(self):
        if self.session:
            usb_dialog(self, self.session)

    def close(self):
        super().close()
        self.talk(False)


def usb_dialog(widget, session):
    """The window for lending USB devices, from the SPICE library."""
    dlg = ask_card("Lend USB devices to the VM", widget)
    dlg.add_button("Close", Gtk.ResponseType.CLOSE)
    w = SpiceClientGtk.UsbDeviceWidget.new(session, None)

    dlg.get_content_area().add(w)
    dlg.show_all()
    dlg.run()
    dlg.destroy()


def ask_password(widget, title, want_user=False, known=""):
    """Ask for a login. known: the user name, as far as it is known. Returns (user, password), or None when it was cancelled."""
    dlg = ask_card(title, widget)
    dlg.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Connect", Gtk.ResponseType.OK)
    dlg.set_default_response(Gtk.ResponseType.OK)
    grid = Gtk.Grid(row_spacing=8, column_spacing=12)
    user = Gtk.Entry(activates_default=True, text=known)
    pw = Gtk.Entry(visibility=False, activates_default=True)
    if want_user:
        grid.attach(Gtk.Label(label="User name", xalign=1), 0, 0, 1, 1)
        grid.attach(user, 1, 0, 1, 1)
    grid.attach(Gtk.Label(label="Password", xalign=1), 0, 1, 1, 1)
    grid.attach(pw, 1, 1, 1, 1)
    dlg.get_content_area().add(grid)
    dlg.show_all()
    (user if want_user and not known else pw).grab_focus()
    ok = dlg.run() == Gtk.ResponseType.OK
    out = (user.get_text(), pw.get_text()) if ok else None
    dlg.destroy()
    return out


class VncPane(Beside):
    """A VM's screen through VNC. VNC has no sound, so that comes through SPICE where the VM has it."""
    def __init__(self, on_end, mode=FIT, get_fd=None, host=None, port=5900, password="", sound=None, user="", takes_text=True):
        """get_fd: opens a connection through libvirt, for VMs here. Otherwise host and port. sound: opens the connection for the sound, or None.
        takes_text: whether the server itself is to carry copied text. Not for a VM here, where the helper does it, nor for a server that can't."""
        super().__init__(on_end, mode)
        self.takes_text = takes_text
        self.password, self.user, self.get_sound = password, user, sound
        self.talk(True)
        v = self.vnc = GtkVnc.Display()
        v.set_shared_flag(True)                 # or the VNC server would send everybody else away, also a virtual-virtman on a VM's monitors
        v.set_keep_aspect_ratio(True)
        v.set_pointer_local(True)
        self.keys = HoldKeys(v)
        for name, on_now in (("vnc-pointer-grab", True), ("vnc-pointer-ungrab", False)):      # either one ends the keyboard's
            v.connect(name, lambda _v, now=on_now: (self._holds(now), GLib.idle_add(self.keys.look, True)))
        self._free_when_gone()
        v.set_pointer_grab(True)
        v.connect("vnc-auth-credential", self._credential)
        v.connect("vnc-auth-failure", lambda _w, msg: self.end(f"The VNC server refused: {msg}"))
        v.connect("vnc-auth-unsupported", lambda *_: self.end("This VNC login method is not supported."))
        v.connect("vnc-disconnected", lambda *_: self.end("The VNC session ended."))
        self.show_widget(v)
        if get_fd:
            v.open_fd(get_fd())
        else:
            v.open_host(host, str(port))

    def lock(self, on):
        """Hold the mouse in the picture, or let it go."""
        self.vnc.force_grab(on)
        self._holds(on)                         # the library says so as well, but not when the picture is just going away

    def carrier(self, take, say):
        return screen_text.Vnc(self, take, say) if self.takes_text else None

    def type(self, text):
        """Type a text on the other computer, letter by letter."""
        screen_text.type_over_vnc(self, text)

    def _credential(self, _w, creds):
        kinds = [creds.get_nth(i) for i in range(creds.n_values)]
        user, pw = self.user, self.password
        want_user = GtkVnc.DisplayCredential.USERNAME in kinds
        if GtkVnc.DisplayCredential.PASSWORD in kinds and (not pw or want_user and not user):
            got = ask_password(self, "VNC login", want_user)
            if got is None:
                self.vnc.close()
                return
            user, pw = got
        for k in kinds:
            self.vnc.set_credential(k, {GtkVnc.DisplayCredential.USERNAME: user,
                                        GtkVnc.DisplayCredential.PASSWORD: pw}.get(k, "virtmenu"))

    def set_mode(self, mode):
        """Change the scaling. A size that was asked for before must be taken back, or the display could not get smaller."""
        super().set_mode(mode)
        self.vnc.set_allow_resize(mode == GUEST)
        self.vnc.set_scaling(mode != ACTUAL)
        if mode != ACTUAL:
            self.vnc.set_size_request(-1, -1)

    def source_size(self):
        """What the VNC server says. 0 x 0 before it has said it."""
        return self.vnc.get_width(), self.vnc.get_height()

    def send(self, names):
        self.vnc.send_keys([Gdk.keyval_from_name(n) for n in names])

    def screenshot(self):
        return self.vnc.get_pixbuf()

    def grab(self):
        self.vnc.grab_focus()

    def close(self):
        super().close()
        self.vnc.close()


def from_window(widget):
    """A picture of what this part of our window shows, for a display that cannot be asked for one. None while it is not on the screen."""
    w, a = widget.get_window(), widget.get_allocation()
    if not w or not widget.get_mapped():
        return None
    # A widget without a window of its own draws into the one of its parent, and its allocation says where. One that has its own starts at 0, 0.
    x, y = (a.x, a.y) if not widget.get_has_window() else (0, 0)
    return Gdk.pixbuf_get_from_window(w, x, y, a.width, a.height)


def darkness(pix):
    """How much of a picture is black, from 0 to 1. None without a picture."""
    if pix is None:
        return None
    data, n, row = pix.get_pixels(), pix.get_n_channels(), pix.get_rowstride()
    wide, high = pix.get_width(), pix.get_height()
    spots = [y * row + x * n for y in range(high // 80, high, max(1, high // 40)) for x in range(wide // 120, wide, max(1, wide // 60))]
    return sum(max(data[i:i + 3]) < 6 for i in spots) / len(spots) if spots else None


class SpicePane(Pane):
    """A VM's screen through SPICE, with sound, clipboard and USB."""
    def __init__(self, on_end, mode=FIT, get_fd=None, host=None, port=5900, password=""):
        """get_fd: opens a connection through libvirt, for VMs here. Otherwise host and port."""
        super().__init__(on_end, mode)
        self.get_fd, self.display, self.channel, self.tries = get_fd, None, None, 0
        self._free_when_gone()
        s = self.session = SpiceClientGLib.Session()
        SpiceClientGLib.set_session_option(s)
        self.gtk_session = SpiceClientGtk.GtkSession.get(s)
        self.gtk_session.set_property("auto-clipboard", True)
        on(s, "channel-new", self._channel)
        on(s, "disconnected", lambda *_: self.end("The SPICE session ended."))
        if password:
            s.set_property("password", password)
        self.audio = None
        if get_fd:
            s.open_fd(get_fd())
        else:
            s.set_property("host", host)
            s.set_property("port", str(port))
            s.connect()

    def _channel(self, session, ch):
        """SPICE has a channel for each purpose and announces them one by one. The first one for the picture is shown."""
        if self.get_fd:
            on(ch, "open-fd", lambda c, _tls: c.open_fd(self.get_fd()))
        if isinstance(ch, SpiceClientGLib.MainChannel):
            on(ch, "channel-event", self._event)
        elif isinstance(ch, SpiceClientGLib.DisplayChannel) and self.display is None:
            self.display, self.channel = SpiceClientGtk.Display.new(session, ch.get_property("channel-id")), ch
            on(self.display, "mouse-grab", lambda _d, now: self._holds(bool(now)))
            self.show_widget(self.display)
        elif isinstance(ch, SpiceClientGLib.PlaybackChannel) and self.audio is None:
            try:
                self.audio = SpiceClientGLib.Audio.get(session, None)
                follow_sound(session, ch)
            except Exception:                   # sound is optional
                pass

    def _event(self, ch, event):
        """Something happened to the connection. A refused password is asked for again up to three times."""
        e = SpiceClientGLib.ChannelEvent
        if event == e.ERROR_AUTH and self.tries < 3:
            self.tries += 1
            got = ask_password(self, "SPICE login")
            if got:
                self.session.set_property("password", got[1])
                self.session.connect()
                return
            self.end("The SPICE login was cancelled.")
        elif event in (e.ERROR_CONNECT, e.ERROR_TLS, e.ERROR_LINK, e.ERROR_IO, e.ERROR_AUTH):
            err = ch.get_error()
            self.end(f"The SPICE connection failed: {err.message if err else event.value_nick}")

    def set_mode(self, mode):
        super().set_mode(mode)
        if self.display:
            self.display.set_property("scaling", mode != ACTUAL)
            self.display.set_property("resize-guest", mode == GUEST)

    def send(self, names):
        self.display.send_keys([Gdk.keyval_from_name(n) for n in names],
                               SpiceClientGtk.DisplayKeyEvent.CLICK)

    def screenshot(self):
        return self.display.get_pixbuf() if self.display else None

    def source_size(self):
        """From the channel that carries the picture. A copy of the picture would tell it as well, but takes far too long several times a second."""
        return (self.channel.get_property("width"), self.channel.get_property("height")) if self.channel else None

    def on_glass(self):
        """What the window really shows, which can differ from what SPICE sent."""
        w = self.display and self.display.get_window()
        return Gdk.pixbuf_get_from_window(w, 0, 0, w.get_width(), w.get_height()) if w else None

    def grab(self):
        if self.display:
            self.display.grab_focus()

    def lock(self, on):
        """Let the mouse go. SPICE takes it by itself with a click, when the VM only hears how far it was moved, and has no way to be told to."""
        if not on and self.display:
            self.display.mouse_ungrab()
            self._holds(False)

    def usb_dialog(self):
        usb_dialog(self, self.session)

    def close(self):
        super().close()
        sounds(self.session, False)
        self.gtk_session = self.audio = self.channel = None    # both belong to the session and must not outlive it
        self.session.disconnect()


class EmbedPane(Pane):
    """Another program drawing into our own window. X11 only, which XWayland provides."""
    can_send_keys = False
    missing = ""                                # what to say when the program is not installed

    def __init__(self, on_end, mode=FIT):
        """A display that another program draws, inside a window of ours."""
        super().__init__(on_end, mode if mode in self.modes else FIT)
        self.proc, self.child, self.output, self.timer, self.x = None, None, "", 0, None
        self.asked = False                      # whether somebody wanted the keyboard to go here. The program's window can come much later than that
        self.area = Gtk.DrawingArea(can_focus=True, hexpand=True, vexpand=True)
        self.area.add_events(Gdk.EventMask.STRUCTURE_MASK)
        self.area.connect("size-allocate", lambda *_: self._later())
        self.area.connect("draw", self._blank)
        self.pack_start(self.area, True, True, 0)
        self.area.connect("map", lambda *_: GLib.idle_add(self._start))
        self.shelf, self.held = None, False     # where the program's window waits while ours goes to another place, see _hold()
        self.area.connect("unrealize", self._hold)

    def _hold(self, _w):
        """Our window goes away, because the display moves into another window of the program, such as one on another monitor. The X server would close the program's window along with it, and
        the connection would be lost. So that one waits in a window that nobody sees, until _start() finds the new place."""
        if self.ended or not self.proc or self.apart:
            return
        if not self.child:                      # it is only starting, and would look for a window that is gone
            old, self.proc = self.proc, None
            old.terminate()
            return
        try:
            from Xlib import X
            self.shelf = self.shelf or self.x.screen().root.create_window(-10, -10, 1, 1, 0, X.CopyFromParent, override_redirect=1)
            self.child.reparent(self.shelf, 0, 0)
            self.x.sync()
            self.held = True
        except Exception:                       # the session is just closing
            pass

    def _take_in(self):
        """The program's window comes into our new one."""
        win = self.area.get_window()
        if self.ended or not win or not self.child:
            return
        win.ensure_native()
        self.area.get_display().sync()          # the X server has to know our window before the other connection names it
        try:
            self.child.reparent(self.x.create_resource_object("window", win.get_xid()), 0, 0)
            self.child.map()
            self.x.sync()
            self.held = False
        except Exception:
            log.exception("The window of the embedded program")
        self._resize()

    apart = ()                                  # see RdpPane

    def program(self):
        """Full path of the program, or None."""

    def launch(self, exe, xid, width, height):
        """Start the program so that it draws into window xid. Returns the process."""
        raise NotImplementedError

    def reason(self, code):
        """Why the session ended, in words."""
        raise NotImplementedError

    def _blank(self, w, cr):
        """Until the other program draws, the area has the window's colour. Without this it would show what was there before."""
        wide, high = w.get_allocated_width(), w.get_allocated_height()
        Gtk.render_background(w.get_toplevel().get_style_context(), cr, 0, 0, wide, high)
        if self.waiting and not self.child:
            text = w.create_pango_layout(self.waiting)
            text.set_width(max(wide - 40, 100) * Pango.SCALE)
            text.set_alignment(Pango.Alignment.CENTER)
            Gtk.render_layout(w.get_style_context(), cr, 20, max(high - text.get_pixel_size()[1], 0) // 2, text)

    waiting = ""                                # what stands there meanwhile, when that can take long

    def _start(self):
        """Start that program, once our window exists on the screen and has a number to give to it."""
        if self.held:
            self._take_in()
        if self.proc or self.ended:
            return
        exe, win = self.program(), self.area.get_window()
        if not exe:
            self.end(self.missing)
            return
        if not hasattr(win, "get_xid"):
            self.end("This screen needs XWayland, which is not running in this session.")
            return
        from Xlib import display
        self.x = self.x or display.Display()
        self.hide_note()
        win.ensure_native()
        a, f = self.area.get_allocation(), self.area.get_scale_factor()
        try:
            self.proc = self.launch(exe, win.get_xid(), max(a.width * f, 200), max(a.height * f, 200))
        except (OSError, ValueError) as e:
            self.end(str(e))
            return
        os.set_blocking(self.proc.stdout.fileno(), False)
        GLib.io_add_watch(self.proc.stdout, GLib.PRIORITY_DEFAULT,
                          GLib.IOCondition.IN | GLib.IOCondition.HUP, self._read, self.proc)
        GLib.timeout_add(300, self._find_child)

    def _read(self, src, cond, proc):
        """Collect what the program prints, for the reason when it ends. One that was replaced by ourselves is not reported."""
        data = src.read() or b""
        if proc is self.proc:
            self.output = (self.output + data.decode(errors="replace"))[-4000:]
        if data or not cond & GLib.IOCondition.HUP:
            return True
        code = proc.wait()
        if proc is self.proc:                   # not one we replaced ourselves
            self.end(self.reason(code))
        return False

    def _find_child(self):
        """Look for the program's window inside ours, until it is there."""
        win = self.area.get_window()
        if self.ended or win is None:
            return False
        found = self._look_for_child(win)
        if not found:
            return True
        self.child = found
        self._resize()
        if self.asked:                          # not while the person walks through the list of VMs: then the keyboard stays there, see App.give_keys()
            self.grab()
        return False

    def _look_for_child(self, win):
        """The program's window, or None while it is not there. win: ours, in which it draws."""
        return next(iter(self.x.create_resource_object("window", win.get_xid()).query_tree().children), None)

    def _later(self):
        if self.timer:
            GLib.source_remove(self.timer)
        self.timer = GLib.timeout_add(60, self._resize)

    own_size = None                             # (width, height) of the picture, when the other side decides that and not our window

    def _place(self):
        """(left, top, width, height) of its window in ours, in pixels: all of the room, or the largest part with the picture's proportions."""
        a, f = self.area.get_allocation(), self.area.get_scale_factor()
        wide, high = max(a.width * f, 1), max(a.height * f, 1)
        if not self.own_size:
            return 0, 0, wide, high
        k = min(wide / self.own_size[0], high / self.own_size[1])
        w, h = max(round(self.own_size[0] * k), 1), max(round(self.own_size[1] * k), 1)
        return (wide - w) // 2, (high - h) // 2, w, h

    def _resize(self):
        """Fit its window into ours."""
        self.timer = 0
        if self.child and not self.ended:
            x, y, w, h = self._place()
            try:
                self.child.configure(x=x, y=y, width=w, height=h)
                self.x.sync()
                self.placed = w, h
            except Exception:                   # the session is just closing
                pass
        return False

    def key_down(self, name):
        from Xlib import XK
        code = self.x.keysym_to_keycode(XK.string_to_keysym(name))
        return bool(self.x.query_keymap()[code // 8] >> code % 8 & 1)

    def has_keyboard(self):
        """Does the embedded program have it?"""
        focus = self.x.get_input_focus().focus
        return bool(self.child) and getattr(focus, "id", 0) == self.child.id

    def restart(self):
        old, self.proc, self.child = self.proc, None, None
        if old:
            old.terminate()
            GLib.idle_add(self._start)

    def screenshot(self):
        w = self.area.get_window()
        return Gdk.pixbuf_get_from_window(w, 0, 0, w.get_width(), w.get_height())

    def grab(self):
        """Give the keyboard to the embedded program, once its window is on screen."""
        self.asked = True
        tries = iter(range(15))

        def attempt():
            top = self.get_toplevel()
            if self.ended or next(tries, None) is None:
                return False
            if not (self.child and self.area.get_mapped() and isinstance(top, Gtk.Window) and top.is_active()):
                return True
            from Xlib import X
            try:
                if self.child.get_attributes().map_state != X.IsViewable:
                    return True
                self.child.set_input_focus(X.RevertToParent, X.CurrentTime)
                self.x.sync()
            except Exception:                   # the session is just closing
                pass
            return False
        GLib.timeout_add(150, attempt)

    def close(self):
        super().close()
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()


class FreeRdp(EmbedPane):
    """FreeRDP in our window. RdpPane and RealRdpPane below say what it connects to."""
    modes = (FIT, GUEST)
    missing = "RDP needs FreeRDP. Run: " + distro.how_to_install("freerdp3-x11")

    def __init__(self, on_end, mode=FIT, host=None, port=3389, user="", password="", domain="",
                 trust=False, screen=None):
        """screen: (width, height) of the VM's main screen, if it is known. The VM is asked for that size, so that it looks the same as in the other displays
        and its windows stay where they are. Without it, Windows gets the size that our window has now."""
        super().__init__(on_end, mode)
        self.wanted = tuple(screen) if screen else None     # not self.screen: that is the widget with the picture, see Pane
        self.own_size = self.wanted if self.mode == FIT else None
        self.placed = None                      # the size that we gave FreeRDP's window last
        from .flip import RdpWatch              # here, because flip.py needs parts that are loaded after this file
        self.watch = RdpWatch(self)
        GLib.timeout_add(300, self._follow)
        self.args = dict(host=host, port=port, user=user, password=password, domain=domain, trust=trust)

    # On several monitors, see spread.py. FreeRDP tells the VM about several screens only when it has a window of its own across those monitors, and not one
    # inside ours. So it connects anew for that, and again when full screen is over. The programs in the VM go on running meanwhile.

    apart = ()                                  # [(x, y, width, height)] of this computer's monitors that FreeRDP fills with its own window
    wished = ()                                 # the same as it was asked for. FreeRDP can be too old for it, and must not be asked again and again

    def put_aside(self, away):
        """Take FreeRDP's own window out of the way while something else shows, or bring it back."""
        if self.apart and self.child:
            from Xlib import X
            if away:
                self._ask_desktop("WM_CHANGE_STATE", 3)         # 3: iconic
            else:
                self._ask_desktop("_NET_ACTIVE_WINDOW", 2, X.CurrentTime)       # 2: as a taskbar does it, which the desktop always follows

    def _ask_desktop(self, what, *data):
        """Ask the desktop to do something with FreeRDP's own window."""
        from Xlib import X
        from Xlib.protocol import event
        e = event.ClientMessage(window=self.child, client_type=self.x.intern_atom(what), data=(32, [*data, 0, 0, 0, 0, 0][:5]))
        try:
            self.x.screen().root.send_event(e, event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask)
            self.x.sync()
        except Exception:                       # the session is just closing
            pass

    def _look_for_child(self, win):
        """FreeRDP's own window is one among all windows of the desktop. It is the one that says it belongs to the process that was started here."""
        if not self.apart:
            return super()._look_for_child(win)
        from Xlib import X
        root = self.x.screen().root
        there = root.get_full_property(self.x.intern_atom("_NET_CLIENT_LIST"), X.AnyPropertyType)
        for xid in there.value if there else ():
            w = self.x.create_resource_object("window", xid)
            try:
                pid = w.get_full_property(self.x.intern_atom("_NET_WM_PID"), X.AnyPropertyType)
            except Exception:                   # this window has just closed
                continue
            if pid and self.proc and pid.value[0] == self.proc.pid:
                return w
        return None

    def _resize(self):
        """In its own window, FreeRDP has the size of the monitors already."""
        if self.apart:
            self.timer = 0
            return False
        return super()._resize()

    def grab(self):
        """The keyboard goes to FreeRDP. Its own window gets it from the desktop, like the window of any program."""
        if not self.apart:
            super().grab()
            return
        self.asked = True                       # when the window is only coming, _find_child() does this again
        self.put_aside(False)

    def screenshot(self):
        """What the VM shows, from whichever window has it."""
        if not self.apart or not self.child:
            return super().screenshot()
        gi.require_version("GdkX11", "3.0")
        from gi.repository import GdkX11
        w = GdkX11.X11Window.foreign_new_for_display(self.get_display(), self.child.id)
        return w and Gdk.pixbuf_get_from_window(w, 0, 0, w.get_width(), w.get_height())

    def _follow(self):
        """Ubuntu shares its main screen in the size that this has, whatever size was asked for. FreeRDP then makes its window as large as that,
        and a part of the VM's screen lay outside ours. So when the window has another size than the one we gave it, that is the size of the
        VM's screen, and the window is fitted in again. FreeRDP scales the picture to its window. This also covers another resolution or
        another main screen later on."""
        if self.ended:
            return False
        if self.child and self.placed and self.mode == FIT and not self.apart:
            try:
                g = self.child.get_geometry()
            except Exception:                   # the session is just closing
                return True
            if (g.width, g.height) != self.placed and min(g.width, g.height) > 1:
                self.own_size = g.width, g.height
                self._resize()
        return True

    def source_size(self):
        """The size of the VM's screen where the VM decides it. Windows takes the size that we ask for, so there the picture fills all of its room."""
        return self.own_size

    def restart(self):
        """Connect again, with nothing known about the size."""
        self.own_size = self.wanted if self.mode == FIT else None
        self.placed = None
        super().restart()

    def program(self):
        return shutil.which("xfreerdp3") or shutil.which("xfreerdp")

    def launch(self, exe, xid, width, height):
        """Start FreeRDP inside our window. The login goes through its input, where other users cannot see it."""
        k = self.args
        if self.wanted and self.mode == FIT:
            width, height = self.wanted
        numbers = rdp_monitors(exe, self.apart) if self.apart else []
        if self.apart and not numbers:          # an older FreeRDP, or the monitors have just changed
            log.warning("RDP: FreeRDP doesn't name the monitors, so it uses one window")
            self.apart = ()
        where = ([f"/monitors:{','.join(map(str, numbers))}", "/multimon:force", "/f", "-toggle-fullscreen"] if self.apart else
                 [f"/parent-window:{xid}", f"/size:{width}x{height}", "/dynamic-resolution" if self.mode == GUEST else "/smart-sizing"])
        lines = [f"/v:{k['host']}:{k['port']}", *where, "/clipboard", "/sound",
                 "/cert:ignore" if k["trust"] else "/cert:tofu", "/log-level:ERROR"]
        lines += [f"/u:{k['user']}"] if k["user"] else []
        lines += [f"/d:{k['domain']}"] if k["domain"] else []
        lines += [f"/p:{k['password']}"]
        if any("\n" in s for s in lines):
            raise ValueError("The login details contain a line break.")
        # Arguments go through stdin so the password never shows in the process list.
        proc = subprocess.Popen([exe, "/args-from:stdin"], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        proc.stdin.write(("\n".join(lines) + "\n").encode())
        proc.stdin.close()
        return proc

    def reason(self, code):
        return rdp_reason(code, self.output)

    def set_mode(self, mode):
        """FreeRDP picks its sizing at start, so a change reconnects."""
        if mode != self.mode and mode in self.modes:
            self.mode = mode
            self.restart()


class RdpPane(FreeRdp):
    """RDP to a VM or a server that makes as many screens as the viewer wants. That is what tells it apart for spread.py."""
    copies_itself = True                        # FreeRDP brings copied text over in both directions

    def spread_over(self, areas):
        """Fill these monitors of this computer, one screen of the VM on each. Nothing: back into our window."""
        areas = tuple(areas) if len(areas) > 1 else ()
        if areas != self.wished and not self.ended:
            self.wished = areas
            log.info("RDP: %s", f"connecting anew for {len(areas)} monitors" if areas else "connecting anew for one window")
            self.apart = areas
            self.restart()


class RealRdpPane(FreeRdp):
    """A real computer's own screen over RDP, see rdp_there.py. It has the size that its monitor has, and one picture, so it can't be spread over several monitors. No sound and
    no copy and paste, because it stands between RDP and VNC, and VNC brings neither."""
    modes = (FIT,)
    waiting = "Connecting…\n\nThe first time, virtual-virtman sends a program of 3 MB to that computer. Over a slow line this can take a minute."

    def __init__(self, on_end, mode=FIT, door=None):
        """door: opens a connection and returns its number, see own_screens.Door.take(). It is called for each start of FreeRDP."""
        super().__init__(on_end, FIT)
        self.door = door

    def launch(self, exe, xid, width, height):
        """FreeRDP gets the connection as an open file, so no port is needed, on which another account of this computer could come first."""
        fd = self.door()
        # FreeRDP would send even an open connection through the web proxy that these name, and that one can't know what "|" is. RDP would then end at once
        env = {k: v for k, v in os.environ.items() if k.lower() not in ("http_proxy", "https_proxy", "all_proxy")}
        try:                                    # "|" with a number is FreeRDP's way to say that. The name is not used for anything, but without one it would ask
            return subprocess.Popen([exe, f"/v:|:{fd}", f"/parent-window:{xid}", f"/size:{width}x{height}", "/smart-sizing", "/u:virtmenu", "/p:", "/sec:tls",
                                     # The certificate is made anew each time. SSH has made sure already which computer this is, and it encrypts everything
                                     "/cert:ignore", "/network:auto", "/log-level:ERROR"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, pass_fds=[fd], env=env)
        finally:
            os.close(fd)


def rdp_monitors(exe, areas):
    """FreeRDP's own numbers of these monitors, given as (x, y, width, height). Empty when it does not know every one of them."""
    try:
        said = subprocess.run([exe, "/list:monitor"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    return monitor_numbers(said, areas)


def monitor_numbers(said, areas):
    """The same from what FreeRDP printed. A line of it is "  * [0] 1920x1080  +0+0", with a star for the main monitor."""
    known = {tuple(int(n) for n in (x, y, w, h)): int(i) for i, w, h, x, y in re.findall(r"\[(\d+)\]\s+(\d+)x(\d+)\s+\+(-?\d+)\+(-?\d+)", said)}
    return [known[a] for a in areas] if all(a in known for a in areas) else []


def rdp_reason(code, output):
    """Why a remote desktop ended, in plain words. code: how FreeRDP ended. output: what it printed."""
    for pat, text in (
            ("LOGON_FAILURE|WRONG_PASSWORD|AUTHENTICATION_FAILED", "The user name or password was not accepted."),
            ("ACCOUNT_LOCKED", "This account is locked."),
            ("CONNECT_FAILED|TRANSPORT_FAILED|refused|unreachable", "Nothing answered. Check the address, and that "
             "Remote Desktop is turned on in the VM."),
            ("DNS_", "That computer name was not found."),
            ("(?i)certificate.*(changed|mismatch|verif)", "The computer's security certificate is not the one seen "
             "before. If you reinstalled it, tick “Accept any certificate” and connect again.")):
        if re.search(pat, output):
            return text
    return "The RDP session ended." if code in (0, 1, 2, 11, 12, 13, 143, -15) else \
        "The RDP session ended.\n" + "\n".join(output.strip().splitlines()[-3:])


def terminal_keys(term):
    """Copy and paste like in any terminal: Ctrl+Shift+C and V, and the right mouse button."""
    def copy():
        term.copy_clipboard_format(Vte.Format.TEXT)

    def key(_t, e):
        if e.state & Gdk.ModifierType.CONTROL_MASK and e.state & Gdk.ModifierType.SHIFT_MASK and Gdk.keyval_to_upper(e.keyval) in (Gdk.KEY_C, Gdk.KEY_V):
            copy() if Gdk.keyval_to_upper(e.keyval) == Gdk.KEY_C else term.paste_clipboard()
            return True
        return False

    def click(_t, e):
        if e.button != 3 or e.type != Gdk.EventType.BUTTON_PRESS:
            return False
        open_menu(make_menu([("Copy", copy, term.get_has_selection()), ("Paste", term.paste_clipboard), ("Select all", term.select_all)], term), e)
        return True
    term.connect("key-press-event", key)
    term.connect("button-press-event", click)


class SerialPane(Pane):
    """The VM's text console, in a terminal."""
    command = None                              # another program than virsh console
    can_send_keys = can_screenshot = False
    modes = (FIT,)

    def __init__(self, on_end, uri, uuid):
        """uri, uuid: whose console. A subclass can run another program in the terminal."""
        super().__init__(on_end)
        t = self.term = Vte.Terminal(hexpand=True, vexpand=True)
        t.set_scrollback_lines(10000)
        self.hide_note()
        self.pack_start(t, True, True, 0)
        terminal_keys(t)
        t.connect("child-exited", lambda *_: self.end("The text console closed."))
        t.spawn_async(Vte.PtyFlags.DEFAULT, None,
                      self.command or ["/usr/bin/virsh", "--connect", uri, "console", uuid, "--force"], None,
                      GLib.SpawnFlags.DEFAULT, None, None, -1, None, None)

    def grab(self):
        self.term.grab_focus()

    def close(self):
        super().close()
        self.term.feed_child(b"\x1d")            # Ctrl+] leaves virsh console


class Tunnel:
    """An SSH port forward for consoles on another computer."""

    def __init__(self, uri, host, port):
        """Reach a VM's screen on another computer through SSH. The system names a free port here. Never asks for a password, because there is no
        terminal to answer in."""
        u = urllib.parse.urlparse(uri)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        cmd = ["ssh", "-N", "-o", "ExitOnForwardFailure=yes", "-o", "BatchMode=yes",
               "-L", f"127.0.0.1:{self.port}:{host}:{port}"]
        cmd += ["-p", str(u.port)] if u.port else []
        self.proc = subprocess.Popen([*cmd, "--", f"{urllib.parse.unquote(u.username) + '@' if u.username else ''}{u.hostname}"],
                                     stdin=subprocess.DEVNULL)

    def ready(self):
        """True once open, False while waiting; raises when SSH gives up."""
        if self.proc.poll() is not None:
            raise ConnectionError("The SSH connection for the display failed.")
        with socket.socket() as s:
            s.settimeout(0.2)
            return s.connect_ex(("127.0.0.1", self.port)) == 0

    def close(self):
        self.proc.terminate()
