"""The program virtmenu-pair: shows the code with which another computer gets connected to this one, see pairing.py.

virtmenu-pair --desktop   waits in the background of every desktop session, and opens a small window when a computer asks. It is an ordinary window, so it also shows over VNC,
                          RDP and MeshCentral. Where this computer is not prepared, it ends at once.
virtmenu-pair             does the same in a terminal, for a computer to which nobody is logged in on the desktop. When the other one is running, it repeats what that shows.
virtmenu-pair --window    the window itself. The first one starts it, so that no memory is needed for GTK while nobody asks."""
import json
import os
import signal
import subprocess
import sys
import threading
import time

from . import __version__, pairing, ssh_there

PROGRAM = next((p for p in ("/usr/bin/virtmenu-pair", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "virtmenu-pair")) if os.path.exists(p)), "")
WARNING = "Type it only into virtual-virtman on that computer. Whoever has this code can manage the VMs here, and nobody needs it for anything else."


def notes():
    """The file in which the background program leaves what it shows, for the one in a terminal. Only this account may read it."""
    return os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "virtmenu", "pair.json")


def note(**what):
    os.makedirs(os.path.dirname(notes()), exist_ok=True)
    ssh_there.write(notes(), json.dumps({"pid": os.getpid(), "version": __version__, **what}))


def noted():
    """What the background program shows now, or {} when it does not run."""
    try:
        got = json.loads(ssh_there.read(notes()) or "{}")
        with open(f"/proc/{int(got['pid'])}/cmdline", "rb") as f:      # its number could belong to another program by now
            return got if b"virtmenu-pair" in f.read() else {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def keep_running():
    """Have the background program run from now on when this computer is prepared. Without this it would start with the next login. After an update, the new one takes over."""
    now = noted()
    if now and now.get("version") != __version__:
        os.kill(now["pid"], signal.SIGTERM)
        time.sleep(0.5)
        now = {}
    if not now and PROGRAM and not pairing.ready():
        subprocess.Popen([PROGRAM, "--desktop"], start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ---------------------------------------------------------------- in the background

def in_window(request):
    """Show one request in a window, in a process of its own. The two talk in lines: the state goes there, and a click on Refuse comes back."""
    note(code=request.code, name=request.name, address=request.address)
    window = subprocess.Popen([sys.executable, PROGRAM, "--window"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    def tell():
        try:
            window.stdin.write(json.dumps({"state": request.state, "words": request.words(), "code": request.code, "name": request.name, "address": request.address}) + "\n")
            window.stdin.flush()
        except OSError:                         # it was closed
            pass

    def changed():
        tell()
        note(words=request.words())

    def listen():
        said = window.stdout.read()             # until the window is gone
        if "refuse" in said:                    # without that word it could not open, and then the code can still be read in a terminal
            request.refuse()
        window.wait()
    request.changed = changed
    tell()
    threading.Thread(target=listen, daemon=True).start()


def desktop():
    """The background program."""
    if pairing.ready():
        return 0
    try:
        listener = pairing.Listener(in_window)
    except OSError:                             # one is running already
        return 0
    note()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        while not pairing.ready():              # it ends by itself when the VMs are not shared any more
            time.sleep(20)
    finally:
        listener.close()
        if noted().get("pid") == os.getpid():
            os.unlink(notes())
    return 0


# ---------------------------------------------------------------- in a terminal

def code_text(name, address, code):
    return f"\n{name} ({address}) wants to connect to this computer. The code for it:\n\n    {pairing.spaced(code)}\n\n{WARNING}\nTo refuse it, press Ctrl+C.\n"


def terminal():
    """For a person at a prompt, also over SSH."""
    why = pairing.ready()
    if why:
        print(why, file=sys.stderr)
        return 1
    over = threading.Event()
    end = []

    def show(request):
        def changed():
            print(request.words(), flush=True)
            if request.state == "done":
                end.append(0)
                over.set()
        request.changed = changed
        print(code_text(request.name, request.address, request.code), flush=True)
    try:
        listener = pairing.Listener(show)
    except OSError:
        listener = None
    print("Waiting. Press Connect in virtual-virtman on the other computer and choose this one. The code then shows here. Ctrl+C ends this.", flush=True)
    last = {}
    try:
        while not over.wait(0.5):
            if listener:
                continue
            now = noted()                       # the desktop's program has the port, so repeat what it shows
            if not now:
                print("Something else uses the port for this, or the desktop session has ended. Start virtmenu-pair again.", file=sys.stderr)
                return 1
            if now != last and now.get("code"):
                print(code_text(now["name"], now["address"], now["code"]).replace("To refuse it, press Ctrl+C.", "It also shows in a window on the desktop, where it can be refused."), flush=True)
            elif now != last and now.get("words") and last:
                print(now["words"], flush=True)
                if "is connected" in now["words"]:
                    return 0
            last = now
    except KeyboardInterrupt:
        print()
        return 1
    finally:
        if listener:
            time.sleep(0.3)                     # the last word to the other computer
            listener.close()
    return end[0]


# ---------------------------------------------------------------- the window

def window():
    """Shows what comes in on its input. Refuse and the window's own cross both refuse, as long as the code is good."""
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import GLib, Gtk, Pango
    GLib.set_prgname("virtmenu")
    if not Gtk.init_check([])[0]:
        return 1
    w = Gtk.Window(title="virtual-virtman: another computer wants to connect", icon_name="virtmenu", resizable=False, window_position=Gtk.WindowPosition.CENTER, border_width=24)
    w.set_keep_above(True)                      # it was asked for a moment ago and the person looks for it
    w.stick()
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
    who, code, more = (Gtk.Label(wrap=True, max_width_chars=52, xalign=0) for _ in range(3))
    code.set_xalign(0.5)
    code.set_selectable(True)
    big = Pango.AttrList()
    for a in (Pango.attr_scale_new(3.2), Pango.attr_weight_new(Pango.Weight.BOLD), Pango.attr_family_new("monospace")):
        big.insert(a)
    code.set_attributes(big)
    refuse = Gtk.Button(label="Refuse", halign=Gtk.Align.END)
    for x in (who, code, more, refuse):
        box.add(x)
    w.add(box)
    now = {"state": ""}

    def close(*_):
        if now["state"] == "shown":
            print("refuse", flush=True)
        Gtk.main_quit()
        return False

    def show(line):
        now.update(json.loads(line))
        if now["state"] == "shown":
            who.set_text(f"{now['name']} ({now['address']}) wants to see and manage the VMs of this computer. Type this code there:")
            code.set_text(pairing.spaced(now["code"]))
            more.set_text(WARNING + f" It is good for {pairing.LASTS // 60} minutes and for one attempt.")
            w.show_all()
            w.present()
            GLib.idle_add(lambda: code.select_region(0, 0) and False)      # GTK marks the text that gets the focus, which looks as if it had to be copied
        else:
            who.set_text(now["words"])
            code.hide()
            more.hide()
            refuse.set_label("Close")
            if now["state"] in ("done", "gone", "refused"):       # nothing to read twice. The others stay, because they say what to do
                GLib.timeout_add_seconds(6, close)
        return False

    def read():
        for line in sys.stdin:
            GLib.idle_add(show, line)
    refuse.connect("clicked", close)
    w.connect("delete-event", close)
    threading.Thread(target=read, daemon=True).start()
    Gtk.main()
    return 0


def main(args):
    if args == ["--desktop"]:
        return desktop()
    if args == ["--window"]:
        return window()
    if args:
        print(__doc__.strip())
        return 0 if args[0] in ("-h", "--help", "help") else 2
    return terminal()
