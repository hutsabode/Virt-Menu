"""How fluently pictures get to a VM's monitor, in steps of a few seconds, for the Debug report.

The times of single steps are in lend.Times. They don't say whether a film skipped: with two pictures under way, each can take 60 ms and the film still be fluent. So this counts what there was to
show, what was sent and what the VM has shown. It also asks Linux how long threads were ready to run but had to wait for a free processor. When the VMs are given every processor of this computer,
that is where the time goes, and no other number shows it.

Everything is kept for the last minutes, because the report is usually made when the film is over."""
import collections
import glob
import threading
import time

STEP = 5                                        # seconds in one line of the report
LATE = 4000                                     # microseconds after its time, from which on a picture counts as late: a quarter of a turn at 60 turns a second
NEWEST = 240                                    # pictures whose turns are kept, ten seconds of a film
KEPT = 60                                       # lines for each monitor

WATCHED = ("virtual-virtman", "the VMs", "the desktop")


def waited():
    """{which of WATCHED: (seconds that its threads ran, seconds that they waited for a processor, how many threads)}, all since they began. {} where the kernel doesn't count this."""
    out = {}
    pids = {"self": WATCHED[0]}
    for path in glob.glob("/proc/[0-9]*/comm"):
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                name = f.read().strip()
        except OSError:
            continue                            # it has just ended
        if name.startswith("qemu-system") or name.startswith("qemu-kvm"):
            pids[path.split("/")[2]] = WATCHED[1]
        elif name == "gnome-shell":
            pids[path.split("/")[2]] = WATCHED[2]
    for pid, who in pids.items():
        for path in glob.glob(f"/proc/{pid}/task/*/schedstat"):
            try:
                with open(path, encoding="ascii") as f:
                    ran, wait = (int(n) / 1e9 for n in f.read().split()[:2])
            except (OSError, ValueError):
                continue
            a, b, n = out.get(who, (0, 0, 0))
            out[who] = a + ran, b + wait, n + 1
    return out


class Waits:
    """waited() for all monitors together, looked up at most once in each step. Going through all processes takes some milliseconds, which would be a skip in a film. So a thread of its own does
    it, and a line of the report has what was found for the step before."""
    turn, at, last, text = threading.Lock(), 0.0, {}, ""

    @classmethod
    def now(cls):
        if time.monotonic() - cls.at >= STEP * 0.9 and cls.turn.acquire(blocking=False):
            threading.Thread(target=cls._look, daemon=True, name="lend waits").start()
        return cls.text

    @classmethod
    def _look(cls):
        try:
            t, new = time.monotonic(), waited()
            seconds = t - cls.at
            # A thread that ended or began in between changes the sums, so what comes out below zero is left out
            told = [(who, (new[who][0] - cls.last[who][0]) / seconds, (new[who][1] - cls.last[who][1]) / seconds) for who in WATCHED if who in new and who in cls.last]
            cls.text = ", ".join(f"{who} {ran:.1f}/{wait:.2f}" for who, ran, wait in told if ran >= 0 and wait >= 0) if seconds < 4 * STEP else ""
            cls.at, cls.last = t, new
        finally:
            cls.turn.release()


class Flow:
    """The counts for one monitor. Its loan's thread calls made() and sent(), and the thread that hears the VM calls shown()."""

    def __init__(self):
        self.lines, self.began, self.number = collections.deque(maxlen=KEPT), time.monotonic(), None
        self.turns = collections.deque(maxlen=NEWEST)      # for how many turns of the VM's monitor each of the newest pictures was to be seen
        self._new()

    def _new(self):
        self.count, self.films, self.bytes, self.drawn, self.alike, self.gaps = [0, 0, 0], 0, 0, [], 0, []
        self.replaced, self.late, self.even = 0, 0, 0

    def made(self, number):
        """The source has this picture now, by its own count. It may have had others since the last call that nobody saw."""
        if self.number is not None and 0 < number - self.number < 1000:
            self.count[0] += number - self.number
        self.number = number
        now = time.monotonic()
        if now - self.began >= STEP:
            self._line(now)

    def same(self):
        """This picture looks like the one before, so there was nothing to send. It isn't lost."""
        self.alike += 1

    def sent(self, size, film):
        self.count[1] += 1
        self.films += film
        self.bytes += size

    def shown(self, seconds):
        self.count[2] += 1
        self.drawn.append(seconds)

    def appeared(self, now):
        """The VM has just put something on its monitor. The time since the last time is what the eye sees: a film whose pictures all arrive still jerks when they come at uneven distances."""
        if self.last:
            self.gaps.append(now - self.last)
        self.last = now

    last = 0.0

    def held(self, pictures, late, turns):
        """What the helper says of a film's picture: how many came before one of them was drawn, by how many microseconds it was late, and for how many turns of the monitor the one before was to be
        seen. This only counts. Looking closer at each picture, or writing it down at once, would take time from the film that it is about."""
        self.replaced += pictures - 1
        self.late += late > LATE
        self.even += 1
        self.turns.append(turns)

    def uneven(self):
        """By how many milliseconds the distances between pictures differ from the usual one. Nine of ten differ by less than this."""
        if len(self.gaps) < 10:
            return 0.0
        usual = sorted(self.gaps)[len(self.gaps) // 2]
        return 1000 * sorted(abs(g - usual) for g in self.gaps)[len(self.gaps) * 9 // 10]

    def _line(self, now):
        long, waits = now - self.began, Waits.now()
        made, sent, shown = (n / long for n in self.count)
        if made >= 1:                           # a still screen says nothing
            times = sorted(self.drawn)
            self.lines.append(f"{time.strftime('%T')}  {made:5.1f} {sent:5.1f} {shown:5.1f} {max(0, made - shown - self.alike / long):5.1f} {self.bytes / long / 1e6:7.1f}  "
                              f"{1000 * times[len(times) // 2] if times else 0:6.1f} {self.uneven():6.1f}  {'film ' if self.films * 2 > self.count[1] else 'exact'}  {waits}"
                              + (f"; of {self.even} timed ones {self.late} late, {self.replaced} replaced by the next" if self.even else ""))
        self.began = now
        self._new()

    def text(self):
        if not self.lines:
            return ""
        stays = "".join(str(min(t, 9)) if t else "-" for t in self.turns)
        end = [f"  The newest pictures of a film were to be seen for so many turns of the VM's monitor (24 pictures a second and 60 turns: 3 and 2 by turns; -: not known): {stays}"] if stays else []
        return "\n".join(["  In steps of a few seconds, each second: pictures made, sent, shown, lost; MB sent; ms until drawn; ms uneven; how most went; processors used/waited for",
                          *("    " + x for x in list(self.lines)), *end])
