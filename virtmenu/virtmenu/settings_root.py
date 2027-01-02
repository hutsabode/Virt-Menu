"""Root's part of the backup of all settings, see settings_backup.py: it reads and brings back what only root may read or change. It runs from virtmenu-gpu, as
"settings-out" and "settings-in". No GTK and nothing of the desktop here.

The person's own part never reads these files itself. It gets them from here in one piece after the administrator's password, and hands them back in the same way."""
import base64
import binascii
import glob
import io
import json
import os
import pwd
import grp
import re
import tarfile

from . import distro, gpu
from .gpu import GpuError, P, log, read, write

NVRAM, SWTPM = "/var/lib/libvirt/qemu/nvram", "/var/lib/libvirt/swtpm"       # what the firmware and the TPM of each VM remember. BitLocker's key depends on the second
SHARE_HOME = "/var/lib/virtmenu-share"          # the home of the account virtmenu, see ssh_there.HOME
OURS = "/etc/virtmenu"
BOARD = "/sys/class/dmi/id/product_uuid"        # tells one computer from another, also after Ubuntu was installed anew. Only root can read it
PLAIN = ("drivers.json", "usb-whole-driver", "usb-links.json", "usb-share.pem")    # files in /etc/virtmenu that come back just as they were. A new part of the program adds its own here
MOST = 256 << 20                                # more than this is no set of settings


def folders():
    """The places that are read. All of what is in them belongs to the backup, except programs' own leftovers."""
    return [OURS, NVRAM, SWTPM, SHARE_HOME]


def flags():
    """Settings that are no file of their own, or one that virtual-virtman makes anew instead of copying it."""
    from . import reach
    screen = reach.settings()                   # its door for Connect counts too, also when a person has closed it: a restore must not open it again
    return dict(awake=os.path.exists(P(gpu.AWAKE_CONF)), inside=os.path.exists(P(gpu.INSIDE_CONF)), wheel=os.path.exists(P(gpu.WHEEL_UNIT)),
                bridge=os.path.exists(P(OURS + "/bridge.json")), account=os.path.isdir(P(SHARE_HOME + "/.ssh")), vnc=bool(screen.get("vnc")), screen=screen.get("near") is not None,
                root_login=os.path.exists(P("/etc/ssh/sshd_config.d/00-virtmenu.conf")))


def collect():
    """Everything that only root can read, as one tar in bytes. Links and sockets are left out: only plain files are settings."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as tar:
        def add(name, data):
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(data), 0o600
            tar.addfile(info, io.BytesIO(data))
        add("about.json", json.dumps(dict(version=1, board=read(BOARD), flags=flags())).encode())
        paths = [f for top in folders() for d, _dirs, files in os.walk(P(top)) for f in [d, *(os.path.join(d, n) for n in files)]]
        paths += glob.glob(P(gpu.ROM_DIR) + "/virtmenu-*.rom")
        for path in paths:
            if os.path.islink(path) or not (os.path.isfile(path) or os.path.isdir(path)) or path.endswith((".lock", ".pid")):
                continue
            try:
                tar.add(path, arcname=path[len(gpu.ROOT):].lstrip("/"), recursive=False)
            except FileNotFoundError:           # gone since the look, such as the state of a TPM that is being written
                pass
    if out.tell() > MOST:
        raise GpuError("The files of virtual-virtman in /etc/virtmenu and of the VMs' firmware are far larger than settings can be, so something is wrong there.")
    return out.getvalue()


class Kept:
    """What collect() gave, opened again. Names in it are only used when a function below asks for them, so a made-up file can't reach any other place."""

    def __init__(self, data):
        try:
            with tarfile.open(fileobj=io.BytesIO(data)) as tar:
                self.info = {m.name: m for m in tar.getmembers() if m.isreg() or m.isdir()}
                self.data = {n: tar.extractfile(m).read() for n, m in self.info.items() if m.isreg()}
            self.about = json.loads(self.data["about.json"])
            self.flags = self.about["flags"]
        except (tarfile.TarError, KeyError, ValueError, TypeError, EOFError) as e:
            raise GpuError(f"This part of the backup is damaged: {e}") from e

    def text(self, path):
        """A file by its full path, or ""."""
        return self.data.get(path.lstrip("/"), b"").decode("utf-8", "replace")

    def json(self, path, otherwise):
        """What a JSON file has, or otherwise when it is missing, damaged or of another kind."""
        try:
            got = json.loads(self.text(path) or "null")
        except ValueError:
            got = None
        return got if isinstance(got, type(otherwise)) else otherwise

    def below(self, folder):
        """[(path, whether it is a folder)] of a folder and all in it, the outer ones first. Names that would lead out of it are left out."""
        top = folder.strip("/")
        return [("/" + n, m.isdir()) for n, m in sorted(self.info.items()) if (n == top or n.startswith(top + "/")) and ".." not in n.split("/")]

    def put(self, path):
        """Write one of them back with its owner and its rights. The accounts are looked up by name, because their numbers differ between computers."""
        m, full = self.info[path.lstrip("/")], P(path)
        if os.path.islink(full):
            raise GpuError(f"{path} is a link here, so nothing was written there.")
        if m.isdir():
            os.makedirs(full, exist_ok=True)
        else:
            os.makedirs(os.path.dirname(full), exist_ok=True)
            new = full + ".new"
            with open(new, "wb", opener=lambda p, how: os.open(p, how | os.O_NOFOLLOW, 0o600)) as f:
                f.write(self.data[m.name])
                f.flush()
                os.fsync(f.fileno())
            os.replace(new, full)
        if os.geteuid() == 0:
            os.chown(full, _number(pwd.getpwnam, m.uname, "pw_uid"), _number(grp.getgrnam, m.gname, "gr_gid"))
        os.chmod(full, m.mode & 0o777)


def _number(look, name, field):
    """The number of an account or a group here. Root's when there is none of that name: libvirt hands the file to the right one when the VM starts."""
    try:
        return getattr(look(name), field)
    except KeyError:
        return 0


# ---------------------------------------------------------------- bringing back

def clean_plan(plan, now):
    """A passthrough setup from a backup, with nothing in it that root would trust blindly. now: the setup that this VM has here, or None.
    The person's own hooks for libvirt, which a setup can have put aside, run as root. So they only stay when they are the ones from here."""
    if not isinstance(plan, dict):
        raise GpuError("A passthrough setup in the backup is damaged.")
    keep = plan.get("mode") == "keep"           # a VM whose hardware was set up elsewhere, see show_picture()
    out = gpu.check_plan_input({**plan, "mode": "switch"})
    out["mode"] = "keep" if keep else "switch"
    for k, kind in (("vm", str), ("known", dict), ("saved", dict), ("helper", bool), ("helper_version", str), ("drivers", str), ("own_hook", bool)):
        if isinstance(plan.get(k), kind):
            out[k] = plan[k]
    out.setdefault("vm", "")
    if out.get("window"):
        out["window"].pop("private", None)      # answered by whether there is a number for the private network
        link = plan["window"].get("link")
        if isinstance(link, int) and 2 <= link <= 250:
            out["window"]["link"] = link
        out["window"]["uid"] = int(os.environ.get("PKEXEC_UID") or os.environ.get("SUDO_UID") or 0)
    out["hooks"] = (now or {}).get("hooks", {})
    return out


def bring_passthrough(kept, uuids, conn):
    """The passthrough setups of these VMs become those of the backup, also when that means none. Returns whether the computer has to be restarted."""
    now, then = gpu.load_plans(), kept.json(gpu.PLANS, {})
    new = {u: p for u, p in now.items() if u not in uuids}
    for u in uuids:
        if os.path.exists(gpu.state_path(u)):
            raise GpuError(f"Shut down {now.get(u, {}).get('vm') or 'the VM'} first. It has hardware of this computer now.")
        if u in then:
            new[u] = clean_plan({**then[u], "uuid": u}, now.get(u))
    if new == now:
        return False
    devs = gpu.scan()
    for u in uuids:
        for path in new.get(u, {}).get("rom", {}).values():      # check_plan_input() has seen to it that it is one of ours
            if path.lstrip("/") in kept.data and not os.path.exists(P(path)):
                kept.put(path)
        first = f"{OURS}/backup/{u}.xml"         # the VM as it was before its first setup
        if u in new and first.lstrip("/") in kept.data and not os.path.exists(P(first)):
            os.makedirs(P(OURS + "/backup"), mode=0o700, exist_ok=True)
            kept.put(first)
        if u in new and (gone := set(new[u]["devices"]) - set(gpu.in_place(new[u], devs))):
            log(f"{new[u]['vm']}: this computer does not have the hardware at {', '.join(sorted(gone))}. Set up passthrough for this VM again.")
    gpu.link_network(conn, new)
    reboot = gpu._commit(new, devs, gpu.system_files(new, devs))
    log("The passthrough setups are back.")
    return reboot


def bring_vm_memory(kept, uuids, nvram):
    """What the firmware and the TPM of these VMs remembered. nvram: the paths of their firmware's files. What is there now is kept beside it."""
    for path in [p for p in nvram if re.fullmatch(re.escape(NVRAM) + r"/[^/]+", p) and not os.path.basename(p).startswith(".")]:
        if path.lstrip("/") in kept.data:
            _aside(path)
            kept.put(path)
    for u in uuids:
        for path, folder in kept.below(f"{SWTPM}/{u}"):
            if not folder:
                _aside(path)
            kept.put(path)


def _aside(path):
    """Keep the file that is about to be replaced, unless it was kept once already: the first one is the one that somebody may want back."""
    if os.path.isfile(P(path)) and not os.path.lexists(P(path) + ".before-restore"):
        os.link(P(path), P(path) + ".before-restore")


def bring_extras(kept, conn):
    """The settings for hardware that belong to no single VM."""
    before = gpu.load_shares()
    shares = {u: n for u, n in kept.json(gpu.SHARES, {}).items() if gpu.UUID_RE.match(u) and isinstance(n, int) and 2 <= n <= 250}
    if shares and not before:
        write(gpu.SHARES, json.dumps(shares) + "\n", 0o644)
        gpu.link_network(conn, gpu.load_plans())
    for name in PLAIN:
        if f"{OURS}/{name}".lstrip("/") in kept.data:
            kept.put(f"{OURS}/{name}")
    # The service builds its links to other computers again, and shares what was shared. It names accounts and not their numbers, which can be others now
    if f"{OURS}/usb-links.json".lstrip("/") in kept.data and os.path.isdir("/run/systemd/system"):
        gpu.run("systemctl", "restart", "virtmenu-usb.service")
    reboot = False
    if kept.flags.get("awake") and not os.path.exists(P(gpu.AWAKE_CONF)):
        reboot = gpu.keep_awake(True)
    if kept.flags.get("inside") and not os.path.exists(P(gpu.INSIDE_CONF)):
        from . import nested
        nested.limit(True)
    if kept.flags.get("wheel"):
        gpu.wheel(True)
    log("The settings for hardware are back.")
    return reboot


def bring_screen(kept):
    """The way to this computer's own screen, with its login. On another computer it gets a certificate of its own, since that one says which computer it is."""
    from . import reach
    login = kept.flags.get("vnc") and kept.text(reach.SECRET)
    if not login and not kept.flags.get("screen"):
        return
    same = kept.about.get("board") and kept.about["board"] == read(BOARD)
    for path in (reach.SETTINGS, *((reach.SECRET,) if login else ()), *((reach.CERT, reach.KEY) if same else ())):
        if path.lstrip("/") in kept.data:
            kept.put(path)
    if login and not (read(reach.CERT) and read(reach.KEY)):
        reach.certificate(reach.CERT, reach.KEY)
    reach.resume()
    log("This computer's screen can be reached as before: " + " and ".join(filter(None, (login and "with its login", reach.settings().get("near") and "by the computers joined with Connect"))) + "."
        if login or reach.settings().get("near") else "This computer's screen stays hidden from other computers, as before.")


def bring_account(kept):
    """The account through which other computers manage the VMs here, with the keys that it lets in. The account is made first, because its number can be another one now."""
    from . import ssh_server, ssh_there
    if not kept.flags.get("account"):
        return
    ssh_server.turn_on()
    try:
        ssh_there.make_account()
    except ssh_there.Trouble as e:
        raise GpuError(str(e)) from e
    for path, _folder in kept.below(SHARE_HOME):
        if path == SHARE_HOME or re.fullmatch(re.escape(SHARE_HOME) + r"/(\.ssh(/[\w.-]+)?|computers\.json|desk\.pub)", path):
            kept.put(path)
    if distro.family() != "debian":             # SELinux only lets the SSH server read files with the right label
        gpu.run("restorecon", "-RF", SHARE_HOME)
    if f"{OURS}/pairing".lstrip("/") in kept.data:
        ssh_server.pairing_port(True)
    log("Other computers can manage the VMs here again.")


def _found(fn):
    """What fn gives, or None when libvirt says no, such as for a VM that is not there."""
    import libvirt
    try:
        return fn()
    except libvirt.libvirtError:
        return None


def bring(ask):
    """Root: bring back what was chosen. ask: {"system": the tar in base64, "vms": uuids, "nvram": paths, "extras", "screen", "account": bool}.
    One part that fails does not keep the others from coming back. Returns (whether the computer has to be restarted, what went wrong)."""
    try:
        kept = Kept(base64.b64decode(ask["system"], validate=True))
        uuids, nvram = [u for u in ask.get("vms", []) if gpu.UUID_RE.match(u)], [str(p) for p in ask.get("nvram", [])]
    except (KeyError, TypeError, binascii.Error) as e:
        raise GpuError("The answers did not arrive.") from e
    reboot, wrong = False, []

    def part(what, fn):
        nonlocal reboot
        try:
            reboot = bool(fn()) or reboot
        except Exception as e:                  # whatever it is, the person hears of it below, and the rest goes on
            wrong.append(" ".join(f"{what} did not come back: {e}".split()))
    if uuids:
        conn = gpu.connect()
        for u in uuids:                         # before anything changes: a running VM has its files open
            dom = _found(lambda u=u: conn.lookupByUUIDString(u))
            if dom is not None and dom.isActive():
                raise GpuError(f"Shut down {dom.name()} first. Nothing was changed.")
        part("What the firmware and the TPM of the VMs remember", lambda: bring_vm_memory(kept, uuids, nvram))
        part("Passthrough", lambda: bring_passthrough(kept, uuids, conn))
    if ask.get("extras"):
        part("Settings for hardware", lambda: bring_extras(kept, gpu.connect()))
    if ask.get("screen"):
        part("This computer's screen for others", lambda: bring_screen(kept))
    if ask.get("account"):
        part("VMs for other computers", lambda: bring_account(kept))
    return reboot, wrong
