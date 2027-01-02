"""The program's log, and a report about everything that matters when something does not work.

The report leaves out passwords and keys, and replaces user names, the computer's name and network addresses.
"""
import calendar
import collections
import faulthandler
import getpass
import glob
import logging
import logging.handlers
import os
import platform
import re
import socket
import subprocess
import sys
import threading
import time
import traceback

from . import __version__, own_files

FOLDER = os.path.join(own_files.state_dir(), "virtmenu")
LOG = os.path.join(FOLDER, "virtmenu.log")
log = logging.getLogger("virtmenu")


def start(which=""):
    """Log to a file that never grows beyond LOG_SIZE, with LOG_KEPT older ones beside it (4 MB in all, unless the person has changed that), including crashes that would otherwise go unseen. which: for a second virtual-virtman, which gets files of its own,
    because two programs cannot take turns with one."""
    global LOG
    if which:
        LOG = os.path.join(FOLDER, f"virtmenu-{which}.log")
    log.setLevel(logging.DEBUG)
    try:
        os.makedirs(FOLDER, mode=0o700, exist_ok=True)
        h = logging.handlers.RotatingFileHandler(LOG, maxBytes=LOG_SIZE << 20, backupCount=LOG_KEPT, encoding="utf-8", errors="backslashreplace")
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        log.addHandler(h)
        crash = open(os.path.join(FOLDER, "crash.log"), "a", encoding="utf-8")
        crash.write(time.strftime("-- started %F %T\n"))
        crash.flush()
        faulthandler.enable(crash)
        start.crash = crash                     # keep it open
        os.chmod(LOG, 0o600)
    except OSError as e:
        print(f"virtmenu: no log: {e}", file=sys.stderr)
    log.info("virtual-virtman %s started, Python %s, session %s, display %s, desktop %s", __version__, platform.python_version(),
             os.environ.get("XDG_SESSION_TYPE"), os.environ.get("GDK_BACKEND"),
             os.environ.get("XDG_CURRENT_DESKTOP"))      # GNOME and KDE hand over the mouse in different ways

    def seen(kind, value, tb):
        log.error("Unexpected problem\n%s", "".join(traceback.format_exception(kind, value, tb)))
        sys.__excepthook__(kind, value, tb)
    sys.excepthook = seen
    threading.excepthook = lambda a: seen(a.exc_type, a.exc_value, a.exc_traceback)


LOG_SIZE, LOG_KEPT = 1, 3                       # MB that a log file may have, and how many older ones are kept beside it
redraw = None                                   # what looks after the drawing of all windows, see redraw.Watch
drawing = None                                  # since when the window hands a drawing over to the desktop, see unseen_window.Keeper. Only plain values here: another thread reads them
SHORT = 0.7                                     # seconds between two signs of life, which come five times a second, that count as a short stop


def inside(thread):
    """What the system knows about one of our threads, as a line for the log: whether it works or waits, the place in the kernel where it waits, and the processor time it has used so far."""
    def part(name):
        try:
            with open(f"/proc/self/task/{thread}/{name}", encoding="ascii", errors="replace") as f:
                return f.read().strip()
        except OSError:
            return ""
    stat = part("stat").rpartition(")")[2].split()
    if len(stat) < 13:
        return ""
    state = {"R": "it works", "S": "it waits", "D": "it waits for a device"}.get(stat[0], stat[0])
    return f"  The system says: {state}, in {part('wchan').strip('0') or 'an unknown place'}, {(int(stat[11]) + int(stat[12])) / os.sysconf('SC_CLK_TCK'):.1f} s of processor time so far\n"


def watch(alive, limit=2.5):
    """Write down what the window is doing whenever it does not answer for a while. alive(fn) runs fn on the window's thread."""
    main, seen, told = threading.main_thread().ident, [time.monotonic()], [0.0]
    short, said = [], [0.0]                     # the short stops since the last line about them, and when that was
    places = collections.Counter()              # where the window stood in all of them since the start. One line in the log shows only the last stop, and the next one can have another reason

    caught = ["", ""]                           # the steps of the last stop, and its place in a few words

    def place():
        """Where the window's thread stands: waiting for the desktop to take a drawing, or our own innermost step."""
        if drawing:
            return "handing a drawing over to the desktop"
        own = [f for f in traceback.extract_stack(sys._current_frames().get(main)) if f.filename.startswith(os.path.dirname(__file__))]
        return f"{os.path.basename(own[-1].filename)}:{own[-1].lineno} {own[-1].name}" if own else "unknown"

    def doing():
        # Python's own steps end where GTK or a driver works. What the system says tells a wait from hard work there, and often what it waits for
        return "".join(traceback.format_stack(sys._current_frames().get(main))[-14:]) + inside(threading.main_thread().native_id)

    def beat():
        if told[0]:
            log.warning("The window answers again after %.0f seconds.", time.monotonic() - seen[0])
            told[0] = 0.0
        elif time.monotonic() - seen[0] > SHORT:
            short.append(time.monotonic() - seen[0])
            places[caught[1]] += 1
        if short and time.monotonic() - said[0] > 20:       # many short ones feel as bad as a long one, but a line for each would fill the log
            log.warning("The window stood still for a moment, %d times, %.1f seconds at most. All since the start, by place: %s. The last time it was doing this:\n%s", len(short), max(short),
                        ", ".join(f"{n} x {where}" for where, n in places.most_common(8)), caught[0])
            short.clear()
            said[0] = time.monotonic()
        seen[0] = time.monotonic()
        return True

    def look():
        while True:
            time.sleep(0.2)
            if time.monotonic() - seen[0] > SHORT and not told[0]:
                caught[:] = doing(), place()
            if not told[0] and time.monotonic() - seen[0] > limit:
                told[0] = seen[0]
                log.warning("The window does not answer. It is doing this:\n%s", doing())
    alive(beat)
    threading.Thread(target=look, daemon=True).start()


def sh(*cmd, timeout=20):
    """Run a command and return everything that it printed. It never fails: in a report, the reason why something could not be run is a finding,
    too."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout,
                           env={**os.environ, "LC_ALL": "C.UTF-8"}, stdin=subprocess.DEVNULL)
        return (r.stdout + r.stderr).strip() or "(nothing)"
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"(could not run: {e})"


def tail(path, lines=300):
    """The last lines of a file, or in brackets why it cannot be read."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return "".join(f.readlines()[-lines:]).strip() or "(empty)"
    except OSError as e:
        return f"({e.strerror})"


def section(title, body):
    return f"\n===== {title} =====\n{body.rstrip()}\n"


def part(make):
    """One part of a report. If it fails, the report says so and goes on: the report is needed most when something is wrong."""
    try:
        return make()
    except Exception as e:
        log.exception("A part of the report could not be made")
        return f"This part could not be made: {type(e).__name__}: {e}"


def clean(text, extra=()):
    """Take out what identifies the person or lets someone in."""
    text = re.sub(r"(?i)((?:passwd|password|passphrase|secret|token|api[_-]?key)\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s,&>]+)", r"\1(removed)", text)
    text = re.sub(r"(?i)(osk=)[^,\"'<]+", r"\1(removed)", text)
    text = re.sub(r"(?s)(<(secret|passwd|password)\b[^>]*>).*?(</\2>)", r"\1(removed)\3", text)
    text = re.sub(r"(?s)-----BEGIN [^-]+-----.*?-----END [^-]+-----", "(key removed)", text)
    text = re.sub(r"\b(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}\b", "(network address)", text)
    # A test version has four numbers, such as 1.124.2.5, and looks like an address. Without it, nobody knows what a report is about
    text = re.sub(r"(?<!virtual-virtman\s)\b(?!127\.|0\.0|255\.)(?:\d{1,3}\.){3}\d{1,3}\b(?!-)", "(ip address)", text)
    text = re.sub(r"(?i)(serial(?:number)?\s*[=:]\s*)[\"']?[\w-]{6,}[\"']?", r"\1(removed)", text)
    text = re.sub(r"/home/[^/\s\"']+", "/home/user", text)
    for word, instead in extra:
        if word and len(word) > 2 and word not in ("root", "user", "localhost", "ubuntu"):
            text = re.sub(rf"\b{re.escape(word)}\b", instead, text)
    return text


def names():
    """[(what must not be in a report, what stands there instead)]: the person's and the computer's name. As root, the person is the one who called
    the root tool."""
    user = os.environ.get("SUDO_USER") or getpass.getuser()
    if os.environ.get("PKEXEC_UID"):
        import pwd
        try:
            user = pwd.getpwuid(int(os.environ["PKEXEC_UID"])).pw_name
        except (KeyError, ValueError):
            pass
    try:                                        # a MeshCentral server's address leads to all of the person's computers
        from . import core
        servers = [(s["url"].split("//")[1].split("/")[0].split(":")[0], "(MeshCentral server)") for s in core.load_config()["mesh"]]
    except Exception as e:                      # a report is needed most when something is broken, and that can be the settings
        log.info("The addresses of MeshCentral servers: %s", e)
        servers = []
    return [(user, "(user)"), (socket.gethostname(), "(computer)"), *servers]


def picture_state(path, size=0, m=None):
    """What the picture memory says, including the log of the helper in the VM. m: the window's own, for a picture that comes over the network."""
    from . import picture_memory
    try:
        m = m or picture_memory.Memory(path, size, look_only=True)
    except (OSError, ValueError) as e:
        return f"{path}: {e}"
    first = m.state()
    time.sleep(0.5)
    now = m.state()
    out = [f"{path or 'over the private network'}, {m.size >> 20} MiB"]
    if not now:
        out.append("No helper has written here since the VM started.")
    else:
        out += [f"helper alive: {'yes' if first and first[0] != now[0] else 'no'}   (beat, width, height, slots, picture "
                f"number, newest slot, fault) = {now}",
                f"card: {m.adapter()}   monitor's name: {m.monitor_name()!r}   way of copying: {m.method()}   monitor {m.monitors()[1] + 1} of {m.monitors()[0] or '?'}   last copy took {m.copy_us() / 1000:.1f} ms",
                f"pointer: {m.cursor()}   input sent {m.u32(picture_memory.IN_HEAD)}, played {m.u32(picture_memory.IN_TAIL)}"]
        parts = m.split() if path else None
        out.append(f"all monitors at once: {'possible' if m.can_all() else 'not with this helper'}   place on the VM's desktop: {m.place() or 'not known'}")
        for i, part in enumerate(parts[1] if parts else ()):
            if i:
                one = picture_memory.Memory(path, look_only=True, part=part)
                out.append(f"monitor {i + 1}, {part[1] >> 20} MiB: {one.state()}   place {one.place() or 'not known'}   pointer {one.cursor()}")
    out.append("Log from inside the VM:\n" + (m.log() or "(empty)"))
    return "\n".join(out)


def usb_record(lines=500):
    """Root: what the service for USB devices did, and what this computer's kernel said about USB and Bluetooth, in one row by their times."""
    said = sh("journalctl", "-b", "--no-pager", "-o", "short-precise", "-n", "6000", "_SYSTEMD_UNIT=virtmenu-usb.service", "+", "_TRANSPORT=kernel")
    # The kernel's longer messages go on in lines without a time. Alone they say nothing, and these here are about disks: kernel_lines() has them
    return "\n".join([x for x in said.splitlines() if x[:1].strip() and "-generator[" not in x and " kernel: " not in x or re.search(r"(?i)\busb\b|usbfs|usbip|vhci|bluetooth|btusb|btintel|\bhci\d", x)][-lines:]) or "(nothing yet)"


# What tells how a card fared in a VM: its driver, the memory that it reaches through a virtual IOMMU, the program that draws the desktop, and what failed
CARD_WORDS = re.compile(r"(?i)amdgpu|radeon|nvidia|nouveau|\bnova\b|i915|\bxe\b|\[?drm\b|\bfb\d|fbcon|framebuffer|vgaarb|iommu|dmar|firmware|\bBAR \d|"
                        r"sddm|gdm|kwin|display manager|fail|error|timeout|timed out|segfault|\boops\b|BUG:|Linux version|Command line")


def boot_messages(uuid, most=400, end=60):
    """Root: what a VM wrote to its serial port during its last start, as far as it says something about its graphics card, and how it ended. A card can show the firmware's picture and go
    dark as soon as the VM's own driver or its desktop takes over. QEMU's log says nothing about that, only the system in the VM does."""
    from . import bootlog
    try:
        lines = bootlog.last_start(bootlog.plain(bootlog.read(uuid)[0]))
    except OSError as e:
        return f"({e.strerror})"
    chosen = [x for x in lines[:-end] if CARD_WORDS.search(x)]
    # The beginning matters as much as the end: the driver starts early, and one that fails again and again would push that out
    if len(chosen) > most:
        chosen = [*chosen[:most // 2], f"({len(chosen) - most} lines left out)", *chosen[-(most // 2):]]
    return "\n".join([*chosen, f"(the last {min(end, len(lines))} of {len(lines)} lines, whole)", *lines[-end:]]) if lines else "(empty)"


# What the kernel says about cards, memory, VMs and disks. A disk that doesn't answer holds up everything that reads from it for up to half a minute, and a VM can break down from it
KERNEL_WORDS = re.compile(r"(?i)vfio|iommu|dmar|amd-vi|nvidia|nouveau|amdgpu|i915|\bxe\b|drm|kvm|pcieport|aer:|bar \d|simpledrm|apparmor.*libvirt|avc: +denied|"
                          r"oom|segfault|general protection|\btraps:|hung_task|blocked for more|lockup|\bata\d|emask|i/o error|\bnvme|\bsd [\d:]+|ext4|btrfs|xfs")
NOISE = re.compile(r'apparmor="STATUS"|-generator\[')          # AppArmor tells each time that libvirt loads a VM's rules. A hundred such lines once pushed out all that the kernel said about a crash


def kernel_lines(text, size=30000):
    """The newest of the kernel's lines that matter here. With the lines that go on with one that matters: they have no time in front and start with space."""
    out, last = [], False
    for x in text.splitlines():
        body = re.sub(r"^\[[^\]]*\] ?", "", x)
        last = not NOISE.search(x) and bool(KERNEL_WORDS.search(x) or last and body[:1].isspace())
        if last:
            out.append(x)
    return "\n".join(out)[-size:]


def crashes(folder="/var/log/libvirt/qemu", most=3):
    """Root: what the computer wrote around the last times that QEMU broke down. QEMU often says nothing itself, and the reason can be half a minute earlier: that long Linux waits for a disk."""
    found = []
    for path in glob.glob(os.path.join(folder, "*.log")):
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                found += [(calendar.timegm(time.strptime(m[1], "%Y-%m-%d %H:%M:%S")), os.path.basename(path)[:-4]) for x in f
                          if (m := re.match(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\S*: shutting down, reason=crashed", x))]
        except OSError:
            pass
    out = []
    for at, name in sorted(found)[-most:]:
        said = sh("journalctl", "-q", "--no-pager", "-o", "short-precise", f"--since=@{at - 90}", f"--until=@{at + 20}")
        out += [f"{name} broke down at {time.strftime('%F %T', time.localtime(at))}. From 90 seconds before until 20 after:",
                *([x for x in said.splitlines() if not NOISE.search(x)][-150:] or ["(nothing)"]), ""]
    return "\n".join(out) or "(none)"


def root_report():
    """The parts that only root may read. Printed by: virtmenu-gpu report"""
    from . import gpu, usb_driver
    out = [section("Passthrough log", tail(gpu.LOG, 400)),
           section("Readiness", "\n".join(f"[{a}] {b}: {c}" for a, b, c in gpu.checks())),
           section("Kernel messages", kernel_lines(sh("dmesg", "-T"))),
           section("When a VM broke down", part(crashes)),
           section("USB devices that were taken from drivers, or rest", "\n".join(f"{f}: {tail(f)}" for f in (usb_driver.TAKEN, usb_driver.RESTS, usb_driver.WHOLE))),
           section("USB record: the service and the kernel", usb_record()),
           section("libvirt journal", sh("journalctl", "-b", "-u", "libvirtd", "-u", "virtqemud", "-u", "virtlogd", "--no-pager",
                                         "-n", "200", "-o", "short-iso"))]
    from . import nested
    # A VM with a virtual IOMMU can need more pieces than Linux allows by itself (65535). Its card then loses parts of its memory while it runs
    out.append(section("Pieces of memory that a card of a VM may have", gpu.read(nested.LIMIT) or "(vfio_iommu_type1 is not loaded)"))
    plans = gpu.load_plans()
    try:
        doms = gpu.connect().listAllDomains()
    except Exception as e:
        doms = []
        out.append(section("Virtual machines", f"libvirt does not answer: {e}"))
    for d in doms:
        name, uid = d.name(), d.UUIDString()
        text = f"on: {bool(d.isActive())}   setup: {plans.get(uid, {}).get('mode', 'none')}\n\nDefinition for the next start:\n" + d.XMLDesc(2)
        if d.isActive():
            text += "\n\nRunning now:\n" + d.XMLDesc(0)
        text += "\n\nQEMU log:\n" + tail(f"/var/log/libvirt/qemu/{name}.log", 120)
        text += "\n\nBoot messages, the last start:\n" + part(lambda uid=uid: boot_messages(uid))
        window = plans.get(uid, {}).get("window")
        if window:
            path = gpu.P(gpu.frame_path(plans[uid]))
            text += "\n\nPicture memory:\n" + (sh("ls", "-la", path) + "\n" + picture_state(path, window["mib"] << 20)
                                               if os.path.exists(path) else f"{path} does not exist")
        out.append(section(f"VM {name}", text))
    return clean("".join(out), names())


def pci_devices():
    """Like lspci -nnk, without waking a card that sleeps."""
    from . import gpu
    return "\n".join(f"{d.addr} [{d.cls:04x}] {d.name} [{d.vendor}:{d.device}] driver {d.driver or '-'}, "
                     f"{gpu.read(d.base + '/power/runtime_status') or 'power unknown'}, power control {gpu.read(d.base + '/power/control') or '?'}"
                     + (f", reset by {gpu.read(d.base + '/reset_method') or 'nothing'}" if d.is_gpu else "") for d in gpu.scan().values())


def vm_cards():
    """The cards that the VMs run with now, and those of their next start when they differ. A card that was changed counts only after a full shutdown, and the one on the private network decides how
    fast pictures get to a VM's monitor."""
    out = []
    for name in sh("virsh", "-c", "qemu:///system", "list", "--name").split():
        now, later = (sh("virsh", "-c", "qemu:///system", "domiflist", name, *more) for more in ((), ("--inactive",)))
        # The name of the host's end only exists while the VM runs, so it doesn't count as a difference
        same = [x.split()[1:] for x in now.splitlines()[2:]] == [x.split()[1:] for x in later.splitlines()[2:]]
        out.append(f"{name}, now:\n{now}" + ("" if same else f"\n{name}, from the next start:\n{later}"))
    if not out:
        return "No VM runs."
    from .gpu import LINK_NET
    # The helper only calls out from its address on that network, and virtual-virtman only listens there (Lender in lend.py), so no picture can take another card
    return f"Pictures for the VMs' monitors only ever go over the card on {LINK_NET}. A slow card on another network, such as br0, doesn't matter for them.\n" + "\n".join(out)


def sound_now():
    """Whether PipeWire keeps up with the sound that plays now, twice, a few seconds apart. ERR counts how often a program or a card was too late, since it began to play. A number that grows is
    sound that breaks. QUANT is how many samples go at once: a small one leaves little time, and the program that wants the least decides for all that play on the same card."""
    tables = [t for t in re.split(r"(?m)^(?=S +ID )", sh("pw-top", "-b", "-n", "4", timeout=12)) if t.strip()]
    if len(tables) < 3:
        return "\n".join(tables) or "PipeWire says nothing."
    # The first table never has times in it. "C" and "S" are nodes that rest, and with a whole studio open they are many
    first, last = tables[1], "\n".join(line for line in tables[-1].splitlines() if not line.startswith(("S  ", "C  ")) or " ID " in line)

    def late(table):
        """{number and name of a node: its errors}"""
        found = {}
        for line in table.splitlines():
            w = line.replace("+", " ").split()
            if len(w) > 9 and w[1].isdigit() and w[8].isdigit():
                found[w[1], w[-1]] = int(w[8])
        return found
    if last.count("\n") == 0:                  # only the heading
        last = "Nothing plays now."
    before, after = late(first), late(last)
    grew = [f"{name}: {after[key] - before[key]}" for key in after if key in before and after[key] > before[key] for name in key[1:]]
    # Without a place before all others, the sound waits whenever the computer is busy. Class TS is the usual one, RR and FF go first
    classes = [line for line in sh("ps", "-eLo", "cls,rtprio,ni,comm").splitlines() if re.search(r"data-loop|pw-data|pipewire|wireplumber|kodi|AESink|ActiveAE", line)]
    return (f"Too late in the last seconds: {', '.join(grew) or 'nothing'}\n{last}\n\nThe threads that make and carry sound: class, place in line, nice, name\n" + "\n".join(sorted(set(classes))))


def user_report(extra=""):
    """The parts that need no password."""
    from . import cores, distro, gpu, lend, share
    cards = "\n".join(
        f"{d.addr} group {d.group} driver {d.driver} integrated {d.integrated} boot {d.boot_vga} monitors {d.displays}  {d.name}"
        for d in gpu.gpus(gpu.scan()))
    out = [f"virtual-virtman {__version__} debug report, {time.strftime('%F %T')}\n",
           section("Computer", "\n".join([sh("uname", "-r"), tail("/etc/os-release"), tail("/proc/cmdline"),
                                          sh("lscpu").split("Vulnerab")[0], sh("free", "-m")])),
           section("Graphics cards", cards),
           section("PCI devices", pci_devices()),
           section("IOMMU groups", "\n".join(f"{d.group or '-':>3} {d.addr} {d.driver or '-'} {d.name}" for d in sorted(
               gpu.scan().values(), key=lambda d: (int(d.group or 9999), d.addr)))),
           section("Versions", sh(*distro.versions_command())),
           section("Passthrough setup", tail(gpu.PLANS, 400)),
           section("Mouse and keyboard for VMs", "\n".join([tail(share.config_path()), f"Now: {share.running() or 'the background program does not run'}",
                                                             tail(os.path.join(FOLDER, "share.log"), 150)])),
           section("Your groups", sh("id")),
           section("Picture in this window", extra or "(not open)"),
           section("Monitors taken from VMs: how long each step took", part(lend.Times.report)),
           section("Network cards of the VMs that run", part(vm_cards)),
           section("Sound: whether PipeWire keeps up now", part(sound_now)),
           section("Cores: where this computer's programs and the VMs run now", part(cores.report)),
           section("Program log", tail(LOG, 800)),
           section("Log of virtual-virtman on a VM's monitors", tail(os.path.join(FOLDER, "virtmenu-in-vm.log"), 300)),
           section("Log of the backups", tail(os.path.join(FOLDER, "virtmenu-backup.log"), 200)),
           section("Crashes", tail(os.path.join(FOLDER, "crash.log"), 100))]
    return clean("".join(out), names())
