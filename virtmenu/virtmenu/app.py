"""The main window: pages and live VM screens, and the menu beside them, at the edge away from the back arrow."""
import copy
import os
import re
import sys
import threading
import time
import traceback

import gi

# All versions stand here, and not only in the files that use them. Those are read in any order, see ahead.py, and Python takes the newest one when nobody has said which
for name, version in (("Gtk", "3.0"), ("Gdk", "3.0"), ("GtkSource", "4"), ("GtkVnc", "2.0"), ("SpiceClientGLib", "2.0"), ("SpiceClientGtk", "3.0"), ("Vte", "2.91"), ("PangoCairo", "1.0")):
    gi.require_version(name, version)
from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402

from . import __version__, ahead, copying, core, debug, depth_gadget, disk_use, distro, full_screen, gpu, in_vm, in_vm_pages, patient, permission, qemu_screen, redraw, room, share, show_code, tuning, typist, usb, watch  # noqa: E402
from .add_pci import AddPciPages  # noqa: E402
from .advice import AdvicePages, WarningsPage  # noqa: E402
from .ai_room import AiRoom  # noqa: E402
from .ai_pages import AiPages  # noqa: E402
from .backup_pages import BackupPages  # noqa: E402
from .bootlog_pages import BootPages  # noqa: E402
from .build_pages import BuildPages  # noqa: E402
from .new_hardware import NewHardwarePages  # noqa: E402
from .cards import Card, CardPlace, yes_or_cancel  # noqa: E402
from .connect_pages import ConnectPages  # noqa: E402
from .core_pages import CorePages  # noqa: E402
from .own_screen_pages import OwnScreenPages  # noqa: E402
from .piece_pages import PiecePages  # noqa: E402
from .home_net_pages import HomeNetPages  # noqa: E402
from .details import DetailPages  # noqa: E402
from .disk_pages import DiskPages  # noqa: E402
from .dos_pages import DosPages  # noqa: E402
from .draft import DraftPages  # noqa: E402
from .driver_pages import DriverPages  # noqa: E402
from .flip import Flip  # noqa: E402
from .folding import Folding  # noqa: E402
from .here import Here  # noqa: E402
from .here_pages import HerePages  # noqa: E402
from .gpu_pages import GpuPages  # noqa: E402
from .image_pages import ImagePages  # noqa: E402
from .in_vm_pages import InVmPages  # noqa: E402
from .lend_pages import LendPages  # noqa: E402
from .programs_pages import ProgramsPages  # noqa: E402
from .speed_pages import SpeedPages  # noqa: E402
from .host_pages import HostPages  # noqa: E402
from .later import LaterPages  # noqa: E402
from .look import LEAST_PAGE, LEAST_WINDOW, Look  # noqa: E402
from .media_pages import MediaPages  # noqa: E402
from . import far  # noqa: E402
from .far_drives_pages import FarDrivesPages  # noqa: E402
from .far_hand_pages import FarHandPages  # noqa: E402
from .far_pages import FarPages  # noqa: E402
from .mesh_pages import MeshPages  # noqa: E402
from .menu import VM_NODES, Menu, lean_tree  # noqa: E402
from .nested_pages import InsidePages  # noqa: E402
from .notebook_pages import NotebookPages  # noqa: E402
from .overview import OverviewPages  # noqa: E402
from .networks import NetworkPages  # noqa: E402
from .permission_pages import PermissionPages  # noqa: E402
from .problem_pages import ProblemPages  # noqa: E402
from .screen_report import ScreenReport  # noqa: E402
from .screens import PageBox, Screens  # noqa: E402
from .session_pages import SessionPages
from .settings_pages import SettingsPages  # noqa: E402
from .share_options_pages import ShareOptionsPages  # noqa: E402
from .share_others_pages import ShareOthersPages  # noqa: E402
from .share_pages import SharePages  # noqa: E402
from .identify import Identify  # noqa: E402
from .layout_page import LayoutPages  # noqa: E402
from .diagnose_page import DiagnosePages  # noqa: E402
from .sound_graph_page import SoundGraphPages  # noqa: E402
from .sound_tool_pages import SoundToolPages  # noqa: E402
from .sound_pages import SoundPages  # noqa: E402
from .all_off import AllOff  # noqa: E402
from .more_screens import MoreScreens  # noqa: E402
from .second_door_pages import SecondDoorPages  # noqa: E402
from .spread import Spread, SpreadPages  # noqa: E402
from .rounds import Rounds  # noqa: E402
from .wall_pages import WallPages  # noqa: E402
from .wall_windows import Wall  # noqa: E402
from .terminal import TerminalPages  # noqa: E402
from .trail import Trail  # noqa: E402
from .tuning_pages import TuningPages  # noqa: E402
from .ui import Page, Room, WindowFrame, XmlEditor, button, full_text, label, readable, row, slim  # noqa: E402
from .virtual_screen import VirtualScreenPages  # noqa: E402
from .vm_hardware_add import AddHardwarePages  # noqa: E402
from .vm_hardware_pages import HardwarePages  # noqa: E402
from .vm_pages import VmPages  # noqa: E402
from .volume_pages import VolumePages  # noqa: E402

# button.lit is a button that is on or off. On, it has the colours of text and background the other way round, a little softened: dark in a light theme, and light in a dark one. So it differs in
# brightness and can be told apart by somebody who doesn't see well, without a loud colour and whatever the theme's own colour is.
CSS = b"""
.page-title { font-size: 135%; font-weight: bold; }
.section { font-weight: bold; margin-top: 4px; }
.vm-screen, .vm-screen viewport { background: @theme_bg_color; }
.vm-full .vm-screen, .vm-full .vm-screen viewport { background: #000; }
.vm-full .picture-note label { color: #ddd; }
.wall-window { background: #000; }
.wall-window label { color: #ddd; }
.wall-window button label { color: @theme_text_color; }
.dark-screen { background: #000; }
.dark-screen > box > label { color: #ddd; }
.picture-note.whole { background: @theme_bg_color; padding: 6px; }
.vm-full .picture-note.whole { background: #000; }
.picture-note button label { color: @theme_text_color; }
.picture-line { background: #222; border-radius: 8px; padding: 8px 12px; }
.picture-line label { color: #eee; }
.picture-line button label { color: @theme_text_color; }
.menu-tree { padding: 1px 0; }
.menu-tree.vm-list { padding: 0; }
.menu-tree.large expander, .menu-tree.large.expander { min-width: 14px; min-height: 14px; }
button { min-height: 20px; padding-top: 2px; padding-bottom: 2px; }
entry, spinbutton { min-height: 26px; }
.menu-tool { padding: 1px 4px; min-height: 0; min-width: 0; }
flowboxchild { padding: 0; }
.below-drawing button { padding: 2px 6px; }
button.lit { padding: 2px 8px; }
button.news { background: @theme_selected_bg_color; border-color: @theme_selected_bg_color; }
button.news label { color: @theme_selected_fg_color; }
.statusbar { padding: 2px 12px; }
button.in-line { padding: 0 10px; min-height: 0; }
button.choice { background: @theme_base_color; border: 1px solid @borders; border-radius: 8px; padding: 4px 10px; box-shadow: none; text-shadow: none; color: @theme_text_color; }
button.choice:hover { border-color: @theme_selected_bg_color; }
button.choice:checked { border: 2px solid @theme_selected_bg_color; padding: 3px 9px; }
checkbutton.framed { background: @theme_base_color; border: 1px solid @borders; border-radius: 8px; padding: 4px 10px; }
checkbutton.framed:checked { border: 2px solid @theme_selected_bg_color; padding: 3px 9px; }
.side-bar { padding: 6px; border-radius: 8px; }
.side-bar.active { background: @theme_selected_bg_color; }
"""



def f11_counts(now, did, seen, left, full):
    """Whether this F11 is a new press that is to do something. did: when F11 last did something. seen: when it last came. left: when full screen
    was last left. full: whether the window is in full screen now.

    A key that stays down comes again and again, first after about half a second and then many times a second. It would lead out of full
    screen and in again. That it was let go is not always told, when the VM's display has the keyboard. So a press counts after a short pause
    in any case. It must not take a long one: someone who can't get out presses the key again and again.
    The desktop needs a moment to leave full screen, and people press again when nothing seems to happen. That must not lead back in."""
    if now - seen < 0.15 or now - did < 0.8:
        return False
    return full or now - left > 1


class App(Gtk.Window, CardPlace, Folding, ScreenReport, Menu, NotebookPages, AdvicePages, OverviewPages, HardwarePages, AddHardwarePages, VmPages, AddPciPages, HostPages, NetworkPages, GpuPages, DriverPages, AiPages, BootPages, BuildPages, NewHardwarePages, ProblemPages, DetailPages, DraftPages, MediaPages, VirtualScreenPages, TerminalPages, SoundPages, SoundGraphPages, SoundToolPages, PermissionPages, DiagnosePages, LaterPages, InsidePages, Trail, SharePages, ShareOthersPages, ShareOptionsPages, LayoutPages, Identify, Look, Flip, InVmPages, LendPages, MeshPages, Here, HerePages, BackupPages, SettingsPages, TuningPages, DiskPages, ImagePages, SpreadPages, WallPages, Rounds, MoreScreens, SecondDoorPages, AllOff, DosPages, ConnectPages, CorePages, OwnScreenPages, PiecePages, HomeNetPages, ProgramsPages, FarPages, FarHandPages, FarDrivesPages, SessionPages, SpeedPages, VolumePages, Screens):
    """The main window. The pages come from the classes that it is made of, one for each subject. This one has the frame, the changes from page to
    page, and the work in the background."""
    def __init__(self):
        """Read the settings, build the window and open the first page. The hosts connect later in the background, so that the window is there at
        once."""
        patient.for_window.on = True
        super().__init__(title=f"virtual-virtman {__version__}")
        self.cfg = core.load_config()
        gpu.kept.ask()                          # the first look at the devices is over before a page needs it, see gpu.known()
        # Not in the window on a VM's monitor: whoever uses that VM would get the permission, too, so there each piece of work asks on this computer's own screen
        permission.keeper.on = self.cfg["root_password"] != permission.EACH and not in_vm.SHOWN_IN
        self.spread, self.wall = Spread(self), Wall(self)
        self.feeds = qemu_screen.Feeds()        # the screens that come straight from QEMU, shared by all that show them
        XmlEditor.look = self.cfg.setdefault("editor", dict(XmlEditor.look))
        XmlEditor.remember = staticmethod(lambda: self.save())
        self.hosts = {u: core.Host(u) for u in self.cfg["connections"]}
        self.name_hosts()
        self.data = {}          # uri -> latest snapshot() or an error text
        self.nodes = {}         # node id -> Gtk.TreeRowReference, in the list of VMs
        self.page_nodes = {}    # the same for the menu inside the left window, see Menu.make_page_menu()
        self.panes = {}         # node id -> live display
        self.desks = {}         # connection and VM -> its switchable display area
        self.talks = {}         # what a talk with the AI is about -> its questions and answers, see AdvicePages.talk_about()
        self.drafts = {}        # "ai" or a connection -> the new VM that is put together there
        self.current, self.timers, self.polling, self.shape, self.page_shape, self.jobs = None, [], set(), None, None, 0
        self.ahead = ahead.Ahead(lambda: bool(self.lent))       # nothing is read while a VM's monitor shows a program or a film from here
        self.start_trail()
        self.look_up()
        self.set_icon_name("virtmenu")
        self._layout()
        self.connect("delete-event", self.part)
        self.connect("destroy", self._quit)
        self.connect("key-press-event", self._key)
        self.connect("key-release-event", self._key_up)
        self.watch_wheel()
        self.start_here()
        self.connect("window-state-event", self.window_changed)
        full_screen.watch(self)                 # the shared mouse stays here while a VM fills a monitor
        self.connect("notify::is-active", self.redraw_soon)
        self.show_all()
        self.rebuild_tree()
        self.go(self.first_page())
        self._quiet = True                      # the list takes the keyboard, which puts the cursor on its first line. That is no choice of the person
        self.tree.grab_focus()
        self._quiet = False
        self.poll()
        self.poll_id = GLib.timeout_add_seconds(max(1, int(self.cfg["interval"])), self.poll)
        if not in_vm.SHOWN_IN:                  # the first window does this. Twice, one build would get in the way of the other
            self.first_bridge()
            self.go_on_with_builds()
            self.bg(depth_gadget.renew, failed=lambda e: debug.log.info("AmigaGadget: %s", e))
        self.watch_logs()
        self.watch_boots()
        self.start_mesh()
        self.dos_begin()
        self.copying, self.typist = copying.Doorkeeper(self), typist.Typist(self)
        self.start_in_vm()
        self.desk_begin()                       # the mouse goes to the monitors at VMs' cards as they stand on the desk
        if not in_vm.SHOWN_IN:
            if self.open_wanted() or self.cfg["far"]:           # the VMs' monitors come back to this desktop without anybody opening the page Move Programs first
                self.start_lending()
            GLib.timeout_add_seconds(3, patient.keep_on(self.place_new))    # a VM that has the helper now gets its square
        GLib.timeout_add(5000, self.is_out)     # the last resort, when unasked() in look.py did not get the window out of full screen

    # -- window ----------------------------------------------------------

    def _layout(self):
        """Build the frame: the title bar, the menu, and the place for the pages."""
        css = Gtk.CssProvider()
        css.load_from_data(CSS)
        self.colours = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), css,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), self.colours, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.fit_colours()
        bar = self.bar = Gtk.HeaderBar(show_close_button=True, title=f"virtual-virtman {__version__}")
        self.newer = Gtk.Button(no_show_all=True)
        self.newer.get_style_context().add_class("suggested-action")
        self.newer.connect("clicked", self.start_newer)
        self.set_titlebar(bar)
        bar.pack_end(self.debug_in_bar())       # the first at this end, so it stands beside the window's own buttons whatever else comes and goes
        bar.pack_end(self.newer)
        self.menu_toggle = Gtk.ToggleButton(active=True, tooltip_text="Show or hide the menu (F9)")
        self.menu_toggle.add(Gtk.Image.new_from_icon_name("sidebar-show-symbolic", Gtk.IconSize.BUTTON))
        self.menu_toggle.connect("toggled", lambda b: self.show_menu(b.get_active()))
        self.back, self.back_to = Gtk.Button(), Gtk.Label(ellipsize=Pango.EllipsizeMode.END, max_width_chars=22)
        inner = Gtk.Box(spacing=6)
        inner.pack_start(Gtk.Image.new_from_icon_name("go-previous-symbolic", Gtk.IconSize.BUTTON), False, False, 0)
        inner.pack_start(self.back_to, False, False, 0)
        self.back.add(inner)
        self.back.connect("clicked", lambda _b: self.go_back())
        bar.pack_start(self.back)
        self.leave = button("Close", self.close_page, tip="Close this page and go back to the chosen VM")
        bar.pack_start(self.leave)
        bar.pack_start(self.menu_toggle)
        bar.pack_start(self.make_sound_button())
        self.make_folds(bar)

        self.store = Gtk.TreeStore(*[str] * 6)          # id, label, icon, and for the list of VMs the name, the state and the box, see lean_tree()
        self.tree = lean_tree(self.store, tick=self.tick_boot, small=self.list_points)
        self.tree.get_selection().connect("changed", self._selected)
        self.tree.connect("button-press-event", self.tree_clicked)
        self.tree.connect("popup-menu", self.tree_menu_key)
        self.tree.connect("row-activated", self._activated)
        self.tree.connect("key-press-event", lambda _t, ev: ev.keyval == Gdk.KEY_BackSpace and self.mesh_up())
        self.tree.connect("row-expanded", self.fold, True)
        self.tree.connect("row-collapsed", self.fold, False)
        self.tree.connect_after("draw", self.draw_between)
        self.side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.side.pack_start(self.make_lists(), True, True, 0)

        self.stack = Gtk.Stack(hexpand=True, vexpand=True)
        self.page_slot = Gtk.Box()
        self.stack.add_named(self.make_work(), "page")
        self.advice = WarningsPage(self)
        self.stack.add_named(self.advice, "page warnings")
        self.ai_room = AiRoom(self)
        self.stack.add_named(self.ai_room, "ask")
        self.notes = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)      # the buttons and the USB devices below each VM's display, see VmDesk
        self.warn_line = Gtk.Box(margin=6, no_show_all=True)            # the button Messages, where no VM's row of buttons has it, see place_warnings()
        self.warn_line.get_style_context().add_class("top-row")
        door = self.advice.door()
        self.warn_line.pack_start(door, False, False, 0)
        door.show_all()
        self.main = PageBox(self.stack, (self.notes, self.warn_line), self.picture_height, self.words_below)
        self.frame = WindowFrame(self.make_layers(self.main), lambda: not self.cards and self.on_screen())
        # The left window has the frame, and nothing is below it, so it has the same size on every page.
        # A page that needs more than there is scrolls, and the lists beside it stay in sight. Without this it would make the whole window wider.
        self.left = Room(self.frame, *LEAST_PAGE)
        self.stack.connect("notify::visible-child", lambda *_: ([d.dress() for d in self.desks.values()], self.frame.queue_draw()))   # the edge is another one around a display
        self.paned = Gtk.Paned()
        self.paned.connect("button-press-event", self.border_pressed)
        self.paned.connect("button-release-event", self.border_let_go)
        # A small window narrows the lists, and they get their width back when it grows. Not during the layout, which this would start again.
        self.paned.connect("size-allocate", lambda *_: GLib.idle_add(self.fit_side) and None)
        self.arrange()

        self.status_text = label("Ready", "statusbar")
        self.status_text.set_line_wrap(False)
        self.status_text.set_ellipsize(Pango.EllipsizeMode.END)
        full_text(self.status_text)             # it is on no page, and often names a file
        self.spinner = Gtk.Spinner()
        self.status = Gtk.Box()
        self.status.pack_start(self.status_text, True, True, 0)
        self.status.pack_end(self.spinner, False, False, 12)
        self.status.pack_end(self.main.bring, False, False, 0)
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        outer.pack_start(self.paned, True, True, 0)
        outer.pack_start(self.status, False, False, 0)
        # The same once more for everything together, for a window that is too low or narrow even for the lists. As long as their least size fits, they have the real size of the window.
        self.add(Room(outer, *LEAST_WINDOW))

    def arrange(self):
        """Display area and menu side by side, in the order that the person prefers."""
        for w in self.paned.get_children():
            self.paned.remove(w)
        left = self.cfg["lists_at"] == "near"         # near the back arrow, which is always at the left edge of the monitor
        for w, pack in ((self.side, self.paned.pack1 if left else self.paned.pack2),
                        (self.left, self.paned.pack2 if left else self.paned.pack1)):
            pack(w, w is self.left, False)
        # From the outside in: the VMs, the hardware of the chosen one, its display. Each belongs to the one before, also when the person
        # has the menu on the right.
        self.lists.reorder_child(self.parts_column, 1 if left else 0)
        self.page_menu.reorder_child(self.page_line, 0 if left else 1)
        self.beside.reorder_child(self.page_menu, 1 if left else 0)     # the list of Settings is at the side where the list of VMs is not
        self.fit_lists()
        width, side = self.paned.get_allocated_width(), self.side_width()
        self.paned.set_position(side if left else (width if width > 600 else self.get_default_size()[0]) - side)
        self.fit_side()                         # once the window is there, it may be too small for that

    def _key(self, w, ev):
        """The keys of the whole window. While a VM's screen has the keyboard, they belong to the VM, except F11, which leads out of full screen,
        and the key for the next VM."""
        if self.cards:                          # a question is open: its own fields and buttons get the keys, and Esc is its button Cancel
            if ev.keyval == Gdk.KEY_Escape and not w.propagate_key_event(ev):
                self.cards[-1].leave()
                return True
            return ev.keyval == Gdk.KEY_Escape
        if self.typist.key(ev):                 # Ctrl+V, while nothing in the VM takes copied text
            return True
        if self.next_key(ev):                   # the person's own key for the next VM, see flip.py
            return True
        if ev.keyval == Gdk.KEY_F11 and ev.state & Gdk.ModifierType.CONTROL_MASK:
            # Not Ctrl+. for this, because Ubuntu's own programs open their emoji picker with that, and the VM would never get it. As with F11
            # alone, a key that stays down counts once, or the VMs would race past.
            self.next_fixed()
            return True
        if ev.state & Gdk.ModifierType.CONTROL_MASK and not (self.showing_screen() and self.typing_in_vm()):
            step = {"plus": 1, "equal": 1, "KP_Add": 1, "minus": -1, "KP_Subtract": -1, "0": 0, "KP_0": 0}.get(Gdk.keyval_name(ev.keyval))
            if step is not None and not w.propagate_key_event(ev):      # an XML editor uses these for itself
                self.text_larger(step)
            return step is not None
        if ev.keyval == Gdk.KEY_F9 and not self.showing_screen():
            self.fold_key()
            return True
        if ev.keyval == Gdk.KEY_Escape and self.covers_all() and not self.showing_screen():
            self.leave_full("Escape")           # on a page, Escape has nothing else to do that would be worth staying for
            return True
        if ev.keyval == Gdk.KEY_Escape and not self.typing_in_vm() and not self.covers_all():
            return w.propagate_key_event(ev) or self.escape()
        self.note_typing(ev)
        if ev.keyval == Gdk.KEY_F11 and self.sound_page():
            self.sound_full()
            return True
        if ev.keyval == Gdk.KEY_F11 and not self.covers_all() and not self.showing_screen() and self.is_maximized():
            # A maximized window fills the monitor, too, and people take it for full screen. There is no display here that F11 could enlarge.
            debug.log.info("F11 on a page: the window gets its normal size")
            self.unmaximize()
            return True
        if ev.keyval == Gdk.KEY_F11 and (self.covers_all() or self.showing_screen()):
            # Out of full screen from anywhere, also from a page without a display. Into it only from a display.
            now = time.monotonic()
            if f11_counts(now, self.f11_at, self.f11_seen, self.left_at, self.covers_all()):
                self.f11_at = now
                self.toggle_fullscreen("F11")
            elif now - self.left_at <= 1:
                self.left_at = now              # still pressing to get out, so the quiet second starts again
            self.f11_seen = now
            return True
        return False

    f11_at = -10.0                              # when F11 last did something. Long ago once it was let go
    f11_seen = -10.0                            # when it last came, also as a repeated key

    def _key_up(self, _w, ev):
        """F11 was let go, so the next press is a new one, however soon it comes."""
        if ev.keyval == Gdk.KEY_F11:
            self.f11_at = self.f11_seen = -10.0
        return self.next_key_up(ev) or self.typist.key_up(ev)

    parting = False                             # the window is about to close, see part()

    def part(self, *_):
        """Close the window, and leave full screen before that.

        Some desktops have an extension that remembers how each window was when it closed, and puts it back like that at the next start, again and
        again if it has to. virtual-virtman then opened in full screen, without a VM in it. The extension needs a moment to see the normal window.
        The answer tells GTK whether the closing waits."""
        if not self.parting and not (self.kill_may_close() and self.copies_may_close()):
            return True
        if self.parting or not self.covers_all():
            return False
        self.parting = True
        self.leave_full("closing the window")
        GLib.timeout_add(600, lambda: self.destroy() and False)
        return True

    def _quit(self, *_):
        """Keep what is not finished, close the screens and stop the AI."""
        self.keep_notes()
        for d in self.drafts.values():
            self.keep_draft(d)
        self.wall.end()                         # it has displays of its own, and monitors of VMs
        for one in self.spread.elsewhere.values():      # monitors of VMs, too
            one.end()
        for uuid in list(self.spread.stood):    # while the displays can still tell their VMs
            self.spread.put_back(uuid)
        for p in list(self.panes.values()):
            p.shut()
        for desk in self.desks.values():
            desk.drop_main()
            desk.shut_door()
        self.stop_lending()                     # first the VMs' monitors, which may show what the next line ends
        self.stop_in_vm()
        self.stop_mesh()
        self.copying.close()
        if self.engine:
            self.engine.stop()
        permission.keeper.end()                 # the program that runs as root ends with the window
        Gtk.main_quit()

    def with_access(self, uri, paths, go):
        """Run go() when the VMs may read these files. A home folder is closed to them, so ask to let them pass it."""
        shut = []
        if uri == gpu.URI:
            for f in filter(None, paths):
                shut += [x for x in core.closed_folders(f) if x not in shut]
        if not shut:
            go()
        elif self.ask("Let VMs read this file?", f"VMs run as a user of their own, {distro.vm_user()}, which may not pass {' and '.join(shut)}. virtual-virtman can allow it to pass, so that it can open "
                      "the file you chose. It still cannot see what else is in there.", "Allow it"):
            self.bg(lambda: core.let_through(shut), lambda _r: go(), "Letting the VMs read the file")

    def say(self, text):
        self.status_text.set_text(readable(text))

    wrong = frozenset()                         # faults of this program that the person was told about

    def went_wrong(self, error):
        """A click that failed for a reason that nobody foresaw. Say so, each fault once, instead of doing nothing."""
        self.say("That did not work, because of a fault in virtual-virtman. Please send a Debug report.")
        what = f"{type(error).__name__}: {error}"
        if what not in self.wrong:
            self.wrong |= {what}
            GLib.idle_add(lambda: self.message("That did not work, because of a fault in virtual-virtman.",
                                               f"Please make a Debug report and send it. It says where the fault is.\n\n{what}") and False)

    def message(self, text, detail="", kind=Gtk.MessageType.ERROR):
        """Show a message and write it to the log. An error also gets likely fixes and a button for the Debug report. It does not wait for the
        answer, so that the rest goes on."""
        debug.log.log(40 if kind == Gtk.MessageType.ERROR else 20, "Message: %s %s", text, detail)
        dlg = Card(text, self)
        if detail:
            fixes = watch.fixes_text(detail) if kind == Gtk.MessageType.ERROR else ""
            words = label(detail[-2500:] + (f"\n\nLikely fixes\n{fixes}" if fixes else ""))
            words.set_selectable(True)
            dlg.get_content_area().add(words)
        dlg.add_button("Close", Gtk.ResponseType.CLOSE)
        if kind == Gtk.MessageType.ERROR:
            dlg.add_button("Debug report", Gtk.ResponseType.HELP)
        dlg.set_default_response(Gtk.ResponseType.CLOSE)

        def answered(d, answer):
            d.destroy()
            if answer == Gtk.ResponseType.HELP:
                self.open_debug()
        dlg.connect("response", answered)
        dlg.show_all()

    def ask(self, text, detail, yes, danger=False, other=""):
        """True for yes, False for Cancel. With other, a third button that gives "other"."""
        dlg = Card(text, self)
        dlg.get_content_area().add(label(detail))
        if danger:
            yes_or_cancel(dlg, yes, "destructive-action", Gtk.ResponseType.CANCEL, other)
        else:
            yes_or_cancel(dlg, yes, other=other)
        said = dlg.run()
        dlg.destroy()
        return "other" if said == Gtk.ResponseType.NO else said == Gtk.ResponseType.OK

    # -- background work -------------------------------------------------

    last_failed = ""                            # the last line in the log about background work that failed

    def bg(self, fn, done=None, doing=None, failed=None):
        """Run fn off the UI thread, then done(result) on it."""
        if doing:
            debug.log.info(doing)
            self.jobs += 1
            self.say(doing + "…")
            self.spinner.start()

        def finish(result, error):
            if doing:
                self.jobs -= 1
                if not self.jobs:
                    self.spinner.stop()
                self.say("Failed: " + doing if error else doing + ": done")
            if error is not None:
                if failed:
                    failed(error)
                else:
                    self.message((doing or "That") + " did not work.", str(error))
            elif done:
                done(result)
            return False

        def work():
            try:
                res, err = fn(), None
            except Exception as e:
                res, err = None, e
                # These errors are answers that the program expects, such as "the VM is off", and some come again every few seconds. One line
                # with the place is enough for them, so that the log keeps room for real faults.
                expected = isinstance(e, (core.HostError, gpu.GpuError, core.libvirt.libvirtError))
                frames = traceback.extract_tb(e.__traceback__)
                at = [f for f in frames if "virtmenu" in f.filename][-1]      # ours, not a line inside libvirt
                line = f"{doing or 'Background work'} failed" + (f" in {os.path.basename(at.filename)}:{at.lineno}: {e}" if expected else "\n" + traceback.format_exc())
                # What is asked again and again by itself, such as "is the helper there now?", gets its same answer into the log only once.
                # "told" on an error: it is in the log already, or it is none, such as a test that the person has stopped.
                if doing or not getattr(e, "told", False):
                    if doing or line != self.last_failed:
                        debug.log.warning("%s", line)
                    self.last_failed = line
            GLib.idle_add(finish, res, err)
        threading.Thread(target=work, daemon=True).start()

    def do(self, doing, fn, then=None):
        """Background work that changes something: refresh the tree afterwards."""
        node = self.current

        def done(result):
            self.poll()
            if then == "reload":
                if self.current == node:        # do not pull the user back
                    self.go(node)
            elif then:
                then(result)
        self.bg(fn, done, doing)

    def every(self, seconds, fn):
        """Repeat fn while the current page stays open."""
        self.timers.append(GLib.timeout_add(int(seconds * 1000), fn))

    # -- menu tree -------------------------------------------------------

    def first_page(self):
        """The virtual machines of this computer, or of the first connection."""
        uri = gpu.URI if gpu.URI in self.hosts else next(iter(self.hosts), None)
        return f"vms|{uri}" if uri else "home"

    def first_known(self):
        """Whether the first VM of the list is known. With several connections, a fast one must not show its VM before the first has answered."""
        for uri in self.hosts:
            d = self.data.get(uri)
            if d is None:
                return False
            if isinstance(d, dict) and d["vms"]:
                return True
        return False

    not_there = None                            # the connection whose failure is shown now in place of the page that was asked for

    def vm_list(self, uri):
        """What the page with the virtual machines shows of a connection."""
        d = self.data.get(uri)
        return [(v["uuid"], v["name"], v["state"], v.get("boot")) for v in d["vms"]] if isinstance(d, dict) else d

    def look_for_newer(self):
        """The package may have been updated while this window is open: it goes on running the old program."""
        there = installed()
        if there and there != __version__ and not in_vm.SHOWN_IN and not self.newer.get_visible():
            self.newer.set_label(f"Restart into {there}")
            self.newer.set_tooltip_text(f"Version {there} is installed, but this window still runs {__version__}. "
                                        "Your VMs keep running, and a new VM that you are putting together is kept.")
            self.newer.show()

    def start_newer(self, *_):
        """Close this window and start the newer version that was installed. Not while a job runs, because it would be cut off."""
        if self.jobs:
            self.message("Something is still being done", "Wait until it has finished, then try again.")
            return
        if not self.kill_may_close():
            return
        self.killing = None                     # the person agreed, so part() doesn't ask once more
        self.again = True
        if not self.part():                     # or it closes by itself in a moment, out of full screen
            self.destroy()

    def poll(self):
        """Ask every host for news in the background. A host that has not answered yet is not asked again, so that a slow one does not pile up
        questions."""
        self.look_for_newer()
        self.look_for_shared()
        for uri, host in self.hosts.items():
            if uri in self.polling:
                continue
            self.polling.add(uri)

            def done(result, uri=uri):
                self.polling.discard(uri)
                self.take(uri, result)
            self.bg(host.snapshot, done, failed=lambda e, d=done: d(str(e)))
        return True

    def poll_now(self):
        """The person asked for it, so computers that did not answer are tried at once, too."""
        for host in self.hosts.values():
            host.try_now()
        self.poll()

    again = False                               # start the program again, because a newer version is there
    launched = {}                               # uuid -> until when a VM that was just launched counts as starting

    leave_out = {}                              # uuid -> the PCI addresses that a VM starts without, for the next start only

    def launch(self, uri, uuid, then=None):
        """Start a VM. The menu and the lists say so at once, not when libvirt is done with it."""
        name, h = self.vm(uri, uuid)["name"], self.hosts[uri]
        if self.launched.get(uuid) == float("inf"):
            self.say(f"{name} is starting already.")    # a second start would find the port and the memory taken, by the first one
            return
        if not self.may_start(uri, uuid, name):         # a backup reads its disks now
            return
        if not self.card_may_start(uri, uuid, name):    # its card failed in a VM, and the person would rather not. This can also add to leave_out
            return
        without = self.leave_out.pop(uuid, ())
        debug.log.info("Start %s, from %s%s", name, self.current, f", without {', '.join(without)}" if without else "")

        # A virtual screen comes straight from QEMU, which needs one line in the VM's definition. The person wanted this for all VMs, so nobody is asked at each one. A graphics
        # card of the VM's own makes no difference: QEMU draws the virtual screen beside it just the same. Under Turn displays on or off it can be turned off for one VM, which
        # then stays so. lacks_line() leaves out a VM that has no virtual screen
        direct = uuid not in self.cfg["no_line"]

        def cancelled():
            self.launched.pop(uuid, None)
            self.poll()

        def look():
            """What is in the way. The assistant gives its memory back first."""
            if self.engine:
                emptying = threading.Thread(target=self.engine.make_room, daemon=True)
                emptying.start()
                emptying.join(8)                # an answer that is on its way can take longer
            return h.port_conflict(uuid), room.look(h, uuid), uuid not in self.cfg.get("no_boot_text", []) and h.lacks_boot(h.dom(uuid)), direct and h.lacks_line(h.dom(uuid)), usb.before_start(h, uuid), \
                [u for u in disk_use.look(h, uuid, h.start_with(uuid, without) if without else None) if u.how != "based" or uuid not in self.cfg.get("builds_ok", [])]

        def again():
            """The same start from its beginning, once another VM is off or the copy of a disk is there. It still leaves out what the person chose to leave out."""
            if without:
                self.leave_out = {**self.leave_out, uuid: without}
            self.card_agreed = uuid             # asked already, for this same start
            self.launch(uri, uuid, then)

        def free(got):
            found, short, silent, slow, held, uses = got
            uses = [u for u in uses if not (u.how == "host" and u.ids in [d["ids"] for d in held])]     # the question about held says more: what has the drive open
            less, no_usb = 0, []
            bare = ()                           # USB devices that it starts without, because another VM has them
            if uses:                            # another VM has a disk or hardware of this one. First, because memory comes free as well when that one shuts down
                said = self.ask_disks(uri, uuid, uses, again)
                if not said:
                    cancelled()
                    return
                bare = said if isinstance(said, list) else ()
            if held:                            # a USB drive that the VM gets has open files in Ubuntu. The person decides, and the VM can start either way
                question, why, yes, _none = usb.start_question(name, held)
                if not self.ask(question, why, yes):
                    cancelled()
                    return
                no_usb = [d["ids"] for d in held]
                debug.log.info("USB drives in use at the start of %s: left out", name)
            no_usb += bare
            ports = [p for _kind, p, _who in found]
            for_good = False
            if found:                           # a fixed port for VNC or SPICE that a running VM has. The person decides, and nothing of that other VM changes
                said = self.ask(f"Start {name} with another port?", "\n".join(f"{name} wants port {p} for {kind.upper()}, and {f'the VM {who}' if who else 'another program'} uses it now."
                                                                              for kind, p, who in found) +
                                "\n\nWith an automatic port, a free one is chosen at each start. virtual-virtman finds it by itself. Only another VNC or SPICE program would have to be told the new one.",
                                "Automatic from now on", other="Only this time")
                if not said:
                    cancelled()
                    return
                for_good = said is True
                debug.log.info("Ports of %s: %s taken, automatic %s", name, found, "from now on" if for_good else "for this start")
            if short:
                question, why, smaller, whole = room.words(name, short)
                said = self.ask(question, why, smaller or whole, other=whole if smaller else "")
                if not said:
                    cancelled()
                    return
                less = short["fits"] if said is True else 0
                debug.log.info("Memory for %s: set to %s MiB, %s free, starts with %s", name, short["need"], short["spare"], less or "all")
            keep = silent and self.ask(f"Show the start of {name} here from now on?", "Then you see the VM's BIOS and its errors in this window, also when its monitor stays dark. For that, virtual-virtman "
                                       "adds a serial port to the VM's settings, which writes to a file on this computer. It stays there, and you can remove it under the VM's hardware.\n\n"
                                       "The VM starts either way.", "Add it and start", other="Start without it")
            if silent and not keep:
                cancelled()
                return
            if keep == "other":
                self.cfg.setdefault("no_boot_text", []).append(uuid)        # asked once
                self.save()

            def go():
                saved = ports and h.free_saved_ports(uuid, ports)
                if for_good:
                    h.free_ports(uuid, ports)
                once = () if saved or for_good else ports
                keep is True and h.keep_boot(h.dom(uuid))
                slow and h.give_line(h.dom(uuid))
                if less or without or no_usb or once:
                    h.start_once(uuid, less, without, no_usb, once)
                else:
                    h.power(uuid, "start")
            self.bg(go, started, f"Starting {name}", failed)
        self.launched = {**self.launched, uuid: float("inf")}
        self.take(uri, copy.deepcopy(self.data[uri]))

        def started(_r):
            self.launched[uuid] = time.monotonic() + 10     # an answer from just before may still be on its way
            self.poll()
            if then:
                then()

        def failed(e):
            if isinstance(e, core.libvirt.libvirtError) and e.get_error_code() == core.libvirt.VIR_ERR_OPERATION_INVALID and h.dom(uuid).isActive():
                started(None)                   # it was started twice, and it runs
                return
            self.launched.pop(uuid, None)
            self.polling.discard(uri)
            self.poll()
            if isinstance(e, core.CardHeld):
                if self.ask(f"{name} did not start. Free the card and try again?", str(e), "End it and start" if e.pids else "Free the card and start", danger=bool(e.pids)):
                    self.root_steps("Freeing the card", [(["let-go", ",".join(e.addrs), *map(str, e.pids)], None)], lambda _out: self.launch(uri, uuid, then))
                return
            if isinstance(e, core.DiskHeld):    # somebody took it between the look and the start
                if self.ask_disks(uri, uuid, e.uses, again):
                    again()
                return
            self.message(f"{name} did not start.", "\n\n".join(filter(None, (usb.why_not_started(str(e)), str(e)))))
        self.bg(look, free, failed=failed)

    titles_told = None                          # {uuid: title} as the grid of the mouse sharing knows them

    def tell_titles(self, uri):
        """The grid of the mouse sharing shows the VMs' titles. They can also change outside this window, for example in virt-manager, and VMs can be deleted
        there, so they are compared with every look at the computer. The settings are only read when one is different."""
        now = {v["uuid"]: v["name"] for v in self.data[uri]["vms"]} if uri == gpu.URI and not in_vm.SHOWN_IN and isinstance(self.data[uri], dict) else None
        if now and now != self.titles_told:
            self.titles_told = now
            share.titled(now, True)
            GLib.timeout_add_seconds(5, self.recognise_screens)     # not at once: after an update, the program in the background starts just now

    naming = None                               # while the person edits a title in a list: {connection: news that waits until then}

    def do_set_focus(self, widget):
        """GTK gives the keyboard to a widget of this window. While the person types a title, only their own click or key may take it away.

        The first click of a double click also opens the VM's display, and a display takes the keyboard as soon as it is there, which can be
        seconds later. That closed the field for the title at once. Here all of them are caught, however they do it."""
        if self.naming is not None and widget is not None and not isinstance(widget, (Gtk.TreeView, Gtk.CellEditable)):
            ev = Gtk.get_current_event()
            if ev is None or ev.type not in (Gdk.EventType.BUTTON_PRESS, Gdk.EventType.TOUCH_BEGIN, Gdk.EventType.KEY_PRESS):
                return
        Gtk.Window.do_set_focus(self, widget)

    def take(self, uri, result):
        """New names and states of a connection: bring the menu and the page in line."""
        if self.naming is not None:             # that would take away the field in which the person types a title. It comes right after
            self.naming[uri] = result
            return
        if isinstance(result, dict) and not in_vm.SHOWN_IN:     # one window asks
            GLib.idle_add(lambda: self.ask_about_sound(uri) and False)      # after the menu knows the new VMs
        for v in result["vms"] if isinstance(result, dict) else ():
            if v["uuid"] in self.launched:
                if v["state"] == "running" or time.monotonic() > self.launched[v["uuid"]]:
                    del self.launched[v["uuid"]]
                else:
                    v["state"] = "starting"
        if uri in self.hosts and self.data.get(uri) != result:
            was = {v["uuid"]: v.get("crashed") for v in (self.data.get(uri) or {}).get("vms", ())} if isinstance(self.data.get(uri), dict) else {}
            for v in result["vms"] if isinstance(result, dict) else ():
                if v.get("crashed") and was.get(v["uuid"]) is False:
                    GLib.idle_add(self.message, f"{v['name']} crashed.", "QEMU, the program that runs the VM, broke down. Messages, below the VM's screen, says what is known about it.")
            before, self.data[uri] = self.vm_list(uri), result
            self.tell_titles(uri)
            if uri == gpu.URI and self.wall_cards[0] < 0:
                self.cards_of_vms()             # asked for now, so that Arrange and Move Programs know them when they open
            self.rebuild_tree()
            kind, *args = self.current.split("|")
            if kind in VM_NODES and args[0] == uri and not self.vm(*args[:2]):
                self.go(self.current)   # its VM was deleted: moves to the list
            elif self.live and self.current.startswith("vms|") and self.first_known() and not self.on_main():
                self.show_main()                # the start: the VMs are known now, and the first one shows
            elif self.not_there == uri and isinstance(result, dict) or \
                    self.current == f"vms|{uri}" and (not isinstance(before, list) or not isinstance(result, dict) or bool(before) != bool(result["vms"])):
                self.go(self.current)           # connected now, so the page that was asked for can open. Or gone, or the first VM, or the last
            elif self.on_overview():            # it changes in place, so that a question that is being typed stays
                self.fill_overview()
                self.changed()
            else:
                self.changed()

    def vm(self, uri, uuid):
        if far.is_far(uuid):
            return self.far_vm(uuid)
        d = self.data.get(uri)
        return next((v for v in d["vms"] if v["uuid"] == uuid), None) if isinstance(d, dict) else None

    def go(self, node, from_tree=False):
        """Open the page for a menu entry, and remember the one before it for the back arrow."""
        before, chosen = None if self.moving else self.place(), node.startswith("view|")
        self.keys_stay = self.following
        self.moving += 1
        try:
            self.open_page(node, from_tree)
        finally:
            self.moving -= 1
        if not self.moving:
            self.went_from(before, chosen)
            self.show_tab()

    keys_stay = False                           # the open page came up because the cursor in the list moved, so the list keeps the keyboard

    def give_keys(self, pane):
        """Let a display have the keyboard. Not while the person walks through the list of VMs or types a title there."""
        w = self.get_focus()
        if not (self.keys_stay and w is not None and any(w is t or w.is_ancestor(t) for t in (self.tree, self.dos_tree))):
            pane.grab()

    def open_page(self, node, from_tree):
        """Open a page. node: its id. from_tree: the click came from the menu, whose row is marked already. Ids that only stand for another page
        are turned into that page first."""
        kind, *args = node.split("|")
        if kind in VM_NODES and not self.vm(*args[:2]):
            if self.live and self.cursor_vm():                      # the VM was deleted in the meantime. Screens show, so that of the next one does
                self.pointed = None
                return self.open_page(f"screen|{'|'.join(self.cursor_vm())}", False)
            kind, node = "back", f"back|{args[0]}"
            args = args[:1]
        if kind == "xml":                       # the whole definition, which is the XML of the overview
            self.detail_xml = True
            node, from_tree = f"hardware|{args[0]}|{args[1]}|overview", False
        if kind == "back":
            node, from_tree = f"vms|{args[0]}", False
        if kind in ("vm", "own"):
            # A click on a VM shows its display, also when it is off. Its hardware used to fill this place as a wide table, which left
            # no room for the picture. It is now a narrow list beside the list of VMs, see Menu.short_rows().
            node, from_tree = "screen|" + "|".join(args), False
        if kind == "view":
            node, from_tree = self.choose_view(*args), False
        if not self.may_leave(lambda: self.go(node, from_tree)):
            self._mark_quietly()
            return
        self.keep_notes()                       # before the next page is made, which may show them
        for t in self.timers:
            GLib.source_remove(t)
        self.timers = []
        self.current = node
        debug.log.debug("Page %s", node)
        self.came_to(node)
        self.session_place(node)
        self.light_sound()
        # The list of VMs and the column beside it stay on every page. Networking, Computer and a new VM have a menu inside the left window.
        self.focus = self.focus_of(node)
        self.rebuild_tree()
        self.show_tab()
        if not from_tree:
            self._quiet = True
            self._mark(node)
            self._quiet = False
        kind, *args = node.split("|")
        self.not_there = None
        if kind in ("vms", "nets", "net", "pools", "create", "newnet", "virtualbox", "convert", "files", "cores") and not isinstance(self.data.get(args[0]), dict):
            kind, self.not_there = "hosterr", args[0]
            args = args[:1]                     # the page about the connection needs no more than which one it is
        try:
            make = getattr(self, "page_" + kind.replace("-", "_"))
            page = make(*args)
            self.ahead.page(make.__module__)
        except patient.Busy as e:
            page = self.page_busy(node, e.later)
        except core.libvirt.libvirtError as e:
            if kind not in VM_NODES or e.get_error_code() != core.libvirt.VIR_ERR_NO_DOMAIN:
                raise
            self.current = f"vms|{args[0]}"     # deleted since the last look
            page = self.page_vms(args[0])
        except Exception as e:                  # a fault in virtual-virtman. Without a page, the click would seem to do nothing
            debug.log.exception("The page %s", node)
            page = self.page_failed(node, e)
        if self.sound_canvas is not None and not self.sound_page():     # a live screen leaves the page before it in place, so the sound graph would keep the lists hidden
            self.sound_left(self.sound_canvas)
        self.programs_left()                    # the same for Move Programs. It does nothing while that page is open
        if page is not None:                    # live screens place themselves
            for c in self.page_slot.get_children():
                c.destroy()
            slim(page)
            self.page_slot.pack_start(page, True, True, 0)
            page.show_all()
            self.lift_actions(page)
            for fn in getattr(page, "after_show", []):
                try:
                    fn()
                except Exception:               # the page itself is there and has to come into sight
                    debug.log.exception("The first steps on the page %s", node)
                    self.say("Something on this page went wrong. The Debug report says what")
            self.fill_under()
            self.stack.set_visible_child_name("page")
        self.changed()

    def page_failed(self, node, e):
        """The page could not be made. This says so, in the place where the person looks for it."""
        p = Page("This page can't open now", f"Something went wrong in virtual-virtman itself: {e or type(e).__name__}. The Debug report has the details.")
        p.add_row(row(button("Try again", lambda: self.go(node), "suggested-action"), button("Debug report", lambda: self.go("debug"))))
        return p

    def page_busy(self, node, later):
        """libvirt does not answer now. The page opens by itself as soon as it does."""
        v = self.vm(*node.split("|")[1:3]) if node.split("|")[0] in VM_NODES else None
        p = Page("One moment" if not v else f"One moment, {v['name']} is busy",
                 "libvirt does not answer yet. That happens while a VM with a lot of memory or a graphics card starts, or when a disk is slow. "
                 "This page opens by itself as soon as there is an answer. You can use everything else meanwhile.")
        debug.log.info("libvirt is busy, %s waits", node)

        def look():
            if self.current != node:
                return False
            if later.done():
                self.go(node)
                return False
            return True
        GLib.timeout_add(300, look)
        return p

    def changed(self):
        """The selection or some VM state changed: update the title bar."""
        kind, *args = (self.current or "home").split("|")
        v = self.vm(*args[:2]) if len(args) >= 2 and kind in VM_NODES else None
        self.bar.set_subtitle(f"{v['name']}: {core.shown(v['state'])}" if v else None)
        if v:
            self.vm_state_seen(self.current, args[0], v)
        self.show_advice()


def installed():
    """The version in the program's folder, which an update replaces while an old window is still open."""
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "__init__.py")) as f:
            found = re.match(r'__version__ = "([\d.]+)"', f.read())
    except OSError:
        return ""                               # in the middle of an update
    return found[1] if found else ""


def main():
    """Start the program. Without a desktop it says what works there instead."""
    if "--version" in sys.argv:
        print(__version__)
        return 0
    if not Gtk.init_check(sys.argv)[0]:
        print("virtual-virtman needs a desktop. For passthrough help on a text console, run: "
              "sudo virtmenu-gpu help", file=sys.stderr)
        return 1
    core.small_reserves()
    GLib.set_prgname("virtmenu")
    tuning.apply(core.load_config()["tuned"])   # before anything else, because the log and the window use these values, too
    debug.start("in-vm" if in_vm.SHOWN_IN else "")
    if in_vm.SHOWN_IN:
        in_vm_pages.dress()
    Gtk.Window.set_default_icon_name("virtmenu")
    app = App()
    try:
        if not in_vm.SHOWN_IN:
            share.keep_running(__version__)     # after an update, the program in the background is the new one, too
            show_code.keep_running()            # the same for the one that shows a code to computers which want to connect
    except OSError as e:
        debug.log.warning("The mouse and keyboard for VMs: %s", e)
    seen = sys.excepthook

    def busy_or_wrong(kind, value, tb):
        if kind is patient.Busy:                # a button asked libvirt for something
            debug.log.info("libvirt is busy: %s", "".join(traceback.format_tb(tb)[-3:]))
            app.say(str(value))
        else:
            seen(kind, value, tb)
            if not issubclass(kind, KeyboardInterrupt):
                app.went_wrong(value)
    sys.excepthook = busy_or_wrong
    debug.watch(lambda fn: GLib.timeout_add(200, fn))
    redraw.start()                              # the desktop can forget to tell GTK to go on drawing
    Gtk.main()
    if app.again:
        os.execv(sys.executable, [sys.executable, *sys.argv])
    return 0
