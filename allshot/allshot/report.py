"""Keeps a short log of what All Shot did, and makes the debug report from it. Nothing is sent anywhere: the user copies it."""
import logging
import logging.handlers
import os
import platform

from . import VERSION, capture

LOG = os.path.join(os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "allshot", "log.txt")


def start():
    """Write the log to a file too. It starts over at 200 kB and keeps one older part, so it never grows large."""
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        out = logging.handlers.RotatingFileHandler(LOG, maxBytes=200_000, backupCount=1, encoding="utf-8")
    except OSError:
        return                                  # a full or read-only disk must not stop the pictures
    out.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    logging.getLogger("allshot").addHandler(out)


def text(settings, shown):
    """The report. shown: (monitors, VMs, problem) as the window lists them, or None before it has looked."""
    monitors, machines, problem = shown or ([], [], None)
    lines = [f"All Shot {VERSION}, {platform.platform()}", ""]

    def ticks(key):
        both = [name for name, on in zip(("combined", "own file"), capture.choice(settings, key)) if on]
        return " and ".join(both) or "NOT TICKED"
    lines += [f"Monitor {m['id']}, {m['pixels'][0]} x {m['pixels'][1]}: {ticks('monitor:' + m['id'])}" for m in monitors]
    for vm in machines:
        names = capture.names_seen(settings, vm["uuid"])
        lines.append(f"VM {vm['name']}: own card {vm['gpu']}, 3D {vm['accelerated']}, private network {vm['link']}")
        lines += [f"  Monitor {i + 1}, {name or 'not seen yet'}: {ticks(key)}"
                  for i, (name, key) in enumerate(zip(names, capture.keys_of(vm["uuid"], names)))]
    lines += [problem] if problem else []
    try:
        with open(LOG, encoding="utf-8", errors="replace") as f:
            lines += ["", "Log:", *f.read().splitlines()[-200:]]
    except OSError:
        lines += ["", "There is no log yet."]
    return "\n".join(lines) + "\n"
