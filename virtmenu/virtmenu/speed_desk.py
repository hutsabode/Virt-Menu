"""The part of the speed test that goes through GNOME: does the desktop hand over every picture of a film for a VM's monitor?

speed.py makes its pictures itself, so it begins after GNOME. It can't see pictures that GNOME never hands over, and nothing after that point can bring them back. So here a real window plays a film on a
monitor of a VM that is a part of this computer's desktop, as with Move Programs, and the pictures are counted at three places:

    drawn       by the window, as a player does it. It counts its own drawing
    arrived     GNOME gave them to virtual-virtman (desk_more.Extra)
    shown       the VM said that they are on its monitor

It is done with one VM's monitor in the desktop, and again with all of them, because one more monitor can change how GNOME hands over pictures for the others.

    Player      the window with the film, in a program of its own
    count()     one measurement
    run()       all of them
    verdict()   what it means
"""
import mmap
import os
import struct
import subprocess
import sys
import time

RATE = 24                                       # pictures a second, as in a film
WARM, LONG = 2.0, 5.0                           # seconds until the counting begins, and how long it lasts
PATIENCE = 12                                   # seconds until a monitor or the window has to be there
ENOUGH = 0.9                                    # share of the pictures that has to arrive. A little is always lost at the two ends of the counting
TITLE = "virtual-virtman speed test film"       # by which the window is found among all others


class Player:
    """The window with the film. In a program of its own, so that it draws like any other program, and virtual-virtman's own window can't hold it up."""

    def __init__(self):
        # It counts in memory that both programs share. A message for each picture would wake this program up each time, and the counting would change what is counted
        self.memory = os.memfd_create("speed-test")
        os.truncate(self.memory, mmap.PAGESIZE)
        self.shared = mmap.mmap(self.memory, mmap.PAGESIZE)
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.process = subprocess.Popen([sys.executable, "-m", "virtmenu.speed_desk", "--film", str(self.memory)], cwd=here, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, pass_fds=(self.memory,))

    @property
    def drawn(self):
        """How many pictures the window has drawn."""
        return struct.unpack_from("<Q", self.shared)[0]

    def put(self, name):
        """Bring the window to this monitor of the desktop, in its whole size, and return whether it is there."""
        from . import programs
        end = time.monotonic() + PATIENCE
        while time.monotonic() < end and self.process.poll() is None:
            windows, screens = programs.look()
            mine = next((w for w in windows if w.title == TITLE), None)
            if mine and name in screens:
                if programs.screen_of(mine.at, screens) == name and mine.at[2] >= 0.9 * screens[name][2]:
                    return True
                programs.place(mine.id, screens[name])
            time.sleep(0.3)
        return False

    def close(self):
        self.process.kill()
        self.process.wait()
        self.shared.close()
        os.close(self.memory)


def count(player, loan, monitors, rest):
    """Count for LONG seconds. loan: the lend.Loan of the monitor with the film. monitors: how many monitors of VMs are in the desktop now. rest(seconds): waits, and raises when the test was stopped."""
    rest(WARM)
    now = lambda: (player.drawn, loan.source.count, loan.pictures, time.monotonic())
    a = now()
    rest(LONG)
    b = now()
    drawn, arrived, shown = ((b[i] - a[i]) / (b[3] - a[3]) for i in range(3))
    return {"monitors": monitors, "drawn": drawn, "arrived": arrived, "shown": shown}


def run(take, others, rest, say=lambda _text: None):
    """[count()] with the first monitor alone and then with all. take(key): makes this VM's monitor a part of the desktop and returns (its loan, how many are in the desktop now). None as key: the one to be
    tested. It raises OSError when that doesn't work. others: the keys of the others. Raises OSError when nothing could be counted."""
    say("Through the desktop: a film in a window")
    loan, monitors = take(None)
    end = time.monotonic() + PATIENCE
    while not (loan.source and getattr(loan.source, "name", None)):
        if not loan.on or time.monotonic() > end:
            raise OSError(loan.why or "The VM's monitor did not become a part of the desktop.")
        rest(0.1)
    player, out = Player(), []
    try:
        if not player.put(loan.source.name):
            raise OSError("The window with the film did not get to the VM's monitor.")
        out.append(count(player, loan, monitors, rest))
        more = monitors
        for key in others:
            try:
                more = max(more, take(key)[1])
            except OSError:
                continue                        # the VM has just ended, or the person said no. The rest counts all the same
        if more > monitors:
            say("Through the desktop, with the monitors of all VMs")
            rest(WARM)                          # GNOME puts all monitors into a new order first
            if player.put(loan.source.name):
                out.append(count(player, loan, more, rest))
        return out
    finally:
        player.close()


def verdict(counts):
    """What the counts mean, as sentences. counts: what count() returned, in the order of the measurements."""
    out = []
    for c in counts:
        many = "one VM's monitor" if c["monitors"] == 1 else f"{c['monitors']} monitors of VMs"
        if c["drawn"] < 0.5 * RATE:
            out.append(f"With {many} in the desktop, the film window itself drew only {c['drawn']:.0f} of {RATE} pictures a second, so this says nothing about what came after it.")
        elif c["arrived"] < ENOUGH * c["drawn"]:
            out.append(f"With {many} in the desktop, GNOME hands over only {c['arrived']:.0f} of {c['drawn']:.0f} pictures a second. The rest is lost on this computer before anything is sent, so no other way "
                       "of sending, network card or disk helps against it.")
        elif c["shown"] < ENOUGH * c["drawn"]:
            out.append(f"With {many} in the desktop, all pictures arrive from GNOME, but the VM shows only {c['shown']:.0f} of {c['drawn']:.0f} a second. They are lost on the way to it or in it.")
    whole = [c for c in counts if c["arrived"] >= ENOUGH * c["drawn"] > 0]
    if out and whole and max(c["monitors"] for c in counts) > whole[0]["monitors"]:
        out.append(f"With {whole[0]['monitors']} it is complete. Until this is solved, films run better when only their own VM's monitor is in the desktop.")
    return out


def rows(counts):
    """For the table: [(what, drawn, arrived, shown)] as text."""
    return [(f"{c['monitors']} monitor{'s' if c['monitors'] > 1 else ''} of VMs in the desktop", *(f"{c[k]:.1f}" for k in ("drawn", "arrived", "shown"))) for c in counts]


def film(memory):
    """The window. memory: the number of the open memory where it counts. It draws grain, because a still area would not count as a new picture everywhere."""
    import gi
    gi.require_version("Gtk", "3.0")
    import cairo
    from gi.repository import GLib, Gtk
    shared = mmap.mmap(memory, mmap.PAGESIZE)
    noise = [os.urandom(256 * 256 * 4) for _ in range(5)]
    tiles = [cairo.SurfacePattern(cairo.ImageSurface.create_for_data(bytearray(n), cairo.FORMAT_RGB24, 256, 256)) for n in noise]
    for t in tiles:
        t.set_extend(cairo.EXTEND_REPEAT)
    window, area, state = Gtk.Window(title=TITLE, decorated=False, default_width=640, default_height=360), Gtk.DrawingArea(), {"due": 0, "drawn": 0}

    def draw(_w, cr):
        cr.set_source(tiles[state["due"] % len(tiles)])
        cr.paint()
        if state["due"] != state["drawn"]:      # drawn again without a new picture, such as after a move, doesn't count
            state["drawn"] = state["due"]
            state["count"] = state.get("count", 0) + 1
            struct.pack_into("<Q", shared, 0, state["count"])

    def turn():
        state["due"] += 1
        area.queue_draw()
        return True
    area.connect("draw", draw)
    window.add(area)
    window.connect("destroy", Gtk.main_quit)
    window.show_all()
    GLib.timeout_add(round(1000 / RATE), turn)
    Gtk.main()


if __name__ == "__main__" and sys.argv[1:2] == ["--film"]:
    film(int(sys.argv[2]))
