"""The screen of a DOSBox machine in virtual-virtman's window.

It is the same kind of display as QEMU Screen, see qemu_pane.py, so scaling, full screen, Send Key and holding the mouse work alike. Only where the picture comes from and where the
keys go is another place: the program beside each running machine, see dosbox.py. DosFeed speaks with that, and looks like a qemu_screen.Feed to the display."""
import json
import mmap
import struct
import threading

from . import dosbox
from . import qemu_screen as qemu
from .debug import log
from .qemu_pane import QemuPane

BUTTONS = {qemu.LEFT: 1, qemu.MIDDLE: 2, qemu.RIGHT: 3, qemu.UP: 4, qemu.DOWN: 5, qemu.WHEEL_LEFT: 6, qemu.WHEEL_RIGHT: 7, qemu.SIDE: 8, qemu.EXTRA: 9}      # as X11 counts them


class DosFeed:
    """The screen of one running machine. Its fields are those that QemuPane reads, see qemu_screen.Feed for what they mean."""
    shape, seen, smooth = (0, b"", 0, 0, 0, 0), True, False    # DOS draws its pointer into the picture

    def __init__(self, uuid, held):
        """held: whether the mouse only counts how far it moves, see dosbox.force()."""
        self.uuid, self.absolute = uuid, not held
        self.size, self.count, self.pixels, self.lock, self.at = (0, 0), 0, None, threading.Lock(), (0, 0)
        self.over, self.why, self.watchers, self.closed = False, "", {}, False
        self.line, self.sending = dosbox.connect(uuid), threading.Lock()
        self.thread = threading.Thread(target=self._run, daemon=True, name="DOSBox screen")
        self.thread.start()

    def watch(self, fn, looks=True):
        """The picture is only copied while somebody looks. Whoever begins to look gets all of it."""
        began = looks and not self.watchers.get(fn)
        self.watchers = {**self.watchers, fn: looks}
        if began and self.size[0]:
            self._send("look")                  # any line wakes the other side, but the picture is ours to read
            self.stale = True

    stale = False                               # whether changes went by while nobody looked

    def leave(self, fn):
        self.watchers = {f: x for f, x in self.watchers.items() if f != fn}

    def unpack(self):
        """Nothing to do: the last picture of a hidden machine is never put away here."""

    def _tell(self, area=None):
        for fn in self.watchers:
            fn(area)

    # -- the mouse and the keys

    def _send(self, *what):
        with self.sending:
            try:
                self.line.sendall(json.dumps(what).encode() + b"\n")
            except OSError:                     # it has just ended, which the thread notices
                pass

    def move(self, x, y):
        self.at = int(x), int(y)
        self._send("move", *self.at)

    def shift(self, dx, dy):
        self._send("shift", int(dx), int(dy))

    def hold(self):
        """Our window holds the mouse now, and DOSBox has to do the same."""
        self._send("hold")

    def button(self, number, down):
        self._send("button", BUTTONS[number], bool(down))

    def click(self, number):
        self.button(number, True)
        self.button(number, False)

    def key(self, code, down):
        self._send("key", code, bool(down))

    def resize(self, w, h):
        """A DOS program decides its resolution itself. Nobody can ask for another one."""

    # -- the thread

    def _run(self):
        try:
            with open(dosbox.picture_file(self.uuid), "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as pixels:
                # The head of the file: how long it is, the bytes of each line, and the number of colours in the table before the pixels
                head = struct.unpack(">25I", pixels[:100])
                begin, stride = head[0] + head[19] * 12, head[12]
                rest = b""
                while data := self.line.recv(65536):
                    *whole, rest = (rest + data).split(b"\n")
                    areas = []
                    for kind, *n in map(json.loads, whole):
                        if kind == "size":
                            with self.lock:     # the display reads both together
                                self.size, self.pixels = tuple(n), bytearray(n[0] * n[1] * 4) if n[0] else None
                            areas, self.stale = [], True
                        elif kind == "area":
                            areas.append(n)
                    self._copy(pixels, begin, stride, areas)
        except (OSError, ValueError) as e:
            if not self.closed:
                log.info("The screen of a DOSBox machine: %s", e)
        self.over = True
        if not self.closed:
            self.why = dosbox.state(self.uuid).get("ended") or "DOSBox ended."
        self._tell()

    def _copy(self, pixels, begin, stride, areas):
        """Take over the new parts of the picture, whole lines of it."""
        (w, h), wide = self.size, self.size[0] * 4
        if not w or not (areas or self.stale):
            return
        if not any(self.watchers.values()):
            self.stale = True
            return
        everything, self.stale = self.stale, False
        with self.lock:
            for _x, y, _w, high in [(0, 0, w, h)] if everything else areas:
                for line in range(max(y, 0), min(y + high, h)):
                    at = begin + line * stride
                    self.pixels[line * wide:(line + 1) * wide] = pixels[at:at + wide]
        first = not self.count
        self.count += 1
        if everything or first:
            self._tell()
        else:
            for a in areas:
                self._tell(tuple(a))

    def give_up(self):
        """Called when no picture came for a while. See QemuPane._hopeless()."""
        if not self.count:
            self.why = "DOSBox runs, but it shows no picture."
            self.close()

    def close(self):
        self.closed = True
        try:
            self.line.shutdown(2)               # which also wakes the thread
        except OSError:
            pass
        if threading.current_thread() is not self.thread:
            self.line.close()


class DosPane(QemuPane):
    """The display. SPICE has no part in it: DOSBox plays its sound on this computer by itself."""
    tells = False                               # the person chose this on the machine's page, where it says how to get the mouse back

    def __init__(self, on_end, mode, uuid, held):
        super().__init__(on_end, mode, lambda: DosFeed(uuid, held), lambda feed: feed.close())

    def _button(self, w, e):
        """The click that takes the mouse is for DOSBox, too, which waits for one of its own before it counts the moves."""
        before = self.locked
        done = super()._button(w, e)
        if self.locked and not before:
            self.feed.hold()
        return done
