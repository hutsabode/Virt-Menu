"""A VM's main screen as VNC, from the pictures that its helper already sends to this program.

Direct Access gets every screen of the VM from the helper, over the private network or through shared memory. This offers the main one of
them as an ordinary VNC server (RFB, RFC 6143) on an address of this computer, as QEMU does with the simulated screen. virtual-virtman's own VNC
button connects to it like any other viewer does, with no way in of its own. In the VM it needs only the helper that Direct Access needs
anyway: no guest agent and no second setup.

What the standard asks of a server is all here, also what virtual-virtman's own display never uses: the older versions 3.3 and 3.7, any colour
format, keys by their letter, viewers that cannot follow another resolution, and viewers that do not draw the pointer themselves.
The rest is only sent to viewers that say that they know it. All of it is in the public list of VNC's numbers (IANA).
"""
import ctypes
import socket
import struct
import threading
import time
import zlib

from . import link
from .arrange import MAIN_SCREEN, picked
from .debug import log
from .gpu import GpuError
from .picture_memory import BUTTON, CURSOR_PIXELS, GONE, KEY, MONITOR, MOVE_BY, MOVE_TO, READING, VIRTUAL, WHEEL, Memory, or_stand_in
from .scancodes import SCANCODES

# What a VNC viewer can ask for. The negative ones are messages in the shape of a picture: "desktop size", "cursor", "QEMU extended key
# event" and "cursor with alpha" in the public list.
RAW, TIGHT, NEW_SIZE, POINTER, KEY_NUMBERS, POINTER_ALPHA = 0, 7, -223, -239, -258, -314
PORT = 15900                                    # of the first VM. QEMU's own servers for the simulated screens count up from 5900
OUR_COLOURS = (32, 0, 1, 255, 255, 255, 16, 8, 0)       # bits, highest byte first, colours and not a palette, largest red, green, blue, and where they are
ROWS = 32                                       # rows that are compared together
BUTTONS = {0: 1, 1: 2, 2: 3, 7: 4, 8: 5}        # VNC's bit for a button: the helper's number
STEPS = {3: (120, 0), 4: (-120, 0), 5: (0, -120), 6: (0, 120)}         # the wheel is a button that is pressed for each step
# VNC names a key by the number that an old PC keyboard sends, with 128 added for the later keys. The helper wants Linux's number, too.
LINUX = {**{n: n for n in range(1, 89)}, **{scan | extended << 7: n for n, (scan, extended) in SCANCODES.items() if n < 183}, 0x45: 69, 0xc6: 119}
same = ctypes.CDLL(None).memcmp
same.argtypes, same.restype = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t), ctypes.c_int


class Source:
    """All screens of one VM as its helper sends them, and which of them is the main one. Only one thread may use it."""

    def __init__(self, path, size, end):
        """path, size: the VM's shared memory. end: (number, address) of the private network, for a VM that cannot use that memory, or None.
        The connection is shared with Direct Access, because the helper makes only one."""
        self.covered = lambda _place: False     # see PicturePane. Whoever makes this knows which monitors are lent
        self.path, self.shared = path, or_stand_in(path, size, bool(end))
        self.link = link.shared(*end) if end else None
        self.main, self.parts, self.division, self.asked, self.beats = self.shared, {}, None, 0.0, {}

    def close(self):
        for m in (*self.parts.values(), self.shared):
            m.close()
        self.parts = {}
        if self.link:
            self.link.close(self)

    def alive(self, m, now):
        """Whether the helper goes on writing here. Memory that a stopped helper left behind does not count."""
        s = m.state()
        beat, at = self.beats.get(id(m), (None, 0.0))
        if s and s[0] != beat:
            at = now if beat is not None else 0.0
            self.beats[id(m)] = s[0], at
        return bool(s) and now - at < 3

    def follow(self, now):
        """Say that somebody looks, and see which screens there are."""
        if self.link:
            self.link.tick()
            self.link.want_all(True, self)
        self.main = self.link if self.link and self.link.sock else self.shared
        self.shared.tick()
        if self.main is self.shared:
            division = self.main.split()
            if division and division[0] != self.division:          # the memory was shared out anew, for another number of screens or another size
                for m in self.parts.values():
                    m.close()
                self.division, self.parts = division[0], {}
                for i, part in enumerate(division[1][1:], 1):
                    try:
                        self.parts[i] = Memory(self.path, part=part)
                    except (OSError, ValueError) as e:
                        log.warning("VNC: monitor %d: %s", i + 1, e)
            for m in self.parts.values():
                m.tick()
        if now - self.asked > 1 and self.main.state():             # again and again, because a helper that starts anew has forgotten it
            self.asked = now
            self.main.send(MONITOR, self.wanted(), 1)

    def screens(self):
        """{number from 0: its memory}."""
        return {0: self.main, **({i: m for i, m in dict(self.link.heads).items() if m.sock} if self.main is self.link else self.parts)}

    def wanted(self):
        """The number of the main screen, from 0. One on a real card wins over the simulated one, as in Direct Access: Windows often goes on
        calling the screen that it booted on its main one, when everything is on the card already."""
        count, chief, here = self.main.monitors()[0], self.main.main(), self.screens()
        names = {i: m.adapter() for i, m in here.items()}
        simulated = {i for i in range(count) if VIRTUAL.search(names.get(i, "")) or i and i == chief - 1 and not names.get(i)}
        return picked(MAIN_SCREEN, count, chief, simulated, {i for i, m in here.items() if self.covered(m.place())})

    def picture(self):
        """(number, memory) of the main screen, or None while no picture of it is here."""
        i, here = self.wanted(), self.screens()
        if not self.main.can_all():             # an older helper sends one screen, always in the first place
            if self.main.monitors()[0] > 1 and self.main.monitors()[1] != i:
                return None
            m = self.main
        else:
            m = here.get(i)
        s = m and m.state()
        return (i, m) if s and s[3] and s[4] else None


def letters():
    """{the letter on a key, as X and VNC name it: Linux's number for the key}, with the keyboard layout of this computer. For viewers that send
    letters, which cannot say where the key is. Only for the window's own thread."""
    from gi.repository import Gdk
    keymap, found = Gdk.Keymap.get_for_display(Gdk.Display.get_default()), {}
    for code in range(9, 256):
        ok, keys, names = keymap.get_entries_for_keycode(code)
        for key, name in zip(keys, names) if ok else ():
            found.setdefault(name, []).append((key.group, key.level, code - 8))
    return {name: min(places)[2] for name, places in found.items() if name}      # the easiest way to type it


def first_picture(source, wait):
    """Wait until the VM's main screen has a picture. Returns why there is none, or "" when it is there."""
    began, nudged, alive = time.monotonic(), 0, False
    while (now := time.monotonic()) - began < wait:
        source.follow(now)
        alive = source.alive(source.main, now)
        if alive and source.picture():
            return ""
        if alive and not source.main.state()[3] and now - began > 1.5 + 3 * nudged:
            nudged += 1                         # the VM's monitors may sleep, and moving the mouse a little wakes them
            source.main.send(MOVE_BY, 1)
            source.main.send(MOVE_BY, -1)
        time.sleep(0.02)
    return ("The VM's main screen shows nothing now." if alive else GONE if source.shared.gone and not source.link.sock else
            "The virtual-virtman helper in the VM does not answer yet. If it is not in the VM, set it up once under Direct Access.")


class Door:
    """The address on this computer where viewers find one VM's main screen. Other computers can't reach it, as with QEMU's own VNC."""

    def __init__(self, path, size, end, keys=None, port=0):
        """path, size, end: see Source. keys: {the letter on a key, as X names it: Linux's number}, for viewers that send letters.
        port: where to begin looking for a free one."""
        self.where, self.keys, self.lines, self.closed = (path, size, end), keys or {}, set(), False
        self.covered = lambda _place: False     # which monitors show something else than the VM, see PicturePane
        for n in range(20):
            try:
                self.door = socket.create_server(("127.0.0.1", port + n if port else 0), backlog=4)
                break
            except OSError:
                if n == 19:
                    raise
        self.port = self.door.getsockname()[1]
        threading.Thread(target=self._wait, daemon=True, name="card vnc").start()

    def look(self, wait=4):
        """Wait for a picture. Returns the Source, which keeps the connection to the VM until somebody closes it. Takes seconds, so not for the
        window's own thread. Raises GpuError with the reason when no picture comes."""
        try:
            source = Source(*self.where)
            source.covered = self.covered
        except (OSError, ValueError) as e:
            raise GpuError(GONE if isinstance(e, FileNotFoundError) else f"The picture memory cannot be opened. {e}") from e
        why = first_picture(source, wait)
        if why:
            source.close()
            raise GpuError(why)
        return source

    def _wait(self):
        while not self.closed:
            try:
                s = self.door.accept()[0]
            except OSError:
                break
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self.lines.add(s)
            threading.Thread(target=self._serve, args=(s,), daemon=True, name="card vnc out").start()

    def _serve(self, s):
        try:
            Server(self, s).run()
        finally:
            self.lines.discard(s)

    def close(self):
        """Nobody comes in any more, and those who are in have to leave."""
        self.closed = True
        for s in (self.door, *list(self.lines)):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        self.door.close()


class Colours:
    """Turns the VM's pixels into those that a viewer asked for. In the VM's memory they are blue, green, red, and a byte without meaning."""

    def __init__(self, bits, high_first, true, *rest):
        """rest: the largest value of red, green and blue, and by how many bits each is moved up."""
        if bits not in (8, 16, 32):
            raise ValueError("a viewer asked for pixels of an impossible size")
        self.same, self.bytes = (bits, high_first, true, *rest) == OUR_COLOURS, bits // 8
        self.palette = not true
        if self.palette:                        # the viewer wants to be told what each number means. The numbers are made like small colours
            rest = (7, 7, 3, 0, 3, 6)
        most, up = rest[:3], rest[3:]
        value = [[(v * m + 127) // 255 << u for v in range(256)] for m, u in zip(most, up)]
        # Which bits each colour gives to each byte of the pixel. Looking that up is quick for a whole picture at once.
        self.tables = [[bytes(v >> 8 * k & 255 for v in c) for c in value] for k in range(self.bytes)]
        if high_first:
            self.tables.reverse()

    def entries(self):
        """The palette, as red, green and blue from 0 to 65535."""
        return struct.pack(">BxHH", 1, 0, 256) + b"".join(
            struct.pack(">3H", (i & 7) * 65535 // 7, (i >> 3 & 7) * 65535 // 7, (i >> 6) * 65535 // 3) for i in range(256))

    def turn(self, px):
        if self.same:
            return px
        px, n = bytes(px), len(px) // 4
        colours, out = (px[2::4], px[1::4], px[0::4]), bytearray(n * self.bytes)
        for k, tables in enumerate(self.tables):
            whole = 0
            for colour, table in zip(colours, tables):
                whole |= int.from_bytes(colour.translate(table), "little")
            out[k::self.bytes] = whole.to_bytes(n, "little")
        return out


class Packer:
    """Makes pictures smaller for a viewer on the network, with the standard's encoding "Tight" and zlib, so without any loss.

    A whole screen of 1920 x 1080 has 8 MB, which a network of 100 Mbit/s needs two thirds of a second for. A desktop shrinks to a twentieth of that. But packing takes time, too:
    on a slow computer with a fast network it can take longer than it saves, and a film hardly shrinks. So both are measured all the time, and the quicker way is taken."""

    WIDEST = 2048                               # the standard allows no wider part
    BUFFERS = 3 << 20                           # so much of a picture can disappear at once into the buffers of SSH and the network. Only what comes after that shows the speed
    AGAIN = 2                                   # seconds. After that, pictures that go unpacked are tried again, because a film may have given way to a text

    def __init__(self):
        self.stream = zlib.compressobj(1)       # one for the whole connection, as the standard wants it. Level 6 takes twice the time and saves little
        self.wire = 110e6                       # bytes per second that get through. It begins as a good wired network, so a picture that goes unpacked soon shows the truth
        self.cost, self.ratio, self.tried = 4e-9, 0.1, 0.0      # seconds for each byte of a picture, what is left of it, and when that was last found out

    def worth(self, now):
        """Whether packing is quicker than sending the picture as it is."""
        return now - self.tried > self.AGAIN or self.cost + self.ratio / self.wire < 1 / self.wire

    def pack(self, px):
        """One part of a picture, of blue, green, red and an empty byte, as the standard wants it."""
        begun, n = time.monotonic(), len(px) // 4
        out = bytearray(n * 3)
        out[0::3], out[1::3], out[2::3] = px[2::4], px[1::4], px[0::4]
        if len(out) < 12:                       # the standard: so little is never packed
            return b"\0" + bytes(out)
        data = self.stream.compress(out) + self.stream.flush(zlib.Z_SYNC_FLUSH)
        self.tried = time.monotonic()
        if len(px) > 65536:                     # a small part says little about the speed
            self.cost += ((self.tried - begun) / len(px) - self.cost) * 0.3
            self.ratio += (len(data) / len(px) - self.ratio) * 0.3
        size, length = len(data), b""           # the length: 7 bits, 7 bits and 8 bits, the lowest first, and only as many as it needs
        length = bytes([size]) if size < 128 else bytes([size & 127 | 128, size >> 7]) if size < 16384 else bytes([size & 127 | 128, size >> 7 & 127 | 128, size >> 14])
        return b"\0" + length + data

    def sent(self, size, seconds):
        """So many bytes went out, after what the buffers took."""
        if size > 1 << 20 and seconds > 0:
            self.wire += (size / seconds - self.wire) * 0.5


class Server:
    """One viewer. There is no password: only programs on this computer can connect, as with QEMU's own VNC."""

    def __init__(self, door, sock):
        self.sock, self.keys, self.where, self.source, self.ended = sock, door.keys, door.where, None, False
        self.covered = getattr(door, "covered", lambda _place: False)       # other kinds of door don't know of lent monitors
        self.can, self.colours, self.new_colours = set(), Colours(*OUR_COLOURS), None
        self.packer = None                      # programs on this computer get the pictures as they are, because nothing is quicker there
        self.turn, self.asked, self.news = threading.Lock(), None, threading.Event()    # asked: (left, top, right, bottom, all of it) that the viewer waits for
        self.index = self.memory = self.shape = self.seq = self.at = None
        self.size, self.sent, self.buttons, self.stale = (0, 0), None, 0, True

    def run(self):
        """Serve until one side ends. Another thread listens."""
        try:
            self.source = Source(*self.where)
            self.source.covered = self.covered
            if self._greet():
                threading.Thread(target=self._listen, daemon=True, name="card vnc in").start()
                log.info("VNC: monitor %d of the VM, %d x %d, from the helper's pictures", self.index + 1, *self.size)
                self._talk()
        except (OSError, ValueError, struct.error) as e:
            log.info("VNC: %s", e)
        finally:
            self.ended = True
            try:
                self.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self.sock.close()
            if self.source:
                self.source.close()

    # -- what the viewer says ----------------------------------------------

    def _read(self, n):
        data = bytearray(n)
        link.LinkMemory._into(self.sock, memoryview(data))
        return data

    def _greet(self):
        """The start of a connection, which differs a little between the versions. Returns False when there is no picture to offer."""
        self.sock.sendall(b"RFB 003.008\n")
        said = bytes(self._read(12))
        if said[:4] != b"RFB " or said[7:8] != b"." or not said[8:11].isdigit():
            raise ValueError("this is no VNC viewer")
        version = int(said[8:11])
        version = version if version in (7, 8) else 3 if version < 7 else 8     # the standard: unknown ones count as 3.3, and newer ones know 3.8
        if not self._let_in(version):
            return False
        self._read(1)                           # whether it wants to be alone. Everybody can watch here, as with QEMU's "force-shared"
        self.index, self.memory, self.size = self._begin()
        self.sent = bytearray(self.size[0] * self.size[1] * 4)
        bits, high, true, *rest = OUR_COLOURS
        name = b"Main screen"
        self.sock.sendall(struct.pack(">HH4B3H3B3xI", *self.size, bits, 24, high, true, *rest, len(name)) + name)
        return True

    def _begin(self):
        """(number, memory, size) of the screen to begin with. There was a picture a moment ago, but the helper takes it away for an instant when it starts over, for
        example when a window opens just then. So it is waited for once more."""
        while True:
            found = self.source.picture()
            s = found and found[1].state()
            if s and s[3]:
                return *found, s[1:3]
            if why := first_picture(self.source, 10):
                raise ValueError(why)

    def _let_in(self, version):
        """Let the viewer in, or say why not. Returns whether it is in. Here everybody gets in, because only this computer can reach the door. The service for this
        computer's own screen asks for a login instead, see reach_serve.py."""
        why = first_picture(self.source, 10)
        if why:                                 # the standard has a place for the reason, so that the viewer can show it
            text = why.encode()
            self.sock.sendall((bytes(4) if version == 3 else b"\0") + struct.pack(">I", len(text)) + text)
            log.info("VNC: %s", why)
            return False
        if version == 3:
            self.sock.sendall(struct.pack(">I", 1))        # there, the server chooses: no password
        else:
            self.sock.sendall(b"\1\1")          # one way to sign in: none
            if self._read(1)[0] != 1:
                raise ValueError("the viewer wants another way to sign in")
            if version == 8:
                self.sock.sendall(bytes(4))
        return True

    def _listen(self):
        """Read messages until the connection ends or makes no sense."""
        try:
            while not self.ended:
                kind = self._read(1)[0]
                if kind == 0:
                    bits, _depth, *rest = struct.unpack(">3x4B3H3B3x", self._read(19))
                    self.new_colours = Colours(bits, int(bool(rest[0])), int(bool(rest[1])), *rest[2:])
                elif kind == 2:
                    n = struct.unpack(">xH", self._read(3))[0]
                    self.can = set(struct.unpack(f">{n}i", self._read(4 * n)))
                elif kind == 3:
                    self._ask(*struct.unpack(">B4H", self._read(9)))
                elif kind == 4:                 # a key by the letter on it
                    down, letter = struct.unpack(">B2xI", self._read(7))
                    self._key(self.keys.get(letter), down)
                elif kind == 5:
                    self._point(*struct.unpack(">BHH", self._read(5)))
                elif kind == 6:                 # copied text. The helper has no way to take it, so it is only read past
                    left = struct.unpack(">3xI", self._read(7))[0]
                    while left:
                        left -= len(self._read(min(left, 65536)))
                elif kind == 255 and KEY_NUMBERS in self.can:       # a key by its number, which works with every keyboard layout
                    sub, down, letter, number = struct.unpack(">BHII", self._read(11))
                    if sub:
                        raise ValueError("unknown message")
                    self._key(LINUX.get(number) or self.keys.get(letter), down)
                else:
                    raise ValueError(f"unknown message {kind}")
        except (OSError, ValueError, struct.error) as e:
            log.debug("VNC: %s", e)
        self.ended = True
        self.news.set()

    def _ask(self, only_changes, x, y, w, h):
        """The viewer is ready for the next picture of this part. When it already waits for another part, it gets both."""
        with self.turn:
            now = (x, y, min(x + w, self.size[0]), min(y + h, self.size[1]), not only_changes)
            was = self.asked or now
            self.asked = (min(was[0], now[0]), min(was[1], now[1]), max(was[2], now[2]), max(was[3], now[3]), was[4] or now[4])
        self.news.set()

    def _key(self, code, down):
        if code:
            scan, extended = SCANCODES.get(code, (code if code <= 88 else 0, 0))
            self.source.main.send(KEY | code << 16, scan, int(bool(down)), extended)

    def _point(self, buttons, x, y):
        to = self.source.main                   # it takes the mouse for all screens. The last number says which one x and y are on
        to.send(MOVE_TO, x, y, self.index + 1)
        for bit in range(9):
            if (buttons ^ self.buttons) >> bit & 1:
                down = buttons >> bit & 1
                if bit in BUTTONS:
                    to.send(BUTTON, BUTTONS[bit], down)
                elif down:
                    to.send(WHEEL, *STEPS[bit])
        self.buttons = buttons

    # -- the picture -------------------------------------------------------

    def _update(self, *parts):
        """The answer to one wish. parts: (x, y, width, height, kind, data)."""
        with self.turn:                         # before it is sent, because the next wish may come before that is done
            self.asked = None
            self.news.clear()
        self.sock.sendall(struct.pack(">BxH", 0, len(parts)))
        for x, y, w, h, kind, data in parts:
            self.sock.sendall(struct.pack(">4Hi", x, y, w, h, kind))
            if data:
                self.sock.sendall(data)

    def _talk(self):
        told_keys, seen = False, time.monotonic()
        while not self.ended:
            now = time.monotonic()
            self.source.follow(now)
            if self.source.alive(self.source.main, now):
                seen = now
            elif now - seen > 4:
                raise ValueError("the helper in the VM stopped sending")
            if not self.news.wait(0.1):         # a viewer gets nothing that it did not ask for
                continue
            if self.ended:
                break
            if self.new_colours:
                self.colours, self.new_colours, self.stale, self.shape = self.new_colours, None, True, None
                if self.colours.palette:
                    self.sock.sendall(self.colours.entries())
            if KEY_NUMBERS in self.can and not told_keys:
                told_keys = True                # an empty part says that keys may come as numbers
                self._update((0, 0, *self.size, KEY_NUMBERS, b""))
                continue
            found = self.source.picture()
            if not found:                       # it just changes. The last picture stays
                time.sleep(0.02)
                continue
            if found[1] is not self.memory:     # another screen became the main one
                log.info("VNC: monitor %d of the VM is the main one now", found[0] + 1)
                self.seq = self.shape = None
            self.index, self.memory = found
            s = self.memory.state()
            if not s or not s[3]:
                continue
            if s[1:3] != self.size and NEW_SIZE in self.can:
                self.size, self.sent, self.stale = s[1:3], bytearray(s[1] * s[2] * 4), True
                self._update((0, 0, *self.size, NEW_SIZE, b""))
            elif not (self._pointer() or self._picture(s)):
                time.sleep(0.004)

    def _copy(self, s):
        """The newest picture in the size that the viewer knows, with the pointer in it if the viewer does not draw that. None when the VM just
        changed it. A viewer that can't follow another resolution keeps its size: what is larger is cut off, and what is smaller gets black."""
        m, (w, h) = self.memory, s[1:3]
        m.put(READING, s[5] + 1)                # say which picture is being read, so that nobody writes into it meanwhile
        now = m.state()
        if not now or now[1:3] != (w, h) or not now[3]:
            m.put(READING, 0)
            return None
        m.put(READING, now[5] + 1)
        at = m.frame(w, h, now[5])
        if (w, h) == self.size:
            out = bytearray(m.map[at:at + w * h * 4])
        else:
            out, wide = bytearray(len(self.sent)), min(w, self.size[0]) * 4
            for y in range(min(h, self.size[1])):
                to = y * self.size[0] * 4
                out[to:to + wide] = m.map[at + y * w * 4:at + y * w * 4 + wide]
        m.put(READING, 0)
        after = m.state()
        if not after or after[1:3] != (w, h):   # what was read may be a mix
            return None
        self.seq = now[4]
        if not {POINTER, POINTER_ALPHA} & self.can:
            self._draw_pointer(out)
        return out

    def _draw_pointer(self, out):
        """Put the VM's pointer into the picture, for a viewer that does not know about pointers."""
        _seq, visible, x, y, hx, hy, w, h = self.memory.cursor()
        px, (wide, high) = self.memory.map[CURSOR_PIXELS:CURSOR_PIXELS + w * h * 4], self.size
        for i in range(w * h if visible else 0):
            a, tx, ty = px[i * 4 + 3], x - hx + i % w, y - hy + i // w
            if a and 0 <= tx < wide and 0 <= ty < high:
                to = (ty * wide + tx) * 4
                for c in range(3):
                    out[to + c] = (px[i * 4 + c] * a + out[to + c] * (255 - a)) // 255

    def _picture(self, s):
        """Send what changed in the part that the viewer waits for, or all of that part. Returns whether something was sent."""
        with self.turn:
            asked = self.asked
        if not asked:
            return False
        left, top, right, bottom, afresh = asked
        pointer = None if {POINTER, POINTER_ALPHA} & self.can else self.memory.cursor()[:4]
        if s[4] == self.seq and pointer == self.at and not afresh and not self.stale:
            return False
        new = self._copy(s)
        if new is None:
            return False
        self.at = pointer
        row, wide, parts = self.size[0] * 4, (right - left) * 4, []
        if wide <= 0 or bottom <= top:          # it asked for nothing, and that is what it gets
            self._update()
            return True
        old_at, new_at = (ctypes.addressof(ctypes.c_char.from_buffer(b)) for b in (self.sent, new))
        whole = wide == row
        for y in range(top, bottom, ROWS):
            n = min(ROWS, bottom - y)
            if afresh or self.stale or (same(old_at + y * row, new_at + y * row, n * row) if whole else
                                        any(same(old_at + r * row + left * 4, new_at + r * row + left * 4, wide) for r in range(y, y + n))):
                for r in (y,) if whole else range(y, y + n):
                    ctypes.memmove(old_at + r * row + left * 4, new_at + r * row + left * 4, n * row if whole else wide)
                if parts and parts[-1][0] + parts[-1][1] == y:
                    parts[-1][1] += n
                else:
                    parts.append([y, n])
        if whole and (top, bottom) == (0, self.size[1]):
            self.stale = False
        elif len(parts) or not whole:           # another part may have changed, too, and the next wish may be for that one
            self.seq = None
        if not parts:
            return False
        view = memoryview(self.sent)
        cut = lambda y, n: view[y * row:(y + n) * row] if whole else b"".join(view[r * row + left * 4:r * row + right * 4] for r in range(y, y + n))
        if self.packer and TIGHT in self.can and self.colours.same:
            self._send_packed(left, right, parts, cut)
        else:
            self._update(*((left, y, right - left, n, RAW, self.colours.turn(cut(y, n))) for y, n in parts))
        return True

    def _send_packed(self, left, right, parts, cut):
        """Send these parts in the way that is quicker now, see Packer. The viewer is told their number first, so they are divided before the first one is packed."""
        wide, pieces = right - left, []
        for y, n in parts:
            pieces += [(top, min(ROWS * 4, y + n - top)) for top in range(y, y + n, ROWS * 4)]
        whole = wide > Packer.WIDEST            # two screens beside each other
        across = [(x, min(Packer.WIDEST, wide - x)) for x in range(0, wide, Packer.WIDEST)]
        with self.turn:                         # as in _update()
            self.asked = None
            self.news.clear()
        self.sock.sendall(struct.pack(">BxH", 0, len(pieces) * len(across)))
        gone, begun, before = 0, None, 0
        for y, n in pieces:
            px, packed = bytes(cut(y, n)), self.packer.worth(time.monotonic())
            for x, w in across:
                data = px if not whole else b"".join(px[(r * wide + x) * 4:(r * wide + x + w) * 4] for r in range(n))
                if packed:
                    data = self.packer.pack(data)
                    begun = None                # the time for packing would count as the network's
                    gone = 0
                self.sock.sendall(struct.pack(">4Hi", left + x, y, w, n, TIGHT if packed else RAW))
                self.sock.sendall(data)
                if not packed:
                    gone += len(data)
                    if gone > Packer.BUFFERS and begun is None:
                        begun, before = time.monotonic(), gone
        if begun is not None:
            self.packer.sent(gone - before, time.monotonic() - begun)

    def _pointer(self):
        """The shape of the VM's pointer, when it changed. Most viewers draw it themselves, so the mouse feels as quick as this computer's own."""
        seq, visible, _x, _y, hx, hy, w, h = self.memory.cursor()
        kind = next((k for k in (POINTER_ALPHA, POINTER) if k in self.can), None)
        if kind is None or not seq or seq & 1 or not w or (seq, visible) == self.shape:
            return False
        px = self.memory.map[CURSOR_PIXELS:CURSOR_PIXELS + w * h * 4]
        if self.memory.cursor()[0] != seq:      # it was being written. Next time
            return False
        self.shape = seq, visible
        if not visible:                         # a program in the VM hides it, for example a game
            hx, hy, w, h, px = 0, 0, 1, 1, bytes(4)
        if kind == POINTER_ALPHA:               # red, green, blue and how solid it is
            out = bytearray(px)
            out[0::4], out[2::4] = px[2::4], px[0::4]
            data = struct.pack(">i", RAW) + bytes(out)
        else:                                   # pixels, then one bit for each that says whether it is there
            line = (w + 7) // 8
            mask = bytearray(line * h)
            for i, a in enumerate(px[3::4]):
                if a > 127:
                    mask[i // w * line + i % w // 8] |= 0x80 >> i % w % 8
            data = bytes(self.colours.turn(px)) + mask
        self._update((hx, hy, w, h, kind, data))
        return True
