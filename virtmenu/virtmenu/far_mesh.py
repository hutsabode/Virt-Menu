"""Puts virtual-virtman's helper on a MeshCentral computer, and takes it away again. The agent there does the work, because it has the rights and the connection already. No GTK here.

It is only for showing this computer's programs there as windows. The helper gets the certificate of this computer and may take nothing from anybody else. In return it says its own one, so from then on
both know each other, see far.py. Whoever runs the MeshCentral server could come in between at this moment, and only then. That is no new risk: the server can do whatever it likes on that
computer anyway, because its agent obeys it.

Nothing is put in without the person's yes. The question is asked in far_pages.py."""
import base64
import json
import re
import secrets
import threading
import time
import uuid

from .debug import log
from .mesh import MeshError

WINDOWS = (1, 2, 3, 4, 42, 43)                  # MeshCentral's numbers for its agents on Windows
LONG = 90                                       # seconds for the helper's installation. A slow disk and a virus scanner can take their time
SHORT = 20
ONE = threading.Lock()                          # the answers of an agent don't say clearly to whom they belong, so only one computer is worked on at a time
PIECE = 1 << 15                                 # bytes of a file in one message
ANSWER = re.compile(r"^(DONE|VERSION|CERT|TAKEN|PROBLEM|FOLDER|MACHINE|BOOT)\b ?(.*?)\r?$", re.M)


class Taken(MeshError):
    """The computer shows somebody else's windows already. name: whose."""

    def __init__(self, name):
        super().__init__(f"It is connected to {name} already.")
        self.name = name


class Here(MeshError):
    """It is the very computer on which virtual-virtman runs."""


class OurVm(MeshError):
    """It is a VM that virtual-virtman reaches without MeshCentral already. uuid: which one."""

    def __init__(self, uuid):
        super().__init__("It is a VM of this computer.")
        self.uuid = uuid


HARDWARE = re.compile(r"(?:LastConfig\s+REG_SZ\s+\{|^HARDWARE )([0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12})", re.M)
ASK_HARDWARE = "reg query HKLM\\SYSTEM\\HardwareConfig /v LastConfig", "echo HARDWARE $(cat /sys/class/dmi/id/product_uuid)"       # in Windows, and in Linux


def hardware(text):
    """The number of the computer's mainboard in such an answer, in both ways in which programs write it, as a set. For a VM, it is the uuid that libvirt knows."""
    m = HARDWARE.search(text)
    return {str(uuid.UUID(m[1])), str(uuid.UUID(bytes_le=uuid.UUID(m[1]).bytes))} if m else set()


def whose_hardware(server, computer):
    """hardware() of this computer. It only asks and changes nothing there."""
    win = windows(computer)
    with ONE:
        return hardware(run(server, computer.id, one_line(ASK_HARDWARE[0]) if win else ASK_HARDWARE[1], 1 if win else 3, SHORT))


def boot_id():
    """Linux makes a new one at each start, so two computers never have the same, not even when one is a copy of the other."""
    try:
        with open("/proc/sys/kernel/random/boot_id", encoding="ascii") as f:
            return f.read().strip()
    except (OSError, ValueError):
        return ""


def windows(computer):
    return computer.kind in WINDOWS or "windows" in computer.system.lower()


def run(server, node, text, kind, wait):
    """Have the agent do this with the system's rights, and return what came out. kind: 1 for Windows' cmd, 3 for a Linux shell."""
    told, out = [], []
    with server.lock:                           # two answers can come: the server's, and then the agent's
        server.asked["runcommands"], server.asked["msg:runcommands"] = told, out
    if not server.send({"action": "runcommands", "nodeids": [node], "type": kind, "cmds": text, "runAsUser": 0, "reply": True, "responseid": secrets.token_hex(6)}):
        raise MeshError("There is no connection to the MeshCentral server now.")
    until = time.monotonic() + wait
    while not out and time.monotonic() < until:
        if told and (why := (told[0] or {}).get("result", "no connection")) != "OK":
            raise MeshError("Your account on the MeshCentral server may not run commands on this computer. Whoever runs the server can allow it (Remote Commands)." if why == "Access denied"
                            else f"The MeshCentral server did not pass the command on: {why}.")
        time.sleep(.05)
    if not out or out[0] is None:
        raise MeshError("The agent there did not say how it went. An old MeshCentral server or agent can't do this, and a newer one may do it in another way." if wait >= LONG else
                        "The agent there did not answer. If that computer has just started, or has just gone off, try again in a minute.")
    return out[0].get("result") or ""


def one_line(*commands):
    """Commands for Windows' cmd, one after the other. In one line, because the agent types everything into cmd at once, and the cmd of Wine then loses all lines but the first. A variable that is set in the
    line would only count in the next one, so none is set here. cmd repeats the line before it does it, and said() looks only at the beginnings of lines."""
    return " & ".join((*commands, "exit"))


def said(text):
    """{word: what comes after it} of the helper's answer. Everything else, such as the commands that Windows repeats, is left out."""
    return {word: rest.strip() for word, rest in ANSWER.findall(text)}        # cmd writes the space before an "&" as well


def put(server, node, folder, files):
    """Write files there. files: {name: bytes}. Over the same way as MeshCentral's own page for files."""
    import websocket

    from . import mesh
    way = mesh.Screen(server, node, lambda *_: None)
    try:
        way.join(5)                             # 5: files
        ws = way.ws
        ws.settimeout(SHORT)
        while (got := ws.recv()) not in ("c", "cr", b"c", b"cr"):
            if not got:
                raise MeshError("The agent there does not take files now.")
        ws.send("5")

        def hear(*wanted):
            """Wait for one of these words. The agent sends other messages in between."""
            until = time.monotonic() + 3 * SHORT        # the person there may be asked first, if the server is set up like that
            while time.monotonic() < until:
                try:
                    got = ws.recv()
                    m = json.loads(got) if got else None
                except ValueError:
                    continue
                if m is None:
                    break
                if m.get("action") == "uploaderror":
                    raise MeshError("The agent there can't write into its folder.")
                if m.get("action") in wanted:
                    return
                if m.get("ctrlChannel") and m.get("type") == "ping":
                    ws.send(json.dumps({"ctrlChannel": "102938", "type": "pong"}))
            raise MeshError("The agent there stopped taking the file, or your account may not write files on this computer.")
        for name, data in files.items():
            ws.send_binary(json.dumps({"action": "upload", "reqid": 1, "path": folder, "name": name, "size": len(data)}).encode())
            hear("uploadstart")
            for at in range(0, len(data), PIECE):
                ws.send_binary(b"\0" + data[at:at + PIECE])     # the zero says that what follows is no command, whatever it looks like
                hear("uploadack")
            ws.send_binary(b'{"action":"uploaddone","reqid":1}')
            hear("uploaddone")
    except (websocket.WebSocketException, OSError) as e:
        raise MeshError(f"The way for the files broke off: {e}") from e
    finally:
        way.close()


def _folder(server, node, win):
    """Make a folder that only the system can use, with a name that nobody can guess. Returns (what it is called there, the kind of processor, Linux' number of this start, hardware())."""
    name = "virtual-virtman-" + secrets.token_hex(12)
    if win:
        at = f"%SystemRoot%\\Temp\\{name}"
        text = one_line(f'mkdir "{at}"', f'icacls "{at}" /inheritance:r /grant *S-1-5-18:(OI)(CI)F /grant *S-1-5-32-544:(OI)(CI)F >nul', "echo.", f"echo FOLDER {at}",
                        "echo MACHINE %PROCESSOR_ARCHITECTURE% %PROCESSOR_ARCHITEW6432%", ASK_HARDWARE[0])        # the second one only says something when the agent is a 32-bit program on a 64-bit Windows
    else:
        text = f"umask 077\nmkdir /var/tmp/{name} && echo FOLDER /var/tmp/{name}\necho MACHINE $(uname -m)\necho BOOT $(cat /proc/sys/kernel/random/boot_id)\n{ASK_HARDWARE[1]}"
    text = run(server, node, text, 1 if win else 3, SHORT)
    got = said(text)
    if "FOLDER" not in got or name not in got["FOLDER"]:
        raise MeshError("The agent there could not make a folder for the helper.")
    return got["FOLDER"], got.get("MACHINE", ""), got.get("BOOT", ""), hardware(text)


def put_in(server, computer, helpers, settings, vms=()):
    """Put the helper on this computer and connect it. helpers: {"windows": bytes, "linux": bytes}. settings: far.settings_for(). vms: the uuids of those
    that get their programs without MeshCentral. Returns (its certificate, the helper's version)."""
    win, node = windows(computer), computer.id
    with ONE:
        folder, machine, boot, board = _folder(server, node, win)
        try:
            if boot and boot == boot_id():      # before anything is installed. Its helper would lend this computer its own monitors
                raise Here(f"{computer.name} is the computer that you are using now, so there is nothing to connect.")
            if board & set(vms):                # the helper there keeps to the line that it has as a VM, which is the quicker one
                raise OurVm(next(iter(board & set(vms))))
            if not any(m in machine.split() for m in (("AMD64", "ARM64") if win else ("x86_64",))):      # Windows on ARM runs programs for the others, too
                raise MeshError(f"The helper is made for Intel and AMD processors. This computer has another one ({machine or 'it does not say which'}).")
            name = "virtmenu-helper.exe" if win else "virtmenu-helper"
            put(server, node, folder, {name: helpers["windows" if win else "linux"], "settings": settings})
            if win:
                text = one_line(f'start /wait "" "{folder}\\{name}" far on "{folder}\\settings" "{folder}\\answer"', "echo.", f'type "{folder}\\answer"')
            else:
                text = f"cd {folder} && chmod 700 {name} && ./{name} far on settings answer; echo; cat answer"
            out = run(server, node, text, 1 if win else 3, LONG)
        finally:
            try:
                run(server, node, one_line(f'rmdir /s /q "{folder}"') if win else f"rm -rf {folder}", 1 if win else 3, SHORT)
            except MeshError as e:
                log.info("The folder %s could not be removed there: %s", folder, e)
    got = said(out)
    if "TAKEN" in got:
        raise Taken(got["TAKEN"])
    if "DONE" not in got or "CERT" not in got:
        log.info("The helper on a MeshCentral computer said: %s", out[-2000:])
        raise MeshError(got.get("PROBLEM") or "The helper did not start there. A virus scanner may have stopped it. The debug report has what came back.")
    return base64.b64decode(got["CERT"]), got.get("VERSION", "")


def take_out(server, computer):
    """Disconnect this computer, and remove the helper if it was put in only for this. Returns whether the helper itself is gone."""
    win, name = windows(computer), secrets.token_hex(8)
    if win:
        # The program can't delete itself while it runs, so what is left is deleted after it
        its, answer = "%ProgramW6432%\\Virt Menu Helper", f"%SystemRoot%\\Temp\\{name}"
        text = one_line(f'(if not exist "{its}\\virtmenu-helper.exe" echo DONE removed>"{answer}")',         # in brackets, or the rest of the line would belong to the "if"
                        f'(if exist "{its}\\virtmenu-helper.exe" start /wait "" "{its}\\virtmenu-helper.exe" far off "{answer}")', "echo.", f'type "{answer}"',
                        # A helper that stays, because it is a VM's own one, reads only at its start that it has no line through here any more. Until 1.124.2.2 it went on waiting for that line until the
                        # VM was started anew, and didn't take its normal one: no program and no mouse went there
                        f'(findstr /c:"DONE removed" "{answer}" >nul || (net stop VirtMenuHelper & net start VirtMenuHelper))',
                        f'(findstr /c:"DONE removed" "{answer}" >nul && rmdir /s /q "{its}")', f'del "{answer}"')
    else:
        text = ("h=/usr/local/sbin/virtmenu-helper; a=$(mktemp)\nif [ -x $h ]; then $h far off $a; echo; cat $a; grep -q 'DONE removed' $a || systemctl restart virtmenu-helper.service; "
                "else echo DONE removed; fi\nrm -f $a")
    with ONE:
        out = run(server, computer.id, text, 1 if win else 3, LONG)
    got = said(out)
    if "DONE" not in got:
        log.info("Removing the helper on a MeshCentral computer said: %s", out[-2000:])
        raise MeshError(got.get("PROBLEM") or "The helper there did not say that it is removed.")
    return got["DONE"] == "removed"


