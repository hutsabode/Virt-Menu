"""Lets the few threads that carry pictures go before other work of this computer.

A film leaves 41 ms for each picture, and carrying one takes a few of them. That only works out when the thread gets a processor at once. With VMs that are given every processor, a thread waits
in line like everybody else, and the film skips though nothing is slow. RealtimeKit, which PipeWire uses for sound as well, may give single threads of a signed-in person a better place in line. This asks
for a moderate one: before the VMs' processors, but behind the sound, and not the kind of priority with which a mistake here could stop the computer."""
import threading

from .debug import log

NICE = -10                                      # -20 goes first, 19 last, 0 is usual. RealtimeKit gives at most -15
_told = set()                                   # what the log has said, once is enough


def _ask(thread, what):
    """In a thread of its own, because the first call can take a while and a picture doesn't wait for it."""
    try:
        from gi.repository import Gio, GLib
        Gio.bus_get_sync(Gio.BusType.SYSTEM).call_sync("org.freedesktop.RealtimeKit1", "/org/freedesktop/RealtimeKit1", "org.freedesktop.RealtimeKit1", "MakeThreadHighPriority",
                                                       GLib.Variant("(ti)", (thread, NICE)), None, Gio.DBusCallFlags.NONE, 5000, None)
        said = "goes before other work now"
    except Exception as e:                      # not there, or it refuses. Then all is as it was without this file
        said = f"waits in line like all others: {e}"
    if what not in _told:
        _told.add(what)
        log.info("Lending: %s %s", what, said)


def hurry(what):
    """Give the calling thread a better place in line. what: its name for the log. It comes back at once and never fails."""
    threading.Thread(target=_ask, args=(threading.get_native_id(), what), daemon=True, name="lend haste").start()
