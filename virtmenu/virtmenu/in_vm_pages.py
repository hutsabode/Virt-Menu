"""The page that puts virtual-virtman on the monitors of a VM, and what is different in that second virtual-virtman. How it works is in in_vm.py.

It is off for every VM until the person turns it on. Whoever sits at the VM can then do here whatever virtual-virtman can do. That is said plainly before, and it
is the person's choice."""
import json
import os
import queue

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from . import distro, gpu, guest, in_vm, share  # noqa: E402
from .debug import log  # noqa: E402
from .names import ADD_HELPER  # noqa: E402
from .ui import Form, Page, button, label, row  # noqa: E402

TITLE = "On this VM's monitors"
# What makes a window look like the rest of the desktop. The screen in memory has no desktop that could tell it.
STYLE = ("gtk-theme-name", "gtk-icon-theme-name", "gtk-application-prefer-dark-theme", "gtk-cursor-theme-name")


def warning(name):
    """What the person should know before turning it on."""
    return (f"Whoever uses {name} can then use virtual-virtman on this computer as you do: start, stop, change and delete all VMs, see their screens, read files through them, "
            f"and shut this computer down. A harmful program in {name} could do that, too. Only what needs your password still asks for it, on this computer's own screen.\n\n"
            "You can turn it off again at any time, and it is off at once.")


class InVmPages:
    """virtual-virtman on the monitors of a VM: its part of the first window, and of the second."""
    rooms = far = None                          # in_vm.Rooms in the first window; in_vm.Line in the second

    # -- in the first window -------------------------------------------------

    def start_in_vm(self):
        """At the start of the program. In the second window this makes the window fit its screen instead."""
        if in_vm.SHOWN_IN:
            self.be_second()
            return
        self.in_vm_known = {}                   # uuid -> address on the private network, kept while libvirt does not answer
        style = {n: Gtk.Settings.get_default().get_property(n) for n in STYLE}
        style["gtk-font-name"] = f"{self.family} {self.usual:g}"        # the desktop's own. By now this program has made it larger for itself
        self.rooms = in_vm.Rooms(gpu.LINK_WAYS[gpu.link_way()], lambda: style, self.door_for_second, turns=self.turns_for_second)
        self.look_in_vm()
        GLib.timeout_add_seconds(5, self.look_in_vm)        # a VM can get its network card later

    def look_in_vm(self):
        """Tell the door which VMs may come in now. The addresses are looked up in the background, because libvirt can be slow."""
        chosen, h = dict(self.cfg["in_vms"]), self.hosts.get(gpu.URI)
        if not chosen or not h:
            self.rooms.set({})
            return True

        def work():
            for uuid in chosen:
                if not self.in_vm_known.get(uuid):
                    try:
                        self.in_vm_known[uuid] = share.address_in(h.dom(uuid).XMLDesc(0))
                    except Exception as e:      # deleted, or libvirt is busy. The next look can work
                        log.debug("virtual-virtman in a VM: no address of %s: %s", uuid, e)

        def done(_r):
            if self.rooms:                      # the settings of now: it may have been turned off while libvirt answered
                self.rooms.set({at: (u, w["code"]) for u, w in self.cfg["in_vms"].items() if (at := self.in_vm_known.get(u))})
        self.bg(work, done, failed=lambda _e: None)
        return True

    def stop_in_vm(self):
        """The first window closes, and the second ones with it."""
        if self.rooms:
            rooms, self.rooms = self.rooms, None
            rooms.close()

    def door_for_second(self, uuid):
        """The port of the VNC server for a VM's main screen, for the second window. It is asked for by another thread, and only the window's own thread may
        look after the displays."""
        answer = queue.Queue()

        def ask():
            port = 0
            try:
                door = self.main_door(gpu.URI, uuid) if self.vm(gpu.URI, uuid) else None
                port = door.port if door else 0
            except Exception:                   # GLib would only print it
                log.exception("The main screen for virtual-virtman in a VM")
            answer.put(port)
            return False
        GLib.idle_add(ask)
        try:
            return answer.get(timeout=6)
        except queue.Empty:                     # the window is busy
            return 0

    def turns_for_second(self, uuid, others):
        """The person chose "Shut down and start" in a second window that is on a monitor of one of the others. It comes from another thread. Until 1.49.0 the second
        window did this itself. It ended together with that VM, and the other one never started."""
        def go():
            v = self.vm(gpu.URI, uuid)
            if v:
                log.info("virtual-virtman in a VM asks to shut down %s and then start %s", ", ".join(others), v["name"])
                self.start_after(gpu.URI, v["name"], [(u, (self.vm(gpu.URI, u) or {}).get("name", u)) for u in others],
                                 lambda: self.power(gpu.URI, self.vm(gpu.URI, uuid) or v, "start"))
            return False
        GLib.idle_add(go)

    def page_invm(self, uri, uuid):
        """The switch for one VM, how to open the window there, and what to know about it. The same for every VM."""
        v = self.vm(uri, uuid)
        p = Page(TITLE, "What the monitors that are plugged into this VM's graphics card show: another VM or virtual-virtman on a whole monitor, or virtual-virtman in a window of the VM.")
        if uri != gpu.URI:
            p.add_row(label("This works only for VMs on this computer."))
            return p
        if in_vm.SHOWN_IN:
            p.add_row(label("Turn this on or off in the first virtual-virtman window, on the computer itself."))
            return p
        name, mine = v["name"], self.cfg["in_vms"].get(uuid)
        address = share.address_in(self.hosts[uri].dom(uuid).XMLDesc(0 if v["state"] != "shut off" else 2))
        self.lend_part(p, uuid, name, address)
        p.heading("virtual-virtman in a window of the VM")
        p.add_row(label("A second virtual-virtman, which you can move and close there like any other window. You can start and switch VMs from it."))
        here = lambda: self.go(f"invm|{uri}|{uuid}")
        if not mine:
            p.add_row(label("It is off."))
            p.add_row(row(button("Turn it on…", lambda: self.in_vm_on(uuid, name) and here(), "suggested-action")))
        if not in_vm.there():
            p.add_row(label(f"!  This computer still needs a program for it. In a terminal: {distro.how_to_install(in_vm.PACKAGE)}", "caution"))
        if not address:
            p.add_row(label(f"!  {name} has no card on virtual-virtman's private network yet, which the window comes over. {ADD_HELPER} brings it.", "caution"))
            p.add_row(row(button(ADD_HELPER, lambda: self.add_helper(uri, uuid))))
        if mine:
            state = p.add_row(label(""))

            def look():
                on = self.vm(uri, uuid)
                shows = self.rooms and address and self.rooms.watched(address)
                text = (f"✓  On. {name} shows the window now." if shows else f"✓  On. {name} doesn't show the window now." if on and on["state"] == "running" else
                        f"✓  On. {name} can show the window when it runs.")
                if state.get_text() != text:
                    state.set_text(text)
                return True
            look()
            self.every(1, look)
            p.heading("Open it in the VM")
            f = p.add_row(Form())
            f.check("start", "Open it by itself when somebody signs in to the VM", mine.get("start", False))
            p.add_row(row(button(f"Put the icon into {name}", lambda: self.in_vm_icon(uri, uuid, f["start"]), "suggested-action"),
                          button("Turn it off", lambda: self.in_vm_off(uri, uuid))))
            p.add_row(label("The icon is on the desktop in Windows, and among the programs in Linux. It opens a window that you can put on any of the VM's monitors. "
                            "The VM has to run for this, with virtual-virtman's helper or a guest agent."))
            if address:
                host = address.rpartition(".")[0] + ".1"
                by_hand = p.add_row(label(f"Without the icon, open this in the VM's browser:\n{in_vm.address(host)}\nand type the code {mine['code']}"))
                by_hand.set_selectable(True)
                by_hand.get_style_context().add_class("private")    # whoever has the code gets in, so it is in no report
        p.heading("What the window does")
        p.add_row(label(warning(name), "caution"))
        p.add_row(label("•  It is a virtual-virtman of its own. What you open or switch there doesn't change the window here, and the other way round.\n"
                        "•  It is there while virtual-virtman is open on this computer.\n"
                        "•  A VM's screen opens there over VNC, without sound. Direct Access stays with the window here, because a VM sends that picture only once.\n"
                        "•  SPICE serves one window at a time. If you open it there, it closes here.\n"
                        "•  RDP in Windows locks the VM's own monitors. Don't open it there for the VM that shows the window."))
        return p

    def in_vm_on(self, uuid, name):
        """Turn it on, after the plain warning."""
        if not self.ask(f"Let {name} show and use virtual-virtman?", warning(name), "Turn it on", danger=True):
            return False
        self.cfg["in_vms"][uuid] = {"code": in_vm.new_code(), "start": False}
        self.save()
        self.look_in_vm()
        return True

    def in_vm_off(self, uri, uuid):
        """Turn it off: the window goes at once. The icon would lead nowhere, so it goes as well if the VM can be asked."""
        self.cfg["in_vms"].pop(uuid, None)
        address = self.in_vm_known.pop(uuid, None)
        self.save()
        self.look_in_vm()
        v, h = self.vm(uri, uuid), self.hosts[uri]
        stays = f"Off. If {v['name']} has the icon, it is still there and leads nowhere"
        if v["state"] == "running":
            self.bg(lambda: in_vm.take_icon(guest.Agent(h.dom(uuid)), self.lender and self.lender.guests.get(address)), lambda gone: self.say("Off, and the icon is gone" if gone else stays), failed=lambda e: self.say(f"{stays}. {e}"))
        else:
            self.say(stays)
        self.go(f"invm|{uri}|{uuid}")

    def in_vm_icon(self, uri, uuid, start):
        """Put the icon into the VM."""
        v, h, mine = self.vm(uri, uuid), self.hosts[uri], self.cfg["in_vms"].get(uuid)
        if v["state"] != "running":
            self.message(f"Start {v['name']} first.", "The icon goes into the running VM.", Gtk.MessageType.INFO)
            return
        address = share.address_in(h.dom(uuid).XMLDesc(0))
        if not address:
            self.message(f"{v['name']} has no card on the private network yet.", f"Press {ADD_HELPER} first.", Gtk.MessageType.INFO)
            return
        mine["start"] = start
        self.save()
        url = in_vm.address(address.rpartition(".")[0] + ".1", mine["code"])
        self.bg(lambda: in_vm.put_icon(guest.Agent(h.dom(uuid)), url, start, self.lender and self.lender.guests.get(address)),
                lambda where: self.message(f"{v['name']} has the icon now.", f"It is called {in_vm.NAME} and is {where} in the VM." + (" It also opens by itself at the next sign-in." if start else ""),
                                           Gtk.MessageType.INFO), "Putting the icon into the VM")

    # -- in the second window -----------------------------------------------

    own_shown = False                           # whether the person wants to see the screen of the very VM that shows this window

    def be_second(self):
        """Fill the screen in memory, whatever size the browser gives it. There is no desktop on it, so this does what one would do: place the windows and
        give them the keyboard."""
        self.far = in_vm.Line(int(os.environ["VIRTMENU_LINE"]), lambda: GLib.idle_add(lambda: self.destroy() and False))
        self.bar.set_show_close_button(False)   # the browser's window has its own
        screen = self.get_screen()
        for signal in ("size-changed", "monitors-changed"):
            screen.connect(signal, lambda *_: self.fill_screen())
        self.connect("map-event", lambda *_: self.fill_screen() and False)
        self.fill_screen()
        GLib.timeout_add(300, self.keep_keyboard)

    def fill_screen(self):
        d = self.get_display()
        g = (d.get_primary_monitor() or d.get_monitor(0)).get_geometry()
        gdk = self.get_window()
        if gdk and ((gdk.get_width(), gdk.get_height()) != (g.width, g.height) or gdk.get_origin()[1:] != (0, 0)):
            # GTK counts a window without its title bar and edges. What they take is the difference between the two sizes
            around = gdk.get_width() - self.get_size()[0], gdk.get_height() - self.get_size()[1]
            self.move(0, 0)
            self.resize(max(g.width - around[0], 1), max(g.height - around[1], 1))

    def keep_keyboard(self):
        """When no window has the keyboard, for example after one closed, the newest one that shows gets it. The size is looked after here, too, because the title
        bar comes and goes with full screen."""
        self.fill_screen()
        windows = [w for w in Gtk.Window.list_toplevels() if w.get_mapped() and w.get_window_type() == Gtk.WindowType.TOPLEVEL]
        if windows and not self.in_front() and Gtk.grab_get_current() is None:      # an open menu has it for itself. in_front() knows Remote Desktop, too
            others = [w for w in windows if w is not self]
            (others[-1] if others else self).get_window().focus(Gdk.CURRENT_TIME)
        return True

    def page_own_vm(self, uri, uuid):
        """In place of the screen of the VM that shows this window. It would show this window, which shows that screen, and so on without an end."""
        v = self.vm(uri, uuid)
        p = Page(v["name"], "You are looking at this VM right now: it shows this window.")

        def show():
            self.own_shown = True
            self.go(f"screen|{uri}|{uuid}")
        p.add_row(row(button("Show its screen anyway", show)))
        p.add_row(label("The picture then repeats itself inside itself. RDP to a Windows VM would lock the monitors that you look at.", "dim-label"))
        return p

    def page_gpu_elsewhere(self, uri, uuid):
        """In place of Direct Access in the second window."""
        p = Page("Direct Access is in the first window", "A VM sends the picture of its graphics card only once, to the virtual-virtman window on the computer itself.")
        p.add_row(row(button("Show it over VNC", lambda: self.go(f"view|{uri}|{uuid}|vnc"), "suggested-action")))
        p.add_row(label("VNC shows the VM's main screen here, also when that is on its graphics card.", "dim-label"))
        return p


def dress():
    """Give the second window the style of the desktop that the first one is on. Before any window is made."""
    css = Gtk.CssProvider()                     # no frame around the window, which fills the whole screen
    css.load_from_data(b"decoration, .solid-csd decoration { margin: 0; padding: 0; border: 0; box-shadow: none; border-radius: 0; }")
    Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    try:
        look = json.loads(os.environ.get("VIRTMENU_LOOK") or "{}")
    except ValueError:
        return
    s = Gtk.Settings.get_default()
    for name, value in look.items():
        if value is not None:
            s.set_property(name, value)
