"""The small program without any rights that stands in for one piece of root's work, see permission.py. It is started as: pass_on.py SOCKET MESSAGES

It hands its stdin, stdout and stderr to the root program through SOCKET, waits, and ends with the code of the work. So whoever starts it can treat it as the work itself.
MESSAGES is the file where pkexec writes why there was no permission. Only Python's own modules here, because it starts for every piece of work."""
import os
import socket
import sys


def main(sock, messages):
    """Returns the code to end with. 126 is pkexec's own for a password that was not entered."""
    try:
        socket.send_fds(sock, [b"f"], [0, 1, 2])
    except (BrokenPipeError, ConnectionResetError):     # the root program or pkexec has ended already. What follows then finds nothing to read
        pass
    # Now the root program has them. Ours would keep the pipes open: whoever writes to us would not notice that the work has ended
    nothing = os.open(os.devnull, os.O_RDWR)
    os.dup2(nothing, 0)
    os.dup2(nothing, 1)
    said = b""
    while some := _more(sock):
        said += some
    if not said:                                # the root program never took it
        sys.stderr.write(os.pread(messages, 4096, 0).decode(errors="replace"))
        return 126
    if said.startswith(b"!"):                   # it could not start the work, and says why
        sys.stderr.write(said[1:].decode(errors="replace") + "\n")
        return 1
    if not said[1:]:
        sys.stderr.write("virtual-virtman's root program ended before it could say how this went.\n")
        return 1
    code = int(said[1:])
    return code if code >= 0 else 128 - code    # ended by a signal, in the way that a shell says it


def _more(sock):
    """The next words of the root program, or nothing when it has let go of its end."""
    try:
        return sock.recv(4096)
    except ConnectionResetError:                # it went without taking what we sent
        return b""


if __name__ == "__main__":
    sys.exit(main(socket.socket(fileno=int(sys.argv[1])), int(sys.argv[2])))
