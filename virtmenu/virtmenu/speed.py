"""The speed test for Move Programs: how long a picture takes to a VM's monitor on this computer, step by step, and how much of that a premium computer would need, too.

It plays a made-up film on a monitor of a VM, over the same code that real programs go over (lend.Loan), and notes the time of each step of every picture. From each time it takes off the best
case. What is left is what this computer loses there, and so where an improvement can bring something. Without that, a step that is slow everywhere would look like a fault.

    Film        the made-up picture, a source for a loan like desk_more.Extra
    TestLoan    a loan that also notes the steps
    run()       the whole test on one monitor
    alone()     the same without a VM: a second program stands in for the helper. So anybody can run it, on any computer
    floor()     the best case for a step, with where the figure comes from
    text()      all of it as a table

Every step begins and ends on one clock, because this computer and a VM each have their own. That is why sending and unpacking are one step: only this computer sees both ends of it.
These pictures don't come from GNOME. Whether GNOME hands over every picture of a real window is counted by speed_desk.py. Measuring must not disturb what is measured. While pictures run, only the clock is read and numbers are kept in memory: nothing is written to a disk, nothing is drawn, and everything is worked out afterwards.
Some of it costs time all the same. So one part of the film runs with the measuring on and off in turn, and the result says what the difference is (own_cost()).

What GNOME needs to draw a window, and what the monitor needs to show a finished picture, can't be seen from here and is not in any number.

The results stay on this computer. They hold no names of VMs or people. There is no GTK in this file."""
import collections
import ctypes
import os
import socket
import statistics
import struct
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from . import flow, jpeg, lend, own_files, pieces, rfx, speed_desk, speed_host, wire

FILM, MOST, TYPING = "film", "most", "typing"   # what is played: 24 pictures a second, as many as go through, and small changes as while somebody types
WARM = 1.0                                      # seconds at the start of each part that don't count: a film is only known as one after a few pictures
PARTS = ((FILM, 24, 4), (MOST, None, 2))        # (scene, pictures a second, seconds) for each way
TYPED = (TYPING, 10, 2)                         # only for the exact way, because small changes always go exactly
TURNS, TURN = (True, False, False, True) * 4, 0.4           # the film with the measuring on and off. In this order, a computer that gets slower or faster meanwhile does the same to both. Many short turns
                                                # tell more than a few long ones, because the difference is small
FEW = 5                                         # pictures below which the times say nothing
STEPS = {"take": "Take the picture over", "wait": "Wait until the VM is ready for it", "compare": "Find what changed", "pack": "Make it smaller", "cross": "Send it, and unpack it in the VM",
         "draw": "Draw it in the VM"}
WAYS = {"vnc": "VNC's way, exact", "mesh": "MeshCentral's way, JPEG", "rdp": "RDP's way, RemoteFX"}
KINDS = {pieces.RECT: "exact", pieces.RECT_PACKED: "exact, packed", pieces.FILM: "colours of films", pieces.JPEG: "JPEG", pieces.RFX: "RemoteFX"}
FOLDER = os.path.join(own_files.config_dir(), "virtmenu", "speed")       # where the results are kept

# ---- the best case ----
# Nobody has measured our program on a premium computer yet. So these are published figures of the parts that the work consists of, and floor() calculates from them. As soon as somebody runs this
# test on such a computer, its result can take their place (better() below)
COPY = 85.15e9          # bytes a second. AIDA64's memory copy with all cores of a Ryzen 9 9950X. One thread, as here, stays below that, so this is a true lower limit
CROSS = 30.6e9 / 8      # bytes a second. iperf3 with one stream between a VM and its host over virtio. One person's measurement, not a limit: a newer computer can be faster
JPEGS = 328e6           # pixels a second and thread. libjpeg-turbo unpacking, 96th percentile of all results at OpenBenchmarking. Packing is taken as equally fast, which is an estimate
SOURCES = {"COPY": "https://www.hwcooling.net/wp-content/uploads/2024/11/intel-core-ultra-9-285k-g310.html",
           "CROSS": "https://discuss.linuxcontainers.org/t/are-vm-bridges-expected-to-be-slow/17432",
           "JPEGS": "https://openbenchmarking.org/test/pts/tjbench", "disk": speed_host.SOURCE}
CALCULATED, ESTIMATED, MEASURED, UNKNOWN = "calculated", "estimated", "measured", "not known"


def floor(way, step, pixels, changed, sent):
    """(seconds, how sure that is) that this step takes at best. pixels: of the whole monitor. changed: pixels that are new in it. sent: bytes that went to the VM for them.
    None as seconds: there is no figure. Then nothing is taken off, so nobody is told of a loss that may be none."""
    whole, new = pixels * 4 / COPY, changed * 4 / COPY
    small = way == "mesh" and changed * 4 >= pieces.LARGE           # only large changes go as a film
    if way == "rdp" and changed * 4 >= pieces.LARGE and step in ("pack", "cross"):
        return None, UNKNOWN                    # nobody has published figures for FreeRDP's RemoteFX
    return {"take": (whole, CALCULATED),
            "wait": (0.0, CALCULATED),          # a fast VM has always shown the last picture before the next one is there
            "compare": (whole + new, CALCULATED),           # both pictures are read, which is as much as one copy, and then the new part is kept
            "pack": (changed / JPEGS / jpeg.STRIPS, ESTIMATED) if small else (0.0, CALCULATED),
            "cross": (sent / CROSS + (changed / JPEGS / jpeg.STRIPS if small else new), ESTIMATED),
            "draw": (new, CALCULATED)}[step]


def better(reference, run, size):
    """The steps of the same run in another result, for a monitor of this size, or None when it has none. reference: a result of run(), of a faster computer."""
    for other in (reference or {}).get("runs", []):
        if (other["way"], other["scene"]) == (run["way"], run["scene"]) and other.get("steps"):
            by = size[0] * size[1] / (reference["monitor"][0] * reference["monitor"][1])
            return {s: t * by for s, t in other["steps"].items()}
    return None


def lost(run, size, reference=None):
    """[(step, seconds here, seconds at best or None, seconds lost or None, how sure the best case is)]. A step that is faster than the best case has lost nothing, and one without a figure is not
    called a loss."""
    known, out = better(reference, run, size), []
    for step in STEPS:
        here = run["steps"][step]
        best, sure = (known[step], MEASURED) if known and step in known else floor(run["way"], step, size[0] * size[1], run["changed"], run["sent"])
        out.append((step, here, best, None if best is None else max(0.0, here - best), sure))
    return out


# ---- the made-up picture ----

class Film:
    """Grain that moves, because that is what makes a real film hard: it can't be packed and changes everywhere. While typing, only a small field changes."""
    PICTURES = 6                                # different ones, shown in turn. More would only need memory
    FIELD = 40, 24                              # pixels of what changes while somebody types

    def __init__(self, w, h, ready=lambda: None):
        """ready(): called when the pictures are made, which takes a moment."""
        self.size, self.scene, self.rate = (w, h), FILM, 24
        self.count, self.taken, self.next = 0, 0, 0.0       # pictures made, the last one that the loan took, and when the next one is due
        self.born = self.took = 0.0             # when the present one began, and how long it took to take it over
        self.given = None
        chance = np.random.default_rng(1)       # the same film on every computer, or the results could not be compared
        x, y = np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32)[:, None]
        self.pictures = []
        for n in range(self.PICTURES):
            one = np.full((h, w, 4), 255, np.uint8)
            light = 110 + 60 * np.sin(x / 190 + n / 3) * np.cos(y / 140 - n / 4) + chance.normal(0, 9, (h, w)).astype(np.float32)
            for c, more in enumerate((-12, 0, 16)):
                one[..., c] = np.clip(light + more, 0, 255)
            self.pictures.append(one)
        self.still = self.pictures[0].copy()
        self.still[:] = 250                     # a white page
        ready()

    def play(self, scene, rate):
        """rate: pictures a second. None: a new one as soon as the last one was taken."""
        self.scene, self.rate, self.next = scene, rate, time.monotonic()

    def state(self, now):
        """As with lend.FromVnc. A picture that is due replaces one that nobody took, as in real life, and that one is lost."""
        if self.given is None or (now >= self.next if self.rate else self.taken == self.count):
            if self.rate:                       # after a long wait the film goes on from now, and doesn't run faster to catch up
                self.next = max(self.next + 1 / self.rate, now)
            if self.scene == TYPING:
                at = 40 * (self.count % 20) + 40
                self.still[60:60 + self.FIELD[1], at:at + self.FIELD[0], :3] ^= 0xff
                new = self.still
            else:
                new = self.pictures[self.count % self.PICTURES]
            began = time.monotonic()
            pixels = new.tobytes()              # the copy that desk_more.Extra makes of each picture from GNOME
            self.born, self.took = began, time.monotonic() - began
            self.before, self.reading = getattr(self, "reading", None), pixels       # they have to stay until the next call
            self.count += 1
            self.given = self.count, *self.size, ctypes.cast(ctypes.c_char_p(pixels), ctypes.c_void_p).value
        return self.given

    def pointer(self):
        return (0,) * 8, lambda: b""

    def screens(self):
        return 0, None

    def times(self):
        return {}

    def send(self, *_a):
        """The mouse and keys at that monitor lead nowhere during the test."""

    def close(self):
        pass


# ---- the loan that notes the steps ----

Shot = collections.namedtuple("Shot", "part born start take compare pack changed sent")        # one picture on its way. part: the Part that it belongs to


class Part:
    """What is noted while one scene plays in one way."""

    def __init__(self, way, scene, made):
        self.way, self.scene, self.counts = way, scene, False        # counts: whether the warming up is over
        self.pictures, self.kinds = [], collections.Counter()       # pictures: [({step: seconds}, seconds in all, changed pixels, bytes sent)]
        self.made, self.began, self.busy = made, 0.0, 0.0

    def start(self, made):
        self.made, self.began, self.busy, self.counts = made, time.monotonic(), time.process_time(), True

    def end(self, made):
        """The numbers of this part, as they are kept."""
        long = time.monotonic() - self.began
        self.counts = False
        done, middle = list(self.pictures), lambda values: float(statistics.median(values))
        out = {"way": self.way, "scene": self.scene, "pictures": len(done), "made": (made - self.made) / long, "shown": len(done) / long, "processors": (time.process_time() - self.busy) / long,
               "form": KINDS.get(self.kinds.most_common(1)[0][0], "") if self.kinds else ""}
        if len(done) >= FEW:
            totals = sorted(t for _s, t, _c, _b in done)
            out.update(total=middle(totals), late=totals[int((len(totals) - 1) * 0.95)], steps={s: middle([p[0][s] for p in done]) for s in STEPS},
                       changed=middle([p[2] for p in done]), sent=middle([p[3] for p in done]))
        return out


class _Timed:
    """A maker of JPEG or RemoteFX pictures (jpeg.Maker, rfx.Maker) whose time is noted."""

    def __init__(self, maker, note):
        self.maker, self.note = maker, note

    def make(self, *args):
        began = time.monotonic()
        try:
            return self.maker.make(*args)
        finally:
            self.note(time.monotonic() - began)


class _Ear:
    """The guest as the loan sees it. It hears what is said to the VM, and how long that takes. Everything else is the real one."""

    def __init__(self, guest, heard):
        self._guest, self._heard = guest, heard

    def __getattr__(self, name):
        return getattr(self._guest, name)

    def say(self, kind, monitor, a=0, b=0, data=b""):
        began = time.monotonic()
        self._guest.say(kind, monitor, a, b, data)
        self._heard(kind, time.monotonic() - began)


class _NoFlow:
    """In place of flow.Flow: takes any of its calls and counts nothing."""

    def __getattr__(self, _name):
        return lambda *_a, **_k: None


class _NoTimes(lend.Times):
    """In place of the times that every loan keeps for the Debug report, for the part of the test without any measuring. It isn't in that report."""

    def __init__(self, real):
        self.__dict__.update(real.__dict__)
        self.flow = _NoFlow()

    def add(self, _step, _seconds):
        pass


class TestLoan(lend.Loan):
    """A loan whose way of sending the test chooses, whatever is set on Move Programs. It uses the names of lend.Loan that begin with "_", so a change there has to be looked at here, too."""
    __test__ = False                            # pytest takes every class with such a name for a test
    only_picture = True

    def __init__(self, guest, monitor, film, ended, before=None):
        self.part, self.film, self.flights = Part("vnc", FILM, 0), film, collections.deque()
        self.packing_time = self.saying = 0.0
        self.quiet = False                      # whether nothing is measured now, see own_cost()
        super().__init__(_Ear(guest, self._heard), monitor, lambda: film, ended, "The speed test", before)

    def measure(self, on):
        """Turn all measuring on or off, also that which every loan does. The counting of the pictures stays, because the loan itself needs it."""
        if not on and not self.quiet:
            self.kept, self.times = self.times, _NoTimes(self.times)
        elif on and self.quiet:
            self.times = self.kept
        self.quiet = not on

    def _heard(self, kind, seconds):
        self.saying += seconds
        if self.part.counts and kind in KINDS:
            self.part.kinds[kind] += 1

    def _packs(self, seconds):
        self.packing_time += seconds

    def _way(self):
        return self.part.way

    def _small(self):
        form = super()._small()
        if form and form not in self.pieces.makers and (made := self.pieces._maker(form)):      # the first film picture: from now on its maker is timed
            self.pieces.makers[form] = made[0], _Timed(made[1], self._packs)
        return form

    def _packed(self, *args, **more):
        if self.quiet:
            return super()._packed(*args, **more)
        began = time.monotonic()
        try:
            return super()._packed(*args, **more)
        finally:
            self._packs(time.monotonic() - began)

    def _pieces(self, state, parts, packed, now):
        if self.quiet:
            self.film.taken = state[0]          # the film needs this to go on
            out = super()._pieces(state, parts, packed, now)
            if out[0]:
                self.flights.append(None)       # holds the place, or the next one that is measured would get the answer to this one
            return out
        self.packing_time = self.saying = 0.0
        self.film.taken, start, film = state[0], time.monotonic(), self.film
        out = super()._pieces(state, parts, packed, now)
        if out[0]:                              # exactly these come back as shown
            compare = time.monotonic() - start - self.packing_time - self.saying
            self.flights.append(Shot(self.part, film.born, start, film.took, compare, self.packing_time, self.pieces.whole // 4, self.pieces.sent))
        return out

    def shown(self, n, drawing, waited=0, *more):
        """waited: microseconds that the helper held a picture back on purpose, so that a film is even. That is no loss, so it doesn't count."""
        now = time.monotonic() - waited / 1e6
        for _ in range(min(n & ~lend.BY_CARD, len(self.flights))):
            s = self.flights.popleft()
            if s and s.part.counts and s.part is self.part:
                steps = {"take": s.take, "wait": max(0.0, s.start - s.born - s.take), "compare": s.compare, "pack": s.pack, "draw": drawing / 1e6}
                steps["cross"] = max(0.0, now - s.born - sum(steps.values()))          # all that is left
                s.part.pictures.append((steps, now - s.born, s.changed, s.sent))
        super().shown(n, drawing, *((waited, *more) if waited or more else ()))


# ---- the test ----

class Stopped(Exception):
    """The person has ended the test."""
    told = True                                 # that is no fault, so App.bg() keeps it out of the log


def can(way, guest):
    """Why this way can't be tested there, or ""."""
    if way == "mesh":
        return "The package libturbojpeg0 is missing on this computer." if jpeg.turbo is None else "" if guest.can & lend.CAN_JPEG else "The helper in the VM doesn't know it. A newer one is needed."
    if way == "rdp":
        return "The library of FreeRDP 3 is missing on this computer." if not rfx.there else "" if guest.can & lend.CAN_RFX else getattr(guest, "no_rfx", "The helper in the VM doesn't know it. A newer one is needed.")
    return ""


def run(guest, monitor, say=lambda _text: None, stopped=lambda: False, where="a VM"):
    """Test one monitor and return the result as a dictionary that JSON can hold. guest: a lend.Guest. monitor: from 0. say: gets a word about how far it is. stopped: asked again and again.
    Takes about 25 seconds, so not from the window's thread. What the monitor showed for virtual-virtman before ends. Raises OSError when the VM doesn't play along."""
    if not guest.can & lend.CAN_PIECES:
        raise OSError("The helper in the VM is too old for this test. Bring in the present one first.")
    m = guest.monitors[monitor]
    say("Making the film")
    film, why = Film(m.width, m.height), []
    old = guest.loans.pop(monitor, None)        # as in lend.Guest.lend()
    if old:
        old.followed = True
        old.stop()
    loan = guest.loans[monitor] = TestLoan(guest, monitor, film, why.append, old)

    def rest(seconds):
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0:
            if stopped():
                raise Stopped
            if not loan.on:
                raise OSError("The monitor was given back during the test" + (f": {loan.why}" if loan.why else "."))
            time.sleep(min(left, 0.05))
    runs, skipped, watch, cost, cut = [], {}, speed_host.Watch(), None, ""
    try:
        for way in WAYS:
            if reason := can(way, guest):
                skipped[way] = reason
                continue
            for scene, rate, seconds in PARTS + ((TYPED,) if way == "vnc" else ()):
                say(f"{WAYS[way]}: " + {FILM: "a film", MOST: "as many pictures as go through", TYPING: "typing"}[scene])
                film.play(scene, rate)
                loan.part = Part(way, scene, film.count)
                rest(WARM)
                loan.part.start(film.count)
                rest(seconds)
                runs.append(loan.part.end(film.count))
        say("The film with the measuring on and off")
        cost = own_cost(loan, film, rest)
    except OSError as e:                        # the monitor is gone, for example because another window was moved there. What was measured until then is still true, so it is kept
        if not any(r["pictures"] for r in runs):
            raise
        cut = str(e)
    finally:
        watched = watch.end()
        loan.stop()
        loan.over.wait(6)                       # the VM has its monitor back only then
    if not any(r["pictures"] for r in runs):
        raise OSError("The VM did not show a single picture.")
    return {"kind": "virtual-virtman speed test", "version": 1, "when": time.strftime("%F %T"), "computer": computer(), "where": where, "monitor": [m.width, m.height], "driver": m.driver,
            "by_card": loan.times.by_card, "link": "network card", "runs": runs, "skipped": skipped, "watched": watched, "cost": cost, "cut": cut}


def with_host(folder, films, say=lambda _text: None, stopped=lambda: False):
    """The whole test: first memory and disk, then the films. Not at once, because the first one would slow the other down. films(): run() or alone(). folder: on the disk to be tested."""
    host = speed_host.test(folder, say, stopped)
    if stopped():
        raise Stopped
    return {**films(), "host": host}


def own_cost(loan, film, rest):
    """What the measuring itself costs: {"on", "off": seconds of this program's processor time for each picture, "sure": how far the difference between the two can be off by chance (twice its standard error), "every": pictures a second in
    all turns, on and off, "look": seconds that one look at all programs takes, which virtual-virtman does every five seconds for the Debug report}. The exact way, as many pictures as go through."""
    each, rate = {True: [], False: []}, {True: [], False: []}
    film.play(MOST, None)
    loan.part = Part("vnc", MOST, film.count)
    try:
        for on in TURNS:
            loan.measure(on)
            loan.part.counts = on
            rest(0.1)                           # until the pictures of the turn before are through
            a = loan.pictures, time.process_time(), time.monotonic()
            rest(TURN)
            b = loan.pictures, time.process_time(), time.monotonic()
            if b[0] > a[0]:
                each[on].append((b[1] - a[1]) / (b[0] - a[0]))
                rate[on].append((b[0] - a[0]) / (b[2] - a[2]))
    finally:
        loan.measure(True)
    began = time.monotonic()
    flow.waited()
    look = time.monotonic() - began
    if not (each[True] and each[False]):
        return None
    middle = statistics.fmean
    sure = 2 * sum(statistics.variance(v) / len(v) if len(v) > 1 else v[0]**2 for v in each.values()) ** 0.5
    return {"on": middle(each[True]), "off": middle(each[False]), "sure": sure, "every": [middle(rate[True]), middle(rate[False])], "look": look}


def cost_told(cost):
    """That as a sentence."""
    if not cost:
        return ""
    more, on, off = cost["on"] - cost["off"], *cost["every"]
    out = f"The measuring itself: {on:.0f} pictures a second with it and {off:.0f} without. "
    if abs(more) <= cost["sure"]:
        out += f"What it costs is less than the test can tell apart, which is {1000 * cost['sure']:.2f} ms of processor time for each picture."
    elif more < 0:
        out += "The pictures without it took longer, so something else kept this computer busy. Repeat the test."
    else:
        out += f"It costs {1000 * more:.2f} ms of processor time for each picture, give or take {1000 * cost['sure']:.2f}. That is in the times above."
    return out + f" For the Debug report, virtual-virtman also looks at all programs every 5 seconds, which takes {1000 * cost['look']:.1f} ms in the background."


def computer():
    """What matters of this computer, and nothing that tells whose it is."""
    out = {"processor": "unknown", "threads": os.cpu_count(), "memory": 0, "system": os.uname().release}
    try:
        with open("/proc/cpuinfo", encoding="utf-8") as f:
            out["processor"] = next((line.split(":", 1)[1].strip() for line in f if line.startswith("model name")), "unknown")
        out["memory"] = round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30)
    except (OSError, ValueError):
        pass                                    # it is only for the reader
    return out


def keeps_up(run):
    """Whether a film came through without a loss that anyone would see."""
    return run["shown"] >= 0.95 * run["made"]


def advised(result):
    """The way that suits films on this monitor best, or "" when nothing can be said. An exact picture wins as long as it is quick enough, by the same limit as in lend.Loan._late()."""
    films = [r for r in result["runs"] if r["scene"] == FILM and "total" in r]
    good = [r for r in films if keeps_up(r)]
    if not good:
        return max(films, key=lambda r: r["shown"])["way"] if films else ""
    exact = next((r for r in good if r["way"] == "vnc" and r["total"] <= lend.FLUENT), None)
    return (exact or min(good, key=lambda r: r["total"]))["way"]


# What a loss in each step usually comes from. Only the largest one is told
CAUSES = {"take": "The memory of this computer is slow or busy.", "wait": "The VM had not shown the pictures before, so new ones stood in line.",
          "compare": "The processor of this computer is slow or busy, for example with VMs that may use all of its threads.",
          "pack": "Making pictures smaller is work for this computer's processor. An exact way needs none of it.",
          "cross": "The VM's card on the private network, or processors that the VM shares with others. A virtio card is the fastest one.",
          "draw": "The VM's processor or graphics driver."}


def summary(result, reference=None):
    """A few sentences: whether films run, and where the most time is lost."""
    films = {r["way"]: r for r in result["runs"] if r["scene"] == FILM and "total" in r}
    way = advised(result)
    if not way:
        return "Too few pictures came through to say anything."
    r, size = films[way], result["monitor"]
    each = [x for x in lost(r, size, reference) if x[3] is not None]
    step, _here, _best, most, _sure = max(each, key=lambda x: x[3])
    left, all_known = sum(x[3] for x in each), len(each) == len(STEPS)
    out = f"Best for films here: {WAYS[way]}. A picture is drawn after {1000 * r['total']:.1f} ms, and {'' if all_known else 'at least '}{1000 * left:.1f} ms of that are lost against the best case."
    if not keeps_up(r):
        out += f" Films skip: only {r['shown']:.0f} of {r['made']:.0f} pictures a second came through."
    return out + (f" The most, {1000 * most:.1f} ms, goes at \"{STEPS[step]}\". {CAUSES[step]}" if most > 0.0005 else "")


def rows(result, reference=None):
    """[(title, [(step, here, best, lost, how sure)])] of all parts that have times, everything as text in milliseconds. For the page and for text()."""
    ms, out = lambda t: "?" if t is None else f"{1000 * t:.1f}", []
    for r in result["runs"]:
        if r["scene"] == MOST or "total" not in r:
            continue                            # as many as possible stand in line for each other, so only their number says something
        most = next((x["shown"] for x in result["runs"] if (x["way"], x["scene"]) == (r["way"], MOST)), 0)
        title = f"{WAYS[r['way']]}, {'a film' if r['scene'] == FILM else 'typing'} ({r['form']})"
        title += f": {r['shown']:.1f} of {r['made']:.1f} pictures a second shown" + (f", at most {most:.0f}" if r["scene"] == FILM else "") + f", {r['sent'] / 1e6:.2f} MB each, {100 * r['processors']:.0f} % of a thread"
        each = lost(r, result["monitor"], reference)
        lines = [(STEPS[s], ms(here), ms(best), ms(gone), sure) for s, here, best, gone, sure in each]
        known = [b for _s, _h, b, _l, _q in each]
        # Middle times of single steps don't add up to the middle time of all, so this line is noted by itself
        lines.append(("All of it", ms(r["total"]), "?" if None in known else ms(sum(known)), "?" if None in known else ms(sum(x[3] for x in each)), f"95 of 100 within {ms(r['late'])}"))
        out.append((title, lines))
    return out


def about(result):
    c = result["computer"]
    return f"{result['when']}, {c['processor']}, {c['threads']} threads, {c['memory']} GB, Linux {c['system']}. Monitor {result['monitor'][0]} x {result['monitor'][1]} of {result['where']}" + \
        (f", driver {result['driver']}" if result["driver"] else "") + (", drawn by its graphics card" if result["by_card"] else "")


def basis(reference=None):
    """Where the best case comes from. It has to stand beside every table, because nobody has measured it for this program."""
    if reference:
        return f"Best case: measured with this test on {reference['computer']['processor']}, {reference['when']}. Where that has no figure, calculated."
    return "Best case: calculated from published figures of fast computers, and not measured with this program. Memory: Ryzen 9 9950X, 85 GB/s. VM's network card: 30.6 Gbit/s. JPEG: 328 million pixels a second and thread. Disk: Samsung 9100 PRO."


def text(result, reference=None):
    """The whole result to read, or to send to somebody."""
    desk = result.get("desk") or []
    # What GNOME loses comes first: when it hands over too few pictures, the way that is best after it hardly matters
    out = [about(result), *speed_desk.verdict(desk), summary(result, reference), ""]
    if desk:
        out += [f"  {'a film in a window, pictures a second':44}{'drawn':>8}{'arrived':>9}{'shown':>8}", *(f"  {a:44}{b:>8}{c:>9}{d:>8}" for a, b, c, d in speed_desk.rows(desk)), ""]
    elif why := result.get("desk_why"):
        out += [f"Not tested whether GNOME hands over every picture: {why}", ""]
    for title, lines in rows(result, reference):
        out += [title, f"  {'milliseconds':36}{'here':>8}{'best':>8}{'lost':>8}", *(f"  {a:36}{b:>8}{c:>8}{d:>8}  {e}" for a, b, c, d, e in lines), ""]
    out += [f"{WAYS[w]}: not tested. {why}" for w, why in result["skipped"].items()]
    if "watched" in result or "host" in result:
        out += ["", speed_host.text(result.get("host"), result.get("watched"), COPY), ""]
    if told := cost_told(result.get("cost")):
        out += [told, ""]
    return "\n".join([*out, basis(reference), "Not in these times: GNOME drawing the window, and the monitor's own time."])


def save(result):
    """Keep it, and return the file."""
    path = os.path.join(FOLDER, time.strftime("%Y-%m-%d %H.%M.%S") + ".json")
    own_files.write_json(path, result)
    return path


def load(path):
    """A result from a file, which can come from another computer. Raises ValueError when it is none."""
    found = own_files.read_json(path, {})
    try:
        if found["kind"] != "virtual-virtman speed test" or found["version"] != 1 or min(found["monitor"]) < 1:
            raise ValueError
        text(found)                             # uses every part of it
    except (KeyError, TypeError, ValueError, IndexError, AttributeError, ZeroDivisionError) as e:
        raise ValueError("That file is no result of this speed test.") from e
    return found


# ---- without a VM ----

class StandIn:
    """Plays the helper in a VM, as a program of its own, or the two would take turns in one Python. It takes the pictures, unpacks them and copies them once more in place of drawing. libjpeg-turbo
    unpacks here, and stb_image in the real helper, which is slower. And there is no VM and no network card. So the times are what this computer alone needs."""

    def __init__(self, port, w, h):
        self.s = socket.create_connection(("127.0.0.1", port))
        self.s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.size, self.picture, self.glass, self.room = (w, h), np.zeros((h, w), np.uint32), np.zeros((h, w), np.uint32), bytearray(w * h * 4 + 4096)
        self.lz4 = ctypes.CDLL("liblz4.so.1").LZ4_decompress_safe if lend.lz4 else None
        self.pool, self.tools = ThreadPoolExecutor(8), []
        if jpeg.turbo is not None:
            jpeg.turbo.tjInitDecompress.restype = ctypes.c_void_p
            jpeg.turbo.tjDecompress2.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p] + [ctypes.c_int] * 5
            self.tools = [jpeg.turbo.tjInitDecompress() for _ in range(8)]
        knows = lend.CAN_PIECES | (lend.CAN_UNPACK if self.lz4 else 0) | (lend.CAN_JPEG if self.tools else 0)
        self.s.sendall(lend.HELLO)
        self.say(lend.MONITORS, 1, knows, lend.PLACE.pack(0, 0, w, h, 1, b"Imitated"))

    def say(self, kind, a, b, data=b""):
        self.s.sendall(struct.pack("<4I", kind, a, b, len(data)) + data)

    def serve(self):
        while True:
            kind, a, b, size = struct.unpack("<4I", wire.read(self.s, 16, OSError("over")))
            kind &= 255
            if size > len(self.room):
                self.room = bytearray(size)
            data = memoryview(self.room)[:size]
            wire.fill(self.s, data, OSError("over"))
            if kind in (pieces.RECT, pieces.RECT_PACKED, pieces.JPEG):
                self.put(kind, a & 0xffff, a >> 16, b & 0xffff, b >> 16, data)
            elif kind == lend.NOW:
                began = time.monotonic()
                np.copyto(self.glass, self.picture)
                self.say(lend.SHOWN, 1, int((time.monotonic() - began) * 1e6))

    def put(self, kind, x, y, w, h, data):
        if kind == pieces.JPEG:
            return self.jpeg(x, y, w, data)
        if kind == pieces.RECT_PACKED:
            plain = np.empty((h, w), np.uint32)
            at = (ctypes.c_char * len(data)).from_buffer(data)
            if self.lz4(at, ctypes.c_void_p(plain.ctypes.data), len(data), plain.nbytes) != plain.nbytes:
                raise ValueError("a broken picture")
        else:
            plain = np.frombuffer(data, np.uint32).reshape(h, w)
        self.picture[y:y + h, x:x + w] = plain

    def jpeg(self, x, y, w, data):
        """The strips as jpeg.Maker makes them: how many rows each has, how many bytes each has, and then all of them. The end of the sizes is where the rest adds up to the message."""
        sizes, at = [], 4
        rows = struct.unpack_from("<I", data)[0]
        while at + sum(sizes) < len(data):
            sizes.append(struct.unpack_from("<I", data, at)[0])
            at += 4
        jobs, base = [], ctypes.addressof(ctypes.c_char.from_buffer(data))
        for n, size in enumerate(sizes):
            jobs.append((n, at, size))
            at += size

        def strip(job):
            n, start, size = job
            top = y + n * rows
            to = self.picture.ctypes.data + (top * self.size[0] + x) * 4
            high = ctypes.c_int()
            wide, how = ctypes.c_int(), ctypes.c_int()
            jpeg.turbo.tjDecompressHeader2(ctypes.c_void_p(self.tools[n]), ctypes.c_void_p(base + start), ctypes.c_ulong(size), ctypes.byref(wide), ctypes.byref(high), ctypes.byref(how))
            return jpeg.turbo.tjDecompress2(self.tools[n], base + start, size, to, w, self.size[0] * 4, high.value, jpeg.BGRX, jpeg.FAST)
        if any(self.pool.map(strip, jobs)):
            raise ValueError("a broken picture")


def alone(size=(1920, 1080), say=lambda _text: None, stopped=lambda: False):
    """run() with the stand-in. It needs no VM, no desktop and no rights."""
    with socket.create_server(("127.0.0.1", 0)) as s:       # a free port. The usual one belongs to the window, which can be open meanwhile
        port = s.getsockname()[1]
    came = threading.Event()
    lender = lend.Lender("127.0.0.1", came.set, port)
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    end, other = time.monotonic() + 15, None
    try:
        while not (lender.door and lender.door.fileno() >= 0) and time.monotonic() < end:
            time.sleep(0.02)
        other = subprocess.Popen([sys.executable, "-m", "virtmenu.speed", "--stand-in", str(port), *map(str, size)], cwd=here, stderr=subprocess.PIPE)
        while not ((guest := lender.guests.get("127.0.0.1")) and guest.monitors):
            if other.poll() is not None or time.monotonic() > end:
                other.kill()
                raise OSError("The stand-in for the VM did not start: " + (other.stderr.read().decode(errors="replace").strip().splitlines() or ["no reason given"])[-1])
            came.wait(0.05)
        guest.no_rfx = "The stand-in for a VM can't unpack it. A real VM can."
        return run(guest, 0, say, stopped, "an imitated VM")
    finally:
        lender.close()
        if other:
            other.kill()
            other.wait()


HELP = """virtual-virtman-speed: how fast pictures get to a VM's monitor on this computer.

  virtual-virtman-speed                        test this computer with an imitated VM. Takes about 30 seconds
  virtual-virtman-speed --size 3840x2160       the same with a monitor of another size
  virtual-virtman-speed --disk FOLDER          test the disk that this folder is on, for example the one with your VMs. Otherwise your home folder's
  virtual-virtman-speed --watch 60             test nothing, but watch memory, disk and processors for 60 seconds while you play a film
  virtual-virtman-speed --best FILE            use the result of a faster computer as the best case
  virtual-virtman-speed --show FILE            show a result again

A test on a VM's real monitor, and whether GNOME hands over every picture, starts in the window, under Move Programs, Speed test. The result stays on this computer, in """ + FOLDER


def main(args):
    if args[:1] == ["--stand-in"]:
        try:
            StandIn(*map(int, args[1:4])).serve()
        except (OSError, ValueError) as e:
            print(e, file=sys.stderr)
        return 0
    size, reference, old, folder = (1920, 1080), None, None, os.path.expanduser("~")
    try:
        rest = list(args)
        while rest:
            word, value = rest.pop(0), rest.pop(0) if rest else ""
            if word == "--size":
                w, h = map(int, value.lower().split("x"))
                if not (320 <= w <= 16384 and 200 <= h <= 16384):
                    raise ValueError("That size is no monitor.")
                size = w, h
            elif word == "--disk":
                if not os.path.isdir(value):
                    raise ValueError(f"There is no folder {value}.")
                folder = value
            elif word == "--watch":
                watch = speed_host.Watch()
                time.sleep(max(2.0, float(value or 60)))
                print(speed_host.text(None, watch.end(), COPY))
                return 0
            elif word == "--best":
                reference = load(value)
            elif word == "--show":
                old = load(value)
            else:
                print(HELP)
                return 0 if word in ("help", "--help", "-h") else 2
        if old:
            print(text(old, reference))
            return 0
        say = lambda what: print(f"{what} …", file=sys.stderr, flush=True)
        result = with_host(folder, lambda: alone(size, say), say)
        print(text(result, reference))
        print("Kept in", save(result))
    except (OSError, ValueError) as e:
        print(f"The test did not work: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
