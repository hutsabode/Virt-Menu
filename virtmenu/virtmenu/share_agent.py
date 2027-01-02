"""The program in the background that lets this computer's mouse and keyboard cross over to VMs. See share.py."""
import fcntl
import os
import signal
import socket
import time

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

from . import __version__, copying, debug, gpu, share, share_desk, share_options  # noqa: E402
from .debug import log  # noqa: E402
from .distro import HOST  # noqa: E402
from .scancodes import SCANCODES  # noqa: E402
from .share import SILENT  # noqa: E402
from .share_cover import Cover  # noqa: E402
from .share_foreign import Others  # noqa: E402
from .share_input import Capture, Direct  # noqa: E402

BUTTONS = {0x110: 1, 0x112: 2, 0x111: 3, 0x113: 4, 0x114: 5}
SCROLL_LOCK, F11 = 70, 87
MODIFIERS = {29, 42, 54, 56, 58, 69, 97, 100, 125, 126}


class Guest(share.Line):
    """The connection to the helper in one VM. Whatever it says is checked, because a VM is not trusted."""

    def __init__(self, agent, uuid, sock):
        self.agent, self.uuid, self.known, self.swapped = agent, uuid, False, share_options.Swapped()
        super().__init__(sock)

    def _take(self):
        """Take all complete messages out of what has arrived. A message can come in pieces, so what is incomplete stays for the next time.

        The VM is not trusted: it has to say hello first, only copied text may have contents, and sizes that cannot be are refused. The caller
        then closes the connection."""
        if not self.known:
            if len(self.read) < 8:
                return
            if self.read[:8] != share.HELLO:
                raise ValueError("this is not the helper")
            self.known = True
            del self.read[:8]
        while len(self.read) >= share.HEAD.size:
            kind, a, b, size = share.HEAD.unpack_from(self.read)
            if size > (share.MOST_TEXT if kind == share.TEXT else 0):
                raise ValueError(f"unexpected message {kind} of {size} bytes")
            if len(self.read) < share.HEAD.size + size:
                return
            data = bytes(self.read[share.HEAD.size:share.HEAD.size + size])
            del self.read[:share.HEAD.size + size]
            self.heard = time.monotonic()
            if kind == share.SCREEN:
                if not (0 < a <= 65536 and 0 < b <= 65536):
                    raise ValueError("impossible size")
                self.size = (a, b)
                log.info("Sharing the mouse: %s has %d x %d", self.agent.name(self.uuid), a, b)
                self.agent.changed()
            elif kind == share.TEXT:
                self.agent.text_from(self, data.decode("utf-8", "replace").replace("\0", ""))
            elif kind != share.BEAT:
                raise ValueError(f"unexpected message {kind}")

    def gone(self, why):
        log.info("Sharing the mouse: %s is gone: %s", self.agent.name(self.uuid), why)
        self.agent.lost(self)

    # -- what the agent wants of it. share_foreign.Foreign has the same

    def beat(self):
        self.send(share.packed(share.BEAT))

    def enter(self, pointer, _mask=0):
        self.send(share.packed(share.ENTER))
        self.move(pointer)

    def leave(self, texts):
        self.send(share.packed(share.LEAVE, int(texts)))

    def move(self, pointer):
        self.send(share.packed(share.TO, *pointer.place()))

    def by(self, x, y):
        self.send(share.packed(share.BY, x, y))

    def click(self, button, down):
        self.send(share.packed(share.BUTTON, button, int(down)))

    def scroll(self, right, down):
        self.send(share.packed(share.WHEEL, -down, right))

    def press(self, code, down, what=0, _mask=0, again=False):  # noqa: ARG002
        """The helper gets the key that the person wants in its place, or none."""
        code = self.swapped.key(code, down, what, share_options.of(self.agent.config, self.uuid)["keys"])
        if code is not None:
            self.send(share.key_message(code, down, SCANCODES))

    def text(self, data):
        self.send(share.packed(share.TEXT, data=data))


class Agent:
    """Knows which VMs are there, where each screen stands, and who has the mouse. Everything runs in one main loop without threads, so that no two
    things happen at once."""
    def __init__(self, stop):
        """stop: ends the program. The settings are watched as a file, because the window that changes them is another program, which may also be
        closed."""
        self.stop, self.config = stop, share.load()
        self.others = Others(self)
        self.covered = set()                    # the VMs whose monitors all belong to this computer's desktop now, see share_desk.away()
        self.desk, self.desk_seen = share_desk.Desk(), None         # the monitors that stand on the desk, and what the file about them was like
        self.guests, self.doors, self.capture = {}, {}, None        # uuid -> Guest, address here -> (socket, source)
        self.inside = self.pointer = None       # the VM that has the mouse
        self.locked, self.state, self.trouble, self.said = False, "waiting", "", None
        self.repeat, self.retry_at, self.retries, self.away = 0, 0.0, 0, set()
        self.no_direct = False                  # GNOME's own interface failed, so the portal has to do until the person chooses again
        self.home = share_options.for_all(self.config)["lock_start"]     # the mouse stays on this computer
        self.restart = False                    # main() begins anew after the end
        self.gate, self.waiting, self.timer = share_options.Gate(), None, 0     # see on_entered
        self.fingers = {}                       # modifier keys that are down on the screen with the mouse: {key: how X11 names it}
        self.hot = {}                           # hotkeys that are down: {key: what is to be done when it comes up}
        self.texts = {}                         # uuid -> what was copied last on either side, so that nothing goes back and forth
        self.clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD) if Gdk.Display.get_default() else None
        # virtual-virtman's window leaves copy and paste to us while we run, since the helpers call only one port. See copying.py.
        self.copies = copying.Copies(self.guest_at, self.clipboard, self.texts)
        self.cover = Cover()                    # hides our own pointer while another screen has the mouse
        self.told_at = 0.0                      # when the window said something last
        self.ear = None                         # main() opens it, once it is sure that we are the only one
        self.monitor = Gio.File.new_for_path(share.config_path()).monitor_file(Gio.FileMonitorFlags.WATCH_MOVES, None)
        self.monitor.connect("changed", lambda *_: self.reload())
        self.still = 0                          # the number of the share.Still for which no edge is watched now
        self.quiet = Gio.File.new_for_path(share.still_path()).monitor_file(Gio.FileMonitorFlags.WATCH_MOVES, None)
        self.quiet.connect("changed", lambda *_: self.look_if_still())
        GLib.timeout_add(500, self.tick)
        self.tick()

    def guest_at(self, address):
        """The connection to the VM at this address, whether its mouse is shared or not."""
        uuid = next((u for u, v in self.config["vms"].items() if v["address"] == address), address)
        return self.guests.get(uuid)

    def on_window(self, front, _shown):
        """virtual-virtman's window says which VM has the keyboard there, and whose screen is open."""
        self.told_at = time.monotonic()
        self.copies.look(front)

    def name(self, uuid):
        return self.config["vms"].get(uuid, {}).get("name", "a VM")

    # -- what is chosen, and the VMs that are here

    def reload(self):
        """The settings file changed. Only what is different is acted on, so that a VM that has the mouse keeps it while the person moves another
        screen in the grid."""
        old, self.config = self.config, share.load()
        if self.config == old:
            return
        if self.config["asked"] != old["asked"]:
            self.state, self.trouble, self.retry_at, self.retries = "waiting", "", 0.0, 0
        if self.config["unasked"] != old["unasked"]:            # the other way counts at once, also while Ubuntu's question is open
            self.leave()
            if self.capture:
                self.capture.stop()
            self.capture, self.no_direct = None, False
            self.state, self.trouble, self.retry_at, self.retries = "waiting", "", 0.0, 0
        if self.config["freed"] > old["freed"]:
            self.home = not self.home
            if self.home:
                self.leave()
        for uuid, guest in list(self.guests.items()):
            if self.config["vms"].get(uuid, {}).get("address") != old["vms"].get(uuid, {}).get("address"):
                guest.close("not chosen any more")
            elif any(v["address"] == uuid for v in self.config["vms"].values()):
                guest.close("its mouse is shared from now on")          # it was only here for copy and paste, and calls again
        if self.inside and self.inside.uuid not in self.config["vms"]:
            self.leave()
        if not share.wanted(self.config):
            self.stop()
        self.others.look()
        for guest in self.others.guests:
            if guest.uuid:
                guest.tell_options()
        self.changed()

    def tick(self):
        """Twice a second: open and close the doors for the VMs, tell everyone that we are alive, and take the mouse back from a VM that does not
        answer any more. Without that, a VM that hangs would keep the person's mouse."""
        hosts = {v["address"].rpartition(".")[0] + ".1" for v in self.config["vms"].values() if v["address"]}
        hosts |= {network + "1" for network in gpu.LINK_WAYS.values()}          # so that a new helper is noticed, and its VM gets a square
        if time.monotonic() - self.told_at > share.SILENT:
            self.copies.look("")                # the window is gone without a word
        for host in set(self.doors) - hosts:
            door, source = self.doors.pop(host)
            GLib.source_remove(source)
            door.close()
        for host in hosts - set(self.doors):
            try:
                door = socket.create_server((host, share.PORT), backlog=4)
            except OSError as e:                # the private network starts with the first VM
                if host not in self.away:
                    self.away.add(host)
                    log.info("Sharing the mouse: %s is not there yet: %s", host, e)
                continue
            door.setblocking(False)
            self.away.discard(host)
            self.doors[host] = door, GLib.io_add_watch(door.fileno(), GLib.PRIORITY_DEFAULT, GLib.IOCondition.IN, self._called, door)
            log.info("Sharing the mouse: waiting for VMs at %s", host)
        self.look_at_desk()
        self.look_if_still()                    # also when it is over because its window ended
        for guest in list(self.guests.values()):
            if isinstance(guest, Guest):
                guest.beat()
        self.others.tick(self.config["others"])
        if self.inside and not self.inside.alive():
            log.warning(f"Sharing the mouse: %s does not answer, so {HOST} gets the mouse back.", self.name(self.inside.uuid))
            self.leave(gone=True)
        self.changed()
        return True

    def _called(self, _fd, _condition, door):
        """Someone knocks at a door. The doors are on the private network, where only the VMs are that virtual-virtman put there. One that is not in the grid is let in
        as well: the window sees it in the status and gives it a square (share_others_pages.place_new), and copy and paste needs it. The mouse goes only
        to those in the grid. A second call of the same VM replaces the first, because its helper has then started again and the old connection is dead."""
        try:
            sock, peer = door.accept()
        except OSError:
            return True
        uuid = next((u for u, v in self.config["vms"].items() if v["address"] == peer[0]), peer[0])
        if uuid in self.guests:
            self.guests[uuid].close("it called again")
        self.guests[uuid] = Guest(self, uuid, sock)
        return True

    def spots(self, all_of=False):
        """What is where in the grid now. all_of: also what the pointer reaches on the desk instead, for the hotkeys. Whatever is off or hangs is not there, so the pointer passes over it. A VM that is in the grid twice counts
        once, or the pointer would cross the same screen twice and never come to what stands behind it."""
        vms = self.config["vms"]
        here = {u: g for u, g in self.guests.items() if u in vms and g.alive()}
        twice = share.doubles(vms, here)
        # What stands on the desk is reached there, and not on a second way through the grid. Only the one that has the mouse keeps its square, for what is behind it
        if not all_of:
            twice = {*twice, *self.covered, *(u for u in self.on_desk() if not self.inside or self.inside.uuid != u)}
        return {share.HERE: share.HERE, **{tuple(vms[u]["spot"]): g for u, g in here.items() if u not in twice}}

    # -- the monitors on the desk, see share_desk.py

    def look_if_still(self):
        """A window is about to change this computer's monitors, or is done with that, see share.Still."""
        asked = share.held_still()
        if asked == self.still:
            return
        self.still, before = asked, self.still
        if not asked:
            log.info("Sharing the mouse: the monitors stand still again")
            if self.capture:
                self.capture.resume()
        elif before and not self.quieted:       # the desktop hasn't answered for the one before yet, and its answer is good for both
            return
        elif not before and self.capture:
            log.info("Sharing the mouse: no edge is watched while the monitors change")
            self.quieted = 0                    # until the desktop has really done it, the window must wait
            self.waiting = None                 # a push against the edge that wasn't decided yet
            self.capture.pause(self.now_quiet)
            self.leave()                        # after it, see there. This only tells the VM and shows our own pointer
            return
        self.now_quiet()

    quieted = 0                                 # the number that the window hears, once nothing is watched any more

    def now_quiet(self):
        self.quieted = self.still
        self.changed()

    def look_at_desk(self):
        """Read the file when it is a new one. The pointer can be out there at that moment, and then goes on from the same monitor if that is still in it."""
        try:
            seen = os.stat(share_desk.path())
            seen = seen.st_mtime_ns, seen.st_ino, seen.st_size
        except OSError:
            seen = None
        if seen == self.desk_seen:
            return
        self.desk_seen = seen
        self.desk, self.covered = share_desk.Desk(*share_desk.load()), share_desk.away()
        if self.inside and self.inside.uuid in self.covered:
            self.leave()                        # its only monitor has just become a part of this desktop, and the pointer would be lost under the cover
        log.info("Sharing the mouse: %d monitors of VMs stand on the desk", len(self.desk.others))
        if self.inside and isinstance(self.pointer, share_desk.Pointer):
            old = self.pointer.spot
            spot = next((s for s in self.desk.others if s.vm == old.vm and s.at == old.at), None)
            if spot:
                self.pointer.spot = spot
            else:
                self.leave()

    def on_desk(self):
        """{uuid: Guest} of the VMs whose monitors the pointer can go to now. Only VMs of the grid: one that was removed there does not get the mouse on any way."""
        if not self.desk.others or not self.capture or not self.desk.fits([tuple(z) for z in self.capture.zones]):
            return {}
        return {u: g for u, g in self.guests.items() if u in self.config["vms"] and u in self.desk.vms() and g.alive()}

    def on_entered_desk(self, side, x, y):
        """The pointer went out where a VM's monitor stands. No delay and no double tap here, whatever is chosen for the grid: these monitors are to be like those of
        this computer, and between those nobody has to wait."""
        there = self.on_desk()
        to = None if self.home or self.dragging() else self.desk.beside(side, x, y, there)
        self.way, self.back, self.by_desk = (side, 0.5), self.desk.home(x, y), True
        if not to:
            self.capture.release(at=self.back)
            return
        # self.back stays as it is until the pointer comes home on another way, for when the VM ends or the person takes the mouse back
        self.enter(there[to[0].vm], None, 0.5, share_desk.Pointer(*to))

    def move_on_desk(self, dx, dy):
        """The pointer is on a VM's monitor on the desk. Move it there, to the next monitor, or home."""
        now, there = self.pointer.spot, self.on_desk()
        x, y = self.pointer.at[0] + dx, self.pointer.at[1] + dy
        spot, x, y = self.desk.find(x, y, now, there)
        if spot is now or spot.vm != now.vm:
            pushed = self.pointer.move(dx, dy)
            # What is dragged stays in its VM, and so does a mouse in a corner that the person has closed for this VM
            if spot is not now and (self.held or pushed and self.dead_corner(*pushed[0])):
                pushed, spot = [], now
                x, y = self.pointer.at
        if spot.vm == share.HERE:
            self.back = self.desk.home(x, y)
            self.leave()
        elif spot.vm != now.vm:
            log.debug("Sharing the mouse: on to the next monitor on the desk")
            self.let_go()
            self.enter(there[spot.vm], None, 0.5, share_desk.Pointer(spot, x, y))
        else:
            self.pointer.spot, self.pointer.at = spot, (x, y)
            for side, along in () if self.held or spot is not now else pushed:      # no monitor there, but a computer of the grid can be
                if self.push(side, along):
                    return
            if self.gate.side and self.pointer.from_edge(self.gate.side) > self.gate.FAR:
                self.gate.away()
            self.inside.move(self.pointer)

    def dead_corner(self, side, along):
        """Whether the pointer is in a corner of the VM's screen that the person closed, so that nothing there leads out by mistake."""
        mine = share_options.of(self.config, self.inside.uuid)
        return share_options.corner_at(side, along, getattr(self.pointer, "size", self.inside.size), mine["corner"]) in mine["corners"]

    by_desk = False                             # whether the mouse left this computer over an edge of the desk, and not of the grid
    back = None                                 # the place on this computer's screens where the pointer comes back from the desk

    def lost(self, guest):
        """A connection ended. It may be an old one that was replaced already, so the VM is only forgotten when it is really its present one."""
        if self.guests.get(guest.uuid) is guest:
            del self.guests[guest.uuid]
        if self.inside is guest:
            log.info(f"Sharing the mouse: {HOST} gets the mouse back, because %s is gone", self.name(guest.uuid))
            self.leave(gone=True)
        self.changed()

    def changed(self):
        """Watch the edges where a VM is, and tell virtual-virtman's window what is going on. Whoever gives the mouse to a screen or takes it back ends up
        here, so this is also where our own pointer disappears and comes back. While the mouse only waits at the edge it is still ours, and in sight."""
        if self.inside and self.capture:
            self.cover.show(self.capture.hit, self.capture.zones)
        else:
            self.cover.hide()
        spots = self.spots()
        if self.inside and self.inside.uuid in self.on_desk():     # its square counts only for the way on from there. The edges here stay the same, or they would all be set up anew
            spots = {s: g for s, g in spots.items() if g is not self.inside}
        here = [side for side in share.SIDES if share.neighbour(spots, share.HERE, side)]
        desk = {u for u, g in self.guests.items() if u in self.config["vms"] and u in self.desk.vms() and g.alive()}
        if (here or desk) and not self.capture and self.state in ("waiting", "again") and time.monotonic() >= self.retry_at:
            direct = self.config["unasked"] and not self.no_direct
            self.state, self.capture = "starting" if direct else "asking", (Direct if direct else Capture)(self.heard)
            self.capture.paused = bool(self.still)
            self.capture.start()
        if self.capture:
            mine = self.config["own"].get(share_options.HERE)
            full, arranged = share.filled(), share.arranged()
            # Monitors that stand on the desk are like this computer's own, so the mouse also reaches them out of full screen. Only the grid stays closed then
            keeps = share.kept() if full and not arranged else ()
            ways = self.desk.ways_out(self.on_desk(), keeps) if not self.home and keeps is not None else ()
            self.capture.use([] if self.home else here, full, {c: mine["corner"] for c in mine["corners"]} if mine else None, ways)
        status = {"pid": os.getpid(), "version": __version__, "still": self.quieted, "state": self.state, "trouble": self.trouble, "locked": self.locked, "home": self.home,
                  "inside": self.inside.uuid if self.inside else None,
                  "fits": not self.desk.others or not self.capture or self.desk.fits([tuple(z) for z in self.capture.zones]),       # for the window's text about a mouse that doesn't cross
                  "others": self.others.status() if self.config["others"] else {},
                  "vms": {u: g.size for u, g in self.guests.items() if g.alive()}}
        if status != self.said:
            self.said = status
            share.say(status)

    # -- what the desktop hands over

    def heard(self, what, *args):
        getattr(self, "on_" + what)(*args)

    def on_ready(self):
        log.info("Sharing the mouse: the desktop allows it")
        self.state, self.trouble, self.retries = "ready", "", 0
        self.changed()

    def on_refused(self):
        log.info("Sharing the mouse: not allowed")
        self.state, self.capture = "refused", None
        self.changed()

    def on_broken(self, text):
        """The desktop took the permission to catch the mouse away, or it failed. Try again after five seconds, three times, and then only when the
        person asks, or the desktop's question would come up for ever."""
        early, self.capture = self.state == "starting", None
        if self.inside:
            self.leave()
        if early:                               # without the question it never began, so ask after all
            log.warning("Sharing the mouse: this desktop has no way without its question: %s", text)
            self.no_direct, self.state, self.retry_at = True, "waiting", 0.0
            GLib.idle_add(lambda: self.changed() and False)     # not from inside the old capture's own call
            return
        self.retries += 1
        self.state, self.trouble = "again" if self.retries < 4 else "broken", text
        self.retry_at = time.monotonic() + 5
        self.changed()

    def on_entered(self, side, along):
        """The pointer pushed against an edge of this computer's screens. If a screen stands there, it gets the mouse, at the same height.
        Otherwise the desktop gets it back at once. side: which edge. along: how far along it, from 0 to 1."""
        guest = share.neighbour(self.spots(), share.HERE, side)
        if not guest or self.home or self.dragging():
            self.capture.release(side, along)
            return
        if not self.may_cross(side):
            self.wait(side, along)
            return
        self.way, self.by_desk = (side, along), False
        self.enter(guest, share.OPPOSITE[side], along)

    NEARBY = 60                                 # pixels. The X server hears of a fast pointer a moment later than the edge does

    def dragging(self):
        """Whether a mouse button is down on this computer while the pointer hits the edge. GNOME gives us the mouse all the same. Then the button would come up on the
        other screen, and the window here, or the VM in full screen, would go on dragging. So the pointer stays, like it does on a VM's screen.

        GNOME does not tell us the buttons. The X server knows them for its windows, and virtual-virtman's window is one. When its pointer is not where the edge was hit, the
        mouse is over some other window, and what the X server says is old. A drag there is not noticed."""
        display = Gdk.Display.get_default()
        if not display or not self.capture.hit:
            return False
        mouse = display.get_default_seat().get_pointer()
        _w, x, y, mask = display.get_default_screen().get_root_window().get_device_position(mouse)
        down = mask & (Gdk.ModifierType.BUTTON1_MASK | Gdk.ModifierType.BUTTON2_MASK | Gdk.ModifierType.BUTTON3_MASK)
        return bool(down) and max(abs(x - self.capture.hit[0]), abs(y - self.capture.hit[1])) <= self.NEARBY

    def may_cross(self, side):
        """Ask the gate, with what the person chose for all screens."""
        chosen = share_options.for_all(self.config)
        return self.gate.push(side, time.monotonic(), chosen["delay"] / 1000, chosen["tap"] / 1000)

    # From this computer, the desktop only tells us that the pointer hit an edge, and gives us mouse and keyboard at once. So for a delay or a double
    # tap we keep them for a moment, with the pointer standing at the edge, and see what the hand does. They go back as soon as it moves away from the
    # edge, clicks or types.

    def wait(self, side, along):
        self.waiting = [side, along, 0.0]       # the last is how far the hand moved away from the edge
        self.set_timer()

    def set_timer(self):
        """Look again after the delay, or soon when only a double tap counts: nothing comes from standing still then, and the keyboard is missing."""
        self.stop_timer()
        self.timer = GLib.timeout_add(share_options.for_all(self.config)["delay"] or 150, self.waited)

    def stop_timer(self):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0

    def stop_waiting(self):
        """Give mouse and keyboard back to this computer, where the hand has moved the pointer."""
        self.stop_timer()
        waiting, self.waiting = self.waiting, None
        if waiting and self.capture:
            self.capture.release(waiting[0], waiting[1])

    def waited(self):
        """The delay is over. The pointer crosses if it is still at the edge."""
        self.timer = 0
        if self.waiting:
            side, along, _away = self.waiting
            guest = share.neighbour(self.spots(), share.HERE, side)
            if guest and self.gate.since is not None and self.may_cross(side):
                self.waiting, self.way, self.by_desk = None, (side, along), False
                self.enter(guest, share.OPPOSITE[side], along)
            else:
                self.stop_waiting()
        elif self.inside and self.gate.since is not None and not self.locked and not self.held:
            self.push(self.gate.side, self.pointer.along(self.gate.side))
        return False

    def moved_waiting(self, dx, dy):
        """The hand moves while the pointer stands at the edge of this computer."""
        side, along, away = self.waiting
        right, down = share.SIDES[side]
        along += self.capture.along(side, dx * abs(down) + dy * abs(right))
        self.waiting = [side, min(max(along, 0.0), 1.0), max(away - dx * right - dy * down, 0.0)]
        if self.waiting[2] >= self.gate.FAR:
            self.gate.away()
            self.stop_waiting()
        elif self.gate.since is None:           # only a double tap: each movement gives it another moment
            self.set_timer()

    def enter(self, guest, side, along, pointer=None):
        """The pointer comes into a VM at one of its sides, or into the middle when a hotkey brings it there (side is None). pointer: a place on the desk instead."""
        self.stop_timer()
        self.gate.forget()
        if not pointer and guest.uuid in self.on_desk():        # from the grid or by a hotkey into a VM whose monitors stand on the desk
            pointer = self.desk.enter(guest.uuid, side, along)
            self.back = self.desk.home(*pointer.at)
        self.inside, self.pointer, self.locked = guest, pointer or share.Pointer(side or "left", guest.size, along), False
        if side is None and not pointer:
            self.pointer.x = guest.size[0] / 2
        guest.enter(self.pointer, self.capture.keys.mask() if self.capture.keys else 0)
        if self.config["text"] and self.clipboard:
            count = self.copied                 # what comes from the VM before, a moment from now, is newer than this
            self.clipboard.request_text(lambda _c, text: self.copied == count and self.text_to(guest, text))
        self.changed()

    def on_taken_back(self):
        """Super+Shift+Escape, or the screen was locked. The desktop has mouse and keyboard already."""
        self.stop_timer()
        self.waiting = None
        self.gate.forget()
        self.leave()

    def leave(self, side=None, along=0.0, gone=False):
        """Ubuntu gets the mouse and keyboard, at one side of its screens, or where they went out. gone: the VM doesn't answer any more, so its edge goes as well, see share_input.Capture.drop()."""
        self.stop_waiting()
        self.gate.forget()
        self.hot = {}
        desk = (self.by_desk or isinstance(self.pointer, share_desk.Pointer)) and not side
        if self.let_go() and self.capture and not (gone and self.capture.drop()):
            if desk and self.back:
                self.capture.release(at=self.back)
            else:
                self.capture.release(*((side, along) if side else self.way))
        self.changed()

    def let_go(self):
        """The VM loses the mouse. The helper lets go of every key by itself. Returns whether it had it."""
        guest, self.inside = self.inside, None
        self.stop_repeating()
        self.locked, self.held, self.fingers = False, frozenset(), {}
        if not guest:
            return False
        guest.left = time.monotonic()
        guest.leave(self.config["text"])
        return True

    def on_moved(self, dx, dy):
        """The mouse moved while a VM has it. When the pointer leaves the VM's screen, it goes to whatever stands there: this computer, or straight
        on to the next VM.

        Locked in, for games, the VM gets the movement instead of a place. The movement comes in parts of a pixel, so the rest is kept for the
        next time, or slow movements would be lost. While a button is held the pointer stays, so that a window can be dragged against the edge."""
        if not self.inside:
            if self.waiting:
                self.moved_waiting(dx, dy)
            return
        if self.locked and not share_options.for_all(self.config)["relative"]:
            self.pointer.move(dx, dy)           # it stops at the edges
            self.inside.move(self.pointer)
            return
        if self.locked:
            self.rest = self.rest[0] + dx, self.rest[1] + dy
            x, y = int(self.rest[0]), int(self.rest[1])
            self.rest = self.rest[0] - x, self.rest[1] - y
            if x or y:
                self.inside.by(x, y)
            return
        if isinstance(self.pointer, share_desk.Pointer):
            self.move_on_desk(dx, dy)
            return
        pushed = self.pointer.move(dx, dy)
        if self.gate.side and self.pointer.from_edge(self.gate.side) > self.gate.FAR:
            self.gate.away()
        for side, along in () if self.held else pushed:
            if self.push(side, along):
                return
        self.inside.move(self.pointer)

    def push(self, side, along):
        """The pointer is pushed against a side of the VM's screen. Returns whether it went to what stands there."""
        # From a computer of the grid, a VM on the desk is a neighbour like any other. From the desk it is not, because there it stands where its monitor stands
        there = share.neighbour(self.spots(not isinstance(self.pointer, share_desk.Pointer)), tuple(self.config["vms"][self.inside.uuid]["spot"]), side)
        if there == share.HERE and isinstance(self.pointer, share_desk.Pointer):
            return False                        # this computer's monitors stand on the desk, and none is here
        if not there or self.dead_corner(side, along):
            return False
        if not self.may_cross(side):
            if self.gate.since is not None and not self.timer:
                self.set_timer()
            return False
        self.cross(there, share.OPPOSITE[side], along)
        return True

    def cross(self, there, side=None, along=0.5):
        """The mouse goes to this computer or to the next screen, at one of its sides or into the middle."""
        if there == share.HERE:
            self.leave(side, along)
        elif there is not self.inside:          # straight on to the next one
            self.let_go()
            self.enter(there, side, along)

    way = "right", 0.5                          # where the pointer went out of Ubuntu's screens
    copied = 0                                  # how often text came from a VM
    held = frozenset()                          # mouse buttons that are down: what is dragged stays in the VM
    rest = (0.0, 0.0)

    def on_click(self, button, down):
        if self.waiting:
            self.stop_waiting()
        if self.inside and button in BUTTONS:
            self.held = self.held | {button} if down else self.held - {button}
            self.inside.click(BUTTONS[button], down)

    def on_scrolled(self, right, down):
        if self.waiting:
            self.stop_waiting()
        if self.inside:
            self.inside.scroll(right, down)

    def on_key(self, code, down, what=0, mask=0):
        """A key for the VM that has the mouse. Scroll Lock is ours: it locks the mouse in and frees it. A key that stays down is repeated from
        here, after half a second and then 30 times a second, like a keyboard does."""
        if not self.inside:
            if self.waiting:
                self.stop_waiting()
            return
        self.stop_repeating()
        if self.hotkey(code, down, mask):
            return
        if code == F11 and share.filled() and isinstance(self.pointer, share_desk.Pointer):
            if down:                            # F11 ends full screen, and virtual-virtman's window hears it only while the mouse is here. So the way out begins with this
                self.leave()
            return
        if code == SCROLL_LOCK and not share_options.for_all(self.config)["lock_off"]:
            if down:
                self.lock(not self.locked)
            return
        if code in MODIFIERS and down:
            self.fingers[code] = what
        else:
            self.fingers.pop(code, None)
        self.inside.press(code, down, what, mask)
        if down and code not in MODIFIERS:      # Windows does not repeat keys that a program presses. Linux ignores ours
            def again():
                self.repeat = GLib.timeout_add(33, more)
                return False

            def more():
                if self.inside:
                    self.inside.press(code, True, what, mask, again=True)
                return self.inside is not None
            self.repeat = GLib.timeout_add(500, again)

    def lock(self, on):
        """Lock the mouse into the screen that has it, or free it."""
        self.locked, self.rest = on, (0.0, 0.0)
        log.info("Sharing the mouse: %s", "locked into the VM" if on else "free again")
        self.changed()

    # -- hotkeys. They count while the mouse is on another screen. On this computer the desktop gives no program all keys

    def hotkey(self, code, down, mask):
        """Do what the person chose for this key. Returns whether it is a hotkey, which the other screen then does not get. Several can have the same
        key, and all of them count."""
        if not down:
            if code not in self.hot:
                return False
            for h in self.hot.pop(code):
                self.do(h)
            return True
        found = [h for h in share_options.for_all(self.config)["hotkeys"] if h["key"]["code"] == code and h["key"]["mods"] == mask & share_options.THOSE]
        if not found:
            return code in self.hot
        self.hot[code] = [h for h in found if h["up"]]
        for h in found:
            if not h["up"]:
                self.do(h)
        return True

    def do(self, h):
        """One action of a hotkey. A screen that is off or gone is passed over."""
        what, spots = h["do"], self.spots(True)
        if what == "restart":
            self.restart = True
            self.stop()
        elif what in ("lock", "unlock", "toggle"):
            if self.inside:
                self.lock(what == "lock" or what == "toggle" and not self.locked)
        elif what in share_options.WITH_KEYS:
            for guest in self.guests_for(h["to"]):
                # The modifiers of the hotkey itself are still down there. Ctrl+Alt+F4 that types Shift+Delete would become Ctrl+Alt+Shift+Delete,
                # which Deskflow even drops. So they come up first, and go down again afterwards, because the fingers are still on them.
                held = list(self.fingers.items()) if guest is self.inside else []
                for down in (False, True):
                    for code, name in held:
                        guest.press(code, down, name, 0)
                    if not down:
                        self.type_keys(guest, what, h["keys"])
        elif self.inside:
            now = tuple(self.config["vms"][self.inside.uuid]["spot"])
            if what == "side" and h["to"] in share.SIDES:
                there, side = share.neighbour(spots, now, h["to"]), share.OPPOSITE[h["to"]]
            elif what == "next":                # from left to right and from top to bottom, and then again from the start
                order, side = sorted(spots, key=lambda s: (s[1], s[0])), None
                there = spots[order[(order.index(now) + 1) % len(order)]] if now in order else share.HERE
            else:
                side = None
                there = share.HERE if h["to"] == share_options.HERE else next((g for g in spots.values() if g != share.HERE and g.uuid == h["to"]), None)
            if there:
                self.cross(there, side)

    def guests_for(self, to):
        """The screens that the keys of a hotkey go to: all, one, or the one that has the mouse."""
        if to == share_options.EVERY:
            return [g for s, g in self.spots(True).items() if s != share.HERE]
        guest = self.guests.get(to) if to else self.inside
        return [guest] if guest and guest.alive() else []

    @staticmethod
    def type_keys(guest, what, keys):
        """Press and release a key with its modifiers there. They come up in the opposite order, like fingers do it."""
        order, mask = [], 0
        for _role, bit, code, name in share_options.MODIFIERS:
            if keys["mods"] & bit:
                order.append((code, name, mask))
                mask |= bit
        order.append((keys["code"], keys["what"], mask))
        for down in (True, False):
            if what != ("release" if down else "press"):
                for code, name, held in order if down else reversed(order):
                    guest.press(code, down, name, held)

    def stop_repeating(self):
        """End the repeating of a key. The timer may just have ended by itself, and removing it then would be an error, so it is looked up first."""
        if self.repeat:
            source = GLib.MainContext.default().find_source_by_id(self.repeat)
            if source:
                source.destroy()
            self.repeat = 0

    # -- copied text

    def text_to(self, guest, text):
        if text and len(data := text.encode("utf-8", "replace")) <= min(guest.most, share_options.for_all(self.config)["most"] << 20) and self.texts.get(guest.uuid) != text:
            self.texts[guest.uuid] = text
            guest.text(data)

    def text_from(self, guest, text):
        """Only right after the mouse was in the VM, or its screen in virtual-virtman had the keyboard. At other times, a VM has no business with what is
        copied here."""
        if self.copies.take(guest, text):
            return
        if self.inside is not guest and time.monotonic() - guest.left > SILENT:
            return
        if text and self.config["text"] and self.clipboard and self.texts.get(guest.uuid) != text:
            self.texts[guest.uuid], self.copied = text, self.copied + 1
            self.clipboard.set_text(text, -1)
            if self.inside and self.inside is not guest:        # the mouse went on to the next one already
                self.text_to(self.inside, text)

    def close(self):
        """The program ends: the VMs are told, the desktop gets its mouse back, and the status file goes, so that no window believes that we still
        run."""
        for guest in list(self.guests.values()):
            guest.close("virtual-virtman stops sharing")
        self.others.close()
        if self.capture:
            self.capture.stop()
        try:
            os.unlink(share.status_path())
        except OSError:
            pass


def main():
    """Runs until nothing is shared any more or it is told to stop. A locked file makes sure that there is only one, because two would fight over
    the mouse. Returns the exit code."""
    debug.LOG = os.path.join(debug.FOLDER, "share.log")
    debug.start()
    lock = open(share.status_path() + ".lock", "w", encoding="utf-8")
    for _ in range(30):                         # the one from before an update may still be on its way out
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except OSError:
            time.sleep(0.1)
    else:
        return 0
    if not share.wanted(share.load()):
        return 0
    loop = GLib.MainLoop()                      # not Gtk.main: on its way out, that can wait for the desktop for ever
    agent = Agent(loop.quit)
    try:
        agent.ear = copying.listen(agent.on_window)
    except OSError as e:                        # the mouse is shared all the same
        log.warning("Copy and paste: the window cannot reach us: %s", e)
    for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        GLib.unix_signal_add(GLib.PRIORITY_HIGH, s, loop.quit)
    loop.run()
    agent.close()
    Gio.bus_get_sync(Gio.BusType.SESSION).flush_sync()
    if agent.restart:                           # in the same process, whose lock ends with the old program
        log.info("Sharing the mouse: starting again")
        lock.close()
        os.execv(share.AGENT, [share.AGENT])
    return 0
