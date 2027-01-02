"""USB/IP: Linux's own way to use a USB device over a network. The protocol, and the two kernel modules that do the work. Everything that changes something runs as root.

usbip-host is on the computer where the device is plugged in, and vhci-hcd on the one that uses it, where it makes the device appear as if it were plugged in there.
Each of them gets a connection from us and talks over it by itself. What it is made of does not matter to them, so the same code works for a TCP connection to any other
USB/IP program and for one that goes through SSH, see usb_door.py.

The greeting before that is the one of the program "usbip" from the Linux kernel, version 1.1.1, so other programs for USB/IP understand it, on Windows as well."""
import os
import re
import socket
import struct
import threading
import time

from . import gpu

PORT = 3240                                     # the number that USB/IP has officially
VERSION = 0x0111
ASK_LIST, ASK_DEVICE, LIST, DEVICE = 0x8005, 0x8003, 0x0005, 0x0003
HEAD, ONE = struct.Struct(">HHI"), struct.Struct(">256s32sIIIHHHBBBBBB")
SPEEDS = {"1.5": 1, "12": 2, "480": 3, "5000": 5, "10000": 6, "20000": 6}         # /sys has them in Mbit per second, the protocol as the kernel counts them
SUPER = 5                                       # USB 3. vhci-hcd takes nothing above it, and a faster device works at this speed as well

USB = "/sys/bus/usb/devices"
OUT = "/sys/bus/usb/drivers/usbip-host"         # the side where the device is plugged in
IN = "/sys/devices/platform/vhci_hcd.{}"        # the side that uses it. The kernel can have several of them, with 16 ports each
FREE, USED = 4, 6                               # what vhci-hcd says of a port
BUSID = re.compile(r"\d+-\d+(\.\d+)*")          # where a device is plugged in, as the kernel writes it
plugging = threading.Lock()                     # one device at a time, or two could take the same free port


class IpError(gpu.GpuError):
    """Something that the person has to know. The text is for them."""


# ---------------------------------------------------------------- the greeting

def get(s, n):
    """Exactly so many bytes, and never one more: what follows is for the kernel."""
    out = b""
    while len(out) < n:
        some = s.recv(n - len(out))
        if not some:
            raise IpError("The other computer ended the connection.")
        out += some
    return out


def text(raw):
    return raw.split(b"\0")[0].decode("utf-8", "replace")


def pack(port, about):
    """A device in the words of the protocol. about: from facts()."""
    return ONE.pack(f"{USB}/{port}".encode(), port.encode(), about["bus"], about["dev"], about["speed"], int(about["vendor"], 16), int(about["product"], 16), about["release"],
                    *about["class"], about["config"], about["configs"], len(about["parts"]))


def unpack(raw):
    path, port, bus, dev, speed, vendor, product, release, c, sub, protocol, config, configs, parts = ONE.unpack(raw)
    return dict(path=text(path), port=text(port), bus=bus, dev=dev, speed=speed, vendor=f"{vendor:04x}", product=f"{product:04x}", release=release, **{"class": (c, sub, protocol)},
                config=config, configs=configs, parts=parts)


def facts(port):
    """What the protocol wants to know about a device that is plugged in here."""
    read = lambda name: gpu.read(f"{USB}/{port}/{name}")
    number = lambda name, base=16: int(read(name) or "0", base)
    if not read("idVendor"):
        raise IpError("It is not plugged in any more.")
    parts = []
    for p in sorted(os.listdir(gpu.P(f"{USB}/{port}"))):
        if p.startswith(port + ":"):
            parts.append(tuple(number(f"{p}/bInterface{x}") for x in ("Class", "SubClass", "Protocol")))
    return dict(bus=number("busnum", 10), dev=number("devnum", 10), speed=SPEEDS.get(read("speed"), 3), vendor=read("idVendor"), product=read("idProduct"), release=number("bcdDevice"),
                **{"class": tuple(number(f"bDevice{x}") for x in ("Class", "SubClass", "Protocol"))}, config=number("bConfigurationValue", 10), configs=number("bNumConfigurations", 10), parts=parts)


def ask(s, code, more=b"", wants=0):
    """Send a request and read the head of the answer."""
    s.sendall(HEAD.pack(VERSION, code, 0) + more)
    _version, got, status = HEAD.unpack(get(s, HEAD.size))
    if got != wants or status:
        raise IpError({1: "It does not give this device away.", 2: "Somebody else is using this device.", 3: "This device has a fault there.", 4: "It has no such device any more."}.get(
            status, "The program there does not speak USB/IP as expected."))


def devices(s):
    """What the server at the other end of this connection offers: [dict]. Each connection is good for one question."""
    ask(s, ASK_LIST, wants=LIST)
    out = []
    for _ in range(min(struct.unpack(">I", get(s, 4))[0], 256)):
        d = unpack(get(s, ONE.size))
        d["parts"] = [tuple(get(s, 4)[:3]) for _ in range(d["parts"])]
        out.append(d)
    return out


def request(s, port):
    """Ask for one device. From the answer on, the connection carries the device itself: see plug_in(). Returns what is known of it."""
    ask(s, ASK_DEVICE, port.encode().ljust(32, b"\0"), DEVICE)
    d = unpack(get(s, ONE.size))
    if d["port"] != port:
        raise IpError("The other computer gave another device than the one that was asked for.")
    return d


def answer(s, offered, lend, more=None):
    """The server's side of one connection. offered(): the ports of what may be taken, and (port, facts) for what is only
    shown because somebody has it. lend(port, greet) hands a device over. It has to call greet(facts), which sends the answer,
    after the device is ready and before the kernel gets the connection. more: {the number of a further question: what answers it}, for usb_share.py."""
    version, code, _status = HEAD.unpack(get(s, HEAD.size))
    if version >> 8 != VERSION >> 8:
        raise IpError("Another version of USB/IP asked.")
    if code == ASK_LIST:
        found = [(p, f if isinstance(f, dict) else facts(p)) for p, f in (x if isinstance(x, tuple) else (x, None) for x in offered())]
        s.sendall(HEAD.pack(VERSION, LIST, 0) + struct.pack(">I", len(found)) + b"".join(pack(p, f) + b"".join(bytes(x) + b"\0" for x in f["parts"]) for p, f in found))
    elif code == ASK_DEVICE:
        port = text(get(s, 32))
        try:
            if port not in [x for x in offered() if isinstance(x, str)]:
                raise IpError("It is not offered.")
            lend(port, lambda f: s.sendall(HEAD.pack(VERSION, DEVICE, 0) + pack(port, f)))
        except gpu.GpuError:
            s.sendall(HEAD.pack(VERSION, DEVICE, 1))
            raise
    elif more and code in more:
        more[code]()
    else:
        raise IpError("An unknown question.")


# ---------------------------------------------------------------- the kernel, where the device is plugged in

def put(path, value):
    """Write to a file of the kernel. In one piece, because each write is one order."""
    fd = os.open(gpu.P(path), os.O_WRONLY)
    try:
        os.write(fd, value.encode())
    finally:
        os.close(fd)


def module(name, sign):
    """Load a module of the kernel. sign: a path that is there once it is loaded."""
    if os.path.exists(gpu.P(sign)):
        return
    code, said = gpu.run("modprobe", name)
    if code or not os.path.exists(gpu.P(sign)):
        extra = f" On Ubuntu 24.04 it is in the package linux-modules-extra-{os.uname().release}." if "not found" in said else ""
        raise IpError(f"This computer's Linux has no {name}, which it needs for USB devices over the network.{extra} {said}".strip())


def driver(port):
    """The driver of a whole device: "usb" for an ordinary one, "usbip-host" for one that is given away."""
    link = gpu.P(f"{USB}/{port}/driver")
    return os.path.basename(os.path.realpath(link)) if os.path.exists(link) else ""


def state_out(port):
    """1: ready to be given away. 2: another computer has it. 3: a fault. 0: it is not given away."""
    return int(gpu.read(f"{USB}/{port}/usbip_status") or 0)


def give_up(port):
    """Take a device from all drivers of this computer, and get it ready for the other one."""
    module("usbip-host", OUT)
    if driver(port) == "usbip-host":
        if state_out(port) == 1:
            return
        raise IpError("Another program for USB/IP has already given it to another computer.")
    try:
        put(f"{OUT}/match_busid", f"add {port}")
        if driver(port):
            put("/sys/bus/usb/drivers/usb/unbind", port)
        put(f"{OUT}/bind", port)
    except OSError as e:
        take_back(port)
        raise IpError(f"This computer's drivers did not let go of it: {e.strerror}.") from e


def hand_over(port, s):
    """From here on, the kernel speaks for the device over this connection. Ours can be closed."""
    try:
        put(f"{USB}/{port}/usbip_sockfd", str(s.fileno()))
    except OSError as e:
        raise IpError(f"The device could not be handed over: {e.strerror}.") from e


def take_back(port, bare=False):
    """Give a device back to the drivers of this computer. Also right for one that is halfway, or was pulled out. bare: it is this computer's again, but gets no driver, because a VM
    is about to have it."""
    def quietly(path, value):
        try:
            put(path, value)
        except OSError:
            pass
    if state_out(port) == 2:
        quietly(f"{USB}/{port}/usbip_sockfd", "-1")     # ends the connection
        for _ in range(30):                     # the kernel resets the device after that
            if state_out(port) != 2:
                break
            time.sleep(0.1)
    if driver(port) == "usbip-host":
        quietly(f"{OUT}/unbind", port)
    quietly(f"{OUT}/match_busid", f"del {port}")
    if os.path.isdir(gpu.P(f"{USB}/{port}")) and not driver(port):
        auto = "/sys/bus/usb/drivers_autoprobe"
        try:
            if bare:                            # for the moment in which its parts appear. They would get their drivers at once
                quietly(auto, "0")
            quietly("/sys/bus/usb/drivers_probe", port)
        finally:
            if bare:
                quietly(auto, "1")


# ---------------------------------------------------------------- the kernel, where the device is used

def ports():
    """The ports of vhci-hcd: [dict(port, hub, state, local)]. local: where the device appears here, such as 5-1, or "". """
    out, n = [], 0
    base = IN.format(0)
    while said := gpu.read(f"{base}/status" + (f".{n}" if n else "")):
        for line in said.splitlines()[1:]:
            f = line.split()
            if len(f) >= 7:
                out.append(dict(hub=f[0], port=int(f[1]), state=int(f[2]), local="" if f[6] == "0-0" else f[6]))
        n += 1
    return out


def from_outside(port):
    """Whether a device came over the network, and is not really plugged in here."""
    return "/vhci_hcd" in os.path.realpath(gpu.P(f"{USB}/{port}"))


def _hold_drivers(on):
    """Whether this computer's drivers keep their hands off what appears on vhci-hcd. A stick for a VM must not be opened by the desktop here first."""
    for n in range(8):
        base = gpu.P(IN.format(n))
        for hub in os.listdir(base) if os.path.isdir(base) else ():
            if re.fullmatch(r"usb\d+", hub):
                put(f"{IN.format(n)}/{hub}/interface_authorized_default", "0" if on else "1")


def plug_in(s, about, drivers=False):
    """Have a device appear here that comes over this connection. about: dict(bus, dev, speed) of it at the other end. Returns (its port of vhci-hcd, where it appears here).

    drivers: whether this computer itself uses it. Without that, no driver takes it, and it waits for a VM."""
    module("vhci-hcd", IN.format(0))
    speed = min(about["speed"], SUPER)
    with plugging:
        spot = next((p["port"] for p in ports() if p["state"] == FREE and p["hub"] == ("ss" if speed == SUPER else "hs")), None)
        if spot is None:
            raise IpError("This computer has no room for more USB devices from the network. Remove another one first.")
        s.settimeout(None)
        _hold_drivers(True)
        try:
            put(f"{IN.format(0)}/attach", f"{spot} {s.fileno()} {about['bus'] << 16 | about['dev']} {speed}")
            local = ""
            for _ in range(100):                # the kernel asks the device who it is, over the network
                now = next(p for p in ports() if p["port"] == spot)
                if now["state"] == USED and now["local"] and gpu.read(f"{USB}/{now['local']}/bNumInterfaces"):
                    local = now["local"]
                    break
                if now["state"] == FREE:
                    break
                time.sleep(0.1)
            if not local:
                pull_out(spot)
                raise IpError("The device did not answer over the network.")
            # Its parts are listed a moment later. udev then loads the drivers that fit them, and a driver takes every free device in the moment in which it is loaded.
            # So nothing is released before udev is done
            time.sleep(0.2)
            gpu.run("udevadm", "settle", "--timeout=5")
        except OSError as e:
            raise IpError(f"The device could not be plugged in here: {e.strerror}.") from e
        finally:
            _hold_drivers(False)
    # The parts may be used from now on, but the kernel only looks for a driver when it is told to
    for p in sorted(os.listdir(gpu.P(f"{USB}/{local}"))):
        if p.startswith(local + ":"):
            try:
                put(f"{USB}/{p}/authorized", "1")
                if drivers:
                    put("/sys/bus/usb/drivers_probe", p)
            except OSError:                     # no driver here knows it, or it is gone again
                pass
    return spot, local


def pull_out(spot):
    """Unplug it here. The other end notices by itself."""
    try:
        put(f"{IN.format(0)}/detach", str(spot))
    except OSError:                             # it is free already
        pass


def still_in(spot):
    return any(p["port"] == spot and p["state"] == USED for p in ports())


def tune(s):
    """Settings for a TCP connection that carries a device: each small message goes out at once, or a mouse would lag, and a dead computer is noticed."""
    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    for option, value in ((socket.TCP_KEEPIDLE, 5), (socket.TCP_KEEPINTVL, 5), (socket.TCP_KEEPCNT, 3)):
        s.setsockopt(socket.IPPROTO_TCP, option, value)
