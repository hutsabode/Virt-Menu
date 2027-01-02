#!/usr/bin/env python3
"""Finds out why MeshCentral shows no screen of this computer. It runs on that computer, in one of two ways:

- From MeshCentral's Terminal tab, with no file to move. The server has this program at its address with /c at the end:
      wget -qO- https://YOUR-SERVER/c | python3
  The same line again shows the report.
- As a file, on the computer's own desktop: python3 mesh-screen-check.py. It asks for the password and shows the report in a window with a Copy button.

It asks you to open this computer's screen in MeshCentral, and listens to the agent for up to five minutes.

It also sets a restart rule for the agent, if you ask for that:
      wget -qO- https://YOUR-SERVER/c | python3 - rule            (rule-off takes it away again)
  MeshCentral's own agent ends when a screen is opened and closed quickly, and says that all went well. Its service only starts it again after a failure, so the
  computer stays away. The rule starts it again in any case. It is a file of ours beside the agent's service (RULE); nothing of MeshCentral is changed.

What the check changes: the agent is restarted with its debug messages turned on, and restarted again without them at the end. Nothing else, and nothing is sent anywhere.
"""
import contextlib
import glob
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

# The fingerprints (start of the SHA384) of the agents that a server set up by us can hand out
KNOWN = {"d841bfbb8c1b": "our own build of 1 January 16:00, shows Wayland",
         "e06f61eb4c63": "our first own build, shows Wayland", "2ec618fb3dc5": "the MeshCentral project's test build, shows Wayland",
         "1bf04d9ced5c": "the older one, CAN'T show Wayland"}
WAIT = 300                                      # seconds for the person to open the screen
# The restart rule. systemd reads such a file on top of the service's own, which stays as MeshCentral wrote it. mesh_agent.py puts the same one there when it
# installs an agent. Stopping the service on purpose still stops it, because systemd doesn't count that as ending.
RULE = "/etc/systemd/system/{unit}.d/virtual-virtman.conf"
RULE_TEXT = "# Made by virtual-virtman: start MeshCentral's agent again whenever it ends. Delete this file to undo it.\n[Service]\nRestart=always\nRestartSec=3\n"
SPOOL = "/run/mesh-screen-check"                # where the Terminal way keeps itself and its report. Only root can write there, and a restart empties it


def run(*command, seconds=15):
    """What a command says, errors too. A check must never stop because one of its tools is missing or hangs."""
    try:
        r = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=seconds)
        return (r.stdout + r.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"({command[0]}: {e})"


def read(path):
    try:
        with open(path, errors="replace") as f:
            return f.read().strip()
    except OSError:
        return ""


def agent_unit():
    """The agent's service and its program. The name depends on how the agent was installed, so it is looked up by the program that runs."""
    for line in run("systemctl", "list-units", "--type=service", "--all", "--plain", "--no-legend").splitlines():
        unit = line.split()[0] if line.split() else ""
        if "mesh" in unit.lower() and "meshcentral" not in unit.lower() and "screen-check" not in unit:   # not the server, and not this check itself
            m = re.search(r"path=([^ ;]+)", run("systemctl", "show", "-p", "ExecStart", "--value", unit))
            return unit, m.group(1) if m else ""
    return "", ""


def rule(on):
    """Set or remove the restart rule. It counts from the next time that the agent ends, so the agent isn't restarted for it, and an open Terminal stays open."""
    unit, _program = agent_unit()
    if not unit:
        print("There is no MeshCentral agent here that runs as a service of systemd.")
        return 1
    path = RULE.format(unit=unit)
    if on:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(RULE_TEXT)
    else:
        with contextlib.suppress(OSError):
            os.unlink(path)
            os.rmdir(os.path.dirname(path))     # only when it is empty: others may have rules of their own in it
    run("systemctl", "daemon-reload")
    now = run("systemctl", "show", "-p", "Restart", "--value", unit)
    if on and now != "always":                  # a later file of somebody else can win
        print(f"The rule is in {path}, but something else on this computer overrules it (Restart={now}).")
        return 1
    print("Done. The MeshCentral agent now starts again by itself whenever it ends." if on else f"Done. Our restart rule is gone (now Restart={now}).")
    return 0


def old_driver(loaded="/sys/module/nvidia/version", folders=("/usr/lib/x86_64-linux-gnu", "/usr/lib/aarch64-linux-gnu", "/usr/lib64", "/usr/lib")):
    """After an update of NVIDIA's driver the old one stays loaded until the next start of the computer, and refuses to work with the new files. Then the agent gets
    no picture, and only says that eglInitialize failed. Returns what to do in plain words, or "" when loaded and installed fit, or there is no such card."""
    have = read(loaded)
    files = {m.group(1) for d in folders for p in glob.glob(f"{d}/libEGL_nvidia.so.*") + glob.glob(f"{d}/libnvidia-glcore.so.*")
             if (m := re.search(r"\.so\.(\d+\.\d[\d.]*)$", p))}         # libEGL_nvidia.so.0 is only a link, so a number with a dot is needed
    if not have or not files or have in files:
        return ""
    return f"The NVIDIA driver was updated. Restart this computer, then its screen should show again. (Loaded: {have}, installed: {', '.join(sorted(files))})"


def sessions():
    """Who is signed in and with which kind of desktop."""
    out = []
    for line in run("loginctl", "list-sessions", "--no-legend", "--no-pager").splitlines():
        number = line.split()[0]
        out.append(run("loginctl", "show-session", number, "-p", "Id", "-p", "User", "-p", "Type", "-p", "Class", "-p", "Desktop", "-p", "Seat", "-p", "State", "-p", "Service",
                       "-p", "LockedHint").replace("\n", " "))
    return "\n".join(out)


def cards():
    """Each graphics card, its driver, and what is plugged into it."""
    out = []
    for card in sorted(glob.glob("/sys/class/drm/card[0-9]*")):
        name = os.path.basename(card)
        if "-" in name:
            out.append(f"  {name}: {read(card + '/status')}, {read(card + '/enabled')}, dpms {read(card + '/dpms')}")
        else:
            driver = os.path.basename(os.path.realpath(card + "/device/driver"))
            out.append(f"{name}: driver {driver}, {read(card + '/device/vendor')}:{read(card + '/device/device')}")
    return "\n".join(out) or "none"


def planes():
    """What the cards show right now: the picture's format and its modifier, which says how it is laid out in the card's memory. The agent must understand both."""
    out = []
    for state in sorted(glob.glob("/sys/kernel/debug/dri/[0-9]*/state")):
        if not re.search(r"/\d{1,2}/state$", state):  # each card is there up to three times: by its number, its place on the bus, and a second number
            continue
        keep, text = False, []
        for line in read(state).splitlines():
            if not line.startswith(("\t", " ")):
                keep = line.startswith(("plane", "crtc"))
                head = line
                continue
            s = line.strip()
            # Only what is in use: a plane with a picture, a crtc that is on
            if keep and re.match(r"(fb=[1-9]|format=|modifier=|size=|rotation=|crtc-pos=|active=1|mode:)", s):
                if head:
                    text.append(head)
                    head = ""
                text.append("  " + s)
        # Planes without a picture have only a position and a rotation left. Leave them out
        text = re.sub(r"(?m)^plane.*\n(?:  (?:crtc-pos|rotation).*\n?)+(?=plane|crtc|\Z)", "", "\n".join(text))
        out.append(f"{state.split('/')[-2]}:\n{text}")
    return "\n".join(out) or "not readable"


def sockets():
    """Where the agent looks for a Wayland or an X desktop."""
    found = [p for p in glob.glob("/run/user/*/wayland-*") + glob.glob("/tmp/.X11-unix/*") if not p.endswith(".lock")]
    return "\n".join(f"{p} (owner {os.stat(p).st_uid})" for p in found) or "none"


def libraries():
    """The libraries that the agent loads only while it runs. Without one of them it has no picture from a real card."""
    have = run("ldconfig", "-p")
    return ", ".join(f"{n}: {'there' if n + ' ' in have else 'MISSING'}" for n in ("libdrm.so.2", "libgbm.so.1", "libEGL.so.1", "libGLESv2.so.2", "libwayland-client.so.0", "libX11.so.6",
                                                                                   "libXtst.so.6"))


def listen(unit):
    """Restart the agent with debug messages, wait until somebody opens the screen, and return what the agent says."""
    folder = f"/run/systemd/system/{unit}.d"    # in /run, so that it is gone after the next start of the computer in any case
    drop = f"{folder}/screen-check.conf"
    started = time.time()
    try:
        os.makedirs(folder, exist_ok=True)
        with open(drop, "w") as f:
            # The agent's service throws away everything that the agent says, so that has to change, too
            f.write("[Service]\nEnvironment=MESH_KVM_DRM_DEBUG=2\nStandardOutput=journal\nStandardError=journal\n")
        run("systemctl", "daemon-reload")
        print("\nRestarting the MeshCentral agent…", flush=True)
        run("systemctl", "restart", unit, seconds=100)
        print("\n>>> Now open this computer's screen in MeshCentral (Desktop, Connect). Leave it open until this continues, at most five minutes.\n"
              "    The computer needs up to a minute to be listed as connected again.", flush=True)
        end, seen, held = time.time() + WAIT, 0, {}
        while time.time() < end:
            time.sleep(1)
            text = run("journalctl", "-u", unit, "-o", "cat", "--no-pager", "--since", f"@{int(started)}")
            # The agent makes a second process of its own for a screen, and says something when it starts on one. Before each other command that it runs there is
            # a second process for a moment, too, so only one that stays for some seconds counts
            held = {p: held.get(p, 0) + 1 for p in children(unit)}
            if not seen and (re.search(r"DRM|KVM|Using X11", text) or max(held.values(), default=0) > 4):
                seen = time.time()
                print("The screen was asked for. Listening for 15 seconds more…", flush=True)
            if seen and time.time() > seen + 15:
                break
        text = run("journalctl", "-u", unit, "-o", "cat", "--no-pager", "--since", f"@{int(started)}")
        lines = short(text.splitlines())
        return ("The screen was asked for." if seen else "NOBODY ASKED FOR THE SCREEN while this listened.") + "\n" + "\n".join(lines)
    finally:
        with contextlib.suppress(OSError):
            os.unlink(drop)
            os.rmdir(folder)
        run("systemctl", "daemon-reload")
        run("systemctl", "restart", unit, seconds=100)


def short(lines):
    """The agent says the same about every picture, many times a second. Each message stays once, whatever numbers are in it, with how often it came. The report
    has to be short, because people copy it by hand out of a terminal."""
    count, first = {}, {}
    for line in lines:
        if re.match(r"(Started|Stopp(ed|ing)) |\S+\.service: ", line):
            continue                            # systemd about the restarts that this check made itself
        kind = re.sub(r"0x[0-9a-f]+|\d+", "#", line)
        count[kind] = count.get(kind, 0) + 1
        first.setdefault(kind, line[:230])
    return [(f"({count[k]}x) " if count[k] > 1 else "") + line for k, line in first.items()][:60]


def children(unit):
    """The processes of the agent's own program, without the first one, which is the agent itself. The ones that it starts for other work are shells."""
    main = run("systemctl", "show", "-p", "MainPID", "--value", unit)
    return [p for p in read(f"/sys/fs/cgroup/system.slice/{unit}/cgroup.procs").split() if p != main and "mesh" in read(f"/proc/{p}/comm")]


def report():
    """Everything, as text. Runs as root."""
    unit, program = agent_unit()
    mark = "not found"
    stays = run("systemctl", "show", "-p", "Restart", "--value", unit) if unit else ""
    with contextlib.suppress(OSError):
        with open(program, "rb") as f:
            mark = hashlib.sha384(f.read()).hexdigest()[:12]
    parts = [("Agent", f"{unit or 'NO AGENT FOUND'}, {run('systemctl', 'is-active', unit) if unit else ''}\n{program}: {mark}, {KNOWN.get(mark, 'not one of ours')}\nstarts again when it ends: {stays}"),
             ("System", f"{re.search('PRETTY_NAME=(.*)', read('/etc/os-release') + chr(10)).group(1)}, kernel {os.uname().release}\n{read('/proc/cmdline')}"),
             ("Who is signed in", sessions()), ("Desktop sockets", sockets()), ("Graphics cards", cards()), ("What they show now", planes()), ("Libraries", libraries())]
    if nvidia := read("/proc/driver/nvidia/version"):
        parts.append(("NVIDIA", f"{old_driver() or 'The loaded driver fits its files.'}\n{nvidia}\nmodeset {read('/sys/module/nvidia_drm/parameters/modeset')}"))
    if unit:
        parts.append(("What the agent said", listen(unit)))
        parts.append(("Blocked by the system", run("sh", "-c", "journalctl -k --no-pager -o cat --since -10min | grep -iE 'apparmor.*denied.*mesh|segfault|drm.*error' | tail -8") or "nothing"))
    return "MeshCentral screen check\n" + "\n".join(f"\n== {title}\n{text}" for title, text in parts) + "\n"


def show(text):
    """The report in a window with a Copy button. Returns False where there is no desktop to show it on."""
    if not (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")):
        return False
    try:
        import gi
        gi.require_version("Gdk", "4.0")
        gi.require_version("Gtk", "4.0")
        from gi.repository import Gdk, Gtk
        if not Gtk.init_check():
            return False
    except (ImportError, ValueError):
        return False

    def start(app):
        window = Gtk.ApplicationWindow(application=app, title="MeshCentral screen check", default_width=900, default_height=650)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        copy = Gtk.Button(label="Copy the report")
        copy.add_css_class("suggested-action")

        def pressed(_):
            Gdk.Display.get_default().get_clipboard().set_content(Gdk.ContentProvider.new_for_value(text))
            copy.set_label("Copied. Paste it into the chat, then close this window")
        copy.connect("clicked", pressed)
        view = Gtk.TextView(editable=False, monospace=True)
        view.get_buffer().set_text(text)
        scroll = Gtk.ScrolledWindow(vexpand=True, child=view)
        box.append(copy)
        box.append(scroll)
        window.set_child(box)
        window.present()
    app = Gtk.Application(application_id="local.mesh.screencheck")
    app.connect("activate", start)
    app.run([])
    return True


def from_terminal():
    """The way over MeshCentral's own Terminal. That terminal hangs on the agent, which has to be restarted, so the check goes on by itself as a service and
    the person comes back for the report with the same line."""
    if sys.argv[1:] in (["rule"], ["rule-off"]):
        return rule(sys.argv[1] == "rule")
    if problem := old_driver():                 # then there is nothing to listen for, and the person gets the answer at once
        print("\n" + problem)
        return 0
    done = SPOOL + ".txt"
    if run("systemctl", "is-active", "mesh-screen-check") in ("active", "activating"):
        print("Still listening. Open the Desktop tab and press Connect. Wait 30 seconds, then run this line again.")
        return 0
    text = read(done)
    if text and time.time() - os.stat(done).st_mtime < 1800:
        print("\n" + text + "\n(End of the report. Copy everything above.)")
        os.unlink(done)                         # so that the line starts a new check the next time
        return 0
    with open(SPOOL + ".py", "w") as f:
        f.write(SOURCE)                         # noqa: F821 - its own text, and the server puts it in front, see server() in mesh_setup.py
    with open(done, "w"):
        pass
    said = run("systemd-run", "--collect", "--quiet", "--unit=mesh-screen-check", "/bin/sh", "-c", f"sleep 3; exec {sys.executable} -I {SPOOL}.py --root {done}")
    if said:
        print(said)
        return 1
    print("\nThe check has started. This terminal will close now, that is normal.\n\n1. Wait one minute.\n2. Desktop tab: Connect. Wait 30 seconds.\n"
          "3. Terminal tab: Connect, and run the same line again. It shows the report.\n")
    return 0


def main():
    if "SOURCE" in globals():                   # the server put the program's own text in front of it, which a program from a pipe can't get at otherwise
        if os.geteuid() == 0:
            return from_terminal()
        print("This needs root. Put sudo in front of python3:  … | sudo python3")
        return 1
    if len(sys.argv) == 3 and sys.argv[1] == "--root":
        # The part that runs as root. It writes into a file that the person made, so that the report arrives in a window of theirs
        text = report()
        # "r+" and not "w": the system refuses root to "create" a file of somebody else in /tmp, even when it is there already
        with open(sys.argv[2], "r+") as f:
            f.write(text)
        return 0
    with tempfile.NamedTemporaryFile("r", prefix="mesh-check-", suffix=".txt") as f:
        command = [sys.executable, "-I", os.path.abspath(__file__), "--root", f.name]
        if os.geteuid() != 0:
            if not shutil.which("sudo"):
                print("Please run this as root, because there is no sudo here.")
                return 1
            command.insert(0, "sudo")
        subprocess.run(command, check=False)
        text = f.read()
    if not text:
        print("There is no report. What is written above says why.")
        return 1
    print("\n" + text, flush=True)
    show(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
