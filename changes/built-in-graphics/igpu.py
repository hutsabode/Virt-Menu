#!/usr/bin/python3 -I
"""Built-in AMD graphics (Ryzen 7000/9000 desktop) for a VM: check this computer and prepare the two ROM files.

  sudo python3 igpu.py check           only looks, changes nothing
  sudo python3 igpu.py save-bios       saves the built-in graphics' video BIOS to /usr/share/vgabios/igpu-vbios.rom
  sudo python3 igpu.py save-gop FILE   checks a GOP driver ROM and copies it to /usr/share/vgabios/igpu-gop.rom
"""
import glob
import os
import re
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET

ROOT = os.environ.get("IGPU_ROOT", "")          # tests point this at a fake tree
CHIPS = {"164e": "Raphael (Ryzen 7000)", "13c0": "Granite Ridge (Ryzen 9000)"}
OUT = "/usr/share/vgabios"


def read(path, default="?"):
    try:
        with open(ROOT + path, encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return default


def run(*cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def ids(addr):
    d = f"/sys/bus/pci/devices/{addr}"
    return read(d + "/vendor")[2:], read(d + "/device")[2:]


def link(addr, name):
    p = f"{ROOT}/sys/bus/pci/devices/{addr}/{name}"
    return os.path.basename(os.path.realpath(p)) if os.path.exists(p) else "none"


def devices():
    return sorted(os.path.basename(p) for p in glob.glob(ROOT + "/sys/bus/pci/devices/*"))


def is_gpu(addr):
    return read(f"/sys/bus/pci/devices/{addr}/class").startswith("0x03")


def monitors(addr):
    return [os.path.basename(os.path.dirname(p)).split("-", 1)[1]
            for p in glob.glob(f"{ROOT}/sys/bus/pci/devices/{addr}/drm/card*/card*-*/status")
            if open(p, encoding="utf-8").read().strip() == "connected"]


def find_igpu():
    return next((a for a in devices() if ids(a)[0] == "1002" and ids(a)[1] in CHIPS), None)


def vfct_images():
    """Video BIOS copies that the motherboard hands to the system: [(vendor, device, bytes)]."""
    try:
        with open(ROOT + "/sys/firmware/acpi/tables/VFCT", "rb") as f:
            t = f.read()
    except OSError:
        return []
    if len(t) < 76 or t[:4] != b"VFCT":
        return []
    out, pos = [], struct.unpack_from("<I", t, 52)[0]
    while pos + 28 <= len(t):
        _bus, _dev, _fn, ven, dev, _sv, _sd, _rev, size = struct.unpack_from("<IIIHHHHII", t, pos)
        pos += 28
        if not size or pos + size > len(t):
            break
        out.append((f"{ven:04x}", f"{dev:04x}", t[pos:pos + size]))
        pos += size
    return out


def rom_images(data):
    """(code type, vendor, device) of each image in an option ROM. Code type 0 is a video BIOS, 3 is a UEFI driver."""
    out, pos = [], 0
    while data[pos:pos + 2] == b"\x55\xaa" and pos + 26 <= len(data):
        p = pos + struct.unpack_from("<H", data, pos + 24)[0]
        if data[p:p + 4] != b"PCIR" or p + 22 > len(data):
            break
        ven, dev = struct.unpack_from("<HH", data, p + 4)
        blocks, kind, last = struct.unpack_from("<H", data, p + 16)[0], data[p + 20], data[p + 21]
        out.append((kind, f"{ven:04x}", f"{dev:04x}"))
        if last & 0x80 or not blocks:
            break
        pos += blocks * 512
    return out


def igpu_bios(addr):
    """This chip's own video BIOS, from the motherboard's table or from the running driver."""
    want = ids(addr)
    for ven, dev, data in vfct_images():
        if (ven, dev) == want and data[:2] == b"\x55\xaa":
            return data, "the motherboard's VFCT table"
    for name in glob.glob(ROOT + "/sys/kernel/debug/dri/*/name"):
        with open(name, encoding="utf-8") as f:
            if addr not in f.read():
                continue
        try:
            with open(os.path.join(os.path.dirname(name), "amdgpu_vbios"), "rb") as f:
                data = f.read()
        except OSError:
            continue
        if data[:2] == b"\x55\xaa":
            return data, "the amdgpu driver"
    return None, ""


def save(name, data):
    os.makedirs(ROOT + OUT, exist_ok=True)
    path = f"{ROOT}{OUT}/{name}"
    with open(path, "wb") as f:
        f.write(data)
    os.chmod(path, 0o644)
    print(f"Saved {OUT}/{name} ({len(data)} bytes)")


def check():
    say = lambda ok, text: print(("  OK   " if ok else "  FIX  ") + text)
    print("Board:    ", read("/sys/class/dmi/id/board_name"))
    print("BIOS:     ", read("/sys/class/dmi/id/bios_version"), read("/sys/class/dmi/id/bios_date"))
    cpu = re.search(r"model name\s*:\s*(.+)", read("/proc/cpuinfo"))
    print("Processor:", cpu[1] if cpu else "?")
    print("Kernel:   ", os.uname().release, "\n\nGraphics chips")
    for a in filter(is_gpu, devices()):
        ports = monitors(a)
        print(f"  {a}  {':'.join(ids(a))}  driver {link(a, 'driver')}, group {link(a, 'iommu_group')}, "
              f"first screen {'yes' if read(f'/sys/bus/pci/devices/{a}/boot_vga') == '1' else 'no'}, "
              f"monitors {', '.join(sorted(ports)) or 'none seen'}")
    print("\nChecks")
    say(re.search(r"\bsvm\b", read("/proc/cpuinfo")), "Processor virtualization (SVM Mode in the BIOS)")
    say(glob.glob(ROOT + "/sys/kernel/iommu_groups/*"), "IOMMU (in the BIOS)")
    gpu = find_igpu()
    say(gpu, f"Built-in graphics: {CHIPS[ids(gpu)[1]]}" if gpu else
        "Built-in graphics not visible. Set Integrated Graphics to Force in the BIOS")
    if gpu:
        audio = gpu[:-1] + "1"
        for a in (gpu, audio):
            g = link(a, "iommu_group")
            mates = [m for m in devices() if m not in (gpu, audio) and link(m, "iommu_group") == g] if g != "none" else []
            say(g != "none" and not mates, f"{a} ({':'.join(ids(a))}) " + (
                f"shares its group with {', '.join(mates)}" if mates else "is alone in its group" if g != "none" else "has no IOMMU group"))
            say(link(a, "driver") == "vfio-pci", f"{a} is reserved for VMs (driver now: {link(a, 'driver')})")
        say(read(f"/sys/bus/pci/devices/{gpu}/boot_vga") != "1",
            "Another card has the first screen (Primary Video Device in the BIOS)")
        say(any(is_gpu(a) and a != gpu and link(a, "driver") not in ("vfio-pci", "none") for a in devices()),
            "Ubuntu has another graphics card for itself")
        say(any(is_gpu(a) and a != gpu and link(a, "driver") not in ("vfio-pci", "none") and monitors(a) for a in devices()),
            "Ubuntu has a monitor on another card. If not, reserving the built-in graphics leaves Ubuntu without a screen")
        data, where = igpu_bios(gpu)
        say(data, f"Its video BIOS can be read from {where}" if data else "Its video BIOS was not found")
    for n in ("igpu-vbios.rom", "igpu-gop.rom"):
        say(os.path.exists(f"{ROOT}{OUT}/{n}"), f"{OUT}/{n} is there")
    if gpu:
        print("\nVMs that use it")
        for vm in filter(None, run("virsh", "-c", "qemu:///system", "list", "--all", "--name").splitlines()):
            try:
                root = ET.fromstring(run("virsh", "-c", "qemu:///system", "dumpxml", "--inactive", vm))
            except ET.ParseError:
                continue
            for h in root.findall("devices/hostdev[@type='pci']"):
                s = h.find("source/address")
                a = "%04x:%02x:%02x.%x" % tuple(int(s.get(k, "0"), 0) for k in ("domain", "bus", "slot", "function"))
                if a[:-1] == gpu[:-1]:
                    rom = h.find("rom")
                    print(f"  {vm}: {a}, ROM {rom.get('file', 'none') if rom is not None else 'none'}")
        log = [x for x in run("dmesg").splitlines() if gpu[5:-1] in x and re.search(r"amdgpu|vfio|AMD-Vi|psp", x, re.I)]
        print("\nLast kernel messages about it")
        print("\n".join("  " + x for x in log[-25:]) or "  none")


def main(args):
    if args not in (["check"], ["save-bios"]) and not (len(args) == 2 and args[0] == "save-gop"):
        sys.exit(__doc__)
    if os.geteuid() and not ROOT:
        sys.exit("Run this with sudo.")
    if args[0] == "check":
        return check()
    if args[0] == "save-gop":
        with open(args[1], "rb") as f:
            data = f.read((4 << 20) + 1)
        if len(data) > 4 << 20 or not any(kind == 3 for kind, _v, _d in rom_images(data)):
            sys.exit("That is not a UEFI driver ROM. It has to be one of the AMDGopDriver .rom files, not the web page around it.")
        return save("igpu-gop.rom", data)
    gpu = find_igpu()
    if not gpu:
        sys.exit("The built-in graphics is not visible. Set Integrated Graphics to Force in the BIOS.")
    data, where = igpu_bios(gpu)
    if not data:
        sys.exit("The video BIOS was not found, neither in the motherboard's table nor in the amdgpu driver.")
    print(f"Found it in {where}.")
    save("igpu-vbios.rom", data)


if __name__ == "__main__":
    main(sys.argv[1:])
