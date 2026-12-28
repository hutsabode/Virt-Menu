"""The computer's end of the All Shot helper. helper/link.c in the VM is the other end.

The helper calls us, over a network that ends inside this computer. We only listen while pictures are wanted.
Everything received is checked, because a VM is not trusted."""
import errno
import os
import socket
import struct
import time

from PIL import Image

from . import ShotError

PORT = 47900
HELLO, ASK = b"ALLSHOT1", b"SHOOT..1"
PICTURE, TEXT, END = 1, 2, 3
HEAD = struct.Struct("<4I2i2I64s")
MOST_PIXELS, MOST_PICTURES, MOST_BYTES = 16384 * 8192, 16, 1 << 30


class NoAnswer(ShotError):
    """Nothing called us: the helper is not installed, or the VM is still starting."""


def _read(s, n, end):
    data, at = bytearray(n), 0
    view = memoryview(data)
    while at < n:
        left = end - time.monotonic()
        if left <= 0:
            raise TimeoutError
        s.settimeout(left)
        got = s.recv_into(view[at:])
        if not got:
            raise ConnectionError("the helper stopped")
        at += got
    return data


def _clean(raw):
    return "".join(c for c in bytes(raw).split(b"\0")[0].decode("utf-8", "replace") if c.isprintable()).strip()


def receive(s, end):
    """([dict(name, x, y, image)], [remarks])"""
    if _read(s, 8, end) != HELLO:
        raise ConnectionError("this is not the helper")
    s.sendall(ASK)
    pictures, remarks, total = [], [], 0
    while True:
        kind, _index, w, h, x, y, size, _zero, name = HEAD.unpack(_read(s, HEAD.size, end))
        if kind == PICTURE and 0 < w <= 16384 and 0 < h <= 16384 and w * h <= MOST_PIXELS and size == w * h * 4 and \
                len(pictures) < MOST_PICTURES and total + size <= MOST_BYTES:
            total += size
            image = Image.frombuffer("RGB", (w, h), bytes(_read(s, size, end)), "raw", "BGRX", 0, 1)
            pictures.append(dict(name=_clean(name) or "Monitor", x=x, y=y, image=image))
        elif kind == TEXT and size <= 400 and len(remarks) < 50:
            remarks.append(_clean(_read(s, size, end)))
        elif kind == END and not size:
            return pictures, remarks
        else:
            raise ConnectionError("the helper sent something unexpected")


def _listen(host, port, patience=10):
    """Only one can listen for a VM. Another window or shortcut that does so now is done in a moment."""
    end = time.monotonic() + patience
    while True:
        try:
            return socket.create_server((host, port), backlog=4)
        except OSError as e:
            if e.errno != errno.EADDRINUSE:
                raise ShotError(f"The private network for the helper is not ready ({os.strerror(e.errno)}).") from e
            if time.monotonic() > end:
                raise ShotError("Another program is still taking pictures of this VM.") from e
        time.sleep(0.1)


def shoot(gateway, number, wait=4.0, timeout=30.0):
    """Wait for the helper of the VM with this number to call, and take its pictures."""
    peer_wanted = f"{gateway.rpartition('.')[0]}.{number}"
    door = _listen(gateway, PORT + number)
    with door:
        end = time.monotonic() + wait
        while (left := end - time.monotonic()) > 0:
            door.settimeout(left)
            try:
                s, peer = door.accept()
            except TimeoutError:
                break
            with s:
                if peer[0] != peer_wanted:
                    continue
                try:
                    return receive(s, time.monotonic() + timeout)
                except (OSError, struct.error) as e:
                    raise ShotError("The helper in the VM stopped while sending its pictures.") from e
    raise NoAnswer("The helper in this VM did not answer.")
