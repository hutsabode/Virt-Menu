"""Puts what Red Hat's guest tools install onto the disc of virtual-virtman's own helper, so that one program in the VM installs everything. Runs as root.

The packages come from the driver disc of virtmenu-drivers, unchanged: Windows only loads drivers that Microsoft has signed, so they can't be made
here. Three of the four lie on that disc as files. SPICE's agent and the QXL driver are only inside virtio-win-guest-tools.exe. That file is a
bundle by the WiX Toolset: a program with two cabinets behind it, of which the first holds a list with a checksum for each file in the second.

usbshare's installer for Windows comes from a package of its own, virtmenu-usbshare. It is on the disc when that is installed, with or without the drivers.

The helper's side of this is helper/tools.c."""
import hashlib
import os
import re
import shutil
import struct
import subprocess
import tempfile
import xml.etree.ElementTree as ET

from . import drivers
from .gpu import HELPER_DISC, GpuError, P, log

PLAIN = "/usr/lib/virtmenu/helper/virtmenu-helper.iso"      # the disc as the package brings it, with the helper alone
FOLDER = "/var/lib/virtmenu/tools"                          # the packages, also for Add Drivers, which puts them into a VM without a disc
BUNDLE = "virtio-win-guest-tools.exe"
# The file names that tools.c looks for, and the names that the bundle gives to the same packages (64-bit only, as the helper itself)
KINDS = {"virtio-win-drivers": "drivers.msi", "spice-driver": "display.msi", "qemu-guest-agent": "agent.msi", "spice-guest-agent": "spice.msi"}
USBSHARE = "/var/lib/virtmenu/virtmenu-usbshare.msi"      # usbshare for Windows, from the package virtmenu-usbshare
NEEDED = {"drivers.msi", "agent.msi", "spice.msi"}          # the QXL driver is an extra


def cabinets(data):
    """The cabinets in a file, one after the other. Each says its own length. The letters MSCF can also stand in the program by chance, so a
    length that can't be right is passed over."""
    at = 0
    while (at := data.find(b"MSCF\0\0\0\0", at)) >= 0:
        size = struct.unpack_from("<I", data, at + 8)[0] if at + 12 <= len(data) else 0
        if 36 < size <= len(data) - at:
            yield data[at:at + size]
            at += size
        else:
            at += 4


def unpack_cabinet(data, folder):
    os.makedirs(folder)
    with open(folder + ".cab", "wb") as f:
        f.write(data)
    r = subprocess.run(["bsdtar", "-x", "-f", folder + ".cab", "-C", folder, "--no-same-owner"], capture_output=True, text=True)
    if r.returncode:
        raise GpuError("The guest tools on the driver disc could not be unpacked. " + r.stderr.strip()[-200:])


def packages(bundle, work):
    """{file name for tools.c: path} of the 64-bit packages in the bundle. Every one is compared with the checksum in the bundle's own list."""
    with open(bundle, "rb") as f:
        cabs = list(cabinets(f.read()))
    if len(cabs) < 2:
        raise GpuError("The guest tools on the driver disc have another form than expected.")
    unpack_cabinet(cabs[0], work + "/list")
    unpack_cabinet(cabs[1], work + "/files")
    top = ET.parse(work + "/list/0").getroot()
    name = lambda e: e.tag.rpartition("}")[2]
    payloads = {e.get("Id"): e for e in top if name(e) == "Payload"}
    out = {}
    for package in (e for e in top.iter() if name(e) == "MsiPackage"):
        kind = next((KINDS.get(e.get("DisplayName")) for e in package if name(e) == "Provides"), None)
        ref = next((e.get("Id") for e in package if name(e) == "PayloadRef"), None)
        # The 32-bit ones carry the condition "NOT VersionNT64"
        if not kind or ref not in payloads or not package.get("InstallCondition", "").startswith("VersionNT64"):
            continue
        source = payloads[ref].get("SourcePath", "")
        path = f"{work}/files/{source}"
        if not re.fullmatch(r"a\d+", source) or not os.path.isfile(path):
            raise GpuError("The guest tools on the driver disc are incomplete.")
        with open(path, "rb") as f:
            if hashlib.sha1(f.read()).hexdigest().upper() != payloads[ref].get("Hash", "").upper():
                raise GpuError("The guest tools on the driver disc are damaged.")
        out[kind] = path
    if NEEDED - set(out):
        raise GpuError("The guest tools on the driver disc lack " + ", ".join(sorted(NEEDED - set(out))) + ".")
    return out


def swap(new, path):
    """Put the finished folder in the place of the old one. The old one is deleted first and not renamed, because a system that runs from a layered disk,
    such as Ubuntu's live stick, refuses to rename a folder of its lower layer. Whoever asks in between finds no agents, see for_vm(), and does without."""
    shutil.rmtree(path, ignore_errors=True)
    os.replace(new, path)


def make():
    """Make the helper's disc: with the guest tools when virtmenu-drivers is installed, with usbshare when virtmenu-usbshare is, else with the helper
    alone. It is made anew at every update of these packages, so it always has this version's helper. Returns whether the guest tools are on it.

    The plain disc goes in first. Whatever fails after that, the button for the disc works as it did before."""
    target, disc, usbshare = P(HELPER_DISC), drivers.disc(), has_usbshare()
    os.makedirs(os.path.dirname(target), exist_ok=True)
    shutil.copyfile(P(PLAIN), target + ".new")
    os.chmod(target + ".new", 0o644)
    os.replace(target + ".new", target)
    if not disc:
        shutil.rmtree(P(FOLDER), ignore_errors=True)        # they belong to the disc that is gone
    if not disc and not usbshare:
        log("The Deskflow CD has virtual-virtman's helper only. With the package virtmenu-drivers, it has the Windows drivers and agents, too.")
        return False
    os.makedirs(os.path.dirname(P(FOLDER)), exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".tools-", dir=os.path.dirname(P(FOLDER))) as work:
        ready = work + "/tools"
        os.mkdir(ready)
        if disc:
            guest_tools(P(disc), work, ready)
        with open(ready + "/README.txt", "w", encoding="utf-8", newline="\r\n") as f:
            f.write("virtmenu-helper.exe next to this folder installs these packages.\n" +
                    (ABOUT.format(version=drivers.on_disc() or "unknown") if disc else "") + (ABOUT_USBSHARE if usbshare else ""))
        os.chmod(ready, 0o755)
        for file in os.listdir(ready):
            os.chmod(f"{ready}/{file}", 0o644)
        # xorriso adds the folder to a copy of the plain disc
        r = subprocess.run(["xorriso", "-indev", target, "-outdev", work + "/disc.iso", "-joliet", "on", "-map", ready, "/tools",
                            *(["-map", P(USBSHARE), "/tools/usbshare.msi", "-chmod", "0444", "/tools/usbshare.msi", "--"] if usbshare else []), "-commit"],
                           capture_output=True, text=True)
        if r.returncode or not os.path.isfile(work + "/disc.iso"):
            raise GpuError("The Deskflow CD could not be made with these packages. " + r.stderr.strip()[-300:])
        shutil.copyfile(work + "/disc.iso", target + ".new")        # it may be on another disk, so this is no simple renaming
        os.chmod(target + ".new", 0o644)
        os.replace(target + ".new", target)
        if disc:
            swap(ready, P(FOLDER))
    log("The Deskflow CD is ready, with virtual-virtman's helper" + (", the Windows drivers, the guest agent, the SPICE tools" if disc else "") +
        (" and usbshare for Windows." if usbshare else "."))
    return bool(disc)


def guest_tools(disc, work, ready):
    """Take Red Hat's packages out of the driver disc and put them into the folder ready. work: a folder for what is only needed meanwhile."""
    r = subprocess.run(["bsdtar", "-x", "-f", disc, "-C", work, "--no-same-owner", BUNDLE, "virtio-win_license.txt"], capture_output=True, text=True)
    if not os.path.isfile(f"{work}/{BUNDLE}"):
        raise GpuError("The driver disc has no guest tools. " + r.stderr.strip()[-200:])
    for file, path in packages(f"{work}/{BUNDLE}", work).items():
        shutil.move(path, f"{ready}/{file}")
    if os.path.isfile(work + "/virtio-win_license.txt"):
        shutil.move(work + "/virtio-win_license.txt", ready + "/LICENSE.txt")


def has_usbshare():
    """Whether the package with usbshare for Windows is installed here."""
    return os.path.isfile(P(USBSHARE))


def copy_for_pc(path):
    """Copy the disc for a real computer with Windows, which opens such a file with a double click. The new file is complete or not there at all."""
    try:
        shutil.copyfile(P(HELPER_DISC), path + ".part")
        os.replace(path + ".part", path)
    except OSError as e:
        try:
            os.unlink(path + ".part")
        except OSError:
            pass
        raise GpuError(f"The file could not be saved: {e.strerror or e}") from e


def on_disc():
    """Whether the helper's disc has the guest tools, for the texts of the window."""
    return os.path.isfile(P(f"{FOLDER}/drivers.msi"))


def for_vm(running):
    """{name in the VM: file here} of the agents that go in together with the drivers. running: the files go in through the VM's guest agent, so it
    has that one, and to replace it now would cut the line that this very work uses."""
    names = ["spice.msi"] + ([] if running else ["agent.msi"])
    return {f"tools/{n}": f"{FOLDER}/{n}" for n in names if os.path.isfile(P(f"{FOLDER}/{n}"))}


ABOUT = """
From Red Hat's virtio-win-guest-tools {version}, unchanged:

drivers.msi   VirtIO drivers            https://github.com/virtio-win/kvm-guest-drivers-windows      BSD, see LICENSE.txt
agent.msi     QEMU guest agent          https://gitlab.com/qemu-project/qemu                         GPL 2
spice.msi     SPICE agent               https://gitlab.freedesktop.org/spice/win32/vd_agent          GPL 2 or later
display.msi   QXL display driver        https://gitlab.freedesktop.org/spice/win32/qxl-wddm-dod      Apache 2.0

Fedora's source packages for this version: https://fedorapeople.org/groups/virt/virtio-win/direct-downloads/archive-virtio/
"""

ABOUT_USBSHARE = """
usbshare.msi  USB Device Share (usbshare), MIT. Its folder in Windows has THIRD-PARTY.txt with the parts by others, among them
              the USB driver usbip-win2 0.9.8.1, GPL 3: https://github.com/vadimgrn/usbip-win2/tree/v.0.9.8.1
"""
