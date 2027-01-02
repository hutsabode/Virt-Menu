#!/usr/bin/env python3
"""Sets the hand-made settings for graphics card passthrough aside, and puts them back.

  python3 clean-start.py              only looks, and shows what it found
  sudo python3 clean-start.py aside   keeps copies of everything, then takes the settings away
  sudo python3 clean-start.py back    puts everything back as it was before "aside"

Nothing is written before you type yes. The copies are in /var/lib/clean-start, together with this program.
"""
import difflib
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

ROOT = os.environ.get("CLEAN_START_ROOT", "").rstrip("/")       # tests point this at a copy of a computer
STORE = "/var/lib/clean-start"
TOOL = "/usr/sbin/virtmenu-gpu"
NET = "virtmenu-picture"
# what virtual-virtman itself may write
OURS = ["/etc/udev/rules.d/10-virtmenu-vfio.rules", "/etc/dracut.conf.d/90-virtmenu-vfio.conf", "/etc/initramfs-tools/hooks/virtmenu-vfio",
        "/etc/default/grub.d/90-virtmenu.cfg", "/etc/modprobe.d/virtmenu-awake.conf", "/etc/virtmenu/plans.json", "/etc/virtmenu/reserved.json"]
KEEP = OURS + ["/etc/libvirt/hooks/qemu.d/virtmenu"]
WORDS = re.compile(r"(?:amd_iommu|intel_iommu|iommu|vfio[-_]pci\.\w+|vfio_iommu_type1\.\w+|pcie_acs_override|rd\.driver\.pre)=\S+|video=efifb:off")
HANDS_OVER = re.compile(r"nodedev-(?:detach|reattach)|driver_override|vfio|vtconsole|modprobe\s+-r|/unbind|/bind\b|(?:stop|start)\s+(?:gdm|display-manager)")
BOOT = ("/etc/modprobe.d/", "/etc/modules", "/etc/initramfs-tools/", "/etc/dracut.conf.d/", "/etc/udev/rules.d/", "/etc/driverctl.d/")


class Stop(Exception):
    """Something that the person has to know. Nothing more is done."""


def P(path):
    return ROOT + path


def text(path):
    try:
        with open(P(path), encoding="utf-8", errors="surrogateescape") as f:
            return f.read()
    except OSError:
        return None


def files(*patterns):
    found = [f for p in patterns for f in sorted(glob.glob(P(p), recursive=True))]
    return [f[len(ROOT):] for f in dict.fromkeys(found) if os.path.isfile(f) and not os.path.islink(f)]


def run(*cmd, data=None):
    try:
        r = subprocess.run(cmd, input=data, capture_output=True, text=True, timeout=1800, env={**os.environ, "LC_ALL": "C.UTF-8"})
    except FileNotFoundError:
        return 127, f"{cmd[0]} is not installed."
    except subprocess.TimeoutExpired:
        return 124, f"{cmd[0]} did not finish."
    return r.returncode, r.stdout + (r.stderr if r.returncode else "")


def virsh(*args):
    return run("virsh", "-c", "qemu:///system", *args)


# ------------------------------------------------------------------ looking

def without_lines(old, pattern):
    """The text without the lines that match and are not comments. None if nothing that counts is left."""
    if not any(re.search(pattern, x) for x in old.splitlines() if not x.lstrip().startswith("#")):
        return old
    left = [x for x in old.splitlines(True) if x.lstrip().startswith("#") or not re.search(pattern, x)]
    return "".join(left) if any(x.strip() and not x.lstrip().startswith("#") for x in left) else None


def without_words(old):
    """A GRUB settings file without the kernel options for passthrough. The other options stay."""
    def line(m):
        kept = " ".join(w for w in m[3].split(" ") if not WORDS.fullmatch(w))
        return m[1] + m[2] + kept + m[2]
    return re.sub(r"""(?m)^([ \t]*GRUB_CMDLINE_LINUX(?:_DEFAULT)?\+?=)(["'])(.*?)\2""", line, old)


def hand_made():
    """{path: what the file should say without the settings for passthrough, or None to take it away}"""
    out = {}
    for f in files("/etc/default/grub", "/etc/default/grub.d/*.cfg"):
        out[f] = without_words(text(f))
    for f in files("/etc/modprobe.d/*.conf", "/etc/dracut.conf", "/etc/dracut.conf.d/*.conf"):
        out[f] = without_lines(text(f), r"vfio")
    for f in files("/etc/modules", "/etc/modules-load.d/*.conf", "/etc/initramfs-tools/modules"):
        new = without_lines(text(f), r"vfio")
        out[f] = "".join(x for x in text(f).splitlines(True) if x.lstrip().startswith("#")) if new is None else new      # these files belong to Ubuntu, so they stay
    for f in files("/etc/driverctl.d/pci-*"):
        if text(f).strip() == "vfio-pci":
            out[f] = None
    for f in files("/etc/initramfs-tools/scripts/**/*", "/etc/initramfs-tools/hooks/*", "/etc/udev/rules.d/*.rules"):
        if re.search(r"(?m)^\s*[^#\s].*(vfio|driver_override)", text(f)):
            out[f] = None
    for f in files("/etc/libvirt/hooks/qemu", "/etc/libvirt/hooks/qemu.d/**/*"):
        if HANDS_OVER.search(text(f)):
            out[f] = None
    return {f: new for f, new in out.items() if f not in KEEP and new != text(f)}


def left_alone():
    """Things that may have to do with passthrough, and that stay."""
    out = []
    for f in files("/etc/modprobe.d/*.conf"):
        out += [f"{f}: {x.strip()}" for x in text(f).splitlines() if re.match(r"\s*blacklist\s+(nouveau|nvidia|amdgpu|radeon|i915|xe)\b", x)]
    for f in files("/etc/systemd/system/*.service"):
        if re.search(r"vfio|driver_override", text(f)):
            out.append(f"{f}: a service that has to do with vfio")
    for f in files("/etc/driverctl.d/pci-*"):
        if text(f).strip() != "vfio-pci":
            out.append(f"{f}: {text(f).strip()}")
    return out


def cards():
    """Every graphics card and its sound part with the driver they have now. This does not wake a sleeping card."""
    out = []
    for d in sorted(glob.glob(P("/sys/bus/pci/devices/*"))):
        def of(name):
            return (text(f"{d[len(ROOT):]}/{name}") or "").strip().replace("0x", "")
        if of("class")[:2] == "03" or of("class")[:4] == "0403":
            link = os.path.join(d, "driver")
            out.append(f"{os.path.basename(d)}  {of('vendor')}:{of('device')}  {'graphics' if of('class')[:2] == '03' else 'sound':<9} "
                       f"driver {os.path.basename(os.path.realpath(link)) if os.path.exists(link) else 'none'}")
    return out


def virt_menu():
    """Whether virtual-virtman has a setup of its own."""
    return bool(json.loads(text("/etc/virtmenu/plans.json") or "{}")) or text("/etc/virtmenu/reserved.json") is not None


def look():
    print("Graphics cards and their sound now:")
    print("\n".join("  " + x for x in cards()) or "  none")
    print("\nKernel options for passthrough in use:\n  " + (" ".join(w for w in (text("/proc/cmdline") or "").split() if WORDS.fullmatch(w)) or "none"))
    found = hand_made()
    print("\nHand-made settings:")
    for f, new in found.items():
        print(f"  {f}: " + ("the whole file" if new is None else "some lines"))
    print("" if found else "  none")
    if virt_menu():
        print("virtual-virtman's own setup is there too. \"aside\" undoes it with virtual-virtman's own Undo.\n")
    stay = left_alone()
    if stay:
        print("These stay as they are:\n" + "\n".join("  " + x for x in stay) + "\n")
    return found


def show(changes):
    for f, new in changes.items():
        old = text(f)
        print(f"\n--- {f}" + ("  (this file goes away)" if new is None else "  (new)" if old is None else ""))
        lines = list(difflib.unified_diff((old or "").splitlines(), (new or "").splitlines(), lineterm="", n=1))[2:]
        print("\n".join("    " + x for x in lines if not x.startswith("@@")))


def agreed(question):
    try:
        return input(question + " Type yes: ").strip().lower() == "yes"
    except EOFError:
        return False


# ------------------------------------------------------------------ copies

def running():
    code, out = virsh("list", "--name")
    if code:
        raise Stop("The list of VMs cannot be read:\n" + out)
    return out.split("\n")


def no_vm_runs():
    names = [n for n in running() if n.strip()]
    if names:
        raise Stop(f"Shut down {', '.join(names)} first, then start this again. Nothing was changed.")


def save(path, data, mode=0o600):
    """Write a file so that it is either complete or not there."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".new", "w", encoding="utf-8", errors="surrogateescape") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(path + ".new", mode)
    os.replace(path + ".new", path)
    with open(path, encoding="utf-8", errors="surrogateescape") as f:
        if f.read() != data:
            raise Stop(f"{path} does not read back as it was written. The disk may have a fault.")


def record(path):
    if text(path) is None:
        return None
    s = os.stat(P(path))
    return dict(text=text(path), mode=s.st_mode & 0o7777, uid=s.st_uid, gid=s.st_gid)


def copies(kind, paths):
    """Keep the present state of these files, of the VMs with passed-through hardware, and of the private network."""
    paths = dict.fromkeys([*paths, *OURS, *files("/etc/virtmenu/**/*")])
    state = dict(kind=kind, made=time.strftime("%Y-%m-%d %H:%M:%S"), files={p: record(p) for p in paths}, vms={}, net=None, menu=virt_menu())
    _code, names = virsh("list", "--all", "--name")
    for name in filter(None, (n.strip() for n in names.split("\n"))):
        code, xml = virsh("dumpxml", "--inactive", "--security-info", name)
        if not code and ("<hostdev" in xml or NET in xml or "virtmenu" in xml):
            state["vms"][ET.fromstring(xml).findtext("uuid")] = dict(name=name, xml=xml)
    code, xml = virsh("net-dumpxml", "--inactive", NET)
    if not code:
        state["net"] = xml
    folder = f"{STORE}/{time.strftime('%Y%m%d-%H%M%S')}-{kind}"
    while os.path.exists(P(folder)):
        folder += "x"
    os.makedirs(P(folder))
    os.chmod(P(STORE), 0o700)
    write_state(folder, state)
    for v in state["vms"].values():             # to read and to use by hand; the state has them as well
        save(P(f"{folder}/{v['name'].replace('/', '_')}.xml"), v["xml"])
    if os.path.realpath(__file__) != os.path.realpath(P(STORE) + "/clean-start.py"):
        shutil.copy(os.path.abspath(__file__), P(STORE) + "/clean-start.py")
    return folder, state


def write_state(folder, state):
    save(P(folder) + "/state.json", json.dumps(state, indent=1) + "\n")


def newest():
    found = sorted(glob.glob(P(STORE) + "/*-aside*/state.json"))
    if not found:
        raise Stop("Nothing was set aside yet.")
    with open(found[-1], encoding="utf-8") as f:
        return json.load(f)


# ------------------------------------------------------------------ changing

def put(changes):
    """changes: {path: record or None}. Returns what was there before."""
    before = {}
    for path, new in changes.items():
        before[path] = record(path)
        if new is None:
            if before[path] is not None:
                os.unlink(P(path))
            continue
        save(P(path), new["text"], new["mode"])
        os.chown(P(path), new["uid"], new["gid"])
    return before


def differs(changes):
    return {p: new for p, new in changes.items() if record(p) != new}


def rebuild(paths):
    if any(p.startswith(BOOT) or p == "/etc/dracut.conf" for p in paths):
        print("Making the startup images again. This can take a few minutes. Do not switch the computer off.", flush=True)
        code, out = run("update-initramfs", "-u", "-k", "all")
        if code:
            raise Stop("The startup images could not be made:\n" + out[-1500:])
        for image in files("/boot/initrd.img-*"):
            code, out = run("lsinitrd" if os.path.exists("/usr/bin/lsinitrd") else "lsinitramfs", image)
            if code:
                raise Stop(f"{image} cannot be read back:\n" + out[-500:])
    if any(p.startswith("/etc/default/grub") for p in paths):
        print("Updating the boot menu.", flush=True)
        code, out = run("update-grub")
        if code:
            raise Stop("The boot menu could not be updated:\n" + out[-1500:])


def carefully(changes):
    """Make the changes, or none of them."""
    before = put(changes)
    try:
        rebuild(changes)
    except (Stop, OSError, KeyboardInterrupt) as e:
        print(f"\n{e or 'Interrupted.'}\nPutting the files back.", flush=True)
        put(before)
        try:
            rebuild(changes)
        except Stop as again:
            raise Stop(f"The files are as they were before this step, but this went wrong again:\n{again}\n"
                       "Do not restart the computer yet. Send me what is written above.") from e
        raise Stop("The files are as they were before this step. Send me what is written above.") from e


def aside():
    no_vm_runs()
    found = look()
    menu = virt_menu()
    awake = OURS[4] if text(OURS[4]) is not None else None
    if not found and not menu and not awake:
        print("There is nothing to set aside.")
        return
    show(found)
    print()
    if not agreed("Keep copies, then take these settings away?" + (" virtual-virtman's own setup is undone first." if menu else "")):
        print("Nothing was changed.")
        return
    folder, state = copies("aside", found)
    print(f"\nThe copies are in {folder}.", flush=True)
    if menu:
        print("virtual-virtman undoes its own setup.", flush=True)
        code, out = run(TOOL, "undo", "all")
        if code:
            raise Stop("virtual-virtman could not undo its setup, so the hand-made settings are still there:\n" + out[-1500:])
        found = hand_made()                     # Undo may bring back files that virtual-virtman had put away
        fresh = [p for p in found if p not in state["files"]]
        if fresh:
            state["files"].update(dict.fromkeys(fresh))
            write_state(folder, state)
            save(P(folder) + "/came-back-with-undo.json", json.dumps({p: record(p) for p in fresh}, indent=1) + "\n")
    changes = {f: None if new is None else {**record(f), "text": new} for f, new in found.items()}
    if awake:
        changes[awake] = None
    carefully(changes)
    print("\nDone. The settings are away from the next start on. Do not start a VM with a graphics card before that.\n"
          f"This puts everything back:\n\n  sudo python3 {STORE}/clean-start.py back\n")


def back():
    no_vm_runs()
    state = newest()
    print(f"This goes back to how it was on {state['made']}.")
    here = os.path.exists(TOOL)
    changes = differs(state["files"])
    vms = {}
    if here:
        for uuid, v in state["vms"].items():
            code, now = virsh("dumpxml", "--inactive", "--security-info", uuid)
            if code or now != v["xml"]:
                vms[uuid] = v
    else:
        changes = {p: r for p, r in changes.items() if p not in OURS and not p.startswith("/etc/virtmenu/")}
        if state["menu"]:
            print("virtual-virtman is not installed, so only the hand-made settings come back. With virtual-virtman installed, its own setup comes back too.")
    if not changes and not vms:
        print("Everything is already as it was.")
        return
    show({p: r and r["text"] for p, r in changes.items() if not p.startswith("/etc/virtmenu/")})
    if vms:
        print("\nThe definitions of these VMs come back, too: " + ", ".join(v["name"] for v in vms.values()))
    print()
    if not agreed("Put it back?"):
        print("Nothing was changed.")
        return
    folder, _state = copies("before-back", state["files"])
    print(f"\nHow it is now was kept in {folder}.", flush=True)
    carefully(changes)
    trouble = []
    if here and state["net"]:
        if virsh("net-info", NET)[0]:
            net_file = P(folder) + "/network.xml"
            save(net_file, state["net"])
            code, out = virsh("net-define", net_file)
            trouble += [out] if code else []
        virsh("net-autostart", NET)
        virsh("net-start", NET)
        run("python3", "-c", "import sys; sys.path.insert(0, '/usr/lib/virtmenu'); from virtmenu import gpu; gpu.link_firewall(True)")
    for v in vms.values():
        file = P(folder) + "/put-back.xml"
        save(file, v["xml"])
        code, out = virsh("define", file)
        os.unlink(file)
        trouble += [f"{v['name']}: {out}"] if code else []
    if trouble:
        raise Stop("The settings are back, but this did not work:\n" + "\n".join(trouble))
    print("\nDone. Everything is as it was. Restart the computer to use it.")


def main(argv):
    what = argv[0] if argv else "look"
    if what not in ("look", "aside", "back") or len(argv) > 1:
        print(__doc__)
        return 2
    try:
        if what == "look":
            show(look())
            return 0
        if os.geteuid() != 0:
            raise Stop(f"Start it with sudo:  sudo python3 {sys.argv[0]} {what}")
        os.umask(0o022)
        aside() if what == "aside" else back()
    except (Stop, OSError, ET.ParseError) as e:
        print(f"\n{e}")
        return 1
    except KeyboardInterrupt:
        print("\nStopped.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
