"""Reading from a connection, where a message comes in pieces of any size. Used by every part that talks to a VM, to QEMU or to a VNC server."""


def fill(sock, view, gone):
    """Read until view is full. It goes straight into its memory, because a picture has many megabytes and a copy on the way would cost as much as the
    network does. gone: the exception for when the other side ends the connection before that. Each caller has its own words for it."""
    at = 0
    while at < len(view):
        n = sock.recv_into(view[at:])
        if not n:
            raise gone
        at += n


def read(sock, n, gone):
    """Exactly n bytes. gone: see fill()."""
    data = bytearray(n)
    fill(sock, memoryview(data), gone)
    return bytes(data)
