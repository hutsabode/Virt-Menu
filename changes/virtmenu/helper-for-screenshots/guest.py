"""Puts the picture helper into a VM, and takes it out again. Runs as root.

A running VM is only touched through its guest agent. A VM that is turned off gets the files written to its
disk. Before that its system is looked up, with the disk opened read-only.
"""
import base64
import json
import os
import re
import time
import xml.etree.ElementTree as ET

from .gpu import P, GpuError, log

HELPERS = "/usr/lib/virtmenu/helper"
LINUX_EXE = "/usr/local/sbin/virtmenu-helper"
UNIT = "/etc/systemd/system/virtmenu-helper.service"
WANTED = "/etc/systemd/system/multi-user.target.wants/virtmenu-helper.service"
WIN_DIR = "Virt Menu Helper"
WIN_EXE = "virtmenu-helper.exe"
SERVICE = "VirtMenuHelper"
UNIT_TEXT = f"""[Unit]
Description=Shows this VM's graphics card in the Virt Menu window

[Service]
ExecStart={LINUX_EXE} run
Restart=always
RestartSec=2

[Install]
WantedBy=multi-user.target
"""
BY_HAND = "Use the helper disc instead: Virt Menu puts it in the VM's CD drive from the GPU picture page."


def helper_files(system):
    """{name in the VM: file here} for one kind of system."""
    if system == "linux":
        return {"virtmenu-helper": f"{HELPERS}/linux/virtmenu-helper"}
    return {WIN_EXE: f"{HELPERS}/windows/{WIN_EXE}"}


# ------------------------------------------------ a running VM, through its agent

class Agent:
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
            data = f.read()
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


def agent_put(agent, system, extra):
    if system == "linux":
        code, folder = agent.run("/bin/mktemp", "-d", "/root/virtmenu.XXXXXX")
        if code or not folder.startswith("/root/"):
            raise GpuError("The VM's guest agent did not accept the files. " + folder)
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
        code, out = agent.run(f"{folder}\\{WIN_EXE}", "install", "/quiet", wait=300)
        agent.run(cmd, "/c", "rmdir", "/s", "/q", folder)
    if code:
        raise GpuError("The helper did not install in the VM. " + out)


def agent_remove(agent, system, _extra=None):
    if system == "linux":
        code, out = agent.run(LINUX_EXE, "uninstall")
    else:
        code, out = agent.run(r"C:\Program Files" + f"\\{WIN_DIR}\\{WIN_EXE}", "uninstall", "/quiet")
    if code:
        raise GpuError("The helper could not be removed. " + out)


# ------------------------------------------------ a VM that is off, through its disk

class Disk:
    """The VM's system disk. Read-only until write() is called."""

    def __init__(self, dom, write=False):
        if dom.isActive():
            raise GpuError(f"Shut down {dom.name()} first.")
        try:
            import guestfs
        except ImportError:
            raise GpuError("Install the python3-guestfs package to look into a VM's disk.") from None
        os.environ.setdefault("LIBGUESTFS_BACKEND", "direct")
        self.g = g = guestfs.GuestFS(python_return_dict=True)
        n = 0
        for disk in ET.fromstring(dom.XMLDesc(0)).findall("devices/disk"):
            src = disk.find("source")
            path = (src.get("file") or src.get("dev")) if src is not None else None
            if disk.get("device", "disk") != "disk" or not path or not os.path.exists(path) or \
                    (write and disk.find("readonly") is not None):
                continue
            drv = disk.find("driver")
            g.add_drive_opts(path, format=(drv.get("type") if drv is not None else None) or "raw", readonly=not write)
            n += 1
        if not n:
            raise GpuError("This VM has no disk that can be opened from here. " + BY_HAND)
        try:
            g.launch()
        except RuntimeError as e:
            raise GpuError(f"The VM's disk could not be opened: {e}") from e
        roots = g.inspect_os()
        if len(roots) != 1:
            what = "More than one system was found on this VM's disks. " if roots else \
                "No system was found on this VM's disks. They may be encrypted, for example with BitLocker. "
            self.close()
            raise GpuError(what + BY_HAND)
        self.root = roots[0]
        kind = g.inspect_get_type(self.root)
        if kind not in ("linux", "windows"):
            self.close()
            raise GpuError(f"The GPU picture works with Ubuntu and Windows VMs. This one runs {kind}. "
                           "Its own monitor still works, and so does the VM screen.")
        self.system, self.name = kind, g.inspect_get_product_name(self.root)
        if kind == "windows" and write and self.asleep():
            self.close()
            raise GpuError("Windows did not shut down completely (Fast Startup), so its disk must not be changed now. "
                           "Start the VM, hold Shift while you click Shut down, and try again.")
        mounts = g.inspect_get_mountpoints(self.root)
        for at in sorted(mounts, key=len):
            try:
                (g.mount if write else g.mount_ro)(mounts[at], at)
            except RuntimeError as e:
                if at == "/":
                    self.close()
                    raise GpuError(f"The VM's disk could not be opened: {e}") from e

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
        try:
            self.g.shutdown()
        finally:
            self.g.close()

    # -- Windows

    def win(self, path):
        return self.g.case_sensitive_path(path)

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

    def put_windows(self, extra):
        g, files = self.g, {**helper_files("windows"), **extra}
        base = self.win("/Program Files") + "/" + WIN_DIR
        g.mkdir_p(base)
        for name, source in files.items():
            g.mkdir_p(os.path.dirname(f"{base}/{name}"))
            g.upload(P(source), f"{base}/{name}")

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
        g = self.g
        if not g.is_dir("/etc/systemd/system"):
            raise GpuError("This Linux does not use systemd, so the helper must be started by hand. " + BY_HAND)
        g.mkdir_p("/usr/local/sbin")
        g.upload(P(helper_files("linux")["virtmenu-helper"]), LINUX_EXE)
        g.chmod(0o755, LINUX_EXE)
        g.write(UNIT, UNIT_TEXT)
        g.chmod(0o644, UNIT)
        g.mkdir_p(os.path.dirname(WANTED))
        g.ln_sf(UNIT, WANTED)
        if g.is_file("/etc/selinux/config") and re.search(rb"^SELINUX=enforcing", g.read_file("/etc/selinux/config"), re.M):
            g.touch("/.autorelabel")

    def remove_linux(self, _extra=None):
        for path in (WANTED, UNIT, LINUX_EXE):
            self.g.rm_f(path)


def driver_files(system, name, version):
    """Fedora's virtio drivers for this VM, or nothing if its system has its own."""
    if not version:
        return {}
    if system != "windows":
        log(f"{name} brings its own virtio drivers, so none are added.")
        return {}
    from . import drivers
    if not re.search(r"Windows 1[01]\b", name):
        raise GpuError(f"Drivers can be added to Windows 10 and 11. This VM runs {name}.")
    found = drivers.files(version, "w10" if "Windows 10" in name else "w11")
    if not found:
        raise GpuError(f"Version {version} of the drivers is not on this computer.")
    log(f"Adding Fedora's virtio drivers, version {version}. Windows installs them when it starts.")
    return found


def change(dom, put, drivers=""):
    """Put the helper in (or take it out) the way that fits the VM's state. With a version, Fedora's drivers go in too.
    Returns (system, name)."""
    if dom.isActive():
        agent = Agent(dom)
        found = agent.system()
        if not found:
            raise GpuError(f"{dom.name()} is running without a guest agent, so nothing can be put into it now. "
                           "Shut it down and try again.")
        system, name = found
        if put:
            log(f"{dom.name()} runs {name}. Installing the picture helper through its guest agent.")
        (agent_put if put else agent_remove)(agent, system, driver_files(system, name, drivers))
    else:
        log(f"Looking at the disk of {dom.name()} without changing it. This takes a moment.")
        d = Disk(dom)
        system, name = d.system, d.name
        d.close()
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
