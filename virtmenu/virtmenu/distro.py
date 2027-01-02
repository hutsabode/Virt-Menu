"""What differs between the Linux systems that virtual-virtman runs on.

virtual-virtman began on Ubuntu, and everything that Ubuntu does in its own way was written straight into the program. Fedora and openSUSE have the same parts, but
other names for the packages, another account for QEMU, and other tools for the startup image, the kernel options and the firewall. All of that is here, so the
rest of the program asks "do this" and never "which system is this".

The one rule: on Ubuntu and its relatives, everything here does exactly what the program did before this file was there.

The files that virtual-virtman writes are the same everywhere, also the one with the kernel options. So the preview, "Undo passthrough" and a person's own edits work the
same on each system. Only what happens with that file afterwards differs, see set_options().
"""
import functools
import glob
import json
import os
import pwd
import re

RECORD = "/etc/virtmenu/kernel-options.json"    # the options that virtual-virtman itself put into the boot entries: those and no others may it take out again
CMDLINE = "/etc/kernel/cmdline"                 # what new kernels start with, where boot entries are single files (Fedora, and openSUSE with sdbootutil)


def _release():
    """What the system says about itself: {"ID": "fedora", …}."""
    from .gpu import read                       # gpu.py needs this file, so it can only be asked for once both are there
    return dict((k, v.strip("\"'")) for k, _, v in (line.partition("=") for line in read("/etc/os-release").splitlines()) if k)


def family():
    """"debian", "fedora" or "suse". What names none of them is treated like Ubuntu, as before."""
    now = _release()
    names = f"{now.get('ID', '')} {now.get('ID_LIKE', '')}".split()
    # openSUSE says "opensuse suse", RHEL's relatives say "rhel centos fedora"
    return ("suse" if any("suse" in n for n in names) else
            "fedora" if {"fedora", "rhel", "centos"} & set(names) else "debian")


def _host():
    """The name of this computer's system in the texts of the program, such as "Ubuntu keeps this card"."""
    try:
        with open("/etc/os-release", encoding="utf-8", errors="replace") as f:
            name = re.search(r'^NAME="?([^"\n]+)', f.read(), re.M)
    except OSError:
        name = None
    # "Fedora Linux" and "openSUSE Tumbleweed" are long for a sentence. "Linux Mint" would mean nothing without its second word.
    return re.sub(r"^(Fedora|openSUSE|Debian|Rocky|Red Hat).*", r"\1", name[1].strip()) if name else "Ubuntu"


HOST = os.environ.get("VIRTMENU_HOST") or _host()       # tests set it, so that they read the same on every system


# ---------------------------------------------------------------- packages

# Ubuntu's name for a package: (Fedora's, openSUSE's). What is not here has the same name everywhere.
PACKAGES = {
    "ovmf": ("edk2-ovmf", "qemu-ovmf-x86_64"),
    "freerdp3-x11": ("freerdp", "freerdp"),
    "qemu-system-gui": ("qemu-audio-pipewire qemu-audio-jack", "qemu-audio-pipewire qemu-audio-jack"),
    "tigervnc-standalone-server": ("tigervnc-x11-server", "xorg-x11-Xvnc"),
    "llama.cpp-tools": ("llama-cpp", "llamacpp"),
    "gir1.2-gstreamer-1.0": ("gstreamer1", "typelib-1_0-Gst-1_0"),
    "gstreamer1.0-plugins-base": ("gstreamer1-plugins-base", "gstreamer-plugins-base"),
    "gstreamer1.0-pipewire": ("pipewire-gstreamer", "gstreamer-plugin-pipewire"),
    "python3-websocket": ("python3-websocket-client", "python3-websocket-client"),
    "dosbox": ("dosbox-staging", "dosbox"),
    "xvfb": ("xorg-x11-server-Xvfb", "xorg-x11-server-Xvfb"),
    "pipewire-jack": ("pipewire-jack-audio-connection-kit", "pipewire-libjack-0_3"),
}


def package(name):
    """This system's name for one of Ubuntu's packages. It can be two packages with a space between them."""
    way = family()
    return name if way == "debian" else PACKAGES.get(name, (name, name))[way == "suse"]


def how_to_install(*names):
    """The command that a person types to install them."""
    return f"sudo {dict(debian='apt', fedora='dnf', suse='zypper')[family()]} install {' '.join(package(x) for x in names)}"


def install_command(name):
    """The same for root, without questions."""
    return {"debian": ["apt-get", "install", "-y", "-q"], "fedora": ["dnf", "install", "-y", "-q"],
            "suse": ["zypper", "--non-interactive", "install"]}[family()] + package(name).split()


def versions_command():
    """Lists the versions of what matters, for the debug report. What is not installed is only named."""
    if family() == "debian":
        return ["dpkg-query", "-W", "virtual-virtman", "libvirt-daemon-system", "qemu-system-x86", "ovmf", "libguestfs0t64", "python3-opengl", "libgtk-3-0t64",
                "freerdp3-x11", "mesa-libgallium", "linux-image-generic"]
    return ["rpm", "-q", "virtual-virtman", "virtmenu-drivers", "libvirt-daemon-driver-qemu", "qemu-system-x86-core", "qemu-x86", "edk2-ovmf", "qemu-ovmf-x86_64", "libguestfs", "gtk3",
            "freerdp", "mesa-dri-drivers", "Mesa", "selinux-policy-targeted", "dracut", "kernel", "kernel-default"]


# ---------------------------------------------------------------- QEMU

@functools.lru_cache(1)
def vm_user():
    """The account that VMs run under. Ubuntu calls it libvirt-qemu, the others qemu. The one that is really here counts, not the name of the system."""
    for name in ("libvirt-qemu", "qemu"):
        try:
            return pwd.getpwnam(name).pw_name
        except KeyError:
            pass
    return "libvirt-qemu"


# libvirt's settings with the hooks, and its log with the boot messages of the VMs
LIBVIRT_FOLDERS = ("/etc/libvirt", "/var/log/libvirt")


def open_folders():
    """Root, not on Ubuntu: let the group libvirt pass these two folders. Fedora lets only root in, and then the window could neither see the hooks nor the boot
    messages. Passing is all that it allows: what lies inside keeps its own rights, and the group may already do everything with the VMs.
    libvirt's updates close the folders again, so the hook does this at every start of a VM."""
    from . import gpu
    if family() == "debian":
        return
    for folder in LIBVIRT_FOLDERS:
        if os.path.isdir(gpu.P(folder)):
            code, out = gpu.run("setfacl", "-m", "g:libvirt:x", gpu.P(folder))
            if code:
                gpu.log(f"The group libvirt may not pass {folder}: {out}")


SELINUX_RULE = "/usr/share/virtmenu/virtmenu.cil"


def hooks_blocked():
    """Whether SELinux keeps libvirt from running hooks. The package brings a rule that allows it, and loads it
    where it is needed at the installation. The system can have become stricter since.

    The kernel is asked, because it knows all rules and also whether it only watches the service instead of holding it back, as Fedora 45 does."""
    from . import gpu
    if gpu.read("/sys/fs/selinux/enforce") != "1":
        return False
    try:
        with open(gpu.P("/sys/fs/selinux/class/file/index"), encoding="ascii") as f:
            kind = int(f.read())
        with open(gpu.P("/sys/fs/selinux/class/file/perms/execute"), encoding="ascii") as f:
            execute = 1 << int(f.read()) - 1    # the kernel counts permissions from 1
        with open(gpu.P("/sys/fs/selinux/access"), "r+b", buffering=0) as f:
            f.write(f"system_u:system_r:virtqemud_t:s0 system_u:object_r:virt_hook_t:s0 {kind}".encode())
            answer = f.read(4096).split()
        allowed, flags = int(answer[0], 16), int(answer[5], 16)
    except (OSError, ValueError, IndexError):   # not allowed to ask, or a system without these names. Then nothing is known, and nothing is claimed
        return False
    return not allowed & execute and not flags & 1                              # 1: only watched


def keyboard():
    """(layout, variant) of this computer's keyboard, "" for what is not known."""
    from .gpu import read
    text = read("/etc/default/keyboard")        # Ubuntu
    found = [re.search(rf'^XKB{x}="?([\w,]*)"?', text, re.M) for x in ("LAYOUT", "VARIANT")]
    if not found[0]:                            # Fedora and openSUSE write it for X11, also when the desktop is Wayland
        text = read("/etc/X11/xorg.conf.d/00-keyboard.conf")
        found = [re.search(rf'^\s*Option\s+"Xkb{x}"\s+"([\w,]*)"', text, re.M) for x in ("Layout", "Variant")]
    return tuple(m[1] if m else "" for m in found)


# ---------------------------------------------------------------- the startup image

def image_of(kernel):
    """Where the startup image of this kernel lies. Fedora calls it initramfs, the others initrd."""
    return {"debian": f"/boot/initrd.img-{kernel}", "fedora": f"/boot/initramfs-{kernel}.img", "suse": f"/boot/initrd-{kernel}"}[family()]


def kernels():
    """The kernels that this computer can start. Fedora also keeps a rescue kernel, whose image has every driver and none of the settings, on purpose."""
    from .gpu import P
    return [k for f in sorted(glob.glob(P("/boot/vmlinuz-*"))) if not (k := os.path.basename(f)[len("vmlinuz-"):]).startswith("0-rescue")]


def image_command(kernel, new=False):
    """The command that makes the startup image of one kernel. new: it has none yet."""
    if family() == "debian":
        return ["update-initramfs", "-c" if new else "-u", "-k", kernel]
    # sdbootutil keeps the images on the EFI partition, under names of its own, so it has to make them
    return ["sdbootutil", "--no-reuse-initrd", "add-kernel", kernel] if _sdboot() else ["dracut", "--force", image_of(kernel), kernel]


def images_command():
    """The command that makes the startup images of all kernels."""
    return (["update-initramfs", "-u", "-k", "all"] if family() == "debian" else
            ["sdbootutil", "--no-reuse-initrd", "add-all-kernels"] if _sdboot() else ["dracut", "--force", "--regenerate-all"])


IMAGE_TOOL = {"debian": "update-initramfs -u", "fedora": "dracut --force", "suse": "dracut --force"}
OPTIONS_TOOL = {"debian": "update-grub", "fedora": "grubby", "suse": "virtual-virtman"}


def _sdboot():
    """Whether openSUSE's sdbootutil looks after the boot entries, as in new installations of Tumbleweed. There is no grub2-mkconfig then."""
    from .gpu import P
    return family() == "suse" and os.path.exists(P("/usr/bin/sdbootutil")) and os.path.exists(P(CMDLINE))


def fixed():
    """Why the startup of this computer cannot be changed in the usual way, or "". Fedora's Silverblue and its relatives come as one finished image."""
    from .gpu import P
    return ("This is one of the editions of Fedora whose system is a finished image, such as Silverblue. virtual-virtman cannot change their startup yet. Fedora Workstation works."
            if os.path.exists(P("/run/ostree-booted")) else "")


# ---------------------------------------------------------------- the kernel options

def _ours():
    """The options that virtual-virtman put into the boot entries and that are still its own."""
    from .gpu import read
    try:
        return [str(o) for o in json.loads(read(RECORD) or "[]")]
    except ValueError:
        return []


def base_options():
    """What the kernel gets without virtual-virtman: the options of the boot entries, less our own."""
    from .gpu import read
    line = read(CMDLINE) or re.sub(r"^BOOT_IMAGE=\S+\s*", "", read("/proc/cmdline"))
    return [o for o in line.split() if o not in _ours()]


def set_options(wanted):
    """Root, not on Ubuntu: give these options to the kernel, in place of those that virtual-virtman gave it before. wanted: a list, empty to take them all out.

    Fedora and openSUSE don't read /etc/default/grub.d, where Ubuntu picks up our file by itself. There, each kernel has a boot entry with its options in it.
    virtual-virtman notes which options it added. One that the person had set before stays when the passthrough is undone."""
    from . import gpu
    there, before = base_options(), _ours()
    new = [o for o in dict.fromkeys(wanted) if o not in there]
    gone = [o for o in before if o not in new]
    fresh = [o for o in new if o not in before]
    if not gone and not fresh:
        return
    if family() == "fedora":
        # ALL means the entries that are there, and /etc/kernel/cmdline and /etc/default/grub for the kernels that come later
        steps = [["grubby", "--update-kernel=ALL", *([f"--remove-args={' '.join(gone)}"] if gone else []), *([f"--args={' '.join(fresh)}"] if fresh else [])]]
    elif _sdboot():
        gpu.write(CMDLINE, " ".join([*there, *new]) + "\n", 0o644)
        steps = [["sdbootutil", "update-all-entries"]]
    else:                                       # openSUSE Leap, and older installations of Tumbleweed
        text = gpu.read("/etc/default/grub")
        line = re.search(r'^GRUB_CMDLINE_LINUX_DEFAULT="(.*)"\s*$', text, re.M)
        if not line:
            raise gpu.GpuError("/etc/default/grub has no line GRUB_CMDLINE_LINUX_DEFAULT=\"…\", so the kernel options could not be written.")
        kept = [o for o in line[1].split() if o not in before]
        gpu.write("/etc/default/grub", text[:line.start(1)] + " ".join([*kept, *new]) + text[line.end(1):] + "\n", 0o644)
        steps = [["grub2-mkconfig", "-o", "/boot/grub2/grub.cfg"]]
    for step in steps:
        code, out = gpu.run(*step, timeout=300)
        if code:
            raise gpu.GpuError(f"The boot menu could not be updated:\n{out[-1500:]}")
    if new:
        gpu.write(RECORD, json.dumps(new) + "\n", 0o644)
    elif os.path.exists(gpu.P(RECORD)):
        os.unlink(gpu.P(RECORD))


# ---------------------------------------------------------------- the firewall

def firewalld():
    """Whether firewalld runs, the firewall of Fedora and openSUSE. Ubuntu has ufw, and firewalld only when somebody installed it."""
    from .gpu import run
    return run("firewall-cmd", "--state")[1].strip() == "running"


def firewall_rule(on, port, source, zone="", proto="tcp"):
    """Root: let a port through firewalld, or close it again, for one network. port: "24800" or "47800-48055". zone: "" for the usual one.
    It counts at once and also after the next start. firewalld keeps the two apart, so it has to be told twice. Returns what went wrong, or ""."""
    from .gpu import run
    rule = f'rule family="ipv4" source address="{source}" port port="{port}" protocol="{proto}" accept'
    wrong = ""
    for kept in ([], ["--permanent"]):
        code, out = run("firewall-cmd", *kept, *([f"--zone={zone}"] if zone else []), f"--{'add' if on else 'remove'}-rich-rule={rule}")
        if code and on:                         # a rule that is gone already is no fault
            wrong = out
    return wrong
