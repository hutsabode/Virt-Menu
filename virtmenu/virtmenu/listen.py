"""Listens to what a VM plays, for a few seconds, and counts how often it breaks off.

PipeWire's own counter of errors (pw-top) stays at 0 when a VM's sound crackles, because QEMU fills the gaps with silence in time. So the sound itself has
to be looked at. This happens only when the person asks for it, by pressing Listen or testing the sound. The recording lies in the person's own folder in memory and is deleted at once.
"""
import os
import re
import signal
import subprocess
import tempfile
import time
import wave
from array import array

from .core import HostError
from .sound_graph import objects_in

# The name of our recorder in PipeWire. The process number is added to it, so that two windows can listen at once.
NODE = "virtmenu-listen"
RATE = 48000                                    # what PipeWire runs at by default, so nothing is converted, which could blur a break
GAP = 16                                        # that many samples of nothing in a row, a third of a millisecond. Music does not do that
LOUD = 200                                      # of 32767: below this it counts as quiet
FAULTY = 0.3                                    # breaks in a second. One in 5 seconds can be the music itself. The real fault made 88 a second
LONGEST = 100                                   # seconds that listen_until() goes on for at most, whatever happens in the VM


def pw(*args, timeout=10):
    """Run one of PipeWire's tools and return what it says. The time limit keeps a hanging PipeWire from hanging this program."""
    try:
        return subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=timeout, stdin=subprocess.DEVNULL).stdout
    except (OSError, subprocess.TimeoutExpired) as e:
        raise HostError(f"PipeWire could not be asked: {e}") from e


def objects():
    """Everything PipeWire knows now: programs, streams, their ports. Empty when the answer cannot be read."""
    try:
        return list(objects_in(pw("pw-dump")).values())
    except ValueError:
        return []


def props(o):
    """The properties of an object. Some objects have none, or null, so both cases give an empty dict."""
    return (o.get("info") or {}).get("props") or {}


def owner(client):
    """The name of the VM whose QEMU is this client of PipeWire, or ""."""
    try:
        with open(f"/proc/{int(props(client).get('pipewire.sec.pid') or 0)}/cmdline", "rb") as f:
            words = f.read().decode(errors="replace").split("\0")
    except (OSError, ValueError):
        return ""
    for i, w in enumerate(words[:-1]):
        if w == "-name":
            # libvirt writes "guest=NAME,debug-threads=on", and a comma that belongs to the name is doubled
            m = re.match(r"(?:guest=)?((?:[^,]|,,)*)", words[i + 1])
            return m[1].replace(",,", ",")
    return ""


def stream(found, name):
    """The node that a VM plays through, or None. found: objects()."""
    # The stream itself only carries a name that the person may have changed. The process behind it is certain, so go by that.
    clients = {o["id"]: o for o in found if o.get("type", "").endswith(":Client")}
    for o in found:
        p = props(o)
        if p.get("media.class") == "Stream/Output/Audio" and p.get("client.id") in clients and owner(clients[p["client.id"]]) == name:
            return o["id"]
    return None


def ports(found, node, way):
    """The ids of a node's ports, "input" or "output", in the order left, right."""
    mine = [o for o in found if o.get("type", "").endswith(":Port") and props(o).get("node.id") == node and o["info"].get("direction") == way]
    return [o["id"] for o in sorted(mine, key=lambda o: props(o).get("port.id", 0))]


def breaks(samples, channels=2, loud=LOUD):
    """(breaks in a second, seconds with sound). A break is silence that begins and ends in the middle of sound. loud: below this it counts as quiet."""
    frames = len(samples) // channels
    loudest = [0] * (frames // 480 + 1)         # in every hundredth of a second
    runs, since = [], None
    for i in range(frames):
        at = i * channels
        v = max(abs(samples[at + c]) for c in range(channels))
        if v:
            if v > loudest[i // 480]:
                loudest[i // 480] = v
            if since is not None:               # sound again: was the silence before it long enough to count?
                if i - since >= GAP:
                    runs.append((since, i))
                since = None
        elif since is None:
            since = i
    # A pause between two songs, or the start and end of the recording, is not a fault. So only silence with sound on both sides counts.
    sounding = sum(v > loud for v in loudest)
    count = 0
    for a, b in runs:
        before, after = loudest[max(0, a // 480 - 1):a // 480 + 1], loudest[b // 480:b // 480 + 2]
        if a and b < frames and b - a < RATE // 4 and max(before) > loud and max(after) > loud:      # a pause in music is longer
            count += 1
    seconds = sounding / 100
    return (round(count / seconds, 1) if seconds else 0.0), seconds


def listen(name, seconds=5):
    """What a VM plays now: (breaks in a second, seconds with sound)."""
    vm = stream(objects(), name)
    if vm is None:
        raise HostError(f"PipeWire has no sound of {name} now. The VM has to run with its sound set to PipeWire, and play something.")
    return breaks(record(vm, lambda: time.sleep(seconds)))


def listen_until(name, over):
    """What a VM plays until the event over is set. For the test sound, see sound_test.py. Returns None if the VM never appeared in PipeWire, otherwise
    {"rate": breaks in a second, "seconds": with sound, "sides": (left was heard, right was heard), "level": the VM's volume here}."""
    # QEMU may show up in PipeWire only when the VM opens its sound card, which can be after the sound has begun. So look for it again and again
    vm = stream(objects(), name)
    while vm is None and not over.wait(0.1):
        vm = stream(objects(), name)
    if vm is None:
        return None

    def wait():
        over.wait(LONGEST)
        time.sleep(0.7)                         # what the VM played last is still on its way
    samples = record(vm, wait)
    from .sound_test import volume              # here, because that file needs this one
    # What is recorded gets quieter with the VM's volume, and a volume of 25% leaves less than LOUD of the test sound. It is known to be even, so go by its own
    # loudest place. Below 8 the numbers are so coarse that a quiet wave looks like silence
    peak = max(map(abs, samples), default=0)
    loud = max(8, peak // 20)
    rate, seconds = breaks(samples, loud=loud)
    # One sample in ten is enough to tell whether a side has sound at all
    return {"rate": rate, "seconds": seconds, "sides": tuple(max(map(abs, samples[c::20]), default=0) > loud for c in (0, 1)), "level": volume(vm)}


def record(vm, wait):
    """The samples of what a node of PipeWire plays, left and right in turn, for as long as the function wait takes."""
    fd, path = tempfile.mkstemp(".wav", NODE, os.environ.get("XDG_RUNTIME_DIR") or None)
    os.close(fd)
    rec = None
    try:
        # it is connected to nothing by itself, so a microphone can never get into it
        rec = subprocess.Popen(["pw-record", "--target", "0", "-P", f"{{ node.name={NODE}-{os.getpid()} }}", "--rate", str(RATE), "--channels", "2", "--format", "s16", path],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        # The recorder needs a moment to appear in PipeWire, and can be connected only then
        end, into = time.monotonic() + 5, []
        while not into and time.monotonic() < end and rec.poll() is None:
            time.sleep(0.1)
            found = objects()
            into = next((ports(found, o["id"], "input") for o in found if props(o).get("node.name") == f"{NODE}-{os.getpid()}"), [])
        out = ports(found, vm, "output")
        if not into or not out:
            raise HostError("PipeWire did not let virtual-virtman listen to the VM.")
        # A VM with one channel is recorded on both sides
        for i, port in enumerate(into):
            pw("pw-link", str(out[min(i, len(out) - 1)]), str(port))
        wait()
        # SIGINT lets pw-record finish the file properly. After a kill, its header would say that it is empty
        rec.send_signal(signal.SIGINT)
        rec.wait(5)
        with wave.open(path) as w:
            samples = array("h", w.readframes(w.getnframes()))
    except (OSError, EOFError, wave.Error, subprocess.TimeoutExpired) as e:
        raise HostError(f"The sound could not be looked at: {e}") from e
    finally:
        if rec and rec.poll() is None:
            rec.kill()
            rec.wait()
        os.unlink(path)
    return samples


def told(result):
    """The result in words, and whether something is wrong."""
    rate, seconds = result
    if seconds < 1:                             # silence has no breaks, and must not pass for good sound
        return "The VM played almost nothing, so nothing can be said. Play music in it, then listen again.", False
    if rate < FAULTY:
        return f"The sound was whole for {seconds:.0f} seconds. If it still sounds bad to you, the cause is after PipeWire or inside the VM.", False
    return f"The sound broke off {rate:g} times a second. That is what you hear as crackling or rattling, and it happens before the sound reaches your speakers.", True
