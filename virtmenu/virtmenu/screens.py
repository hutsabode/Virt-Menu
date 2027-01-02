"""Pages that hold live screens: a VM's console, and remote desktops."""
import math
import os
import socket
import time

import cairo
from gi.repository import Gdk, GLib, Gtk, Pango

from . import ahead, aim, beyond, card_vnc, core, debug, displays, flip, full_screen, gpu, guest, in_vm, keep_secret, like_here, own_screen_pages, programs_report, qemu_line, qemu_screen, rdp_inside, screen_report, spread
from .displays import Pane
from .distro import HOST
from .here import HERE
from .miniatures import decoded
from .names import ADD_DRIVERS, ADD_HELPER, DRIVER_DISC, HELPER_DISC, PUT_CD, SEND_KEY, WARNINGS, WIDEST
from .usb_panel import UsbPanel
from .ui import BETWEEN, Facts, Form, Page, Scroll, button, label, menu_button, on_a_monitor, row
from .which_screen import Chooser

SERVERS = ("spice", "vnc")                     # the servers that show the virtual screen, the one to open first
STRAIGHT = qemu_line.KIND                    # the same screen straight from QEMU, see qemu_screen.py. It needs no server
EVERY_VIRTUAL = (STRAIGHT, *SERVERS)           # every display of the virtual screen
NAMES = {STRAIGHT: qemu_line.NAME, "spice": "SPICE", "vnc": "VNC"}

SHOTS, SHOT_KIND = "", "png"                 # where screenshots go, "" for the desktop's folder for pictures, and in which format: png or jpeg
ADD_SCREEN = "Add a virtual screen…"


def no_picture(cards):
    """Why QEMU Screen has nothing to show for a VM without a virtual screen. cards: the graphics cards that the VM owns."""
    if cards:
        return f"This VM draws straight to its own card, {cards[0].name}, and that picture does not pass through QEMU. Direct Access shows it."
    return "QEMU draws a VM's virtual screen, and this VM's is off."


def shut_screens(panes, start):
    """Close all displays whose names begin like this. panes: {name: display}. The names are gathered first, because closing takes each out of the list."""
    for n in [n for n in panes if n.startswith(start)]:
        panes[n].shut()


class PageBox(Gtk.Box):
    """The page, and below it what belongs to the open display: its buttons, and the list of USB devices right under them.

    A VM's picture comes first. It gets the size that the width of the page allows, with its buttons right below it, and the list takes what is left. In a low window the picture
    gives the buttons and a few lines of the list their room, and keeps half of the height. How much that is never depends on a text, so nothing there moves when a message comes or goes:
    those are all behind one button, see WarningsPage. Who wants the larger picture folds the list. When there is no room at all, a button
    in the line at the bottom of the window brings them up for as long as the person wants. On every other page they get the height
    they want, and the page, which scrolls by itself, has the rest."""

    def __init__(self, page, texts, need, words=lambda _width: 0):
        """page: the widget with the pages. texts: the widgets below it, from the top down. need: gives the height of the page for a
        width while a VM's picture shows, otherwise None. See Screens.picture_height(). words: the height that must stay in sight below the picture for a width, see Screens.words_below()."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.page, self.need, self.words = page, need, words
        self.pack_start(page, True, True, 0)
        inside = self.inside = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        # All that is around the list of USB devices fills the height it gets. Otherwise GTK would put a part that got more than it needs in the
        # middle of that, and with only a few devices there would be a gap between the picture and its buttons.
        for w in texts:
            inside.pack_start(w, False, True, 0)
        self.bring = Gtk.ToggleButton(label="Buttons and USB", tooltip_text="Show more of them below the VM's screen, which gets smaller meanwhile", no_show_all=True)
        self.bring.get_style_context().add_class("in-line")
        self.bring.connect("toggled", lambda _b: self.queue_resize())
        self.texts = Scroll(hscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_height=True)
        self.texts.add(inside)
        self.pack_start(self.texts, False, False, 0)

    def do_draw(self, cr):
        """Only the parts, for the reason in ui.Row.do_draw()."""
        for w in self.get_children():
            self.propagate_draw(w, cr)
        return False

    def do_size_allocate(self, a):
        """GTK tells how much room there is. Both parts are placed here, because a Gtk.Box would take height from the picture for the texts."""
        self.set_allocation(a)
        # The contents are asked, because a Gtk.ScrolledWindow does not count that a text takes more lines in a narrow window.
        # It has to be high enough for its scroll bar, which a single line is not.
        wish, least = self.inside.get_preferred_height_for_width(a.width)[1], self.texts.get_preferred_height()[0]
        wish = max(wish, least) if wish > 1 else 0
        high = self.need(a.width)
        if high:
            tall = self.words(a.width)
            tall = max(tall, least) if tall else 0      # a single row of buttons is lower than what can scroll, and would not show at all
            page = min(high, a.height)
            lacks = max(tall - (a.height - page), 0)
            given = max(min(lacks, page - a.height // 2), 0)       # the picture keeps half
            page = min(page - given, a.height - (min(wish, a.height // 3) if self.bring.get_active() else 0))
            cut = a.height - page < tall
            below = a.height - page if wish else 0       # all of it: the list of USB devices reaches down as far as there is room
        else:
            # A page, such as that of a VM that is off, scrolls when it is too low. It keeps two fifths, so that its buttons stay in sight.
            below = max(min(wish, a.height * 3 // 5, a.height - self.page.get_preferred_height_for_width(a.width)[0]), 0)
            page, cut = a.height - below, False
        # Less than a line is no use. The texts are then not shown, and come back when the window gets higher.
        shows = below >= max(least, 20)
        GLib.idle_add(self._offer, bool(high and wish and (not shows or cut or self.bring.get_active())))      # nothing may appear during the layout
        for w, y, height in ((self.page, a.y, page if shows or high else a.height), (self.texts, a.y + page, below)):
            if w is self.texts:
                w.set_child_visible(shows)
                if not shows:
                    continue
            r = Gdk.Rectangle()
            r.x, r.y, r.width, r.height = a.x, y, a.width, max(height, 1)
            w.size_allocate(r)

    def _offer(self, offer):
        """Show the button only while the texts have too little room of their own. Elsewhere it is let go, or it would act on the next picture."""
        self.bring.set_visible(offer)
        if not offer and self.bring.get_active() and not self.need(self.get_allocated_width()):
            self.bring.set_active(False)
        return False


def fill(menu_of, items):
    """Give a menu button these entries. An entry is (text, function), with a third value, whether it is the chosen one, for one of several
    possibilities, or None for a line in between. Whatever opens a page has only the first two, because it has to open on every click, and a mark that stays where it is says nothing.
    They are made anew each time, because they depend on the display that is open."""
    menu, first = Gtk.Menu(), None
    for it in items:
        if it is None:
            first = None                        # what follows is another choice
            menu.append(Gtk.SeparatorMenuItem())
        elif len(it) > 2:
            item = Gtk.RadioMenuItem.new_with_label_from_widget(first, it[0])
            first = first or item
            item.set_active(it[2])
            item.connect("toggled", lambda w, fn=it[1]: w.get_active() and fn())
            menu.append(item)
        else:
            item = Gtk.MenuItem(label=it[0])
            item.connect("activate", lambda _w, fn=it[1]: fn())
            menu.append(item)
    menu.show_all()
    menu_of.set_popup(menu)


class ScreenButtons(Gtk.Box):
    """Full screen above the display that is open, and Send Key, which is made here and stands in the row below the display. They stay in their place for every VM, and are never grey: while there is no live display, a click says
    what is missing, and the arrow still has the choices about monitors, which count from the next start."""

    def __init__(self, app, uri="", uuid=""):
        """uri, uuid: the VM whose display area this is. Without them, it is for a remote desktop."""
        super().__init__(spacing=6)
        self.app, self.uri, self.uuid = app, uri, uuid
        self.view = None
        self.keys = menu_button(SEND_KEY, [(k, lambda n=n: self.send(n)) for k, n in displays.KEYS.items()])
        self.keys.set_tooltip_text(f"Send a key to the VM that {HOST} would keep for itself, for example Ctrl+Alt+Delete")
        # One button in two parts: the words enlarge the display, and the arrow chooses which of the VM's screens it shows.
        both = Gtk.Box()
        both.get_style_context().add_class("linked")
        self.large = button("Full screen", self.enlarge, tip="F11")
        self.which = Gtk.MenuButton()
        self.which.add(Gtk.Image.new_from_icon_name("pan-down-symbolic", Gtk.IconSize.BUTTON))
        self.which.get_accessible().set_name("Choose a screen")
        both.pack_start(self.large, False, False, 0)
        both.pack_start(self.which, False, False, 0)
        self.pack_start(both, False, False, 0)
        self.monitors = Chooser(lambda: self.view)
        self.pack_start(self.monitors, False, False, 0)
        self.follow(None)

    def follow(self, view):
        """Work for this display from now on. Called again when something about it changes."""
        self.view = view
        pane = view and view.pane
        items = view.screen_items() if pane else self.items_when_off()
        fill(self.which, items)
        now = next((i[0] for i in items if i and len(i) > 2 and i[2]), "")
        self.which.set_tooltip_text("Which screen of the VM to see here, and which one is the main one" + (f". Now: {now}" if now else ""))

    def send(self, key):
        """An entry of Send Key."""
        pane = self.view and self.view.pane
        if pane and pane.can_send_keys:
            pane.send(key)
        else:
            self.app.say("This display can't send keys. Direct Access, QEMU Screen, SPICE and VNC can" if pane else "No screen is open that could get the key. Start the VM, or choose another display above the picture")

    def enlarge(self):
        """The words Full screen."""
        if self.view and self.view.pane:
            self.app.toggle_fullscreen()
        else:
            self.app.say("There is no screen to enlarge now. Start the VM first. The arrow beside Full screen chooses the monitors for it already")

    def items_when_off(self):
        """What the arrow offers without a live display: the choices that don't need one."""
        if not self.uuid:
            return [("There is no screen now", lambda: None)]
        way = self.app.cfg["spread"].get(self.uuid)
        return [*self.app.spread.places(self.uuid, self.keep_place),
                ("Full screen as if the VM ran on this computer", lambda: self.keep(like_here.WAY), way == like_here.WAY), *self.app.arrange_items()]

    def keep_place(self, to):
        """One monitor for the next full screen of this VM."""
        was = self.app.spread.keep_place(self.uuid, to)
        self.app.say("Full screen goes there when the VM runs" + (f". {was} was on that monitor under Arrange before" if was else ""))
        self.follow(self.view)

    def keep(self, way):
        """Remember it for the next full screen of this VM. See ScreenView.use_spread() for a VM that runs."""
        self.app.cfg["spread"] = spread.for_vm(self.app.cfg["spread"], self.uuid, way)
        self.app.save()
        self.app.say("Full screen uses " + ("all monitors of this computer" if way else "one monitor") + " when the VM runs")


class ScreenView(Gtk.Box):
    """A live display. Fills whatever space it gets. In a VM's display area the buttons belong to that area, see VmDesk. A remote desktop
    has no such area, so it brings its own: Full screen above, and Send Key and the rest below."""

    def __init__(self, app, node, title, make, extra=(), desk=None):
        """make: a function that opens the display. It is kept, so that "Connect again" can open a new one. extra: further entries for "More",
        as (text, function). desk: the VM's display area, None for a remote desktop."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.app, self.node, self.title, self.make, self.extra, self.desk = app, node, title, make, list(extra), desk
        self.pane = self.tunnel = None
        self.slot = Gtk.Box()
        self.rows = []                          # its own lines of buttons, which full screen hides
        if not desk:
            self.top, self.more = ScreenButtons(app), Gtk.MenuButton(label="More")
            self.top.set_property("margin", 6)
            self.top.set_margin_bottom(0)
            low = Gtk.Box(spacing=8, margin=6)
            low.pack_start(app.volume_control(node), False, False, 0)       # at the left edge, as below a VM's screen
            for text, fn in extra:              # or a widget of its own and None, such as a choice
                low.pack_start(button(text, fn) if fn else text, False, False, 0)
            low.pack_start(app.advice.door(), False, False, 0)      # in the same order as below a VM's screen
            self.warns = True
            low.pack_start(self.top.keys, False, False, 0)
            low.pack_end(self.more, False, False, 0)
            self.rows = [self.top, low]
            self.pack_start(self.top, False, False, 0)
        self.pack_start(self.slot, True, True, 0)
        if not desk:
            self.pack_start(low, False, False, 0)

    pane_items = ()                             # further entries for "More", set by whoever opened the display, see MeshPages.open_mesh()

    def dress(self):
        """Bring the buttons in line with the display: which keys, screens and other things it offers now."""
        if self.desk:
            self.desk.refresh()
        else:
            self.top.follow(self)
            fill(self.more, self.more_items())
            self.more.set_sensitive(bool(self.pane))

    def more_items(self):
        """What "More" offers for this display. Only what works with it, because the kinds of display differ."""
        p = self.pane
        if not p:
            return []
        items = [(text, lambda k=k: self.set_mode(k), k == p.mode) for k, text in displays.MODES if k in p.modes] if len(p.modes) > 1 else []
        items += [None] if items else []
        items += [("Identify", lambda: self.app.identify(self))] if self.node.split("view|")[0] in ("gpu", *EVERY_VIRTUAL, "rdp") else []
        items += [("Take a screenshot", self.screenshot)] if p.can_screenshot else []
        items += [("Copy and paste…", lambda: self.app.message(f"Copy and paste with this {'VM' if self.desk else 'computer'}", self.app.copying.state(self), Gtk.MessageType.INFO))]
        if self.desk:
            items += [("Type the copied text…", lambda: self.app.typist.asked(self))]
        elif isinstance(p, displays.VncPane):   # MeshCentral has its own entry for it
            items += [("Type the copied text", lambda: self.app.type_copied(self))]
        items += self.pane_items
        items += [("Lend USB devices to the VM", p.usb_dialog)] if getattr(p, "session", None) else []
        return items

    def screen_items(self):
        """What the arrow beside "Full screen" offers: every screen of the VM, and to make another one the main one. A display that shows one
        screen has one entry."""
        # For every VM and every kind of display the same
        way = self.app.cfg["spread"].get(spread.uuid_of(self))
        several = [None, *self.app.spread.places(spread.uuid_of(self), self.use_place),
                   ("Full screen as if the VM ran on this computer", lambda: self.use_spread(like_here.WAY), way == like_here.WAY),
                   *self.app.arrange_items()] if self.desk else []
        if not hasattr(self.pane, "show_only"):
            return [("Screen 1, main", lambda: None, True), *several]
        now = self.pane.alone                   # the main screen, until something else is picked
        items = [(name, lambda i=i: self.show_only(i), i == now) for i, name in self.screens()]
        if hasattr(self.pane, "names"):         # its taskbar and virtual screens are not ours to move
            return items + several
        order = self.pane.order()
        if self.pane.monitors[0] > 1:
            # Named after what people see happen: the taskbar goes there. Which screen has it now must be known, because offering all of them
            # looks as if one could choose, and a desktop that does not say it cannot be told either.
            items += [None, *([(f"Move the taskbar to Screen {n}", lambda n=n, i=i: self.make_main(n, i)) for n, i in enumerate(order, 1) if i + 1 != self.pane.chief]
                              if self.pane.chief else [("Move the taskbar: not possible now", self.why_no_main)])]
        both, edge = self.pane.both(), self.app.cfg["at_edge"].get(spread.uuid_of(self), self.pane.at_edge())
        return items + [*several, None, ("The VM's desktop uses only the card's screens", lambda: self.use_virtual(False), not both),
                        ("The VM's desktop uses the virtual screen, too", lambda: self.use_virtual(True), both),
                        None, *((text, lambda way=way: self.use_edge(way), way == edge) for way, text in (
                            (beyond.STAY, "At the edge of full screen: the mouse stays"),
                            (beyond.CARD, "At the edge of full screen: the mouse goes on to the VM's own monitor"),
                            (beyond.SHOW, "At the edge of full screen: the VM's next screen shows here")))]

    def use_place(self, to):
        """Full screen on one monitor. to: which one, as in Spread.places(). It moves there at once if it is on."""
        was = self.app.spread.keep_place(spread.uuid_of(self), to)
        self.dress()
        self.app.spread.changed()
        if not self.app.full or self.app.full.view is self:
            self.app.spread.go_there(self)
        self.app.say("Full screen goes there from now on" + (f". {was} was on that monitor under Arrange before" if was else ""))

    def use_spread(self, way):
        """Full screen on all real monitors as if the VM ran right on this computer. That one starts it at once, because it is what
        the person wants to see. virtual-virtman keeps the choice for this VM."""
        uuid = spread.uuid_of(self)
        self.app.cfg["spread"] = spread.for_vm(self.app.cfg["spread"], uuid, way, empty_too=True)
        self.app.save()
        debug.log.info("Full screen uses all real monitors, as if the VM ran on this computer")
        self.dress()
        self.app.spread.changed()
        if not self.app.covers_all():
            self.app.toggle_fullscreen("the choice to show the VM as if it ran on this computer")
        if self.pane and not hasattr(self.pane, "share_out") and not hasattr(self.pane, "spread_over"):
            self.app.message("This display shows one screen.", "QEMU Screen, SPICE and VNC bring the picture of one screen, so it fills one monitor. With Direct Access or RDP, the VM fills "
                             "all monitors of this computer.", Gtk.MessageType.INFO)
        elif hasattr(self.pane, "share_out") and self.pane.monitors[0] > 1 and not self.pane.memory.can_place():
            self.app.message("The VM's own desktop keeps its arrangement.", "Its screens are on the monitors where they fit best. With the newer helper in the VM, its desktop is also "
                             f"arranged like your monitors, so that the mouse goes on where you see it. Press {ADD_HELPER} below the VM's screen once.", Gtk.MessageType.INFO)

    def use_edge(self, way):
        """What the mouse does at the edge of full screen, see beyond.py. virtual-virtman keeps the choice for this VM."""
        uuid = spread.uuid_of(self)
        self.app.cfg["at_edge"] = spread.for_vm(self.app.cfg["at_edge"], uuid, way, empty_too=True)      # "nothing" is a choice, too
        self.app.save()
        self.dress()
        debug.log.info("At the edge of full screen the mouse goes on to: %s", {beyond.CARD: "the VM's own monitors", beyond.SHOW: "the VM's next screen, shown here"}.get(way, "nothing"))
        if not way:
            return
        self.app.message("The mouse now goes on to the VM's own monitors." if way == beyond.CARD else "This monitor now follows the mouse to the VM's next screen.",
                         "This works in full screen with one screen of the VM, not with all of them. Move the mouse over the left, right or lower edge, and it goes on to the screen "
                         "that stands there in the VM's own display settings. " +
                         ("Move it back the same way, or press Scroll Lock. A dummy plug counts as a monitor, and there you can't see the mouse." if way == beyond.CARD else
                          "The opposite edge leads back. To go up to a screen, press its button in the bar at the top.") +
                         "\n\nThe upper edge keeps the bar of full screen. Where this computer has a monitor of its own behind an edge, the mouse goes to that one.", Gtk.MessageType.INFO)

    def use_virtual(self, both):
        """Let the VM's desktop use the virtual screen besides the card's, or not. virtual-virtman keeps the choice for this VM."""
        uuid = spread.uuid_of(self)
        chosen = [u for u in self.app.cfg.get("both_screens", []) if u != uuid] + [uuid] * both
        self.app.cfg["both_screens"] = chosen
        self.app.save()
        if not self.pane.memory.can_only():
            self.app.message("This needs the newer helper in the VM.", f"Press {ADD_HELPER} below the VM's screen once. virtual-virtman then does what you chose by itself. "
                             "Until then you can switch the screen on or off in the VM's own display settings.", Gtk.MessageType.INFO)
            return
        pane, until = self.pane, time.monotonic() + 30      # the helper may try several times, and the picture then starts anew
        pane.use_virtual(both)
        self.dress()

        def look():
            if self.pane is not pane or bool(pane.simulated) == both:
                return False                    # closed, or done: the picture shows it
            if time.monotonic() < until:
                return True
            debug.log.warning("Direct Access: the virtual screen is still %s", "off" if both else "on")
            if both:
                self.app.message("The virtual screen did not come.", "It may be turned off for this VM, see “Virtual screen” under Display. Otherwise switch it on in the VM's own "
                                 "display settings.", Gtk.MessageType.WARNING)
            else:
                self.app.message("The VM's desktop still uses the virtual screen.", "You can switch it off in the VM's own display settings.", Gtk.MessageType.WARNING)
            return False
        GLib.timeout_add(500, look)

    def why_no_main(self):
        """The VM has not said which screen is its main one. Say what the helper reported about it."""
        self.app.message("The VM has not said which screen has its taskbar.", "virtual-virtman can move the taskbar once the VM's desktop has told how its screens are arranged. "
                         + self.pane.no_places() + "Until then you can choose the main screen in the VM's own display settings. If it stays like this, renew the helper with "
                         f"{ADD_HELPER}, below the VM's screen.", Gtk.MessageType.INFO)

    def start(self):
        """Open the display and show only the buttons that work with it."""
        self.drop()
        try:
            self.pane = self.make(self.ended, self.app.cfg["scaling"])
        except Exception as e:
            self.ended(str(e), getattr(e, "offers", ()))
            return
        self.slot.pack_start(self.pane, True, True, 0)
        self.slot.show_all()
        p = self.pane
        if hasattr(p, "on_monitors"):
            p.on_monitors = self._monitors_seen
        if hasattr(p, "recall") and self.app.panes.get(self.node) is self:
            p.recall(self.app.cfg["chosen_screens"].get(self.keeps_as()))
        self.dress()
        self.app.give_keys(p)

    def screens(self):
        """[(number or None, name)] to choose from. The same for every VM, also for one that has a single screen now."""
        if hasattr(self.pane, "names"):         # another computer, about which less is known than about a VM
            return self.pane.names()
        fake, same = self.pane.simulated, self.pane.same
        names = {i: name for i, (_card, name) in self.pane.marks().items() if name}         # what stands on the monitor says more than a number
        return [(None, "All screens"), *((i, f"Screen {n}" + (f", {names[i]}" if i in names else "") + (", simulated" if i in fake else "") + (", main" if self.pane.chief == i + 1 else "") + (f", {same[i]}" if i in same else "") + (", doesn't show the VM itself now" if i in self.pane.lacking else ""))
                                         for n, i in enumerate(self.pane.order(), 1))]

    def show_only(self, i):
        """One screen of the VM, or with None all of them in one picture. It fills the place that the picture has now, in the window or full screen."""
        self.pane.show_only(i)
        if self.app.panes.get(self.node) is self:       # on the arranged monitors, the arrangement says what shows
            said, all_of_them = self.pane.to_keep(), self.app.cfg["chosen_screens"]
            if all_of_them.get(self.keeps_as()) != said:
                all_of_them.pop(self.keeps_as(), None)
                if said:
                    all_of_them[self.keeps_as()] = said
                self.app.save()
        self.dress()
        self.pane.grab()

    def keeps_as(self):
        """Under which name the settings keep the chosen monitor: the VM's number, or the page of another computer."""
        return self.desk.uuid if self.desk else self.node

    def _monitors_seen(self):
        """The VM's screens changed: offer the ones that there are now, here and in full screen."""
        self.dress()
        if self.app.full and self.app.full.view is self:
            self.app.full.offer()

    def make_main(self, n, i):
        """Make another screen the VM's main one, after asking, because it changes settings inside the VM."""
        if not self.pane.memory.can_main():
            self.app.message("This needs the newer helper in the VM.", f"Press {ADD_HELPER} below the VM's screen once. Until then you can choose the "
                             "main screen in the VM's own display settings.", Gtk.MessageType.INFO)
        elif self.app.ask(f"Move the VM's taskbar to Screen {n}?", ("Screens on the VM's graphics card still come first here. " if i in self.pane.simulated else "It becomes the main screen, and so Screen 1. ") +
                          "The VM's desktop then has its taskbar or panel there and opens new windows there. This changes the "
                          "display settings in the VM, which keeps them. Its desktop may ask you there whether to keep the change.", "Move it"):
            self.pane.make_main(i)
            self._watch_main(n, i, time.monotonic() + 20)       # the helper may first have to ask two programs in the VM, 8 seconds each

    def _watch_main(self, n, i, until):
        """Look whether the VM did it, and say so if not. Otherwise nothing at all would happen after the question."""
        pane = self.pane

        def look():
            if self.pane is not pane or pane.chief == i + 1:
                return False                    # closed, or done: the picture shows it
            if time.monotonic() < until:
                return True
            debug.log.warning("Direct Access: monitor %d did not become the main one", i + 1)
            self.app.message(f"The VM did not move its taskbar to Screen {n}.", pane.no_places() + "You can choose the main screen in the VM's own display settings.", Gtk.MessageType.WARNING)
            return False
        GLib.timeout_add(500, look)

    def set_mode(self, k):
        """Another way of scaling was picked. It is kept for all displays."""
        self.app.cfg["scaling"] = k
        self.app.save()
        self.pane.set_mode(k)

    def ended(self, message="", offers=()):
        """The display closed: say why, and offer to connect again. offers: what else can be done about it, [(text, function)]. It comes first, because it mends the reason."""
        debug.log.info("Screen of %s ended: %s", self.title, message)
        self.drop()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=BETWEEN, valign=Gtk.Align.CENTER,
                      halign=Gtk.Align.CENTER)
        box.set_border_width(24)                # a long reason would touch the edges
        lab = label(message or "The session ended.")
        lab.set_justify(Gtk.Justification.CENTER)
        box.pack_start(lab, False, False, 0)
        for text, do in offers:
            box.pack_start(button(text, do, "suggested-action"), False, False, 0)
        box.pack_start(button("Connect again", self.start), False, False, 0)
        self.slot.pack_start(box, True, True, 0)
        self.slot.show_all()

    def drop(self):
        """Close the display. Its memory goes back to the computer a moment later, once GTK has let go of it."""
        debug.log.debug("Screen of %s closed", self.title)
        if self.pane:
            self.pane.close()
            if self.away:                       # it is not among our own widgets now, which are cleared below
                self.pane.destroy()
                self.away = None
            self.pane = None
            GLib.timeout_add(500, core.give_back)
        for c in self.slot.get_children():
            c.destroy()
        self.dress()

    away = None                                 # the window on another monitor that has the display now, see lend()

    def lend(self, window, monitor):
        """Full screen on another monitor for a display that can't be shown twice: RDP and SPICE have one connection. So the display itself moves there, without connecting again, and a note
        stands here meanwhile. Returns the display."""
        self.away = window
        self.slot.remove(self.pane)
        note = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=BETWEEN, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER, hexpand=True)
        note.pack_start(label(f"The screen of {self.title} is on {monitor} now."), False, False, 0)
        note.pack_start(button("Bring it back here", lambda: self.app.spread.end_beside(self)), False, False, 0)
        self.slot.pack_start(note, True, True, 0)
        self.slot.show_all()
        return self.pane

    def take_back(self, pane):
        """The display comes back, unless it has ended meanwhile."""
        self.away = None
        if pane is not self.pane or pane.ended:
            return
        for c in self.slot.get_children():
            c.destroy()
        self.slot.pack_start(pane, True, True, 0)
        self.slot.show()
        pane.show()
        self.dress()

    def shut(self):
        """Close it for good, with its tunnel."""
        self.drop()
        if self.tunnel:
            self.tunnel.close()
        self.app.panes.pop(self.node, None)
        self.destroy()

    def screenshot(self):
        """Save what the display shows in the Pictures folder, and copy it so that it can be pasted.

        In full screen the bar and the labels lie over the display, and some kinds of display can only be copied from the glass. So they go
        away first, and the picture is taken a moment later, when the desktop has drawn what was below them."""
        self.app.unlabel()
        if self.app.full:
            self.app.full.away()
            GLib.timeout_add(300, lambda: self.take_screenshot() and False)
        else:
            self.take_screenshot()

    def take_screenshot(self):
        """The second half of screenshot(). Says in every case what came of it, because a button that seems to do nothing gets pressed again."""
        pane = self.pane
        if not pane:                            # closed in the meantime
            return
        # While a VM starts, Direct Access shows the VM's own console or a note in place of the card's picture, and the card's memory still holds
        # an old one. The person wants what they see, and that can be the very error they want to show, so it is copied from the window then.
        waiting = getattr(pane, "waiting", None)
        pix = pane.screenshot() if pane.can_screenshot and not (waiting and waiting.get_visible()) else None
        pix = pix or displays.from_window(pane)
        if pix is None:
            self.tell(["There is no picture to save yet."])
            return
        folder = os.path.expanduser(SHOTS) or GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_PICTURES) or os.path.expanduser("~")
        name = f"{self.title}-{time.strftime('%Y%m%d-%H%M%S')}.{'jpg' if SHOT_KIND == 'jpeg' else SHOT_KIND}".replace("/", "_")
        path = os.path.join(folder, name)
        try:
            os.makedirs(folder, exist_ok=True)  # the folder can have been deleted, although the desktop still names it
            pix.savev(path, SHOT_KIND, *((["quality"], ["92"]) if SHOT_KIND == "jpeg" else ([], [])))
        except (OSError, GLib.Error) as e:      # a full disk, or a folder that cannot be written
            self.tell(["The screenshot was not saved.", getattr(e, "message", None) or str(e)])
            return
        Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_image(pix)
        self.app.say(f"Screenshot saved to {path}, and copied")
        if self.app.full:
            self.tell(["Screenshot saved and copied", name, f"in {folder}"])

    def tell(self, lines):
        """Say something about this display where it can be seen: the line at the bottom of the window is hidden in full screen."""
        if self.app.full:
            self.app.show_note(self, lines)
        else:
            self.app.say(" ".join(lines))


class DarkScreen(Gtk.EventBox):
    """What stands in the place of a VM's display while the VM is off, starts or shuts down: a black screen, like a monitor without a signal. It
    has the size of the display, see Screens.picture_height(), so nothing else moves into that place and nothing moves when the VM starts."""

    def __init__(self, name, state, text, buttons):
        """state: a word or two, such as "Off". text: a line that says more, or "". buttons: what can be done now, in the middle."""
        super().__init__()                      # an event box, since a plain box draws no background in every theme
        self.get_style_context().add_class("dark-screen")
        inside = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=BETWEEN, margin=12, valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER)
        acts = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER, margin_top=6)
        for b in buttons:
            acts.pack_start(b, False, False, 0)
        for w in (label(name, "page-title"), label(state), *([label(text)] if text else [])):
            w.set_xalign(0.5)
            w.set_justify(Gtk.Justification.CENTER)
            inside.pack_start(w, False, False, 0)
        inside.pack_start(acts, False, False, 0)
        self.add(inside)


class VmDesk(Gtk.Box):
    """The display area of one VM. A row of buttons switches between its displays. What is not shown stays connected."""

    def __init__(self, app, uri, uuid):
        """The display area of one VM: the buttons for its displays, and the display. The displays stay open while another one is shown, so
        that switching is quick."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.app, self.uri, self.uuid, self.kind = app, uri, uuid, None
        self.watching = self.asking = self.missing = False
        self.asked = None, ""
        self.forget()
        self.head = Gtk.Box(margin=6, spacing=8, no_show_all=True)     # above the terminal, which has the page to itself
        self.pack_start(self.head, False, False, 0)
        # The top row: the displays, the terminal, and what belongs to the display that is open. One line at any width, see Screens.fit_top().
        self.bar = Gtk.Box(margin_start=4, margin_end=4, margin_top=4, spacing=4)
        self.bar.get_style_context().add_class("top-row")
        self.switch, self.top = Gtk.Box(), ScreenButtons(app, uri, uuid)
        self.switch.get_style_context().add_class("linked")
        self.bar.pack_start(self.switch, False, False, 0)
        self.bar.pack_start(self.top, False, False, 0)
        self.pack_start(self.bar, False, False, 0)
        self.stack = Gtk.Stack(hexpand=True, vexpand=True)
        self.stack.connect("notify::visible-child", lambda *_: (self.refresh(), self.dress()))
        self.pack_start(self.stack, True, True, 0)
        # Below the display are only things that are always there and always as high: the buttons Add Drivers, Add Deskflow, Put in a CD, Insert Deskflow CD,
        # Messages, Send Key and More, a row for the reports, and right under them the list of USB devices. What is to be said about the display is behind the button Messages,
        # because a text here would push the list down each time one comes. See say().
        self.note = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin_top=4, spacing=3, no_show_all=True)
        self.more = Gtk.MenuButton(label="More")
        # These never change their words or their place, whatever the VM runs and has. What is special about a VM is said after the click.
        self.adders = [button(ADD_DRIVERS, lambda: app.add_drivers(uri, uuid), tip="Puts Red Hat's newest virtio drivers into the VM"),
                       button(ADD_HELPER, lambda: app.add_helper(uri, uuid),
                              tip="Puts virtual-virtman's own helper into the VM, or a newer one. It does the work of Deskflow and brings the graphics card's picture")]
        low = Gtk.Box(spacing=4)
        low.get_style_context().add_class("top-row")        # its text gets smaller together with that of the top row
        for b in self.adders:
            low.pack_start(b, False, False, 0)
        low.pack_start(button(PUT_CD, lambda: app.put_in_cd(uri, uuid), tip="Puts a disc image or a real CD into the VM, or takes it out, also while the VM runs"), False, False, 0)
        # The way by hand for Add Deskflow, next to the other disc. For a VM on another computer, the disc is copied there, see Host.bring_ours().
        by_hand = button(HELPER_DISC, lambda: app.helper_disc(uri, uuid),
                         tip="Puts the disc with virtual-virtman's helper into the VM, to install it there yourself. For when Add Deskflow can't, for example with BitLocker")
        low.pack_start(by_hand, False, False, 0)
        low.pack_start(app.advice.door(), False, False, 0)      # all messages about this VM, on a page of its own
        low.pack_start(self.top.keys, False, False, 0)
        low.pack_end(self.more, False, False, 0)
        # Without this, the row would keep the window from getting narrow. fit_top() gives it a size at which nothing is cut short, as far as that is readable.
        for b in low.get_children():
            words = b.get_child() if isinstance(b.get_child(), Gtk.Label) else next((w for w in b.get_child().get_children() if isinstance(w, Gtk.Label)), None)
            if words:
                words.set_ellipsize(Pango.EllipsizeMode.END)
        self.usb = UsbPanel(app, uri, uuid)     # right below the buttons, with a heading and a line above it
        # A line of their own, because one more button in the line above would make its text smaller for everybody. See GpuPages.report_buttons()
        tell = Gtk.Box(spacing=4)
        tell.pack_start(app.volume_control(vm=(uri, uuid)), False, False, 0)        # first in that line, so right below the picture's buttons at the left edge, for every VM
        tell.get_style_context().add_class("top-row")
        for b in app.report_buttons(lambda: (uuid,), programs_report.gather):
            b.set_valign(Gtk.Align.CENTER)      # not as high as the slider is
            b.get_child().set_ellipsize(Pango.EllipsizeMode.END)        # as in the row above, and for the same reason
            tell.pack_start(b, False, False, 0)
        for w in (low, tell):                   # those lines go from edge to edge, so everything else keeps the distance by itself
            w.set_margin_start(6)
            w.set_margin_end(6)
        for w in (low, tell, self.usb):
            self.note.pack_start(w, False, True, 0)     # fills the height, see PageBox
            w.show_all()
        app.notes.pack_start(self.note, False, True, 0)
        self.connect("destroy", lambda _w: self.note.destroy())
        self.pages, self.buttons = {}, {}       # kind -> widget that is not a live screen, kind -> button

    def pick(self, kind):
        """Keep to this view from now on. None lets virtual-virtman choose again."""
        self.picked, kept = kind, self.app.cfg.setdefault("chosen_views", {})
        if kept.get(self.uuid) != kind:
            kept.pop(self.uuid, None)
            if kind:
                kept[self.uuid] = kind
            self.app.save()

    def ask_for(self, kind, state):
        """The person wants this view now. If it is off, its page stays open until the VM starts or stops."""
        self.asked = kind, state
        self.pick(kind)

    def dress(self):
        """Which lines are around the screen now."""
        # A terminal has the page to itself. Without one, because the VM is off, everything stays where it is with the other views.
        full, alone = bool(self.app.full), self.kind == "terminal" and not isinstance(self.stack.get_visible_child(), DarkScreen)
        self.head.set_visible(alone and not full)
        self.bar.set_visible(not alone and not full)
        # All VMs have this in the same place, and only the one that is open shows its own.
        self.note.set_visible(self.app.stack.get_visible_child() is self and not alone and not full)
        self.app.place_warnings()               # in a terminal, the line below it has that button

    def refresh(self):
        """Bring Send Key, Full screen and More in line with what is open now."""
        view = self.stack.get_visible_child()
        view = view if isinstance(view, ScreenView) else None
        self.top.follow(view)
        items = view.more_items() + [*view.extra] if view else []
        # The way by hand, for when Add Drivers fails. It is here for every VM, also while no display is open. The helper's disc has its own button.
        discs = [(DRIVER_DISC, lambda: self.app.driver_disc(self.uri, self.uuid)), None]
        # Everyday things whose pages are deep in Details or behind a right click. These only lead there.
        at = f"{self.uri}|{self.uuid}"
        daily = [("Notes", lambda: self.app.go(f"notes|{at}")), ("Backups", lambda: self.app.go(f"backups|{at}")), ("Snapshots", lambda: self.app.go(f"snapshots|{at}")), ("Share a folder with the VM", lambda: self.app.go(f"addhardware|{at}|filesystem")),
                 ("Start into BIOS setup", lambda: self.app.start_into_bios(self.uri, self.uuid)), ("Clone, move or delete", lambda: self.app.go(f"manage|{at}")), None]
        fill(self.more, [*items, *([None] if items else []), *daily, *discs,
                         ("Edit XML", lambda: self.app.pick_view(self, "xml")),
                         ("Turn displays on or off…", lambda: self.app.go(f"virtual|{self.uri}|{self.uuid}"))])

    said = "", ()                               # what there is to say about the display, and what can be done about it, see say()
    door = main = None                          # the VNC server for the main screen; and the connection to the VM that waits for a display
    seeking = False                             # whether such a connection is being made

    def drop_main(self):
        """Let go of the connection that waited for a display."""
        if self.main:
            self.main.close()
            self.main = None

    def shut_door(self):
        """End the VNC server for the main screen, because the VM is off."""
        if self.door:
            self.door.close()
            self.door = None

    def forget(self):
        """A VM that starts again is looked at afresh."""
        self.picked = self.app.cfg.get("chosen_views", {}).get(self.uuid)      # the view that the person chose, which then stays, also at the next start
        self.card_on = self.draws_virtual = self.no_helper = False
        self.silent = False                     # the helper has not answered for so long that the VM must be up without it
        self.beside_loan = False                # whether a monitor of this VM was lent at the last look, see LendPages.screens_beside_loans()
        self.tell_again = False                 # the same connection is needed once more, to tell the helper of that
        self.same_until = None                  # how long to wait for the helper to let the virtual screen repeat the card's picture
        self.repeats = False                    # it does now, so SPICE shows what the card shows
        self.refused = False                    # the helper said that it can't be done, so SPICE and QEMU Screen stay black or show an empty desktop
        self.extra = False                      # the desktop uses the virtual screen besides the card's, and nothing is about to change that
        self.main_aside = False                 # the VM's own main screen is the simulated one, see PicturePane.main_aside()
        self.known = {}                         # what Identify says about each screen, kept from Direct Access when that is closed
        self.drop_main()
        self.shut_door()
        self.vnc_why, self.vnc_waits = "", 5    # why the main screen is not there, and seconds to the next try
        self.rdp = self.trying_rdp = None       # (login, password) when Remote Desktop answers and may open by itself
        self.why = self.reason = self.inside_vm = self.held = ""

    def say(self, text, acts=(), first=False):
        """What there is to say about the display, and [(name, function)] for what can be done about it. It shows behind the button Messages, which lights up when the text is new. first: these
        are steps that the person has just asked for, so the line at the bottom of the window also says where they are."""
        new, self.said = text != self.said[0], (text, tuple(acts))
        if new and first:
            self.app.say(f"{text.splitlines()[0]} Everything about it is under {WARNINGS}, below the screen.")
        self.app.advice.news()

    def offer(self, kinds):
        """kinds: [(kind, text)]"""
        if [k for k, _ in kinds] == list(self.buttons) and all(self.buttons[k].get_label() == t for k, t in kinds):
            return
        for c in self.switch.get_children():
            c.destroy()
        self.buttons, first = {}, None
        for k, text in kinds:
            b = Gtk.RadioButton.new_with_label_from_widget(first, text)
            b.set_mode(False)                   # looks like a button
            b.connect("toggled", lambda b, k=k: b.get_active() and k != self.kind and self.app.pick_view(self, k))
            first = first or b
            self.buttons[k] = b
            self.switch.pack_start(b, False, False, 0)
        self.switch.show_all()

    def mark(self, kind):
        self.kind = kind
        self.dress()
        if kind in self.buttons:
            self.buttons[kind].set_active(True)

    def put_page(self, kind, page):
        """Show a page in place of a live display, for example one that offers to turn it on."""
        old = self.pages.pop(kind, None)
        self.pages[kind] = page
        self.stack.add(page)
        page.show_all()
        for fn in getattr(page, "after_show", []):
            fn()
        self.stack.set_visible_child(page)
        if old:
            old.destroy()


def after(stops, now, marked=None):
    """The other stops that are on, in the order to go through them: from the one after this one to the end of the list, and then from its beginning.
    stops: see Here.stops(). now: the page of the stop that shows, or of something that is no stop, such as a remote desktop. Gives [(page, name)].
    marked: the stop that is highlighted in the list. When another one shows, the person has chosen this one since, so the way begins with it."""
    pages = [page for page, _name, _on in stops]
    i = pages.index(marked) if marked in pages and marked != now else pages.index(now) + 1 if now in pages else 0
    return [(page, name) for page, name, on in stops[i:] + stops[:i] if on and page != now]


def nobody_words(stops):
    """What to say when there is no other stop, in two parts: that it is so, and who takes part. stops: those of the round, which has either VMs or the MeshCentral computers of a group."""
    if any(page.startswith("mesh|") for page, _name, _on in stops):
        return "No other computer to show", "Only computers of this group that are on, and that have the tick under Stops of the Next key, take part"
    return "No other VM to show", "Only VMs that are running take part"


def way_out(locked, old_helper, beyond=False, key="Scroll Lock"):
    """The lines that say how to leave full screen. locked: the mouse belongs to the VM alone. old_helper: the VM has one before the current one.
    Those have to find out where the VM's screens are by moving the pointer, so the mouse can be beside its place for a while.
    beyond: the mouse has gone on to a monitor of the VM's own card. If that one is off, nobody sees it there, so this says how to get it back.
    key: what gives the mouse back. Each kind of display has its own."""
    if beyond:
        return ["The mouse is on the VM's own monitor", "Back: over the same edge", "Or press Scroll Lock"]
    return ["Full screen", *(["F11: back to the window", f"{key} only gives the mouse back"] if locked else
                             ["F11: back to the window", "Or move the mouse to the middle of the top edge"]),
            *([f"Mouse off? The VM's helper is an older one, and {ADD_HELPER} helps"] if old_helper else [])]


def side_width(whole, middle):
    """How wide each side of the bar is, so that its middle part stands in the middle of the screen. Never less than nothing on a small screen."""
    return max(0, (whole - middle) // 2)


def near(x, spans):
    """Whether x lies in one of these [(from, to)]."""
    return any(a <= x <= b for a, b in spans)


class Drop:
    """Decides when the bar of full screen is out. It gets the time and where the pointer is, many times a second.

    Every change needs the pointer to stay for a moment. Without that, one look at the wrong time was enough to turn the bar round while it
    moved, above all when the mouse crossed to another monitor and touched the edge on its way.
    """
    CROSS = 0.25                                # seconds at an edge that leads to another monitor: longer than it takes to pass
    GONE = 0.35                                 # seconds away from the bar until it goes
    WAIT = 2.5                                  # seconds that it stays after the pointer went up through the edge
    REST = 0.8                                  # seconds beside the buttons until it goes. That is enough to cross from the middle to the screens

    def __init__(self, now, greet):
        """The bar starts out, and shows for so many seconds wherever the pointer is."""
        self.place, self.since = "", now
        self.greet(now, greet)

    def greet(self, now, seconds):
        """Come out without being called, to show something."""
        self.out, self.hold = True, now + seconds

    def call(self, now):
        """The pointer went up through the edge, on to the monitor above. Someone who throws the mouse at the top does that without wanting to, and
        never stays at the edge long enough. So the bar comes out, and waits for the pointer to come back."""
        self.out, self.hold = True, max(self.hold, now + self.WAIT)

    def look(self, now, place, crossing=False):
        """place: "edge" where the bar is called from, "bar" at its buttons, "beside" them, or "away". crossing: another monitor begins behind the edge."""
        if place != self.place:
            self.place, self.since = place, now
        stays = now - self.since
        if place == "edge" and stays >= (self.CROSS if crossing else 0):
            self.out = True
        elif place == "beside" and stays >= self.REST:      # also in the first seconds. The person wants what is under the bar
            self.out, self.hold = False, now
        elif place == "away" and stays >= self.GONE and now > self.hold:
            self.out = False
        return self.out


class FullScreenTab(Gtk.Window, full_screen.Upward):
    """A bar with angled ends across almost all of the top, which drops down when the pointer comes near the middle of the edge.

    It is a window of its own because RDP and Direct Access are drawn over normal widgets. For the mouse it is the only way out of full
    screen, so nothing in the VM may keep it from coming: it goes by where this computer's pointer is, and not by what the VM makes of that.

    No button ever moves, so that people can press Next VM again and again without looking for it. That is why the bar has three parts:
    the VM's name on the left, which is cut off when it is long, the same buttons for every VM in the middle, and on the right the VM's screens,
    whose number differs. Both sides are equally wide whatever they hold. One bar also serves for all VMs until full screen ends, because a
    new one would drop in again from the edge, away from the pointer.

    A wide bar lies over what the VM itself has at the top: its menus, and the buttons that close its windows. So only the middle of the edge
    calls it, and it goes when the pointer rests where it has no buttons, because the person then wants what is under it. The corners stay free.

    The window stands still at the top of its monitor, and the bar slides inside of it. If the window itself moved in from above, it would
    pass over a monitor that stands there, and the desktop would have to place it anew for each step, which looked jerky.
    """
    NEAR, STEP = 6, 40                          # pixels from the edge, milliseconds per check
    WIDER = 16                                  # the same where another monitor begins behind the edge, because nothing stops the pointer there
    OVER = 30                                   # pixels around the bar that still belong to it
    SLIDE = 180                                 # milliseconds
    GAP = 8                                     # pixels around and between the parts
    SHORT, SLANT = 48, 28                       # pixels that stay free at each end of the edge, and how much further in the lower corners are

    def __init__(self, app, view, greet=6):
        """The bar at the top in full screen. greet: for how many seconds it shows at first."""
        super().__init__(type=Gtk.WindowType.POPUP, transient_for=app)
        self.app = app
        self.get_style_context().add_class("full-tab")
        self.name = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, max_width_chars=1, hexpand=True)     # 1: a long name asks for no room
        self.keys = button("Ctrl+Alt+Delete", lambda: self.view.pane and self.view.pane.send(displays.KEYS["Ctrl+Alt+Delete"]))
        self.next = button(f"Next VM ({flip.ways(app.cfg)})", app.next_vm)
        self.middle = Gtk.Box(spacing=10)
        for b in (button("Back to normal window (F11)", app.normal_window, "suggested-action"),
                  self.next,
                  self.keys,
                  button("Identify", lambda: self.app.identify(self.view)),         # "More" is not to be seen in full screen
                  button("Screenshot", lambda: self.view.screenshot())):            # for every display. What can't be read from the VM is copied from the window
            self.middle.pack_start(b, False, False, 0)
        self.middle.pack_start(app.volume_in_bar(lambda: self.view), False, False, 0)
        self.report = app.debug_button(lambda: self.view.node)          # the title bar with the same button is away in full screen
        self.middle.pack_start(self.report, False, False, 0)
        self.which = Gtk.Box()
        self.which.get_style_context().add_class("linked")
        self.left, self.right = Gtk.Box(), Gtk.Box()
        self.left.pack_start(self.name, True, True, 6)
        self.right.pack_end(self.which, False, False, 0)
        self.box = Gtk.Box(margin=self.GAP, margin_start=self.GAP + self.SLANT, margin_end=self.GAP + self.SLANT, spacing=self.GAP)
        for part in (self.left, self.middle, self.right):
            self.box.pack_start(part, False, False, 0)
        self.slide = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN, valign=Gtk.Align.START)
        self.slide.add(self.box)
        self.add(self.slide)
        self.slide.show()
        self.screen_width = self.width = self.height = self.reach = 0
        self.last = None                        # where the pointer was at the last look
        self.pages = 0                          # how many looks in a row found a page and not a display
        self.drop = Drop(time.monotonic(), greet)
        self.set_app_paintable(True)            # draw() paints the ground, so that the ends can be angled
        visual = self.get_screen().get_rgba_visual()
        self.clear = bool(visual and self.get_screen().is_composited())
        if self.clear:
            self.set_visual(visual)             # what is not drawn is then clear and the edges are smooth
        self.slide.set_transition_duration(self.SLIDE if self.clear else 0)     # else the place that it slides over would be black
        self.connect("draw", self.wipe)
        self.box.connect("draw", self.draw_ground)
        self.connect("size-allocate", self.cut)
        self.follow(view, greet)
        self.timer = GLib.timeout_add(self.STEP, self.again)

    def follow(self, view, greet=2):
        """Serve this VM from now on, and stay out for a moment to show its name. Under the pointer the bar stays out in any case."""
        self.view, self.pressed = view, True    # F11 may still be down from the press that led here
        self.was_locked = None                  # whether the mouse belonged to the VM at the last look
        self.name.set_text(view.title)
        self.name.set_tooltip_text(view.title)
        self.next.set_tooltip_text("The next computer of its group in MeshCentral" if view.node.startswith("mesh|") else "The next VM that runs")
        self.drop.greet(time.monotonic(), greet)
        self.offer()
        if self.get_mapped():
            self.get_window().raise_()          # the new display may have come on top

    def offer(self):
        """What differs from VM to VM: its screens, to go from one to the other without leaving full screen, and whether it takes keys."""
        for c in self.which.get_children():
            c.destroy()
        pane, first = self.view.pane, None
        self.keys.set_sensitive(bool(pane and pane.can_send_keys))      # it stays in its place, or the buttons beside it would move
        # Short names, the same for every VM, so that this part is small however many screens there are. The tooltip has all of the name.
        for n, (i, name) in enumerate(self.view.screens() if hasattr(pane, "show_only") else ()):
            b = Gtk.RadioButton.new_with_label_from_widget(first, str(n) if n else "All")
            b.set_mode(False)                   # looks like a button
            b.set_tooltip_text(name)
            first = first or b
            b.set_active(i == pane.alone)
            b.connect("toggled", lambda b, i=i: b.get_active() and self.view.show_only(i))
            self.which.pack_start(b, False, False, 0)
        self.box.show_all()
        self.arrange(self.screen_width)

    def outline(self, cr, w, h):
        """The shape of the bar: full width at the edge of the screen, and angled ends below it."""
        cr.move_to(0, 0)
        cr.line_to(self.SLANT, h)
        cr.line_to(w - self.SLANT, h)
        cr.line_to(w, 0)

    @staticmethod
    def wipe(_w, cr):
        """Make all of the window clear, before the bar is drawn as far as it is out."""
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)
        return False

    def draw_ground(self, box, cr):
        """The theme's own background within that shape, with a line around it. GTK then draws the buttons on top. It belongs to the box and
        not to the window, so that it slides together with the buttons. The box is smaller than the bar, by its margin."""
        w, h = self.width, self.height
        cr.save()
        cr.reset_clip()
        cr.translate(-box.get_margin_start(), -box.get_margin_top())
        look = self.get_style_context()
        cr.save()
        self.outline(cr, w, h)
        cr.clip()
        Gtk.render_background(look, cr, 0, 0, w, h)
        cr.restore()
        line = look.get_color(look.get_state())
        cr.set_source_rgba(line.red, line.green, line.blue, 0.4)
        cr.set_line_width(2)                    # half of it is outside of the shape at the ends and at the bottom
        self.outline(cr, w, h)
        cr.stroke()
        cr.restore()
        return False

    def cut(self, _w, size):
        """Cut the angled ends off for the mouse, too: a click beside them is for the VM. Without a compositor, nothing would be clear, so
        the window itself then gets the shape."""
        if not self.get_window():
            return
        picture = cairo.ImageSurface(cairo.FORMAT_A1, size.width, size.height)
        cr = cairo.Context(picture)
        self.outline(cr, size.width, size.height)
        cr.fill()
        shape = Gdk.cairo_region_create_from_surface(picture)
        self.input_shape_combine_region(shape)
        self.shape_combine_region(None if self.get_screen().is_composited() else shape)

    def arrange(self, screen):
        """Lay the bar out for a screen of this width."""
        self.report.set_visible(screen_report.BUTTON)
        if 0 < screen < self.middle.get_preferred_width()[1] + 4 * self.GAP + 2 * self.SLANT:
            self.report.hide()                  # all the others are needed more
        middle = self.middle.get_preferred_width()[1]
        needed = middle + 4 * self.GAP + 2 * self.SLANT
        whole = max(0, screen - 2 * min(self.SHORT, side_width(screen, needed)))        # on a small screen the buttons matter more than free ends
        side = side_width(whole, needed)
        for part in (self.left, self.right):
            part.set_size_request(side, -1)
        self.screen_width, self.width, self.reach = screen, whole, middle // 2 + 60
        self.height = self.box.get_preferred_height()[1]
        if whole:
            self.set_size_request(whole, self.height)
            self.resize(whole, self.height)

    def away(self):
        """Go at once and not step by step, so that a screenshot does not show the bar. It comes back when the pointer goes to the edge again."""
        self.drop.out, self.drop.hold = False, 0
        self.hide()

    def again(self):
        """One check, and the next one in any case. GLib ends a timer whose function fails, and then the mouse would have no way out any more."""
        if self.app.full is not self:           # full screen is over, but closing this bar failed
            self.destroy()
            return False
        try:
            self.check()
        except Exception:                       # whatever it is, the next check can work
            if not self.failed:
                debug.log.exception("The bar of full screen")
            self.failed = True
        return True

    failed = False

    def check(self):
        """Runs many times a second: slide the bar out when the mouse is near the top middle, and in again when it leaves. The mouse is asked for
        its position, since the display gets all its events."""
        gdk = self.app.get_window()
        if gdk is None:
            return
        # A page can take the place of the display, for example when the VM turns off or its card's picture is set up. It belongs in the normal
        # window, with the menu around it. Next VM passes over such pages, so one look is not enough.
        self.pages = 0 if self.app.showing_screen() else self.pages + 1
        if self.pages * self.STEP > 1500:
            GLib.idle_add(self.app.normal_window, "a page without a display")
            self.pages = 0
            return
        if self.f11():
            ctrl = self.view.pane.key_down("Control_L") or self.view.pane.key_down("Control_R")
            GLib.idle_add(*((self.app.next_vm, flip.FIXED) if ctrl else (self.app.normal_window,)))     # FreeRDP had the keyboard
            return
        locked = getattr(self.view.pane, "locked", False)
        if locked and self.was_locked is False:     # from now on the pointer cannot come up here
            self.app.tell_way_out(self.view)
        if locked != self.was_locked:
            self.app.spread.tell_mouse()        # a game that holds the mouse must not lose it over an edge
        self.was_locked = locked
        _s, x, y = self.get_display().get_default_seat().get_pointer().get_position()
        _o, left, top = gdk.get_origin()
        if gdk.get_width() != self.screen_width:        # full screen has only now got its size, or the monitor changed
            self.arrange(gdk.get_width())
        mid = left + self.screen_width // 2
        # A pointer that moves is there for sure. So the bar can always be called, also should the X server's answer be wrong.
        before, self.last = self.last, (x, y)
        here = before not in (None, (x, y)) or self.pointer_here()
        # Another program's window can be in front, and then the bar would be in its way. But the desktop is not always right about which window
        # is the active one, so the pointer over our own window counts, too.
        if self.app.is_active() or self.get_mapped() or here and self.get_display().get_default_seat().get_pointer().get_window_at_position()[0]:
            crossing = self.monitor_above(mid, top)
            if crossing and self.went_up(before and (before[0] - mid, before[1] - top), (x - mid, y - top), here):
                self.drop.call(time.monotonic())
            place = self.place_of(x - mid, y - top, crossing) if here else "away"
            if crossing and place != "away" and y - top <= self.WIDER and self.app.mouse_away():
                place = "away"                  # it only seems to rest here: the mouse is on a VM's monitor above
            self.drop.look(time.monotonic(), place, crossing)
        if self.drop.out and not self.get_mapped():
            self.move(mid - self.width // 2, top)
            self.show()
            self.get_window().raise_()
        if self.drop.out != self.slide.get_reveal_child():
            self.slide.set_reveal_child(self.drop.out)
        elif not self.drop.out and self.get_mapped() and not self.slide.get_child_revealed():
            self.hide()                         # it has slid in, and a window that is clear would still take the clicks

    def place_of(self, x, y, crossing):
        """Where the pointer is, for Drop. x: from the middle of the screen. y: from its upper edge."""
        out, half = self.drop.out, self.width // 2
        if 0 <= y <= (self.WIDER if crossing else self.NEAR) and abs(x) <= self.reach:
            return "bar" if out else "edge"
        if not out or not -self.OVER <= y <= self.height + self.OVER or abs(x) > half + self.OVER:
            return "away"
        # The buttons in the middle, and from the VM's screens on the right to the end of the bar.
        choices = self.which.get_preferred_width()[1] if self.which.get_children() else 0
        buttons = [(-self.reach, self.reach)] + ([(half - self.SLANT - self.GAP - choices - self.OVER, half + self.OVER)] if choices else [])
        return "bar" if near(x, buttons) else "beside"

    def monitor_above(self, x, top):
        """Whether another monitor begins right above this place, so that the pointer can go on there: one of this computer's, or one of a VM's on the desk."""
        return self.app.desk_above(x, top - 1) or on_a_monitor(self.get_display(), x, top - 1)

    def f11(self):
        """FreeRDP takes the whole keyboard, so ask the X server whether F11 is down."""
        pane = self.view.pane
        if not isinstance(pane, displays.EmbedPane) or not pane.x or not self.app.is_active() and not pane.has_keyboard():
            return False
        before, self.pressed = self.pressed, pane.key_down("F11")
        return self.pressed and not before

    def close_tab(self):
        GLib.source_remove(self.timer)
        self.destroy()                          # before the connection is closed, which fails when the X server has ended it already
        self.stop_asking()


class Screens:
    """The display part of the main window."""
    full = None                                 # the tab, while full screen
    last_state = None
    top_size = None                             # the size of the text in the top row, see fit_top()

    def save(self):
        core.save_config(self.cfg)

    def picture_height(self, width):
        """How high the page is while a display is open: the display and the buttons around it. The same for the dark screen of a VM that is off,
        and while a display connects. None when the page takes all there is: without a display, in a terminal, and in full screen.

        The display always gets the area of a 1920 x 1080 screen for the width of the page, whatever resolution the VM has. The picture is
        scaled into it. So nothing in the window moves when a VM starts, changes its resolution, or when another VM is chosen."""
        view = self.visible_view()
        dark = isinstance(view, DarkScreen)
        if self.full or not dark and (not isinstance(view, ScreenView) or view.node.startswith(("terminalview|", "meshterm|"))):
            return None
        high, w = math.ceil(width * 1080 / 1920), view if dark else view.slot if view.away else view.pane or view.slot
        while w is not self.stack:              # outwards up to the page, adding what is beside it in each box
            w, inner = w.get_parent(), w
            if w is None:
                return None
            if isinstance(w, Gtk.Box) and w.get_orientation() == Gtk.Orientation.VERTICAL:
                high += sum(c.get_preferred_height_for_width(width)[1] for c in w.get_children() if c is not inner and c.get_visible())
        return high

    def words_below(self, width):
        """The height that must stay in sight below the open display: its buttons, and the list of USB devices with a few lines, or only its heading while it is folded. 0 when there is
        nothing like that. It is the same for every VM and in every state, so neither the picture nor the list moves when something happens."""
        desk = self.stack.get_visible_child()
        if self.session_strip and self.session_strip.get_visible():     # the buttons and the programs below a Mesh computer's screen
            return self.session_strip.get_preferred_height_for_width(width)[1]
        if isinstance(desk, VmDesk) and desk.note.get_visible():
            rows = [w for w in desk.note.get_children() if w is not desk.usb and w.get_visible()]
            return desk.note.get_margin_top() + sum(w.get_preferred_height_for_width(width - 12)[1] + desk.note.get_spacing() for w in rows) + desk.usb.least()
        return self.here_usb.least() if self.here_usb and self.here_usb.get_visible() else 0       # this computer's own screen has its buttons itself

    def fit_top(self, room):
        """Make the text of the rows above and below a display as large as fits on one line of this width: the size of all other text, or smaller
        when it must. Only below a readable size the page asks for more width."""
        desk = next((d for d in self.desks.values() if d.buttons), None)
        if not desk:
            return
        size = self.points()
        # Beside the words there are the edges of each button, 5 + 1 on both sides, the gaps and the margins, and in the top row an arrow.
        def largest(words, more):
            """The size of the text at which a row with these words fits. more: pixels beside the words and the edges of their buttons."""
            layout = self.create_pango_layout("".join(words))
            layout.set_font_description(Pango.FontDescription(f"{self.family} {self.points():.1f}"))
            return self.points() * (room - len(words) * 12 - more) / layout.get_pixel_size()[0]
        least = min(self.list_points(), self.points())      # never smaller than the lists. What does not fit then goes to a second line
        size = max(min(size, largest((ADD_DRIVERS, ADD_HELPER, PUT_CD, HELPER_DISC, WIDEST, SEND_KEY, "More"), 6 * 4 + 2 * 6 + 8)), least)
        top, edges = [*(b.get_label() for b in desk.buttons.values()), "Full screen"], 10 + 14 + 4 + 2 * 4 + 8 + 6
        # Where the button Monitors would make all text smaller or the row too long, it has a picture in place of its word
        narrow = largest([*top, "Monitors"], edges) < size
        for d in self.desks.values():
            d.top.monitors.narrow(narrow)
        size = min(size, largest(top, edges + 16 + 12) if narrow else size)       # 16: the picture, 12: the edges of its button
        size = round(max(size, least), 1)
        if size != self.top_size:
            self.top_size = size
            self.top_css.load_from_data(f".top-row button {{ font-size: {size}pt; padding: 2px 5px; min-width: 0; }}".encode())

    def visible_view(self):
        """What the display area shows: a live screen, or a page."""
        w = self.stack.get_visible_child()
        return w.stack.get_visible_child() if isinstance(w, VmDesk) else w

    def showing_screen(self):
        return isinstance(self.visible_view(), ScreenView)

    def typing_in_vm(self):
        """Whether the keys that are pressed now go to a VM."""
        w = self.get_focus()
        return bool(w and (isinstance(w, Pane) or w.get_ancestor(Pane)))

    def covers_all(self):
        """Whether this window is in full screen: by virtual-virtman's own account, or by the desktop's. The two can differ, because a desktop can make
        any window full screen, and because leaving can fail halfway. F11 has to lead out in either case."""
        gdk = self.get_window()
        return bool(self.full or gdk and gdk.get_state() & Gdk.WindowState.FULLSCREEN)

    def toggle_fullscreen(self, why="the button"):
        """Full screen shows the VM's display and nothing else: the screen that was picked, or all of them. The normal window then goes on with the same.
        why: who asked for it, for the log."""
        view = self.visible_view()
        if self.covers_all():                   # first and by itself, so that the way out never depends on anything else
            self.leave_full(why)
        elif isinstance(view, ScreenView):
            debug.log.info("Full screen on or off, asked for by %s, on the page %s", why, self.current)
            if self.spread.enter(view):         # placement.py decides what it does and where
                self.fill(view)

    def fill(self, view):
        """What belongs to full screen besides the size of the window: the bar at the top, and nothing else around the display."""
        self.full = FullScreenTab(self, view)
        GLib.timeout_add(400, lambda: self.full and self.tell_way_out(self.full.view))      # the desktop needs a moment to enlarge the window
        self.dress_full(view)

    def adopt(self):
        """The desktop put the window in full screen, and not virtual-virtman, for example with a key of its own or an extension that remembers windows.
        The title bar is gone then, and without the bar at the top there would be no way out for the mouse. A VM's display gets that bar, as if
        its button had been pressed. A page belongs in the normal window, with the menu around it."""
        gdk = self.get_window()
        if self.full or self.parting or not gdk or not gdk.get_state() & Gdk.WindowState.FULLSCREEN:
            return False
        if time.monotonic() - self.left_at < 1.5:       # just left, and is_out() may still bring it back to normal. Look again in a moment
            return True
        view = self.visible_view()
        if isinstance(view, ScreenView):
            debug.log.info("Full screen was turned on by the desktop. It gets the bar at the top. Page: %s", self.current)
            self.fill(view)
        elif self.sound_page():                 # the sound graph has a full screen of its own, see sound_full()
            self.sound_bare(True)
        else:
            self.leave_full("a page without a display, after the desktop turned it on")
        return False

    def leave_full(self, why):
        """Back to the normal window, whatever shows and whatever goes wrong on the way. Someone who can't get out has no menu, no title bar and
        no other window, so no step here may keep the next ones from happening. why: who asked for it, for the log."""
        debug.log.info("Full screen ends, asked for by %s, on the page %s", why, self.current)
        tab, self.full = self.full, None

        def let_go():
            """Free the mouse from every display, not only from the one that shows. A page may have taken the place of the one that has it.
            The one that shows and the one of the bar are named as well, so that none is missed that is no longer, or not yet, in the list."""
            for p in {*self.panes.values(), self.visible_view(), tab and tab.view}:
                pane = getattr(p, "pane", None)
                if pane:
                    pane.free_mouse()
        for step in (self.unfullscreen, let_go, tab.close_tab if tab else None, lambda: self.dress_full(self.visible_view())):
            try:
                if step:
                    step()
            except Exception:
                debug.log.exception("Leaving full screen")
        self.left_at = time.monotonic()
        GLib.timeout_add(300, self.come_home, "full screen ended")      # it can have been on another monitor, see Spread.enter()
        GLib.timeout_add(1000, self.is_out)
        GLib.timeout_add(1300, self.come_home, "full screen ended a moment ago")       # for a desktop that takes longer

    left_at = -10.0                             # when full screen was last left

    def is_out(self):
        """A second later: did the desktop do it? A window as large as the monitor can be taken for a full screen one by some desktops, and
        then it stays one. So it is made smaller, which also brings its edges and its title bar back."""
        gdk = self.get_window()
        if self.full or not gdk or not gdk.get_state() & Gdk.WindowState.FULLSCREEN:
            return False
        debug.log.warning("The desktop kept the window in full screen, so it is made smaller. Its size: %s", tuple(self.get_size()))
        self.unmaximize()
        self.unfullscreen()
        g = self.get_display().get_monitor_at_window(gdk).get_geometry()
        self.resize(g.width * 3 // 4, g.height * 3 // 4)
        return False

    def dress_full(self, view):
        """Show or hide everything around the display, as full screen or the normal window needs it. Also after another VM came on the screen,
        because its display may have been made just now, with all its rows."""
        c = self.get_style_context()            # around the picture it is black in full screen only
        (c.add_class if self.full else c.remove_class)("vm-full")
        self.frame.bare(bool(self.full))
        if in_vm.SHOWN_IN:                      # no desktop is there that would take the title bar away
            self.bar.set_visible(not self.full)
        for w in (self.side, self.status):
            w.set_visible(not self.full and (w is not self.side or self.menu_toggle.get_active() and any(self.shows())))
        for p in self.panes.values():
            for w in p.rows:
                w.set_visible(not self.full)
        for d in self.desks.values():
            d.dress()
        if self.session_strip:
            self.session_strip.set_visible(not self.full)
        if self.sound_page():
            self.sound_bare(False)
        self.place_warnings()
        self.fit_around()
        self.spread.follow(view if self.full and isinstance(view, ScreenView) else None)
        if isinstance(view, ScreenView) and view.pane:
            view.pane.grab()
            for wait in (2, 6):
                GLib.timeout_add_seconds(wait, lambda: self.mend_black(view) and False)
        self.redraw_soon()

    flipped = -10.0                             # when next_vm() was last done

    def next_vm(self, asked="the button", at=None, monitor=None):
        """Go to the next stop, once for each press, see next_stop(). monitor: the one whose window got the key, when that isn't the main window.

        With RDP, the window, the bar and flip.RdpWatch can each see the same press of the key, one after the other. What one of them saw can wait
        until the VM shows, and that can take longer than the press. So the time counts from when this is done. It once counted from the beginning,
        and then a slow VM made two of one press: with two stops, the key seemed to do nothing."""
        if time.monotonic() - self.flipped < 0.3:
            return
        try:
            spot, owners = self.round_at(monitor, at) or (None, None)
            if owners is None or self.full and spot == self.spread.main_monitor():
                self.next_stop(asked, at, owners and self.round_stops(spot, owners, HERE if at == HERE else self.stop_of(self.full.view.node))[0])
            else:
                self.round_on(asked, spot, owners, monitor, at)
        finally:
            self.flipped = time.monotonic()

    def next_stop(self, asked, at, stops=None):
        """Put the next running VM on the screen, in the order of the lists and from the last one to the first again. Full screen stays full screen, and
        the window stays a window. asked: what the person used, for the log.
        stops: those that take part, when some are left out, see rounds.py.
        at: where the way goes on from, when that is not the screen that shows. This computer is one of the stops, too, see here.py.

        Not every running VM has a display that can open by itself: SPICE and VNC may be off, or Remote Desktop waits for a password. Such a VM
        has only a page to show. In full screen there is no room for a page, and in the window a click with the wheel leads on only from a screen. So
        it is passed over and named."""
        old, here = self.full.view if self.full else self.visible_view(), self.current
        old = old if isinstance(old, ScreenView) else None      # in the window, a page can be open. The way then starts with the VM that has the highlight in the list
        back = at == HERE                       # from the desktop, for which the window had got out of the way
        at = at or (self.stop_of(old.node) if old else "")
        debug.log.info("Next VM, asked for by %s, from %s. Highlighted: %s", asked, at or "a page", self.marked_stop())
        place = None if stops or back else self.mesh_place_now()
        if place is not None:                   # the person is in MeshCentral, whose computers have a round of their own in each group
            if len(place) < 2:
                self.say("Open a group of computers first. The key for the next one goes round within a group")
                return
            stops = self.group_stops(place)
        stops = stops or self.stops()
        if old and getattr(old.pane, "locked", False):
            old.pane.lock(False)                # or the mouse would stay with the VM that is no longer shown
        self.unlabel()
        passed = []
        for page, name in after(stops, at, self.marked_stop()):
            if page == HERE and (self.full or in_vm.SHOWN_IN):      # the picture would show itself without end, and nothing else, so the real desktop comes
                if passed:
                    self.go(here)               # so that the window shows this again when the person brings it back by hand
                self.to_desktop()
                self.mark_stop(HERE)
                return
            self.go("desk" if page == HERE else page)
            view = self.visible_view()
            if isinstance(view, ScreenView) and (back or view is not old):      # from the desktop, the VM that the window still shows can be the next one
                break
            passed.append(name)
        else:
            if passed:
                self.go(here)                   # back to where the person was
            view = old if passed and not back else None
        if back:
            self.come_back()
        self.after_flip(view, old, stops, passed, back)

    def after_flip(self, view, old, stops, passed, back):
        """The second half of next_vm(). view: what shows now, None when nothing was tried. passed: the names of the VMs that were passed over.
        back: whether the way began on the desktop, so that the same VM as before is a new one, too."""
        skipped = [f"No screen to show: {', '.join(passed)}"] if passed else []
        nobody, who = nobody_words(stops)
        if not self.full:                       # the window shows which VM it is, so one line below is enough
            none = view is None or view is old and not back
            self.say(". ".join(([nobody] if none else [f"Now on the screen: {view.title}"]) + (skipped or [who] * none)))
            if not none and view.pane:
                view.pane.grab()                # the keys go to the VM that shows, as after a click on it
            return
        if view is None or view is old and not back:
            if view:
                self.dress_full(view)
            self.show_note(old, [nobody] + (skipped or [who]), self.full.height)
            return
        self.full.follow(view)                  # the same bar, so that Next VM stays under the pointer
        self.dress_full(view)
        on = [page for page, _name, on in stops if on]
        lines = [f"{on.index(self.stop_of(view.node)) + 1} of {len(on)}", f"{flip.ways(self.cfg)}: next {'computer' if view.node.startswith('mesh|') else 'VM'}", "F11: back to the window", *skipped]
        # In the upper left corner, where it covers the least of the VM. The bar comes out at the top at the same time, so the note stands below it.
        # Its display may only now be opening, and needs a moment before a label can lie on it.
        GLib.timeout_add(400, lambda: self.full and self.full.view is view and self.show_note(view, lines, self.full.height) and False)

    def mend_black(self, view):
        """A SPICE screen can stay black after it changed its size, but for the places where something moves. Compare it with what QEMU
        has on the VM's screen, and connect again when only this window is black."""
        pane, (kind, uri, uuid) = view.pane, (view.node.split("|") + ["", ""])[:3]
        if kind != "spiceview" or not isinstance(pane, displays.SpicePane) or pane.ended or not pane.display or uri not in self.hosts:
            return
        if view is not self.visible_view():     # another VM came on the screen meanwhile, and what is not shown cannot be compared
            return
        sent, glass = displays.darkness(pane.screenshot()), displays.darkness(pane.on_glass())
        if max(sent or 0, glass or 0) < 0.6:
            return

        def got(data):
            real = displays.darkness(decoded(data))
            debug.log.info("SPICE looks black: %s of what was sent, %s of what shows, %s of the VM's screen. Size %s, window %s x %s, full screen %s",
                           sent, glass, real, pane.mode, pane.get_allocated_width(), pane.get_allocated_height(), bool(self.full))
            if view.pane is not pane or pane.ended or real is None:
                return
            if max(sent or 0, glass or 0) - real > 0.3:
                debug.log.info("Connecting SPICE again, so that the whole picture is sent")
                view.start()
            elif pane.mode == displays.GUEST and self.full:     # the VM itself did not draw all of it in the new size
                debug.log.info("The VM did not draw its whole screen in the new size. It keeps its own size now.")
                pane.set_mode(displays.FIT)
                self.say("The VM did not redraw its screen in the new size. It is scaled to fit now.")
        self.bg(lambda: self.hosts[uri].picture(uuid), got, failed=lambda e: debug.log.info("The VM's screen cannot be read: %s", e))

    def window_changed(self, _w, e):
        """The desktop took full screen away, or gave the window another state, for example when another window came on top.

        It then gets full screen back, once. A second time shortly after is a person who wants to get out with the desktop's own keys, so that has
        to work, too."""
        S = Gdk.WindowState
        if e.changed_mask & (S.FULLSCREEN | S.MAXIMIZED):       # also when nobody here asked for it, which the line then shows
            debug.log.info("The desktop says: the window is %s. virtual-virtman's own full screen is %s. Page: %s",
                           " and ".join([n for n, bit in (("in full screen", S.FULLSCREEN), ("maximized", S.MAXIMIZED)) if e.new_window_state & bit]) or "normal",
                           "on" if self.full else "off", self.current)
        if e.changed_mask & e.new_window_state & S.FULLSCREEN and not self.full and self.settled:       # at the start, see unasked() in look.py
            GLib.timeout_add(300, self.adopt)
        if e.changed_mask & S.FULLSCREEN and self.full and not e.new_window_state & S.FULLSCREEN:
            if time.monotonic() - self.refilled > 60:       # long enough for a person to find those keys and press them again
                self.refilled = time.monotonic()
                GLib.timeout_add(200, lambda: self.full and self.fullscreen() and False)
            else:
                GLib.idle_add(self.normal_window, "the desktop")
        self.redraw_soon()
        return False

    refilled = -10.0

    def tell_way_out(self, view):
        """Say for a few seconds how to leave full screen, each time that it starts. The same for every VM and every display."""
        try:
            old = view.node.startswith("gpuview|") and self.old_helper(*view.node.split("|")[1:3])
        except (core.libvirt.libvirtError, KeyError):   # a VM that does not answer is no reason to keep the way out secret
            old = False
        self.show_note(view, way_out(getattr(view.pane, "locked", False), old, getattr(view.pane, "beyond", False), getattr(view.pane, "free_key", "Scroll Lock")))

    def redraw_soon(self, *_):
        """Draw the whole screen again now and after the desktop's animation. Drivers can lose parts of it on the way."""
        def draw():
            view = self.visible_view()
            if isinstance(view, ScreenView) and view.pane:
                view.pane.redraw()
            return False
        for ms in (0, 150, 500, 1500):
            GLib.timeout_add(ms, draw)

    def normal_window(self, why="the bar"):
        """Leave full screen for the normal window with its menu. why: who asked for it, for the log."""
        self.menu_toggle.set_active(True)
        if self.covers_all():
            self.leave_full(why)

    def show_view(self, node, title, make, extra=(), desk=None):
        """Show a display, and open it when it is not open yet. desk: the VM's display area, None for a remote desktop."""
        view = self.panes.get(node)
        place = desk.stack if desk else self.stack
        fresh = view is None
        if fresh:
            view = self.panes[node] = ScreenView(self, node, title, make, extra, desk)
            place.add(view)
            view.show_all()
        place.set_visible_child(view)
        if desk:
            self.stack.set_visible_child(desk)
        if not desk:                            # a remote desktop. For a VM's display, _open_screen() does this
            self.timers.append(GLib.timeout_add(300, self.fit_around))
        # QEMU Screen also opens anew when it ended out of sight: the VM went off and on again meanwhile, and needs nothing but a new picture
        if fresh or not view.pane and node.startswith(f"{STRAIGHT}view|"):
            view.start()
        elif view.pane:
            self.give_keys(view.pane)
        return view

    # -- a VM's own screen ----------------------------------------------

    def vm_state_seen(self, node, uri, v):
        """Open or close the screen as the VM turns on and off."""
        key = (node, v["state"] in ("running", "paused"), v["state"])
        before, self.last_state = self.last_state, key
        if not key[1] and v["state"] != "starting":
            if f"{uri}|{v['uuid']}" in self.desks:
                self.desks[f"{uri}|{v['uuid']}"].drop_main()
                self.desks[f"{uri}|{v['uuid']}"].shut_door()
            for n in [n for n in self.panes if n.endswith(f"|{uri}|{v['uuid']}")]:
                if self.full and self.visible_view() is self.panes[n]:
                    self.leave_full("the VM, which is off")
                self.panes[n].shut()
        # also on the way between off and on: a start can take a minute, and until then the page went on offering Run
        if before and before[0] == node and before[2] != key[2] and (not (before[1] and key[1]) and node.split("|")[0] in ("vm", "screen", "terminal") or node.startswith("power|")):
            to = f"screen|{uri}|{v['uuid']}" if key[1] and not before[1] and not node.startswith("screen|") else node
            GLib.idle_add(lambda: self.current == node and self.go(to) and False)

    def dark_screen(self, uri, v, missing):
        """The screen of a VM that isn't on. missing: the display of the virtual screen, when the person chose that and the VM will not have it at the next start."""
        state, text = {"starting": ("Starting", "The screen opens here by itself. With a graphics card or a lot of memory that can take a minute."),
                       "shut off": ("Off", "")}.get(v["state"], (core.shown(v["state"]).capitalize(), ""))
        buttons = self.power_buttons(uri, v)
        if v["state"] in ("shut off", "crashed", "no state"):
            buttons[0].set_label("Start")
            if missing:
                straight = missing == STRAIGHT      # not a thing to turn on: QEMU shows every virtual screen, and this VM has none
                if straight:
                    text = "QEMU has no picture of this VM. " + no_picture(self.vm_gpus(uri, v["uuid"]))
                else:
                    text = f"{NAMES[missing]} is turned off for this VM."
                buttons.append(button(ADD_SCREEN if straight else f"Turn on {NAMES[missing]}…", lambda: self.turn_server(uri, v["uuid"], missing, True, self.vm_gpus(uri, v["uuid"]), f"view|{uri}|{v['uuid']}|{missing}")))
        return DarkScreen(v["name"], state, text, buttons)

    def page_screen(self, uri, uuid, kind=None):
        """The VM's display area, with the view that was open last or the given one."""
        v = self.vm(uri, uuid)
        desk = self.desk_of(uri, uuid)
        ready = uri == gpu.URI and bool(self.gpu_plans().get(uuid, {}).get("window")) and not in_vm.SHOWN_IN
        if ready:
            self.ahead.library(ahead.DRAWING)   # Direct Access draws with it, and is one click away
        found, types, later = self.servers_of(uri, uuid)
        # The same for every VM, also what is turned off: then its page offers to turn it on.
        kinds = ([("gpu", "Direct Access")] if uri == gpu.URI else []) + [(STRAIGHT, NAMES[STRAIGHT]), ("rdp", "RDP"), ("spice", "SPICE"), ("vnc", "VNC")]
        kinds += [("console", "VM screen")] if "rdp" in found and not any(k in SERVERS for k in types) else []       # libvirt's own RDP server, which is rare
        kinds += [("terminal", "Terminal")]
        desk.show_all()
        desk.offer(kinds)
        on, cards = v["state"] in ("running", "paused"), self.vm_gpus(uri, uuid)
        if not on:
            desk.forget()
        if kind and kind != "terminal":
            desk.pick(kind)
        asked = desk.asked == (desk.picked, v["state"])
        from_inside = on and self.sends_main(uri, uuid)         # then VNC works without the simulated screen, too
        if from_inside and "vnc" in types:
            self.main_door(uri, uuid)           # so that any other VNC viewer finds it, too
        if desk.picked in (*EVERY_VIRTUAL, "console") and not (desk.picked == "vnc" and from_inside) and desk.picked not in (types if on else later) and not asked:
            desk.picked = None                  # it is off now. When it is on again, it is the choice again
        kind = kind if kind == "terminal" else desk.picked or self.first_view(uri, uuid, desk, cards, ready, on, types)
        if kind == "console" and "rdp" not in found:
            kind = SERVERS[0]                   # nothing is on, and the page says so
        desk.missing = kind in EVERY_VIRTUAL and kind not in (types if on else later) and not (kind == "vnc" and from_inside)
        desk.mark(kind)
        debug.log.debug("Screen of %s: shows %s, %s", v["name"], kind, "chosen by the person" if desk.picked == kind else "chosen by virtual-virtman")
        node = f"{kind}view|{uri}|{uuid}"
        own = on and in_vm.SHOWN_IN == uuid and not self.own_shown and kind != "terminal"
        if on:
            self.share_spice(uri, uuid, desk, kind, ready)
        if own:
            desk.put_page("own", self.page_own_vm(uri, uuid))
        elif not on:
            desk.put_page("off", self.dark_screen(uri, v, kind if desk.missing else ""))
        elif desk.missing:
            desk.put_page(kind, self.page_server_off(uri, uuid, kind, kind in later, bool(types)))
        elif kind == "gpu" and not ready:
            desk.put_page("gpu", self.page_gpu_elsewhere(uri, uuid) if in_vm.SHOWN_IN else self.page_picture(uri, uuid))
        elif kind == "rdp" and desk.rdp and node not in self.panes:
            self.open_remote(node, v["name"], "rdp", dict(desk.rdp[0], password=desk.rdp[1]), back=lambda: self.go(f"virtual|{uri}|{uuid}"), desk=desk)
        elif kind == "rdp" and node not in self.panes:
            desk.put_page("rdp", self.rdp_page(uri, uuid))
        elif kind == "terminal":
            self.show_terminal(uri, uuid, desk, v["name"])
        else:
            self.show_view(node, v["name"], lambda on_end, mode: self.open_console(uri, uuid, kind, on_end, mode), desk=desk)
        self.desk_note(uri, uuid, desk, kind, cards, ready)
        if on and ready and kind in ("gpu", *EVERY_VIRTUAL):
            self.watch_card(uri, uuid, desk)
        # In a VM's own virtual-virtman, Remote Desktop never opens by itself: in Windows it locks the VM's monitors, and somebody may sit there.
        # Nor does it take the place of a picture that comes straight from QEMU, which is as fast.
        if on and (kind in (*SERVERS, "console", "rdp") or desk.picked == "rdp") and (desk.picked == "rdp" or not in_vm.SHOWN_IN):
            self.watch_rdp(uri, uuid, desk)
        self.stack.set_visible_child(desk)
        # The advice stays as wide as the picture. A timer looks after that, because the picture changes for many reasons that nothing
        # announces: the VM's resolution, the size of the window, or which of its screens is shown. It ends when another page opens.
        self.timers.append(GLib.timeout_add(300, self.fit_around))
        GLib.idle_add(lambda: desk.usb.look() and False)        # once the page is there. Then again and again, because devices come and go
        self.every(3, desk.usb.look)
        if kind != "terminal":
            self._mark_quietly(f"view|{uri}|{uuid}|{kind}")

    def choose_view(self, uri, uuid, kind):
        """A display was chosen in the menu. Returns the page to open."""
        v = self.vm(uri, uuid)
        if v:
            self.desk_of(uri, uuid).ask_for(kind or None, v["state"])       # None: virtual-virtman chooses
        return f"screen|{uri}|{uuid}"

    def servers_of(self, uri, uuid):
        """(every kind of graphics that the VM has now, the displays that show its virtual screen now, and those that do from the next start). QEMU itself always does when there is one."""
        h = self.hosts[uri]
        try:
            now, then, _name = self.virtual_state(uri, uuid)
            found, next_ = {g[0] for g in h.graphics(uuid)}, {g.get("type") for g in h.xml(uuid).findall("devices/graphics")}
        except core.libvirt.libvirtError:
            return set(), [], []
        # Without the emulated chip, SPICE only carries sound and the clipboard.
        return found, *([*(k for k in SERVERS if k in there), STRAIGHT] if state == "on" else [] for there, state in ((found, now), (next_, then)))

    def desk_of(self, uri, uuid):
        """The display area of a VM. It is made once and kept."""
        name = f"{uri}|{uuid}"
        if name not in self.desks:
            self.desks[name] = VmDesk(self, uri, uuid)
            self.stack.add(self.desks[name])
        return self.desks[name]

    def watch_rdp(self, uri, uuid, desk):
        """Remote Desktop answers only when the VM's system is up. Then it takes the place of the slower screens, if its password is known."""
        saved = self.cfg.get("rdp", {}).get(uuid)
        if desk.trying_rdp or desk.rdp or not saved or not saved.get("remember"):
            return
        desk.trying_rdp = True
        host = self.hosts[uri]

        def look():
            password = keep_secret.find(uuid)
            for ip in dict.fromkeys([saved["host"], *host.addresses(uuid)]) if password else ():
                try:
                    socket.create_connection((ip, saved["port"]), 2).close()
                    return dict(saved, host=ip), password
                except OSError:
                    pass
            return password and ()

        def got(found):
            v = self.vm(uri, uuid)
            here = self.current == f"screen|{uri}|{uuid}"
            if found:
                desk.trying_rdp, desk.rdp = None, found
                if here and (desk.kind == "rdp" or not desk.picked and desk.kind in (*SERVERS, "console")):
                    debug.log.info("Remote Desktop of %s answers", v and v["name"])
                    self.go(self.current)
            elif found is None or not v or v["state"] not in ("running", "paused") or desk.picked not in (None, "rdp"):
                desk.trying_rdp = None
            else:
                GLib.timeout_add_seconds(5, lambda: self.bg(look, got, failed=lambda _e: setattr(desk, "trying_rdp", None)) and False)
        self.bg(look, got, failed=lambda _e: setattr(desk, "trying_rdp", None))

    def share_spice(self, uri, uuid, desk, kind, ready):
        """SPICE serves one window at a time: its own screen, or the sound beside the card's picture, QEMU's or VNC."""
        at = f"{uri}|{uuid}"
        if kind not in ("gpu", *EVERY_VIRTUAL) or kind == "gpu" and not ready:
            return
        for k in ("gpu", STRAIGHT, "vnc"):
            view = self.panes.get(f"{k}view|{at}")
            if k != kind and view and hasattr(view.pane, "talk"):
                view.pane.talk(False)
        if kind != "spice" and f"spiceview|{at}" in self.panes:
            self.panes[f"spiceview|{at}"].shut()
        mine = self.panes.get(f"{kind}view|{at}")
        if mine and hasattr(mine.pane, "talk"):
            mine.pane.talk(True)
        # It is opened once more when the helper has to hear that a monitor of the VM was lent, see LendPages.screens_beside_loans().
        # The card's picture waits behind this screen. Without a choice it takes over as soon as it comes. When SPICE or VNC was chosen, that
        # stays, but the person still has to learn that the desktop is elsewhere: the virtual screen can stand still at the boot picture.
        if kind != "gpu" and ready and not (desk.picked and desk.card_on and not desk.tell_again) and f"gpuview|{at}" not in self.panes:
            self.show_view(f"gpuview|{at}", self.vm(uri, uuid)["name"], lambda on_end, mode: self.open_console(uri, uuid, "gpu", on_end, mode), desk=desk)
        desk.tell_again = False

    def pick_view(self, desk, kind):
        """A button above the display was pressed. The XML and the terminal have pages of their own."""
        if kind == "xml":
            self.go(f"xml|{desk.uri}|{desk.uuid}")
            return
        if kind == "terminal":                  # a page of its own
            self.go(f"terminal|{desk.uri}|{desk.uuid}")
            return
        self.go(f"view|{desk.uri}|{desk.uuid}|{kind or ''}")

    def page_vmrdp(self, uri, uuid):
        self.page_screen(uri, uuid, "rdp")

    def open_console(self, uri, uuid, kind, on_end, mode, view=None):
        """Open a VM's display of this kind. A VM here is reached through libvirt itself, without a port or password. One on another computer is
        reached through an SSH tunnel. view: what the display is for and keeps the tunnel, when it is not the one in the main window, see wall_windows.py."""
        host = self.hosts[uri]
        if kind == "gpu":
            return self.open_picture(uri, uuid, on_end)
        if kind == STRAIGHT:
            return self.open_straight(uri, uuid, on_end, mode)
        screens = host.graphics(uuid)
        if kind == "vnc" and not view and self.sends_main(uri, uuid):
            return self.open_main(uri, uuid, on_end, mode, next((g for g in screens if g[0] == "vnc"), None), next((g[1] for g in screens if g[0] == "spice"), None))
        found = [g for g in screens if g[0] == kind] or [g for g in screens if g[0] in ("vnc", "spice", "rdp")]
        if not found:
            raise RuntimeError("This VM's virtual screen is off. Choose Direct Access above to see its graphics card here, look "
                               "at the monitor on that card, or choose RDP. More, Turn displays on or off, turns it on again.")
        gtype, index, addr, port = found[0]
        if gtype == "rdp":
            return displays.RdpPane(on_end, mode, host=addr, port=port, trust=True)
        cls = displays.SpicePane if gtype == "spice" else displays.VncPane
        if host.local:                          # no network port or password needed
            dom = host.dom(uuid)
            spice = next((g[1] for g in screens if g[0] == "spice"), None)
            beside = dict(sound=lambda: dom.openGraphicsFD(spice, 1)) if gtype == "vnc" and spice is not None and not in_vm.SHOWN_IN else {}
            return self.aimed(cls(on_end, mode, get_fd=lambda: dom.openGraphicsFD(index, 1), **beside), uri, uuid)
        if port < 0:
            raise RuntimeError("This VM's screen is not reachable from another computer.")
        view = view or self.panes[f"{kind}view|{uri}|{uuid}"]
        if view.tunnel is None or view.tunnel.proc.poll() is not None:
            view.tunnel = displays.Tunnel(uri, addr if addr not in ("0.0.0.0", "::") else "127.0.0.1", port)
            deadline = time.monotonic() + 15

            def wait():
                try:
                    if view.tunnel is None or view.tunnel.ready():
                        view.start()
                        return False
                except ConnectionError as e:
                    view.ended(str(e))
                    return False
                return time.monotonic() < deadline
            GLib.timeout_add(300, wait)
            return displays.Pane(on_end, mode)
        return self.aimed(cls(on_end, mode, host="127.0.0.1", port=view.tunnel.port), uri, uuid)

    def aimed(self, pane, uri, uuid):
        """The same display, with the mouse put right for a Linux VM that has more screens than the virtual one shown here, see aim.py. Other VMs keep the display's own way."""
        try:
            dom = self.hosts[uri].dom(uuid)
            text = dom.XMLDesc(0)
            line = self.take_feed(uri, uuid) if self.has_line(uri, uuid) else None
            if aim.cards_in(core.ET.fromstring(text)) + len(self.vm_gpus(uri, uuid)) > 1 and guest.likely_system(dom) == "linux" and (line or "org.qemu.guest_agent.0" in text):
                pane.aim_with(aim.Aim(self.vm(uri, uuid)["name"], lambda: self.hosts[uri].dom(uuid), pane.source_size, lambda: pane.mode == displays.ACTUAL, line))
        except (core.libvirt.libvirtError, KeyError, TypeError) as e:      # the picture matters more than this
            debug.log.info("The mouse goes as the display sends it: %s", e)
        return pane

    # -- the virtual screen straight from QEMU ---------------------------

    def has_line(self, uri, uuid):
        """Whether this running VM has QEMU's own line for its screen, so that the picture is smooth. The virtual-virtman on a VM's monitors leaves the line to the first one, because QEMU
        gives it to one program only."""
        try:
            return self.hosts[uri].local and not in_vm.SHOWN_IN and qemu_line.GRAPHICS in {g[0] for g in self.hosts[uri].graphics(uuid)}
        except core.libvirt.libvirtError:
            return False

    def take_feed(self, uri, uuid):
        """(a function that gives the VM's qemu_screen.Feed, a function that takes it back). Everything that shows this VM shares it. Both may be called from any thread."""
        host, key = self.hosts[uri], f"{uri}|{uuid}"
        index = next(g[1] for g in host.graphics(uuid) if g[0] == qemu_line.GRAPHICS) if self.has_line(uri, uuid) else None
        name = (self.vm(uri, uuid) or {}).get("name", uuid)
        return (lambda: self.feeds.take(key, lambda: qemu_screen.Feed(name, lambda: host.dom(uuid), index))), lambda feed: self.feeds.give_back(key, feed)

    def open_straight(self, uri, uuid, on_end, mode):
        """Open QEMU Screen. The sound comes through SPICE when the VM has it, as beside VNC."""
        from .qemu_pane import QemuPane
        host = self.hosts[uri]
        dom, spice = host.dom(uuid), next((g[1] for g in host.graphics(uuid) if g[0] == "spice"), None)
        if not dom.isActive():
            raise RuntimeError("The VM is off.")
        pane = QemuPane(on_end, mode, *self.take_feed(uri, uuid), sound=(lambda: dom.openGraphicsFD(spice, 1)) if spice is not None and host.local and not in_vm.SHOWN_IN else None)
        return self.aimed(pane, uri, uuid)

    # -- the main screen over VNC ----------------------------------------

    def sends_main(self, uri, uuid):
        """Whether VNC shows this VM's main screen from the pictures of its helper. That is so for a VM on this computer with its own graphics card and
        Direct Access. Without a card, the simulated screen is the main screen, and QEMU's own VNC server shows it."""
        return uri == gpu.URI and bool(self.vm_gpus(uri, uuid)) and bool((self.gpu_plans().get(uuid) or {}).get("window"))

    def main_door(self, uri, uuid):
        """The VNC server for the main screen of a running VM, or None. It is an ordinary one on an address of this computer, open to any viewer. It
        stays open as long as the VM runs, and does nothing until somebody connects."""
        desk, v = self.desk_of(uri, uuid), self.vm(uri, uuid)
        if not desk.door and v and v["state"] in ("running", "paused") and self.sends_main(uri, uuid):
            if in_vm.SHOWN_IN:                  # the helper's picture goes to the first window, which hands it on
                desk.door = in_vm.FarDoor(self.far, uuid)
                return desk.door
            plan = self.gpu_plans()[uuid]
            path, window = gpu.P(gpu.frame_path(plan)), plan["window"]
            try:
                if os.path.basename(path) in self.hosts[uri].dom(uuid).XMLDesc(0):     # not when Direct Access was set up after the VM started
                    desk.door = card_vnc.Door(path, window["mib"] << 20, gpu.link_end(window), card_vnc.letters(), card_vnc.PORT + (window.get("link") or 0))
                    desk.door.covered = lambda place: self.covers(uuid, place)
                    debug.log.info("The main screen of %s is on VNC port %d of this computer", v["name"], desk.door.port)
            except (OSError, core.libvirt.libvirtError) as e:
                debug.log.warning("No VNC server for the main screen: %s", e)
        return desk.door

    def open_main(self, uri, uuid, on_end, mode, simulated, spice):
        """VNC for a VM with a graphics card: the main screen when the helper sends it, until then the simulated one, if there is one. That one
        shows the start of the VM, when nothing inside it can send a picture yet. simulated: its entry among the VM's screens, or None. spice:
        the number of the SPICE screen, which carries the sound, or None."""
        desk, dom, node = self.desks[f"{uri}|{uuid}"], self.hosts[uri].dom(uuid), f"vncview|{uri}|{uuid}"
        beside = dict(sound=lambda: dom.openGraphicsFD(spice, 1)) if spice is not None and not in_vm.SHOWN_IN else {}      # the sound is with the first window
        if desk.main and desk.door:
            began = time.monotonic()
            GLib.timeout_add_seconds(3, desk.drop_main)          # until the display has its own connection to the VM

            def lost(message=""):
                """The VM shuts down or starts again, or its helper was renewed. Go back to the simulated screen and look out for the main one."""
                debug.log.info("The main screen over VNC ended: %s", message)
                desk.vnc_waits = 5 if time.monotonic() - began > 20 else min(60, desk.vnc_waits * 2)
                v, view = self.vm(uri, uuid), self.panes.get(node)
                desk.drop_main()
                if view and v and v["state"] in ("running", "paused"):
                    view.start()
                    self.vnc_note(uri, uuid, desk)
                else:
                    on_end(message)
            pane = displays.VncPane(lost, mode, host="127.0.0.1", port=desk.door.port, takes_text=False, **beside)
            pane.main = True
            return pane
        if simulated:
            pane = self.aimed(displays.VncPane(on_end, mode, get_fd=lambda: dom.openGraphicsFD(simulated[1], 1), takes_text=False, **beside), uri, uuid)
        else:
            pane = displays.Pane(on_end, mode)
            pane.note.set_text(desk.vnc_why or "Waiting for the VM's main screen…")
            pane.note.set_line_wrap(True)
        GLib.timeout_add(100, lambda: self.seek_main(uri, uuid, desk) and False)
        return pane

    def seek_main(self, uri, uuid, desk):
        """See whether the main screen comes, and again after a while when it does not yet. It ends when the display is closed."""
        node, door = f"vncview|{uri}|{uuid}", self.main_door(uri, uuid)

        def there():
            """The display that waits for this, or None when it is gone or has the main screen already."""
            view, v = self.panes.get(node), self.vm(uri, uuid)
            return view if view and view.pane and not getattr(view.pane, "main", False) and v and v["state"] == "running" else None
        if desk.seeking or not there():
            return
        if not door:
            desk.vnc_why = "It can come after the next start of the VM, because Direct Access was set up after this one."
            self.vnc_note(uri, uuid, desk)
            return
        desk.seeking = True

        def got(source):
            desk.seeking = False
            view = there()
            if not view or desk.door is not door:                   # meanwhile somebody closed it
                source.close()
                return
            debug.log.info("The main screen comes over VNC")
            desk.drop_main()
            desk.main, desk.vnc_why = source, ""
            view.start()
            self.vnc_note(uri, uuid, desk)

        def failed(e):
            desk.seeking = False
            if desk.vnc_why != str(e):          # it is tried again every few seconds, and one line is enough for the same reason
                debug.log.info("No main screen over VNC: %s", e)
            desk.vnc_why = str(e)
            view = there()
            if not view:
                return
            if not isinstance(view.pane, displays.VncPane):
                view.pane.note.set_text(desk.vnc_why)
            self.vnc_note(uri, uuid, desk)
            GLib.timeout_add_seconds(desk.vnc_waits, lambda: self.seek_main(uri, uuid, desk) and False)
            desk.vnc_waits = min(10, desk.vnc_waits * 2)
        self.bg(door.look, got, failed=failed)

    def vnc_note(self, uri, uuid, desk):
        """Bring the line with the screen up to date, if VNC shows."""
        if desk.kind == "vnc":
            self.desk_note(uri, uuid, desk, "vnc", self.vm_gpus(uri, uuid), bool(self.gpu_plans().get(uuid, {}).get("window")))

    def open_picture(self, uri, uuid, on_end):
        """Open Direct Access. The sound comes through SPICE when the VM has it, because the picture carries none."""
        from .picture import PicturePane
        from .picture_memory import GONE
        host, window = self.hosts[uri], self.gpu_plans()[uuid]["window"]
        path = gpu.P(gpu.frame_path(self.gpu_plans()[uuid]))
        if not host.dom(uuid).isActive() or os.path.basename(path) not in host.dom(uuid).XMLDesc(0):
            # The button belongs to the sentence: people read that Direct Access doesn't work, and not what to do about it
            late = RuntimeError("Direct Access is ready, but this VM must be shut down once for it. A restart from inside the VM is not enough.")
            late.offers = [("Shut down and start again", lambda: self.start_afresh(uri, uuid))]
            raise late
        spice = next((g[1] for g in host.graphics(uuid) if g[0] == "spice"), None)
        dom = host.dom(uuid)
        try:
            return PicturePane(on_end, path, window["mib"] << 20,
                               sound=None if spice is None else lambda: dom.openGraphicsFD(spice, 1),
                               helper=lambda: self.go(f"picture|{uri}|{uuid}"), link=gpu.link_end(window),
                               talk=self.desks[f"{uri}|{uuid}"].kind == "gpu",
                               boot=lambda: self.boot_screen(uri, uuid),
                               both=lambda: uuid in self.cfg.get("both_screens", []),
                               # With several monitors, the monitors beside ours belong to the same desk, unless the person chose otherwise
                               card=gpu.silent_card(core.ET.fromstring(dom.XMLDesc(0))) if window.get("link") else "",
                               at_edge=lambda: self.spread.at_edge(uuid), covered=lambda place=None, copied=True: self.covers(uuid, place, copied),
                               numbers=lambda pane, marks, moves: self.screens_numbered(uuid, marks, moves, pane),
                               # VNC gets the main screen from the helper, so SPICE and QEMU's own are left
                               repeat=lambda: self.desks[f"{uri}|{uuid}"].picked in ("spice", STRAIGHT))
        except FileNotFoundError as e:
            # Only without the private network, see picture_memory.or_stand_in(). Up to 1.120.1 a sign-out deleted the memory, see gpu.share_memory()
            raise RuntimeError(f"{GONE}\n{e}") from e
        except (OSError, ValueError) as e:
            raise RuntimeError(f"The picture memory cannot be opened. Shut the VM down fully and start it again.\n{e}") from e

    def rdp_page(self, uri, uuid):
        """The page for connecting to a VM through Remote Desktop."""
        v = self.vm(uri, uuid)
        node = f"rdpview|{uri}|{uuid}"
        saved = self.cfg.get("rdp", {}).get(uuid, {})
        p = Page(f"Remote Desktop to {v['name']}", "Remote Desktop comes from the system in the VM and has to be turned on there once.")
        if saved.get("remember"):
            p.add_row(label("The password is known. Remote Desktop opens here by itself as soon as the VM answers. Ubuntu answers when somebody is signed in on its own screen "
                            "and that screen isn't locked."))
        p.add_row(row(button("Turn it on in the VM…", lambda: self.rdp_inside(uri, uuid))))
        f = p.add_row(Form())
        f.combo("host", "Address", [saved["host"]] if saved.get("host") else [], saved.get("host", ""), free=True,
                hint="Addresses the VM reports are in the list.")
        self._login_rows(f, saved)
        f.check("remember", "Sign in by itself from now on", saved.get("remember", False),
                f"Keeps the password in {HOST}'s keyring. RDP then opens before SPICE and VNC, as soon as it answers.")
        box = f.rows["host"][1]

        def got(ips):
            if not p.get_parent():              # the person left while the VM was being asked, and the fields went with the page
                return
            for ip in ips:
                box.append(ip, ip)
            if ips and not f["host"]:
                box.get_child().set_text(ips[0])
        self.bg(lambda: self.hosts[uri].addresses(uuid), got, failed=lambda e: None)

        def go():
            a = f.answers()
            if not a["host"]:
                self.message("Type the VM's address first.")
                return
            self.cfg.setdefault("rdp", {})[uuid] = {k: a[k] for k in ("host", "port", "user", "domain", "trust", "remember")}
            if a["remember"]:
                self.bg(lambda: keep_secret.keep(uuid, v["name"], a["password"]), lambda ok: ok or self.message("The password was not kept", f"{HOST}'s keyring did not take it, so you have to type it the next time."))
            elif saved.get("remember"):
                self.bg(lambda: keep_secret.forget(uuid), lambda _r: None)
            self.save()
            self.open_remote(node, v["name"], "rdp", a, back=lambda: self.go(f"screen|{uri}|{uuid}"),
                             desk=self.desks[f"{uri}|{uuid}"])
        p.add_row(button("Connect", go, "suggested-action")).set_halign(Gtk.Align.START)
        return p

    def _login_rows(self, f, r):
        """The fields for a login, the same for VMs and other computers. r: what was saved."""
        f.spin("port", "Port", r.get("port", 3389), 1, 65535)
        f.entry("user", "User name", r.get("user", ""))
        f.entry("password", "Password", "", secret=True)
        f.entry("domain", "Domain", r.get("domain", ""), "Leave empty at home.")
        f.check("trust", "Accept any certificate", r.get("trust", False),
                "Only for a VM or computer on your own network.")

    # -- remote desktops -------------------------------------------------

    def open_remote(self, node, title, kind, a, back, desk=None):
        """Open a remote desktop. kind: rdp, vnc or spice. a: the login. back: called after disconnecting."""
        def ended(message=""):
            """Remote Desktop to a VM closed. Say so at once, and add the reason when the VM's own system knows it."""
            view = self.panes.get(node)
            if not view:
                return
            view.ended(message)

            def reason(why):
                if why and self.panes.get(node) is view and not view.pane:      # nobody connected again meanwhile
                    view.ended(why)
            if message.startswith("The RDP session ended."):
                self.bg(lambda: rdp_inside.why_closed(self.hosts[desk.uri].dom(desk.uuid)), reason, failed=lambda _e: None)

        def make(on_end, mode):
            if kind == "rdp":
                return displays.RdpPane(ended if desk else on_end, mode, screen=self.cfg.get("screen_sizes", {}).get(desk.uuid) if desk else None, **{k: a[k] for k in
                                        ("host", "port", "user", "password", "domain", "trust")})
            cls = displays.VncPane if kind == "vnc" else displays.SpicePane
            return cls(on_end, mode, host=a["host"], port=a["port"], password=a["password"], **({"user": a.get("user", "")} if kind == "vnc" else {}))

        def leave():
            self.panes[node].shut()
            back()
        self.show_view(node, title, make, [("Disconnect", leave)], desk)

    def page_remotes(self):
        """The saved remote desktops. They are listed here and not in the menu, where they would stand between the VMs."""
        p = Page("Remote desktops", "Open the screen of any computer or VM that offers RDP, VNC or SPICE.")
        # A click opens the connection's page. What stands at the right is the kind, and that its screen is open now.
        saved = [(r["name"] or r["host"], r["type"].upper() + (", open" if f"remote|{i}" in self.panes else ""), lambda i=i: self.go(f"remote|{i}" if f"remote|{i}" in self.panes else f"remoteset|{i}"), False)
                 for i, r in enumerate(self.cfg["remotes"])]
        p.add_row(Facts(saved) if saved else label("No connection is saved yet."))
        p.add_row(button("New connection", lambda: self.go("newremote"), "suggested-action")
                  ).set_halign(Gtk.Align.START)
        return p

    def page_newremote(self, kind="rdp"):
        return self.remote_form(None, kind)

    def page_remoteset(self, index):
        """The form of a saved remote desktop, also while its screen is open."""
        return self.remote_form(int(index))

    def page_remote(self, index):
        """A saved remote desktop: its live screen when it is open. Otherwise its form, and with a password in the keyring the screen opens by itself."""
        node = f"remote|{index}"
        if node in self.panes:
            self.show_view(node, "", None)
            return None
        if self.cfg["remotes"][int(index)].get("remember"):
            GLib.idle_add(lambda: self.current == node and self.own_open(int(index), by_itself=True) and False)
        return self.remote_form(int(index))

    def remote_form(self, index, new="rdp"):
        """The form for a remote desktop. index: which saved one, None for a new one of the kind new. The port follows the kind unless the person changed it."""
        r = self.cfg["remotes"][index] if index is not None else {}
        p = Page(r.get("name") or "Remote desktop")
        f = p.add_row(Form())
        ports = {"rdp": 3389, "vnc": 5900, "spice": 5900}
        kind = f.combo("type", "Type", [("rdp", "RDP (Windows Remote Desktop)"), ("vnc", "VNC"), ("spice", "SPICE")],
                       r.get("type", new))
        f.entry("host", "Address", r.get("host", ""))
        self._login_rows(f, r or {"port": ports[new]})
        f.check("remember", "Sign in by itself from now on", r.get("remember", False), f"Keeps the password in {HOST}'s keyring. A password that is kept already stays when the field is empty.")
        f.entry("name", "Name in the list", r.get("name", ""))
        listed = f.check("in_list", "Show it in the list of VMs", own_screen_pages.in_list(r) if r else new == "vnc", "It then stands below the VMs, like a computer that is connected.")

        def kind_changed(_w=None, first=False):
            k = f["type"]
            f.show_rows(k == "rdp", "domain", "trust")
            f.show_rows(k != "spice", "user")       # some VNC servers want a name, too, such as the one of virtual-virtman's complete installer
            if not first and index is None:
                listed.set_active(k == "vnc")
            if not first and f["port"] in ports.values():
                f.rows["port"][1].set_value(ports[k])
        kind.connect("changed", kind_changed)
        p.after_show = [lambda: kind_changed(first=True)]

        def store():
            nonlocal index
            a = f.answers()
            if not a["host"]:
                self.message("Type an address first.")
                return None
            keep = {k: a[k] for k in ("type", "host", "port", "user", "domain", "trust", "name", "remember", "in_list")}
            if r.get("proof") and all(r.get(k) == keep[k] for k in ("host", "port")):       # another computer has another certificate
                keep["proof"] = r["proof"]
            if index is not None and any(self.cfg["remotes"][index].get(k) != keep[k] for k in ("type", "host", "port", "user")):
                shut_screens(self.panes, f"remote|{index}")     # it shows the old one
            if r and (not a["remember"] or self.own_key(r) != self.own_key(keep)):
                self.bg(lambda old=self.own_key(r): keep_secret.forget(old), lambda _r: None)
            if a["remember"] and a["password"]:
                self.bg(lambda: keep_secret.keep(self.own_key(keep), keep["name"] or keep["host"], a["password"]),
                        lambda ok: ok or self.message("The password was not kept", f"{HOST}'s keyring did not take it, so you have to type it the next time."))
            if index is None:
                self.cfg["remotes"].append(keep)
                index = len(self.cfg["remotes"]) - 1
            else:
                self.cfg["remotes"][index] = keep
            self.save()
            self.rebuild_tree()
            return a

        def connect():
            a = store()
            if a:
                self.own_open(index, a["password"])

        row = p.add_row(Gtk.Box(spacing=8))
        row.pack_start(button("Connect", connect, "suggested-action"), False, False, 0)
        row.pack_start(button("Save", store), False, False, 0)
        if index is not None:
            row.pack_start(button("Remove…", lambda: self.own_remove(index), "destructive-action"), False, False, 0)
            if r.get("proof"):
                row.pack_start(button("Forget its certificate", lambda: self.own_trust(index), tip="When you know why that computer proves itself with another one than before"), False, False, 0)
        return p
