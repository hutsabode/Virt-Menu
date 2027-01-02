"""The screen of a connected computer over RDP. No GTK here.

VNC sends one picture for each question and without loss, which is good nearby and slow over a long or narrow line. Our program virtmenu-rdp runs on the other computer, takes the
picture from the same service as VNC does (so the lock screen and the sign-in are there as well, and nobody's session ends), and packs it for such a line. It speaks RDP on its
standard input and output, which SSH carries. So no port is opened there, and there is no second login. Its source is in helper/rdp.

It needs no administrator: the account that Connect uses keeps it in its own home, and may open the service's socket file already. So a computer that got VNC from an older Virt
Menu can have RDP as well, without anybody doing anything there. The name holds a number made from its contents, so an old one is never used by mistake."""
import functools
import gzip
import hashlib
import os
import shlex
import subprocess

from . import connect
from .debug import log

PROGRAMS = tuple(os.path.join(d, "helper", *more, "linux", "virtmenu-rdp") for d, more in
                 ((os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ()), ("/usr/lib/virtmenu", ()),
                  (os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ("bin",))))        # the last one: in the source
FOLDER = ".cache/virtmenu"                      # in the home of the account there. A cache, because it can be sent again at any time
SEND_TIME = 600                                 # seconds: 3 MB over a very narrow line
MISSING = "NO-RDP"
NOT_HERE = 9                                    # what the shell there answers when the program is complete and does not start

_there = set()                                  # the computers that are known to have it, so that only the first time needs a login of its own


@functools.cache
def program():
    """(name, the packed program). Raises connect.Trouble when this computer has none."""
    path = next((p for p in PROGRAMS if os.path.isfile(p)), None)
    if not path:
        raise connect.Trouble("other", "virtual-virtman's program for RDP is missing on this computer. Install virtual-virtman again.")
    with open(path, "rb") as f:
        data = f.read()
    return f"virtmenu-rdp-{hashlib.sha256(data).hexdigest()[:12]}", gzip.compress(data, 9, mtime=0)


def command():
    """What the shell there runs for one viewer."""
    at = f'"$HOME"/{FOLDER}/{program()[0]}'
    return f"sh -c {shlex.quote(f'[ -x {at} ] || {{ echo {MISSING} >&2; exit 1; }}; exec {at}')}"


def send(t):
    """Make sure that this computer has the program. Raises connect.Trouble."""
    if (t.address, t.port, t.manager) in _there:
        return
    name, packed = program()
    at = f'"$HOME"/{FOLDER}/{name}'
    # Another kind of processor or a system that is too old shows here, before anybody waits for a picture
    works = f"{at} --version >/dev/null || exit {NOT_HERE}"
    got = _run(t, f"if [ -x {at} ]; then {works}; echo HAVE; fi")
    new = f'"$HOME"/{FOLDER}/new.$$'
    if "HAVE" not in got.stdout.decode("utf-8", "replace"):
        log.info("RDP: sending the program to a computer, %d KB", len(packed) >> 10)
        # Under another name until it is complete, so a broken line leaves nothing that looks like the program. Older ones go
        _run(t, f"umask 077; mkdir -p \"$HOME\"/{FOLDER} && gzip -dc > {new} && chmod 700 {new} && rm -f \"$HOME\"/{FOLDER}/virtmenu-rdp-* && mv {new} {at} || {{ rm -f {new}; exit 1; }}; {works}",
             packed, SEND_TIME)
    _there.add((t.address, t.port, t.manager))


def forget(t):
    """It was not there after all, for example because somebody has emptied that folder."""
    _there.discard((t.address, t.port, t.manager))


def _run(t, line, data=b"", timeout=40):
    """Run a line for the shell there, as the account that Connect uses. data: what it reads."""
    cmd, more = connect.login(t.address, t.manager, None, t.port)
    try:
        r = subprocess.run([*cmd[:1], "-T", *cmd[1:], f"sh -c {shlex.quote(line)}"], input=data, capture_output=True, timeout=timeout, env=dict(os.environ, LC_ALL="C", **more))
    except (OSError, subprocess.TimeoutExpired) as e:
        raise connect.Trouble("slow", f"virtual-virtman's program for RDP could not be sent there: {e}") from e
    if r.returncode:
        said = r.stderr.decode("utf-8", "replace")
        log.info("RDP: code %s: %s", r.returncode, said.strip()[-400:])
        if r.returncode == 255:                 # SSH's own number: it did not get in
            raise connect.Trouble("login", str(connect.in_words(said, t.address, t.manager, 255, True)))
        raise connect.Trouble("other", ("virtual-virtman's program for RDP does not run there. It needs a processor of the kind x86-64 and a Linux from 2021 or later. That computer says: "
                                        if r.returncode == NOT_HERE else "virtual-virtman's program for RDP could not be put there. That computer says: ") + ((said.strip().splitlines() or ["nothing"])[-1])[-300:])
    return r
