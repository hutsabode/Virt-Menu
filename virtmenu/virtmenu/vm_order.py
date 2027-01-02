"""The order of the VMs in every list: the one that was created first is at the top, a new one comes at the bottom.

libvirt does not record when a VM was created, so virtual-virtman writes the order down itself. A VM that it has not seen before goes to
the end. Only for those that were there before virtual-virtman began with this, the files of each VM have to tell its age, and that is an
estimate. The person can correct it with a right click on a VM.
"""
import glob
import os
import subprocess
import threading

from . import own_files
from .debug import log

FILE = os.path.join(own_files.config_dir(), "virtmenu", "vm-order.json")     # {connection: [the VMs' UUIDs, the oldest first]}
LOGS, DEFINITIONS = "/var/log/libvirt/qemu", "/etc/libvirt/qemu"
_lock = threading.Lock()                        # several connections are looked at at the same time


def _load():
    """The orders of all connections. A missing or damaged file means that nothing is known yet."""
    return own_files.read_json(FILE, {})


def _save(data):
    """Write the orders down. When that fails, it is only noted in the log."""
    try:
        own_files.write_json(FILE, data, aside=".tmp")
    except OSError as e:                        # the lists still work, only the order may be another one the next time
        log.warning("The order of the VMs could not be saved: %s", e)


def births(paths):
    """{path: when the file was made} for those where the file system knows. Python cannot ask for that time, stat can."""
    if not paths:
        return {}
    try:
        said = subprocess.run(["stat", "-c", "%W %n", "--", *paths], capture_output=True, text=True, timeout=10, check=False).stdout
    except (OSError, subprocess.TimeoutExpired):
        return {}
    found = (line.split(" ", 1) for line in said.splitlines())
    return {path: int(when) for when, path in found if when.isdigit() and int(when) > 0}


def ages(vms):
    """{UUID: about when it was created} from the files of the VMs of this computer. vms: [(UUID, name, its disk images)]

    The oldest file counts. The log is made at the first start and stays. The definition is a new file after every change, so it only
    says that the VM is not younger. An image that several VMs share says nothing about any one of them."""
    shared = [p for _u, _n, images in vms for p in set(images)]
    files = {u: [*glob.glob(f"{LOGS}/{glob.escape(name)}.log*"), f"{DEFINITIONS}/{name}.xml", *(p for p in images if shared.count(p) == 1)] for u, name, images in vms}
    born = births(sorted({p for paths in files.values() for p in paths}))
    return {u: min(times) for u, paths in files.items() if (times := [born[p] for p in paths if p in born])}


def in_order(uri, vms, look):
    """The VMs of a connection, the oldest first. vms: [dict with uuid and name]. look: a function that gives ages() of these VMs. It is
    only asked for VMs that are new here, because it reads files."""
    with _lock:
        data = _load()
        known = data.get(uri, [])
        new = [v for v in vms if v["uuid"] not in known]
        if new:
            when = look(new)
            # Without any trace of its age, a VM comes after the others. The name makes that order the same each time.
            new.sort(key=lambda v: (when.get(v["uuid"], float("inf")), v["name"].lower()))
            known = data[uri] = known + [v["uuid"] for v in new]
            _save(data)
    place = {u: i for i, u in enumerate(known)}
    return sorted(vms, key=lambda v: place[v["uuid"]])


def shift(uri, shown, uuid, step):
    """Put a VM one place higher (step -1) or lower (1) among those that the list shows. shown: their UUIDs in order.

    The order also holds deleted VMs, so that one that comes back gets its place again. The VM therefore changes places with its
    neighbour in the list, not with whatever is next to it in the file."""
    at = shown.index(uuid) + step
    if not 0 <= at < len(shown):
        return
    with _lock:
        data = _load()
        known = data.get(uri, [])
        if uuid in known and shown[at] in known:
            a, b = known.index(uuid), known.index(shown[at])
            known[a], known[b] = known[b], known[a]
            _save(data)
