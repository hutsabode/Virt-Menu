"""The desktop forgot to answer a drawing, and the window stood still for good. See redraw.py."""
import os
import subprocess
import sys

from virtmenu import redraw


def test_a_window_that_draws_is_left_alone():
    clock = redraw.Clock()
    assert [clock.look(i, i / 2) for i in range(1, 50)] == [None] * 49


def test_a_quiet_window_is_asked_only_once():
    clock, beats, asked = redraw.Clock(5), 5, 0
    for i in range(1, 100):
        what = clock.look(beats, i / 2)
        assert what != "help"
        if what == "ask":
            asked += 1
            beats += 1
    assert asked == 1


def test_a_window_without_an_answer_gets_help_and_more_and_more_seldom():
    clock = redraw.Clock(5)
    helped = [i / 2 for i in range(1, 240) if clock.look(5, i / 2) == "help"]
    assert helped[0] <= 2.5 and 9 < len(helped) < 16, helped


# A desktop that promises to answer each drawing and never does, and a window of the program in it. Both run in a process of their own, because the promise holds for all of an X server.
# It counts how often a label was really drawn that changes all the time
SILENT = """
import sys, gi
gi.require_version("Gtk", "3.0"); gi.require_version("Gdk", "3.0"); gi.require_version("GdkX11", "3.0")
from gi.repository import Gdk, GdkX11, GLib, Gtk
import ctypes
x = ctypes.CDLL("libX11.so.6")
x.XOpenDisplay.restype = ctypes.c_void_p; x.XInternAtom.restype = x.XDefaultRootWindow.restype = x.XCreateSimpleWindow.restype = ctypes.c_ulong
x.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]; x.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
x.XCreateSimpleWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong] + [ctypes.c_int] * 2 + [ctypes.c_uint] * 3 + [ctypes.c_ulong] * 2
x.XChangeProperty.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_int]
x.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
d = x.XOpenDisplay(None); root = x.XDefaultRootWindow(d); mine = x.XCreateSimpleWindow(d, root, 0, 0, 1, 1, 0, 0, 0)
def put(win, name, kind, values):
    x.XChangeProperty(d, win, x.XInternAtom(d, name, 0), kind, 32, 0, (ctypes.c_ulong * len(values))(*values), len(values))
for win in (root, mine):
    put(win, b"_NET_SUPPORTING_WM_CHECK", 33, [mine])
put(root, b"_NET_SUPPORTED", 4, [x.XInternAtom(d, n, 0) for n in (b"_NET_WM_FRAME_DRAWN", b"_NET_WM_SYNC_REQUEST")])
x.XSync(d, 0)
from virtmenu import redraw
w = Gtk.Window(title="VV"); l = Gtk.Label(); w.add(l); w.show_all()
n, drawn = [0], [0]
def text(): n[0] += 1; l.set_text(str(n[0])); return True
size = [None]
def draw(*_): drawn[0] += 1; size[0] = w.get_size()
l.connect("draw", draw)
GLib.timeout_add(50, text)
def go(ms): GLib.timeout_add(ms, Gtk.main_quit); Gtk.main()
go(1500); before = drawn[0]
if sys.argv[1] != "none": redraw.Watch()
value = 0
if sys.argv[1] == "resize":
    # The way a desktop does it: it asks for an answer under a number, gives the window its new size, and shows it once the window's counter has reached that number
    class Event(ctypes.Structure):
        _fields_ = [("type", ctypes.c_int), ("serial", ctypes.c_ulong), ("sent", ctypes.c_int), ("display", ctypes.c_void_p), ("window", ctypes.c_ulong), ("kind", ctypes.c_ulong), ("format", ctypes.c_int), ("data", ctypes.c_long * 5), ("room", ctypes.c_long * 24)]
    x.XSendEvent.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_long, ctypes.c_void_p]
    x.XResizeWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_uint, ctypes.c_uint]
    xid = w.get_window().get_xid()
    for i, wide in enumerate((500, 333, 640)):
        value = 1000 + 20 * i
        e = Event(type=33, window=xid, kind=x.XInternAtom(d, b"WM_PROTOCOLS", 0), format=32); e.data[:] = [x.XInternAtom(d, b"_NET_WM_SYNC_REQUEST", 0), 0, value, 0, 1]
        x.XSendEvent(d, xid, 0, 0, ctypes.byref(e)); x.XResizeWindow(d, xid, wide, 400); x.XSync(d, 0)
        go(50)
go(7500)
def counter():
    # How far the window says it has drawn. The second counter is the one for desktops like GNOME.
    ext = ctypes.CDLL("libXext.so.6"); ext.XSyncQueryCounter.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p]
    kind, form, n_items, rest, at = ctypes.c_ulong(), ctypes.c_int(), ctypes.c_ulong(), ctypes.c_ulong(), ctypes.POINTER(ctypes.c_ulong)()
    x.XGetWindowProperty.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_long, ctypes.c_long, ctypes.c_int, ctypes.c_ulong] + [ctypes.c_void_p] * 5
    x.XGetWindowProperty(d, w.get_window().get_xid(), x.XInternAtom(d, b"_NET_WM_SYNC_REQUEST_COUNTER", 0), 0, 2, 0, 6, *map(ctypes.byref, (kind, form, n_items, rest, at)))
    a, b = ctypes.c_int(), ctypes.c_int(); ext.XSyncInitialize.argtypes = [ctypes.c_void_p] * 3; ext.XSyncInitialize(d, ctypes.byref(a), ctypes.byref(b))
    out = (ctypes.c_uint * 2)(); ext.XSyncQueryCounter(d, at[1], out); return out[1] if sys.byteorder == "little" else out[0]
print(before, drawn[0] - before, *(size[0] or (0, 0)), counter(), value)
"""


def drawings(tmp_path, how):
    script = tmp_path / "silent.py"
    script.write_text(SILENT)
    r = subprocess.run(["xvfb-run", "-a", sys.executable, str(script), how], capture_output=True, text=True, timeout=60, env={**os.environ, "PYTHONPATH": os.getcwd(), "GDK_BACKEND": "x11"})
    assert r.returncode == 0, r.stderr
    return [int(x) for x in r.stdout.splitlines()[-1].split()]      # the log comes before it


def test_the_window_draws_again_when_the_desktop_never_answers(tmp_path):
    before, after, *_ = drawings(tmp_path, "none")
    assert before <= 2 and after == 0, "without help GTK waits for good. If not, this desktop does not show the fault"
    before, after, *_ = drawings(tmp_path, "watch")
    assert before <= 2 and after >= 2


def test_a_resize_while_the_desktop_owes_an_answer_ends_well(tmp_path):
    """The window takes the last size, and tells the desktop so. Otherwise the desktop would go on waiting for it in its turn."""
    _before, after, wide, high, counter, asked = drawings(tmp_path, "resize")
    assert after >= 1 and (wide, high) == (640, 400) and counter >= asked, (after, wide, high, counter, asked)


def test_a_click_is_in_the_log_once(caplog):
    """With how often the window was drawn: the same number with the next click means that nobody saw what the first one did."""
    from gi.repository import Gdk, GLib, Gtk
    watch = redraw.Watch()
    w, b = Gtk.Window(title="VV"), Gtk.Button(label="x")
    w.add(b)
    w.show_all()
    try:
        GLib.timeout_add(700, Gtk.main_quit)
        Gtk.main()
        e = Gdk.Event.new(Gdk.EventType.BUTTON_PRESS)
        e.window, e.button.button, e.button.time = b.get_event_window(), 1, 1
        e.set_device(Gdk.Display.get_default().get_default_seat().get_pointer())
        while grabbed := Gtk.grab_get_current():        # a window of an earlier test can hold all clicks
            grabbed.grab_remove()
        with caplog.at_level("DEBUG"):
            Gtk.main_do_event(e)
            Gtk.main_do_event(e)
        said = [r.getMessage() for r in caplog.records if "A click" in r.getMessage()]
        assert len(said) == 1 and "'VV'" in said[0] and "for Button on the page None" in said[0] and "Drawing beats so far" in said[0], said
        assert watch.clocks[w].helped == 0
    finally:
        w.destroy()
