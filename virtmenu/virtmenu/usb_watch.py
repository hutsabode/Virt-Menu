"""Gives a device back to its VM when the device restarts by itself.

Some devices do that: a Bluetooth adapter after a driver has loaded its program into it, a phone, a programmer for chips. For the kernel it is then pulled out and plugged in again,
with a new number. QEMU knows it by the old one, so the VM has lost it for good, and this computer's own driver takes it at once. This class stands in between: it knows which VM has
which device, hears from the kernel when one goes and comes, keeps the driver off, and puts the device back into its VM.

It is part of the service of usb_door.py, and runs as root while a VM here has a USB device."""
import contextlib
import os
import socket
import threading
import time

from . import gpu, usb, usb_driver, usb_ip, usb_keys
from .debug import log

KERNEL = 15                                     # NETLINK_KOBJECT_UEVENT, which Python has no name for
RETURNS = 15                                    # seconds in which a device that went away counts as one that restarts, if the same model comes back in the same port
LEAVES = 5                                      # seconds in which libvirt can still name a device that a VM has just given up. After that, a VM has it again
PAIRINGS = 120                                  # seconds after which a VM that has a Bluetooth adapter is asked for new pairings
REFRESH = 60                                    # seconds after which the VMs are asked again, without anybody saying that something has changed
QUIET = 6                                       # seconds in which the kernel gives new USB devices no driver by itself, see Watch.quiet()
AUTO, PROBE = "/sys/bus/usb/drivers_autoprobe", "/sys/bus/usb/drivers_probe"
ENOUGH = 6                                      # so many restarts within REFRESH are no restart but a fault. Then it stays where it is


def told(raw):
    """One message of the kernel about its devices: {"ACTION", "DEVPATH", "SUBSYSTEM", ...}."""
    return dict(x.split("=", 1) for x in raw.decode("utf-8", "replace").split("\0") if "=" in x)


def put(path, value):
    """Write to a file of the kernel. Whether it took that."""
    try:
        with open(gpu.P(path), "w", encoding="ascii") as f:
            f.write(value)
        return True
    except OSError:                             # the device is gone, or no driver wants it
        return False


class Watch:
    """One for the whole service."""

    def __init__(self, service):
        self.service, self.lock = service, threading.Lock()
        self.has = {}                           # {port: (its model, the uuid of the VM)}
        self.lost = {}                          # {port: when it went away}
        self.times = {}                         # {port: [when it came back]}
        self.left = {}                          # {port: when the person took it out of its VM}
        self.sure = {}                          # {port: when the window said that a VM has it}. libvirt can take a moment to say the same
        self.blue = set()                       # ports with Bluetooth adapters
        self.calm, self.others = 0.0, set()     # see quiet()
        self.asked, self.runs, self.keys_asked = 0.0, False, 0.0
        put(AUTO, "1")                          # in case an earlier run was killed in the middle of quiet(), or before open_again()
        self.open_again()

    def busy(self):
        return bool(self.has or self.service.lent or usb_driver.resting())

    def tick(self):
        """Every few seconds, from the service: end the rests that are over, and see whether the VMs are still there."""
        self.open_again()
        over = [p.partition(":")[0] for p in usb_driver.taken() if p]
        if over and set(over) - set(usb_driver.resting()) - set(self.has):
            usb_driver.give_back()              # only touches what no VM has
        if self.has and time.monotonic() - self.asked > REFRESH:
            threading.Thread(target=self.refresh, daemon=True).start()

    # -- keeping the drivers away from a Bluetooth adapter ------------

    def quiet(self):
        """A Bluetooth adapter has gone away, so it restarts. Taking the driver off when it is back is too late by a few milliseconds: the driver has sent its first commands. So until it
        is back, the kernel gives no new USB device a driver by itself, and this class does it for all others. That is for a few seconds only, and only for these adapters."""
        with self.lock:
            begins = not self.calm
            self.calm = time.monotonic() + QUIET
        if begins:
            put(AUTO, "0")
            threading.Thread(target=self.until_loud, daemon=True).start()

    def settled(self):
        """The adapter is back, so that was all, as soon as udev is done with it. udev loads the driver if it was unloaded as a whole, and a driver takes every free device in the moment in
        which it is loaded, unless that is still forbidden."""
        gpu.run("udevadm", "settle", "--timeout=4")
        if self.calm:
            self.calm = 0.001

    def until_loud(self):
        while time.monotonic() < self.calm:
            time.sleep(0.05)
        self.loud()

    def loud(self):
        """The kernel does it again. What came in the meantime may have needed a driver that was only being loaded, so it gets another chance."""
        with self.lock:
            others, self.others, self.calm = self.others, set(), 0.0
        put(AUTO, "1")
        for name in sorted(others):
            if not usb_driver.has_driver(name):
                put(PROBE, name)

    def held(self, port):
        """Whether somebody else than this computer's drivers has it, or will have it."""
        return port in self.has or port in self.service.lent or port in usb_driver.resting()

    def open_again(self):
        """The adapters whose rest is over are this computer's again."""
        for d in usb.plugged():
            port = d["port"]
            if "Bluetooth" in d["kinds"] and port not in usb_driver.resting() and not usb_ip.from_outside(port) and usb_driver.is_shut(port):
                usb_driver.rest(port, 0)
                for p in usb_driver.parts(port):
                    put(PROBE, p)

    # -- which VM has what --------------------------------------------

    def given(self, port, uuid, model, dev):
        """The window has just given a VM this device, which had the number dev. A guest that has a driver for it restarts it a second later, so this must be known before libvirt is asked."""
        if usb_ip.from_outside(port):           # the link of usb_door.py does this for them
            return
        with self.lock:
            self.left.pop(port, None)
            self.has[port] = model, uuid
            self.sure[port] = time.monotonic()
        log.info("USB: %s, %s, went to the VM %s as number %s", port, model, uuid, dev)
        if usb_driver.bluetooth(port):
            self.blue.add(port)
        self.start()
        now = gpu.read(f"{usb_ip.USB}/{port}/devnum").strip()
        if not now:                             # it restarts already
            self.lost[port] = time.monotonic()
        elif now != str(dev):
            self.lost[port] = time.monotonic()
            threading.Thread(target=self.again, args=(port,), daemon=True).start()
        self.soon()

    def soon(self):
        """Refresh now, and once more a little later: when libvirt's hook says that a VM starts, libvirt does not count its devices yet."""
        def twice():
            self.refresh()
            time.sleep(8)
            self.refresh()
        threading.Thread(target=twice, daemon=True).start()

    def refresh(self):
        """Ask libvirt which VM has which device. What restarts at this moment is still its VM's."""
        self.asked = time.monotonic()
        try:
            with self.service.host() as h:
                vms = usb.all_vms(h)
        except (usb.libvirt.libvirtError, OSError) as e:
            log.debug("USB: %s", e)
            vms = {}
        now = {d["port"]: (f"{d['vendor']}:{d['product']}", uuid) for d in usb.plugged() if not usb_ip.from_outside(d["port"])
               for uuid, v in vms.items() if any(usb.fits(e, d) for e in v["now"])}
        with self.lock:
            for p in [p for p, t in self.left.items() if self.asked - t > LEAVES]:
                del self.left[p]
            now = {p: x for p, x in now.items() if p not in self.left}      # libvirt can still name what is just leaving
            self.sure = {p: t for p, t in self.sure.items() if self.asked - t < RETURNS}
            self.has = {**{p: x for p, x in self.has.items() if (p in self.lost or p in self.sure) and x[1] in vms and vms[x[1]]["on"]}, **now}
            self.blue |= {p for p in (*self.has, *self.service.lent, *usb_driver.resting()) if usb_driver.bluetooth(p)}
        self.start()
        if (blue := {self.has[p][1] for p in self.blue if p in self.has}) and time.monotonic() - self.keys_asked > PAIRINGS:
            self.keys_asked = time.monotonic()
            with contextlib.suppress(usb.libvirt.libvirtError, OSError), self.service.host() as h:
                for uuid in blue:
                    usb_keys.quietly(usb_keys.has, uuid, h)

    def start(self):
        """Listen to the kernel, if that is needed and doesn't happen yet."""
        with self.lock:
            if self.busy() and not self.runs:
                self.runs = True
                threading.Thread(target=self.listen, daemon=True).start()

    def listen(self):
        """Hear from the kernel what comes and goes, until no VM has a device any more and nothing rests."""
        try:
            with socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, KERNEL) as s:
                s.bind((0, 1))                  # 1: the kernel's own messages, before udev has seen them
                s.settimeout(5)
                while True:
                    with self.lock:
                        if not self.busy():
                            self.runs = False
                            return
                    try:
                        m = told(s.recv(65536))
                    except TimeoutError:
                        continue
                    if m.get("SUBSYSTEM") == "usb":
                        self.heard(m.get("ACTION"), m.get("DEVTYPE"), os.path.basename(m.get("DEVPATH", "")))
        except OSError as e:
            log.warning("USB: the kernel does not say what comes and goes: %s", e)
            with self.lock:
                self.runs = False

    def heard(self, action, kind, name):
        """One message. name: a port, or a part of the device in it."""
        port = name.partition(":")[0]
        if self.held(port):                     # for the Debug report
            log.info("USB: the kernel says %s %s, number %s, drivers %s", action, name, gpu.read(f"{usb_ip.USB}/{port}/devnum").strip() or "none",
                     ", ".join(usb_driver.ours(port).values()) or "none")
        if action == "remove" and kind == "usb_device" and port in self.blue:
            if self.held(port):
                self.quiet()
            else:
                self.blue.discard(port)
        if self.calm and action == "add":
            if not self.held(port):
                self.others.add(name)
                put(PROBE, name)
            elif kind == "usb_device":
                if port not in self.service.lent:               # see lend_again()
                    put(PROBE, name)            # this makes its parts, and they get no driver
                    threading.Thread(target=self.settled, daemon=True).start()
        if port in self.service.lent:           # another computer has it. After a restart the kernel gives it to the drivers here, and not to usbip-host again
            if kind == "usb_interface" and action in ("add", "bind"):
                usb_driver.take([port], settle=False)
            elif kind == "usb_device" and action == "add":
                self.lost.pop(port, None)
                threading.Thread(target=self.lend_again, args=(port,), daemon=True).start()
            return
        if port not in self.has:                # one that rests can restart, too, and rests on
            if kind == "usb_interface" and action in ("add", "bind") and port in usb_driver.resting():
                usb_driver.take([port], settle=False)
            return
        if action == "bind" and kind == "usb_interface" and port in self.blue and port not in self.lost and usb_driver.ours(port):
            log.info("USB: %s was let go by its VM", port)      # the VM is off. QEMU calls this computer's driver when it ends
            usb_driver.take([port], settle=False)
            self.leave(port)
        elif action == "remove" and kind == "usb_device":
            self.lost[port] = time.monotonic()
        elif port in self.lost and action in ("add", "bind"):
            if time.monotonic() - self.lost[port] > RETURNS or usb_driver.model(port) != self.has[port][0]:
                self.forget(port)               # the person has plugged in something, and it belongs to nobody yet
            elif kind == "usb_interface":
                usb_driver.take([port], settle=False)
            elif action == "add":
                threading.Thread(target=self.again, args=(port,), daemon=True).start()

    def lend_again(self, port):
        """A device that another computer has is back after a restart. Get it ready, so that no driver here begins with it before the link is built again."""
        d = self.service.lent.get(port)
        if d and usb_driver.model(port) == f"{d['vendor']}:{d['product']}":
            try:
                usb_ip.give_up(port)
            except (gpu.GpuError, OSError) as e:
                log.info("USB: %s did not get ready again: %s", port, e)
        if self.calm:
            self.calm = 0.001

    def leave(self, port, rest=True):
        """The person takes it out of its VM, or another computer gets it. From now on it does not go back into the VM, and a Bluetooth adapter begins to rest."""
        with self.lock:
            self.left[port] = time.monotonic()
        log.info("USB: %s leaves whoever has it", port)
        with self.lock:
            self.sure.pop(port, None)
        self.forget(port)
        if rest and usb_driver.PORT.fullmatch(port) and usb_driver.bluetooth(port):
            usb_driver.rest(port)
            self.blue.add(port)
            usb_driver.shut(port)               # QEMU calls this computer's driver when it lets go, and that would start the adapter up
        self.start()

    def forget(self, port):
        with self.lock:
            self.lost.pop(port, None)
            self.has.pop(port, None)

    def again(self, port):
        """It is back. Keep this computer's drivers off, and give it to its VM."""
        now = time.monotonic()
        self.times[port] = [t for t in self.times.get(port, []) if t > now - REFRESH] + [now]
        with self.lock:
            uuid = self.has.get(port, ("", ""))[1]
        if not uuid or len(self.times[port]) > ENOUGH:
            log.warning("USB: %s restarts again and again, so it stays on this computer", port)
            self.forget(port)
            usb_driver.give_back()
            return
        until = time.monotonic() + (0.3 if port in self.blue else usb_driver.SETTLE)     # no driver had begun with an adapter, see quiet()
        while time.monotonic() < until:         # its parts get their drivers one after the other
            usb_driver.take([port], settle=False)
            time.sleep(0.05)
        if self.lost.get(port, 0) > now:        # it went away once more, and another thread waits for it
            return
        self.lost.pop(port, None)
        done = os.path.isdir(gpu.P(f"{usb_ip.USB}/{port}")) and self.service.into_vm(port, uuid, lambda: self.has.get(port, ("", ""))[1] == uuid)
        log.info("USB: %s has restarted, and %s", port, "its VM has it again" if done else "did not get back into its VM")
        self.refresh()
        if not done:
            usb_driver.give_back()
