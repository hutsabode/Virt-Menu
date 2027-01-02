"""The part of the speed test about the computer itself: whether its memory, its disk or its processors hold the VMs and the films up.

A VM with a graphics card of its own keeps all of its memory for as long as it runs, because the card writes into it directly. What is left has to do for Ubuntu and every program on it. When it doesn't, Linux
moves memory to the disk and back (swapping), and then a slow disk stops everything for a moment. So memory and disk are looked at together, and best while a film plays.

    memory()    how much there is, how much is left, and what the VMs hold
    copying()   how fast memory is
    disk()      how fast and how prompt the disk is, with a file of its own that goes again
    Watch       what the kernel says while something plays: swapping, and how long programs had to wait for memory, disk and processors
    text()      all of it to read, with verdicts

Nothing here needs special rights. There is no GTK in this file."""
import glob
import mmap
import os
import random
import shutil
import tempfile
import threading
import time

import numpy as np

MB, GB = 10**6, 2**30
BLOCK, SMALL = 4 << 20, 4096                    # bytes that are read at once: for the speed, and for the delay
SIZE = 256 << 20                                # of the file on the disk
READS = 1500                                    # small reads, but no longer than LONGEST seconds. A hard drive manages about 100 a second
LONGEST = 5
# The best case, for the same things: a Samsung 9100 PRO, one of the fastest disks for PCs, as KitGuru measured it. Bytes a second with one reader that waits for each block, as here ("Real World"), and
# seconds for a small read. The maker's 14,700 MB/s need many readers at once
BEST = {"read": 10092e6, "write": 10801e6, "delay": 41e-6}
SOURCE = "https://www.kitguru.net/components/ssd-drives/simon-crisp/samsung-9100-pro-2tb-gen-5-ssd-review/all/1"
LITTLE = 0.05                                   # share of the memory that has to be left. Below it Linux begins to push programs out, and file caches are gone before that
WAITS = {"memory": 1, "io": 5, "cpu": 25}       # percent of the time that something waited for this, above which it is worth a word. Waiting for memory is never normal


def _numbers(path):
    """{word: number} of a file of the kernel with one of each in a line, {} when it isn't there."""
    out = {}
    try:
        with open(path, encoding="ascii", errors="replace") as f:
            for line in f:
                word, *rest = line.replace(":", " ").split()
                if rest and rest[0].isdigit():
                    out[word] = int(rest[0])
    except OSError:
        pass
    return out


def vm_memory(proc="/proc"):
    """Bytes that running VMs hold now: what is in memory of their processes. Large pages (hugepages) are not in it, because Linux counts those by themselves, see memory()."""
    total = 0
    for path in glob.glob(f"{proc}/[0-9]*/comm"):
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                if not f.read().startswith(("qemu-system", "qemu-kvm")):
                    continue
        except OSError:
            continue                            # it has just ended
        total += _numbers(os.path.join(os.path.dirname(path), "status")).get("VmRSS", 0) * 1024
    return total


def memory(proc="/proc"):
    """What there is now, in bytes."""
    m = {k: v * 1024 for k, v in _numbers(f"{proc}/meminfo").items() if not k.startswith("HugePages")}
    pages = _numbers(f"{proc}/meminfo")
    huge = pages.get("HugePages_Total", 0) * m.get("Hugepagesize", 0)
    return {"total": m.get("MemTotal", 0), "left": m.get("MemAvailable", 0), "vms": vm_memory(proc), "huge": huge, "swap": m.get("SwapTotal", 0), "swapped": m.get("SwapTotal", 0) - m.get("SwapFree", 0)}


def copying():
    """Bytes a second that one thread copies, the best of a few times. The pieces are larger than any cache of a processor. None when there is no room to try."""
    size = 256 << 20
    if memory()["left"] < 4 * size:             # the test must not cause the trouble that it looks for
        return None
    a, b = np.ones(size, np.uint8), np.ones(size, np.uint8)
    best = min(_timed(lambda: np.copyto(b, a)) for _ in range(5))
    return size / best


def _timed(job):
    began = time.perf_counter()
    job()
    return time.perf_counter() - began


def disk(folder, stopped=lambda: False):
    """How the disk below this folder does, as {"write", "read": bytes a second, "delay", "late": seconds of a small read, the middle one and 99 of 100, "sync": seconds until a small change is safe}.
    It reads past Linux' own cache (O_DIRECT), or it would measure the memory. Raises OSError with the reason when that can't be done there. The file has 256 MB and is gone afterwards,
    also when the program ends in between, because it never has a name for longer than a moment."""
    free = shutil.disk_usage(folder).free
    if free < 4 * SIZE:
        raise OSError(f"only {free / GB:.1f} GB are free in {folder}")
    fd, path = tempfile.mkstemp(prefix=".speed-test-", dir=folder)
    try:
        try:
            direct = os.open(path, os.O_RDWR | os.O_DIRECT)
        except OSError as e:
            raise OSError(f"{folder} is on a file system that can't be read past the cache") from e
        finally:
            os.unlink(path)                     # both openings go on without the name
        try:
            room = mmap.mmap(-1, BLOCK)         # O_DIRECT wants memory that begins at a page
            room.write(random.Random(1).randbytes(BLOCK))       # some disks pack what they get, and zeros would look far too fast

            def write():
                for at in range(0, SIZE, BLOCK):
                    if stopped():
                        raise InterruptedError
                    os.pwrite(direct, room, at)
                os.fsync(direct)

            def read():
                for at in range(0, SIZE, BLOCK):
                    if stopped():
                        raise InterruptedError
                    os.preadv(direct, [room], at)
            out = {"write": SIZE / _timed(write), "read": SIZE / _timed(read)}
            times, chance, end = [], random.Random(2), time.monotonic() + LONGEST
            with memoryview(room)[:SMALL] as little:
                while len(times) < READS and time.monotonic() < end and not stopped():
                    at = chance.randrange(SIZE // SMALL) * SMALL
                    times.append(_timed(lambda at=at: os.preadv(direct, [little], at)))
                syncs = [_timed(lambda n=n: (os.pwrite(direct, little, n * SMALL), os.fsync(direct))) for n in range(20)]
            room.close()
            times.sort()
            return {**out, "delay": times[len(times) // 2], "late": times[int((len(times) - 1) * 0.99)], "sync": sorted(syncs)[len(syncs) // 2]}
        finally:
            os.close(direct)
    finally:
        os.close(fd)


def device(folder):
    """What Linux says about the disk below a folder: {"model", "turns": whether it is a hard drive with turning plates}, {} when that is not to be found, such as on btrfs or over a network."""
    try:
        at = os.stat(folder).st_dev
        path = os.path.realpath(f"/sys/dev/block/{os.major(at)}:{os.minor(at)}")
        for _ in range(4):                      # from a partition, or through encryption and volumes, down to the disk
            below = glob.glob(path + "/slaves/*")
            if below:
                path = os.path.realpath(below[0])
            elif os.path.exists(path + "/partition"):
                path = os.path.dirname(path)
        read = lambda name: open(os.path.join(path, name), encoding="utf-8", errors="replace").read().strip()
        return {"model": read("device/model") if os.path.exists(path + "/device/model") else os.path.basename(path), "turns": read("queue/rotational") == "1"}
    except OSError:
        return {}


# ---- while something plays ----

def _waiting(proc):
    """{"cpu", "io", "memory": seconds in all that at least one program waited for it}. {} where the kernel was built or started without this."""
    out = {}
    for what in WAITS:
        try:
            with open(f"{proc}/pressure/{what}", encoding="ascii") as f:
                out[what] = int(f.readline().rsplit("total=", 1)[1]) / 1e6
        except (OSError, ValueError, IndexError):
            continue
    return out


class Watch:
    """Looks once a second. A film skips when a single second goes wrong, which no average shows, so the worst second is kept as well."""

    def __init__(self, proc="/proc", step=1.0):
        self.proc, self.step, self.over, self.seconds, self.least = proc, step, threading.Event(), [], None
        self.thread = threading.Thread(target=self._run, daemon=True, name="speed watch")
        self.thread.start()

    def _look(self):
        v = _numbers(f"{self.proc}/vmstat")
        return time.monotonic(), {"in": v.get("pswpin", 0) * mmap.PAGESIZE, "out": v.get("pswpout", 0) * mmap.PAGESIZE, "again": v.get("workingset_refault_file", 0) * mmap.PAGESIZE, **_waiting(self.proc)}

    def _run(self):
        at, last = self._look()
        while not self.over.is_set():
            self.over.wait(self.step)
            now, new = self._look()
            if now - at < 0.2:                  # the rest of a second at the end says little
                break
            self.seconds.append({k: (new[k] - last[k]) / (now - at) for k in new if k in last})
            left = _numbers(f"{self.proc}/meminfo").get("MemAvailable", 0) * 1024
            self.least = left if self.least is None else min(self.least, left)
            at, last = now, new

    def end(self):
        """{"seconds": how many, "least": bytes of memory that were left at the worst moment, "middle" and "worst": {what: each second}}. in, out: bytes swapped. again: bytes of files that had been thrown
        out of memory and were needed again. memory, io, cpu: the share of the time that something waited for it."""
        self.over.set()
        self.thread.join(5)
        names = self.seconds[0] if self.seconds else {}
        return {"seconds": len(self.seconds), "least": self.least or 0, "middle": {k: sum(s[k] for s in self.seconds) / len(self.seconds) for k in names}, "worst": {k: max(s[k] for s in self.seconds) for k in names}}


def test(folder, say=lambda _text: None, stopped=lambda: False):
    """memory(), copying() and disk() together. It is not to run while a film is timed, because it keeps memory and disk busy itself."""
    say("Memory")
    out = {"memory": memory(), "copy": copying(), "disk": None, "disk_why": "", "device": device(folder)}
    say("Disk")
    try:
        out["disk"] = disk(folder, stopped)
    except InterruptedError:
        out["disk_why"] = "stopped"
    except OSError as e:
        out["disk_why"] = str(e)
    return out


# ---- what it means ----

def verdicts(host, watched=None):
    """Sentences about what is wrong or could be, the most serious first. [] when nothing is. host: test(), or None. watched: Watch.end(), or None."""
    out = []
    m = host["memory"] if host else memory()
    left = min(m["left"], watched["least"]) if watched and watched["seconds"] else m["left"]
    if watched and watched["seconds"]:
        worst, middle = watched["worst"], watched["middle"]
        if worst.get("in", 0) > MB or worst.get("out", 0) > MB:
            out.append(f"Memory ran short: up to {worst['in'] / MB:.0f} MB a second came back from the disk and {worst['out'] / MB:.0f} MB went there. Every program that waits for that stands still. "
                       "Give the VMs less memory, run fewer at once, or put more into the computer.")
        for what, name in (("memory", "for memory"), ("io", "for a disk"), ("cpu", "for a free processor")):
            if 100 * middle.get(what, 0) > WAITS[what]:
                out.append(f"Programs waited {name} during {100 * middle[what]:.0f} % of the time, and during {100 * worst[what]:.0f} % of the worst second.")
    if m["total"] and left < LITTLE * m["total"]:
        out.append(f"Only {left / GB:.1f} of {m['total'] / GB:.0f} GB of memory are left for everything beside what runs now. The VMs hold {(m['vms'] + m['huge']) / GB:.1f} GB.")
    elif m["swapped"] > 0.25 * GB and not out:
        out.append(f"{m['swapped'] / GB:.1f} GB of programs were moved to the disk at some time. That only slows things down when they are needed again.")
    d = host and host["disk"]
    if d and d["delay"] > 0.002:                # Linux' own word about turning plates is often wrong for disks of VMs and behind USB, so the measurement decides
        out.append(f"The disk needs {1000 * d['delay']:.1f} ms for a small read, as a hard drive does. An SSD needs about a tenth of one. VMs start and load slowly from it, and swapping stops everything.")
    elif d and d["late"] > 0.02:
        out.append(f"The disk is quick mostly, but 1 of 100 small reads took {1000 * d['late']:.0f} ms or more. It was busy with something else, or it is nearly full or worn.")
    return out


def rows(host, copy_best):
    """[(what, here, best, how many times slower)] as text. copy_best: bytes a second."""
    out, d = [], host["disk"] or {}
    if host["copy"]:
        out.append(("Memory, one thread copies", f"{host['copy'] / 1e9:.1f} GB/s", f"{copy_best / 1e9:.0f} GB/s, all threads", f"{copy_best / host['copy']:.1f}"))
    for key, name in (("read", "Disk, reads"), ("write", "Disk, writes")):
        if key in d:
            out.append((name, f"{d[key] / MB:.0f} MB/s", f"{BEST[key] / MB:.0f} MB/s", f"{BEST[key] / d[key]:.1f}"))
    if d:
        out.append(("Disk, delay of a small read", f"{1000 * d['delay']:.2f} ms", f"{1000 * BEST['delay']:.2f} ms", f"{d['delay'] / BEST['delay']:.1f}"))
        out.append(("  99 of 100 within", f"{1000 * d['late']:.2f} ms", "", ""))
        out.append(("Disk, until a small change is safe", f"{1000 * d['sync']:.2f} ms", "", ""))
    return out


def told(watched):
    """What was seen while something played, in one or two lines."""
    if not watched["seconds"]:
        return ""
    a, b = watched["middle"], watched["worst"]
    waits = ", ".join(f"{name} {100 * a[k]:.1f} % ({100 * b[k]:.0f} %)" for k, name in (("memory", "memory"), ("io", "disk"), ("cpu", "processor")) if k in a)
    return (f"In {watched['seconds']} seconds: at least {watched['least'] / GB:.1f} GB of memory left. Swapped in {a['in'] / MB:.1f} MB a second ({b['in'] / MB:.0f} at worst), out {a['out'] / MB:.1f} ({b['out'] / MB:.0f}). "
            f"Files read again {a['again'] / MB:.1f} ({b['again'] / MB:.0f})." + (f" Something waited for: {waits}. In brackets, the worst second." if waits else " This kernel doesn't tell who waited."))


def text(host, watched, copy_best):
    """Everything to read."""
    out = ["This computer"]
    if host:
        m = host["memory"]
        out.append(f"  {m['total'] / GB:.1f} GB of memory, {m['left'] / GB:.1f} GB left, {(m['vms'] + m['huge']) / GB:.1f} GB held by VMs, {m['swapped'] / GB:.1f} of {m['swap'] / GB:.1f} GB swapped")
        if host["device"]:
            out.append(f"  Disk: {host['device']['model']}" + (", which Linux takes for a hard drive" if host["device"]["turns"] else ""))
        out.append(f"  {'':36}{'here':>12}{'best':>22}  times slower")
        out += [f"  {a:36}{b:>12}{c:>22}  {e}" for a, b, c, e in rows(host, copy_best)]
        if host["disk_why"]:
            out.append(f"  The disk was not tested: {host['disk_why']}.")
    if watched and (line := told(watched)):
        out.append(f"  {line}")
    out += [f"  ! {v}" for v in verdicts(host, watched)] or ["  Nothing points to a lack of memory or to a slow disk."]
    return "\n".join(out)
