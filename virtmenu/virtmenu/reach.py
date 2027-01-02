"""Shows this computer's own screen to other computers over VNC. This is the setup; it runs as root, from virtmenu-gpu reach. reach_serve.py is the service that sends
the picture.

There are two doors, and each is turned on by itself:
- "near" is a socket file for computers that are joined with Connect. They come through SSH with their key, so it needs no login and opens nothing on the network.
  It comes with sharing the VMs, because whoever may manage the VMs here can do anything on this computer already.
- "vnc" is a port on the network with a name and a password, for any other VNC viewer. Only a person can turn that on, because somebody has to choose the login.

Why not the RDP that GNOME has built in: it ends the connection when the screen locks, and it never shows the sign-in screen. Our helper reads the finished picture
from the graphics driver, as it does in a VM, so VNC shows whatever is on the monitor.
"""
import hashlib
import json
import os
import pwd
import re
import secrets
import shutil
import socket
import time

from . import __version__, distro
from .gpu import GpuError, P, log, read, run, write

SETTINGS = "/etc/virtmenu/reach.json"           # what everybody may know: which ways are on, the name and the ports. virtual-virtman's window and other computers read it
SECRET = "/etc/virtmenu/reach-secret.json"      # what only root may read: the check for the password, and the old short password when that is on
CERT, KEY = "/etc/virtmenu/reach.crt", "/etc/virtmenu/reach.key"
UNIT = "/etc/systemd/system/virtmenu-reach.service"
SERVICE = "virtmenu-reach.service"
ACCOUNT = "virtmenu-reach"                      # talks to the viewers. It may do nothing else, so a fault in there does not hand out root
DOOR = "/run/virtmenu-reach/vnc"                # the way in for the group libvirt, without a second password. virtual-virtman gets to it through SSH
# Not 5900: QEMU gives that and the next ones to the VMs' own simulated screens, and a VM with a fixed port would not start any more.
PORT = 5950
OLD_LENGTH = 8                                  # the old VNC password has no more letters than this. The standard ignores the rest

# This file is in two places: in virtual-virtman, and in the small piece for computers without it, see reach_kit.py. The service has to run the program that it came with
FOLDER = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KIT = "/usr/lib/virtmenu-screen"                # the same as reach_kit.FOLDER, which is not a part of that piece
ALONE = FOLDER == KIT
START = [KIT + "/virtmenu-screen"] if ALONE else ["/usr/sbin/virtmenu-gpu", "reach"]

PROGRAM = f"""[Unit]
Description=Shows this computer's screen over VNC, for virtual-virtman and other viewers
After=network.target systemd-udevd.service

[Service]
ExecStart={' '.join(START)} serve
Restart=always
RestartSec=3
RuntimeDirectory=virtmenu-reach
# The helper needs the graphics cards and /dev/uinput, and nothing of what people keep on this computer.
NoNewPrivileges=yes
ProtectHome=yes
PrivateTmp=yes

[Install]
WantedBy=multi-user.target
"""


def settings():
    """What is set up now: {"near", "name", "vnc", "port", "old", "easy"}, or {} when nothing is. Everybody may ask.

    easy: whether viewers get in that can't check a certificate, see reach_serve._easy_context(). A login of an earlier version has no such word and stays strict.
    near: whether the door for Connect is open. False means that a person closed it, and None or nothing that nobody has decided, so sharing the VMs may open it."""
    try:
        got = json.loads(read(SETTINGS) or "{}")
    except ValueError:
        return {}
    if not isinstance(got, dict):
        return {}
    if got.get("vnc"):                          # up to 1.83.0 there was only one switch for both doors
        got.setdefault("near", True)
    return got


def running():
    """Whether the VNC service is up."""
    return run("systemctl", "is-active", SERVICE)[1].strip() == "active"


def proof(password, salt):
    """What is kept in place of the password. Working it out is slow on purpose, so that a stolen file does not give the password away soon."""
    return hashlib.scrypt(password.encode(), salt=salt, n=1 << 14, r=8, p=1, dklen=32)


def wrong_with(want):
    """Why these answers can't be used, or "". The window asks too, before it asks for root."""
    name, password = want.get("name", ""), want.get("password", "")
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.@-]{0,63}", name):
        return "The login needs a name of letters, digits, and the signs . _ - @"
    if not isinstance(password, str) or not password or len(password.encode()) > 128 or not password.isprintable():
        return "The login needs a password, with up to 128 letters and signs."
    old = want.get("old") or ""
    if not isinstance(old, str) or len(old) > OLD_LENGTH or not old.isascii() or old and not old.isprintable():
        return f"The old VNC password can only have {OLD_LENGTH} plain letters, digits and signs."
    port = want.get("port", PORT)
    if not isinstance(port, int) or not 1024 <= port <= 65535:
        return "The port has to be a number from 1024 to 65535."
    return ""


def turn_on(want):
    """Root: set up what was asked for. want: {"name", "password", "port", "old", "easy"}. Doing it again changes the login and the port."""
    if why := wrong_with(want):
        raise GpuError(why)
    before = settings()
    now = {"name": want["name"], "vnc": True, "port": want.get("port", PORT), "old": bool(want.get("old")), "easy": want.get("easy") is not False, "near": before.get("near") is not False}
    if before.get("vnc") and before.get("port") != now["port"]:
        open_port(False, before.get("port", PORT))
    salt = secrets.token_bytes(16)
    write(SECRET, json.dumps({"name": want["name"], "salt": salt.hex(), "proof": proof(want["password"], salt).hex(), "old": want.get("old") or ""}), 0o600)
    if not (read(CERT) and read(KEY)):          # it stays when the login changes, because viewers remember it
        certificate(CERT, KEY)
    start(now)
    open_port(True, now["port"])
    if not wait_for(lambda: answers(now["port"])):
        raise GpuError(f"The service for VNC does not answer on port {now['port']}. Perhaps another program has that port. The reason is in: journalctl -u {SERVICE}")
    log(f"This computer's screen can be reached over VNC, port {now['port']}")


def start(now):
    """Root: note the settings, and run the service with them."""
    try:
        pwd.getpwnam(ACCOUNT)
    except KeyError:
        code, out = run("useradd", "--system", "--user-group", "--no-create-home", "--home-dir", "/nonexistent", "--shell", "/usr/sbin/nologin", ACCOUNT)
        if code:
            raise GpuError(f"The account {ACCOUNT} could not be made: {out}") from None
    write(SETTINGS, json.dumps(now, indent=1), 0o644)
    write(UNIT, PROGRAM, 0o644)
    for step in (["daemon-reload"], ["enable", SERVICE], ["restart", SERVICE]):
        code, out = run("systemctl", *step)
        if code:
            raise GpuError(f"The service for VNC did not start: {out}")


def wait_for(ready):
    """systemd is content as soon as the program runs. Whether it could open its doors shows a moment later."""
    for _ in range(40):
        if ready():
            return True
        time.sleep(0.25)
    return False


def near_on(asked_from_afar=False, fresh=False):
    """Root: open the door for computers that are joined with Connect. Nothing opens on the network.

    asked_from_afar: another computer wants it, through the account virtmenu. It does not get it when a person has closed that door here. With the password of an
    administrator it can be opened all the same, because that is a person's decision again.
    fresh: the files of this program were just replaced, so a service that runs already has to begin again with the new ones."""
    now = settings()
    if asked_from_afar and now.get("near") is False:
        raise GpuError("TURNED-OFF: Somebody turned this off on that computer.")
    if fresh or not (now.get("near") and running() and door_open()):         # those who look at the moment are not thrown out for nothing
        start({**now, "near": True})
        if not wait_for(door_open):
            raise GpuError(f"The service for this computer's screen does not answer. The reason is in: journalctl -u {SERVICE}")
    log("Computers that are joined with Connect can see and use this computer's screen")


def door_open():
    """Whether somebody listens behind the socket file, and not only an old file is there."""
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(2)
            s.connect(P(DOOR))
            return True
    except OSError:
        return False


def close(near=None, vnc=None):
    """Root: close one door. near: False when a person closes it, "forget" when the sharing of the VMs ended, which decides nothing about the next time. vnc: False."""
    now = settings()
    if near is not None:
        now["near"] = None if near == "forget" else False
    if vnc is not None and now.get("vnc"):
        open_port(False, now.get("port", PORT))
        now.update(vnc=False, name="", old=False, easy=False)
        if os.path.exists(P(SECRET)):
            os.unlink(P(SECRET))
    if now.get("near") or now.get("vnc"):
        start(now)
    else:
        stop()
        write(SETTINGS, json.dumps(now, indent=1), 0o644)
    log("Turned off")


def answers(port):
    """Whether a VNC server is there, and not just any program."""
    try:
        with socket.create_connection(("127.0.0.1", port), 2) as s:
            return s.recv(4) == b"RFB "
    except OSError:
        return False


def addresses():
    """Where other computers find this one, the most likely one first. Without its networks for VMs, which nobody outside can reach."""
    try:
        found = json.loads(run("ip", "-j", "-4", "address", "show", "up")[1])
    except ValueError:
        return []
    return [a["local"] for i in found if not re.match(r"lo$|virbr|vnet|docker|br-|veth|lxc|tap|vmlink", i.get("ifname", "")) for a in i.get("addr_info", ()) if a.get("scope") == "global"]


def stop():
    """Root: the service goes. The certificate stays, because viewers remember it and would warn of a stranger after the next time it is turned on."""
    if os.path.exists(P(UNIT)):
        run("systemctl", "disable", "--now", SERVICE)
        os.unlink(P(UNIT))
        run("systemctl", "daemon-reload")


def turn_off():
    """Root: nobody can reach this computer's screen through us any more, and another computer can't turn it on again by itself."""
    close(near=False, vnc=False)
    log("This computer's screen can't be reached over VNC any more")


def suspend():
    """Root: the package is being removed. Its service and its port go, and what the person has decided stays for resume(), because many remove a program only to
    install it anew. When the service belongs to the other one of the two programs, see START, it goes on."""
    if START[0] in read(UNIT):
        now = settings()
        if now.get("vnc"):
            open_port(False, now.get("port", PORT))
        stop()


def resume():
    """Root: the package was installed or updated. Start what was on before, with the new program. Where nothing was, nothing happens."""
    now = settings()
    login = now.get("vnc") and read(SECRET) and read(CERT) and read(KEY)
    if (now.get("near") or login) and (not read(UNIT) or START[0] in read(UNIT)):
        start(now)
        if login:
            open_port(True, now.get("port", PORT))


def remove():
    """Root: the program is being removed. Its decisions go, too. When the service belongs to the other one of the two programs, see START, it goes on."""
    if not read(UNIT) or START[0] in read(UNIT):
        close(near="forget", vnc=False)
        if os.path.exists(P(SETTINGS)):
            os.unlink(P(SETTINGS))


def certificate(cert, key):
    """This computer's own certificate, made here and nowhere else. Viewers ask once whether to trust it, as there is no authority behind it."""
    old = os.umask(0o077)
    try:
        code, out = run("openssl", "req", "-new", "-newkey", "rsa:3072", "-days", "3650", "-nodes", "-x509", "-subj", f"/CN={socket.gethostname()}",
                        "-addext", f"subjectAltName=DNS:{socket.gethostname()},DNS:{socket.gethostname()}.local", "-keyout", P(key), "-out", P(cert))
    finally:
        os.umask(old)
    if code:
        raise GpuError(f"The certificate could not be made: {out[-300:]}")


def open_port(on, port):
    """Through a firewall that is on, from home networks only. One that is off stays off."""
    from .gpu import share_port
    if distro.firewalld() or "Status: active" in (run("ufw", "status")[1] if shutil.which("ufw") else ""):
        share_port(on, port)


def command(args, stdin):
    """virtmenu-gpu reach …"""
    if args == ["on"]:                          # the answers come through the input, because they hold the password
        try:
            want = json.loads(stdin.read(8192))
        except ValueError:
            want = None
        if not isinstance(want, dict):
            raise GpuError("The answers did not arrive.")
        turn_on(want)
    elif args == ["near", "fresh"]:
        near_on(fresh=True)
    elif len(args) == 1 and args[0] in (does := {"off": turn_off, "near": near_on, "near-ask": lambda: near_on(True), "near-off": lambda: close(near=False),
                                                 "login-off": lambda: close(vnc=False), "suspend": suspend, "resume": resume, "remove": remove}):
        does[args[0]]()
    elif args == ["show"]:
        print(json.dumps({"near": None, **settings(), "running": running(), "version": __version__}))
        return
    elif args == ["why"]:
        # For another computer that wants to tell its person why there is no picture. Only this service's own words, which hold no secret
        lines = run("journalctl", "-q", "-b", "--no-pager", "-o", "cat", "-n", "40", "-u", SERVICE)[1].splitlines()
        print("\n".join([x for x in lines if not re.match(r"VNC: (\[Errno 32\]|the other end closed)", x)][-15:]))      # a viewer that left explains nothing
        return
    elif args in (["serve"], ["door"]):
        from . import reach_serve
        getattr(reach_serve, args[0])()
        return
    else:
        raise GpuError("usage: virtmenu-gpu reach on|near|near-ask|near-off|login-off|off|show|why|suspend|resume|remove")
    print("READY")
