"""Takes the click with the wheel away from this computer's desktop, and tells virtual-virtman about it. This part runs as root, as a service.

With Wayland no program sees the clicks that go to another one, and GNOME has no shortcuts for mouse buttons. So this works one layer below, in the
kernel, which has a table for each USB and Bluetooth mouse: which button of the device is which button of the system. While virtual-virtman wants the click,
the table says that the button under the wheel is a key that means nothing. No program reacts to that one, and only this service listens for it.

The other way would be to read the whole mouse and pass on everything but this click. Then every movement would go through this program, and an error
here would leave the person without a mouse. This way, moving, scrolling and all other buttons never come near it. All that can get stuck is the click
itself, and three things put it back: the end of the connection to virtual-virtman, however that ends, the end of this service, and its next start. The
table is also new each time the mouse is plugged in or the computer starts.

Only the standard library is used, and nothing of the rest of virtual-virtman, because it runs as root. What it gives away is small: a connection says
"take the click", and every click then sends one byte. Only the person who turned this on may connect."""
import errno
import fcntl
import glob
import os
import selectors
import signal
import socket
import struct
import sys
import time

SOCKET = "/run/virtmenu-wheel/socket"
EV_KEY, BTN_MIDDLE = 1, 0x112
NOTHING = 240                                   # KEY_UNKNOWN: a key that is there and means nothing. Desktops drop keys that come from a mouse
BUTTON_3 = b"\x03\x00\x09\x00"                  # the third button of a mouse, as every USB and Bluetooth mouse calls it: page 9, number 3
ENTRY = struct.Struct("=BBHI32s")               # struct input_keymap_entry: flags, length of the code, index, key, code
READ = 2 << 30 | ENTRY.size << 16 | ord("E") << 8 | 4       # EVIOCGKEYCODE_V2 and EVIOCSKEYCODE_V2 in linux/input.h
WRITE = 1 << 30 | ENTRY.size << 16 | ord("E") << 8 | 4
EVENT = struct.Struct("@llHHi")                 # struct input_event: two numbers of the time, type, code, value
AGAIN = 1.0                                     # seconds between two looks for a mouse that was plugged in
SETTLED = 3.0                                   # seconds that a mouse has to be there before its click is taken, see new()


def key_of_button(fd):
    """Which key the button under the wheel is now, or None when this device has no such button or no such table."""
    try:
        return ENTRY.unpack(fcntl.ioctl(fd, READ, ENTRY.pack(0, 4, 0, 0, BUTTON_3)))[3]
    except OSError:
        return None


def change(fd, key):
    fcntl.ioctl(fd, WRITE, ENTRY.pack(0, 4, 0, key, BUTTON_3))


def new(path):
    """Whether this device was plugged in just now. The desktop looks once, at the beginning, at what a mouse can do. It has to see the mouse as it is: with its
    button, or the click would stay lost after we gave it back, and without our key, or it would take the mouse for a keyboard."""
    try:
        return abs(time.time() - os.stat(path).st_ctime) < SETTLED
    except OSError:                             # gone already
        return True


def put_back():
    """Give the click back on every mouse on which it was left taken."""
    for path in glob.glob("/dev/input/event*"):
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
        except OSError:                         # just unplugged
            continue
        try:
            if key_of_button(fd) == NOTHING:
                change(fd, BTN_MIDDLE)
        except OSError:
            pass
        finally:
            os.close(fd)


class Mice:
    """The mice whose click is taken now."""

    def __init__(self, watch):
        """watch: the selector that waits for their events."""
        self.watch, self.open, self.held, self.others = watch, {}, set(), set()

    def take(self):
        """Take the click of every mouse that is there. Called again and again, for those that are plugged in later."""
        there = set(glob.glob("/dev/input/event*"))
        self.others &= there
        for path in there - self.others - set(self.open):
            if new(path):
                continue
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
            except OSError:
                continue
            try:
                if key_of_button(fd) != BTN_MIDDLE:     # no mouse, or the person has given this button another meaning
                    raise OSError(errno.ENODEV, "not for us")
                change(fd, NOTHING)
            except OSError:
                os.close(fd)
                self.others.add(path)
                continue
            self.open[path] = fd
            self.watch.register(fd, selectors.EVENT_READ, path)

    def clicks(self, path):
        """How many clicks came to their end on this mouse. The end counts and not the beginning, so that nothing of the click is left over."""
        fd, done = self.open[path], 0
        try:
            data = os.read(fd, EVENT.size * 64)
        except BlockingIOError:
            return 0
        except OSError:                         # unplugged
            self.drop(path)
            return 0
        for _s, _us, kind, code, value in EVENT.iter_unpack(data):
            if kind == EV_KEY and code == NOTHING:
                if value == 1:
                    self.held.add(path)
                elif value == 0 and path in self.held:
                    self.held.discard(path)
                    done += 1
        return done

    def drop(self, path):
        fd = self.open.pop(path)
        self.held.discard(path)
        self.watch.unregister(fd)
        os.close(fd)

    def give(self):
        """Give the click back, except on a mouse whose wheel is still down: the rest of that click would come out as a new one. True when none is left."""
        for path in [p for p in self.open if p not in self.held]:
            try:
                change(self.open[path], BTN_MIDDLE)
            except OSError:                     # unplugged
                pass
            self.drop(path)
        self.others.clear()
        return not self.open


def serve(uid, path=SOCKET):
    """Wait for virtual-virtman, and take the click for as long as it is connected. uid: whose virtual-virtman may do that."""
    put_back()
    watch = selectors.DefaultSelector()
    mice, who, looked = Mice(watch), None, 0.0
    door = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM | socket.SOCK_CLOEXEC)
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    door.bind(path)
    os.chmod(path, 0o600)
    os.chown(path, uid, -1)
    door.listen(4)
    watch.register(door, selectors.EVENT_READ, "door")
    # systemd ends a service with this signal. As an exception it goes through the "finally" below.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        while True:
            # Without a connection nothing is open, and this sleeps until somebody comes.
            found = watch.select(AGAIN if who or mice.open else None)
            clicks = 0
            for key, _what in found:
                if key.data == "door":
                    new = door.accept()[0]
                    asks = struct.unpack("3i", new.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]
                    if asks not in (uid, 0):
                        new.close()
                        continue
                    if who:                     # a second virtual-virtman: the one that came last is in use
                        watch.unregister(who)
                        who.close()
                    who = new
                    who.setblocking(False)
                    watch.register(who, selectors.EVENT_READ, "who")
                    looked = 0.0
                elif key.data == "who":
                    if key.fileobj is not who:
                        continue
                    try:
                        gone = not who.recv(64)
                    except BlockingIOError:
                        gone = False
                    except OSError:
                        gone = True
                    if gone:
                        watch.unregister(who)
                        who.close()
                        who = None
                elif key.data in mice.open:
                    clicks += mice.clicks(key.data)
            if who and clicks:
                try:
                    who.send(b"w" * clicks)
                except OSError:                 # it is just going, which the next turn finds out
                    pass
            if not who:
                mice.give()
            elif time.monotonic() - looked >= AGAIN:
                looked = time.monotonic()
                mice.take()
    finally:
        mice.held.clear()
        mice.give()
        put_back()


if __name__ == "__main__":
    if sys.argv[1:2] == ["serve"]:
        serve(int(sys.argv[2]), *sys.argv[3:4])
    elif sys.argv[1:] == ["back"]:
        put_back()
    else:
        sys.exit("usage: wheel_root.py serve UID | back")
