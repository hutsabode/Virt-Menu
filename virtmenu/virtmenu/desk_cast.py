"""The picture of this computer's own monitors, the way its desktop offers it to programs: the ScreenCast portal.

On Wayland no program can look at the screen by itself, and that is a good thing. So the desktop asks the person once which monitors virtual-virtman may show. With its answer comes a word that stands
for this permission. virtual-virtman keeps it in its settings, and shows it the next time, so that nobody is asked again. The desktop's own settings can take the permission back.

The pictures come through PipeWire, which GStreamer reads. There is no GTK in this file, so that the pictures can be tested without a window."""
import os
import queue
import secrets
import threading

import gi

from gi.repository import Gio, GLib

from .debug import log

try:
    gi.require_version("Gst", "1.0")
    from gi.repository import Gst
except (ImportError, ValueError):               # the package was put in by force, without what it needs
    Gst = None

NAME, PATH, CAST = "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop", "org.freedesktop.portal.ScreenCast"
MONITORS, POINTER_IN_IT, UNTIL_TAKEN_BACK = 1, 2, 2         # the portal's numbers: whole monitors, the pointer is a part of the picture, and the permission stays
PARTS = {"pipewiresrc": "gstreamer1.0-pipewire", "videorate": "gstreamer1.0-plugins-base", "videoconvert": "gstreamer1.0-plugins-base", "appsink": "gstreamer1.0-plugins-base"}     # and the packages that have them
FASTEST = 30                                    # pictures a second. More would only cost time, because the real thing is right beside it


def missing():
    """The packages that the pictures need and this computer doesn't have, by their names on Ubuntu. virtual-virtman does everything else without them."""
    if Gst is None:
        return ["gir1.2-gstreamer-1.0", *sorted(set(PARTS.values()))]
    Gst.init(None)
    return sorted({package for part, package in PARTS.items() if not Gst.ElementFactory.find(part)})


class Cast:
    """on(what, got) hears: "ready" with {number: (x, y, width, height)}, "picture" with (number, width, height, bytes in a row, bytes), "word" with the text to keep, and "over" with why.
    A picture comes in GStreamer's thread, everything else in the window's."""

    def __init__(self, on, word=""):
        Gst.init(None)                          # without this, the first line of parts ends the whole program. A second time does nothing
        self.on, self.word = on, word
        self.bus, self.session, self.closed, self.watches, self.lines = Gio.bus_get_sync(Gio.BusType.SESSION), None, False, [], []
        self.jobs = None                        # what the thread of _work() has to do, from play() on
        self.me = self.bus.get_unique_name()[1:].replace(".", "_")

    # -- the desktop's question

    def start(self):
        # Without this, the question would come from an unknown program. Desktops from before it existed say no, which is fine
        self.bus.call(NAME, PATH, "org.freedesktop.host.portal.Registry", "Register", GLib.Variant("(sa{sv})", ("virtmenu", {})), None, Gio.DBusCallFlags.NONE, -1, None, lambda *_: self.closed or self._ask(
            "CreateSession", "", (), {"session_handle_token": GLib.Variant("s", self._token())}, self._created))
        return self

    @staticmethod
    def _token():
        return "virtmenu" + secrets.token_hex(6)

    def _ask(self, method, kinds, args, options, then):
        """A call whose answer comes later, as a signal. then: called with the results after a yes."""
        token = self._token()

        def answered(_bus, _sender, _path, _interface, _signal, values):
            self.bus.signal_unsubscribe(watch)
            code, results = values.unpack()
            if self.closed:
                return
            if code:
                self._over("You said no to the desktop's question, so there is no picture. Connect again asks once more." if code == 1 else "The desktop ended its question.")
            else:
                then(results)
        watch = self.bus.signal_subscribe(NAME, "org.freedesktop.portal.Request", "Response", f"{PATH}/request/{self.me}/{token}", None, Gio.DBusSignalFlags.NONE, answered)

        def sent(bus, result):
            try:
                bus.call_finish(result)
            except GLib.Error as e:
                self._over(f"This desktop can't show its screen to programs: {e.message}")
        self.bus.call(NAME, PATH, CAST, method, GLib.Variant(f"({kinds}a{{sv}})", (*args, {"handle_token": GLib.Variant("s", token), **options})), None, Gio.DBusCallFlags.NONE, -1, None, sent)

    def _created(self, results):
        self.session = results["session_handle"]
        self.watches.append(self.bus.signal_subscribe(NAME, "org.freedesktop.portal.Session", "Closed", self.session, None, Gio.DBusSignalFlags.NONE, lambda *_: self._over("The desktop ended it.")))
        options = {"types": GLib.Variant("u", MONITORS), "multiple": GLib.Variant("b", True), "cursor_mode": GLib.Variant("u", POINTER_IN_IT), "persist_mode": GLib.Variant("u", UNTIL_TAKEN_BACK)}
        if self.word:
            options["restore_token"] = GLib.Variant("s", self.word)
        self._ask("SelectSources", "o", (self.session,), options, lambda _r: self._ask("Start", "os", (self.session, ""), {}, self._started))

    def _started(self, results):
        self.on("word", results.get("restore_token", ""))       # a new one each time, and the old one is worth nothing any more
        streams = results.get("streams", [])
        self.play([(node, about.get("position", (0, 0)), about.get("size", (0, 0))) for node, about in streams])

    def _remote(self):
        """The number of an open file that leads to these pictures in PipeWire, or -1 for the way that every program has. Every start of a line gets a new one, because the connection
        behind it ends with the line. Called in the thread of _work()."""
        if not self.session:
            return -1
        answer, fds = self.bus.call_with_unix_fd_list_sync(NAME, PATH, CAST, "OpenPipeWireRemote", GLib.Variant("(oa{sv})", (self.session, {})), None, Gio.DBusCallFlags.NONE, 5000, None, None)
        return fds.get(answer.unpack()[0])

    # -- the pictures

    def play(self, streams):
        """streams: [(number in PipeWire, (x, y), (width, height))]."""
        places = {n: (*at, *size) for n, (_node, at, size) in enumerate(streams)}
        log.info("This computer's picture: %s", "; ".join(f"screen {n + 1}, {w} x {h} at {x}, {y}" for n, (x, y, w, h) in places.items()) or "no monitor")
        for n, (node, _at, _size) in enumerate(streams):
            line = Gst.parse_launch(f"pipewiresrc name=in path={node} do-timestamp=true keepalive-time=1000 ! videorate drop-only=true max-rate={FASTEST} ! "
                                    "videoconvert ! video/x-raw,format=BGRx ! appsink name=out emit-signals=true max-buffers=1 drop=true sync=false")
            line.get_by_name("out").connect("new-sample", self._picture, n)
            bus = line.get_bus()
            bus.add_signal_watch()
            bus.connect("message::error", lambda _b, m: self._over(f"The picture stopped: {m.parse_error()[0].message}"))
            self.lines.append(line)
        self.jobs = queue.SimpleQueue()
        threading.Thread(target=self._work, args=(self.jobs,), daemon=True).start()
        self.on("ready", places)

    @staticmethod
    def _work(jobs):
        """Starts and stops the lines, one after another, in a thread of its own. A start waits up to 30 seconds when PipeWire doesn't answer, and the window must not stand still for that."""
        while job := jobs.get():
            job()

    def show(self, numbers):
        """Only these screens send their pictures now. The others are let go, and cost nothing. They are not just halted: a halted line waits for the next picture before it goes on, and on a
        monitor where nothing moves, there is none. A new connection gets one at once."""
        lines, numbers = self.lines, set(numbers)

        def switch():
            for n, line in enumerate(lines):
                if self.closed:                 # while this waited for its turn. close() has put the end of the lines behind it
                    return
                runs = line.get_by_name("in").get_property("fd") >= 0 or line.get_state(0)[1] != Gst.State.NULL
                if n in numbers and not runs:
                    try:
                        line.get_by_name("in").set_property("fd", self._remote())
                    except GLib.Error as e:
                        GLib.idle_add(self._over, f"The desktop doesn't hand over the picture: {e.message}")
                        return
                    line.set_state(Gst.State.PLAYING)
                elif runs and n not in numbers:
                    self._halt(line)
        if self.jobs:
            self.jobs.put(switch)

    @staticmethod
    def _halt(line):
        """The end of a line, and of its open file. pipewiresrc closes only the copy that it made for itself."""
        line.set_state(Gst.State.NULL)
        source = line.get_by_name("in")
        fd = source.get_property("fd")
        source.set_property("fd", -1)
        if fd >= 0:
            os.close(fd)

    def _picture(self, sink, n):
        sample = sink.emit("pull-sample")
        if sample and not self.closed:
            how, data = sample.get_caps().get_structure(0), sample.get_buffer()
            ok, there = data.map(Gst.MapFlags.READ)
            if ok:
                w, h = how.get_value("width"), how.get_value("height")
                self.on("picture", (n, w, h, len(there.data) // h, bytes(there.data)))
                data.unmap(there)
        return Gst.FlowReturn.OK

    def _over(self, why):
        if not self.closed:
            log.info("This computer's picture ended: %s", why)
            self.close()
            self.on("over", why)

    def close(self):
        self.closed = True
        for watch in self.watches:
            self.bus.signal_unsubscribe(watch)
        self.watches = []
        lines, self.lines = self.lines, []
        for line in lines:
            line.get_bus().remove_signal_watch()

        def stop():
            for line in lines:
                self._halt(line)
        if self.jobs:                           # a start may still use them, so they end after it
            self.jobs.put(stop)
            self.jobs.put(None)
            self.jobs = None
        else:
            stop()
        if self.session:
            self.bus.call(NAME, self.session, "org.freedesktop.portal.Session", "Close", None, None, Gio.DBusCallFlags.NONE, -1, None, None)
            self.session = None
