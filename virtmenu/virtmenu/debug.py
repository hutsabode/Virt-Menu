"""The program's log, and a report about everything that matters when something does not work.

The report leaves out passwords and keys, and replaces user names, the computer's name and network addresses.
"""
import faulthandler
import getpass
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
    """Log to a file that never grows beyond 4 MB, including crashes that would otherwise go unseen. which: for a second Virt Menu, which gets files of its own,
    because two programs cannot take turns with one."""
    global LOG
    if which:
        LOG = os.path.join(FOLDER, f"virtmenu-{which}.log")
    log.setLevel(logging.DEBUG)
    try:
        os.makedirs(FOLDER, mode=0o700, exist_ok=True)
        h = logging.handlers.RotatingFileHandler(LOG, maxBytes=1 << 20, backupCount=3, encoding="utf-8")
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
    log.info("Virt Menu %s started, Python %s, session %s, display %s, desktop %s", __version__, platform.python_version(),
             os.environ.get("XDG_SESSION_TYPE"), os.environ.get("GDK_BACKEND"),
             os.environ.get("XDG_CURRENT_DESKTOP"))      # GNOME and KDE hand over the mouse in different ways

    def seen(kind, value, tb):
        log.error("Unexpected problem\n%s", "".join(traceback.format_exception(kind, value, tb)))
        sys.__excepthook__(kind, value, tb)
    sys.excepthook = seen
    threading.excepthook = lambda a: seen(a.exc_type, a.exc_value, a.exc_traceback)


SHORT = 0.7                                     # seconds between two signs of life, which come five times a second, that count as a short stop


def watch(alive, limit=2.5):
    """Write down what the window is doing whenever it does not answer for a while. alive(fn) runs fn on the window's thread."""
    main, seen, told = threading.main_thread().ident, [time.monotonic()], [0.0]
    short, said = [], [0.0]                     # the short stops since the last line about them, and when that was

    caught = [""]

    def doing():
        return "".join(traceback.format_stack(sys._current_frames().get(main))[-14:])

    def beat():
        if told[0]:
            log.warning("The window answers again after %.0f seconds.", time.monotonic() - seen[0])
            told[0] = 0.0
        elif time.monotonic() - seen[0] > SHORT:
            short.append(time.monotonic() - seen[0])
        if short and time.monotonic() - said[0] > 20:       # many short ones feel as bad as a long one, but a line for each would fill the log
            log.warning("The window stood still for a moment, %d times, %.1f seconds at most. The last time it was doing this:\n%s", len(short), max(short), caught[0])
            short.clear()
            said[0] = time.monotonic()
        seen[0] = time.monotonic()
        return True

    def look():
        while True:
            time.sleep(0.2)
            if time.monotonic() - seen[0] > SHORT and not told[0]:
                caught[0] = doing()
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
    text = re.sub(r"\b(?!127\.|0\.0|255\.)(?:\d{1,3}\.){3}\d{1,3}\b(?!-)", "(ip address)", text)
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


def root_report():
    """The parts that only root may read. Printed by: virtmenu-gpu report"""
    from . import gpu
    out = [section("Passthrough log", tail(gpu.LOG, 400)),
           section("Readiness", "\n".join(f"[{a}] {b}: {c}" for a, b, c in gpu.checks())),
           section("Kernel messages", "\n".join(x for x in sh("dmesg", "-T").splitlines() if re.search(
               r"(?i)vfio|iommu|dmar|amd-vi|nvidia|nouveau|amdgpu|i915|\bxe\b|drm|kvm|pcieport|aer:|bar \d|simpledrm|apparmor.*libvirt|avc: +denied|"
               r"oom|segfault", x))[-30000:]),
           section("libvirt journal", sh("journalctl", "-b", "-u", "libvirtd", "-u", "virtqemud", "-u", "virtlogd", "--no-pager",
                                         "-n", "200", "-o", "short-iso"))]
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


def user_report(extra=""):
    """The parts that need no password."""
    from . import distro, gpu, lend, share
    cards = "\n".join(
        f"{d.addr} group {d.group} driver {d.driver} integrated {d.integrated} boot {d.boot_vga} monitors {d.displays}  {d.name}"
        for d in gpu.gpus(gpu.scan()))
    out = [f"Virt Menu {__version__} debug report, {time.strftime('%F %T')}\n",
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
           section("Program log", tail(LOG, 800)),
           section("Log of Virt Menu on a VM's monitors", tail(os.path.join(FOLDER, "virtmenu-in-vm.log"), 300)),
           section("Log of the backups", tail(os.path.join(FOLDER, "virtmenu-backup.log"), 200)),
           section("Crashes", tail(os.path.join(FOLDER, "crash.log"), 100))]
    return clean("".join(out), names())
