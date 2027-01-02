"""Install the Deskflow CD in a Linux VM from this window, without seeing the VM's desktop. No GTK here.

A new Linux VM with a graphics card of its own has its main screen on that card's monitor. This window shows only the virtual screen beside it until the helper is in, and the helper's CD opens on
the main screen. So nobody could install the helper from here. The guest agent is no way in either: SELinux, in Fedora and its relatives, doesn't let it install anything.

The way in is a text console of its own, a virtio console. Linux calls it /dev/hvc0, and systemd opens a sign-in on it by itself (systemd-getty-generator), so nothing has to be changed in the VM.
Whoever signs in there is a person like on any other screen, and sudo works as usual. This signs in with the name and the password that the person gives, finds the CD and runs its install.sh.
"""
import base64
import os
import pty
import re
import select
import subprocess
import time
import tty
import xml.etree.ElementTree as ET

BOOT = 300                                      # seconds for the VM to start until it asks for a name
SIGN_IN = 90                                    # for everything about the password. A wrong one takes some seconds, and a slow computer more
INSTALL = 1800                                  # the agents come from the internet, and the first look at Fedora's list of programs alone can take minutes
QUIET = 1.5                                     # seconds without a letter, after which what stands there is a question
PLAIN = re.compile(rb"\x1b\[[0-?]*[ -/]*[@-~]|\x1b[\]P][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[()][\w]|\x1b[=>78c]|\r|\x00")      # colours, titles and questions to the terminal
NAME = re.compile(rb"login: *\Z")               # never translated. "Last login: ..." goes on after it, so only the end counts
SECRET = re.compile(rb"\n[^\n]*(?::|\xef\xbc\x9a) *\Z")      # "Password:" in any language. The second one is the colon of Chinese and Japanese
MARK = re.compile(rb"@@(\w+) ?(\d*)@@")

# What runs as the person. Its text goes over in base64, so its marks can't be taken for answers when the console repeats what is typed.
# sudo reads the password from its input and not from the console. So it works with every sudo, also the new one in Ubuntu, which words its question in another way.
PERSON = r"""
say() { printf "@@%s@@\n" "$1"; }
export LC_ALL=C.UTF-8 TERM=dumb
if [ "$(id -u)" = 0 ]; then sh -c "$ROOT" </dev/null; exit; fi
command -v sudo >/dev/null || { say nosudo; exit; }
sudo -k
stty -echo; say secret; IFS= read -r p; stty echo
printf "%s\n" "$p" | sudo -S true 2>/dev/null || { say nosudo; exit; }
printf "%s\n" "$p" | sudo -k -S sh -c "$ROOT"
"""
# What runs as root. The desktop may have opened the CD as well, and a second mount beside it does no harm. A new drive takes a moment to appear,
# and it can look like a USB disk instead of a CD drive, depending on libvirt. Only discs are mounted.
ROOT = r"""
say() { printf "@@%s@@\n" "$1"; }
d=$(mktemp -d); found=
for i in 1 2 3 4 5 6 7 8 9 10; do
    for c in /dev/sr* /dev/sd*; do
        mount -t iso9660 -o ro "$c" "$d" 2>/dev/null || continue
        [ -f "$d/virtmenu-helper-linux" ] && { found=1; break 2; }
        umount "$d"
    done
    sleep 1
done
[ "$found" ] || { rmdir "$d"; say nodisc; exit; }
say begin
sh "$d/install.sh" 2>&1; code=$?
umount "$d"; rmdir "$d"
say "ended $code"
"""


class DoorError(Exception):
    """In words for the person."""


# ---- the console in the VM's definition

def port(root):
    """The name by which virsh finds the virtio console, or None. In a running VM each part has one. "" in a saved definition, where it has none."""
    for c in root.findall("devices/console"):
        t = c.find("target")
        if t is not None and t.get("type") == "virtio":
            a = c.find("alias")
            return a.get("name") if a is not None else ""
    return None


def add(root):
    """Give the VM the console, if it has none. The serial port must stay the first one: libvirt and virsh take the first console for the main one, and libvirt only makes up the entry for the
    serial port when there is no console at all. Says whether something was changed."""
    if port(root) is not None:
        return False
    devs = root.find("devices")
    serial = next((s for s in devs.findall("serial")), None)
    if not devs.findall("console") and serial is not None:
        first = ET.SubElement(devs, "console", type=serial.get("type", "pty"))
        t = serial.find("target")
        ET.SubElement(first, "target", type="serial", port=(t.get("port") if t is not None else None) or "0")
    ET.SubElement(ET.SubElement(devs, "console", type="pty"), "target", type="virtio")
    return True


# ---- the talk

class Wire:
    """virsh console, which wants a terminal. Nothing that goes over it is written to a file."""

    def __init__(self, uri, uuid, name):
        self.fd, other = pty.openpty()
        tty.setraw(other)                       # or this end would repeat what is sent, the password too
        self.proc = subprocess.Popen(["/usr/bin/virsh", "--connect", uri, "console", uuid, "--devname", name, "--force"], stdin=other, stdout=other, stderr=other, start_new_session=True)
        os.close(other)

    def read(self, seconds):
        """What has come, b"" for nothing."""
        if not select.select([self.fd], [], [], seconds)[0]:
            return b""
        try:
            got = os.read(self.fd, 65536)
        except OSError:                         # virsh has ended
            got = b""
        if not got:
            raise DoorError("The connection to the VM's text console ended. Is the VM still on?")
        return got

    def write(self, data):
        os.write(self.fd, data)

    def close(self):
        """virsh catches the friendly signal and then waits for itself, seen with libvirt 12. Without an end by force the installation was done and its page waited forever."""
        self.proc.terminate()
        try:
            self.proc.wait(1)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        os.close(self.fd)


class Talk:
    """Signs in and installs. wire: has read(seconds) and write(data). show: takes the lines of the installation. ended: says whether the person has given up."""

    def __init__(self, wire, show=lambda _line: None, ended=lambda: False):
        self.wire, self.show, self.ended, self.raw = wire, show, ended, b""
        self.missing = ""                       # the parts that install.sh could not install, in its words

    def _more(self, seconds):
        if self.ended():
            raise DoorError("Stopped.")
        got = self.wire.read(seconds)
        self.raw += got
        return bool(got)

    def text(self):
        return PLAIN.sub(b"", self.raw)

    def _until(self, fits, seconds, nudge=None):
        """Read until the console is quiet and fits(text) gives something. Returns that, or None when the time is over. nudge: what to send every five seconds."""
        end, last = time.monotonic() + seconds, time.monotonic()
        while time.monotonic() < end:
            if self._more(QUIET):
                continue
            found = fits(self.text())
            if found:
                return found
            if nudge and time.monotonic() - last > 5:
                self.wire.write(nudge)
                last = time.monotonic()
        return None

    def _marks(self, seconds):
        """Each mark as it comes. The lines after "begin" are for the person. Before it there is only what was typed, and sudo's question."""
        begun, end = False, time.monotonic() + seconds
        while time.monotonic() < end:
            line, newline, rest = self.raw.partition(b"\n")
            if not newline:
                self._more(1)
                continue
            self.raw = rest
            line = PLAIN.sub(b"", line)
            m = MARK.search(line)
            if m:
                begun = begun or m[1] == b"begin"
                yield m[1].decode(), int(m[2] or 0)
            elif begun and line.strip():
                line = line.decode("utf-8", "replace")
                if line.startswith("Not installed:"):
                    self.missing = line.split(":")[1].split(".")[0].strip()
                self.show(line)
        raise DoorError("The VM took too long. Look at its screen, and try again.")

    def install(self, user, password):
        """Returns the parts that are missing, "" when everything is in. Raises DoorError when the helper itself is not."""
        self.wire.write(b"\r")
        if not self._until(NAME.search, BOOT, b"\r"):
            # Somebody, or a try that was cut off, is signed in there. This console has no other use, so end that and ask once more
            self.raw = b""
            self.wire.write(b"\x03\x04")
            if not self._until(NAME.search, 20, b"\r"):
                raise DoorError("The VM doesn't ask for a name on its text console. It may still be starting, or it has another kind of Linux. Install from the CD inside the VM instead.")
        self.raw = b""
        self.wire.write(user.encode() + b"\r")
        if not self._until(SECRET.search, SIGN_IN):
            raise DoorError("The VM didn't ask for the password.")
        self.raw = b""
        self.wire.write(password.encode() + b"\r")
        # Both answers end without a newline: the next question for a name, or the prompt of the person's shell
        end = self._until(lambda text: text.strip() and text, SIGN_IN)
        if not end:
            raise DoorError("The VM didn't answer after the password.")
        if NAME.search(end):
            raise DoorError("The VM didn't take this name and password. Use those with which you sign in to the VM.")
        self.raw = b""
        both = f"ROOT='{ROOT}'\n{PERSON}"
        self.wire.write(b'exec sh -c "$(echo ' + base64.b64encode(both.encode()) + b' | base64 -d)"\r')
        for mark, code in self._marks(INSTALL):
            if mark == "secret":
                self.wire.write(password.encode() + b"\r")
            elif mark == "nosudo":
                raise DoorError("This account may not install programs in the VM. Use the one that you made when you installed Linux, or root.")
            elif mark == "nodisc":
                raise DoorError("The Deskflow CD is not in the VM. Press Insert Deskflow CD, and then Install once more.")
            elif mark == "ended":
                # Without the internet the agents can't come. The helper is in all the same, and it is what the picture needs
                if code and (not self.missing or "helper" in self.missing.split()):
                    raise DoorError("Deskflow was not installed. The reason is in the text below.")
                return self.missing
