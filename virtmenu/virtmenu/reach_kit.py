"""The small piece that shows a real computer's own screen without virtual-virtman on that computer. No GTK here.

part() puts it together from the files of the virtual-virtman that runs here: our helper, which reads the finished picture, and the few modules of the VNC service, see
reach_serve.py. The other computer needs Python and nothing else: no libvirt, no GTK, and no download. ssh_there.py writes it there as root, after the person was asked.

There it is one folder, FOLDER, with one program. "virtmenu-screen remove" ends the service and forgets its settings, and then the folder can go. Where virtual-virtman itself is installed, this is not needed."""
import base64
import hashlib
import os

FOLDER = "/usr/lib/virtmenu-screen"
PROGRAM = FOLDER + "/virtmenu-screen"
HERE = os.path.dirname(os.path.abspath(__file__))
# What reach_serve.py needs, directly or through another one. A test compares this with what Python really loads
MODULES = ("__init__", "arrange", "card_vnc", "debug", "distro", "gpu", "link", "own_files", "picture_memory", "reach", "reach_serve", "scancodes", "wire")
HELPERS = os.path.join(os.path.dirname(HERE), "helper", "linux", "virtmenu-helper"), "/usr/lib/virtmenu/helper/linux/virtmenu-helper"

# The same words as "virtmenu-gpu reach", so that both can be used in the same way. -I: nothing from the account or the folder that it is started in gets in
START = f"""#!/usr/bin/python3 -I
import os
import sys
sys.dont_write_bytecode = True
sys.path.insert(0, {FOLDER!r})
from virtmenu import gpu, reach
args = sys.argv[1:]
if os.geteuid() and args not in (["show"], ["door"]):
    sys.exit("This needs root.")
try:
    reach.command(args, sys.stdin)
except gpu.GpuError as e:
    sys.exit(str(e))
"""


def part(_group=""):
    """Everything that ssh_there.py needs to put the piece on another computer, as root: the files, what starts and stops it, and what the account virtmenu may run there with
    sudo. _group: who may use the door there. The service finds that out by itself, see reach_serve._near(). Raises FileNotFoundError when the helper is missing here."""
    helper = next((h for h in HELPERS if os.path.isfile(h)), None)
    if not helper:
        raise FileNotFoundError("virtual-virtman's helper is missing on this computer. Install virtual-virtman again.")
    files = {PROGRAM: (0o755, START.encode()), f"{FOLDER}/virtmenu-helper": (0o755, read(helper))}
    files |= {f"{FOLDER}/virtmenu/{m}.py": (0o644, read(os.path.join(HERE, m + ".py"))) for m in MODULES}
    return {"name": "screen", "title": "Its own screen", "version": hashlib.sha256(repr(sorted(files.items())).encode()).hexdigest()[:12], "arch": "x86_64",
            "files": {path: [mode, base64.b64encode(data).decode()] for path, (mode, data) in files.items()}, "units": [],
            # fresh: a service that runs already goes on with the old program otherwise
            "start": [[PROGRAM, "near", "fresh"]], "stop": [[PROGRAM, "remove"]],
            "rules": [f"{PROGRAM} near-ask", f"{PROGRAM} why"]}


def read(path):
    with open(path, "rb") as f:
        return f.read()
