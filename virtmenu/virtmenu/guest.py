"""Puts the picture helper into a VM, and takes it out again. Runs as root.

A running VM is only touched through its guest agent. A VM that is turned off gets the files written to its
disk. Before that its system is looked up, with the disk opened read-only.
"""
import base64
import json
import os
import re
import socket
import struct
import time
import xml.etree.ElementTree as ET

from .gpu import P, GpuError, log
from .names import HELPER_DISC


class NeedsDisc(GpuError):
    """The helper can't be written to this VM's disk from here, but its disc works. The window offers that one then."""

HELPERS = "/usr/lib/virtmenu/helper"
LINUX_EXE = "/usr/local/sbin/virtmenu-helper"
UNIT = "/etc/systemd/system/virtmenu-helper.service"
WANTED = "/etc/systemd/system/sysinit.target.wants/virtmenu-helper.service"        # early, so that it sees most of the start
OLD_WANTED = "/etc/systemd/system/multi-user.target.wants/virtmenu-helper.service"  # before 2.2.0
WIN_DIR = "Virt Menu Helper"
WIN_EXE = "virtmenu-helper.exe"
SERVICE = "VirtMenuHelper"
UNIT_TEXT = f"""[Unit]
Description=Shows this VM in Virt Menu and takes pictures of it for All Shot
DefaultDependencies=no
IgnoreOnIsolate=yes
RequiresMountsFor=/usr/local/sbin
After=systemd-journald.socket systemd-udevd.service
Conflicts=shutdown.target
Before=shutdown.target

[Service]
ExecStart={LINUX_EXE} run
Restart=always
RestartSec=2

[Install]
WantedBy=sysinit.target
"""
BY_HAND = f"Use the Deskflow CD instead: virtual-virtman puts it in the VM's CD drive when you press “{HELPER_DISC}” below the VM's screen."


NETS = {"61:73": "10.213.78", "76:6d": "10.213.77", "76:6e": "10.213.79"}     # All Shot's private network, and ours outside and inside a VM
# The oldest helpers that show the card's picture without a known fault. Before 2.5.2, the one for Linux could forget where the desktop has its
# monitors, for example right after the picture began, and then the mouse landed in wrong places for up to half a minute. Before
# 2.6.2 it could go on looking for them by moving the pointer after the desktop had already said where they are, with the same effect. Before 2.6.3,
# it did not ask the desktop when it saw only one screen, so a second one that it cannot see stretched every movement of the mouse.
# Before 2.6.4, it did not understand KDE's answer when a screen that is switched off came first in it, and lost the places of all others.
PICTURE_NEEDS = {"linux": (2, 6, 4), "windows": (2, 5, 1)}
MARK = rb"VM-PICTURE-HELPER (\d+)\.(\d+)\.(\d+)"


def version_in(data):
    """The helper's version in a copy of its program, such as (2, 0, 0). (0, 0, 0) for those from before 2.0.0."""
    return max((tuple(map(int, m)) for m in re.findall(MARK, data)), default=(0, 0, 0))


def our_version(system):
    with open(P(next(iter(helper_files(system).values()))), "rb") as f:
        return version_in(f.read())


def likely_system(dom):
    """"windows" or "linux", from the VM's settings. The helper has its own version number for each."""
    return "windows" if re.search(r"microsoft\.com/win|<hyperv", dom.XMLDesc(0)) else "linux"


def agent_line(dom):
    """What libvirt knows about the guest agent without asking it: "connected" (its service runs in the VM), "disconnected" (not installed, or not started yet),
    or "" when this VM has no line to one."""
    for t in ET.fromstring(dom.XMLDesc(0)).findall("devices/channel/target"):
        if t.get("name") == "org.qemu.guest_agent.0":
            return t.get("state", "disconnected")
    return ""


def patient_system(dom, wait=15):
    """Agent.system(), for an agent that is there but busy or slow, as after a start. An old one that cannot name its system answers a ping, and then the
    VM's settings have to tell. Without an agent this takes no longer than Agent.system()."""
    import libvirt
    agent, end = Agent(dom), time.monotonic() + wait
    while not (found := agent.system()):
        if agent_line(dom) != "connected":
            return None
        try:
            agent.call("guest-ping", 5)
            kind = likely_system(dom)
            return agent.system() or (kind, kind.capitalize())
        except libvirt.libvirtError:
            if time.monotonic() > end:
                return None
        time.sleep(1)
    return found


def answers(dom, wait=2.5):
    """The version of the helper that runs in this VM now, or None. All Shot may have put it there: both programs use the
    same one. It calls the computer over a private network card of either program (helper/stills.c)."""
    cards = re.findall(r"52:54:00:(61:73|76:6[de]):([0-9a-f]{2})", dom.XMLDesc(0).lower())
    for kind, number in cards:
        number = int(number, 16)
        net = NETS[kind]
        try:
            with socket.create_server((f"{net}.1", 47900 + number)) as door:
                door.settimeout(wait)
                s, peer = door.accept()
                with s, s.makefile("rwb") as line:
                    s.settimeout(wait)
                    if peer[0] != f"{net}.{number}" or line.read(8) != b"ALLSHOT1":
                        continue
                    line.write(b"ABOUT..1")
                    line.flush()
                    head = line.read(96)
                    size = struct.unpack_from("<7I", head)[6] if len(head) == 96 else 0
                    if 0 < size <= 400 and (v := version_in(line.read(size))) > (0, 0, 0):
                        return v
        except OSError:
            pass                                # nobody called, or All Shot takes a picture right now
    return None


def helper_files(system):
    """{name in the VM: file here} for one kind of system."""
    if system == "linux":
        return {"virtmenu-helper": f"{HELPERS}/linux/virtmenu-helper"}
    return {WIN_EXE: f"{HELPERS}/windows/{WIN_EXE}"}


REG = r"C:\Windows\System32\reg.exe"
CURRENT = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion"


def version_of(build, patch, waits=False):
    """{"build", "patch", "restart", "read"} from what the registry has. 26200 and 9711 (or 0x25ef) mean version 26200.9711, and the second number grows
    with each update. restart: whether an update waits for one. {} when it is not a version."""
    try:
        return {"build": int(build), "patch": int(str(patch), 0), "restart": waits, "read": time.strftime("%Y-%m-%d")}
    except ValueError:
        return {}


# ------------------------------------------------ a running VM, through its agent

class Agent:
    """Talks to the guest agent, a small service in the VM that runs commands and takes files. It needs no network, but it has to be installed
    there."""
    def __init__(self, dom):
        self.dom = dom

    def call(self, cmd, timeout=10, **args):
        import libvirt_qemu
        text = json.dumps({"execute": cmd, **({"arguments": args} if args else {})})
        return json.loads(libvirt_qemu.qemuAgentCommand(self.dom, text, timeout, 0))["return"]

    def system(self):
        """("linux" or "windows", name), or None without an agent."""
        import libvirt
        try:
            info = self.call("guest-get-osinfo", 5)
        except libvirt.libvirtError:
            return None
        return ("windows" if info.get("id") == "mswindows" else "linux", info.get("pretty-name") or info.get("name", ""))

    def put(self, source, path):
        with open(P(source), "rb") as f:
            self.write(f.read(), path)

    def write(self, data, path):
        """Write a file in the VM. It goes in pieces, because the agent does not take large messages. The file is closed in any case, or it would
        stay locked in the VM."""
        h = self.call("guest-file-open", path=path, mode="wb")
        try:
            for i in range(0, len(data), 48 << 10):
                part = data[i:i + (48 << 10)]
                n = self.call("guest-file-write", handle=h, **{"buf-b64": base64.b64encode(part).decode()})["count"]
                if n != len(part):
                    raise GpuError("The VM's disk is full.")
        finally:
            self.call("guest-file-close", handle=h)

    def run(self, path, *args, wait=120):
        """Run a program in the VM and wait for it. Returns (exit code, all that it printed). The agent does not say when a program ends, so it is
        asked twice a second."""
        pid = self.call("guest-exec", path=path, arg=list(args), **{"capture-output": True})["pid"]
        end = time.monotonic() + wait
        while time.monotonic() < end:
            s = self.call("guest-exec-status", pid=pid)
            if s["exited"]:
                out = base64.b64decode(s.get("out-data", "") + "").decode("utf-8", "replace")
                err = base64.b64decode(s.get("err-data", "") + "").decode("utf-8", "replace")
                return s.get("exitcode", 1), (out + err).strip()
            time.sleep(0.5)
        raise GpuError("The VM did not finish in time.")


    def windows_version(self):
        """The exact version of Windows, see version_of(). The agent's own answer has only its first part, so Windows' registry is asked.
        {} when that fails, for example because the agent may not run programs."""
        def value(name):
            code, out = self.run(REG, "query", "HKLM\\" + CURRENT, "/v", name, wait=20)
            found = re.search(rf"{name}\s+REG_\w+\s+(\S+)", out)
            return found[1] if found and not code else ""

        def there(key):
            return self.run(REG, "query", "HKLM\\" + key, wait=20)[0] == 0
        try:
            # Windows writes these keys when an update has been installed and is only finished by the next start
            waits = any(there(k) for k in (r"SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending",
                                           r"SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired"))
            return version_of(value("CurrentBuildNumber"), value("UBR"), waits)
        except Exception as e:                  # libvirt's errors and the agent's own; the version is only a help, and never stops anything
            log(f"The version of Windows could not be read: {e}")
            return {}

    def driver_releases(self):
        """{driver: release} that Windows uses now."""
        from . import drivers
        look = ("Get-CimInstance Win32_PnPSignedDriver | Where-Object InfName -like 'oem*' | "
                "ForEach-Object { Get-Item ($env:windir + '\\INF\\' + $_.InfName) } | Sort-Object -Unique FullName | "
                "ForEach-Object { '====='; Get-Content $_.FullName -TotalCount 60 }")
        code, out = self.run(r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe", "-NoProfile", "-NonInteractive",
                             "-Command", look)
        if code:
            raise GpuError("Windows did not say which drivers it uses. " + out[-300:])
        return drivers.newest_of(x for part in out.split("=====") if (x := drivers.about_inf(part.encode("latin-1", "replace"))))

    def helper_version(self, system):
        """Of the helper in the VM, whichever program put it there, or None."""
        import libvirt
        path = LINUX_EXE if system == "linux" else f"C:\\Program Files\\{WIN_DIR}\\{WIN_EXE}"
        try:
            h = self.call("guest-file-open", path=path, mode="rb")
        except libvirt.libvirtError:
            return None                         # there is no such file
        data = b""
        try:
            while len(data) < 4 << 20:
                r = self.call("guest-file-read", handle=h, count=48 << 10)
                data += base64.b64decode(r["buf-b64"])
                if r["eof"] or not r["count"]:
                    break
        finally:
            self.call("guest-file-close", handle=h)
        return version_in(data)

    def has_helper(self):
        code, _out = self.run(r"C:\Windows\System32\cmd.exe", "/c", "if", "exist", f"C:\\Program Files\\{WIN_DIR}\\{WIN_EXE}",
                              "exit", "7")
        return code == 7


def agent_put(agent, system, extra, notes=()):
    """Install the helper in a running VM. system: "linux" or another word for Windows. extra: {name: file} that goes along, for Windows only.
    notes: names of files that switch something on there.

    The files go to a folder where only administrators may write. In a folder for everyone, another program in the VM could exchange them before
    they are run with full rights."""
    if system == "linux":
        code, folder = agent.run("/bin/mktemp", "-d", "/root/virtmenu.XXXXXX")
        if code or not folder.startswith("/root/"):
            # Fedora, AlmaLinux and others run the agent under SELinux, which lets it look at much but install nothing. That is the VM's own protection, so it isn't got round: a person in
            # the VM may install, and the disc is the way for that. The window with this text has the button for the disc.
            raise GpuError("This Linux does not let its guest agent install programs. Fedora and its relatives forbid that (SELinux). " + BY_HAND +
                           " Then open a terminal on that CD in the VM and run: sudo sh install.sh" if "denied" in folder.lower() else
                           "The VM's guest agent did not accept the files. " + folder)
        exe = f"{folder}/virtmenu-helper"
        agent.put(helper_files(system)["virtmenu-helper"], exe)
        agent.run("/bin/chmod", "755", exe)
        code, out = agent.run(exe, "install")
        agent.run("/bin/rm", "-r", folder)
    else:
        cmd = r"C:\Windows\System32\cmd.exe"
        folder = f"C:\\Program Files\\{WIN_DIR}\\setup"     # where only administrators may write
        agent.run(cmd, "/c", "mkdir", folder)
        agent.put(helper_files(system)[WIN_EXE], f"{folder}\\{WIN_EXE}")
        base = folder.rpartition("\\")[0]
        for sub in sorted({os.path.dirname(name) for name in extra}):
            agent.run(cmd, "/c", "mkdir", base + "\\" + sub.replace("/", "\\"))
        for name, source in extra.items():
            agent.put(source, base + "\\" + name.replace("/", "\\"))
        for name in notes:
            agent.write(b"1\r\n", base + "\\" + name.replace("/", "\\"))
        code, out = agent.run(f"{folder}\\{WIN_EXE}", "install", "/quiet", wait=300)
        agent.run(cmd, "/c", "rmdir", "/s", "/q", folder)
    if code:
        raise GpuError("The helper did not install in the VM. " + out)


def agent_remove(agent, system, _extra=None):
    """Take the helper out of a running VM. It removes itself, since it knows best what it has set up."""
    if system == "linux":
        code, out = agent.run(LINUX_EXE, "uninstall")
    else:
        code, out = agent.run(r"C:\Program Files" + f"\\{WIN_DIR}\\{WIN_EXE}", "uninstall", "/quiet")
    if code:
        raise GpuError("The helper could not be removed. " + out)


# ------------------------------------------------ a VM that is off, through its disk

class Disk:
    """The VM's system disk. Read-only until write() is called."""

    def __init__(self, dom, write=False, live=False):
        """Open the disks of a VM that is off. write: False opens them read-only, so that looking can do no harm. Raises GpuError when the VM runs,
        because two systems writing to one disk destroy it. live: look at a running VM all the same, never together with write. What is seen then
        can be half written, so it is only good for reachable()."""
        if dom.isActive() and (write or not live):
            raise GpuError(f"Shut down {dom.name()} first.")
        try:
            import guestfs
        except ImportError:
            raise GpuError("Install the python3-guestfs package to look into a VM's disk.") from None
        os.environ.setdefault("LIBGUESTFS_BACKEND", "direct")
        self.g = guestfs.GuestFS(python_return_dict=True)
        try:
            self._open(dom, write)
        except BaseException:
            self.close()                        # else its small system keeps running, and keeps its memory
            raise

    def _open(self, dom, write):
        """Find the system on the VM's disks and make its folders available. Anything unusual ends with an explanation instead of a guess: several
        systems, an encrypted disk, or Windows that only sleeps, whose disk must not be changed."""
        g, n = self.g, 0
        for disk in ET.fromstring(dom.XMLDesc(0)).findall("devices/disk"):
            src = disk.find("source")
            path = (src.get("file") or src.get("dev")) if src is not None else None
            if disk.get("device", "disk") != "disk" or not path or not os.path.exists(path) or \
                    (write and disk.find("readonly") is not None):
                continue
            drv = disk.find("driver")
            # A disk with sectors of 4096 bytes looks empty when it is read as one with 512, because its partition table is then in another place.
            sector = disk.find("blockio")
            large = {"blocksize": 4096} if sector is not None and sector.get("logical_block_size") == "4096" else {}
            g.add_drive_opts(path, format=(drv.get("type") if drv is not None else None) or "raw", readonly=not write, **large)
            n += 1
        if not n:
            raise GpuError("This VM has no disk that can be opened from here. " + BY_HAND)
        try:
            g.launch()
        except RuntimeError as e:
            raise GpuError(f"The VM's disk could not be opened: {e}") from e
        roots = g.inspect_os()
        self.conclusive = False
        if len(roots) != 1:
            raise NeedsDisc(("More than one system was found on this VM's disks. " if roots else self.why_nothing() + " ") + BY_HAND)
        self.root = roots[0]
        kind = g.inspect_get_type(self.root)
        if kind not in ("linux", "windows"):
            raise GpuError(f"Direct Access works with Ubuntu and Windows VMs. This one runs {kind}. "
                           "Its own monitor still works, and so does the VM screen.")
        self.system, self.name = kind, g.inspect_get_product_name(self.root)
        if kind == "windows" and write and self.asleep():
            raise GpuError("Windows did not shut down completely (Fast Startup), so its disk must not be changed now. "
                           "Start the VM, hold Shift while you click Shut down, and try again.")
        mounts = g.inspect_get_mountpoints(self.root)
        for at in sorted(mounts, key=len):
            try:
                (g.mount if write else g.mount_ro)(mounts[at], at)
            except RuntimeError as e:
                if at == "/":
                    raise GpuError(f"The VM's disk could not be opened: {e}") from e

    def why_nothing(self):
        """Why no system was found on the disks, by looking at each part of them, instead of guessing. What is there also goes to the log."""
        g, seen, trouble = self.g, [], ""
        for part in g.list_partitions() or g.list_devices():
            try:
                start = g.pread_device(part, 512, 0)
                # BitLocker puts its name where NTFS has its own. libguestfs calls such a partition unknown, or leaves it out.
                kind = "BitLocker" if start[3:11] == b"-FVE-FS-" else g.vfs_type(part) or "nothing known"
            except RuntimeError as e:
                kind = f"unreadable: {e}"
            seen.append((part, kind))
            if kind == "ntfs" and not trouble:
                try:                            # Windows may be there, but on a damaged file system
                    g.mount_ro(part, "/")
                except RuntimeError as e:
                    trouble = str(e).strip()
                finally:
                    g.umount_all()
        log("On the VM's disks: " + ", ".join(f"{part} {kind}" for part, kind in seen) + ".")
        kinds = {kind for _part, kind in seen}
        self.conclusive = bool(kinds & {"BitLocker", "crypto_LUKS"})     # true at any time, also for a disk that is in use
        if "BitLocker" in kinds:
            return ("Windows has encrypted this VM's disk with BitLocker. Windows 11 often does that by itself. So the disk can't be read or changed from outside, "
                    "and the helper has to be installed from inside Windows.")
        if "crypto_LUKS" in kinds:
            return "This VM's disk is encrypted, so the helper has to be installed from inside its system."
        if trouble:
            return f"The Windows disk of this VM can't be read: {trouble}"
        if kinds <= {"nothing known"}:
            return "This VM's disk is empty, or has nothing on it that can be recognized. Is a system installed there?"
        return "This VM's disk can be read, but no Windows or Linux was found on it."

    def asleep(self):
        """Does the disk hold a sleeping Windows? Writing to it then would damage it."""
        g = self.g
        try:
            g.mount_ro(self.root, "/")
            p = g.case_sensitive_path("/hiberfil.sys")
            return g.filesize(p) >= 4096 and g.pread(p, 4, 0).lower() in (b"hibr", b"rstr", b"wake")
        except RuntimeError:
            return False                        # there is no such file
        finally:
            g.umount_all()

    def close(self):
        """End the small system that libguestfs runs for this, and write everything to the disk."""
        try:
            self.g.shutdown()
        except RuntimeError:
            pass                                # it never came up
        finally:
            self.g.close()

    # -- Windows

    def win(self, path):
        return self.g.case_sensitive_path(path)

    def windows_version(self):
        """The same as Agent.windows_version(), from the disk of a VM that is off. Whether an update waits for a restart can't be seen there: Windows
        keeps that only in its memory."""
        g = self.g
        try:
            g.hivex_open(self.win(g.inspect_get_windows_systemroot(self.root) + "/System32/config/SOFTWARE"))
        except RuntimeError as e:
            log(f"The version of Windows could not be read: {e}")
            return {}
        try:
            node = g.hivex_root()
            for name in CURRENT.split("\\")[1:]:       # the file itself is SOFTWARE
                node = g.hivex_node_get_child(node, name)
            patch = g.hivex_value_value(g.hivex_node_get_value(node, "UBR"))
            return version_of(g.hivex_value_utf8(g.hivex_node_get_value(node, "CurrentBuildNumber")), int.from_bytes(patch[:4], "little"))
        except RuntimeError as e:
            log(f"The version of Windows could not be read: {e}")
            return {}
        finally:
            g.hivex_close()

    def services(self, change):
        """Open the list of services, run change(hive, services node), and save it."""
        g = self.g
        hive = self.win(g.inspect_get_windows_systemroot(self.root) + "/System32/config/SYSTEM")
        g.hivex_open(hive, write=True)
        try:
            top = g.hivex_root()
            select = g.hivex_node_get_child(top, "Select")
            current = int.from_bytes(g.hivex_value_value(g.hivex_node_get_value(select, "Current"))[:4], "little")
            node = g.hivex_node_get_child(g.hivex_node_get_child(top, f"ControlSet{current:03d}"), "Services")
            if not node:
                raise GpuError("This Windows keeps its services somewhere unexpected. " + BY_HAND)
            old = g.hivex_node_get_child(node, SERVICE)
            if old:
                g.hivex_node_delete_child(old)
            change(node)
            g.hivex_commit(None)
        finally:
            g.hivex_close()

    def driver_releases(self):
        """{driver: newest release} that Windows has in store."""
        from . import drivers
        g, found = self.g, []
        folder = self.win(g.inspect_get_windows_systemroot(self.root) + "/INF")
        for name in g.ls(folder):
            path = f"{folder}/{name}"
            if re.match(r"oem\d+\.inf$", name, re.I) and g.filesize(path) < 1 << 20 and (x := drivers.about_inf(g.read_file(path))):
                found.append(x)
        return drivers.newest_of(found)

    def has_helper(self):
        try:
            return bool(self.g.is_file(self.win("/Program Files") + f"/{WIN_DIR}/{WIN_EXE}"))
        except RuntimeError:
            return False

    def helper_version(self):
        """Of the helper on the disk, whichever program put it there, or None."""
        try:
            path = LINUX_EXE if self.system == "linux" else self.win("/Program Files") + f"/{WIN_DIR}/{WIN_EXE}"
            return version_in(self.g.read_file(path)) if self.g.is_file(path) else None
        except RuntimeError:
            return None

    def put_windows(self, extra, notes=()):
        """Put the helper on a Windows disk and register it as a service in the registry, as its own installer would. A newer helper that is there
        already stays, because All Shot uses the same one."""
        g, files = self.g, {**helper_files("windows"), **extra}
        if (self.helper_version() or (0, 0, 0)) > our_version("windows"):
            del files[WIN_EXE]                  # All Shot brought a newer one
        base = self.win("/Program Files") + "/" + WIN_DIR
        g.mkdir_p(base)
        for name, source in files.items():
            g.mkdir_p(os.path.dirname(f"{base}/{name}"))
            g.upload(P(source), f"{base}/{name}")
        for name in notes:
            g.write(f"{base}/{name}", "1\r\n")

        def add(services):
            n = g.hivex_node_add_child(services, SERVICE)
            for key, kind, value in (
                    ("Type", 4, 0x10), ("Start", 4, 2), ("ErrorControl", 4, 1),
                    ("ImagePath", 2, f'"%ProgramFiles%\\{WIN_DIR}\\{WIN_EXE}" service'),
                    ("DisplayName", 1, WIN_DIR), ("ObjectName", 1, "LocalSystem")):
                raw = value.to_bytes(4, "little") if kind == 4 else (value + "\0").encode("utf-16-le")
                g.hivex_node_set_value(n, key, kind, raw)
        self.services(add)

    def remove_windows(self, _extra=None):
        self.services(lambda _node: None)
        self.g.rm_rf(self.win("/Program Files") + "/" + WIN_DIR)

    # -- Linux

    def put_linux(self, _extra=None):
        """Put the helper on a Linux disk and let systemd start it. With SELinux the files need labels, which the system then sets by itself at its
        next start."""
        g = self.g
        if not g.is_dir("/etc/systemd/system"):
            raise GpuError("This Linux does not use systemd, so the helper must be started by hand. " + BY_HAND)
        g.mkdir_p("/usr/local/sbin")
        if (self.helper_version() or (0, 0, 0)) <= our_version("linux"):    # All Shot may have brought a newer one
            g.upload(P(helper_files("linux")["virtmenu-helper"]), LINUX_EXE)
        g.chmod(0o755, LINUX_EXE)
        g.write(UNIT, UNIT_TEXT)
        g.chmod(0o644, UNIT)
        g.mkdir_p(os.path.dirname(WANTED))
        g.ln_sf(UNIT, WANTED)
        g.rm_f(OLD_WANTED)
        if g.is_file("/etc/selinux/config") and re.search(rb"^SELINUX=enforcing", g.read_file("/etc/selinux/config"), re.M):
            g.touch("/.autorelabel")

    def remove_linux(self, _extra=None):
        for path in (WANTED, OLD_WANTED, UNIT, LINUX_EXE):
            self.g.rm_f(path)


def reachable(dom):
    """Raise NeedsDisc when the disk of a running VM is encrypted, because then a shutdown would not help either. Any other trouble with a disk
    that is in use proves nothing, so it is left to the real try, when the VM is off."""
    disk = Disk.__new__(Disk)
    try:
        disk.__init__(dom, live=True)
        disk.close()
    except NeedsDisc:
        if disk.conclusive:
            raise
    except GpuError as e:
        log(str(e))


def driver_files(system, name, version, skip=()):
    """Fedora's virtio drivers for this VM, or nothing if its system has its own."""
    if not version:
        return {}
    if system != "windows":
        log(f"{name} brings its own virtio drivers, so none are added.")
        return {}
    from . import drivers
    if not re.search(r"Windows 1[01]\b", name):
        raise GpuError(f"Drivers can be added to Windows 10 and 11. This VM runs {name}.")
    found = drivers.files(version, "w10" if "Windows 10" in name else "w11", skip)
    if not found:
        raise GpuError(f"Version {version} of the drivers is not on this computer.")
    log(f"Adding Fedora's virtio drivers, version {version}. Windows installs them when it starts.")
    return found


def already(dom, system, name):
    log(f"{dom.name()} runs {name} and has the helper already, so nothing was installed.")
    return system, name


def enough(have, system, over):
    """Whether the helper in the VM stays as it is. have: its version, or None. over: the same version is written over, and only a newer one stays,
    which All Shot may have brought."""
    have, ours = have or (0, 0, 0), our_version(system)
    return have > ours if over else have >= ours


def change(dom, put, drivers="", over=False):
    """Put the helper in (or take it out) the way that fits the VM's state. With a version, Fedora's drivers go in too.
    over: see enough().
    Returns (system, name)."""
    if dom.isActive():
        agent = Agent(dom)
        found = agent.system()
        if not found:
            raise GpuError(f"{dom.name()} is running without a guest agent, so nothing can be put into it now. "
                           "Shut it down and try again.")
        system, name = found
        if put and not drivers and enough(agent.helper_version(system), system, over):
            return already(dom, system, name)
        if put:
            log(f"{dom.name()} runs {name}. Installing the picture helper through its guest agent.")
        (agent_put if put else agent_remove)(agent, system, driver_files(system, name, drivers))
    else:
        log(f"Looking at the disk of {dom.name()} without changing it. This takes a moment.")
        d = Disk(dom)
        system, name, have = d.system, d.name, d.helper_version()
        d.close()
        if put and not drivers and enough(have, system, over):
            return already(dom, system, name)
        log(f"Found {name}. " + ("Adding the picture helper." if put else "Removing the picture helper."))
        extra = driver_files(system, name, drivers)
        d = Disk(dom, write=True)
        try:
            getattr(d, ("put_" if put else "remove_") + system)(extra)
        except RuntimeError as e:
            raise GpuError(f"The VM's disk could not be changed: {e}") from e
        finally:
            d.close()
    log(f"The helper is {'in' if put else 'removed from'} {dom.name()}.")
    return system, name


def look(dom):
    """Which Windows a VM runs and which of Fedora's drivers it has. Nothing in the VM is changed."""
    from . import drivers
    if dom.isActive():
        agent = Agent(dom)
        found = agent.system()
        if not found:
            raise GpuError(f"{dom.name()} is running without a guest agent, so it cannot be looked into now. "
                           "Shut it down and try again.")
        system, name = found
        have = agent.driver_releases() if system == "windows" else {}
        version = agent.windows_version() if system == "windows" else {}
    else:
        log(f"Looking at the disk of {dom.name()} without changing it. This takes a moment.")
        d = Disk(dom)
        try:
            system, name = d.system, d.name
            have = d.driver_releases() if system == "windows" else {}
            version = d.windows_version() if system == "windows" else {}
        finally:
            d.close()
    known = drivers.seen().get(dom.UUIDString(), {})
    drivers.remember(dom.UUIDString(), system=system, name=name, have=have, version=version,
                     put="" if known.get("put") in have.values() else known.get("put", ""))
    log(f"{dom.name()} runs {name}. " + (f"It has virtio drivers of version {drivers.main_release(have)}." if have else
                                        "It has none of Fedora's virtio drivers." if system == "windows" else "It brings its own virtio drivers."))
    return system, name, have


def network_driver(dom):
    """Whether Windows in this VM has the driver for a virtio network card: True, False, or None when nothing can be found out, such as without a guest agent.

    Windows takes the driver for a new card out of its own store, so what counts is whether it is in there. The list of the drivers in use doesn't have it while the VM has only other
    cards. A driver that was only written to the disk is not in the store before Windows has started once and installed it."""
    import libvirt
    from . import drivers
    try:
        if dom.isActive():
            code, out = Agent(dom).run(r"C:\Windows\System32\cmd.exe", "/c", "dir", "/b", r"C:\Windows\System32\DriverStore\FileRepository\netkvm.inf_*", wait=20)
            found = not code and "netkvm.inf_" in out.lower()
        else:
            d = Disk(dom)
            try:
                found = d.system == "windows" and "NetKVM" in d.driver_releases()
            finally:
                d.close()
    except (GpuError, RuntimeError, libvirt.libvirtError, KeyError, ValueError) as e:
        log(f"Whether {dom.name()} has the driver for a virtio network card could not be found out: {e}")
        return None
    log(f"Windows in {dom.name()} {'has' if found else 'does not have'} the driver for a virtio network card (NetKVM).")      # also for the Debug report, which has this log
    drivers.remember(dom.UUIDString(), network=found)
    return found


def put_drivers(dom, version):
    """Bring one release of Fedora's drivers into a Windows VM, also an older one than it has."""
    from . import drivers
    system, name, have = look(dom)
    if system != "windows":
        raise GpuError(f"{name} brings its own virtio drivers and updates them itself. Nothing was changed.")
    # Windows may start from the storage drivers, so those only ever get newer.
    skip = [n for n in drivers.STORAGE if n in have and drivers.key(have[n]) > drivers.key(version)]
    back = any(drivers.key(v) > drivers.key(version) for n, v in have.items() if n not in skip)
    if back:
        log(f"Going back to version {version}." + (" The disk drivers stay as they are, because Windows may start from them." if skip else ""))
    files = driver_files(system, name, version, skip)
    # What Red Hat's guest tools bring besides the drivers. The helper installs them after those, see add_put_tools() in helper/main.c.
    from . import tools_disc
    agents = tools_disc.for_vm(dom.isActive())
    if agents:
        log("Adding " + ("the SPICE tools" if dom.isActive() else "the guest agent and the SPICE tools") + ", too.")
    files.update(agents)
    notes = ["drivers/replace"] if back else []
    if dom.isActive():
        agent = Agent(dom)
        agent_put(agent, system, files, notes + ([] if agent.has_helper() else ["once"]))
    else:
        d = Disk(dom, write=True)
        try:
            d.put_windows(files, notes + ([] if d.has_helper() else ["once"]))
        except RuntimeError as e:
            raise GpuError(f"The VM's disk could not be changed: {e}") from e
        finally:
            d.close()
    known = drivers.seen().get(dom.UUIDString(), {})
    had = known.get("put") or drivers.main_release(have)
    drivers.remember(dom.UUIDString(), put=version, before=had if had != version else known.get("before"))
    log("Windows is installing the drivers now." if dom.isActive() else "Windows installs the drivers when it starts.")
