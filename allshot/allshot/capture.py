"""Takes all pictures at once and saves them. No windows here."""
import concurrent.futures
import json
import logging
import os
import re
import time

from . import ShotError, combine, monitors, vms

SETTINGS = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "allshot", "settings.json")
log = logging.getLogger("allshot")          # goes into the debug report, see report.py


def pictures_folder():
    from gi.repository import GLib
    base = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_PICTURES) or os.path.expanduser("~")
    return os.path.join(base, "All Shot")


def load():
    """default: [in the combined picture, as a file of its own] for every screen without a choice in "screens".
    screens: the same per "monitor:<plug>", "vm:<uuid>" or, if a VM has several, "vm:<uuid>:<name of its screen>", see keys_of().
    seen: the screens each VM had the last time, by uuid: [[name, width, height]]. The window lists them from here."""
    settings = dict(folder=pictures_folder(), default=[True, False], screens={}, seen={}, delay=0, shortcut_offered=False)
    try:
        with open(SETTINGS, encoding="utf-8") as f:
            settings.update(json.load(f))
    except (OSError, ValueError):
        pass
    for key in settings.pop("skip", []):            # from version 1.0
        settings["screens"].setdefault(key, [False, False])
    _forget_numbers(settings)
    return settings


def _forget_numbers(settings):
    """Up to version 1.4 a VM's screens were ticked by number. The numbers can mean other monitors after a card or a monitor is added, so
    an old "no" could silently leave out a new monitor. Which one a number meant is not known any more, so the whole VM gets what any of
    its screens had: rather a picture too many than one missing without a word."""
    chosen, heads = settings["screens"], settings.pop("heads", {})
    old = [k for k in chosen if re.fullmatch(r"vm:[^:]+:\d+", k)]
    for vm in {k.rpartition(":")[0] for k in old}:
        count = heads.get(vm.partition(":")[2], 1)
        numbers = {int(k.rpartition(":")[2]) for k in old if k.startswith(vm + ":")} | set(range(1, count + 1))
        states = [chosen.get(f"{vm}:{n}", chosen.get(vm, settings["default"])) for n in numbers]
        chosen[vm] = [any(s[i] for s in states) for i in (0, 1)]
    for k in old:
        del chosen[k]


def choice(settings, key):
    """[combined, own file] for one screen. A VM's second monitor follows the VM unless it has a choice of its own."""
    chosen = settings["screens"]
    if key not in chosen and key.startswith("vm:"):
        key = ":".join(key.split(":", 2)[:2])       # a name can have a colon in it, a uuid has none
    return chosen.get(key, settings["default"])


def keys_of(uuid, names):
    """One key per screen of a VM. names: the graphics card's name for each, or the plug's in Linux. A card with two monitors gives the same
    name twice, so they are counted per name. Another card that comes or goes then does not change which monitor a tick belongs to."""
    if len(names) < 2:
        return [f"vm:{uuid}"]
    return [f"vm:{uuid}:{name}#{names[:i].count(name) + 1}" for i, name in enumerate(names)]


def names_seen(settings, uuid):
    """The names for keys_of() from the last time. One screen without a name if this VM was never in a picture."""
    return [s[0] for s in settings["seen"].get(uuid, [])] or [""]


def store(settings):
    os.makedirs(os.path.dirname(SETTINGS), exist_ok=True)
    with open(SETTINGS + ".tmp", "w", encoding="utf-8") as f:
        json.dump(settings, f, indent=1)
    os.replace(SETTINGS + ".tmp", SETTINGS)


def safe(name):
    """A VM's name as part of a file name."""
    return re.sub(r'[/\\:*?"<>|\x00-\x1f]', "-", name).strip(" .")[:80] or "VM"


def _free(base, ending=""):
    """A new name with the time in it. With an ending it is for a file, without for a folder."""
    stamp = time.strftime("%Y-%m-%d %H.%M.%S")
    for n in range(1, 1000):
        path = os.path.join(base, stamp + (f" ({n})" if n > 1 else "") + ending)
        if not os.path.lexists(path):
            return path
    raise ShotError("No new file name could be found.")


def _shoot_monitors():
    out = []
    for i, (m, image) in enumerate(monitors.shoot()):
        whole = m["id"] == "all"
        title = "All monitors" if whole else f"Monitor {i + 1}"
        place = (0, 0, *image.size) if whole else (m["x"], m["y"], m["w"], m["h"])
        out.append(dict(key=f"monitor:{m['id']}", title=title, file=title if whole else f"{title} ({m['id']})", image=image, desk="monitors", group=None, place=place))
    return out, []


def _shoot_vm(vm, dom):
    pictures, remarks = vms.shoot(vm, dom)
    many = len(pictures) > 1
    out = []
    for key, (screen, image, place, card) in zip(keys_of(vm["uuid"], [p[3] for p in pictures]), pictures):
        title = vm["name"] + (f" - {screen}" if many else "")
        out.append(dict(key=key, title=title, file=f"VM {title}", image=image, desk=vm["uuid"], group=vm["name"], place=place, card=card))
        log.info("%s, %s: %d x %d at %d, %d", title, card or "no name", *image.size, *place[:2])
    return out, remarks


def _write(settings, screens):
    """[(path, picture)] for what the user chose."""
    together = [s for s in screens if choice(settings, s["key"])[0]]
    apart = [s for s in screens if choice(settings, s["key"])[1]]
    named = [("All screens" if len(together) > 1 else together[0]["file"], combine.combine(together))] if together else []
    if together and len(together) == 1 and together[0] in apart:
        named = []                              # it would be the same file twice
    named += [(s["file"], s["image"]) for s in apart]
    base = settings["folder"]
    os.makedirs(base, exist_ok=True)
    if len(named) == 1:
        return [(_free(base, ".png"), named[0][1])]
    folder = _free(base)
    os.mkdir(folder)
    files, used = [], set()
    for name, image in named:
        plain, n = safe(name), 2
        unique = plain
        while unique.lower() in used:           # two VMs whose names differ only in special characters
            unique, n = f"{plain} ({n})", n + 1
        used.add(unique.lower())
        files.append((os.path.join(folder, unique + ".png"), image))
    return files


def shoot(settings, want_monitors=True, only_vms=None, remember=False):
    """Take and save the pictures. Returns ([files], [problems], [notes]). Notes say what was left out because it is not ticked.

    Everything starts at the same moment, so the pictures belong together. One part that fails does not stop the others."""
    def wanted(key):
        return any(choice(settings, key))
    problems, jobs, conns, machines = [], [], [], []
    try:
        if only_vms != []:
            conns = vms.connect()
            machines = [(vm, dom) for vm, dom in vms.running(conns)
                        if (vm["name"] in only_vms if only_vms is not None else
                            any(map(wanted, keys_of(vm["uuid"], names_seen(settings, vm["uuid"])))))]
    except ShotError as e:
        problems.append(str(e))
    for name in sorted(set(only_vms or []) - {vm["name"] for vm, _ in machines}):
        problems.append(f"No running VM is called {name}.")
    screens = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
        if want_monitors:
            jobs.append((None, pool.submit(_shoot_monitors)))
        jobs += [(vm, pool.submit(_shoot_vm, vm, dom)) for vm, dom in machines]
        for vm, job in jobs:
            name = vm["name"] if vm else "Monitors"
            try:
                found, remarks = job.result()
                screens += found
                problems += remarks
                if remember and vm and found:
                    now = [[s["card"], *s["image"].size] for s in found]
                    if settings["seen"].get(vm["uuid"]) != now:
                        settings["seen"][vm["uuid"]] = now
                        store(settings)
            except ShotError as e:
                problems.append(f"{name}: {e}" if vm else str(e))
            except Exception as e:      # a surprise in one VM must not lose the other pictures
                problems.append(f"{name}: {type(e).__name__}: {e}")
        for conn in conns:
            conn.close()
        # A VM of which only some monitors are ticked gets a picture with an empty place in it. Say why, or it looks like a fault.
        partly = {s["desk"] for s in screens if s["group"] and wanted(s["key"])}
        notes = [f"{s['title']}{' (' + s['card'] + ')' if s['card'] else ''} is left out, because it is not ticked."
                 for s in screens if s["desk"] in partly and not wanted(s["key"])]
        for text in problems + notes:
            log.info("%s", text)
        screens = [s for s in screens if wanted(s["key"])]
        if not screens:
            return [], problems or ["Nothing is selected."], notes
        try:
            files = _write(settings, screens)
            list(pool.map(lambda f: f[1].save(f[0], compress_level=3), files))
        except OSError as e:
            raise ShotError(f"The pictures could not be saved in {settings['folder']}: {e.strerror or e}") from e
    for path, image in files:
        log.info("Saved %s, %d x %d", os.path.basename(path), *image.size)
    return [path for path, _ in files], problems, notes
