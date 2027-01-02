"""What every screen needs that virtual-virtman starts for itself, without a monitor: a key that keeps others out, and its number.

It is a file of its own because dosbox.py has a small program beside each running machine, which has no use for the window parts that in_vm.py brings along."""
import os
import secrets
import select
import socket
import struct
import time


def permit(path):
    """Write the file that lets a program onto this screen, in the format of the X server. Without it every user of this computer could use the screen."""
    key = secrets.token_bytes(16)
    with open(path, "wb", opener=lambda p, f: os.open(p, f, 0o600)) as f:
        # The same key twice: for any computer, which GTK understands, and for this one by its name, which python3-xlib insists on
        for family, name in ((0xffff, b""), (256, socket.gethostname().encode())):
            f.write(struct.pack(">H", family) + b"".join(struct.pack(">H", len(x)) + x for x in (name, b"", b"MIT-MAGIC-COOKIE-1", key)))


def number(fd, server):
    """The number of the screen, as soon as it is ready. Nothing comes when it could not start. fd: what it writes the number to. server: the name of its program, for the message."""
    got = b""
    until = time.monotonic() + 15
    while not got.endswith(b"\n"):
        if not select.select([fd], [], [], max(0, until - time.monotonic()))[0]:
            raise RuntimeError(f"{server} did not answer")
        part = os.read(fd, 32)
        if not part:
            raise RuntimeError(f"{server} ended at once")
        got += part
    return int(got)
