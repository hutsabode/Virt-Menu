"""What a VM writes to its serial port while it starts: its BIOS from the first moment, then the system. No GTK here.

libvirt keeps it in a file for each VM, from switching on until the next start. (It has to append: otherwise it makes a file
of its own that only root can read.) So it is there without a window, a screen or a
helper in the VM. The file belongs to root, so the hook makes it before each start in a way that the group libvirt may read.
"""
import glob
import grp
import os
import re
import shlex
import subprocess
import threading
import time
import xml.etree.ElementTree as ET

from .gpu import P, GpuError

FOLDER = "/var/log/libvirt"                     # libvirt's own: a VM must also start when virtual-virtman is gone
NEEDS = (2, 3, 1)                               # the Linux helper that makes the whole start a text
PART = 4 << 20
SAID = "[Virt Menu helper] "


def path_for(uuid):
    return f"{FOLDER}/virtmenu-boot-{uuid}.log"


def options(uuid, door=False):
    """virt-install's options for a new VM. door: it gets the text console of second_door.py, too. The serial port has to be named first then, because the first console is the main one."""
    return ["--serial", f"pty,log.file={path_for(uuid)},log.append=on", *(["--console", "pty,target.type=serial", "--console", "pty,target.type=virtio"] if door else [])]


def first_port(root):
    """The serial port that systems call ttyS0 and COM1."""
    ports = [s for s in root.findall("devices/serial") if s.find("target") is None or s.find("target").get("type") != "usb-serial"]
    return min(ports, key=lambda s: int((s.find("target").get("port") if s.find("target") is not None else "") or 0), default=None)


def is_kept(root):
    """Does this definition keep the messages where we look for them?"""
    port = first_port(root)
    log = port.find("log") if port is not None else None
    return log is not None and log.get("append") == "on" and log.get("file") == path_for(root.findtext("uuid", ""))


def keep(root):
    """Let libvirt keep what the VM writes to its first serial port. A VM without a port gets one."""
    devs, uuid = root.find("devices"), root.findtext("uuid")
    port = first_port(root)
    if port is None:
        port = ET.SubElement(devs, "serial", type="pty")
        ET.SubElement(port, "target", port="0")
    for console in devs.findall("console"):     # libvirt shows the first port a second time, as the console, and the two must agree
        t = console.find("target")
        if t is None or t.get("type", "serial") == "serial":
            devs.remove(console)
    if devs.find("console") is not None:        # another kind is left, see second_door.py. Then libvirt doesn't show the port by itself, and it has to be the first one
        main = ET.Element("console", type="pty")
        ET.SubElement(main, "target", type="serial", port=(port.find("target").get("port") if port.find("target") is not None else None) or "0")
        devs.insert(list(devs).index(devs.find("console")), main)
    for old in port.findall("log"):
        port.remove(old)
    log = ET.Element("log", file=path_for(uuid), append="on")
    port.insert(1 if port.find("source") is not None else 0, log)


def moved(root):
    """A copy of a VM must not write to the file of the first one. Says whether something was changed."""
    port = first_port(root)
    log = port.find("log") if port is not None else None
    if log is None or not log.get("file", "").startswith(f"{FOLDER}/virtmenu-boot-") or is_kept(root):
        return False
    keep(root)
    return True


def ready(root):
    """As root, before a VM starts: an empty file that the group libvirt may read, and no files of VMs that are gone."""
    if not is_kept(root):
        return
    path = P(path_for(root.findtext("uuid")))
    if os.path.lexists(path):
        os.unlink(path)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o640)
    try:
        try:
            os.fchown(fd, 0, grp.getgrnam("libvirt").gr_gid)
            os.fchmod(fd, 0o640)
        except (KeyError, PermissionError):
            pass                                # then only root can read it, and the page says so
    finally:
        os.close(fd)
    known = ""
    for f in glob.glob(P("/etc/libvirt/qemu/*.xml")) + glob.glob(P("/run/libvirt/qemu/*.xml")):
        with open(f, encoding="utf-8", errors="replace") as text:
            known += text.read()
    for f in glob.glob(P(path_for("*"))):
        if f != path and os.path.basename(f)[len("virtmenu-boot-"):-len(".log")] not in known:
            os.unlink(f)


def read(uuid, start=0):
    """(what is new since start, where it ends now). A new start of the VM begins a new file, and start is then beyond its end."""
    with open(P(path_for(uuid)), "rb") as f:
        size = f.seek(0, os.SEEK_END)
        if size < start:
            start = 0
        f.seek(max(start, size - PART))
        data = f.read()
        return data, f.tell()


# Runs on another computer and passes on what a VM writes there. A line with the number of the start and a length comes before each piece, so that a new start is
# noticed. Length 0 is a sign of life: writing it fails when nobody reads any more, and that ends the program. The words after "!" are for the person.
FOLLOW = r"""
import os, sys, time
path, part, was, at = sys.argv[1], int(sys.argv[2]), None, 0
out = sys.stdout.buffer
def say(head, data=b""):
    out.write(head.encode() + b"\n" + data)
    out.flush()
quiet = 0
while True:
    try:
        with open(path, "rb") as f:
            s = os.fstat(f.fileno())
            if s.st_ino != was or s.st_size < at:
                was, at = s.st_ino, max(0, s.st_size - part)
                say("new %d %d" % (was, at))
            f.seek(at)
            data = f.read(1 << 18)
    except FileNotFoundError:
        data = b""
        if was != 0:
            was, at = 0, 0
            say("! none")
    except PermissionError:
        say("! closed")
        break
    if data:
        at += len(data)
        say("more %d" % len(data), data)
        continue
    quiet += 1
    if quiet % 20 == 0:
        say("more 0")
    time.sleep(0.5)
"""


class There:
    """The messages of a VM on another computer. They come over the same way as everything else from there: SSH, with virtual-virtman's key. One connection stays open while the
    page shows. read() and which() answer like the functions of this module, from what has come so far."""

    def __init__(self, uuid, command, env):
        """command, env: how ssh is started, see connect.login()."""
        self.data, self.before, self.start, self.problem, self.over = bytearray(), 0, None, "Connecting…", False
        self.lock, self.said = threading.Lock(), []
        line = f"python3 -u -c {shlex.quote(FOLLOW)} {shlex.quote(path_for(uuid))} {PART}"
        try:
            self.child = subprocess.Popen([*command[:1], "-T", *command[1:], line], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=dict(os.environ, LC_ALL="C", **env))
        except OSError as e:
            self.child, self.problem = None, f"SSH could not be started: {e}"
            return
        # What ssh says is read all the time, or it would stop once nobody does
        threading.Thread(target=lambda: self.said.extend(self.child.stderr), daemon=True).start()
        threading.Thread(target=self._follow, daemon=True).start()

    def _follow(self):
        out = self.child.stdout
        while head := out.readline().decode("utf-8", "replace").split():
            with self.lock:
                if head[0] == "new":
                    self.start, self.before, self.problem = int(head[1]), int(head[2]), ""
                    self.data.clear()
                elif head[0] == "!":
                    self.data.clear()
                    self.start, self.problem = None, NOT_YET if head[1] == "none" else "The account there may not read the messages. It has to be in the group libvirt."
            if head[0] == "more":
                piece = out.read(int(head[1]))
                with self.lock:
                    self.data += piece
                    if len(self.data) > 2 * PART:       # a VM can write for weeks
                        gone = len(self.data) - PART
                        del self.data[:gone]
                        self.before += gone
        self.child.wait()
        if not self.over and "group libvirt" not in self.problem:
            said = b"".join(self.said).decode("utf-8", "replace").strip().splitlines()
            self.problem = "The connection to that computer ended, so nothing new comes. Open this page again to connect." + (f" SSH says: {said[-1][:300]}" if said else "")

    def read(self, start=0):
        """See read(). Raises OSError with the reason as long as there is nothing."""
        with self.lock:
            if not self.data and self.problem:
                raise OSError(0, self.problem)
            size = self.before + len(self.data)
            if size < start:
                start = 0
            return bytes(self.data[max(0, start - self.before):]), size

    def which(self):
        """Tells one start from the next."""
        return self.start and (self.start, 0)

    def close(self):
        self.over = True
        if self.child:
            self.child.terminate()


NOT_YET = "The VM has not been started since its messages are kept."


def end(uuid):
    try:
        return os.stat(P(path_for(uuid))).st_size
    except OSError:
        return 0


def has_setup(root):
    """UEFI has a setup. The old BIOS has none."""
    osel, loader = root.find("os"), root.find("os/loader")
    return osel is not None and osel.get("firmware") == "efi" or loader is not None and loader.get("type") == "pflash"


def in_setup(data):
    return any("Device Manager" in x for x in plain(data))


CONSOLE = re.compile(rb"Linux version \d|\[(?:\x1b\[[\d;]*m)?\s*(?:OK|FAILED)\s*(?:\x1b\[[\d;]*m)?\]| login: ")


def speaks(data, before=False):
    """Does the VM's system use the serial port as a console? The helper alone does not count. A restart begins with the BIOS again."""
    last = max((m.start() for m in CONSOLE.finditer(data)), default=-1)
    bios = data.rfind(b"BdsDxe: loading")
    return last > bios if max(last, bios) >= 0 else before


def silent_for(uuid):
    """Seconds since the VM wrote something."""
    try:
        return time.time() - os.stat(P(path_for(uuid))).st_mtime
    except OSError:
        return float("inf")


def setup_in_menu(data):
    """Newer firmware, such as Ubuntu 26.04's, opens its list of boot devices first, and the setup is an entry in it. Which one, from 0, or None."""
    lines = [x.strip(" │║") for x in plain(data)]
    begin = max((i for i, x in enumerate(lines) if x.startswith("Please select boot device")), default=None)
    if begin is None:
        return None
    end = next((i for i in range(begin, len(lines)) if "move selection" in lines[i]), None)
    entries = [x for x in lines[begin + 1:end] if len(x) > 1] if end else []
    return next((i for i, x in enumerate(entries) if x == "EFI Firmware Setup"), None)


def which(uuid):
    """Tells one start from the next: the hook makes a new file each time."""
    try:
        s = os.stat(P(path_for(uuid)))
        return s.st_ino, s.st_ctime_ns if not s.st_size else 0
    except OSError:
        return None


def plain(data):
    """The lines of it, without colours and without the places on the screen."""
    text = data.decode("utf-8", "replace") if isinstance(data, bytes) else data
    text = re.sub(r"\x1b[P\]X^_].*?(?:\x1b\\|\x07)", "", text, flags=re.S)
    text = re.sub(r"\x1b\[[0-9;]*[HfJd]", "\n", text)      # written somewhere else on the screen: another line
    text = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b[()*+#%][0-9A-Za-z]|\x1b[ -~]", "", text)
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text.replace("\r\n", "\n").replace("\r", "\n"))
    return [x.rstrip() for x in text.split("\n") if x.strip()]


# (pattern, title, why, what to do). The first that fits a line counts.
# The emergency prompt of initramfs-tools stands at the beginning of its line. Anywhere else the word is harmless: dracut, which Ubuntu 26.04 uses, writes at every start
# "Booting initrd of Ubuntu 26.04.1 LTS dracut-110-11ubuntu0.1 (Initramfs)."
KNOWN = [(re.compile(p, re.I), *rest) for p, *rest in (
    (r"BdsDxe: starting \w+ \"EFI Internal Shell\"|BdsDxe: No bootable option (?:or device )?was found|Boot Failed\. EFI (?:DVD/CDROM|Hard Drive)|No bootable device|Boot failed: not a bootable disk",
     "The BIOS found nothing to start from", "No disk or disc of this VM holds a system that this kind of BIOS can start.",
     "Look at the VM's page Hardware, Boot Options, and at whether the disk is still there. A system that was installed with the old BIOS does not start with UEFI, and the other way round. Overview, on the same page, shows which one the VM has."),
    (r"BdsDxe: failed to (?:load|start) .*(?:Access Denied|Security Violation)",
     "Secure Boot refused the system", "The VM has Secure Boot, and what it should start is not signed for it.", "Choose UEFI on the VM's page Hardware, Overview, or start a signed system."),
    (r"grub rescue>|error: .*(?:no such (?:device|partition)|unknown filesystem|file .* not found)|you need to load the kernel first",
     "GRUB cannot find its files", "The disk was changed, or a partition that GRUB needs is gone.", "Start the VM from the disc of its system and repair GRUB there."),
    (r"VFS: Unable to mount root fs|Cannot open root device|ALERT!.*does not exist|dracut.*(?:does not exist|Could not boot)|Gave up waiting for root|Timed out waiting for device .*root|^\s*\(initramfs\)",
     "Linux cannot find its own disk", "The kernel started, but not the disk with the system. Often the disk was moved to another kind of connection, or the startup image lacks a driver.",
     "On the VM's page Hardware, go back to the type that the disk had before. Or choose an older kernel in GRUB's menu."),
    (r"Kernel panic - not syncing", "Linux's kernel stopped", "The kernel met something that it cannot go on from. The lines before it say what.", "Choose an older kernel in GRUB's menu. If a card was passed through just before, try a start without it."),
    (r"Timed out waiting for device (.*)", "A disk that the start needs is missing", "The system waited for this disk, and it did not come.",
     "If the disk was taken out of the VM on purpose, remove its line from /etc/fstab in the VM. Otherwise add it again with Add Hardware, Storage."),
    (r"emergency mode|Emergency Shell|rescue mode", "Linux stopped and waits for somebody", "Something that the start needs did not work, often a disk in /etc/fstab that is gone.",
     "The lines before it name what failed. On the VM's screen, or with “Type here”, sign in and look at: journalctl -xb"),
    (r"UNEXPECTED INCONSISTENCY|fsck.*(?:failed|exit)|EXT4-fs error|XFS .*(?:corrupt|error)|BTRFS.*(?:error|corrupt)|I/O error, dev (?!sr|fd|loop)",
     "The disk of the VM has errors", "Its file system was found damaged, or the disk did not answer.", "Make a copy of the disk before anything else. Then check it from the disc of the VM's system."),
    (r"Out of memory|oom-kill|Initramfs unpacking failed", "The VM has too little memory", "It ran out of memory while it started.", "Give it more on its page Hardware, Memory."),
    (r"NVRM:.*(?:fail|error|RmInit)|nvidia.*probe.*fail|amdgpu.*(?:\*ERROR\*|Fatal error|probe.*fail)|nouveau.*(?:fail|error)|(?:i915|xe) .*(?:\*ERROR\*|probe.*fail)",
     "The driver of the graphics card reports an error", "The system in the VM started, but its driver has trouble with the card.", "Shut the VM down and start it again. If it stays, see Passthrough and the debug report."),
    # A service that only waits for the network. Nothing is broken when it gives up, but everything that comes after the network is late, and the general advice below would not say so
    (r"Failed to start (?:NetworkManager-wai|systemd-networkd-wai)", "The start waited for the network until it gave up",
     "A network card of the VM got no address in time, so the start stood still, often for a minute or two. The system works, and only the desktop and the sign-in came late.",
     "In the VM's terminal, networkctl and nmcli device show which card is still waiting. Give it an address or turn it off there. If nothing in the VM needs the network while it starts, such as a network "
     "folder in /etc/fstab, the waiting can be turned off: sudo systemctl disable NetworkManager-wait-online.service systemd-networkd-wait-online.service"),
    (r"Failed to start (.*)|Dependency failed for (.*)", "Something did not start", "The system goes on without it, but a part of it is missing.",
     "Open the VM's terminal and type: systemctl --failed"),
)]
BAD = re.compile(r"\b(?:fail(?:ed|ure)?|error|panic|unable to|cannot|fatal|corrupt\w*|segfault)\b|\*ERROR\*|\[FAILED\]|BUG:|Oops", re.I)
# The sockets of sssd, for sign-ins with a company's directory: Ubuntu has them installed, and without settings for sssd they never start. When sssd itself fails, a line of its own says so.
HARMLESS = re.compile(r"Dependency failed for sssd-|BdsDxe: failed to load|error[- ]correct|errors=remount-ro|errors: 0\b|Correctable Errors|RAS:|ERST:|Command line:|no error|Nothing failed", re.I)


def last_start(lines):
    """Without what came before the last restart. Each start begins with the BIOS, or at least with the kernel's first line."""
    begins = [i for i, x in enumerate(lines) if x.startswith("BdsDxe:") and not (i and lines[i - 1].startswith("BdsDxe:"))] or \
             [i for i, x in enumerate(lines) if re.search(r"\] Linux version ", x)]
    return lines[begins[-1]:] if len(begins) > 1 else lines


def found(lines):
    """(known problems as [dict(title, why, fix, line)], other lines that look bad) of the last start."""
    lines = last_start(lines)
    known, seen, other = [], set(), []
    for x in lines:
        if SAID in x and "emergency mode" not in x or HARMLESS.search(x) and not re.search("Access Denied|Security Violation", x):
            continue
        bare = re.sub(r"^\[\s*[\d.]+\]\s*", "", x).strip()
        for pattern, title, why, fix in KNOWN:
            m = pattern.search(x)
            if m:
                what = next((g for g in m.groups() if g), "") if m.groups() else ""
                key = (title, re.sub(r"\W+", "", what.rsplit(" - ", 1)[-1]).lower())
                if key not in seen:
                    seen.add(key)
                    known.append(dict(title=title, why=why, fix=fix, line=x[:400]))
                break
        else:
            if BAD.search(x) and bare not in seen:
                seen.add(bare)
                other.append(x[:400])
    return known, other[-15:]


def how_it_went(lines):
    """The helper's last word about the start, or ''."""
    return next((x.split(SAID, 1)[1] for x in reversed(last_start(lines)) if SAID in x), "")


# ------------------------------------------------ asking the system in the VM

LINUX = """for b in -1 0; do
    out=$(journalctl -b $b -p err -n 40 --no-pager -o short-monotonic --no-hostname 2>/dev/null) || continue
    [ $b = 0 ] && echo "== This start" || echo "== The start before"
    printf '%s\\n' "$out"
done
echo "== What failed"
systemctl list-units --failed --plain --no-legend --no-pager
"""
WINDOWS = r"""$ErrorActionPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
function Show($e) { $e | Sort-Object TimeCreated | ForEach-Object { '{0:yyyy-MM-dd HH:mm:ss}  {1} {2}: {3}' -f $_.TimeCreated, $_.ProviderName, $_.Id, (($_.Message -split "`n")[0]).Trim() } }
$up = (Get-CimInstance Win32_OperatingSystem).LastBootUpTime
'== This start, ' + $up.ToString('yyyy-MM-dd HH:mm:ss')
Show (Get-WinEvent -FilterHashtable @{LogName='System'; Level=1,2; StartTime=$up.AddMinutes(-1)} -MaxEvents 40)
'== Blue screens and sudden ends'
Show (Get-WinEvent -FilterHashtable @{LogName='System'; ProviderName='Microsoft-Windows-WER-SystemErrorReporting'} -MaxEvents 5)
Show (Get-WinEvent -FilterHashtable @{LogName='System'; ProviderName='Microsoft-Windows-Kernel-Power'; Id=41} -MaxEvents 5)
"""
POWERSHELL = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"


def ask_system(agent):
    """What the system in the VM noted about its last starts. Works for Windows, which writes nothing to the serial port."""
    kind = agent.system()
    if not kind:
        raise GpuError("The guest agent does not answer in this VM, so its system cannot be asked. The page Terminal says how to get it.")
    code, out = agent.run("/bin/sh", "-c", LINUX) if kind[0] == "linux" else agent.run(POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", WINDOWS)
    return f"{kind[1]}\n{out or f'It gave no answer ({code}).'}"


def set_up_inside(agent):
    """The part in the VM. Returns what to tell the person."""
    from . import guest
    kind = agent.system()
    if not kind:
        raise GpuError("The guest agent does not answer in this VM, so nothing can be set up in it from here. The VM has to be on. The page Terminal says how to get the agent.")
    if kind[0] == "windows":
        return "Windows has no messages of its own to send while it starts, so there is nothing to set up. You see the VM's BIOS here, and “Ask the system” reads what Windows noted about its starts."
    if (agent.helper_version("linux") or (0, 0, 0)) < NEEDS:
        guest.agent_put(agent, "linux", {})
    code, out = agent.run(guest.LINUX_EXE, "bootlog", "on", wait=300)
    if code:
        raise GpuError("The VM's start could not be changed. " + out[-600:])
    return "Done. From its next start, the VM's start is a terminal here, with a sign-in at the end, and the helper says how the start went. The VM shows lines of text instead of a logo while it starts."
