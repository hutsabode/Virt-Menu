"""Connects a computer for Move Programs without MeshCentral: virtual-virtman makes one small folder, the person runs one command in it on the other computer, and its answer comes back. Or SSH does
both in one go. No GTK here.

It is the same folder for every system, so nobody has to know beforehand what the other computer needs: data/far-kit/install.sh and install.cmd find that out there. NetBSD is the reason for it,
because there is no MeshCentral agent for it, and its Linux layer runs the Linux helper.

The sign-in of far.py stays as it is. The folder tells the helper our certificate, and its answer tells us the helper's. Neither is a secret. What counts is that the answer really comes from that computer, and
here the person or SSH carries it, and nobody in between. A helper whose answer was not read is sent away, as any stranger is."""
import base64
import io
import os
import re
import ssl
import tarfile
import uuid

from . import connect, far_mesh, gpu, guest

KIT = "/usr/share/virtmenu/far-kit"
FOLDER = "virtual-virtman-helper"               # what the folder is called that the person carries over
WORDS = re.compile(r"^(DONE|VERSION|CERT|TAKEN|PROBLEM|SYSTEM|NAME)\b ?(.*?)\s*$", re.M)
LONG = 1200                                     # seconds: NetBSD fetches the Linux libraries first
NODE = "hand-"                                  # how the "node" of such a computer begins in the settings, where the others have the number that their MeshCentral server gave them

# What the shell of the other computer does with what SSH sends: the password in the first line, or nothing, and then the packed folder. "read" takes no byte more than its line. The password goes to sudo
# through a pipe, and stands in no command line, where everybody on that computer could read it. base64, because the way carries text, and NetBSD has it in openssl.
# All in one line, because the shell of an account can be csh, which allows no line break in quotes.
THERE = r"""sh -c 'umask 077; IFS= read -r p; d=$(mktemp -d /var/tmp/virtual-virtman.XXXXXX) || { echo PROBLEM There is no room in /var/tmp.; exit 1; }; if command -v base64 >/dev/null; then base64 -d; else openssl base64 -d; fi | tar xzf - -C "$d" || echo PROBLEM The files did not arrive there.; if [ "$(id -u)" = 0 ]; then sh "$d/install.sh" $1; elif command -v sudo >/dev/null; then printf "%s\n" "$p" | sudo -S -p "" sh "$d/install.sh" $1 || echo PROBLEM This account could not become root there with sudo.; else echo PROBLEM This account is not root, and there is no sudo. Use root, or carry the folder over.; fi; rm -rf "$d"' sh """

# connect.py's words for these are about Ubuntu and Fedora. Here it can be any system, and a fresh NetBSD has no SSH server running, no sudo, and lets root in only with a key. The folder works everywhere
NO_SSH = {"refused": "It is on, but has no SSH server running. Press Save the folder instead: that way needs no SSH.",
          "login": "It refused {account}'s login. Many systems never let root in with a password. Press Save the folder instead: that way needs no SSH.",
          "nopassword": "It takes only SSH keys, and knows none of this computer. Press Save the folder instead: that way needs no SSH."}


class Taken(connect.Trouble):
    """It shows somebody else's windows already. name: whose."""

    def __init__(self, name):
        super().__init__("other", f"It is connected to {name} already.")
        self.name = name


def is_by_hand(row):
    return str(row.get("node", "")).startswith(NODE)


def files(settings, vms=(), kit=None, helpers=None):
    """{name: (content, whether it is a program)} of the folder. settings: far.settings_for(). vms: the uuids of this computer's VMs that have a line already."""
    def read(path):
        with open(path, "rb") as f:
            return f.read()
    out = {n: (read(os.path.join(gpu.P(kit or KIT), n)), n.endswith(".sh")) for n in ("install.sh", "netbsd.sh", "install.cmd", "remove.cmd")}
    for kind, name in (("linux", "virtmenu-helper"), ("windows", "virtmenu-helper.exe")):
        out[name] = (helpers[kind] if helpers else read(gpu.P(next(iter(guest.helper_files(kind).values())))), True)
    out["settings"] = (settings, False)
    # Both ways in which programs write the number of a mainboard, as in far_mesh.hardware()
    boards = sorted({w for u in vms for w in (str(uuid.UUID(u)), str(uuid.UUID(bytes_le=uuid.UUID(u).bytes)))})
    lines = [*(f"boot={b}" for b in [far_mesh.boot_id()] if b), *(f"vm={b}" for b in boards)]
    out["not-these"] = ("\n".join((*lines, "")).encode(), False)
    return out


def save(folder, kit):
    """Write the folder into this one, and return where it is now. One that is there gets the new files, and keeps the answers that are in it."""
    at = os.path.join(folder, FOLDER)
    os.makedirs(at, exist_ok=True)
    for name, (data, program) in kit.items():
        path = os.path.join(at, name)
        with open(path, "wb") as f:
            f.write(data)
        try:
            os.chmod(path, 0o755 if program else 0o644)
        except OSError:                         # a stick with a Windows file system knows no such thing, and needs none
            pass
    return at


def understood(text):
    """What install.sh or install.cmd said: {"cert": bytes, "version", "system", "name"}. Raises Taken or connect.Trouble. The file can come from anywhere, so nothing in it is taken as it is."""
    got = {word: rest for word, rest in WORDS.findall(text)}
    if "PROBLEM" in got:
        raise connect.Trouble("other", got["PROBLEM"][:400])
    if "TAKEN" in got:
        raise Taken(got["TAKEN"][:80])
    try:
        cert = base64.b64decode(got["CERT"], validate=True)
        ssl.DER_cert_to_PEM_cert(cert)
        if not 100 < len(cert) < 6000 or cert[0] != 0x30:         # a certificate begins like this, and something else would only fail later, without a word why
            raise ValueError
    except (KeyError, ValueError) as e:
        raise connect.Trouble("other", "There is no certificate in this answer. Was install.sh or install.cmd run to its end?") from e

    def clean(word, most):
        return "".join(c for c in got.get(word, "") if c.isprintable())[:most].strip()
    version = clean("VERSION", 20)
    return {"cert": cert, "version": version if re.fullmatch(r"\d+(\.\d+)*", version) else "", "system": clean("SYSTEM", 60), "name": clean("NAME", 60)}


def packed(kit):
    """The folder as one text for THERE."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as t:
        for name, (data, program) in kit.items():
            if name.endswith((".cmd", ".exe")):           # for Windows, which doesn't come this way
                continue
            i = tarfile.TarInfo(name)
            i.size, i.mode = len(data), 0o755 if program else 0o644
            t.addfile(i, io.BytesIO(data))
    return base64.encodebytes(out.getvalue()).decode()


def over_ssh(address, account, password, port, kit, replace=False):
    """Connect this computer over SSH, and return understood(). password: "" for a login with a key, which has to be enough for root there then. Raises Taken or connect.Trouble."""
    if "\n" in password:
        raise connect.Trouble("login", "A password has no line break.")
    r = connect.ssh_run(address, account, THERE + ("replace" if replace else "install"), f"{password}\n{packed(kit)}", password or None, port, LONG)
    if WORDS.search(r.stdout):
        # The helper's own word comes first, and the shell's "PROBLEM" about sudo only follows it
        first = re.search(r"^(PROBLEM|TAKEN)\b.*$", r.stdout, re.M)
        return understood(first[0] if first else r.stdout)
    wrong = connect.in_words(r.stderr, address, account, r.returncode, not password)
    raise connect.Trouble(wrong.kind, NO_SSH[wrong.kind].format(account=account)) if wrong.kind in NO_SSH else wrong
