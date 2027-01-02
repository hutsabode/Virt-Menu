"""Cores of its own for a VM: which of the computer's cores it runs on, and that everything else stays off them while it runs.

It has two halves, and neither needs a restart of the computer:

1. The VM's definition says where its processors run (<cputune> with <vcpupin> and <emulatorpin>). libvirt does that part, on any computer. give() writes
   it and take_back() undoes it. One virtual processor belongs to one real thread, and the two threads of a core stay neighbours, so that the VM's system
   knows which of its processors share a core and spreads its work well.
2. While the VM runs, this computer's own programs and the VMs without these cores are kept off them. The pins above only hold the VM in place and keep
   nobody else out. That is what "cgroups" are for: systemd puts every program into a group, and a group can be told which processors it may use. The
   hook of libvirt calls settle() whenever a VM has started or stopped. It works the whole answer out anew each time, from what runs now. So a VM that
   crashed, or a step that was missed, puts itself right with the next one.

What stays on such a core are a few small threads of the Linux kernel that belong to each processor, and interrupts of devices. Moving those would need
options at the start of the computer (isolcpus, nohz_full), which hold back the cores even when no VM runs. Here Ubuntu gets them back when the VM stops.

A core is a tuple of the numbers of its threads, such as (6, 18). Those numbers are never guessed: libvirt tells which belong together, also for another
computer.

Only the standard library here, because the hook runs this as root."""
import fcntl
import glob
import json
import os
import subprocess
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass

from . import notes

HOST, OWN, ANY = "host", "own", "any"           # where QEMU's own threads run: on the other cores, on the VM's cores, or wherever there is room
PINS = ("vcpupin", "emulatorpin", "iothreadpin")
CGROUPS = "/sys/fs/cgroup"
CPUS = "/sys/devices"
ONLINE = "/sys/devices/system/cpu/online"
STATUS = ("/run/libvirt/qemu", "/var/run/libvirt/qemu")     # here libvirt keeps the live definition of every VM that runs
KEPT = "/run/virtmenu/cores/before.json"        # what the groups had before we changed them. In /run, because it only counts until the computer goes off
LOCK = "/run/virtmenu/cores/lock"


# -- lists of processors, as Linux and libvirt write them -----------------

def numbers(text):
    """The set of numbers in a text such as "0-5,12-17" or "0-7,^3"."""
    yes, no = set(), set()
    for part in (text or "").replace(" ", ",").split(","):
        part = part.strip()
        if not part:
            continue
        out = no if part.startswith("^") else yes
        first, _dash, last = part.lstrip("^").partition("-")
        out.update(range(int(first), int(last or first) + 1))
    return yes - no


def text(cpus):
    """The shortest text for a set of numbers: {0, 1, 2, 5} is "0-2,5"."""
    runs = []
    for n in sorted(cpus):
        if runs and runs[-1][1] == n - 1:
            runs[-1][1] = n
        else:
            runs.append([n, n])
    return ",".join(str(a) if a == b else f"{a}-{b}" for a, b in runs)


# -- the computer's cores ------------------------------------------------

@dataclass(frozen=True)
class Core:
    """One real core."""
    cpus: tuple                                 # the numbers of its threads
    group: int = 0                              # cores with the same number share the large, fast cache (L3)
    number: int = 0                             # counted from 0, for people
    fast: bool = True                           # False for the small cores of a processor that has two kinds, such as Intel's E-cores
    cache: int = 0                              # the size of that cache in KiB. 0 when there is none, or the system doesn't say


def layout(caps, slow=()):
    """The computer's cores as [Core, …], from libvirt's capabilities. The order is that of their first threads.

    slow: the threads that belong to small cores, see slow_here(). libvirt doesn't tell the kinds apart, so without this they are recognised by what is
    different about them, which also works for another computer."""
    found = {}
    for c in caps.iterfind("host/topology/cells/cell/cpus/cpu"):
        if c.get("core_id") is None and c.get("siblings") is None:
            continue                            # turned off at the moment
        mates = tuple(sorted(numbers(c.get("siblings")) or {int(c.get("id"))}))
        found[mates] = (c.get("socket_id"), c.get("die_id"))
    banks = [(b.get("level"), numbers(b.get("cpus")), _kib(b)) for b in caps.iterfind("host/cache/bank")]
    caches = [(cpus, size) for level, cpus, size in banks if level == "3"]
    slow = set(slow) or _slow_by_look(list(found), [cpus for level, cpus, _size in banks if level == "2"])
    if all(slow & set(cpus) for cpus in found):         # a processor with only small cores has just one kind
        slow = set()

    def place(cpus):
        """What tells the groups apart: the shared cache, or where the system doesn't say, the chip that the core is on. None: a core without that cache."""
        return next((i for i, (c, _size) in enumerate(caches) if cpus[0] in c), None) if caches else found[cpus]
    groups, out = [], []
    for i, cpus in enumerate(sorted(found)):
        at = place(cpus)
        if at not in groups:
            groups.append(at)
        out.append(Core(cpus, groups.index(at), i, not slow & set(cpus), caches[at][1] if caches and at is not None else 0))
    return out


def _kib(bank):
    """The size of a cache in KiB."""
    return int(bank.get("size") or 0) * {"B": 1 / 1024, "KiB": 1, "MiB": 1024, "GiB": 1024 ** 2}.get(bank.get("unit"), 1)


def _slow_by_look(found, second):
    """The threads of small cores, told by how the processor is built. Intel's E-cores share their second cache (L2) in groups of four, and its P-cores have one
    each. Where that cache isn't known, small cores are those with one thread beside others with two. found: the threads of each core. second: those at each L2."""
    if second:
        shared = [cpus for cpus in found if any(set(cpus) < c for c in second)]
    else:
        shared = [cpus for cpus in found if len(cpus) < max(map(len, found))]
    return {n for cpus in shared for n in cpus} if len(shared) < len(found) else set()


def slow_here():
    """The threads of this computer's small cores, from Linux itself. Empty when all cores are of one kind.

    Linux names Intel's E-cores. AMD's compact cores (Zen 4c and 5c) are the same as the others except for their highest speed, which is about a third lower.
    Cores of one kind differ a little, too, by up to a tenth, so only a large difference counts."""
    small = numbers(_read(CPUS + "/cpu_atom/cpus"))
    if small and numbers(_read(CPUS + "/cpu_core/cpus")):
        return small
    speeds = {}
    for path in glob.glob(CPUS + "/system/cpu/cpu[0-9]*/cpufreq/cpuinfo_max_freq"):
        speed = _read(path)
        if speed.isdigit():
            speeds[int(path.split("/")[-3][3:])] = int(speed)
    return {n for n, speed in speeds.items() if speed < 0.8 * max(speeds.values())}


def threads(cores):
    """The numbers of all threads of these cores."""
    return {n for c in cores for n in c.cpus}


def splits_threads(caps):
    """Whether a VM on this computer only believes in cores with two threads when it is told so with "topoext". That is so with AMD."""
    return (caps.findtext("host/cpu/vendor") or "").upper().endswith("AMD")


# -- who should get which cores -------------------------------------------

ENOUGH = 8              # this computer needs no more cores than this for itself, however many it has
SMALLEST = 2            # with fewer cores than this, Windows is slow, so a VM gets less only when there are no more
WHOLE = 6               # a group of cores at one cache that is this large is enough for any one VM


def _groups(cores):
    """[[Core, …], …]: the cores by their large cache."""
    return [[c for c in cores if c.group == g] for g in dict.fromkeys(c.group for c in cores)]


def _fit(cores, vms, each):
    """Whether this many VMs with this many cores each fit into the groups without any of them working across two."""
    return sum(len(g) // each for g in _groups(cores)) >= vms


def _usual(cores, vms):
    """What suits this computer and this many VMs: (all cores in the order in which the computer itself should keep them, how many it keeps).

    The computer moves the pictures of the VMs and does QEMU's own work, so it gets a large part."""
    # The small cache goes to the computer and the large one to the VMs, because games gain most from it (AMD's X3D). Where all are alike, the order stays: Linux
    # likes to do its own work on the first cores
    cores = sorted(cores, key=lambda c: (c.cache, c.group, c.number))
    fast, slow = [c for c in cores if c.fast], [c for c in cores if not c.fast]
    if not vms:
        return fast + slow, len(cores)
    if slow:
        # Two kinds. The computer has many small jobs, for which the slower cores are good. It still needs a quarter of the fast ones, for the pictures. A VM gets fast
        # ones only, because its system can't tell the kinds apart. When there are too few, slower ones fill it up, but no more than half of them
        each = (len(fast) - max(1, (len(fast) + 3) // 4)) // vms
        more = min(len(slow) // 2 // vms, 4 - each) if each < SMALLEST else 0
        mine = len(fast) - each * vms
        keep = len(cores) - (each + more) * vms if each + more else len(fast) + len(slow) // 2
        return fast[:mine] + slow + fast[mine:], keep
    total, target = len(cores), min((len(cores) + 1) // 2, ENOUGH)
    ends, n = [], 0
    for g in _groups(cores)[:-1]:
        n += len(g)
        ends.append(n)
    keep = min(ends, key=lambda x: (abs(x - target), -x)) if ends else target           # whole groups, so that nobody else fills the computer's cache
    if (total - keep) // vms < SMALLEST:
        keep = min(keep, max(SMALLEST, total - SMALLEST * vms))
    each = (total - keep) // vms
    if ends and each:
        largest = max(len(g) for g in _groups(cores))
        each = min(each, largest) if largest >= WHOLE else each
        # A few cores less for each VM are better than one VM across two caches
        each = next((n for n in range(each, each // 2, -1) if _fit(cores[total - n * vms:], vms, n)), each)
    return cores, total - each * vms if each else keep


def host_share(cores, vms):
    """How many cores the computer itself should keep beside this many VMs."""
    return _usual(cores, vms)[1]


def _pick(free, count):
    """Take this many cores out of the list free, if possible all from one group, so that the VM doesn't work across two caches. The smallest group that has enough
    comes first, so that large ones stay whole for the next VM."""
    fits = min((g for g in _groups(free) if len(g) >= count), key=len, default=free)
    out = fits[:count]
    for c in out:
        free.remove(c)
    return out


def divide(cores, vms, keep=None):
    """(cores for the computer itself, [the cores of each VM]) for this many VMs, all with the same number of cores of each kind.

    keep: how many the computer keeps, None for what suits it. What can't be divided evenly stays with it, too. With more VMs than cores, some have to share one."""
    order, usual = _usual(cores, vms)
    rest = order[usual if keep is None else max(0, min(keep, len(cores))):] or order[-1:]
    fast, slow = [c for c in rest if c.fast], [c for c in rest if not c.fast]
    a, b = len(fast) // max(1, vms), len(slow) // max(1, vms)
    out = [sorted(_pick(fast, a) + _pick(slow, b), key=lambda c: c.number) or [rest[i % len(rest)]] for i in range(vms)]
    given = {c for own in out for c in own}
    return [c for c in cores if c not in given], out


def propose(cores, vms, taken):
    """The cores for one more VM, when this many share the computer, that one included. taken: the threads that other VMs have already."""
    host, parts = divide(cores, vms)
    for own in parts:
        if not threads(own) & taken:
            return own
    free = [c for c in cores if c not in host and not taken & set(c.cpus)]
    return sorted(_pick(free, len(parts[0])), key=lambda c: c.number) or parts[0]


# -- a VM's definition ----------------------------------------------------

def _note(root):
    """What give() left in the definition, or {}."""
    try:
        found = json.loads(notes.read(root, notes.CORES) or "{}")
        return found if isinstance(found, dict) else {}
    except ValueError:                          # written by hand
        return {}


def pinned(root):
    """The threads that the VM's processors are bound to, as a set. Empty for a VM that may run anywhere. From the pins themselves and not from our note,
    so that what somebody changes in the XML counts."""
    found = set()
    for p in root.iterfind("cputune/vcpupin"):
        found |= numbers(p.get("cpuset"))
    return found


def alone(root):
    """Whether everything else should stay off the VM's cores while it runs."""
    return bool(_note(root).get("alone")) and bool(pinned(root))


def qemu_place(root):
    """Where QEMU's own threads run: HOST, OWN or ANY."""
    e = root.find("cputune/emulatorpin")
    if e is None:
        return ANY
    return OWN if numbers(e.get("cpuset")) <= pinned(root) else HOST


def before(root):
    """What the VM had before it got cores of its own, as {"now", "max", "topology"}, or None. For the fields on the page."""
    old = _note(root).get("before")
    if not old:
        return None
    v = ET.fromstring(old["vcpu"])
    return dict(now=int(v.get("current") or v.text), max=int(v.text), topology=old["topology"])


def _snapshot(root):
    """What take_back() needs. Whole elements as text, because they can have more in them than this file knows."""
    def words(e):
        e = ET.fromstring(ET.tostring(e))
        e.tail = None
        return ET.tostring(e, encoding="unicode").strip()
    topology = root.find("cpu/topology")
    return dict(vcpu=words(root.find("vcpu")), vcpus=[words(e) for e in root.findall("vcpus")],
                pins=[words(e) for e in root.findall("cputune/*") if e.tag in PINS],
                topology=dict(topology.attrib) if topology is not None else None,
                topoext=next((f.get("policy") for f in root.findall("cpu/feature") if f.get("name") == "topoext"), None))


def _clear(root):
    """Take all pins out, and <cputune> with them when nothing else is in there."""
    tune = root.find("cputune")
    for e in list(tune) if tune is not None else ():
        if e.tag in PINS:
            tune.remove(e)
    if tune is not None and not len(tune):
        root.remove(tune)


def _tune(root):
    """The element <cputune>, made where libvirt itself would put it when there is none, so that a comparison shows no needless changes."""
    tune = root.find("cputune")
    if tune is None:
        tune = ET.Element("cputune")
        root.insert(max(i for i, e in enumerate(root) if e.tag in ("vcpu", "vcpus", "iothreads", "iothreadids")) + 1, tune)
    return tune


def _feature(cpu, name, policy):
    """Say this about one ability of the VM's processor. None: say nothing."""
    for f in cpu.findall("feature"):
        if f.get("name") == name:
            cpu.remove(f)
    if policy:
        ET.SubElement(cpu, "feature", policy=policy, name=name)


def _pin(root, own, online, qemu):
    """Write the pins. own: the VM's threads in the order in which its processors get them."""
    _clear(root)
    count, tune = int(root.findtext("vcpu")), _tune(root)
    for i in range(count):
        # With another number of processors than threads there is no pair for each. Then all of them move freely within the VM's cores
        ET.SubElement(tune, "vcpupin", vcpu=str(i), cpuset=str(own[i]) if count == len(own) else text(own))
    if qemu == ANY:
        return
    # A VM on all cores leaves none over. QEMU then has to share them
    place = text(set(own) if qemu == OWN else set(online) - set(own) or set(online))
    ET.SubElement(tune, "emulatorpin", cpuset=place)
    # Extra threads for disks, if the VM has some, are part of QEMU's work
    for i in range(1, int(root.findtext("iothreads") or 0) + 1):
        ET.SubElement(tune, "iothreadpin", iothread=str(i), cpuset=place)


def shape(chosen):
    """How a VM with these cores should see its processor: {"sockets", "cores", "threads"}. One socket, because Windows Home only uses one. Where the cores
    don't all have the same number of threads, as with Intel's small cores, each thread counts as a core."""
    each = {len(c.cpus) for c in chosen}
    n = each.pop() if len(each) == 1 else 1
    return dict(sockets=1, cores=len(threads(chosen)) // n, threads=n)


def give(root, chosen, cores, keep_off=True, qemu=HOST, amd=False, fit=True, had=None):
    """Give the VM these cores. The definition gets a note about what it had, so that take_back() can undo it, however often this is called in between.

    chosen, cores: the VM's cores, and all of the computer. keep_off: everything else stays off them while the VM runs. amd: see splits_threads().
    fit: the VM gets exactly as many processors as these cores have threads. Without it, the number that is in the definition stays. had: the definition as
    it was before anything was changed, when root has some changes already."""
    note = _note(root)
    note = dict(alone=bool(keep_off), before=note.get("before") or _snapshot(root if had is None else had))
    root.find("vcpu").attrib.pop("cpuset", None)            # a place for the whole VM, which the pins replace
    if fit:
        put_count(root, len(threads(chosen)), shape(chosen))
    cpu = root.find("cpu")
    top = root.find("cpu/topology")
    if amd and top is not None and int(top.get("threads", 1)) > 1 and cpu.get("mode") in ("host-passthrough", "host-model") and root.get("type", "kvm") == "kvm":
        _feature(cpu, "topoext", "require")     # QEMU leaves it out by itself, and the VM would take two threads of one core for two cores
    _pin(root, [n for c in sorted(chosen, key=lambda c: c.number) for n in c.cpus], threads(cores), qemu)
    notes.write(root, notes.CORES, json.dumps(note))
    return root


def put_count(root, count, topology):
    """This many processors, all from the start, divided like topology. None: the VM's system is told nothing about sockets and cores."""
    v = root.find("vcpu")
    v.text = str(count)
    for k in ("current", "cpuset"):
        v.attrib.pop(k, None)
    for e in root.findall("vcpus"):             # a line for each processor, which no longer fits
        root.remove(e)
    cpu = root.find("cpu")
    if cpu is None and topology:
        cpu = ET.SubElement(root, "cpu")
    if cpu is not None:
        for t in cpu.findall("topology"):
            cpu.remove(t)
        if topology:
            t = ET.Element("topology", {k: str(v) for k, v in topology.items()})
            cpu.insert(next((i + 1 for i, e in reversed(list(enumerate(cpu))) if e.tag in ("model", "vendor")), 0), t)


def same_count(root, like):
    """Take the number of processors and their division over from another definition."""
    v, t = like.find("vcpu"), like.find("cpu/topology")
    was = root.find("vcpu")
    now = v.get("current")
    if (was.text, was.get("current"), dict(root.find("cpu/topology").attrib) if root.find("cpu/topology") is not None else None) == (v.text, now, dict(t.attrib) if t is not None else None):
        return
    put_count(root, int(v.text), dict(t.attrib) if t is not None else None)
    if now:
        root.find("vcpu").set("current", now)


def take_back(root):
    """The VM shares all cores again, and has the number of processors from before. A VM that was bound by hand, without our note, only loses its pins."""
    old = _note(root).get("before")
    _clear(root)
    notes.write(root, notes.CORES, None)
    if not old:
        return root
    at = list(root).index(root.find("vcpu"))
    for tag in ("vcpu", "vcpus"):
        for e in root.findall(tag):
            root.remove(e)
    for x in reversed([old["vcpu"], *old["vcpus"]]):
        root.insert(at, ET.fromstring(x))
    cpu = root.find("cpu")
    if cpu is not None:
        for t in cpu.findall("topology"):
            cpu.remove(t)
        if old["topology"]:
            cpu.insert(next((i + 1 for i, e in reversed(list(enumerate(cpu))) if e.tag in ("model", "vendor")), 0), ET.Element("topology", old["topology"]))
        _feature(cpu, "topoext", old["topoext"])
        if not cpu.attrib and not len(cpu):     # it was only there for the division into cores
            root.remove(cpu)
    if old["pins"]:
        _tune(root).extend(ET.fromstring(x) for x in old["pins"])
    return root


def warnings(chosen, cores, others=(), keep_off=True):
    """What can go wrong with this choice, in plain words. Nothing is refused because of it.

    others: [(name, the threads that this VM is bound to, whether everything else is kept off them)] for the other VMs."""
    own, out = threads(chosen), []
    if not own:
        return ["No core is chosen yet."]
    left = [c for c in cores if not own & set(c.cpus)]
    if not left:
        out.append("No core is left for this computer. It then has to share them, so nothing can be kept off these cores. The desktop, the pictures of VMs and their disks can stall whenever this VM is busy.")
    elif len(left) == 1:
        out.append("Only one core is left for this computer. It also does the work for the VMs' disks, network and pictures, so everything can become slow.")
    elif any(c.fast for c in cores) and not any(c.fast for c in left):
        out.append("Only slower cores are left for this computer. The desktop and the pictures of VMs can then stutter.")
    if len({c.fast for c in chosen}) > 1:
        out.append("These are fast and slower cores together. The VM's system can't tell them apart, so its most important work may land on a slower one.")
    share = [n for n, cpus, _off in others if own & cpus]
    if share:
        out.append(f"{', '.join(share)} {'has' if len(share) == 1 else 'have'} some of these cores as well. That works, but while such VMs run together, they slow each other down.")
    all_off = own.union(*(cpus for _n, cpus, off in others if off))
    if keep_off and left and not any(not all_off & set(c.cpus) for c in cores):
        out.append("Together with the other VMs that have cores of their own, no core is left for this computer. While all of them run, nothing is kept off their cores.")
    if len({c.group for c in chosen}) > 1:
        out.append("These cores are in several groups. Each group has a fast cache of its own, and work that goes back and forth between two groups is slower.")
    return out


# -- while VMs run, as root ------------------------------------------------

def _read(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return ""


def running(gone=""):
    """[(uuid, definition)] of the VMs that run now, from the files that libvirt keeps for itself. Asking libvirt is not possible in a hook: it waits for
    the hook to end and would never answer. gone: the VM that is just stopping, whose file can still be there."""
    out = {}
    for folder in STATUS:
        for path in glob.glob(folder + "/*.xml"):
            try:
                state = ET.fromstring(_read(path))
            except ET.ParseError:               # it is being written or taken away
                continue
            root = state.find("domain")
            if state.tag != "domstatus" or root is None or root.findtext("uuid") == gone:
                continue
            out[root.findtext("uuid")] = root
    return list(out.items())


def _group_of(pid):
    """The control group of a VM that systemd knows, such as "machine-qemu\\x2d1\\x2dwin11.scope", or ""."""
    path = _read(f"/proc/{pid}/cgroup").rpartition("::")[2].split("/")
    return path[2] if len(path) > 2 and path[1] == "machine.slice" and path[2].endswith(".scope") else ""


def plan(vms, online):
    """{"": the processors for this computer's programs, uuid: those for this VM, …}. None for what needs no limit.

    vms: [(uuid, definition)] of all that run. What one VM has for itself is closed to the computer and to every VM that isn't bound to it as well. When
    nothing would be left for the computer, it gets everything, because a group without any processor can't exist."""
    own = {u: pinned(r) & online for u, r in vms}
    closed = {u: own[u] for u, r in vms if alone(r)}
    everything = set().union(*closed.values())
    out = {"": online - everything or None if everything else None}
    if out[""] is None:
        return {k: None for k in ("", *own)}
    for u, mine in own.items():
        theirs = set().union(*(c for v, c in closed.items() if v != u))
        may = online - (theirs - mine)
        out[u] = None if may == online else may
    return out


def _limit(unit, cpus, log):
    """Tell systemd which processors a group may use, until the computer goes off. cpus: a text, "" for all."""
    r = subprocess.run(["systemctl", "set-property", "--runtime", "--", unit, f"AllowedCPUs={cpus}"], capture_output=True, text=True, timeout=30)
    if r.returncode:
        log(f"The processors for {unit} could not be set: {r.stderr.strip()}")
    return not r.returncode


def _limit_now(unit):
    """What systemd has for this group, as a text. "" is no limit."""
    r = subprocess.run(["systemctl", "show", "-P", "AllowedCPUs", "--", unit], capture_output=True, text=True, timeout=30)
    return text(numbers(r.stdout.strip()))


def settle(log, event=None, gone="", nobody=False):
    """Bring all groups in line with the VMs that run now. Called by libvirt's hook, as root. Nothing in here may keep a VM from starting.

    event: (uuid, definition) of the VM that has just started, because libvirt may not have written its file yet. gone: the uuid of one that has stopped.
    nobody: open everything, whatever runs."""
    if not os.path.exists(CGROUPS + "/cgroup.controllers"):
        if event and alone(event[1]):
            log("This system still has the old control groups (version 1), so other programs can't be kept off the VM's cores.")
        return
    os.makedirs(os.path.dirname(LOCK), mode=0o755, exist_ok=True)
    with open(LOCK, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)        # two VMs can start at the same time
        vms = {} if nobody else dict(running(gone))
        if event:
            vms[event[0]] = event[1]
        try:
            kept = json.loads(_read(KEPT) or "{}")
        except ValueError:
            kept = {}
        if not kept and not any(alone(r) for r in vms.values()):
            return                              # nobody uses this, so not one setting of the computer is touched
        online = numbers(_read(ONLINE))
        want = plan(list(vms.items()), online)
        if want[""] is None and any(alone(r) for r in vms.values()):
            log("The VMs that run have all cores of this computer, so nothing can be kept off them.")
        units = {}
        # Everything that systemd starts is in one of these: programs of the people, services, and systemd itself. Only the VMs have a slice of their own
        for unit in ("init.scope", *(os.path.basename(p) for p in glob.glob(CGROUPS + "/*.slice"))):
            if unit != "machine.slice":
                units[unit] = want[""]
        if not vms:                             # with none left, or nobody, the VMs' own groups are open again, too
            units.update((u, None) for u in kept)
        pids = _pids()
        for u in vms:
            scope = _group_of(pids[u]) if u in pids else ""
            if scope:
                units[scope] = want[u]
        for unit, cpus in units.items():
            if cpus is None:
                if unit in kept and _limit(unit, kept[unit], log):
                    del kept[unit]
                continue
            if unit not in kept:
                kept[unit] = _limit_now(unit)
            # A limit that somebody set on purpose still counts. Only where it leaves nothing does ours replace it
            text_now = text(numbers(kept[unit]) & cpus or cpus) if kept[unit] else text(cpus)
            _limit(unit, text_now, log)
        kept = {u: x for u, x in kept.items() if os.path.isdir(f"{CGROUPS}/{u}") or os.path.isdir(f"{CGROUPS}/machine.slice/{u}")}     # a VM's group goes with the VM
        with open(KEPT + ".new", "w") as f:
            json.dump(kept, f)
        os.replace(KEPT + ".new", KEPT)
        if want[""] is not None:
            log(f"This computer's own programs now use the processors {text(want[''])}. The others belong to VMs that run.")


def _pids():
    """{uuid: process number} of the QEMU processes."""
    from . import gpu                           # that file calls this one
    return {uuid: pid for pid, uuid, _name, _cards in gpu.qemu_processes() if uuid}


# -- what really happens, for the page and the Debug report. It needs no root --------

@dataclass
class Use:
    """Where the threads of one kind run: this computer's own programs, a VM's processors, or QEMU's own work for a VM."""
    may: set                                    # the processors that Linux lets them use
    used: set                                   # those on which one of them did something while we looked


def _threads_now():
    """{(process, thread): (name, processor time so far, the processor it ran on last)} of all programs. Without the kernel's own threads, which nobody can move."""
    out = {}
    for path in glob.glob("/proc/[0-9]*/task/[0-9]*/stat"):
        head, _bracket, rest = _read(path).rpartition(")")
        f = rest.split()
        if len(f) < 37 or int(f[6]) & 0x200000:         # it has ended, or it is the kernel's (PF_KTHREAD)
            continue
        _proc, pid, _task, tid, _stat = path.strip("/").split("/")
        out[int(pid), int(tid)] = head.partition("(")[2], int(f[11]) + int(f[12]), int(f[36])
    return out


def use_now(seconds=1.0):
    """Look for a moment what runs where: {"": Use of this computer's programs, uuid: (Use of the VM's processors, Use of QEMU's own work), …}."""
    vms = {pid: uuid for uuid, pid in _pids().items()}
    first = _threads_now()
    time.sleep(seconds)
    out = {"": Use(set(), set())}
    for (pid, tid), (name, spent, cpu) in _threads_now().items():
        if pid == os.getpid():                  # looking makes work, too, and always here
            continue
        may = next((numbers(x.partition(":")[2].strip()) for x in _read(f"/proc/{pid}/task/{tid}/status").splitlines() if x.startswith("Cpus_allowed_list")), set())
        use = out[""]
        if pid in vms:                          # libvirt has QEMU call the threads of the VM's processors "CPU 0/KVM"
            use = out.setdefault(vms[pid], (Use(set(), set()), Use(set(), set())))[0 if name.startswith("CPU ") else 1]
        use.may |= may
        before = first.get((pid, tid))
        if before and spent > before[1]:
            use.used |= {before[2], cpu}
    return out


def report(names=None):
    """What runs where now, for the Debug report. names: {uuid: name}, for a VM that is known by another name than QEMU's."""
    from . import gpu
    names = names or {uuid: name for _pid, uuid, name, _cards in gpu.qemu_processes()}

    def words(u):
        return f"may use {text(u.may) or 'none'}, used in this second: {text(u.used) or 'none'}"
    now = use_now()
    host = now.pop("")
    out = [f"All processors: {_read(ONLINE)}, of slower cores: {text(slow_here()) or 'none'}", f"This computer's programs: {words(host)}"]
    for uuid, (own, qemu) in now.items():
        both = own.may & host.may
        out += [f"VM {names.get(uuid, uuid)}, its processors: {words(own)}", f"VM {names.get(uuid, uuid)}, QEMU's own work: {words(qemu)}",
                f"   shared with this computer's programs: {text(both)}" if both else "   no program of this computer may use the VM's processors"]
    return "\n".join(out + ([] if now else ["No VM runs."]))
