"""Live peak meters for the boxes of the sound graph. No GTK here. This is meters.py of Patchwire 2.2.0, with threads in the place of Qt's processes.

For each node that has audio we can tap, a tiny `parec` captures at a low sample rate (the same trick pavucontrol uses), and the peak per channel is kept.
Sinks are measured on their monitor, sources directly, app streams through `--monitor-stream`.

Versions 1.96 to 1.98 of virtual-virtman listened in another way, with blocks of 171 ms, for waveforms on the cables. On the person's computer all sound then played too fast
for as long as the window was open. Patchwire's way is known to work there, so the options of parec are exactly Patchwire's. Don't change them without a test on a real sound card.
"""
import atexit
import os
import selectors
import shutil
import subprocess
import threading
import time


RATE = 2000                                     # Hz; enough for a peak meter, negligible work
DECAY = 0.82                                    # per refresh tick
TICK = 50                                       # thousandths of a second between two of them
CLIENT = "Patchwire meter"                      # the same name, so that Patchwire's graph and ours both leave out the meters of either


def command(node, f):
    """The parec that listens to a node, or None when it has no meter. f: what sound_graph.fact() says about it."""
    kind = f["class"]
    if kind.startswith("Stream/Output/Audio"):
        where = [f"--monitor-stream={f['serial']}"]
    elif kind.startswith("Audio/Sink"):
        where = [f"--device={f['name']}.monitor"]
    elif kind.startswith("Audio/Source") and not f["name"].startswith("bluez_input"):
        # Listening to a Bluetooth headset's microphone would switch the headset to its telephone sound, so that one has no meter. Patchwire doesn't look at this
        where = [f"--device={f['name']}"]
    else:
        return None
    return ["parec", "--raw", "--format=float32le", f"--rate={RATE}", f"--channels={count(f)}", "--latency-msec=40", f"--client-name={CLIENT}", "--property=node.dont-reconnect=true",
            "--property=stream.dont-remix=true", "--property=media.role=Production",
            *([] if kind.startswith("Audio/Source") else ["--property=node.passive=true"]),         # don't keep outputs awake just to meter
            *where]


def count(f):
    return max(1, min(f["channels"] or 2, 8))


class Meter:
    def __init__(self, node, f):
        self.cmd = command(node, f)
        global numpy                            # only now, and in the thread that makes the meters: it takes 7 MB and 50 milliseconds, and the sound graph is seldom open
        import numpy
        self.channels = count(f)
        self.peaks = [0.0] * self.channels
        self.rest = b""
        self.born = time.monotonic()
        self.proc = subprocess.Popen(self.cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
        os.set_blocking(self.proc.stdout.fileno(), False)

    def take(self, data):
        data = self.rest + data
        usable = len(data) - len(data) % (4 * self.channels)
        self.rest = data[usable:]
        if usable:
            top = numpy.abs(numpy.frombuffer(data[:usable], "<f4").reshape(-1, self.channels)).max(0)
            self.peaks = [min(max(p, float(t)), 1.0) for p, t in zip(self.peaks, top, strict=True)]

    def stop(self):
        self.proc.kill()
        self.proc.wait()


class Meters:
    """Keeps one Meter per eligible node. follow() is called with every new look at PipeWire, stop() when nobody sees the graph."""

    def __init__(self):
        self.meters = {}                        # node -> Meter
        self.lock = threading.Lock()            # follow() and stop() come from threads
        self.reader = None
        atexit.register(self.stop)

    def follow(self, facts, nodes):
        """Listen to these nodes and to no others. facts: World.facts. nodes: those that the graph shows with an output."""
        with self.lock:
            want = {n: facts[n] for n in nodes if n in facts and command(n, facts[n])} if shutil.which("parec") else {}
            for n in [n for n, m in self.meters.items() if n not in want or m.cmd != command(n, want[n])]:
                self.meters.pop(n).stop()
            now = time.monotonic()
            for n, f in want.items():
                m = self.meters.get(n)
                if m is not None and m.proc.poll() is not None and now - m.born > 3:
                    self.meters.pop(n).stop()   # the tap died (the node was not ready yet): retry
                if n not in self.meters:
                    self.meters[n] = Meter(n, f)
            if self.meters and (self.reader is None or not self.reader.is_alive()):
                self.reader = threading.Thread(target=self.read, daemon=True)
                self.reader.start()

    def read(self):
        """Take what all of them send, in one thread, so that no pipe ever gets full. It ends with the last meter."""
        while meters := list(self.meters.values()):
            with selectors.DefaultSelector() as sel:
                for m in meters:
                    try:
                        sel.register(m.proc.stdout, selectors.EVENT_READ, m)
                    except (ValueError, OSError, KeyError):     # it was ended just now
                        pass
                until = time.monotonic() + 0.5  # then look whether there are others
                while time.monotonic() < until and sel.get_map():
                    for k, _what in sel.select(0.2):
                        try:
                            data = os.read(k.fd, 65536)
                        except BlockingIOError:
                            continue
                        except OSError:
                            data = b""
                        if data:
                            k.data.take(data)
                        else:
                            sel.unregister(k.fileobj)
                if not sel.get_map():
                    time.sleep(0.2)

    def tick(self):
        """The peaks of all nodes now, {node: [one for each channel]}. After that they fall a little, until something louder comes."""
        out = {}
        for n, m in list(self.meters.items()):
            out[n] = list(m.peaks)
            m.peaks = [p * DECAY if p > 0.0005 else 0.0 for p in m.peaks]
        return out

    def stop(self):
        with self.lock:
            while self.meters:
                self.meters.popitem()[1].stop()
