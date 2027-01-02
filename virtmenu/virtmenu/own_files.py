"""Reading and writing the program's own files, in one place for all parts of it. No GTK, no libvirt and nothing else of virtual-virtman here, so that
everything can use it, also the parts that run as root or in the background."""
import hashlib
import json
import os


def config_dir():
    """Where the person's programs keep their settings."""
    return os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")


def state_dir():
    """Where the person's programs keep what they note down by themselves, such as logs."""
    return os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")


def read_json(path, otherwise):
    """What a file of ours has. otherwise: what to give when the file is missing or damaged, or has another kind of thing in it than otherwise is.
    The program must start and work all the same, so this never fails.

    Files where the person has to hear of damage don't come through here, such as the notes (notebook.py): those must not be saved over."""
    try:
        with open(path, encoding="utf-8") as f:
            found = json.load(f)
        return found if isinstance(found, type(otherwise)) else otherwise
    except (OSError, ValueError):
        return otherwise


def write_text(path, text, mode=None, folder_mode=0o777, sync=False, aside=".new"):
    """Write a file beside the old one and then exchange the two, so that a crash or a full disk never leaves half a file and nobody reads one.

    mode: the rights of the file, for example 0o600 when only its owner may read it. It has them before anything is in it. None: the usual rights.
    folder_mode: the rights of its folder, when that has to be made first.
    sync: wait until it is on the disk before the old one goes, for what cannot be made again or what the start of the computer depends on.
    aside: what the name of the new file ends with until the exchange. Where two programs may write the same file at once, it has to be another one
    for each of them. Elsewhere it stays the same, so that what a crash leaves behind is used up by the next time and does not pile up."""
    os.makedirs(os.path.dirname(path), mode=folder_mode, exist_ok=True)
    new = path + aside
    with open(new, "w", encoding="utf-8", opener=lambda p, flags: os.open(p, flags, 0o666 if mode is None else mode)) as f:
        if mode is not None:
            os.fchmod(f.fileno(), mode)         # one that a crash left there keeps its own rights otherwise
        f.write(text)
        if sync:
            f.flush()
            os.fsync(f.fileno())
    os.replace(new, path)


def write_json(path, what, plain=True, **how):
    """The same for anything that JSON can hold. plain: write letters such as é as numbers, which every program can read. how: see write_text()."""
    write_text(path, json.dumps(what, indent=1, ensure_ascii=plain), **how)


def download(source, out, stopped, progress, total, stop):
    """Copy a download into an open file, piece by piece, and return its SHA-256 as text, to compare it with what it should be.

    stopped: asked before each piece whether the person has stopped it. stop: the exception for that, which is another one in each part of the program.
    progress: called after each piece with how much is there and total."""
    sha, done = hashlib.sha256(), 0
    while chunk := source.read(1 << 20):
        if stopped():
            raise stop("Stopped.")
        out.write(chunk)
        sha.update(chunk)
        done += len(chunk)
        progress(done, total)
    return sha.hexdigest()
