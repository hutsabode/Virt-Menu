"""One key and one click that go to the next running VM's screen, in the window and in full screen: the Pause key, and a click with the wheel.

Why these two: the Pause key is on nearly every keyboard, and hardly any program uses it. The wheel is under the finger already. Turning it
stays what it was. The click is taken from the VMs, where it opens links in new tabs and pastes in Linux, so a tick box gives it back to them.
The Pause key works either way. Ctrl+F11 is fixed and stays, as a way that no setting can take away.

FreeRDP is a program of its own that draws into our window and gets its events straight from the X server, so GTK never hears of them. RdpWatch
asks the X server instead."""
import time

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from . import displays, share_options  # noqa: E402
from .debug import log  # noqa: E402
from .share_options_pages import GTK_MODIFIERS, KeyField, note  # noqa: E402
from .ui import Form, Page, button, row  # noqa: E402

PAUSE = {"code": 119, "mods": 0, "what": 0, "name": "Pause"}     # code: the kernel's number of the key, the same with every keyboard layout
X_KEYCODES = 8                                  # what X adds to that number
WHEEL = 2                                       # the number of the button under the wheel, in GTK and in X
FIXED = "Ctrl+F11"
F11 = 87                                        # the kernel's number of that key
GENERIC = 35                                    # the type of all events of X's newer extensions, which say in evtype what they are
HELD = .8                                       # seconds. A key that stays down repeats itself faster than this


def key_of(cfg):
    """The chosen key, in the way of share_options.checked_keys(). A setting that cannot be read counts as the usual key."""
    return share_options.checked_keys(cfg.get("next_key")) or PAUSE


def ways(cfg):
    """The shortest way to say how to get to the next VM, for the bar and the labels of full screen."""
    return share_options.shown(key_of(cfg))


def is_key(cfg, code, mods):
    """Whether this is the chosen key. code: the X server's number of the key. mods: the modifiers that are down, as X and GTK count them. They
    have to be exactly the chosen ones, so that the VM still gets, for example, the Windows key with Pause."""
    key = key_of(cfg)
    want = {role for role, bit, _c, _w in share_options.MODIFIERS if key["mods"] & bit}
    return code == key["code"] + X_KEYCODES and {role for role, bit in GTK_MODIFIERS.items() if mods & bit} == want


def is_code(cfg, code, held):
    """The same for a key at a monitor of a VM's card. code: the kernel's number of the key. held: the numbers of all keys that are down there."""
    key, sides = key_of(cfg), {"ctrl": {29, 97}, "alt": {56, 100}, "shift": {42, 54}, "super": {125, 126}}
    return code == key["code"] and all(bool(sides[role] & held) == bool(key["mods"] & bit) for role, bit, _c, _w in share_options.MODIFIERS)


class Flip:
    """The part of the main window that notices the key and the click. What then happens is next_vm() in screens.py."""
    next_seen = -10.0                           # when the key last came, also as a repeated one

    def watch_wheel(self):
        """Look at each press of the wheel before the VM's screen gets it.

        A gesture on the window in the capture phase is asked first, whatever kind of display lies below, so Direct Access, VNC and SPICE need
        nothing of their own. Once it claims the press, neither the press nor the release reaches the VM, and no button can stay held there."""
        g = self.wheel = Gtk.GestureMultiPress(widget=self, button=WHEEL)
        g.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        g.connect("begin", self._wheel_down)
        g.connect("end", self._wheel_up)

    wheel_ours = False                          # whether the press that is going on belongs to us

    def _wheel_down(self, g, seq):
        """Take the press, or leave it alone where it means something else."""
        there, x, y = g.get_point(seq)
        self.wheel_ours = there and self.wheel_counts(x, y)
        if self.wheel_ours:
            g.set_state(Gtk.EventSequenceState.CLAIMED)

    def wheel_counts(self, x, y):
        """Whether a click at this place of the window goes to the next VM. Only on a VM's screen: on the pages it pastes into fields, and in a text console, too. A game
        that has locked the mouse to itself uses every button, so there it stays the game's.

        The place decides and not the widget that GTK names: a part without an X window of its own, such as the dark screen while a display
        connects, is reported as whatever lies around it."""
        if not self.cfg["next_wheel"] or not self.showing_screen():
            return False
        view = self.visible_view()
        if isinstance(view.pane, displays.SerialPane) or getattr(view.pane, "locked", False) and not getattr(view.pane, "beyond", False):
            return False
        at, a = self.translate_coordinates(view, round(x), round(y)), view.get_allocation()
        return bool(at) and 0 <= at[0] < a.width and 0 <= at[1] < a.height

    def _wheel_up(self, _g, _seq):
        """Go when the button comes up again. The whole click is over then, and nothing of it is left for the next VM."""
        ours, self.wheel_ours = self.wheel_ours, False
        if ours:
            GLib.idle_add(lambda: self.next_vm("the wheel") and False)     # after GTK is done with the event, whose widget may go away now

    def next_key(self, ev, monitor=None):
        """A key went down: whether it was ours. One that stays down counts once, or the VMs would race past. monitor: the one with the window that got it, when that isn't the main window."""
        if not is_key(self.cfg, ev.hardware_keycode, ev.state):
            if ev.hardware_keycode == key_of(self.cfg)["code"] + X_KEYCODES or ev.keyval in (Gdk.KEY_Pause, Gdk.KEY_Break):
                # Keyboards differ in what they send for Pause. Without this line, nobody could tell a key that never came from one that came differently.
                log.info("Not taken as the key for the next VM: %s, key %d, modifiers %#x", Gdk.keyval_name(ev.keyval), ev.hardware_keycode - X_KEYCODES, ev.state)
            return False
        w = self.get_focus() if monitor is None else None
        if w is not None and not self.typing_in_vm() and (isinstance(w, (Gtk.Editable, Gtk.TextView)) or w.get_ancestor(KeyField)):
            return False                        # the person types, or is choosing this very key
        now, before = time.monotonic(), self.next_seen
        self.next_seen = now
        if now - before > HELD:
            self.next_vm("the key", None, monitor)
        return True

    def next_fixed(self, monitor=None):
        """Ctrl+F11 went down, with or without the Windows key. As with F11 alone, a key that stays down counts once."""
        now, before = time.monotonic(), self.f11_at
        self.f11_at = now
        if now - before > HELD:
            self.next_vm(FIXED, None, monitor)

    def next_key_up(self, ev):
        """It was let go, so the next press is a new one. The VM never saw it go down, and need not see it come up."""
        if ev.hardware_keycode != key_of(self.cfg)["code"] + X_KEYCODES or self.next_seen < 0:
            return False
        self.next_seen = -10.0
        return True

    def page_next(self):
        """The settings for all this."""
        from . import here                      # here.py needs this file first
        p = Page("Next VM", "One key or one click goes to the screen of the next running VM, in the window and in full screen, and from the last one to the first "
                 f"again. {FIXED} always does that, too. While VMs fill monitors, it leaves out those that have a monitor of their own under Arrange. Under MeshCentral it goes round "
                 "among the computers of the group that you are looking at, and never to a VM.")
        f, c = p.add_row(Form()), self.cfg
        field = KeyField(key_of(c))
        f.fields["next_key"] = lambda: field.get() or PAUSE
        f._add("next_key", "Key", field, "The VMs don't get this key any more. Only over Remote Desktop they still see it.")
        f.check("next_wheel", "Clicking the wheel goes to the next VM", c["next_wheel"], "Turning the wheel scrolls as always. The key works with and without this.")
        note(f, "next_wheel", "The VMs then don't get this click. There it opens links in a new tab, closes tabs and pastes in Linux. In a game that has locked the "
             "mouse it stays the game's.")
        f.check("next_here", f"This computer ({here.computer()}) is one of the stops", c["next_here"], "It comes after the last VM. Its screen shows in virtual-virtman's window, and the desktop asks once whether it may. In full screen the monitor's own desktop comes back in its place.")
        note(f, "next_here", self.way_back_words())
        f.check("next_wheel_here", "The wheel's click works on this desktop, too", c["next_wheel_here"], "The way on from this computer to the first VM, without the keyboard.")
        note(f, "next_wheel_here", "While virtual-virtman runs but isn't in front, no other program on this computer gets this click: no links in new tabs, no closing of tabs, no "
             "pasting. Moving, scrolling and the other buttons stay as they are. When virtual-virtman closes, the click is back. This computer has to be one of the stops. A small "
             "service does this, so the first time asks for your password.")

        def save():
            answers = f.answers()
            here_too = answers.pop("next_wheel_here")
            c.update(answers)
            c["next_wheel_here"] = here_too and self.wheel_here.ready()
            self.save()

            def said(_out=None):
                c["next_wheel_here"] = here_too
                self.save()
                self.say(f"Saved. {ways(c)} goes to the next VM" + (", and so does a click with the wheel" if c["next_wheel"] else ""))
            if here_too and not c["next_wheel_here"]:       # the service is missing. Without the password the box stays off, and the rest is saved
                self.root_steps("Taking the wheel's click from the desktop", [(["wheel", "on"], None)], said)
            else:
                said()

        def usual():
            c.update(next_key=dict(PAUSE), next_wheel=True, next_here=True, next_wheel_here=False)
            self.save()
            self.go("next")
        p.add_row(row(button("Save", save, "suggested-action"), button("Pause and the wheel, as at first", usual)))
        return p

    def way_back_words(self):
        """What to know about this computer as a stop: how to get back from it, on this desktop."""
        if not self.shortcuts.media:
            return "This desktop doesn't let virtual-virtman listen for the key there. To come back, click virtual-virtman in the dock or the taskbar."
        taken = [f"{Gtk.accelerator_get_label(*Gtk.accelerator_parse(k))} already does something else on this desktop ({other}), so it stays with that."
                 for k, other in self.wanted_shortcuts() if other]
        return " ".join([f"While virtual-virtman runs but isn't in front, the key and {FIXED} work on the whole desktop, so other programs don't get them then.", *taken])


class RdpWatch:
    """The same key and click while FreeRDP shows a VM.

    The click: we ask the X server to give every press of the wheel in our area to us. Such a request from an outer window goes before the windows
    inside it, so FreeRDP never sees it, see take(). The key: FreeRDP takes the whole keyboard for itself, so all we can do is ask which keys are down. The VM gets
    this key as well."""

    def __init__(self, pane):
        """pane: the display, whose connection to the X server is there already."""
        self.pane, self.taken, self.pressed, self.down, self.failed = pane, (0, False), True, False, False
        self.fixed = True                       # like pressed: the key may still be down from coming here
        GLib.timeout_add(40, self.again)

    def again(self):
        """One look, and the next one as long as the display is there."""
        if self.pane.ended:
            return False
        try:
            self.look()
        except Exception:                       # the X server takes nothing while windows come and go. The next look can work
            if not self.failed:
                log.exception("The next VM with Remote Desktop")
            self.failed = True
        return True

    def look(self):
        """Whether the key or the click came since the last look."""
        pane, top = self.pane, self.pane.get_toplevel()
        monitor = getattr(top, "monitor", None)         # the display fills a monitor in a window of its own, see WallWindow
        app = top.app if monitor else top
        win = pane.area.get_window()
        if not pane.x or not win or not pane.area.get_mapped() or not isinstance(app, Flip):
            self.pressed = self.fixed = True
            self.down = False
            return
        # On several monitors, FreeRDP has a window of its own, and the click has to be caught there.
        self.take(pane.child.id if pane.apart and pane.child else win.get_xid(), app.cfg["next_wheel"])
        from Xlib import X
        went = False
        while pane.x.pending_events():
            e = pane.x.next_event()
            what, button_ = (e.evtype, e.data.detail) if e.type == GENERIC and e.evtype in (X.ButtonPress, X.ButtonRelease) else (e.type, getattr(e, "detail", 0))
            if what in (X.ButtonPress, X.ButtonRelease) and button_ == WHEEL:       # both kinds of event use the same two numbers
                went = went or self.down and what == X.ButtonRelease
                self.down = what == X.ButtonPress
        code, before = key_of(app.cfg)["code"] + X_KEYCODES, self.pressed
        self.pressed = bool(pane.x.query_keymap()[code // 8] >> code % 8 & 1)
        # FreeRDP can take the keyboard while the X server still says that it belongs to our own window. GTK then hears nothing of the key. So this
        # looks whenever virtual-virtman is in front. When GTK did see the same press, next_vm() counts it only once.
        front = top.is_active() or pane.has_keyboard()
        new = self.pressed and not before and front and is_key(app.cfg, code, pane.x.screen().root.query_pointer().mask)
        # In full screen, the bar at the top looks for Ctrl+F11 itself, because it has to tell it from F11 alone, see FullScreenTab.check().
        was, self.fixed = self.fixed, pane.key_down("F11") and (pane.key_down("Control_L") or pane.key_down("Control_R"))
        fixed = self.fixed and not was and (monitor or not app.full) and front
        if went or new or fixed:
            app.next_vm("the wheel" if went else "the key" if new else FIXED, None, monitor)

    def take(self, xid, on):
        """Ask for the wheel in this window, or give it back, when the setting or the window changed.

        X has two layers here: the one pointer on the screen, and the mice that move it. FreeRDP listens to the mice themselves, so asking for the
        pointer's button alone would not keep the click from it. So this asks each mouse, and the pointer as well for an older FreeRDP."""
        if (xid, on) == self.taken:
            return
        self.taken = xid, on                         # before the rest: should that fail, the key still has to work
        from Xlib import X
        from Xlib.ext import xinput
        d = self.pane.x
        ours = d.create_resource_object("window", xid)
        if on:
            ours.grab_button(WHEEL, X.AnyModifier, False, X.ButtonPressMask | X.ButtonReleaseMask, X.GrabModeAsync, X.GrabModeAsync, X.NONE, X.NONE)
        else:
            ours.ungrab_button(WHEEL, X.AnyModifier)
        if d.has_extension("XInputExtension"):
            d.xinput_query_version()            # the X server wants to hear first which version we speak
            for mouse in d.xinput_query_device(xinput.AllDevices).devices:
                if mouse.use != xinput.SlavePointer:
                    continue
                if on:
                    xinput.passive_grab_device(ours, mouse.deviceid, X.CurrentTime, WHEEL, xinput.GrabtypeButton, xinput.GrabModeAsync, xinput.GrabModeAsync,
                                               False, xinput.ButtonPressMask | xinput.ButtonReleaseMask, [xinput.AnyModifier])
                else:
                    xinput.passive_ungrab_device(ours, mouse.deviceid, WHEEL, xinput.GrabtypeButton, [xinput.AnyModifier])
        d.sync()
