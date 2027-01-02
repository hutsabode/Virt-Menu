"""Cores of its own for a VM: who gets which, what goes into the definition and out again, and who is kept off them while VMs run."""
import copy
import json
import os
import subprocess
import types
import xml.etree.ElementTree as ET

import pytest

from virtmenu import cores, gpu, notes

VM = """<domain type='kvm'><name>%s</name><uuid>%s</uuid><memory unit='KiB'>8388608</memory><vcpu placement='static'>24</vcpu>%s<os><type arch='x86_64' machine='q35'>hvm</type></os>
<cpu mode='host-passthrough' check='none' migratable='on'>%s</cpu><devices/></domain>"""
A, B, C = (f"{i}1111111-2222-3333-4444-555555555555" for i in "abc")


def vm(uuid=A, extra="", cpu="", name="w"):
    return ET.fromstring(VM % (name, uuid, extra, cpu))


def caps(ryzen=True, vendor="AMD"):
    """What libvirt says about a Ryzen 9 7900X: threads n and n + 12 share a core, and cores 0-5 and 6-11 have an L3 each."""
    n = 12
    cpus = "".join(f"<cpu id='{i}' socket_id='0' die_id='0' core_id='{i % n}' siblings='{i % n},{i % n + n}'/>" for i in range(2 * n))
    banks = "<bank id='0' level='3' type='both' cpus='0-5,12-17'/><bank id='1' level='3' type='both' cpus='6-11,18-23'/>" if ryzen else ""
    return ET.fromstring(f"<capabilities><host><cpu><arch>x86_64</arch><vendor>{vendor}</vendor></cpu><topology><cells num='1'><cell id='0'><cpus num='24'>{cpus}</cpus></cell></cells></topology>"
                         f"<cache>{banks}</cache></host></capabilities>")


ALL = cores.layout(caps())


def numbers(cs):
    return [c.number for c in cs]


def test_lists_of_processors():
    assert cores.numbers("0-3,^2, 8") == {0, 1, 3, 8} and cores.numbers("") == cores.numbers(None) == set()
    assert cores.numbers("0-5 12-17") == {*range(6), *range(12, 18)}          # systemd writes spaces
    assert cores.text({0, 1, 2, 5, 7, 8}) == "0-2,5,7-8" and cores.text(()) == ""


def test_layout_is_read_and_not_guessed():
    assert len(ALL) == 12 and ALL[6].cpus == (6, 18) and [c.group for c in ALL] == [0] * 6 + [1] * 6
    assert {c.group for c in cores.layout(caps(ryzen=False))} == {0}
    plain = ET.fromstring("<capabilities><host><topology><cells><cell><cpus><cpu id='0' siblings='0-1' socket_id='0'/><cpu id='1' siblings='0-1' socket_id='0'/>"
                          "<cpu id='2' siblings='2' socket_id='1'/><cpu id='3'/></cpus></cell></cells></topology></host></capabilities>")
    assert [(c.cpus, c.group) for c in cores.layout(plain)] == [((0, 1), 0), ((2,), 1)]      # the last one is turned off


def test_two_vms_leave_the_host_a_whole_group():
    host, (a, b) = cores.divide(ALL, 2)
    assert (numbers(host), numbers(a), numbers(b)) == ([0, 1, 2, 3, 4, 5], [6, 7, 8], [9, 10, 11])


@pytest.mark.parametrize("vms,keep,host,each", [(1, None, 6, 6), (3, None, 6, 2), (4, None, 4, 2), (2, 4, 4, 4), (2, 0, 0, 6), (1, 12, 11, 1), (0, None, 12, 0)])
def test_other_divisions(vms, keep, host, each):
    got, parts = cores.divide(ALL, vms, keep)
    assert len(got) == host and [len(p) for p in parts] == [each] * vms


def test_more_vms_than_cores_share():
    host, parts = cores.divide(ALL, 8)
    assert len(host) == 4 and all(len(p) == 1 for p in parts)
    host, parts = cores.divide(ALL, 14)
    assert len(host) >= 2 and all(len(p) == 1 for p in parts)


def test_one_more_vm_stays_off_taken_cores():
    assert numbers(cores.propose(ALL, 2, set())) == [6, 7, 8]
    assert numbers(cores.propose(ALL, 2, cores.threads(ALL[6:9]))) == [9, 10, 11]
    assert numbers(cores.propose(ALL, 2, cores.threads(ALL[7:9]))) == [9, 10, 11]
    assert numbers(cores.propose(ALL, 2, cores.threads(ALL[8:10]))) == [6, 7, 10]
    assert numbers(cores.propose(ALL, 2, cores.threads(ALL))) == [6, 7, 8]          # nothing is free, so it shares


def pc(*groups):
    """Cores for a made-up computer. groups: (how many, threads of each, fast, the number of the L3, its size in KiB)."""
    out, n = [], 0
    for many, each, fast, group, cache in groups:
        for _ in range(many):
            out.append(cores.Core(tuple(range(n, n + each)), group, len(out), fast, cache))
            n += each
    return out


def same(groups, many, each=2):
    """A processor with cores of one kind only: this many groups with this many cores."""
    return pc(*((many, each, True, g, 32768) for g in range(groups)))


# name: (the computer, {number of VMs: (the computer's fast cores, its slower ones, the fast cores of each VM, the slower ones of each)})
REAL = {
    "Ryzen 9 7900X": (same(2, 6), {1: (6, 0, 6, 0), 2: (6, 0, 3, 0), 3: (6, 0, 2, 0)}),
    "Ryzen 9 9950X": (same(2, 8), {1: (8, 0, 8, 0), 2: (8, 0, 4, 0), 3: (10, 0, 2, 0)}),
    "Ryzen 9 3900X, 4 groups": (same(4, 3), {1: (6, 0, 6, 0), 2: (6, 0, 3, 0)}),
    "Ryzen 9 3950X, 4 groups": (same(4, 4), {1: (8, 0, 8, 0), 2: (8, 0, 4, 0)}),
    "Threadripper with 32 cores": (same(4, 8), {1: (24, 0, 8, 0), 2: (16, 0, 8, 0), 3: (8, 0, 8, 0), 4: (16, 0, 4, 0)}),
    "Epyc with 64 cores": (same(8, 8), {2: (48, 0, 8, 0), 7: (8, 0, 8, 0)}),
    "8 cores": (same(1, 8), {1: (4, 0, 4, 0), 2: (4, 0, 2, 0), 3: (2, 0, 2, 0)}),
    "6 cores": (same(1, 6), {1: (3, 0, 3, 0), 2: (2, 0, 2, 0)}),
    "4 cores": (same(1, 4), {1: (2, 0, 2, 0), 2: (2, 0, 1, 0)}),
    "4 cores, one thread each": (same(1, 4, 1), {1: (2, 0, 2, 0)}),
    "2 cores": (same(1, 2), {1: (1, 0, 1, 0)}),
    "Core i9-14900K": (pc((8, 2, True, 0, 36864), (16, 1, False, 0, 36864)), {1: (2, 16, 6, 0), 2: (2, 16, 3, 0), 3: (2, 16, 2, 0)}),
    "Core i5-13600K": (pc((6, 2, True, 0, 24576), (8, 1, False, 0, 24576)), {1: (2, 8, 4, 0), 2: (2, 8, 2, 0)}),
    "Core i5-1235U": (pc((2, 2, True, 0, 12288), (8, 1, False, 0, 12288)), {1: (1, 5, 1, 3), 2: (2, 4, 0, 2)}),
    "Core Ultra 7 155H": (pc((6, 2, True, 0, 24576), (8, 1, False, 0, 24576), (2, 1, False, 1, 0)), {1: (2, 10, 4, 0)}),
}


@pytest.mark.parametrize("name,vms", [(n, v) for n, (_c, want) in REAL.items() for v in want])
def test_real_processors(name, vms):
    here, want = REAL[name][0], REAL[name][1][vms]
    host, parts = cores.divide(here, vms)
    for p in parts:
        assert (sum(c.fast for c in host), sum(not c.fast for c in host), sum(c.fast for c in p), sum(not c.fast for c in p)) == want
        if len(p) <= max(len(g) for g in cores._groups(here)):
            assert len({c.group for c in p}) == 1
    assert len(host) == cores.host_share(here, vms)


@pytest.mark.parametrize("name", list(REAL))
def test_every_number_of_vms_and_cores_works(name):
    """Whatever the person sets: each core has one owner, all VMs get the same, and nobody gets nothing."""
    here = REAL[name][0]
    for vms in range(1, len(here) + 3, 1 if len(here) < 30 else 5):
        for keep in (None, *range(0, len(here) + 1, 1 if len(here) < 30 else 7)):
            host, parts = cores.divide(here, vms, keep)
            given = [c for p in parts for c in p]
            assert len({len(p) for p in parts}) == 1 and all(parts) and not set(host) & set(given) and set(host) | set(given) == set(here)
            assert len(given) == len(set(given)) or len(parts[0]) == 1
            assert keep is not None or host


def test_the_vms_get_the_large_cache():
    x3d = pc((8, 2, True, 0, 98304), (8, 2, True, 1, 32768))           # Ryzen 9 7950X3D
    host, (vm_cores,) = cores.divide(x3d, 1)
    assert {c.group for c in host} == {1} and {c.group for c in vm_cores} == {0}


def intel(second=True):
    """A Core i5-13600K as libvirt tells it: threads 0-11 are six P-cores, 12-19 eight E-cores with an L2 for four of them."""
    cpus = "".join(f"<cpu id='{i}' socket_id='0' core_id='{i}' siblings='{f'{i // 2 * 2}-{i // 2 * 2 + 1}' if i < 12 else i}'/>" for i in range(20))
    l2 = "".join(f"<bank level='2' size='2' unit='MiB' cpus='{c}'/>" for c in ("0-1", "2-3", "4-5", "6-7", "8-9", "10-11", "12-15", "16-19")) if second else ""
    return ET.fromstring(f"<capabilities><host><topology><cells><cell><cpus>{cpus}</cpus></cell></cells></topology><cache>{l2}<bank level='3' size='24' unit='MiB' cpus='0-19'/></cache></host></capabilities>")


@pytest.mark.parametrize("second,slow", [(True, ()), (False, ()), (False, range(12, 20))])
def test_fast_and_slower_cores_are_told_apart(second, slow):
    got = cores.layout(intel(second), slow)
    assert [c.fast for c in got] == [True] * 6 + [False] * 8 and {c.cache for c in got} == {24576}


def test_one_kind_stays_one_kind():
    assert all(c.fast for c in ALL) and all(c.fast for c in cores.layout(caps(), slow=range(24)))
    shared = ET.fromstring("<capabilities><host><topology><cells><cell><cpus>" + "".join(f"<cpu id='{i}' siblings='{i}'/>" for i in range(4)) +
                           "</cpus></cell></cells></topology><cache><bank level='2' cpus='0-3'/></cache></host></capabilities>")       # an Intel N100
    assert all(c.fast for c in cores.layout(shared))


def test_linux_tells_the_kinds(tmp_path, monkeypatch):
    monkeypatch.setattr(cores, "CPUS", str(tmp_path))

    def put(path, text):
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text + "\n")
    assert cores.slow_here() == set()                                   # a computer that says nothing, such as a VM
    for n, speed in enumerate((5700000, 5500000, 5300000)):             # the good and the less good cores of a Ryzen are one kind
        put(f"system/cpu/cpu{n}/cpufreq/cpuinfo_max_freq", str(speed))
    assert cores.slow_here() == set()
    put("system/cpu/cpu10/cpufreq/cpuinfo_max_freq", "3300000")         # Zen 5c
    assert cores.slow_here() == {10}
    put("cpu_atom/cpus", "16-23")
    assert cores.slow_here() == {10}                                    # only small cores, so that is no difference
    put("cpu_core/cpus", "0-15")
    assert cores.slow_here() == set(range(16, 24))


def test_warnings_about_two_kinds():
    here = REAL["Core i5-13600K"][0]
    assert "can't tell them apart" in " ".join(cores.warnings(here[4:8], here)) and "Only slower cores" in " ".join(cores.warnings(here[:6], here))
    assert cores.warnings(here[2:6], here) == []


def test_give_pairs_threads_and_keeps_qemu_off():
    r = cores.give(vm(), ALL[6:9], ALL, amd=True)
    assert [(p.get("vcpu"), p.get("cpuset")) for p in r.findall("cputune/vcpupin")] == [("0", "6"), ("1", "18"), ("2", "7"), ("3", "19"), ("4", "8"), ("5", "20")]
    assert r.find("cputune/emulatorpin").get("cpuset") == "0-5,9-17,21-23"
    assert r.findtext("vcpu") == "6" and r.find("cpu/topology").attrib == dict(sockets="1", cores="3", threads="2")
    assert r.find("cpu/feature").attrib == dict(policy="require", name="topoext")
    assert cores.pinned(r) == {6, 7, 8, 18, 19, 20} and cores.alone(r) and cores.qemu_place(r) == cores.HOST


def test_other_places_for_qemu_and_no_feature_for_intel():
    r = cores.give(vm(extra="<iothreads>2</iothreads>"), ALL[6:9], ALL, keep_off=False, qemu=cores.OWN)
    assert cores.qemu_place(r) == cores.OWN and not cores.alone(r) and r.find("cpu/feature") is None
    assert [p.get("cpuset") for p in r.findall("cputune/iothreadpin")] == ["6-8,18-20"] * 2
    assert cores.qemu_place(cores.give(vm(), ALL[6:9], ALL, qemu=cores.ANY)) == cores.ANY
    assert cores.give(vm(), ALL, ALL).find("cputune/emulatorpin").get("cpuset") == "0-23"           # none is left over


@pytest.mark.parametrize("extra,cpu", [("", ""), ("<cputune><shares>9</shares></cputune>", "<topology sockets='1' dies='2' cores='6' threads='2'/>"),
                                       ("<iothreads>1</iothreads><cputune><vcpupin vcpu='0' cpuset='3'/><emulatorpin cpuset='1'/></cputune>", "<feature policy='disable' name='topoext'/>")])
def test_the_way_back_restores_everything(extra, cpu):
    def plain(r):
        return ET.canonicalize(ET.tostring(r, encoding="unicode"), strip_text=True)
    r = vm(extra=extra, cpu=cpu)
    was = plain(copy.deepcopy(r))
    cores.give(cores.give(r, ALL[6:9], ALL, amd=True), ALL[1:3], ALL, amd=True)         # twice: the first state is what counts
    assert cores.before(r)["now"] == 24
    assert plain(cores.take_back(r)) == was


def test_another_number_of_processors_moves_freely_within_its_cores():
    r = vm()
    r.find("vcpu").text = "4"
    cores.give(r, ALL[6:9], ALL, fit=False)
    assert {p.get("cpuset") for p in r.findall("cputune/vcpupin")} == {"6-8,18-20"} and r.findtext("vcpu") == "4"


def test_pins_by_hand_have_no_note():
    r = vm(extra="<cputune><vcpupin vcpu='0' cpuset='2-3'/></cputune>")
    assert cores.pinned(r) == {2, 3} and not cores.alone(r) and cores.before(r) is None
    assert cores.take_back(r).find("cputune") is None and r.findtext("vcpu") == "24"
    notes.write(r, notes.CORES, "no json")
    assert not cores.alone(r)


def test_cores_with_different_numbers_of_threads():
    mixed = [cores.Core((0, 1), 0, 0), cores.Core((2,), 0, 1)]
    assert cores.shape(mixed) == dict(sockets=1, cores=3, threads=1) and cores.shape(ALL[:2]) == dict(sockets=1, cores=2, threads=2)


def test_warnings_and_never_a_refusal():
    def say(chosen, others=(), off=True):
        return " ".join(cores.warnings(chosen, ALL, others, off))
    assert say(ALL[6:9]) == "" and "No core is chosen" in say([])
    assert "No core is left" in say(ALL) and "Only one core" in say(ALL[1:]) and "several groups" in say(ALL[5:7])
    assert "Other has some of these cores" in say(ALL[6:9], [("Other", {6}, True)])
    assert "all of them run" in say(ALL[:6], [("Other", cores.threads(ALL[6:]), True)])
    assert "all of them run" not in say(ALL[:6], [("Other", cores.threads(ALL[6:]), True)], off=False)


# -- while VMs run ---------------------------------------------------------

def test_plan_opens_and_closes():
    online = set(range(24))
    a, b, free = (cores.give(vm(u), own, ALL) for u, own in ((A, ALL[6:9]), (B, ALL[9:]), (C, ALL[:1])))
    cores.take_back(free)
    assert cores.plan([(C, free)], online) == {"": None, C: None}
    p = cores.plan([(A, a), (B, b), (C, free)], online)
    host = {*range(6), *range(12, 18)}
    assert p[""] == p[C] == host and p[A] == host | cores.pinned(a) and p[B] == host | cores.pinned(b)
    both = cores.give(vm(B), ALL[6:9], ALL)                             # the same cores as A, on purpose
    assert cores.plan([(A, a), (B, both)], online)[B] is None
    assert cores.plan([(A, cores.give(vm(A), ALL, ALL))], online) == {"": None, A: None}


@pytest.fixture
def computer(tmp_path, monkeypatch):
    """A computer whose systemd only writes down what it is told, and whose libvirt has files for the VMs that run."""
    pc = types.SimpleNamespace(limits={"user.slice": "", "system.slice": "0-20"}, status=tmp_path / "status", log=[], fails=False)
    groups = tmp_path / "cgroup"
    for d in ("user.slice", "system.slice", "machine.slice", "init.scope"):
        (groups / d).mkdir(parents=True)
    (groups / "cgroup.controllers").write_text("cpuset cpu")
    pc.status.mkdir()
    (tmp_path / "online").write_text("0-23\n")

    def run(args, **_k):
        if args[1] == "show":
            return subprocess.CompletedProcess(args, 0, pc.limits.get(args[-1], "").replace(",", " ") + "\n", "")
        if not pc.fails:
            pc.limits[args[4]] = args[5].partition("=")[2]
        return subprocess.CompletedProcess(args, int(pc.fails), "", "no")

    def start(root):
        u = root.findtext("uuid")
        (groups / "machine.slice" / f"{u}.scope").mkdir()
        (pc.status / f"{u}.xml").write_text(f"<domstatus state='running'>{ET.tostring(root, encoding='unicode')}</domstatus>")
    pc.start = start
    for k, v in dict(CGROUPS=str(groups), ONLINE=str(tmp_path / "online"), STATUS=(str(pc.status),), KEPT=str(tmp_path / "run" / "before.json"), LOCK=str(tmp_path / "run" / "lock"),
                     _pids=lambda: {p.stem: p.stem for p in pc.status.glob("*.xml")}, _group_of=lambda pid: f"{pid}.scope").items():
        monkeypatch.setattr(cores, k, v)
    monkeypatch.setattr(cores, "subprocess", types.SimpleNamespace(run=run))
    pc.settle = lambda **k: cores.settle(pc.log.append, **k)
    return pc


def test_nothing_is_touched_without_such_a_vm(computer):
    before = dict(computer.limits)
    computer.start(vm())
    computer.settle()
    assert computer.limits == before and not os.path.exists(cores.KEPT)


def test_start_and_stop(computer):
    a, b = cores.give(vm(A), ALL[6:9], ALL), vm(B)
    computer.start(b)
    computer.start(a)
    computer.settle(event=(A, a))
    host = "0-5,9-17,21-23"
    assert computer.limits["user.slice"] == computer.limits["init.scope"] == computer.limits[B + ".scope"] == host
    assert computer.limits["system.slice"] == "0-5,9-17"                 # its own limit still counts
    assert "machine.slice" not in computer.limits and computer.limits.get(A + ".scope", "") == ""
    computer.settle(gone=A)                                             # its file is still there
    assert computer.limits["user.slice"] == computer.limits["init.scope"] == computer.limits[B + ".scope"] == "" and computer.limits["system.slice"] == "0-20"
    assert json.loads(open(cores.KEPT).read()) == {}


def test_the_program_goes_while_a_vm_runs(computer):
    a = cores.give(vm(A), ALL[6:9], ALL)
    computer.start(a)
    computer.start(vm(B))
    computer.settle()
    computer.settle(nobody=True)
    assert computer.limits["user.slice"] == computer.limits[B + ".scope"] == "" and computer.limits["system.slice"] == "0-20"


def test_the_hook_never_stops_a_vm(monkeypatch):
    said = []
    monkeypatch.setattr(gpu, "log", said.append)
    monkeypatch.setattr(cores, "settle", lambda *_a, **_k: 1 / 0)
    gpu.hook(["w", "started", "begin", "-"], ET.tostring(cores.give(vm(), ALL[6:9], ALL), encoding="unicode"))
    assert "division" in said[0]


def test_the_hook_is_called_when_a_vm_has_started():
    with open(os.path.join(os.path.dirname(__file__), "..", "data", "libvirt-hook")) as f:
        line = next(x for x in f if "started/begin)" in x)
    assert "|| true" in line and "exec" not in line                     # libvirt stops the VM when this fails


def test_nested_virtualization_puts_back_a_processor_that_fits():
    """The earlier processor had 24 threads in its division, and the VM has 6 by now. libvirt would refuse the two together."""
    from virtmenu import nested
    r = vm()
    r.find("cpu").attrib.clear()
    r.find("cpu").set("mode", "host-model")
    ET.SubElement(r.find("cpu"), "topology", sockets="1", cores="12", threads="2")
    nested.hyperv_on(r)
    cores.give(r, ALL[6:9], ALL)
    nested.hyperv_off(r)
    assert r.find("cpu").get("mode") == "host-model" and r.find("cpu/topology").get("cores") == "3"


def test_what_runs_where_is_read_from_linux(monkeypatch):
    """With this program itself in the part of a VM, because a real one is not here. Its first thread is QEMU's, and one gets the name of a VM's processor."""
    import threading
    stop, ready = threading.Event(), threading.Event()
    tid = []

    def busy():
        with open("/proc/self/task/%d/comm" % threading.get_native_id(), "w") as f:
            f.write("CPU 0/KVM")
        tid.append(threading.get_native_id())
        ready.set()
        while not stop.is_set():
            sum(range(1000))
    t = threading.Thread(target=busy)
    t.start()
    ready.wait()
    try:
        monkeypatch.setattr(cores, "_pids", lambda: {A: os.getpid()})
        monkeypatch.setattr(cores.os, "getpid", lambda pid=os.getpid(): -pid)
        monkeypatch.setattr(cores, "_pids", lambda pid=-cores.os.getpid(): {A: pid})
        os.sched_setaffinity(tid[0], {min(os.sched_getaffinity(0))})
        now = cores.use_now(0.3)
    finally:
        stop.set()
        t.join()
    own, qemu = now[A]
    assert own.may == own.used == {min(os.sched_getaffinity(0))} and qemu.may == os.sched_getaffinity(0)


def test_the_report_says_whether_cores_are_shared(monkeypatch):
    U = cores.Use
    monkeypatch.setattr(cores, "use_now", lambda: {"": U({0, 1}, {1}), A: (U({2, 3}, {2}), U({0, 1}, set())), B: (U({1, 2}, set()), U({0}, set()))})
    got = cores.report({A: "win11", B: "other"})
    assert "win11, its processors: may use 2-3, used in this second: 2" in got and "no program of this computer may use" in got and "shared with this computer's programs: 1" in got
