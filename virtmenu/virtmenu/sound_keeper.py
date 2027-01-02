"""Keeps the cables of the sound graph in place: a small program in the person's session, started as the service virtmenu-sound. It needs no window.

It listens to PipeWire, compares it with the person's rules (sound_graph.py) after every change, and does the steps that are missing. So a VM that starts
at night goes to the headset by itself, and a headset that comes back gets its sound again. It also runs patchwire.py, which finds the computers that share
their speakers and microphones, and shares those of this one if the person wants that.

The window tells it nothing directly. It writes the rules to a file, and this program looks at the file's time four times a second. What the window wants
to know about other computers is in another small file, see status_file().
"""
import fcntl
import hashlib
import json
import logging
import os
import signal
import subprocess
import sys
import threading
import time

from . import __version__, distro, gpu, listen, sound_graph, sound_tools

LOG = logging.getLogger("virtmenu.sound")
UNIT = "virtmenu-sound.service"
PORT = 47800                                    # patchwire.PORT, which can't be asked without loading numpy. "virtmenu-gpu sound-port" opens it, too
AGAIN = 1.0                                     # seconds until a step that didn't show an effect is tried again
SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)
SILENT = {                                      # our two silent devices. The low priorities keep them from ever becoming the usual device
    sound_graph.PARK: "media.class=Audio/Sink",
    sound_graph.PARK_IN: "media.class=Audio/Source/Virtual"}


def runtime(name):
    return os.path.join(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}", name)


def status_file():
    """Where the window reads what this program knows: {"peers": …, "guests": …, "error": …, "log": […], "busy": …}."""
    return runtime("virtmenu-sound.json")


def status():
    """The same, for the window. {} when this program doesn't run."""
    try:
        with open(status_file(), encoding="utf-8") as f:
            got = json.load(f)
        os.kill(int(got["pid"]), 0)
        return got
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def handover_file():
    """What the program of before an update tells the one after it, see Keeper.renew(). It is there only for that moment."""
    return runtime("virtmenu-sound.handover")


def sharing_code():
    """A mark of the program that shares devices. After an update that didn't change it, the running one stays, and so do the devices of other computers."""
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "patchwire.py"), "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return ""


class Adopted:
    """A program that was started before this one was renewed. It is still a child of this process, but Python doesn't know it any more.
    It has what is used here of subprocess.Popen."""

    def __init__(self, pid, stdin=None, stdout=None):
        self.pid, self.returncode, self.lock = pid, None, threading.Lock()      # two threads may ask for the same program
        self.stdin = None if stdin is None else os.fdopen(stdin, "w", encoding="utf-8")
        self.stdout = None if stdout is None else os.fdopen(stdout, encoding="utf-8", errors="replace")

    def poll(self):
        with self.lock:
            if self.returncode is None:
                try:
                    pid, status = os.waitpid(self.pid, os.WNOHANG)
                    if pid:
                        self.returncode = os.waitstatus_to_exitcode(status)
                except ChildProcessError:       # it isn't ours, or has ended long ago
                    self.returncode = 0
            return self.returncode

    def wait(self, timeout=None):
        until = None if timeout is None else time.monotonic() + timeout
        while self.poll() is None:
            if until is not None and time.monotonic() > until:
                raise subprocess.TimeoutExpired(str(self.pid), timeout)
            time.sleep(0.02)
        return self.returncode

    def signal(self, what):
        if self.poll() is None:                 # never a number that belongs to another program by now
            os.kill(self.pid, what)

    def terminate(self):
        self.signal(signal.SIGTERM)

    def kill(self):
        self.signal(signal.SIGKILL)


def other_patchwire(mine=None):
    """Whether Patchwire itself is open and shares devices already. Both would use the same port and show every device twice, so this one steps back."""
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            if int(pid) != mine and os.stat(f"/proc/{pid}").st_uid == os.getuid():
                with open(f"/proc/{pid}/cmdline", "rb") as f:
                    if b"patchwire.peers" in f.read().split(b"\0"):
                        return True
        except OSError:
            pass                                # it just ended
    return False


def filter_text(name, channels):
    """The settings of a small PipeWire program that takes sound in, delays it, and gives it out with a volume."""
    each = range(channels)
    where = "[ " + " ".join(f"AUX{i}" for i in each) + " ]"
    common = f"node.autoconnect = false state.restore-props = false state.restore-target = false audio.position = {where} node.description = \"virtual-virtman cable\""
    delays = " ".join(f'{{ type = builtin label = delay name = d{i} config = {{ "max-delay" = {sound_graph.LATEST / 1000 + 0.1} }} control = {{ "Delay (s)" = 0.0 }} }}' for i in each)
    return f"""context.properties = {{ log.level = 0 }}
context.spa-libs = {{ audio.convert.* = audioconvert/libspa-audioconvert support.* = support/libspa-support }}
context.modules = [
  {{ name = libpipewire-module-rt flags = [ ifexists nofail ] }}
  {{ name = libpipewire-module-protocol-native }}
  {{ name = libpipewire-module-client-node }}
  {{ name = libpipewire-module-adapter }}
  {{ name = libpipewire-module-filter-chain args = {{
      filter.graph = {{
        nodes = [ {delays} ]
        inputs = [ {" ".join(f'"d{i}:In"' for i in each)} ]
        outputs = [ {" ".join(f'"d{i}:Out"' for i in each)} ]
      }}
      capture.props = {{ node.name = "{name}.in" media.class = Stream/Input/Audio node.passive = true {common} }}
      playback.props = {{ node.name = "{name}.out" media.class = Stream/Output/Audio {common} }}
  }} }}
]
"""


class Keeper:
    """One for each session."""

    def __init__(self):
        self.objects, self.lock = {}, threading.Lock()
        self.changed = threading.Event()        # PipeWire or the rules changed
        self.over = threading.Event()
        self.rules, self.rules_time = sound_graph.load(), None
        self.before = None                      # the cables that were wanted at the last look. None: this program has just started
        self.done = {}                          # step -> when it was last done, so that it isn't repeated before it can show
        self.loops = {}                         # name -> the running filter of a cable with a volume or delay
        self.delays = {}                        # number of a filter -> the delay that it was told last
        self.owners = {}                        # number of a client -> the VM behind it, because looking it up reads a file each time
        self.made = {}                          # name of what the person added -> {"proc": its program, "shape": what it depends on, "tries": …, "at": when it was started}
        self.dump = self.peers = None
        self.told = {"peers": [], "guests": [], "error": "", "log": [], "busy": False, "made": {}}
        self.again = threading.Event()          # virtual-virtman was updated: go on with the new program, see renew()
        self.sharing = sharing_code()           # of the patchwire.py that runs, or will run

    # -- an update -------------------------------------------------------

    def renew(self):
        """Go on as the program that an update has brought, with everything left in place.

        Ending this program and starting it again gives all sound back to WirePlumber and takes it away again a moment later. Each cable, filter and device of another
        computer then vanishes for about half a second, and WirePlumber complains about links whose ends are gone. So this process turns into the new program instead (exec):
        it keeps its number, systemd notices nothing, and its small programs go on as its children. A file tells the new program which ones they are."""
        if self.dump and self.dump.poll() is None:
            self.end(self.dump)                 # the new program reads PipeWire from the beginning
        peers = None
        if self.peers and self.peers.poll() is None:
            pipes = [self.peers.stdin.fileno(), self.peers.stdout.fileno()]
            for fd in pipes:
                os.set_inheritable(fd, True)
            peers = {"pid": self.peers.pid, "pipes": pipes, "code": self.sharing}
        with open(handover_file(), "w", encoding="utf-8") as f:
            json.dump({"pid": os.getpid(), "told": self.told, "peers": peers, "delays": list(self.delays.items()),
                       "before": None if self.before is None else [[*k, sorted(v)] for k, v in self.before.items()],
                       "loops": {n: p.pid for n, p in self.loops.items()},
                       "made": {n: {"pid": m["proc"].pid, "shape": m["shape"], "tries": m["tries"]} for n, m in self.made.items()}}, f)
        # A signal that comes before the new program listens would end it, and its filters with it. So signals wait until then, see main()
        signal.pthread_sigmask(signal.SIG_BLOCK, SIGNALS)
        LOG.info("virtual-virtman was updated. The sound graph goes on with the new version")
        sys.stdout.flush()
        os.execv(sys.executable, sys.orig_argv)

    def take_over(self):
        """After renew(), in the new program: know again what runs already. Anything odd in the file only means a start from nothing, as at a sign-in."""
        try:
            with open(handover_file(), encoding="utf-8") as f:
                got = json.load(f)
            os.unlink(handover_file())
            if got["pid"] != os.getpid():       # left by one that was killed
                return
            self.loops = {n: Adopted(pid) for n, pid in got["loops"].items()}
            self.made = {n: {**m, "proc": Adopted(m.pop("pid")), "at": time.monotonic()} for n, m in got["made"].items()}
            self.delays = dict(got["delays"])
            self.before = None if got["before"] is None else {(a, b): set(map(tuple, v)) for a, b, v in got["before"]}
            self.told.update(got["told"])
            if got["peers"]:
                self.peers = Adopted(got["peers"]["pid"], *got["peers"]["pipes"])
                for fd in got["peers"]["pipes"]:
                    os.set_inheritable(fd, False)
                if got["peers"]["code"] != self.sharing:        # the update changed the sharing itself, so that part has to start anew
                    self.peers.terminate()
        except FileNotFoundError:
            pass                                # the usual start
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            LOG.warning("What ran before the update can't be taken over: %r", e)

    # -- PipeWire --------------------------------------------------------

    def run(self, *cmd):
        """One of PipeWire's tools. What goes wrong is only noted, because the next look sees the result anyway."""
        try:
            got = subprocess.run(cmd, capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL, check=False)
        except (OSError, subprocess.TimeoutExpired) as e:
            LOG.warning("%s: %s", cmd[0], e)
            return
        if got.returncode:
            LOG.debug("%s: %s", " ".join(cmd), got.stderr.strip()[-200:])

    def follow(self):
        """Read PipeWire's changes for as long as this program runs. When PipeWire starts again, everything is new."""
        while not self.over.is_set():
            try:
                self.dump = subprocess.Popen(["pw-dump", "--monitor", "--no-colors"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, text=True, errors="replace")
            except OSError as e:
                LOG.error("PipeWire can't be followed: %s", e)
                self.over.wait(10)
                continue
            lines = []
            for line in self.dump.stdout:
                lines.append(line)
                if line.rstrip("\n") == "]":    # each change is a list of its own, whose last bracket stands alone at the beginning of a line
                    try:
                        change = json.loads("".join(lines))
                    except ValueError:
                        change = []
                    lines = []
                    self.take(change)
            self.dump.wait()
            with self.lock:
                self.objects.clear()
            self.owners.clear()
            self.before = None
            self.over.wait(1)

    def take(self, change):
        """Bring what is known up to date with one change that PipeWire tells.

        Where a stream belongs is told in a list of settings, and pw-dump doesn't say which of them was removed: it only gives an empty list. A stream that was
        handed back would then count as held for good, and stay silent the next time. So that list is read anew whenever it changes, which is seldom."""
        fresh = {}
        for n in {o.get("id") for o in change if "metadata" in o and o.get("id") in self.objects}:
            try:
                fresh.update({k: v for k, v in sound_graph.dump(only=n).items() if k == n and "metadata" in v})
            except (OSError, subprocess.TimeoutExpired) as e:
                LOG.debug("The settings %s can't be read: %s", n, e)        # then the change alone has to do
        with self.lock:
            sound_graph.merge(self.objects, change)
            self.objects.update(fresh)
        self.changed.set()

    def vm_of(self, client):
        """The VM behind a client. The numbers are used again after a while, so the process number belongs to the key."""
        at = (client["id"], sound_graph.props(client).get("pipewire.sec.pid"))
        if at not in self.owners:
            self.owners[at] = listen.owner(client)
        return self.owners[at]

    def world(self):
        with self.lock:
            return sound_graph.read_world(dict(self.objects), self.vm_of)

    # -- the work --------------------------------------------------------

    def busy(self):
        """Whether the person decides about anything. If not, PipeWire is left exactly as it is, without our silent devices."""
        return bool(self.rules["held"] or self.rules["cables"] or self.rules["all_to"])

    def look(self):
        """Do what is missing. Returns whether something was done, so that the caller looks again soon."""
        waits = self.keep_made()
        world = self.world()
        if not world.boxes:
            return waits
        if self.busy():
            for name, kind in SILENT.items():
                if name not in world.serials and self.once(("silent", name)):
                    self.run("pw-cli", "create-node", "adapter", "{ factory.name=support.null-audio-sink node.name=%s node.description=\"virtual-virtman: nothing\" %s object.linger=true "
                             "audio.position=[FL FR] priority.session=-3000 priority.driver=1 node.passive=true }" % (name, kind))
        want = sound_graph.wanted(world, self.rules)
        before = self.before
        if before is None:
            # After a start of this program, cables of a box that is held can only be left over from the last time
            held = set(self.rules["held"])
            before = {k: v for k, v in world.cables().items() if f"out:{k[0]}" in held or f"in:{k[1]}" in held}
        # A sleeping filter doesn't show its delay, so it is remembered here that it was told already
        steps = [s for s in sound_graph.plan(world, self.rules, before) if not (s[0] == "delay" and not s[4] and self.delays.get(s[1]) == s[3]) and self.once(s)]
        # What was wanted stays remembered until its links are really gone
        there = world.cables()
        self.before = {k: {*map(tuple, want.get(k, ()))} | {*map(tuple, before.get(k, ()))} & {*map(tuple, there.get(k, ()))} for k in {*want, *before} if k in want or k in there}
        for s in steps:
            self.do(world, s)
        return bool(steps) or waits

    def keep_made(self):
        """Run what the person added, one program each, and end what they removed or changed. Returns whether one has to be looked after again soon.

        A program that ends by itself is started again, each time after a longer wait: its plugin may be gone, and trying it all day would only cost work."""
        want = {}
        for e in sound_tools.known(self.rules["made"]):
            try:
                want[e["name"]] = (e, sound_tools.shape(e))
            except (KeyError, TypeError, ValueError, AttributeError) as x:
                self.trouble(e["name"], f"Its settings can't be read: {x!r}")
        for name in [n for n, m in self.made.items() if n not in want or m["shape"] != want[n][1]]:
            self.end(self.made.pop(name)["proc"])
            for ending in (".conf", ".said"):
                try:
                    os.unlink(runtime(name + ending))
                except OSError:
                    pass
        for name in set(self.told["made"]) - set(want):
            self.trouble(name, "")
        now, waits = time.monotonic(), False
        for name, (entry, shape) in want.items():
            m = self.made.get(name)
            if m and m["proc"].poll() is None:
                if now - m["at"] > 5 and (m["tries"] or name in self.told["made"]):
                    m["tries"] = 0
                    self.trouble(name, "")
                waits = waits or bool(m["tries"])
                continue
            tries = m["tries"] + 1 if m else 0
            waits = True
            if m:
                with open(runtime(name + ".said"), encoding="utf-8", errors="replace") as f:
                    said = f.readline()         # such as "[E][15:51:42.3] filter-graph | [ filter-graph.c: 2384 impl_init()] can't load graph: No such file or directory"
                    said = sound_graph.clean(said.rpartition("()] ")[2])
                self.trouble(name, said or "Its program ended by itself.")
                if now - m["at"] < min(2 ** m["tries"], 60):
                    continue
            path = runtime(name + ".conf")
            with open(path, "w", encoding="utf-8") as f:
                f.write(sound_tools.text(entry))
            with open(runtime(name + ".said"), "w", encoding="utf-8") as f:
                self.made[name] = {"proc": subprocess.Popen(["setpriv", "--pdeathsig", "TERM", *sound_tools.command(entry, path)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=f), "shape": shape, "tries": tries, "at": now}
            LOG.info("Started %s", name)
        return waits

    def trouble(self, name, words):
        """Tell the window why something that was added doesn't run, or with "" that it does again."""
        if words != self.told["made"].get(name, ""):
            self.told["made"].pop(name, None)
            if words:
                LOG.warning("%s: %s", name, words)
                self.told["made"][name] = words
            self.tell()

    def once(self, step):
        """Whether a step may be done now, and not again before PipeWire had time to show it."""
        now = time.monotonic()
        self.done = {k: t for k, t in self.done.items() if now - t < AGAIN}
        if step in self.done:
            return False
        self.done[step] = now
        return True

    def do(self, world, step):
        what, *a = step
        LOG.debug("%s", step)
        if what == "park":
            # WirePlumber remembers the serial number's name for this program, so the next time its sound doesn't even begin on the usual device
            self.run("pw-metadata", str(a[0]), "target.object", world.serials[a[1]], "Spa:Id")
        elif what == "free":
            self.run("pw-metadata", "-d", str(a[0]), "target.object")
        elif what == "link":
            self.run("pw-link", str(a[0]), str(a[1]))
        elif what == "cut":
            self.run("pw-link", "-d", str(a[0]))
        elif what == "volume":
            self.run("wpctl", "set-volume", str(a[0]), f"{a[1]:.3f}")
        elif what == "delay":
            self.delays[a[0]] = a[2]
            self.run("pw-cli", "set-param", str(a[0]), "Props", "{ params = [ " + " ".join(f'"d{i}:Delay (s)" {a[2] / 1000:.3f}' for i in range(a[1])) + " ] }")
        elif what == "loop":
            self.start_loop(*a)
        elif what == "unloop":
            self.end_loop(a[0], world)

    def start_loop(self, name, channels):
        """A cable with a volume and a delay of its own: a filter that connects nothing by itself, and for which nobody remembers a volume or a place."""
        old = self.loops.pop(name, None)
        if old:
            self.end(old)
        path = runtime(name + ".conf")          # the name has only letters that are safe in a path, see sound_graph.loop_name()
        with open(path, "w", encoding="utf-8") as f:
            f.write(filter_text(name, channels))
        # setpriv has the system end the filter when this program is killed, because "pipewire" would go on running without a use
        self.delays.clear()                     # PipeWire gives the numbers of old filters to new ones
        self.loops[name] = subprocess.Popen(["setpriv", "--pdeathsig", "TERM", "pipewire", "-c", path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def end_loop(self, name, world):
        if name in self.loops:
            self.end(self.loops.pop(name))
            try:
                os.unlink(runtime(name + ".conf"))
            except OSError:
                pass
        elif (node := (world.loops.get(name) or {}).get("node")) is not None:
            self.run("pw-cli", "destroy", str(node))       # left over from a keeper that was killed a moment ago

    @staticmethod
    def end(proc):
        proc.terminate()
        try:
            proc.wait(2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()

    def give_back(self):
        """This program ends: WirePlumber connects everything again as usual, so that nothing stays silent without us."""
        for proc in (*self.loops.values(), *(m["proc"] for m in self.made.values())):
            self.end(proc)
        world = self.world()
        for node, target in world.targets.items():
            if target in world.serials.values():
                self.run("pw-metadata", "-d", str(node), "target.object")
        ours = sound_graph.wanted(world, self.rules)
        for (p, q), n in world.links.items():
            a, b = world.port_of.get(p, ("",))[0], world.port_of.get(q, ("",))[0]
            if (a, b) in ours:
                self.run("pw-link", "-d", str(n))
        for name in world.serials:
            self.run("pw-cli", "destroy", name)

    # -- other computers -------------------------------------------------

    def share(self):
        """Run patchwire.py, and pass on what it says about other computers."""
        taken = self.peers is not None
        while not self.over.is_set():
            self.told["busy"] = other_patchwire()
            if self.told["busy"]:
                if taken:
                    self.peers.terminate()
                    taken = False
                self.told.update(peers=[], guests=[], error="")
                self.tell()
                self.over.wait(5)
                continue
            root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            if not taken:                       # otherwise it ran before the update already, see take_over()
                self.peers = subprocess.Popen([sys.executable, "-I", "-c", "import sys; sys.path.insert(0, sys.argv.pop(1)); from virtmenu.patchwire import main; main()", root],
                                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, errors="replace")
            taken = False
            watch = threading.Thread(target=self.step_back, args=(self.peers,), daemon=True)
            watch.start()
            for line in self.peers.stdout:
                try:
                    got = json.loads(line)
                except ValueError:
                    continue
                for text in got.pop("log", ()):
                    LOG.info("%s", text)
                    self.told["log"] = [*self.told["log"], time.strftime("%H:%M:%S  ") + sound_graph.clean(text)][-60:]
                self.told.update({k: got[k] for k in ("peers", "guests", "error") if k in got})
                self.tell()
            self.peers.wait()
            self.told.update(peers=[], guests=[])
            self.tell()
            self.over.wait(3)

    def step_back(self, proc):
        """End our sharing when the person opens Patchwire itself."""
        while proc.poll() is None and not self.over.wait(4):
            if other_patchwire():
                proc.terminate()

    def tell(self):
        """Write the status for the window, in one step. It names other computers of the home, so only this account may read it."""
        path = status_file()
        try:
            fd = os.open(path + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"pid": os.getpid(), "version": __version__, "renews": True, **self.told}, f)
            os.replace(path + ".new", path)
        except OSError as e:
            LOG.warning("The status could not be written: %s", e)

    # -- the program -----------------------------------------------------

    def watch_files(self):
        """Notice when the window has written new rules, or virtual-virtman or Patchwire new settings for sharing."""
        from . import patchwire

        def stamp(path):
            try:
                return os.stat(path).st_mtime_ns
            except OSError:
                return 0
        last = stamp(patchwire.FILE)
        while not self.over.wait(0.25):
            now = stamp(sound_graph.rules_file())
            if now != self.rules_time:
                self.rules, self.rules_time = sound_graph.load(), now
                self.changed.set()
            if (now := stamp(patchwire.FILE)) != last:
                last = now
                try:
                    if self.peers and self.peers.poll() is None:
                        self.peers.stdin.write("reload\n")
                        self.peers.stdin.flush()
                except OSError:
                    pass                        # it is starting again and reads the new settings then

    @staticmethod
    def write_end(told, what=b"."):
        try:
            os.write(told, what)
        except BlockingIOError:
            pass

    def main(self):
        # A signal can interrupt this thread anywhere, also while it holds the lock inside one of the events. Setting them right there would then wait for that
        # lock forever, systemd would kill the program, and nobody would give the sound back. So the signal only writes into a pipe, and a thread does the rest
        ended, told = os.pipe()
        os.set_blocking(told, False)            # a full pipe says enough already
        for s in (signal.SIGTERM, signal.SIGINT):
            signal.signal(s, lambda *_: self.write_end(told))
        signal.signal(signal.SIGHUP, lambda *_: self.write_end(told, b"+"))     # the window asks for this after an update, see start()

        def wait():
            while os.read(ended, 1) == b"+":
                self.again.set()
                self.changed.set()
            self.over.set()
            self.changed.set()
        threading.Thread(target=wait, daemon=True).start()
        self.take_over()
        signal.pthread_sigmask(signal.SIG_UNBLOCK, SIGNALS)     # renew() had them wait
        failed = 0
        self.tell()
        for fn in (self.follow, self.share, self.watch_files):
            threading.Thread(target=fn, daemon=True).start()
        soon = False
        while not self.over.is_set():
            # After a step, look again even if PipeWire says nothing, because a step can fail without a sign
            self.changed.wait(AGAIN + 0.1 if soon else None)
            time.sleep(0.03)                    # changes come in groups
            self.changed.clear()
            if self.over.is_set():
                break
            if self.again.is_set():
                self.again.clear()
                try:
                    self.renew()
                except (OSError, ValueError) as e:      # such as a Python that is being updated, too. systemd then starts the service the usual way
                    LOG.warning("The new version can't be started in place: %s", e)
                    signal.pthread_sigmask(signal.SIG_UNBLOCK, SIGNALS)
                    failed = 1
                    break
            try:
                soon = self.look()
            except Exception:                   # one odd object must not end the sound of everything else
                LOG.exception("The sound graph could not be brought up to date")
                soon = True
                self.over.wait(1)
        self.give_back()
        for proc in (self.peers, self.dump):
            if proc and proc.poll() is None:
                self.end(proc)
        try:
            os.unlink(status_file())
        except OSError:
            pass
        return failed


def main():
    logging.basicConfig(level=logging.DEBUG if "--debug" in sys.argv else logging.INFO, format="%(message)s")
    lock = open(runtime("virtmenu-sound.lock"), "w")    # noqa: SIM115, it stays open for as long as this program runs
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("The sound graph is kept by another copy of this program already.", file=sys.stderr)
        return 0
    return Keeper().main()


# ------------------------------------------------------------- for the window

def firewall_on():
    """Whether this computer has a firewall that keeps others away from shared sound devices."""
    return "ENABLED=yes" in gpu.read("/etc/ufw/ufw.conf") or distro.firewalld()


def start(for_good=False, run=subprocess.run):
    """Start this program if it doesn't run. for_good: also at every sign-in, from the moment that there is something to keep.

    Without a systemd for the person, as in some desktops and containers, it runs until the session ends."""
    now = status()
    got = run(["systemctl", "--user", *(["enable", "--now"] if for_good else ["start"]), UNIT], capture_output=True, text=True, check=False)
    if not got.returncode and now.get("version", __version__) != __version__:       # virtual-virtman was updated since it started
        if now.get("renews"):
            try:
                os.kill(now["pid"], signal.SIGHUP)      # it goes on as the new version, and no cable moves, see Keeper.renew()
            except OSError as e:
                LOG.info("The sound graph's service has just ended: %s", e)
        else:                                   # older than 1.124.2.11: the signal would only end it
            run(["systemctl", "--user", "restart", UNIT], capture_output=True, text=True, check=False)
    if got.returncode and not status():
        LOG.warning("%s didn't start, so it runs without systemd now: %s", UNIT, (got.stderr or "").strip())
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        subprocess.Popen([sys.executable, "-I", "-c", "import sys; sys.path.insert(0, sys.argv.pop(1)); from virtmenu.sound_keeper import main; main()", root],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
