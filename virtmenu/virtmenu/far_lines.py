"""Keeps the lines to the computers that were connected with far_mesh.put_in() or far_hand.py. No GTK here.

Each helper calls by itself, straight over the network, which is the quick way. When none has called a few seconds after its computer came on, this goes there through the MeshCentral server. That
always works when the computer's own screen can be seen, also from another network, but everything passes through that server. So while nothing shows there, such a line is given up now and then,
and the helper tries the quick way again. Nothing of this can be seen by the person, except in the words on the page."""
import base64
import socket
import struct
import threading
import time

from . import far, far_drives, far_hand, lend
from .debug import log
from .mesh import MeshError

STRAIGHT, RELAY = "straight", "through MeshCentral"
SOONEST, LATEST = 10, 60                        # seconds between two tries through MeshCentral
AGAIN, SELDOM = 60, 3600                        # seconds until a line through MeshCentral is given up for a try of the quick way: at first, and at most


QUICK = 3                                       # seconds that such a try gets


class State:
    """Of one computer."""
    way, where, since, trouble = "", "", 0.0, "It hasn't answered yet."
    on_since = None                             # since when its computer can be reached through MeshCentral without a line
    next, pause = 0.0, SOONEST                  # of the tries through MeshCentral
    trying = hurry = False                      # hurry: the line through MeshCentral was given up only for such a try
    upgrade = AGAIN
    here = False                                # whether it is this very computer, see Lines.came()
    held = None                                 # the line to its helper then, which is only kept open


class Lines:
    """rows(): {number: its settings}. find(row): (mesh.Server, mesh.Computer), each of them or None. lender(): the lend.Lender. changed(): called from any thread.
    used(): whether the person may be about to move something there. here(number): a computer turned out to be this one.
    own(number): whether that is known from earlier.
    silent(number): its helper answers, but shows nothing. Called from any thread, too.
    files(number, socket, where, Carry): takes a line that is for the files there and not for windows, see far_drives.py."""

    files = None                # until somebody wants lines for files

    def __init__(self, keys, rows, find, lender, changed=lambda: None, port=far.PORT, used=lambda: False, here=lambda _number: None, silent=lambda _number: None, files=None,
                 own=lambda _number: False):
        self.keys, self.rows, self.find, self.lender, self.changed, self.used, self.here, self.silent, self.files = keys, rows, find, lender, changed, used, here, silent, files
        self.own = own
        self.state, self.closed = {}, False
        self.door = far.Door(keys, self.known, self.came, port)
        threading.Thread(target=self.run, daemon=True, name="far lines").start()

    def known(self):
        return {i: base64.b64decode(r["cert"]) for i, r in dict(self.rows()).items()}

    def of(self, number):
        return self.state.setdefault(number, State())

    def came(self, number, s, where, ip="", carry=None):
        """One is there. Stays in this thread for as long as the line lasts."""
        st, lender = self.of(number), self.lender()
        if not lender or self.closed:
            s.close()
            return
        if self.files and self.for_files(s):
            self.files(number, s, where, carry)
            return
        if self.itself(number, st) or ip and far.is_here(ip):
            # The call comes from this very computer. Its monitors must not be lent to itself: each monitor that Move Programs adds would be one more there, which ends the move, and so on
            if not st.here:
                st.here, st.trouble = True, "It is the computer that you are using now."
                log.info("Mesh computers: %s is this computer itself, so nothing is shown there", self.rows().get(number, {}).get("name", number))
                self.here(number)
            # Its helper is still installed, and calls again at once whenever the line ends: once a second, for as long as virtual-virtman ran. So the line stays open. The
            # helper also ends a line on which it hears nothing for 2.5 seconds (SHOW_SILENCE in helper/show.h), so it gets the same sign of life as the others, and nothing else. In 1.124.2.5 it got none,
            # and the line ended and came back every 3.5 seconds
            st.held = s
            try:
                s.settimeout(lend.EVERY)
                while not self.closed:
                    s.sendall(struct.pack("<4I", lend.BEAT, 0, 0, 0))
                    try:
                        if not s.recv(1 << 12):
                            break
                    except TimeoutError:        # it has nothing to say, which is as it should be
                        pass
            except OSError:
                pass
            s.close()
            return
        st.way, st.where, st.since, st.trouble = RELAY if where == RELAY else STRAIGHT, where, time.time(), ""
        mine = st.since
        if st.way == STRAIGHT:
            st.upgrade = AGAIN
        st.pause = SOONEST
        log.info("Mesh computers: %s is there, %s", self.rows().get(number, {}).get("name", number), where)
        self.changed()
        lender._meet(s, far.PREFIX + number)
        if st.since == mine:                    # otherwise a newer line has taken its place
            st.way, st.on_since, st.trouble = "", None, "The line has just ended."
        self.changed()

    def itself(self, number, st):
        """Whether it is this very computer. From an earlier start on it is known without a call, and a line through MeshCentral doesn't tell it, because it has no address."""
        if not st.here and self.own(number):
            st.here, st.trouble = True, "It is the computer that you are using now."
        return st.here

    @staticmethod
    def for_files(s):
        """Whether this is a line for files. It only looks at the first word, and leaves it there."""
        try:
            s.settimeout(far.PATIENCE)
            word = s.recv(len(far_drives.HELLO), socket.MSG_PEEK)
            s.settimeout(None)
            return word == far_drives.HELLO
        except OSError:
            return False

    def run(self):
        while not self.closed:
            for number, row in dict(self.rows()).items():
                try:
                    self.look(number, row, time.monotonic())
                except Exception:               # one computer must not hold up the others
                    log.exception("Mesh computers: looking after %s", row.get("name"))
            time.sleep(1)

    def look(self, number, row, now):
        st = self.of(number)
        if self.itself(number, st):
            return
        if far.is_beside(row):                  # windows go to it over its own line as a VM, so nobody waits for this one there. far_drives.py makes the line for the files
            st.trouble = "Only its drives use this line. Everything else takes its own line as a VM."
            return
        if st.way:
            guest = self.lender() and self.lender().guests.get(far.PREFIX + number)
            if st.way == RELAY and guest and not guest.loans and not self.used() and time.time() - st.since > st.upgrade:
                log.info("Mesh computers: nothing shows at %s, so the quick way is tried again", row["name"])
                st.upgrade = min(SELDOM, 2 * st.upgrade)
                self.end(guest)
                st.hurry = True
            return
        if far_hand.is_by_hand(row):            # there is no MeshCentral for this one, so its helper has to come by itself
            st.trouble = f"Its helper hasn't called. Is it on, is somebody signed in there, and can it reach port {self.door.port} of this computer?"
            return
        server, computer = self.find(row)
        if not server or not server.connected or not computer or not computer.on:
            st.on_since = None
            st.trouble = "virtual-virtman has no connection to its MeshCentral server." if not server or not server.connected else "It is off, or its agent has no connection."
            return
        if st.hurry:                            # the helper calls at once when the line ends. Without a call by then, there is no quick way, and nobody should have to wait longer for the other one
            st.hurry, st.on_since = False, now - far.PATIENCE + QUICK
        st.on_since = st.on_since or now
        if now - st.on_since < far.PATIENCE or now < st.next or st.trying:
            return
        st.trying = True
        threading.Thread(target=self.relay, args=(number, row, server, st), daemon=True, name="far relay").start()

    def relay(self, number, row, server, st):
        try:
            _who, s, _carry = far.through_mesh(server, row["node"], self.keys, {number: base64.b64decode(row["cert"])})
        except far.NobodyThere:
            st.trouble, st.pause = "Nobody is signed in there, so no window can be shown.", SOONEST
            self.silent(number)
        except (OSError, MeshError, ValueError) as e:
            st.trouble, st.pause = f"Its helper doesn't answer: {e}.", min(LATEST, 2 * st.pause)
            log.info("Mesh computers: no line to %s: %s", row["name"], e)
        else:
            st.trying = False
            if st.way:                          # it has called by itself meanwhile
                s.close()
            else:
                self.came(number, s, RELAY)
            return
        st.next, st.trying = time.monotonic() + st.pause, False
        self.changed()

    @staticmethod
    def end(guest):
        try:
            guest.s.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def forget(self, number):
        """It was removed. Its helper can't come back, because its certificate isn't known any more."""
        guest = self.lender() and self.lender().guests.get(far.PREFIX + number)
        if guest:
            self.end(guest)
        st = self.state.pop(number, None)
        if st and st.held:
            try:
                st.held.shutdown(socket.SHUT_RDWR)
            except OSError:                     # it has ended already
                pass

    def text(self):
        """For the Debug report."""
        out = [f"Port {self.door.port} for their calls: {self.door.trouble or ('open' if self.known() else 'closed, because no computer is connected')}"]
        for number, r in dict(self.rows()).items():
            st = self.of(number)
            guest = self.lender() and self.lender().guests.get(far.PREFIX + number)
            out.append(f"{r.get('name')} ({number[:8]}), {r.get('system') or 'system unknown'}, helper {r.get('version') or 'unknown'}: "
                       + (f"{st.where}, since {time.strftime('%T', time.localtime(st.since))}" if st.way else st.trouble)
                       + (f", can do {guest.can:#x}, monitors " + ", ".join(f"{m.width} x {m.height} {m.name}" for m in guest.monitors) if guest else ""))
        return "\n".join(out)

    def close(self):
        self.closed = True
        self.door.close()
