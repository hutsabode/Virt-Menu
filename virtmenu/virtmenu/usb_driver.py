"""Takes this computer's driver off a USB device before a VM gets it, and puts it back when the VM no longer has the device. The changing part runs as root.

QEMU can do this itself, in the very moment in which it takes the device. That is too late for some: an Intel AX210 Bluetooth adapter reached the VM, but
never answered the VM's first question ("Reading Intel version command failed"), and Bluetooth stayed off there. It worked when this computer's driver had
been gone for a while before. So the driver goes first here, and the device gets time to come to rest.

It is done for the one device, not for the driver, because one driver often serves several devices: the same one has the keyboard and the mouse.
Only for a device where that is not enough can the whole driver be unloaded, see WHOLE.

Whatever was taken is written down in TAKEN, and only that is put back. A driver that the person turned off on their own stays off."""
import contextlib
import fcntl
import glob
import json
import os
import re
import time

from . import gpu

USB = "/sys/bus/usb/devices"
TAKEN = "/run/virtmenu-usb/drivers"             # {part of a device, such as 1-9:1.0: its driver}, and under "" the drivers that were unloaded
WHOLE = "/etc/virtmenu/usb-whole-driver"        # the models, vendor:product, for which the whole driver is unloaded. One in a line, and the person may edit it
SETTLE = 2                                      # seconds for a device to come to rest before a VM talks to it
PORT = re.compile(r"\d+-\d+(\.\d+)*")           # where a device is plugged in, as the kernel writes it: bus 1, port 9 is 1-9


def _text(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:                             # it is not there, or was pulled out this moment
        return ""


def _driver(part):
    """The driver that has this part of a device, or "". While a VM has the device, that is usbfs."""
    link = gpu.P(f"{USB}/{part}/driver")
    return os.path.basename(os.path.realpath(link)) if os.path.exists(link) else ""


def parts(port):
    """The parts of the device in a port, each of which has a driver of its own: a headset is sound and buttons, for example."""
    return sorted(os.path.basename(p) for p in glob.glob(gpu.P(f"{USB}/{port}/{port}:*")))


def ours(port):
    """{part: driver} for what drivers of this computer have of a device now."""
    return {p: d for p in parts(port) if (d := _driver(p)) and d != "usbfs"}


def model(port):
    return f"{_text(gpu.P(f'{USB}/{port}/idVendor'))}:{_text(gpu.P(f'{USB}/{port}/idProduct'))}"


def in_a_vm(port):
    """Whether a VM has the device in this port. Its driver is usbfs then, but only once the system in the VM has set the device up. Until then, for
    example while the VM's BIOS runs, the only sign is that QEMU has it open, and only root can see that."""
    if any(_driver(p) == "usbfs" for p in parts(port)):
        return True
    bus, dev = (int(_text(gpu.P(f"{USB}/{port}/{n}")) or 0) for n in ("busnum", "devnum"))
    for fd in glob.glob(gpu.P("/proc/[0-9]*/fd/*")):
        try:
            if os.readlink(fd) == f"/dev/bus/usb/{bus:03d}/{dev:03d}" and _text(os.path.dirname(os.path.dirname(fd)) + "/comm").startswith("qemu"):
                return True
        except OSError:                         # it was closed this moment, or it is somebody else's
            pass
    return False


def taken():
    """What is written down in TAKEN. Everybody may read it."""
    try:
        return json.loads(_text(gpu.P(TAKEN)) or "{}")
    except ValueError:
        return {}


def waits(port):
    """Whether the device in this port has parts without a driver because of us. Works without root."""
    return any(p.partition(":")[0] == port and not _driver(p) for p in taken() if p) and bool(parts(port))


def is_whole(vendor_product):
    """Whether the whole driver goes for this model."""
    return vendor_product in _text(gpu.P(WHOLE)).split()


@contextlib.contextmanager
def _notes():
    """Root: TAKEN, to change it. Several VMs can start or stop at once, so one waits for the other."""
    os.makedirs(gpu.P(os.path.dirname(TAKEN)), exist_ok=True)
    with open(gpu.P(TAKEN + ".lock"), "w", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        notes = taken()
        try:
            yield notes
        finally:
            new = gpu.P(TAKEN + ".new")
            with open(new, "w", encoding="utf-8") as f:
                json.dump(notes, f)
            os.chmod(new, 0o644)
            os.replace(new, gpu.P(TAKEN))


def take(ports):
    """Root: take the drivers off the devices in these ports. Ends when the devices have come to rest."""
    with _notes() as notes:
        had = {p: d for port in ports for p, d in ours(port).items()}
        if not had:
            return
        notes.update(had)                       # first of all, so that it is known also when something goes wrong halfway
        for driver in sorted({had[p] for p in had if is_whole(model(p.partition(":")[0]))}):
            # Not while the driver still has a device that stays here
            if {os.path.basename(p) for p in glob.glob(gpu.P(f"/sys/bus/usb/drivers/{driver}/*:*"))} <= set(had):
                code, said = gpu.run("modprobe", "-r", driver)
                if code:
                    gpu.log(f"The driver {driver} could not be unloaded: {said}")
                else:
                    notes[""] = sorted({*notes.get("", []), driver})
            else:
                gpu.log(f"The driver {driver} stays loaded, because another device here needs it.")
        for p, d in had.items():
            if _driver(p) == d:                 # letting go of one part often frees the others, too
                gpu.run("sh", "-c", 'echo "$1" > "$2"', "sh", p, gpu.P(f"/sys/bus/usb/drivers/{d}/unbind"), timeout=20)
        gpu.log("USB drivers taken off: " + ", ".join(f"{p} {d}" for p, d in had.items()))
    time.sleep(SETTLE)


def give_back():
    """Root: put the drivers back on every device that no VM has any more."""
    with _notes() as notes:
        back = {}
        for port in sorted({p.partition(":")[0] for p in notes if p}):
            if not in_a_vm(port):
                back.update({p: notes.pop(p) for p in list(notes) if p.partition(":")[0] == port})
        # An unloaded driver stays away while a VM still has a device of it
        for driver in [d for d in notes.get("", []) if d not in [v for k, v in notes.items() if k]]:
            code, said = gpu.run("modprobe", driver)
            if code:
                gpu.log(f"The driver {driver} did not come back: {said}")
            notes[""].remove(driver)
        if not notes.get(""):
            notes.pop("", None)
        for p, d in back.items():
            # A device that was pulled out and plugged in again got its driver by itself
            if os.path.isdir(gpu.P(f"{USB}/{p}")) and not _driver(p):
                gpu.run("sh", "-c", 'echo "$1" > "$2"', "sh", p, gpu.P("/sys/bus/usb/drivers_probe"), timeout=20)
        if back:
            gpu.log("USB drivers put back: " + ", ".join(f"{p} {_driver(p) or 'none'}" for p in back))


def for_vm(root):
    """Root, from libvirt's hook: take the drivers off everything that a VM gets as it starts. root: the VM's XML."""
    from . import usb                           # needs libvirt, which this file does without
    wanted = usb.entries(root)
    if wanted:
        take([d["port"] for d in usb.plugged() if any(usb.fits(e, d) for e in wanted)])


def whole(vendor_product):
    """Root: from now on, unload the whole driver for this model."""
    if not is_whole(vendor_product):
        os.makedirs(gpu.P(os.path.dirname(WHOLE)), exist_ok=True)
        with open(gpu.P(WHOLE), "a", encoding="utf-8") as f:
            f.write(vendor_product + "\n")
        os.chmod(gpu.P(WHOLE), 0o644)
