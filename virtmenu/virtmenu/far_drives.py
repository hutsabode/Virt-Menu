"""The drives of a MeshCentral computer as ordinary folders of this one, so that every program here can use them: "Mesh Drives/office/Home" in the home folder. No GTK here.

The helper there gives out the files, with the rights of the person who is signed in there, see helper/drives.c. They come over a line of their own, as well encrypted as the one for the windows, and
sshfs makes the folder. So no program needs to know anything about it, and a program that was moved to that computer has the files of both.

    Mount    one such folder, for as long as its line lasts
    Drives   tells the helpers what is wanted, and has a Mount for each line that comes

What may be done is kept at the other end: the helper refuses every change unless the person here chose CHANGE for that computer. The folder is made read-only here as well, but only so that programs
see it at once."""
import os
import re
import socket
import subprocess
import threading
import time

from . import far
from .debug import log

OFF, LOOK, CHANGE = 0, 1, 2                     # DRIVES_* in helper/drives.h, and what the settings have under "drives"
ASK, ANEW = 1, 2
IS_OFF, READY, ASKING, REFUSED, UNANSWERED, STOPPED = range(6)
HELLO = b"VMDRIVE"                              # and then the level as a digit
WORDS = {OFF: "off", LOOK: "look only", CHANGE: "change and delete, too"}
WHY = {REFUSED: "The person at {name} did not allow it.", UNANSWERED: "Nobody at {name} answered the question, and that doesn't count as a yes.", STOPPED: "The person at {name} ended it there."}
SSHFS = "sshfs"
FRESH = 5                                       # seconds after which a folder's contents are asked for anew. Programs at the other computer change them, too
SILENT = 90                                     # seconds without an answer after which a line counts as dead. A program that waits for it would stand still for ever. A disk that sleeps needs some


def base():
    return os.path.join(os.path.expanduser("~"), "Mesh Drives")


def folder_name(name, taken=()):
    """A computer's name as that of a folder. taken: names that other computers have now."""
    plain = re.sub(r"[/\x00-\x1f\x7f]", " ", name).strip().lstrip(".").strip()[:80] or "computer"
    one, n = plain, 2
    while one in taken:
        one, n = f"{plain} ({n})", n + 1
    return one


def mounted(folder):
    """Whether something is mounted there. It doesn't touch the folder itself, because that would wait for a computer that has just vanished."""
    try:
        with open("/proc/self/mountinfo", "rb") as f:
            return os.fsencode(folder) in {re.sub(rb"\\([0-7]{3})", lambda m: bytes([int(m[1], 8)]), row.split()[4]) for row in f}
    except OSError:
        return False


def unmount(folder):
    """Take it away, also while a program still has something open there. That program gets an error then, and no more."""
    for how in ("-u", "-uz"):
        if mounted(folder):
            subprocess.run(["fusermount3", how, folder], capture_output=True, timeout=10)


class Mount:
    """One folder. run() lasts as long as it does."""

    def __init__(self, name, folder, level, where, carry=None):
        self.name, self.folder, self.level, self.where, self.carry = name, folder, level, where, carry
        self.since, self.there, self.said, self.program, self.ended = time.time(), False, "", None, False

    def command(self):
        label = re.sub(r"[^\w .()-]", "_", self.name)           # a comma would begin another option
        options = ["passive", "ro" if self.level != CHANGE else "rw", f"uid={os.getuid()}", f"gid={os.getgid()}", f"fsname={label}", f"dcache_timeout={FRESH}",
                   # Moving something to another disk there can't be done in one step. With this, sshfs says it in the way in which programs understand it: they copy and delete
                   "workaround=renamexdev"]
        return [SSHFS, "-f", "drives:/", self.folder, "-o", ",".join(options)]

    def run(self, s, changed=lambda: None):
        """s: the socket with the line, from which the first word was read."""
        try:
            os.makedirs(os.path.dirname(self.folder), exist_ok=True)
            unmount(self.folder)                # of a virtual-virtman that was killed
            os.makedirs(self.folder, exist_ok=True)
            if os.listdir(self.folder):         # it would hide what is in there
                raise OSError(f"{self.folder} has files of this computer in it. Move them away first.")
            with s:
                self.program = subprocess.Popen(self.command(), stdin=s.fileno(), stdout=s.fileno(), stderr=subprocess.PIPE, text=True, errors="replace", start_new_session=True)
            until = time.monotonic() + 30
            while self.program.poll() is None and not self.ended and time.monotonic() < until and not mounted(self.folder):
                time.sleep(0.05)
            if self.program.poll() is None and not self.ended:
                self.there = mounted(self.folder)
                log.info("Mesh drives: %s is at %s, %s, %s", self.name, self.folder, WORDS[self.level], self.where)
                changed()
            self.said = self.program.communicate()[1].strip()
        except FileNotFoundError as e:
            self.said = "The program sshfs is missing. Install it with: sudo apt install sshfs" if e.filename == SSHFS else str(e)
        except OSError as e:
            self.said = str(e)
        finally:
            self.there = False
            s.close()
            self.clean()
            log.info("Mesh drives: the folder of %s is gone%s", self.name, f": {self.said}" if self.said and not self.ended else "")

    def clean(self):
        """The empty folder goes as well. If it stayed, a program could put files there that never reach the other computer."""
        try:
            unmount(self.folder)
        except (OSError, subprocess.SubprocessError) as e:
            log.info("Mesh drives: %s can't be taken away: %s", self.folder, e)
        for d in (self.folder, os.path.dirname(self.folder)):
            try:
                os.rmdir(d)
            except OSError:
                pass

    def stop(self):
        """The person here wants it gone, or virtual-virtman ends."""
        self.ended = True
        try:
            unmount(self.folder)
        except (OSError, subprocess.SubprocessError) as e:
            log.info("Mesh drives: %s can't be taken away: %s", self.folder, e)
        if self.program and self.program.poll() is None:
            self.program.terminate()


class Drives:
    """rows(), find(row) and lender(): as in far_lines.Lines. keys: far.Keys. way(number): far_lines.STRAIGHT, RELAY or "" for its other line.
    ask(): whether the person at the other computer has to agree first. pictures(level, ask): what they see, as bytes for drives.c.
    over(number, text): the person there doesn't want it. changed(): something new for the page. Both are called from any thread."""
    TICK = 0.5
    where = staticmethod(lambda number: far.PREFIX + number)            # under which address lender has this computer's helper, see FarDrivesPages.drives_where()

    def __init__(self, keys, rows, find, lender, way, ask, pictures, over=lambda _number, _text: None, changed=lambda: None, where=None):
        self.where = where or self.where        # a VM of this computer has its own line, and the wishes go there
        self.keys, self.rows, self.find, self.lender, self.way, self.ask, self.pictures, self.over, self.changed = keys, rows, find, lender, way, ask, pictures, over, changed
        self.mounts, self.trouble, self.anew, self.relaying, self.again, self.closed = {}, {}, set(), set(), {}, False
        self.lock = threading.Lock()
        try:                                    # empty folders that a virtual-virtman left which was killed. One that is in use, or has something in it, stays
            for name in os.listdir(base()):
                os.rmdir(os.path.join(base(), name))
            os.rmdir(base())
        except OSError:
            pass
        threading.Thread(target=self.run, daemon=True, name="far drives").start()

    def press(self, number):
        """The person here has just chosen it. Only then is somebody asked again who said no before."""
        self.anew.add(number)
        self.trouble.pop(number, None)

    def guest(self, number):
        lender = self.lender()
        return lender and lender.guests.get(self.where(number))

    def run(self):
        while not self.closed:
            for number, row in dict(self.rows()).items():
                try:
                    self.look(number, row)
                except Exception:               # one computer must not hold up the others
                    log.exception("Mesh drives: looking after %s", row.get("name"))
            for number, m in list(self.mounts.items()):
                if m.level != self.rows().get(number, {}).get("drives", OFF) and not m.ended:
                    m.stop()
            time.sleep(self.TICK)

    def look(self, number, row):
        from .lend import CAN_DRIVES
        from .lend import DRIVES as KIND
        level, guest = row.get("drives", OFF), self.guest(number)
        if not guest or not guest.can & CAN_DRIVES:
            return
        ask, anew = bool(self.ask()), number in self.anew
        if guest.drives_told != (level, ask) or anew:
            self.anew.discard(number)
            guest.drives_told, guest.drives_wish, guest.drives = (level, ask), guest.drives_wish + 1, None
            guest.say(KIND, 0, level, guest.drives_wish << 8 | (ASK if ask else 0) | (ANEW if anew else 0), self.pictures(level, ask) if level else b"")
            self.again[number] = time.monotonic() + (3 if self.way(number) != "straight" else far.PATIENCE)
            return
        state = self.state(number)
        if level and state in WHY:
            guest.drives = None
            self.trouble[number] = WHY[state].format(name=row["name"])
            log.info("Mesh drives: %s", self.trouble[number])
            self.over(number, self.trouble[number])
        elif level and state == READY and number not in self.mounts and number not in self.relaying and time.monotonic() > self.again.get(number, 0):
            # It hasn't called by itself, so there is no straight way
            server, computer = self.find(row)
            if server and server.connected and computer and computer.on:
                self.relaying.add(number)
                threading.Thread(target=self.relay, args=(number, row, server), daemon=True, name="far drives relay").start()

    def state(self, number):
        """What the helper said about the newest wish, or None."""
        guest = self.guest(number)
        said = guest and guest.drives
        return said[0] if said and said[1] >> 8 == guest.drives_wish else None

    def relay(self, number, row, server):
        from .mesh import MeshError
        try:
            _who, s, carry = far.through_mesh(server, row["node"], self.keys, {number: far.base64.b64decode(row["cert"])}, far.DRIVES_THERE)
        except (OSError, MeshError, ValueError) as e:
            log.info("Mesh drives: no line to %s through MeshCentral: %s", row["name"], e)
            self.trouble[number] = f"The line for the files doesn't come about: {e}."
            self.again[number] = time.monotonic() + 15
        else:
            self.came(number, s, "through MeshCentral", carry)
        finally:
            self.relaying.discard(number)

    def came(self, number, s, where, carry=None):
        """A line with files is there. Stays in this thread for as long as it lasts."""
        try:
            s.settimeout(far.PATIENCE)
            word = s.recv(8, socket.MSG_WAITALL)
            s.settimeout(None)
        except OSError:
            word = b""
        row = self.rows().get(number, {})
        level = row.get("drives", OFF)
        if self.closed or not level or word != HELLO + str(level).encode():         # the helper calls again with what was chosen meanwhile
            s.close()
            return
        if carry:
            carry.silent = SILENT
        with self.lock:
            old = self.mounts.pop(number, None)
            if old:
                old.stop()
                old.clean()
            taken = {os.path.basename(m.folder) for m in self.mounts.values()}
            m = self.mounts[number] = Mount(row["name"], os.path.join(base(), folder_name(row["name"], taken)), level, where, carry)
        self.trouble.pop(number, None)
        try:
            m.run(s, self.changed)
        finally:
            if self.mounts.get(number) is m:
                del self.mounts[number]
                self.again[number] = time.monotonic() + far.PATIENCE
                if m.said and not m.ended and time.time() - m.since < 30:
                    self.trouble[number] = m.said
            self.changed()

    def text(self, number):
        """(one line for the page, the folder or "")."""
        from .lend import CAN_DRIVES
        row, m, guest = self.rows().get(number, {}), self.mounts.get(number), self.guest(number)
        level = row.get("drives", OFF)
        if m and m.there:
            return f"{m.folder}, {m.where}", m.folder
        if self.trouble.get(number):
            return self.trouble[number], ""
        if not level:
            return "", ""
        if not guest:
            return "They come back when the computer is connected.", ""
        if not guest.can & CAN_DRIVES:
            return "The helper there can't do that. Press Update beside the computer on Move Programs, Mesh. If there is no such button, nobody is signed in there.", ""
        return ("The person there is being asked now." if self.state(number) == ASKING else "Connecting…"), ""

    def report(self):
        """For the Debug report."""
        out = []
        for number, row in dict(self.rows()).items():
            m, guest = self.mounts.get(number), self.guest(number)
            out.append(f"Drives of {row.get('name')}: {WORDS.get(row.get('drives', OFF))}. {self.text(number)[0]}"
                       + (f" Since {time.strftime('%T', time.localtime(m.since))}" + (f", {m.carry.heard / 1e6:.1f} MB came and {m.carry.sent / 1e6:.1f} MB went" if m.carry else "") if m else "")
                       + (f" Helper: {guest.drives}, wish {guest.drives_wish} {guest.drives_told}" if guest else ""))
        return "\n".join(out)

    def close(self):
        self.closed = True
        for m in list(self.mounts.values()):
            m.stop()
            m.clean()
