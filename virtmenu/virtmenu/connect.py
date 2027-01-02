"""Connects this computer with others on the network, so that their VMs show here: logs in, sets up SSH keys and libvirt, and finds out what is wrong when a
connection fails. No GTK here. connect_pages.py is the person's side of it.

A login with a password happens once for each computer. It puts the public half of a key in place, and from then on every connection uses that key. The
password is kept nowhere. ssh_there.py does what is to be done on each computer."""
import collections
import getpass
import json
import os
import re
import socket
import subprocess
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

import libvirt

from . import core, network_scan, pairing, reach_kit, ssh_there
from .debug import log

try:
    from . import mesh_agent
except ImportError:                             # python3-websocket is missing. Everything else here works without it
    mesh_agent = None

ASKPASS = next((p for p in ("/usr/lib/virtmenu/virtmenu-askpass", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "virtmenu-askpass"))
                if os.path.exists(p)), "")
HERE = "127.0.0.1"                              # this computer, when the others are to reach it like any other one
START = "import json,sys; a=json.loads(sys.stdin.readline()); s=a.pop('code'); exec(compile(s,'virtmenu','exec'),{'SOURCE':s,'ASK':a,'__name__':'virtmenu_there'})"
own_files_lock = threading.Lock()               # several computers are set up at once, and each changes this account's files

# One computer to connect to. account: who logs in. manager: who manages the VMs there, which is root or the same account.
Target = collections.namedtuple("Target", "address name account manager port", defaults=("", "", "", 22))


class Trouble(core.HostError):
    """Why a computer could not be connected. kind: name, off, refused, changed, login, code, nopassword, closed, slow, python, sudo, missing, stopped, rights, root, rootfile, key, files,
    config or other. With some of them the window can ask the person for what is lacking, see connect_pages.ConnectPages.ask_for_more()."""

    def __init__(self, kind, text, asker=None):
        """asker: with the kind "code", the open question to a computer that shows a code now, see pairing.Asker."""
        super().__init__(text)
        self.kind, self.asker = kind, asker


def in_words(said, host, account, code=255, by_key=False):
    """What ssh's own words mean: Trouble. by_key: no password was tried. The first match counts, so what is special stands before what is general."""
    rules = [
        ("changed", r"IDENTIFICATION HAS CHANGED|Host key verification failed", "It proves its identity with another key than before. That happens after a new installation, or when its address now belongs to "
         "another computer. It can also mean that somebody pretends to be this computer, so nothing was sent to it."),
        ("name", r"Could not resolve|Name or service not known", f"Nobody on the network knows the name {host}. Check the spelling, or use its address."),
        ("refused", r"Connection refused", "It is on, but has no SSH server running. On that computer, type: sudo apt install openssh-server   (on Fedora: sudo systemctl enable --now sshd)"),
        ("off", r"timed out|No route to host|Network is unreachable|Host is down", "It does not answer. It may be off or asleep, or a firewall blocks SSH."),
        ("login", r"Too many authentication failures", "Its SSH server hung up after too many attempts to log in. Wait a minute and try again."),
        # Another password or another account would change nothing about this one, so it is no "login", for which the window asks again
        ("nopassword", r"Permission denied \((?![^)]*(password|keyboard-interactive))[^)]*\)", "It takes no passwords at all, only keys, and it does not know a key of this computer yet."),
        ("login", r"Permission denied", f"It refused this computer's key for {account}." if by_key else f"It refused the name or the password of {account}." + (
            " Ubuntu refuses root's password over SSH, also the right one, and root has none at first. Log in with a normal account of that computer instead. virtual-virtman then uses sudo to let "
            "its key in for root." if account == "root" else "")),
        ("closed", r"Connection (closed|reset)|kex_exchange_identification", "It hung up before the login. SSH servers do that for a while after wrong passwords, or when too many log in at once. Wait a few minutes and try again."),
        ("python", r"python3?: (command )?not found|python3: No such file|Unknown command.*python3|127$", "It has no Python, which virtual-virtman needs there for the setup. On that computer, type: sudo apt install python3")]
    if by_key:                                  # what it says about passwords is only about passwords
        rules = [r for r in rules if "(?!" not in r[1]]
    for kind, pattern, text in rules:
        if re.search(pattern, said, re.I) or kind == "python" and code == 127:
            return Trouble(kind, text)
    return Trouble("other", "SSH says: " + (said.strip().splitlines() or [f"nothing, and ended with code {code}"])[-1][:400])


def ssh_run(host, account, command, put, password=None, port=22, timeout=60, only_ours=False, see=None, live=False):
    """Log in and run a command there. put: what it reads. password: None for a login with a key. only_ours: with virtual-virtman's own key and no other, to see whether
    that one works. see and live: see ssh_there.pour(). Raises Trouble when ssh can't even be started, or never ends.

    An unknown computer is trusted the first time, as with "yes" to ssh's question, and its key is noted down. One whose key has changed is not."""
    cmd, more = login(host, account, password, port, only_ours)
    try:
        return subprocess.CompletedProcess(cmd, *ssh_there.pour([*cmd[:1], "-T", *cmd[1:], command], timeout, put, dict(os.environ, LC_ALL="C", **more), see, live))
    except FileNotFoundError as e:
        raise Trouble("other", "ssh is not installed on this computer. In a terminal: sudo apt install openssh-client") from e
    except subprocess.TimeoutExpired as e:
        raise Trouble("slow", "It took too long and was given up. Try again, and look on that computer whether something waits there for an answer.") from e


def login(host, account, password=None, port=22, only_ours=False, by_hand=False):
    """How ssh is started: (command, what it needs in its environment). The arguments are those of ssh_run(). by_hand: for the terminal in the window, where ssh may ask the
    person when no password is known."""
    cmd = ["ssh", "-p", str(port), "-o", "ConnectTimeout=8", "-o", "ServerAliveInterval=10", "-o", "ServerAliveCountMax=6", "-o", "StrictHostKeyChecking=accept-new", "-o", "ControlPath=none"]
    env = {}
    if host == HERE:                            # it can't be another computer, and an old note about it would only be in the way
        cmd += ["-o", "UserKnownHostsFile=/dev/null", "-o", "StrictHostKeyChecking=no"]
    else:
        cmd += ["-o", "UserKnownHostsFile=~/.ssh/known_hosts ~/.ssh/" + ssh_there.KNOWN]
    if password is None:
        cmd += [] if by_hand else ["-o", "BatchMode=yes"]
        # With a key named here, ssh leaves out the usual ones, so they are named, too. The person may have shared one of those already
        usual = [] if only_ours else [k for n in ("ed25519", "ecdsa", "rsa") if os.path.exists(k := os.path.expanduser(f"~/.ssh/id_{n}"))]
        cmd += [*(["-o", "IdentitiesOnly=yes"] if only_ours else []), *(x for k in (os.path.expanduser(f"~/.ssh/{ssh_there.KEY}"), *usual) for x in ("-i", k))]
    else:
        cmd += ["-o", "PubkeyAuthentication=no", "-o", "PreferredAuthentications=password,keyboard-interactive", "-o", "NumberOfPasswordPrompts=1"]
        env.update(SSH_ASKPASS=ASKPASS, SSH_ASKPASS_REQUIRE="force", VIRTMENU_SSH_PASSWORD=password)
    return [*cmd, "-l", account, "--", host], env


def ssh(host, account, ask, password=None, port=22, timeout=60, only_ours=False, see=None):
    """Log in, run ssh_there.py there, and return its answer. For the rest see ssh_run(). Raises Trouble."""
    if see:
        see("here", f"ssh {f'-p {port} ' if port != 22 else ''}{account}@{host}    # with the {'key' if password is None else 'password'}")
    r = ssh_run(host, account, f'python3 -c "{START}"', json.dumps({**ask, "code": ssh_there.SOURCE}) + "\n", password, port, timeout, only_ours, see)
    got = ssh_there.found_in(r.stdout)
    if got is None:
        log.info("SSH to a computer: code %s: %s", r.returncode, r.stderr.strip()[-400:])
        wrong = in_words(r.stderr, host, account, r.returncode, password is None)
        if see:
            see("note", "It does not let this key in yet" if wrong.kind == "login" and password is None else str(wrong))
        raise wrong
    return got


def install_python(t, account, password, see=None):
    """Install Python on a computer without it. ssh_there.py can't do this, because it is written in Python itself. Only after the person has agreed."""
    how = ("PATH=$PATH:/usr/sbin:/sbin; export DEBIAN_FRONTEND=noninteractive; if command -v apt-get >/dev/null; then apt-get update -q; apt-get install -y -q python3; "
           "elif command -v dnf >/dev/null; then dnf install -y -q python3; elif command -v zypper >/dev/null; then zypper --non-interactive install python3; else pacman -S --noconfirm python; fi")
    r = ssh_run(t.address, account, how if account == "root" else f"sudo -S sh -c '{how}'", (password or "") + "\n", password if account != "root" or password else None, t.port, 900, see=see, live=True)
    if r.returncode:
        raise Trouble("other", f"Python could not be installed there: {(r.stderr.strip() or r.stdout.strip())[-400:]}")


# ---------------------------------------------------------------- parts on another computer, see ssh_there.put_part()

def told(got):
    """The answer of ssh(), if nothing went wrong there."""
    if got.get("trouble"):
        raise Trouble(*got["trouble"])
    return got


def look_parts(t, account=None, password=None):
    """What is on that computer, see ssh_there.look_parts(). Without an account it is asked as the one that manages the VMs."""
    return told(ssh(t.address, account or t.manager, {"look": True}, password, t.port))["there"]


def as_admin(t, work, account, password, see=None):
    """Let root do something there. work: as for ssh_there.do(). account: one that may use sudo, or None when the VMs are managed as root.

    A key comes first and the password after it, because many computers let nobody in with a password, and it is needed there for sudo all the same."""
    if not account:
        return told(ssh(t.address, t.manager, {"root": work}, None, t.port, 600, see=see))
    ask = {"root": work, "password": password or ""}
    try:
        return told(ssh(t.address, account, ask, None, t.port, 600, see=see))
    except Trouble as e:
        if e.kind not in ("login", "nopassword") or not password:
            raise
        if e.kind == "nopassword":              # it would refuse the password as well, and count that
            raise Trouble("nopassword", f"It takes no passwords over SSH, only keys, and it knows no key of this computer for {account}. Put this computer's key into the account {account} there once: "
                          f"ssh-copy-id -i ~/.ssh/{ssh_there.KEY} works after passwords were allowed, or copy the line of ~/.ssh/{ssh_there.KEY}.pub into ~/.ssh/authorized_keys there.") from e
    return told(ssh(t.address, account, ask, password, t.port, 600, see=see))


# What virtual-virtman can add to a connected computer. title: as the person chooses it. what: what it does, and what may happen. make: a function of the group that may use the part, which gives its description.
# on: whether it works there already, from look_parts(). package: the commands that turn it on where the package of virtual-virtman has it, or [] when that package is too old for it.
# stop: the commands that turn it off there again. make is None for "mesh", whose content comes from the MeshCentral server that the person chose, see add_pieces().
Piece = collections.namedtuple("Piece", "title what make on package stop")
def usb_part(group):
    """usb_door.part(), with a fault that the pages can show."""
    from . import usb_door
    try:
        return usb_door.part(group)
    except (OSError, StopIteration) as e:
        raise Trouble("other", f"A file of virtual-virtman is missing on this computer: {e}") from e


def screen_part(group):
    """reach_kit.part(), with a fault that the pages can show."""
    try:
        return reach_kit.part(group)
    except OSError as e:
        raise Trouble("other", str(e)) from e


NO_MESH = "virtual-virtman needs the package python3-websocket for this. The page MeshCentral says how to put it in."


def older(look, name):
    """Whether the part on that computer is not the one that this virtual-virtman brings. look: from look_parts(). False when it has none, or when the package there does the work."""
    has = look["parts"].get(name) if PIECES[name].make else None        # the MeshCentral agent keeps itself up to date
    return bool(has) and not PIECES[name].package(look) and has != PIECES[name].make(look["group"])["version"]


PIECES = {"screen": Piece("Their own screens, over VNC and RDP", "Shows each computer's desktop here, with its mouse and keyboard, also while it is locked. Whoever manages its VMs can then see and use its desktop, too. "
                          "It comes through SSH, so no port is opened.", screen_part, lambda look: look["screen"], lambda look: [["virtmenu-gpu", "reach", "near"]] if look["near"] else [], [["virtmenu-gpu", "reach", "near-off"]]),
          "usb": Piece("Their USB devices", "They appear below a VM's screen, in the same list as those of this computer, and Add gives one to the VM over the network. Whoever manages the VMs there can then take "
                       "its USB devices, also a keyboard or a drive. It comes through SSH, so no port is opened. Linux there needs its modules usbip-host and vhci-hcd, which most systems have.",
                       usb_part, lambda look: look.get("usb"), lambda look: [["systemctl", "enable", "--now", "virtmenu-usb.socket"]] if look.get("usb_own") else [],
                       [["systemctl", "disable", "--now", "virtmenu-usb.socket", "virtmenu-usb.service"]]),
          "mesh": Piece("Calling home, through your MeshCentral server", "Puts MeshCentral's agent on each computer. It connects to your server by itself, also after a restart, so you can reach the computer from anywhere and "
                        "no port has to be opened at its end. It then shows in the list MeshCentral. Everybody who may use that group on the server gets full control of the computer: screen, files and "
                        "terminal, as root.", None, lambda look: look.get("mesh"), lambda look: [], [])}


def add_pieces(t, names, account=None, password=None, see=None, vnc=None, home=None):
    """Add some of PIECES to a connected computer, with one login. account: see as_admin(). vnc: {"name", "password"} opens a port there for other VNC viewers, see
    reach.turn_on(). virtual-virtman itself comes through SSH and needs none of that. {} closes that port, and None leaves it as it is.
    home: with "mesh", which server the computer shall call, a mesh_agent.Home."""
    if "mesh" in names and not mesh_agent:
        raise Trouble("mesh", NO_MESH)
    look = look_parts(t)
    run = [cmd for n in names for cmd in PIECES[n].package(look)]
    if vnc is not None and "screen" in names:
        tool = ["virtmenu-gpu", "reach"] if PIECES["screen"].package(look) else [reach_kit.PROGRAM]
        run += [{"cmd": [*tool, "on"], "put": json.dumps(vnc)}] if vnc else [[*tool, "login-off"]] if look["port"] else []
    parts = [PIECES[n].make(look["group"]) for n in names if PIECES[n].make and not PIECES[n].package(look)]
    if "mesh" in names:
        try:
            parts.append(home.part(look["arch"]))
        except mesh_agent.MeshError as e:       # before anything has changed there
            raise Trouble("mesh", str(e)) from e
    # Without an agent there, a computer of that name that is connected to the server at this moment is another one
    before = home.on_now() if "mesh" in names and not look.get("mesh") else ()
    work = {"parts": parts}
    if run:
        work.update(run=run, title="Its own screen" if vnc else "virtual-virtman there")
    as_admin(t, work, account, password, see)
    if "screen" in names:                       # RDP comes in the same go, so that it is there when it is wanted. It would also come with the first picture over it
        from . import rdp_there                 # here, because that one needs this file
        try:
            rdp_there.send(t)
        except Trouble as e:                    # the screen over VNC works all the same
            log.info("RDP could not be added yet: %s", e)
    if "mesh" in names:
        if see:
            see("here", "Waiting until it has called home")
        try:
            home.arrived(look["host"], before)
        except mesh_agent.MeshError as e:
            raise Trouble("mesh", str(e)) from e


def remove_pieces(t, names, account=None, password=None, see=None):
    """The opposite of add_pieces(). The package of virtual-virtman itself stays, and only stops doing it."""
    look = look_parts(t)
    run = [cmd for n in names for cmd in PIECES[n].stop if PIECES[n].package(look)]
    as_admin(t, {"drop_parts": list(names), **({"run": run, "title": "virtual-virtman there"} if run else {})}, account, password, see)


def add_to_all(uris, names, account, password, tell, off=False, vnc=None, home=None):
    """Add them to several computers at once, or take them off. tell(uri, words, whether it is done) comes from other threads. Returns {uri: Trouble} of those where it did not work."""
    def job(uri):
        t = target_of(uri)
        root = t.manager == "root"              # then the key alone is enough
        if not root and not account:
            return Trouble("login", "It needs the login of an administrator there")
        tell(uri, "Working…", False)
        try:
            if off:
                remove_pieces(t, names, None if root else account, password)
            else:
                add_pieces(t, names, None if root else account, password, vnc=vnc, home=home)
        except Trouble as e:
            tell(uri, str(e), False)
            return e
        except Exception as e:                  # one computer must not end the work on the others
            log.exception("Adding to a computer")
            tell(uri, f"Something went wrong in virtual-virtman itself: {e or type(e).__name__}", False)
            return Trouble("other", str(e))
        tell(uri, "Done", True)
        return None
    with ThreadPoolExecutor(8) as pool:
        return {u: e for u, e in zip(uris, pool.map(job, uris)) if e}


def count_vms(uri):
    """The last test: libvirt itself, through the new connection. Returns the number of VMs."""
    try:
        conn = libvirt.open(core.quiet(uri))
    except libvirt.libvirtError as e:
        raise Trouble("other", f"SSH works, but libvirt does not get through: {e}") from e
    try:
        return len([d for d in conn.listAllDomains() if not d.name().startswith(core.OWN_HELPERS)])
    finally:
        conn.close()


def target_of(uri, account=""):
    """The computer that a connection leads to, or None when it is not one over SSH. account: who logs in when the manager is refused."""
    u = urllib.parse.urlparse(uri)
    if "+ssh" not in u.scheme or not u.hostname:
        return None
    manager = urllib.parse.unquote(u.username or "") or getpass.getuser()
    return Target(u.hostname, "", account or manager, manager, u.port or 22)


def typed(text, account, manager):
    """What the person typed as a computer: name, name:port or account@name."""
    who, _at, rest = text.strip().rpartition("@")
    m = re.fullmatch(r"([^\s:/]+)(?::(\d+))?", rest)
    if not m or m[1].startswith("-"):
        raise core.HostError(f"“{text}” is no name or address of a computer. Examples: tower, 192.168.1.20 or me@tower:2222")
    return Target(m[1], m[1], who or account, manager if not who or manager == "root" else who, int(m[2] or 22))


Made = collections.namedtuple("Made", "target uri name vms did way public_of")       # way: how others reach it, for share(). public_of: the key of the desktop's account there


def names_of(address, host):
    """The names under which a computer may be reached, the best first. A bare number is none: it is what is left when no name leads there."""
    return [*([] if re.fullmatch(r"[\d.]+", address) else [address]), f"{host}.local", host]


def set_up_already():
    """Whether this computer shares its VMs with others: whether it has the account for that."""
    return pairing.shares()


# Since version 9.8, OpenSSH counts what goes wrong per address: 5 seconds for each refused login. From 15 seconds on, it hangs up on everything from there until
# they are over, also on the right password. Two things keep a wrong password from ending like that. This is the first: the keys that were refused a moment ago, as
# {(address, port, account): when}. They are not tried again while the person corrects the password, because each try would count.
keys_refused = {}
KEY_REST = 120              # seconds. Not longer, because somebody may put the key in place by hand meanwhile

# The second: when it hangs up all the same, wait and try again. The sum is above the 15 to 30 seconds that a few wrong passwords cost.
PAUSES = (5, 12, 20)


def patiently(tell, *how, **more):
    """ssh(), but it waits when the server hangs up before the login. When that goes on, it raises the same Trouble as ssh()."""
    for pause in PAUSES:
        try:
            return ssh(*how, **more)
        except Trouble as e:
            if e.kind != "closed":
                raise
        tell(f"Its SSH server takes no logins at the moment, as it does after wrong ones. Trying again in {pause} seconds")
        time.sleep(pause)
    return ssh(*how, **more)


def one(target, password, may, tell, see=None):
    """Set up one computer: the key, the rights, libvirt. Returns Made. tell(text): what is being done now. may: what the person has agreed to there, "install" for
    installing programs, "root" for a change to its SSH server's settings, "screen" for showing its own screen here, "usb" for its USB devices, a mesh_agent.Home to let it call home, or a pairing.Answer. see(kind, text): every step, for the terminal, see ssh_there.step().

    The way in is the first that works: the manager's account with a key, the login account with a key, and then its password. So a computer that was
    connected before needs no password any more, and a repair goes the same way as the first time."""
    t, status = target, tell

    def shown(kind, text):
        """No password is ever told as a step. This is for the case that a program there repeats it by itself."""
        if see:
            see(kind, text.replace(password, "•••") if password else text)

    def tell(text):
        status(text)
        shown("head", text)
    tell("Checking this computer's key")
    if not ssh_there.there("ssh-keygen"):
        raise Trouble("other", "ssh-keygen, which makes the key, is not installed on this computer. In a terminal: sudo apt install openssh-client")
    shown("ok", "ssh and ssh-keygen are installed")
    with own_files_lock:
        mine, new = ssh_there.make_key()
    if new:
        shown("here", f"ssh-keygen -t ed25519 -f ~/.ssh/{ssh_there.KEY}")
    shown("ok", f"Made a new key: ~/.ssh/{ssh_there.KEY}" if new else f"There is a key already: ~/.ssh/{ssh_there.KEY}")
    ask = {"as": t.manager, "password": password or "", "manager": {"allow": [mine], "mend": True, "install": "install" in may, "let_root": "root" in may}, "desk": {"key": True}}
    answer = next((m for m in may if isinstance(m, pairing.Answer) and not m.asker.used), None)       # one from an earlier attempt is worth nothing
    if answer:
        use_code(t, answer, mine, tell, shown)
    tell("Logging in")
    ways, refused, got, lacks = [(t.manager, None)] + ([(t.account, None)] if t.account != t.manager else []) + ([(t.account, password)] if password else []), None, None, None
    if password:                                # without one, the keys are all there is
        ways = [(a, secret) for a, secret in ways if secret or time.monotonic() - keys_refused.get((t.address, t.port, a), -KEY_REST) >= KEY_REST]
    for account, secret in ways:
        try:
            got = patiently(tell, t.address, account, ask, secret, t.port, 2000, see=shown)
            if got.get("trouble", [""])[0] != "sudo":
                break
            lacks, got = got, None              # our own account may not do that. The next way in may
        except Trouble as e:
            if e.kind == "python" and "install" in may:
                tell("Installing Python")
                install_python(t, account, password, shown)
                got = ssh(t.address, account, ask, secret, t.port, 2000, see=shown)
                break
            if e.kind not in ("login", "nopassword"):       # another account would change nothing about a computer that is off
                raise
            refused = e
            # A prepared computer needs no login. Not with a password in hand, because then the person has chosen that way, and only for the account that such a computer has.
            # This comes before the other keys are tried, because each refused one counts there
            if not password and account == t.manager == ssh_there.ACCOUNT:
                ask_for_code(t, mine, shown)
            if secret is None:
                keys_refused[t.address, t.port, account] = time.monotonic()
    if refused and refused.kind == "nopassword" and got is None:
        # The person puts the key in place there by hand now, see by_hand(). So it has to be tried again at once. This also comes before "lacks": no password can give sudo
        # what it needs when none gets through
        for a in (t.manager, t.account):
            keys_refused.pop((t.address, t.port, a), None)
        raise refused
    got = got or lacks
    if got is None:
        raise refused if password else Trouble("login", f"It asks for the password of {t.account}.")
    if got.get("trouble"):
        raise Trouble(*got["trouble"])
    try:
        address = socket.gethostbyname(t.address)
    except OSError:
        address = t.address
    title = got["host"] or t.name or t.address
    way = dict(names=names_of(t.address, title), address=address, port=t.port, user=t.manager, keys=got["keys"], title=title)
    with own_files_lock:
        uri, = ssh_there.add_ways([way])
    tell("Checking the key and libvirt")
    host = urllib.parse.urlparse(uri).hostname
    try:                                        # a new login, because a new right counts only from the next one on
        now = patiently(tell, host, t.manager, {"as": t.manager, "manager": {"libvirt": True}}, None, t.port, 60, only_ours=True, see=shown)["manager"]
    except Trouble as e:
        if e.kind != "login":
            raise
        try:
            why = ssh(t.address, account, {"as": t.manager, "password": password or "", "manager": {"why_no_key": True}}, secret, t.port)["manager"].get("why", "")
        except Trouble:
            why = ""
        raise Trouble("key", f"It took the login, but refuses the new key of virtual-virtman for {t.manager}. " + (why or "Its SSH server may have a rule in /etc/ssh/sshd_config about who may log in, such as AllowUsers.")) from e
    if now["libvirt"] != "ok":
        raise Trouble(now["libvirt"], "libvirt, which runs the VMs, is still not installed completely there." if now["libvirt"] == "missing" else f"Its libvirt does not answer: {now['words']}")
    if "screen" in may:
        add_screen(target_of(uri, t.account), password, tell, shown)
    if "usb" in may:
        add_usb(target_of(uri, t.account), password, tell, shown)
    for home in (x for x in may if mesh_agent and isinstance(x, mesh_agent.Home)):
        add_home(target_of(uri, t.account), password, home, tell, shown)
    n = count_vms(uri)
    shown("ok", f"{title} is connected, with {n} VM{'' if n == 1 else 's'}")
    return Made(t, uri, title, n, got["did"], way, got["desk"].get("public", ""))


def add_screen(t, password, tell, see):
    """The last step of connecting: its own screen, so that nobody has to do anything for that later. Only through SSH, so nothing is asked and no port opens. The computer is
    connected already, and a screen that does not work must not undo that. So a failure is told as a note, and a click on the computer's line offers the repair."""
    tell("Adding its own screen")
    try:
        look = look_parts(t)
        old = older(look, "screen")             # it works, but virtual-virtman here has been updated since it was put there
        if old:
            see("note", "Its screen part is from another version of virtual-virtman, so it is replaced")
        if look["screen"] and not old:
            see("ok", "Its own screen can be shown already")
        elif t.manager != "root" and not password:
            see("note", "That needs the password of an administrator there once. " + ("Its own screen goes on with the part it has" if look["screen"] else "A click on its line in the list asks for it"))
        else:
            add_pieces(t, ["screen"], None if t.manager == "root" else t.account, password, see)
            see("ok", "Its own screen can be shown, through SSH and without an open port")
    except Trouble as e:
        see("note", f"Its VMs work, but its own screen does not yet: {e} A click on its line in the list tries it again")


def add_usb(t, password, tell, see):
    """The same for its USB devices. A failure is a note here, too."""
    tell("Adding its USB devices")
    try:
        look = look_parts(t)
        old = older(look, "usb")
        if look.get("usb") and not old:
            see("ok", "Its USB devices are in the list already")
        elif t.manager != "root" and not password:
            see("note", "Its USB devices need the password of an administrator there once. Right-click Connect and add them there")
        else:
            add_pieces(t, ["usb"], None if t.manager == "root" else t.account, password, see)
            see("ok", "Its USB devices are in the list below every VM's screen, through SSH and without an open port")
    except Trouble as e:
        see("note", f"Its VMs work, but its USB devices do not yet: {e} Right-click Connect to try it again")


def add_home(t, password, home, tell, see):
    """The same for calling home."""
    tell("Letting it call home")
    try:
        if t.manager != "root" and not password:
            see("note", "Calling home needs the password of an administrator there once. Right-click Connect and add it there")
        else:
            add_pieces(t, ["mesh"], None if t.manager == "root" else t.account, password, see, home=home)
            see("ok", "It has called home, and is in the list MeshCentral now")
    except Trouble as e:
        see("note", f"Its VMs work, but calling home does not yet: {e} Right-click Connect to try it again")


def ask_for_code(t, mine, see, before=""):
    """Have a prepared computer show its code. Raises Trouble "code", with which the window asks the person for it. Returns when that computer shows none.
    before: what went wrong with the last one."""
    try:
        for wait in (0.5, 1, 2, 0):             # after a wrong code, the other side may need a moment to see that the attempt is over
            try:
                asker = pairing.Asker(t.address, mine)
                break
            except pairing.Busy:
                if not wait:
                    raise
                time.sleep(wait)
    except pairing.Refused as e:
        raise Trouble("nocode", f"It shows no code: {e}") from e
    except OSError:                             # it is not prepared, or nobody is logged in there and no terminal waits either
        if before:
            raise Trouble("nocode", f"{before} It shows no new one.") from None
        return
    see("ok", f"{asker.name} is prepared. It shows a code on its screen now")
    raise Trouble("code", before, asker)


def use_code(t, answer, mine, tell, see):
    """The person has typed the code. Afterwards this computer's key gets in there, and the keys by which it proves who it is are known for certain."""
    tell("Comparing the code")
    try:
        answer.asker.prove(answer.code)
    except pairing.Wrong:
        see("bad", "That is another code than the one on its screen")
        ask_for_code(t, mine, see, "That was another code than the one on its screen. Each code is good for one attempt, so there is a new one now.")
    except pairing.Refused as e:
        raise Trouble("nocode", f"It did not let this computer in: {e}") from e
    except OSError as e:                        # refused there with the button, or too late
        raise Trouble("nocode", "It ended the attempt. Somebody refused it there, or the code was too old.") from e
    with own_files_lock:
        ssh_there.know([t.address], t.port, answer.asker.keys)
    see("ok", f"The code is right, and {answer.asker.name} lets this computer's key in now")


def by_hand(target, public):
    """The one command that sets up a computer which lets nobody in with a password. The person runs it there once, and from then on this computer's key gets in.

    It does what ssh_there.make_account() and mend_libvirt() do, but in the words of a shell, so that it can be read before it is run and needs nothing there. It can be run
    again without harm. There is no secret in it: public is the public half of the key. No single quotes in it, because it stands in some itself."""
    key = re.sub(r"[^\w@.+/= -]", "", public)
    who = re.sub(r"[^\w.-]", "", target.manager)
    install = "; elif ".join(f"command -v {tool} >/dev/null; then {'apt-get update; ' if tool == 'apt-get' else ''}{tool} {' '.join(names)}" for tool, names in ssh_there.PACKAGES.items())
    steps = ["set -e",
             f"command -v virsh >/dev/null || if {install}; fi",
             "virsh -c qemu:///system version >/dev/null 2>&1 || if command -v apt-get >/dev/null; then systemctl enable --now libvirtd.service; "
             "else systemctl enable --now virtqemud.socket virtnetworkd.socket virtstoraged.socket virtnodedevd.socket virtproxyd.socket; fi"]
    if who == ssh_there.ACCOUNT:
        steps += [f"id {who} >/dev/null 2>&1 || useradd --system --user-group --create-home --home-dir {ssh_there.HOME} --shell /bin/sh {who}",
                  f"chmod 755 {ssh_there.HOME}",
                  f'usermod -p "*" {who}']      # no password fits. Without this the account counts as locked, and some servers then refuse its key, too
    else:
        steps.append(f"id {who} >/dev/null")    # without that account it stops here, instead of making a folder in the wrong place
    if who != "root":
        steps.append(f"usermod -aG libvirt {who}")
    steps += [f"d=$(getent passwd {who} | cut -d: -f6)/.ssh", "mkdir -p $d",
              f'grep -qsF "{key.split()[1]}" $d/authorized_keys || printf "\\n%s\\n" "{key}" >> $d/authorized_keys',       # the last line there may have no end
              f"chown -R {who}: $d", "chmod 700 $d", "chmod 600 $d/authorized_keys", "if command -v restorecon >/dev/null; then restorecon -RF $d; fi",
              f'echo "Done. {who} lets the key in now."']
    return "sudo sh -c '" + "; ".join(steps) + "'"


def is_set_up(target, tell, see):
    """Whether everything is configured for a connection, after the person has worked on that computer by hand. Returns Made, or raises Trouble with what is missing. It only
    looks and changes nothing there, unlike one(): the person has just ended the work on it. For tell and see, see one()."""
    t = target
    tell("Checking whether everything is configured")
    see("head", "Checking whether everything is configured")
    got = ssh(t.address, t.manager, {"as": t.manager, "manager": {"libvirt": True}, "desk": {}}, None, t.port, 60, only_ours=True, see=see)
    if got.get("trouble"):
        raise Trouble(*got["trouble"])
    now = got["manager"]
    if now["libvirt"] != "ok":
        raise Trouble(now["libvirt"], "libvirt, which runs the VMs, is not installed there." if now["libvirt"] == "missing" else f"Its libvirt does not answer: {now['words']}")
    title = got["host"] or t.name or t.address
    way = dict(names=names_of(t.address, title), address=socket.gethostbyname(t.address), port=t.port, user=t.manager, keys=got["keys"], title=title)
    with own_files_lock:
        uri, = ssh_there.add_ways([way])
    n = count_vms(uri)
    see("ok", f"Everything is configured. {title} is connected, with {n} VM{'' if n == 1 else 's'}")
    return Made(t, uri, title, n, [], way, got.get("desk", {}).get("public", ""))


def share(made, others=(), see=None):
    """Let all these computers see each other's VMs, and those of this one. others: computers that were connected earlier. Returns {address: what went wrong}, with
    HERE for this computer.

    see(address, kind, text): every step, for the terminals. Every computer has a key of its own. A computer lets in the desktop accounts of all others, and gets the ways to all others."""
    wrong, all_of = {}, list(made)

    def look(t):
        got = ssh(t.address, t.manager, {"as": t.manager, "desk": {"key": True}}, None, t.port)
        if got.get("trouble"):
            raise Trouble(*got["trouble"])
        return Made(t, "", got["host"], 0, [], dict(names=names_of(t.address, got["host"]), address=socket.gethostbyname(t.address), port=t.port, user=t.manager, keys=got["keys"], title=got["host"]),
                    got["desk"].get("public", ""))
    for t in others:
        try:
            all_of.append(look(t))
        except (Trouble, OSError) as e:         # it is off now. It gets its part the next time
            wrong[t.address] = str(e)
    try:                                        # this computer is one of them, and its own account is set up by root, see ssh_server.py
        here = look(Target(HERE, "", getpass.getuser(), ssh_there.ACCOUNT))
    except (Trouble, OSError) as e:
        here, wrong[HERE] = None, str(e)

    def ways_for(m):
        """How that computer gets to all others and to this one."""
        if m is not here and not network_scan.is_near(m.way["address"]):        # one outside can't reach into this network
            return []
        out = [o.way for o in all_of if o is not m]
        if here and m is not here:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect((m.way["address"], 22))       # sends nothing, but shows which of this computer's addresses that one sees
                own = s.getsockname()[0]
            name = socket.gethostname().split(".")[0]
            out.append({**here.way, "names": [f"{name}.local", name], "address": own})
        return out

    def hand_out(m):
        allowed = [o.public_of for o in all_of if o is not m and o.public_of]
        part = {"ways": ways_for(m)}
        got = ssh(m.target.address, m.target.manager, {"as": m.target.manager, **({"manager": {"allow": allowed}} if allowed else {}), **({"desk": part} if part["ways"] else {})}, None, m.target.port, 120,
                  see=(lambda kind, text: see(m.target.address, kind, text)) if see else None)
        if got.get("trouble"):
            raise Trouble(*got["trouble"])
    with ThreadPoolExecutor(8) as pool:
        for m, job in [(m, pool.submit(hand_out, m)) for m in (*all_of, *([here] if here else []))]:
            try:
                job.result()
            except (Trouble, OSError) as e:
                wrong[m.target.address] = str(e)
    return wrong


def connect_all(jobs, tell, finished, see=None):
    """Set up several computers at once. jobs: [(target, password, what the person has agreed to there)]. tell(target, text), see(target, kind, text)
    and finished(target, Made or Trouble) come from other threads. Returns [Made]."""
    def job(what):
        t, password, may = what
        try:
            got = one(t, password, may, lambda text: tell(t, text), (lambda kind, text: see(t, kind, text)) if see else None)
        except Trouble as e:
            got = e
        except Exception as e:                  # one computer must not end the work on the others
            log.exception("Connecting a computer")
            got = Trouble("other", f"Something went wrong in virtual-virtman itself: {e or type(e).__name__}")
        finished(t, got)
        return got
    with ThreadPoolExecutor(8) as pool:
        return [m for m in pool.map(job, jobs) if isinstance(m, Made)]


# ---------------------------------------------------------------- a new key

def new_key(targets):
    """Replace this computer's key on all connected computers. Returns [(address, what went wrong)] for those that did not get it.

    The new key is allowed everywhere before the old one goes, so no connection is lost on the way. While a computer that is off now still knows only the
    old one, that stays here beside the new one, and goes with the next new key."""
    path = os.path.expanduser(f"~/.ssh/{ssh_there.KEY}")
    with own_files_lock:
        old, _made = ssh_there.make_key()
        for end in ("", ".pub"):                # left from an attempt that was cut off
            if os.path.exists(f"{path}.next{end}"):
                os.unlink(f"{path}.next{end}")
        new, _made = ssh_there.make_key(path + ".next")
        gone = [old]                            # what no computer should let in any more
        if os.path.exists(f"{path}.old.pub"):   # kept last time for a computer that was off then, so it may still let that one in
            with open(f"{path}.old.pub") as f:
                gone.append(f.read().strip())

    def everywhere(change):
        def job(t):
            try:
                got = ssh(t.address, t.manager, {"as": t.manager, "manager": {**change, **({"desk_key": new} if t.address == HERE and "allow" in change else {})}}, None, t.port)
                return got.get("trouble", ("", ""))[1]
            except Trouble as e:
                return str(e)
        with ThreadPoolExecutor(8) as pool:
            return dict(zip(targets, pool.map(job, targets)))
    said = everywhere({"allow": [new]})
    with own_files_lock:
        for end in ("", ".pub"):
            os.replace(path + end, f"{path}.old{end}")
            os.replace(f"{path}.next{end}", path + end)
        ssh_there.write_ways(ssh_there.read_ways())
    fine = [t for t in targets if not said[t]]
    for t in fine:                              # the old one only goes where the new one is seen to work
        try:
            ssh(t.address, t.manager, {"as": t.manager, "manager": {"drop": gone}}, None, t.port, only_ours=True)
        except Trouble as e:
            said[t] = str(e)
    if not any(said.values()):
        for end in ("", ".pub"):
            os.unlink(f"{path}.old{end}")
    return [(t.address, why) for t, why in said.items() if why]


# ---------------------------------------------------------------- what is wrong

def trust_again(target):
    """Forget the key by which a computer proved who it was, because the person says that it has a new one."""
    path = os.path.expanduser("~/.ssh/known_hosts")
    try:
        address = socket.gethostbyname(target.address)
    except OSError:
        address = target.address
    with own_files_lock:
        for file in (path, os.path.join(os.path.dirname(path), ssh_there.KNOWN)):
            for h in {target.address, address} if os.path.exists(file) else ():
                ssh_there.run(["ssh-keygen", "-R", ssh_there.spelled(h, target.port), "-f", file])


def noted_keys(target):
    """The keys that a computer had when it was last connected."""
    out = "".join(ssh_there.run(["ssh-keygen", "-F", ssh_there.spelled(target.address, target.port), "-f", os.path.expanduser(f"~/.ssh/{f}")])[1] for f in ("known_hosts", ssh_there.KNOWN))
    return {x.split()[-1] for x in out.splitlines() if x and not x.startswith("#")}


def check(uri):
    """Go through a connection step by step. Yields (whether it is fine, what was looked at, what was found, a way to mend it or ""). The first fault ends it, because
    everything after it depends on it.

    The ways: "repair" sets the computer up again, "trust" takes its new key, and "moved|address" goes to where it is now."""
    t = target_of(uri)
    if t is None:
        try:                                    # this computer, or an address of another kind. There are no steps in between to look at
            yield True, "libvirt", f"Works, with {count_vms(uri)} VMs", ""
        except Trouble as e:
            yield False, "libvirt", str(e).removeprefix("SSH works, but libvirt does not get through: "), ""
        return
    try:
        address = socket.gethostbyname(t.address)
        yield True, "Its name", f"{t.address} is at {address}" if address != t.address else f"It is known by its address {address}", ""
    except (OSError, UnicodeError):
        words, way = _moved(t) or ("The computer may be off, or it has another name now.", "")
        yield False, "Its name", f"Nobody on the network knows the name {t.address}. {words}", way
        return
    said = network_scan.greeting(address, t.port, 6)
    if said is None:
        try:
            socket.create_connection((address, t.port), 6).close()
            said = "It answered only at the second attempt"
        except ConnectionRefusedError:
            yield False, "SSH server", str(in_words("Connection refused", t.address, t.manager)), ""
            return
        except OSError:
            found = _moved(t)
            yield False, "The computer", found[0] if found else str(in_words("timed out", t.address, t.manager)), found[1] if found else ""
            return
    yield True, "SSH server", said or "It answers", ""
    if not ssh_there.public_of(os.path.expanduser(f"~/.ssh/{ssh_there.KEY}")):
        yield False, "The key of this computer", "It is missing or damaged. Repair makes a new one.", "repair"
        return
    try:
        got = ssh(t.address, t.manager, {"as": t.manager, "manager": {"libvirt": True}}, None, t.port)
    except Trouble as e:
        yield False, "Who it is" if e.kind == "changed" else "Login with the key", (
            f"It refuses this computer's key for {t.manager}. Repair logs in with a password once and puts the key in place again." if e.kind == "login" else str(e)), {"changed": "trust", "login": "repair"}.get(e.kind, "")
        return
    yield True, "Login with the key", f"Works, as {t.manager} on {got['host']}", ""
    state, words = got["manager"]["libvirt"], got["manager"]["words"]
    if state != "ok":
        yield False, "libvirt there", {"missing": "libvirt, which runs the VMs, is not installed. Repair can install it, and asks you before.", "stopped": "libvirt does not run. Repair starts it.",
                                       "rights": f"The account {t.manager} may not manage VMs. Repair gives it the right."}.get(state, f"libvirt says: {words}"), "repair"
        return
    yield True, "libvirt there", f"Works, with {words} VM{'' if words == 1 else 's'}", ""
    try:
        count_vms(uri)
        yield True, "The whole way", "Its VMs can be read from here", ""
    except Trouble as e:
        yield False, "The whole way", str(e), "repair"


def _moved(t):
    """Whether a computer that does not answer is at another address now: (words, way to mend it), or None."""
    keys = noted_keys(t)
    now = network_scan.with_key(keys, t.port) if keys else ""
    return (f"The same computer now answers at {now}. The router gave it another address.", f"moved|{now}") if now else None
