"""How a VM's sound reaches this computer: PipeWire, JACK or SPICE. Finds out what works here by trying it.

VMs of the system connection run under an account of their own, which may not reach the sound of the person at the desk.
So when such a VM starts, virtmenu-gpu's hook puts the one socket of that person's PipeWire where QEMU may open it.
"""
import ctypes
import glob
import logging
import os
import pwd
import re
import stat
import subprocess
import time
import uuid as uuids
import xml.etree.ElementTree as ET

from . import distro
from .distro import HOST
from .gpu import P, GpuError, log

LOG = logging.getLogger("virtmenu")
FOLDER = "/run/virtmenu/sound"
MODULES = "/usr/lib*/{}qemu/audio-{}.so"           # Ubuntu has one more folder in between
# Fedora's and openSUSE's packages bring this very file themselves
LIBS = "/usr/lib/x86_64-linux-gnu" if os.path.isdir("/usr/lib/x86_64-linux-gnu") or not os.path.isdir("/usr/lib64/pipewire-0.3") else "/usr/lib64"
LD_CONF = f"/etc/ld.so.conf.d/pipewire-jack-{'x86_64' if LIBS == '/usr/lib64' else 'x86_64-linux-gnu'}.conf"
LD_TEXT = f"{LIBS}/pipewire-0.3/jack/\n"
QEMU = "{http://libvirt.org/schemas/domain/qemu/1.0}"
ENV = {"PIPEWIRE_RUNTIME_DIR", "PIPEWIRE_LATENCY"}
ASK = re.compile(r"\bpipewire\b|\bjack\b|\bich9\b|\b(sound|audio|music)\b.{0,60}\b(lag|delay|latency|crackl\w*|choppy|stutter\w*|best|setting|settings|work|works|card|choose)\b"
                 r"|\b(lag|delay|latency|crackl\w*|best|which|low.?latency)\b.{0,40}\b(sound|audio|music)\b", re.I)
KNOWN = ("For a VM's sound with little delay, give it a sound card of the model ICH9 and let the sound go to PipeWire or JACK instead of SPICE. This works for Linux VMs and also for Windows, "
         "with the ordinary ICH9 card and no extra driver. JACK is for music programs. Both are chosen in virtual-virtman: select the VM, then Hardware, and its sound card. "
         "On Ubuntu 26.04 a low-latency kernel is not needed for this, but it does no harm. The setup is in use on a real computer with Ubuntu 26.04. "
         "A VM inside a VM works the same way: the outer VM needs an ICH9 sound card, and PipeWire inside the outer VM takes the inner VM's sound. virtual-virtman inside the outer VM checks that "
         "under Check this computer, and can shorten the delay there.")
NAMES = {"pipewire": "PipeWire", "jack": "JACK", "spice": "SPICE", "none": "No sound"}
WHAT = {"pipewire": f"Goes straight to {HOST}'s sound system. Little delay, and it plays without an open window.",
        "jack": "For music programs. The VM shows up as a JACK client that you can connect to others, for example in qpwgraph.",
        "spice": "Travels with SPICE's screen. More lag, and it plays only while the VM's screen is open in virtual-virtman.",
        "none": "Nothing of the VM is heard here. A graphics card or USB headset that belongs to the VM keeps its own sound."}
BY_LAG = ("pipewire", "jack", "spice")
# How QEMU hands a VM's sound to PipeWire. Until 1.30.1 virtual-virtman wrote a "latency" of 10000 and turned QEMU's mixer off, and Windows VMs crackled.
# latency is the sound that QEMU keeps in reserve, in millionths of a second. QEMU tops it up on a timer, every 10000, so a reserve of 10000 is empty
# just when the next sound is due: in a test VM with Ubuntu 26.04's QEMU 10.2 and PipeWire 1.6 a steady tone broke about 90 times a second. 20000 was
# clean there, but with the mixer off it still rattled on a real computer with Windows 11. The two values below cured that, together. 46440 is also what
# QEMU uses by itself, and a tone took no longer to go in and come back out with it than with 30000.
MIXER, RESERVE = "yes", 46440


# ------------------------------------------------------------- the definition

def current(root):
    found = root.find("devices/audio")
    if found is not None:
        return found.get("type") if found.get("type") in NAMES else "other"
    return "spice" if any(g.get("type") == "spice" for g in root.findall("devices/graphics")) else "none"


def change(root, kind, uid=None):
    """Send the sound of a VM another way."""
    devices, name = root.find("devices"), root.findtext("name")
    for d in devices.findall("audio"):
        devices.remove(d)
    for s in devices.findall("sound"):
        for a in s.findall("audio"):
            s.remove(a)
    extra = root.find(QEMU + "commandline")
    if extra is not None:
        for e in [e for e in extra.findall(QEMU + "env") if e.get("name") in ENV]:
            extra.remove(e)
        if not len(extra):
            root.remove(extra)
            extra = None
    folder = f"{FOLDER}/{os.getuid() if uid is None else uid}"
    if kind == "pipewire":
        a = ET.SubElement(devices, "audio", id="1", type=kind, runtimeDir=folder)
        for way in ("input", "output"):
            ET.SubElement(a, way, mixingEngine=MIXER, streamName=name, latency=str(RESERVE))
    elif kind == "jack":
        a = ET.SubElement(devices, "audio", id="1", type=kind)
        for way in ("input", "output"):
            ET.SubElement(a, way, clientName=name, connectPorts=".*")
        extra = ET.SubElement(root, QEMU + "commandline") if extra is None else extra
        ET.SubElement(extra, QEMU + "env", name="PIPEWIRE_RUNTIME_DIR", value=folder)
        ET.SubElement(extra, QEMU + "env", name="PIPEWIRE_LATENCY", value="256/48000")
    else:
        ET.SubElement(devices, "audio", id="1", type=kind)
    return root


def accounts(root):
    """Every place where a VM's sound names the folder of an account: [(number, part of the XML, its attribute)]."""
    places = [(a, "runtimeDir") for a in root.findall("devices/audio")] + [(d, "serverName") for a in root.findall("devices/audio") for d in (a, *a)]
    places += [(e, "value") for e in root.iter(QEMU + "env") if e.get("name") == "PIPEWIRE_RUNTIME_DIR"]
    return [(int(m[1]), part, key) for part, key in places if (m := re.search(r"/run/(?:user|virtmenu/sound)/(\d{1,9})(?=/|\Z)", part.get(key, "")))]


def exists(uid):
    """Whether this computer has an account with this number."""
    try:
        return bool(pwd.getpwuid(uid))
    except (KeyError, OverflowError):
        return False


def short_reserves(root):
    """The input and output parts of PipeWire sound whose reserve is below RESERVE. No value means QEMU's own, which is enough."""
    return [e for a in root.findall("devices/audio[@type='pipewire']") for e in a if e.tag in ("input", "output") and e.get("latency", "").isdigit() and int(e.get("latency")) < RESERVE]


# The ways of sound that offer_pipewire() asks about, and what each means for the person. JACK is left alone, because it is chosen for music programs and
# reaches PipeWire, too. So are ways that only make sense when somebody set them up on purpose, such as "file", which records.
ELSEWHERE = {"spice": "goes through SPICE, which plays only while virtual-virtman shows the VM, and not in every kind of display", "none": "is not played at all",
             **dict.fromkeys(("pulseaudio", "alsa", "oss", "sdl"), "goes to an older sound system, which a VM usually can't reach here")}


def elsewhere(root):
    """The way of a VM's sound if it is one of ELSEWHERE, otherwise "". This only looks.

    A VM without a sound card has nothing to play, so changing the way would not help it. With several ways at once, somebody arranged them by hand."""
    ways = root.findall("devices/audio")
    if root.find("devices/sound") is None or len(ways) > 1:
        return ""
    kind = ways[0].get("type", "") if ways else current(root)
    return kind if kind in ELSEWHERE else ""


# What faults() can find, in words for the person.
FAULTS = {"crackle": "PipeWire has so small a reserve of sound that it may crackle.",
          "account": "Its sound is meant for an account that this computer doesn't have, as in a VM from another computer. It may not start like this."}


def faults(root):
    """What is wrong with the sound settings of a VM, whoever made it: names from FAULTS. This only looks.

    A folder of another account is left alone while that account exists here, because the VM may be that person's."""
    out = ["crackle"] if short_reserves(root) else []
    return out + (["account"] if any(not exists(n) for n, _part, _key in accounts(root)) else [])


def mend(root, uid=None, system=True):
    """Correct what faults() found and leave every other setting as it is. system: a VM of the system connection, whose way to PipeWire the hook opens
    in FOLDER. Other VMs run as the person, who reaches PipeWire directly."""
    uid = os.getuid() if uid is None else uid
    folder = f"{FOLDER}/{uid}" if system else f"/run/user/{uid}"
    for e in short_reserves(root):              # both values, because they cured a real VM together
        e.set("mixingEngine", MIXER)
        e.set("latency", str(RESERVE))
    foreign = [(part, key) for n, part, key in accounts(root) if not exists(n)]
    if any(key == "serverName" for _part, key in foreign):
        # PulseAudio of another computer. Nothing opens a way to that here, but the hook opens one to PipeWire
        change(root, "pipewire", uid)
        root.find("devices/audio").set("runtimeDir", folder)
        return root
    for part, key in foreign:
        part.set(key, folder)
    return root


def install_options(kind, name, uid):
    """The same for a new VM, as options of virt-install."""
    if kind not in NAMES:
        return []
    out, folder = ["--audio", f"id=1,type={kind}"], f"{FOLDER}/{uid}"
    if kind in ("pipewire", "jack"):
        both = dict(mixingEngine=MIXER, streamName=name, latency=str(RESERVE)) if kind == "pipewire" else dict(clientName=name, connectPorts=".*")
        out += ["--xml", f"./devices/audio/@runtimeDir={folder}"] if kind == "pipewire" else ["--qemu-commandline", f"env=PIPEWIRE_RUNTIME_DIR={folder}",
                                                                                           "--qemu-commandline", "env=PIPEWIRE_LATENCY=256/48000"]
        for way in ("input", "output"):
            for k, v in both.items():
                out += ["--xml", f"./devices/audio/{way}/@{k}={v}"]
    return out


# ------------------------------------------------------- when a VM starts (root)

def who_hears(xml):
    """The account whose PipeWire a VM's definition asks for, or None."""
    m = re.search(re.escape(FOLDER) + r"/(\d{1,9})(?=[\"'<])", xml)
    return int(m[1]) if m else None


def bind(fd, target):
    libc = ctypes.CDLL("libc.so.6", use_errno=True)
    if libc.mount(f"/proc/self/fd/{fd}".encode(), target.encode(), None, 4096, None):     # 4096 is MS_BIND
        raise GpuError(f"The way to PipeWire could not be opened: {os.strerror(ctypes.get_errno())}")


def ready(xml, run=subprocess.run, wait=12):
    """Before the VM starts: let QEMU reach that person's PipeWire, and nothing else of them."""
    uid = who_hears(xml)
    if uid is None:
        return
    socket = P(f"/run/user/{uid}/pipewire-0")
    if not os.path.exists(socket):              # nobody is signed in yet, as when a VM starts with the computer
        run(["systemctl", "start", f"user@{uid}.service"], check=False, capture_output=True, timeout=60)
        end = time.monotonic() + wait
        while not os.path.exists(socket) and time.monotonic() < end:
            time.sleep(0.2)
    try:
        fd = os.open(socket, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError as e:
        raise GpuError("This VM's sound goes to PipeWire, but PipeWire is not running. Sign in first, or choose SPICE for the VM's sound in virtual-virtman.") from e
    try:
        st = os.fstat(fd)
        if not stat.S_ISSOCK(st.st_mode) or st.st_uid != uid:       # it lies in a folder that the person can write to
            raise GpuError("PipeWire's socket is not what it should be.")
        target = P(f"{FOLDER}/{uid}/pipewire-0")
        os.makedirs(os.path.dirname(target), mode=0o755, exist_ok=True)
        if not os.path.exists(target) or (os.stat(target).st_dev, os.stat(target).st_ino) != (st.st_dev, st.st_ino):
            while run(["umount", target], check=False, capture_output=True).returncode == 0:
                pass                            # an older PipeWire's
            open(target, "a").close() if not os.path.exists(target) else None
            bind(fd, target)
        got = run(["setfacl", "-m", f"u:{distro.vm_user()}:rw", f"/proc/self/fd/{fd}"], check=False, capture_output=True, text=True, pass_fds=[fd])
        if got.returncode:
            raise GpuError("QEMU could not be allowed to use PipeWire. " + (got.stderr or "").strip())
        log(f"This VM's sound goes to the PipeWire of account {uid}.")
    finally:
        os.close(fd)


def set_up_jack():
    """Root: PipeWire's JACK for every program, as its own documentation describes."""
    from .gpu import put_files
    if not os.path.exists(P(LD_TEXT.strip())):
        log("Installing pipewire-jack")
        subprocess.run(distro.install_command("pipewire-jack"), check=True, env=dict(os.environ, DEBIAN_FRONTEND="noninteractive"))
    put_files({LD_CONF: (LD_TEXT, 0o644)})
    subprocess.run(["ldconfig"], check=True)


# ------------------------------------------------------- what works on this computer

def running(name):
    """Whether a program with this name runs, for any user. The kernel's own list is read, so that no other tool is needed for it."""
    for p in glob.glob("/proc/[0-9]*/comm"):
        try:
            with open(p) as f:
                if f.read().strip() == name:
                    return True
        except OSError:
            pass
    return False


def libjack():
    """Where programs find JACK: "pipewire", "jackd" or ""."""
    out = subprocess.run(["/usr/sbin/ldconfig", "-p"], capture_output=True, text=True).stdout
    m = re.search(r"libjack\.so\.0 \(.*x86-64.*\) => (\S+)", out)
    return "" if not m else "pipewire" if "pipewire" in os.path.realpath(m[1]) else "jackd"


def look(kind, uid=None):
    """What is in the way of a kind of sound on this computer: (text, fix). fix: "", "start" or "jack"."""
    if kind not in ("pipewire", "jack"):
        return "", ""
    if not any(glob.glob(MODULES.format(x, kind)) for x in ("", "*/")):
        return f"QEMU's part for {NAMES[kind]} is missing. In a terminal: {distro.how_to_install('qemu-system-gui')}", ""
    if not os.path.exists(f"/run/user/{os.getuid() if uid is None else uid}/pipewire-0"):
        return f"PipeWire, the sound system of {HOST}, does not run in your session.", "start"
    if kind == "jack":
        if running("jackd") or running("jackdbus"):
            return ("A separate JACK server is running. It accepts only programs of your own account, and VMs run under another one. Stop it, and PipeWire takes "
                    "over its work: music programs find PipeWire in its place."), "" if libjack() == "pipewire" else "jack"
        if libjack() != "pipewire":
            return "Programs here don't find PipeWire's JACK yet. One line in the settings changes that.", "jack"
    return "", ""


TEST = """<domain type='{type}' xmlns:qemu='http://libvirt.org/schemas/domain/qemu/1.0'><name>virtmenu-sound-{n}</name><memory unit='MiB'>64</memory>
<os><type arch='x86_64' machine='pc'>hvm</type></os><on_reboot>destroy</on_reboot>
<devices><sound model='ac97'/><memballoon model='none'/></devices></domain>"""


def short(text):
    """libvirt's report of a start that failed, without the paths and numbers around the reason."""
    if "virtmenu: " in text:
        text = text.split("virtmenu: ", 1)[1]
    lines = [re.sub(r"^(\d{4}-\d\d-\S+ )?\S*qemu-system-\w+: ", "", x).strip() for x in text.splitlines() if x.strip()]
    return (lines[-1] if lines else text)[:300]


def attempt(conn, kind, uid=None):
    """Start a VM without disks for a second that uses this kind of sound. "" if QEMU got through, otherwise what it said."""
    import libvirt
    n = uuids.uuid4().hex[:8]
    root = change(ET.fromstring(TEST.format(type="kvm" if os.path.exists("/dev/kvm") else "qemu", n=n)), kind, uid)
    dom = None
    try:
        dom = conn.createXML(ET.tostring(root, encoding="unicode"), libvirt.VIR_DOMAIN_START_AUTODESTROY)
        time.sleep(1.2)
        if not dom.isActive():
            return "QEMU ended at once."
        return "" if kind not in ("pipewire", "jack") or heard(n) else "QEMU started, but its sound did not arrive in PipeWire."
    except libvirt.libvirtError as e:
        return short(str(e))
    finally:
        try:
            if dom and dom.isActive():
                dom.destroy()
        except libvirt.libvirtError:
            pass


def heard(n):
    """Whether PipeWire of this session has a stream of that test VM."""
    try:
        out = subprocess.run(["pw-dump"], capture_output=True, text=True, timeout=8).stdout
    except (OSError, subprocess.TimeoutExpired):
        return True                             # cannot be asked: QEMU accepted it, which has to do
    return f"virtmenu-sound-{n}" in out


found = {}                                      # what survey() found last


def survey(conn, kinds=BY_LAG, uid=None):
    """{kind: (works, what is in the way, fix)}, tried out for real."""
    out = {}
    for kind in kinds:
        text, fix = look(kind, uid)
        if not text and kind in ("pipewire", "jack"):
            text = attempt(conn, kind, uid)
        out[kind] = (not text, text, fix)
    found.update(out)
    log_lines = ", ".join(f"{NAMES[k]}: {'works' if ok else why}" for k, (ok, why, _f) in out.items())
    LOG.info("Sound on this computer: %s", log_lines)
    return out


def rows():
    """The choices for a form, with what is known of them. The one with the least lag that works is recommended."""
    best = least_lag(found) if found else usual()
    return [(k, NAMES[k], WHAT[k] if not found or k not in found or found[k][0] else f"Doesn't work here now. {found[k][1]}", k == best) for k in NAMES]


def usual(uid=None):
    """The way of sound for a new VM as long as nothing was tried out: PipeWire, unless something is plainly missing for it.

    Trying takes some seconds. It used to be SPICE until then, so a VM that was created quickly, or whose form was kept and opened again, stayed with SPICE."""
    return "spice" if look("pipewire", uid)[0] else "pipewire"


def least_lag(found):
    return next((k for k in BY_LAG if found.get(k, (False,))[0]), "spice")

