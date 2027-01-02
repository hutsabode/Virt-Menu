"""What has to be done to the files of an account so that computers can reach each other with SSH keys, and so that libvirt answers there.

connect.py uses this file in two ways: it calls it for this computer, and it sends its text through SSH to run it on another one. So there is one place
that knows how a key is made and allowed, and nothing has to be installed on the other computer first. For the same reason it needs nothing but Python's
own library: no other part of virtual-virtman, no GTK and no libvirt module. Python is there wherever virt-manager is.

The words: a key has a secret half, which never leaves the computer that made it, and a public half. A computer lets in whoever has the secret half of
a key whose public half is in its file authorized_keys."""
import base64
import glob
import json
import os
import pwd
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse

MARK = "VIRTMENU-ANSWER "                       # in front of the answer, because a computer can print a greeting of its own before it
STEP = "VIRTMENU-STEP "                         # in front of a line for the terminal in the window, which shows each step while it happens, see step()
KEY = "virtmenu_ed25519"                        # a key only for this, so that it can be replaced or taken back without touching the person's own keys
ACCOUNT = "virtmenu"                            # an account only for this: it lets others manage the VMs, has no password, and goes with one command
# Its folder. Its files for the desktop here are in it, too, see board(). It must not be /var/lib/virtmenu: that has the driver discs of this program and belongs to root, so the
# account could not write there, and deleting the account with its folder would take the discs away from the VMs.
HOME = "/var/lib/virtmenu-share"
KNOWN = "virtmenu_known_hosts"                  # the keys of the computers, apart from the person's own known_hosts, which nothing here ever writes to
CONFIG = "virtmenu_config"                      # our part of SSH's settings. The person's own file only gets one line, which includes it
PARTS = "/usr/local/lib/virtmenu/parts.json"    # which parts are here, see put_part()
PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"       # a login through SSH often lacks the folders with the services
# The text of this file, to hand it on. When it was sent somewhere, it has no file there, and whoever sent it has put the text in already.
if "SOURCE" not in globals():
    with open(__file__, encoding="utf-8") as _f:
        SOURCE = _f.read()
PACKAGES = {"apt-get": ["install", "-y", "-q", "libvirt-daemon-system", "libvirt-clients", "qemu-system-x86", "qemu-utils"],
            "dnf": ["install", "-y", "-q", "libvirt-daemon-kvm", "libvirt-client", "qemu-kvm"],
            "zypper": ["--non-interactive", "install", "libvirt-daemon-qemu", "libvirt-client", "qemu-x86"],
            "pacman": ["-S", "--noconfirm", "--needed", "libvirt", "qemu-base", "dnsmasq"]}


class Trouble(Exception):
    """Something that the person has to know. kind: a word for the program, see connect.Trouble."""

    def __init__(self, kind, text):
        super().__init__(text)
        self.kind = kind


SEE = None                                      # who hears of each step: a function of (kind, text), or None


def step(kind, text):
    """Tell what happens now. kind: "head" for a new part of the job, "cmd" for a command, "out" for what it printed, "ok" for something that is as it should be, or
    "note". Never with a password: those only go through pipes, and nothing that goes into a pipe is told."""
    if SEE:
        SEE(kind, text)


def print_step(kind, text):
    """step() on another computer: a line of its own, which pour() on this side picks out of the output. In one piece, because several threads write."""
    sys.stdout.write(STEP + json.dumps([kind, text]) + "\n")
    sys.stdout.flush()


def pour(cmd, timeout, put=None, env=None, see=None, live=False):
    """Run a program and return (exit code, output, errors), like subprocess.run(), but tell of the steps in its output at once and not only when it has ended. see: who
    hears of them. live: tell also every other line of the output, for what takes minutes. put: what it reads. Raises FileNotFoundError and TimeoutExpired."""
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE if put is not None else subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace",
                         env=env, start_new_session=True)
    out, err = [], []

    def read(stream, keep, shown):
        for line in stream:
            if line.startswith(STEP):
                try:
                    kind, text = json.loads(line[len(STEP):])
                except ValueError:              # another computer can print anything
                    continue
                if see:
                    see(str(kind), str(text))
                continue
            keep.append(line)
            if shown:
                see("out", line.rstrip())

    def write():
        try:
            p.stdin.write(put)
            p.stdin.close()
        except OSError:                         # it ended without reading
            pass
    jobs = [threading.Thread(target=read, args=(p.stdout, out, live and see), daemon=True), threading.Thread(target=read, args=(p.stderr, err, False), daemon=True)]
    if put is not None:                         # beside the reading, or both sides could wait for each other
        jobs.append(threading.Thread(target=write, daemon=True))
    for t in jobs:
        t.start()
    try:
        p.wait(timeout)
    except subprocess.TimeoutExpired:
        p.kill()
        p.wait()
        raise
    for t in jobs:                              # a service that it started can keep the output open for ever
        t.join(5)
    return p.returncode, "".join(out), "".join(err)


def run(cmd, timeout=60, put=None, show=None, live=False):
    """Run a program and return (exit code, output, errors). Its words are English, because they are compared. It never gets a terminal to ask anything.

    show: how the step is told, in place of the command itself. "" tells nothing, for what only looks something up. live: see pour()."""
    show = shlex.join(cmd) if show is None else show
    if show:
        step("cmd", show)
    env = dict(os.environ, LC_ALL="C", PATH=f"{os.environ.get('PATH', '')}:{PATH}", DEBIAN_FRONTEND="noninteractive")
    try:
        got = pour(cmd, timeout, put, env, SEE, live)
    except FileNotFoundError:
        got = 127, "", f"{cmd[0]} is not installed"
    except subprocess.TimeoutExpired:
        got = 124, "", f"{cmd[0]} did not finish in time"
    if show and got[0]:
        told_wrong(got[2])
    return got


def told_wrong(err):
    """The last lines of what a command said when it failed."""
    for line in err.strip().splitlines()[-6:]:
        step("out", line)


def there(name):
    """Whether a program is installed."""
    return shutil.which(name, path=f"{os.environ.get('PATH', '')}:{PATH}")


# ---------------------------------------------------------------- files

def folder():
    """The account's folder for SSH. The server ignores all keys when others could write there, so its rights are put right as well."""
    path = os.path.expanduser("~/.ssh")
    os.makedirs(path, mode=0o700, exist_ok=True)
    if os.stat(path).st_mode & 0o022:
        os.chmod(path, 0o700)
    return path


def read(path):
    try:
        with open(path, encoding="utf-8", errors="surrogateescape") as f:
            return f.read()
    except FileNotFoundError:
        return ""


def write(path, text, mode=0o600):
    """Exchange a file in one step, so that a crash never leaves half of it. Half of an authorized_keys could lock the person out."""
    path = os.path.realpath(path)               # some people keep these files elsewhere and have only a link here, which has to stay
    try:
        mode = os.stat(path).st_mode & 0o7777 & ~0o022
    except FileNotFoundError:
        pass
    new = f"{path}.virtmenu-{os.getpid()}"
    with open(new, "w", encoding="utf-8", errors="surrogateescape", opener=lambda p, flags: os.open(p, flags, 0o600)) as f:
        f.write(text)
        os.fchmod(f.fileno(), mode)
    os.replace(new, path)
    if there("restorecon"):                     # Fedora's SELinux only lets the SSH server read files with the right label
        run(["restorecon", "-F", path], show="")


# ---------------------------------------------------------------- the key of this account

def public_of(path):
    """The public half, worked out from the secret one. "" when that is missing, damaged, or locked with a passphrase, which nobody could type in the background."""
    if not os.path.isfile(path):
        return ""
    if os.stat(path).st_mode & 0o077:           # SSH refuses a secret that others may read
        os.chmod(path, 0o600)
    code, out, _err = run(["ssh-keygen", "-y", "-P", "", "-f", path], show="")
    return " ".join(out.split()[:2]) if code == 0 else ""


def make_key(path=""):
    """The public half of this account's key for virtual-virtman. Without a key that works, it makes one. Returns (the public half, whether it is new)."""
    path = path or os.path.join(folder(), KEY)
    comment = f"virtmenu {os.environ.get('USER') or os.getuid()}@{socket.gethostname()}"
    public = public_of(path)
    if public:
        if read(path + ".pub").split()[:2] != public.split():
            write(path + ".pub", f"{public} {comment}\n", 0o644)
        return f"{public} {comment}", False
    if os.path.lexists(path):                   # never deleted: only the person can know what it is
        os.rename(path, f"{path}.broken-{int(time.time())}")
    code, _out, err = run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", comment, "-f", path])
    if code:
        raise Trouble("key", f"No SSH key could be made: {err.strip()}")
    return f"{public_of(path)} {comment}", True


def allow(publics, drop=()):
    """Let the owners of these keys into this account, and no longer those of drop. Everything else in the file stays as it is. Returns how many were new."""
    path = os.path.join(folder(), "authorized_keys")
    old = read(path)
    gone = {p.split()[1] for p in drop}
    lines = [x for x in old.splitlines() if not gone & set(x.split())]
    have = {word for x in lines if not x.lstrip().startswith("#") for word in x.split()}
    new = [p for p in publics if p.split()[1] not in have]
    text = "".join(x + "\n" for x in [*lines, *new])
    if text != old:
        write(path, text)
    home = os.path.expanduser("~")
    if os.stat(home).st_mode & 0o022:           # the server's rule StrictModes: it ignores the keys when others may write in the home folder
        os.chmod(home, os.stat(home).st_mode & 0o7777 & ~0o022)
    return len(new)


# ---------------------------------------------------------------- the ways to other computers

def spelled(host, port):
    """How known_hosts names a computer."""
    return host if int(port) == 22 else f"[{host}]:{port}"


def same_place(names, address):
    """The first of the names that leads to this address from here, or the address. A name goes on working when the router gives out another address."""
    for n in names:
        try:
            if address in {x[4][0] for x in socket.getaddrinfo(n, None, socket.AF_INET)}:
                return n
        except (OSError, UnicodeError):
            pass
    return address


def know(hosts, port, keys):
    """Note the keys by which a computer proves who it is, so that the first connection has nothing to ask. They come from the computer itself, over a
    connection that was logged in, so they replace what was noted before."""
    if not keys:
        return
    path = os.path.join(folder(), KNOWN)
    names = {spelled(h, port) for h in hosts}
    old = "".join(x + "\n" for x in read(path).splitlines() if not names & set(x.split(" ")[0].split(",")))
    write(path, old + "".join(f"{','.join(spelled(h, port) for h in hosts)} {k}\n" for k in keys), 0o644)


def write_ways(ways):
    """Our part of SSH's settings: for these computers and accounts, this key and no other. ways: {(account, "name,address"): None}.

    Every program that uses SSH gets this, so virt-manager and virsh reach the computers without a password, too. The two lines about ServerAlive make a
    connection end after half a minute when a computer was turned off. Otherwise the list would show its VMs as they were last."""
    lines = ["# Written by virtual-virtman, see its page Connect. It writes this file anew, so put your own settings into the file config.\n"]
    for user, hosts in sorted(ways):
        lines.append(f"Match originalhost {hosts} user {user}\n    IdentityFile ~/.ssh/{KEY}\n    IdentityFile ~/.ssh/{KEY}.old\n    IdentitiesOnly yes\n    UserKnownHostsFile ~/.ssh/{KNOWN} ~/.ssh/known_hosts\n    ConnectTimeout 8\n"
                     "    ServerAliveInterval 10\n    ServerAliveCountMax 3\n")
    write(os.path.join(folder(), CONFIG), "".join(lines))
    own, line = os.path.join(folder(), "config"), f"Include {CONFIG}"
    text = read(own)
    if line not in [x.strip() for x in text.splitlines()]:      # at the top, because further down it would belong to the computer named above it
        write(own, f"# virtual-virtman's connections\n{line}\n\n{text}")


def read_ways():
    return {(m[2], m[1]): None for m in re.finditer(r"^Match originalhost (\S+) user (\S+)$", read(os.path.join(folder(), CONFIG)), re.M)}


def add_ways(ways):
    """Get ready to reach these computers. ways: [dict(names, address, port, user, keys)]. Returns libvirt's address for each."""
    have, out = read_ways(), []
    for w in ways:
        host = same_place(w["names"], w["address"])
        hosts = list(dict.fromkeys([host, w["address"]]))
        for user, old in [k for k in have if k[0] == w["user"] and set(k[1].split(",")) & set(hosts)]:
            del have[(user, old)]
        have[(w["user"], ",".join(hosts))] = None
        know(hosts, w["port"], w.get("keys") or ())
        port = "" if int(w["port"]) == 22 else f":{w['port']}"
        out.append(f"qemu+ssh://{urllib.parse.quote(w['user'], safe='')}@{host}{port}/system")
    write_ways(have)
    return out


def reaches(uri):
    """(account, address) of a connection, to see whether two that are spelled differently lead to the same place."""
    u = urllib.parse.urlparse(uri)
    try:
        return u.username, socket.gethostbyname(u.hostname or "")
    except (OSError, UnicodeError):
        return u.username, u.hostname


def add_connections(found):
    """Put computers into the list of virtual-virtman on this computer. found: {libvirt's address: name}. A window that is open there takes them over by itself, see
    App.look_for_shared(). Nothing is ever taken out."""
    path = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "virtmenu", "config.json")
    text = read(path)
    try:
        cfg = json.loads(text or "{}")
    except ValueError as e:
        raise Trouble("config", "virtual-virtman's settings there can't be read, so nothing was added to them.") from e
    have = cfg.get("connections", ["qemu:///system"])
    known = {reaches(u) for u in have if "+ssh:" in u}
    new = {u: n for u, n in found.items() if u not in have and reaches(u) not in known}
    if new:
        cfg["connections"], cfg["computers"] = [*have, *new], {**cfg.get("computers", {}), **new}
        os.makedirs(os.path.dirname(path), exist_ok=True)
        write(path, json.dumps(cfg, indent=1))
    return list(new)


# ---------------------------------------------------------------- libvirt

def libvirt():
    """How libvirt is here for this account: ("ok", number of VMs), or what is wrong with it: ("missing" | "stopped" | "rights" | "other", its own words)."""
    if not there("virsh") or not (there("libvirtd") or there("virtqemud")):
        return "missing", ""
    code, out, err = run(["virsh", "-c", "qemu:///system", "list", "--all", "--name"], 30)
    if code == 0:
        return "ok", len(out.split())
    err = err.strip()
    if re.search(r"(?i)denied|authenti|authoriz|polkit", err):
        return "rights", err
    return ("stopped" if re.search(r"(?i)no such file|refused|did not finish", err) else "other"), err


def as_root(cmd, password, timeout=60, show=None, live=False):
    """Run a command as the administrator. The password goes in through a pipe, so it is in no list of programs. show and live: see run()."""
    if os.geteuid() == 0:
        return run(cmd, timeout, show=show, live=live)
    show = shlex.join(["sudo", *cmd]) if show is None else show
    if show:                                    # told once, although it can take two tries
        step("cmd", show)

    def told(got):
        if show and got[0]:
            told_wrong(got[2])
        return got
    got = run(["sudo", "-n", *cmd], timeout, show="", live=live)       # some accounts need no password, and our own one may run a few commands that way, see make_account()
    if got[0] == 0 or not re.search(r"(?m)^sudo(-rs)?: .*(password|not allowed|interact|authenti|terminal)|not in the sudoers|may not run|I'm afraid", got[2]):
        return told(got)
    if not password:
        raise Trouble("sudo", "This needs the administrator's rights on that computer, and so the password of the account.")
    code, _out, err = run(["sudo", "-S", "true"], 30, password + "\n", show="")
    if code:
        raise Trouble("sudo", "This account may not act as administrator there, or its password is another one. That computer says: " + (err.strip().splitlines() or ["nothing"])[-1])
    return told(run(["sudo", "-S", *cmd], timeout, password + "\n", "", live))


def services():
    """The services that let libvirt answer, as this system has them. Ubuntu has one for everything, and Fedora and openSUSE one for each part."""
    exists = lambda unit: run(["systemctl", "cat", unit], show="")[0] == 0
    if exists("virtqemud.socket") and not there("apt-get"):
        return [u for u in ("virtqemud.socket", "virtnetworkd.socket", "virtstoraged.socket", "virtnodedevd.socket", "virtproxyd.socket") if exists(u)]
    return ["libvirtd.service"]


def mend_libvirt(install, password):
    """Bring libvirt to the point where this account may use it. Returns what was done, in words. install: whether the person has agreed that programs are installed."""
    step("head", "Looking at libvirt, which runs the VMs")
    did, state, words = [], *libvirt()
    if state == "missing":
        tool = next((t for t in PACKAGES if there(t)), "")
        if not install or not tool:
            raise Trouble("missing", "libvirt, which runs the VMs, is not installed there." + ("" if tool else " virtual-virtman does not know this system's way to install it."))
        if tool == "apt-get":                   # old lists name packages that the servers no longer have
            as_root(["apt-get", "update", "-q"], password, 300, live=True)
        code, out, err = as_root([tool, *PACKAGES[tool]], password, 1500, live=True)
        if code:
            raise Trouble("missing", f"libvirt could not be installed there: {(err.strip() or out.strip())[-500:]}")
        did.append("installed libvirt")
        state, words = libvirt()
    if state == "stopped":
        for unit in services():
            code, _out, err = as_root(["systemctl", "enable", "--now", unit], password, 90)
            if code:
                raise Trouble("stopped", f"libvirt does not run there and could not be started: {err.strip()[-500:]}")
        did.append("started libvirt")
        state, words = libvirt()
    if state == "rights":
        user = run(["id", "-un"], show="")[1].strip()
        if user not in run(["getent", "group", "libvirt"], show="")[1].strip().rpartition(":")[2].split(","):
            code, _out, err = as_root(["usermod", "-aG", "libvirt", user], password)
            if code:
                raise Trouble("rights", f"The account {user} may not manage VMs there, and could not get the right to: {err.strip()[-300:]}")
            did.append(f"gave {user} the right to manage VMs")
        # It counts from the next login on. connect.py logs in once more anyway.
    if state == "ok":
        step("ok", "libvirt runs, and this account may use it")
    return did


# ---------------------------------------------------------------- the whole job

def host_keys():
    """The public keys by which this computer's SSH server proves who it is."""
    return [" ".join(read(p).split()[:2]) for p in sorted(glob.glob("/etc/ssh/ssh_host_*_key.pub"))]


def why_no_key(password):
    """What the SSH server here has against keys, for when it took the password but not the key."""
    try:
        _code, out, _err = as_root(["sshd", "-T"], password, show="")
        _code, log, _err = as_root(["journalctl", "-q", "--no-pager", "-o", "cat", "-n", "40", "-u", "ssh", "-u", "sshd"], password, show="")
    except Trouble:
        return ""
    rules = dict(x.split(" ", 1) for x in out.splitlines() if " " in x)
    if rules.get("pubkeyauthentication") == "no":
        return "Its SSH server has keys turned off: PubkeyAuthentication is no in /etc/ssh/sshd_config."
    if ".ssh/authorized_keys" not in rules.get("authorizedkeysfile", ".ssh/authorized_keys"):
        return f"Its SSH server looks for keys in another file: {rules['authorizedkeysfile']}."
    if any(k in rules for k in ("allowusers", "allowgroups", "denyusers", "denygroups")):
        return "Its SSH server has rules about who may log in: " + ", ".join(f"{k} {rules[k]}" for k in ("allowusers", "allowgroups", "denyusers", "denygroups") if k in rules) + ". They are in /etc/ssh/sshd_config."
    said = [x for x in log.splitlines() if re.search(r"(?i)refused|bad owner|not allowed|failed", x)]
    return f"Its SSH server says: {said[-1]}" if said else ""


def make_account():
    """The account through which other computers manage the VMs here. It may use libvirt, and with sudo only start libvirt's services and the one for this computer's own screen. Returns what was done. Only for root.

    It has no password, so only a key gets in. That does not make it harmless: whoever may manage all VMs can also give a VM this computer's disks."""
    did = []
    step("head", f"Looking at the account {ACCOUNT}, which manages the VMs for the other computers")
    try:
        pwd.getpwnam(ACCOUNT)
        step("ok", f"The account {ACCOUNT} is there")
    except KeyError:
        code, _out, err = run(["useradd", "--system", "--user-group", "--create-home", "--home-dir", HOME, "--shell", "/bin/sh", "--comment", "virtual-virtman on other computers", ACCOUNT])
        if code:
            raise Trouble("account", f"The account {ACCOUNT} could not be created there: {err.strip()[-300:]}") from None
        run(["usermod", "-p", "*", ACCOUNT])    # no password fits this. Without it the account counts as locked, and some servers then refuse its key, too
        did.append(f"created the account {ACCOUNT}")
    who = pwd.getpwnam(ACCOUNT)                 # useradd leaves a folder alone that was there before, such as after an account that was deleted without its folder
    os.makedirs(HOME, exist_ok=True)
    os.chown(HOME, who.pw_uid, who.pw_gid)
    os.chmod(HOME, 0o755)                       # the desktop's account reads the list there. The key files are in a folder of their own, which is closed
    if run(["getent", "group", "libvirt"], show="")[0]:
        raise Trouble("account", "There is no group libvirt on that computer, so the account can't get the right to manage VMs. Choose root instead.")
    code, _out, err = run(["usermod", "-aG", "libvirt", ACCOUNT])
    if code:
        raise Trouble("account", f"The account {ACCOUNT} could not get the right to manage VMs: {err.strip()[-300:]}")
    write_rules()
    return did


def write_rules():
    """What our account may do as root without a password: start libvirt, and the commands that the parts here name, see put_part(). Written anew each time, so a rule goes with its part."""
    rules, tool, ours = "/etc/sudoers.d/virtmenu", there("systemctl"), "/usr/sbin/virtmenu-gpu"
    if not os.path.isdir("/etc/sudoers.d"):
        return
    may = [f"{tool} enable --now {u}" for u in services()] if tool else []
    if os.path.exists(ours):                    # the package of virtual-virtman has the same as the part "screen"
        may += [f"{ours} reach near-ask", f"{ours} reach why"]
    may += [rule for part in parts().values() for rule in part.get("rules", ())]
    text = ("# Written by virtual-virtman: its account may start libvirt when that does not run, and use the parts that virtual-virtman has put here. Nothing else.\n" +
            "".join(f"{ACCOUNT} ALL=(root) NOPASSWD: {x}\n" for x in dict.fromkeys(may)))
    if read(rules) != text:
        write(rules + "~", text, 0o440)         # sudo skips names that end like this. A damaged file there can lock everyone out of sudo, so it is checked first
        if run(["visudo", "-cf", rules + "~"])[0] == 0:
            os.rename(rules + "~", rules)
        else:
            os.unlink(rules + "~")


# ---------------------------------------------------------------- parts: small programs that work here without the package of virtual-virtman

# A part is what one job needs on this computer, such as showing its screen. The virtual-virtman that connects sends it along, so nothing is downloaded, and it describes itself:
# {"name", "title", "version", "arch": the processor it is made for or "", "files": {path: [mode, base64]}, "units": systemd's units, "start" and "stop": commands to run as
# root after it was put here and before it goes, "rules": commands that our account may run with sudo}. All of it but the name, the version and the files may be left out.

def parts():
    """The parts that are here: {name: what put_part() has noted}."""
    try:
        got = json.loads(read(PARTS) or "{}")
        return got if isinstance(got, dict) else {}
    except ValueError:
        return {}


def note_parts(now):
    os.makedirs(os.path.dirname(PARTS), exist_ok=True)
    write(PARTS, json.dumps(now, indent=1), 0o644)


def answers(path):
    """Whether a program listens behind a socket file. The file alone can be left over from one that has ended."""
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(3)
            s.connect(path)
        return True
    except PermissionError:                     # not for this account, but it is there
        return True
    except OSError:
        return False


def calls_home():
    """Where the MeshCentral agent here calls, or "" without one. Whoever may not read its settings still sees that it is there."""
    for path in glob.glob("/usr/local/mesh_services/*/*.msh") + glob.glob("/usr/local/mesh_services/*/*/*.msh"):
        return next((x.split("=", 1)[1].strip() for x in read(path).splitlines() if x.startswith("MeshServer=")), "") or "unknown"
    return "unknown" if os.path.exists("/usr/local/mesh_services/meshagent") else ""


def look_parts():
    """What virtual-virtman has to know before it sends a part. Everybody may ask. near: whether the package here can show the screen, which it can since 1.85."""
    code, out, _err = run(["virtmenu-gpu", "reach", "show"], 20, show="")
    try:                                        # what reach.py has noted, also when it came as a part
        screen = json.loads(read("/etc/virtmenu/reach.json") or "{}")
    except ValueError:
        screen = {}
    return {"parts": {k: v.get("version", "") for k, v in parts().items()}, "package": os.path.exists("/usr/sbin/virtmenu-gpu"), "near": code == 0 and '"near"' in out,
            "usb": answers("/run/virtmenu-usb/door"), "usb_own": os.path.exists("/usr/lib/systemd/system/virtmenu-usb.socket"),      # the second: the package here brings it
            "screen": answers("/run/virtmenu-reach/vnc"),
            "port": screen.get("port") if screen.get("vnc") else 0,             # the one that is open for other VNC viewers
            "mesh": calls_home(), "host": socket.gethostname().split(".")[0],
            "group": "libvirt" if run(["getent", "group", "libvirt"], show="")[0] == 0 else ACCOUNT, "arch": os.uname().machine}


def put_part(part):
    """Put a part on this computer, or a newer version of it, and start it. Only for root."""
    name, title = part["name"], part.get("title") or part["name"]
    step("head", f"Putting on: {title}")
    if part.get("arch") and part["arch"] != os.uname().machine:
        raise Trouble("part", f"{title} works only on computers with an {part['arch']} processor, and this one has {os.uname().machine}.")
    had, before = parts(), parts().get(name, {})
    if before.get("version") != part["version"]:
        for path, (mode, text) in part["files"].items():
            os.makedirs(os.path.dirname(path), mode=0o755, exist_ok=True)
            # Beside the old one and then in its place: a program that runs can't be written to, and nobody ever finds half a file
            with open(path + "~", "wb") as f:
                f.write(base64.b64decode(text))
            os.chmod(path + "~", mode)
            os.replace(path + "~", path)
        for path in set(before.get("files", ())) - set(part["files"]):       # an older version had more
            forget_file(path)
        if there("restorecon"):
            run(["restorecon", "-F", *part["files"]], show="")
        step("ok", f"Copied {len(part['files'])} files")
    note_parts({**had, name: {"title": title, "version": part["version"], "files": list(part["files"]), "units": part.get("units", []), "stop": part.get("stop", []), "rules": part.get("rules", [])}})
    if run(["getent", "passwd", ACCOUNT], show="")[0] == 0:       # without it, root manages the VMs and needs no rules
        write_rules()
    if part.get("units"):
        run(["systemctl", "daemon-reload"])
        for unit in part["units"]:
            code, _out, err = run(["systemctl", "enable", unit])
            # A service with a socket is started by the first visitor
            if not code and (unit.endswith(".socket") or unit.replace(".service", ".socket") not in part["units"]):
                code, _out, err = run(["systemctl", "restart", unit])
            if code:
                raise Trouble("part", f"{title} was copied, but {unit} does not start: {err.strip()[-300:]}")
    run_all(part.get("start", ()), title)


def run_all(commands, title):
    """Run a part's commands. What the last line of an error says is what the person reads. One that needs a secret is {"cmd": the command, "put": what it reads}, because
    everybody on the computer can see the words of a command, and nobody what goes into it."""
    for cmd in commands:
        cmd, put = (cmd["cmd"], cmd["put"]) if isinstance(cmd, dict) else (cmd, None)
        code, out, err = run(cmd, 120, put)
        if code:
            raise Trouble("part", f"{title}: {((err.strip() or out.strip()).splitlines() or [f'{cmd[0]} ended with code {code}'])[-1][-400:]}")


def forget_file(path):
    """Delete a file of a part, and its folders when they are empty then."""
    try:
        os.unlink(path)
        os.removedirs(os.path.dirname(path))    # it stops at the first folder with something in it
    except OSError:                             # gone already, or something else is in that folder
        pass


def drop_part(name):
    """Take a part off this computer again. Only for root."""
    had = parts()
    part = had.pop(name, None)
    if not part:
        return
    step("head", f"Taking off: {part.get('title', name)}")
    for cmd in part.get("stop", ()):            # a fault in there must not keep the rest from going
        run(cmd, 120)
    for unit in part.get("units", ()):
        run(["systemctl", "disable", "--now", unit])
    for path in part.get("files", ()):
        shutil.rmtree(os.path.join(os.path.dirname(path), "__pycache__"), ignore_errors=True)
        forget_file(path)
    if part.get("units"):
        run(["systemctl", "daemon-reload"])
    note_parts(had)
    if os.path.exists("/etc/sudoers.d/virtmenu"):
        write_rules()


def drop_account():
    """Undo make_account(). Every computer that used it loses its way in. Only for root."""
    if os.path.exists("/etc/sudoers.d/virtmenu"):
        os.unlink("/etc/sudoers.d/virtmenu")
    # The other computers are mostly connected at this moment, and userdel refuses an account with running programs. So their way in goes first, or they would be back at once
    shutil.rmtree(os.path.join(HOME, ".ssh"), ignore_errors=True)
    for _ in range(5):
        run(["pkill", "-KILL", "-u", ACCOUNT])
        code, _out, err = run(["userdel", "-r", ACCOUNT])
        if code != 8:                           # 8: a program of it still runs
            break
        time.sleep(0.5)
    if code not in (0, 6, 12):                  # 6: there is none. 12: its folder was gone already
        raise Trouble("account", f"The account {ACCOUNT} could not be removed: {err.strip()}")


def board(ask):
    """What our own account does for the desktop here, whose files it may not touch: it puts the ways to the other computers into a file in its own folder. virtual-virtman
    looks there and takes them over, see ConnectPages.look_for_shared(). The other file is the desktop's public key, which was left there at the setup."""
    if ask.get("ways"):
        path = os.path.join(HOME, "computers.json")
        try:
            old = json.loads(read(path) or "[]")
        except ValueError:
            old = []
        new = {(w["user"], w["title"]) for w in ask["ways"]}
        write(path, json.dumps([w for w in old if (w["user"], w["title"]) not in new] + ask["ways"], indent=1), 0o644)
    return {"did": [], "public": read(os.path.join(HOME, "desk.pub")).strip()}


def on_board():
    """The ways that others have left here for this account: [dict], see add_ways(). Only for the account whose key is on the board, because the others let in no other one."""
    mine, theirs = read(os.path.expanduser(f"~/.ssh/{KEY}.pub")).split()[:2], read(os.path.join(HOME, "desk.pub")).split()[:2]
    if not mine or mine != theirs:
        return []
    try:
        return [w for w in json.loads(read(os.path.join(HOME, "computers.json")) or "[]") if set(w) >= {"names", "address", "port", "user", "keys", "title"} and
                all(re.fullmatch(r"[\w.:%-]+", x) and x[0] != "-" for x in (*w["names"], w["address"], w["user"]))]
    except (ValueError, TypeError):
        return []


def let_root_in(may):
    """Let root log in with a key. Ubuntu and Fedora do that by default, and only refuse root's password. Where somebody has turned root off altogether, a file of
    our own allows the key, and still no password. Returns what was done. Only for root.

    may: whether the person has agreed to that change. Without it, this only says that it is needed, and the window asks."""
    rules = lambda: dict(x.split(" ", 1) for x in run(["sshd", "-T"], show="")[1].splitlines() if " " in x)
    if rules().get("permitrootlogin") not in ("no", "forced-commands-only"):
        return []
    if not may:
        raise Trouble("root", "The settings of its SSH server refuse every login as root.")
    path = "/etc/ssh/sshd_config.d/00-virtmenu.conf"        # the first word counts for SSH, and the files there are read in the order of their names
    os.makedirs(os.path.dirname(path), exist_ok=True)
    write(path, "# Written by virtual-virtman, so that it can manage the VMs here as root. With a key only, never with a password.\nPermitRootLogin prohibit-password\n", 0o644)
    if run(["sshd", "-t"])[0] or rules().get("permitrootlogin") in ("no", "forced-commands-only"):
        os.unlink(path)
        raise Trouble("rootfile", "Its SSH server refuses root, and its settings in /etc/ssh/sshd_config don't let that be changed from here. Connect with the account itself instead.")
    for unit in ("ssh.service", "sshd.service"):
        run(["systemctl", "reload", unit])
    return ["let root log in with a key"]


def person():
    """Whose desktop this computer has: the account with the lowest number that a human uses. Root manages the VMs, but virtual-virtman runs in that account."""
    humans = sorted((p.pw_uid, p.pw_name) for p in pwd.getpwall() if 1000 <= p.pw_uid < 60000 and os.path.isdir(p.pw_dir) and not p.pw_shell.endswith(("nologin", "false")))
    return humans[0][1] if humans else "root"


def as_other(user, ask, password=""):
    """Let another account do a part of the job. The part goes into a file that only that account can read, and not into the command, which everyone on the
    computer could see. Administrator's rights are needed for this, so for anyone but root it goes through sudo."""
    fd, path = tempfile.mkstemp(prefix="virtmenu-")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump({**ask, "code": SOURCE}, f)
        start = [sys.executable or "python3", "-c", "import json,sys; a=json.load(open(sys.argv[1])); s=a.pop('code'); exec(compile(s,'virtmenu','exec'),{'SOURCE':s,'ASK':a,'__name__':'virtmenu_there'})", path]
        if user != "root":
            os.chown(path, pwd.getpwnam(user).pw_uid, -1)
            start = ["runuser", "-u", user, "--", *start]
        code, out, err = as_root(start, password, 1800, show="")
    finally:
        os.unlink(path)
    return found_in(out) or {"trouble": ["other", f"The part of {user} did not work there: {(err.strip() or out.strip() or f'exit code {code}')[-500:]}"]}


def found_in(text):
    """The answer in what a computer printed, or None."""
    return next((json.loads(x[len(MARK):]) for x in reversed(text.splitlines()) if x.startswith(MARK)), None)


def do(ask):
    """One account's part: its files, and libvirt. In the order in which one thing needs the other. A fault in one part keeps nothing from being reported,
    because the person needs to know what went well before it."""
    out = {"did": []}
    try:
        if ask.get("key"):
            out["public"], new = make_key()
            out["did"] += ["made an SSH key"] if new else []
        if ask.get("mend"):
            out["did"] += mend_libvirt(ask.get("install"), ask.get("password") or "")
        for part in ask.get("parts", ()):
            put_part(part)
        for name in ask.get("drop_parts", ()):
            drop_part(name)
        if ask.get("run"):                      # what a part shall do now, or the package of virtual-virtman in its place
            write_rules()                       # those of an account from before that version lack its commands
            run_all(ask["run"], ask.get("title", ""))
        if ask.get("account"):
            out["did"] += make_account()
            got = as_other(ACCOUNT, {"do": ask["account"]})
            if got.get("trouble"):
                raise Trouble(*got["trouble"])
        if ask.get("desk_key"):
            write(os.path.join(HOME, "desk.pub"), ask["desk_key"] + "\n", 0o644)
        if ask.get("allow") or ask.get("drop"):
            step("head", "Letting the key in")
            new = allow(ask.get("allow") or (), ask.get("drop") or ())
            if ask.get("allow"):
                step("ok", f"{run(['id', '-un'], show='')[1].strip()} lets in the key{'' if len(ask['allow']) == 1 else 's'} now" if new else "The key was allowed already")
            if os.geteuid() == 0:
                out["did"] += let_root_in(ask.get("let_root"))
        if ask.get("ways"):
            uris = add_ways(ask["ways"])
            out["connections"] = add_connections(dict(zip(uris, (w["title"] for w in ask["ways"]))))
        if ask.get("why_no_key"):
            out["why"] = why_no_key(ask.get("password") or "")
    except Trouble as e:
        out["trouble"] = [e.kind, str(e)]
    except OSError as e:                        # such as a full disk, or a home folder that can't be written
        out["trouble"] = ["files", f"Its files could not be changed: {e}"]
    if ask.get("mend") or ask.get("libvirt"):
        out["libvirt"], out["words"] = libvirt()
    return out


def answer(ask):
    """The whole job on one computer, from the account that logged in.

    ask["desk"]: what the account does whose desktop shows virtual-virtman. ask["manager"]: what the account does that manages the VMs, ask["as"]. ask["root"]: what root
    does, such as putting parts here. ask["look"]: only tell what is here, see look_parts(). The first two are two accounts unless the VMs are managed as the one that logs in. The desktop's comes first, because its key is left with our own account."""
    me = pwd.getpwuid(os.geteuid()).pw_name
    out = {"host": socket.gethostname().split(".")[0], "keys": host_keys(), "did": [], "account": me}
    if ask.get("look"):
        out["there"] = look_parts()
    for part, user in (("desk", me if me != "root" else person()), ("manager", ask.get("as") or me), ("root", "root")):
        if ask.get(part) is None:
            continue
        password = ask.get("password") or ""
        try:
            if user == ACCOUNT and me == ACCOUNT and part == "desk":
                out[part] = {**board(ask[part]), "user": user}
                continue
            if user == ACCOUNT and me != ACCOUNT:       # root installs libvirt, makes the account, and hands it the rest
                work = ask[part]
                got = as_other("root", {"do": {k: work[k] for k in ("mend", "install", "why_no_key") if k in work} | (
                    {"account": {"allow": work["allow"], "desk_key": out.get("desk", {}).get("public")}} if work.get("allow") else {})}, password)
                out["did"] += got.pop("did", [])
                out[part] = {**got, "user": user}
                if got.get("trouble"):
                    out["trouble"] = got["trouble"]
                    break
                continue
            # The desktop's account needs no password, because root starts its part. For root's part, the one that logged in goes through sudo with it
            got = do({**ask[part], "password": password}) if user == me else as_other(user, {"do": ask[part]}, password)
        except Trouble as e:
            got = {"trouble": [e.kind, str(e)]}
        out["did"] += got.pop("did", [])
        out[part] = {**got, "user": user}
        if got.get("trouble"):
            out["trouble"] = got["trouble"]
            break
    return out


if __name__ == "virtmenu_there":                # sent to another computer, or to another account, see connect.py and as_other()
    os.environ["HOME"] = pwd.getpwuid(os.geteuid()).pw_dir       # sudo can leave the one of the account before
    os.environ["USER"] = pwd.getpwuid(os.geteuid()).pw_name
    os.chdir("/")
    SEE = print_step
    step("note", f"{'Going on' if 'do' in ASK else 'Logged in'} as {os.environ['USER']} on {socket.gethostname().split('.')[0]}")          # noqa: F821
    print("\n" + MARK + json.dumps(do(ASK["do"]) if "do" in ASK else answer(ASK)))         # noqa: F821 (whoever starts this puts it there)
