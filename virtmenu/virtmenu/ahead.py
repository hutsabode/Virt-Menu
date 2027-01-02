"""Loads the parts of virtual-virtman just ahead of their use, so that they take no memory before and nobody waits for them.

The program has more than 230 files. All of them together with what they need take about 45 MB, and a person who only looks at a VM's screen needs half of that.

    install()       from here on, a file is only noted when another one asks for it, and read when something in it is used for the first time. This is Python's own LazyLoader.
                    Without install(), as in the tests and in the small programs beside the window, everything loads at once as usual.
    Ahead           reads the files that the open page can need next, one by one, while the window has nothing to do.

A file that was read stays. Python can't give the memory of a module with classes for GTK back: dropping and reading 105 of them again took 8 MB more each time."""
import importlib
import importlib.machinery
import importlib.util
import sys
import threading

from gi.repository import GLib

from .debug import log

PACKAGE = __package__ + "."
# These do something for others as soon as they are read, for example a name for XML or a function hung into core.py. So they are never put off
AT_ONCE = "app", "core", "debug", "details", "firmware", "gpu", "image_files", "media", "notes", "ui"
# Two large libraries take 50 and 80 milliseconds, long enough to see it. A thread fetches them, so that the window goes on meanwhile
NUMBERS, DRAWING = "numpy", "OpenGL.GL"
WITH_NUMBERS = "drag", "lend", "patchwire", "pieces", "speed", "speed_host"
WAIT = 700                                      # milliseconds that a page is open before anything is read ahead. Whoever only passes through needs nothing of it


class _Finder:
    """Python asks this first where a module is. It answers for this program's own files only."""

    @staticmethod
    def find_spec(name, path, _target=None):
        if name.startswith(PACKAGE) and name[len(PACKAGE):] not in AT_ONCE:
            spec = importlib.machinery.PathFinder.find_spec(name, path)
            if spec and spec.loader:
                spec.loader = importlib.util.LazyLoader(spec.loader)
            return spec
        return None


def install():
    """Only for the window, and before it loads app.py."""
    if _Finder not in sys.meta_path:
        sys.meta_path.insert(0, _Finder)


def rests(module):
    """Whether this module was only noted so far. type() doesn't wake it, as any look at what is in it would."""
    return type(module) is importlib.util._LazyModule


def was_read(name):
    """Whether this file of the program was read, by its name without ".py"."""
    module = sys.modules.get(PACKAGE + name)
    return module is not None and not rests(module)


def named_in(module):
    """[the resting modules that this one uses]."""
    return [m for m in vars(module).values() if rests(m)]


def wake(module):
    """Read it now."""
    module.__dict__                             # noqa: B018, any look does it


class Ahead:
    """Reads what the open page can need next."""

    def __init__(self, busy):
        """busy: a function that says whether this computer is showing something that must not falter, as a film on a VM's monitor. Then nothing is read ahead. It is read when it is used."""
        self.busy, self.waiting, self.timer, self.fetched = busy, [], 0, set()

    def page(self, module):
        """A page opened, and this is the name of the module that made it."""
        if self.timer:
            GLib.source_remove(self.timer)
        self.waiting = named_in(sys.modules[module]) if module in sys.modules and not rests(sys.modules[module]) else []
        self.timer = GLib.timeout_add(WAIT, self._begin) if self.waiting else 0

    def _begin(self):
        self.timer = GLib.idle_add(self._step, priority=GLib.PRIORITY_LOW)     # after everything else that the window has to do
        return False

    def _step(self):
        """One file, which takes up to 5 milliseconds. Then the window has its turn."""
        if self.busy() or not self.waiting:
            self.timer = 0
            return False
        module = self.waiting.pop(0)
        if rests(module):
            name = object.__getattribute__(module, "__name__")[len(PACKAGE):]
            if name in WITH_NUMBERS and NUMBERS not in sys.modules:
                self.library(NUMBERS)           # that file itself waits until it is used, or the window would wait for the library here
                return True
            try:
                wake(module)
            except Exception:                   # it comes again when the file is used, and there it is told to the person
                log.exception("Reading %s ahead", name)
        return True

    def library(self, name):
        """Fetch a large library in a thread. Returns at once."""
        if name in self.fetched or name in sys.modules or self.busy():
            return
        self.fetched.add(name)

        def fetch():
            try:
                importlib.import_module(name)
            except ImportError as e:            # who needs it says so
                log.info("Reading %s ahead: %s", name, e)
        threading.Thread(target=fetch, daemon=True, name=f"ahead {name}").start()
