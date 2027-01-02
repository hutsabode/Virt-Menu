"""The volume below every screen: a slider, a button for silence, and which volume it is. It is the same for VMs, for computers of MeshCentral and for all others, and in the same place.

What it sets is explained in volume.py. In short: what comes out of this computer, which is the number that the mixer of the sound graph shows, or the volume of that computer itself. The slider takes the first
where there is one. The button beside it says which it is now, and changes it."""
import functools
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from gi.repository import Gdk, GLib, Gtk, Pango

from . import connect, displays, sound, sound_graph, volume
from .debug import log
from .gpu import URI
from .ui import OnOff, button, make_menu
from .volume import HERE, THERE, Level

EVERY = 2                                       # seconds between two looks at PipeWire, because the mixer, the desktop's own settings or the VM can change a volume, too. Only while the slider can be seen
STILL = 300                                     # milliseconds that the slider has to rest before another computer is told. Each time is a command there, and a line in the log of the MeshCentral server
MINE = 1.5                                      # seconds after a move in which an older number from PipeWire doesn't push the slider back


@dataclass
class Target:
    """What a slider is about."""
    key: str                                    # under which its volume and the person's choice are remembered
    name: str
    vm: str = ""                                # the name in libvirt, for a VM whose sound PipeWire can have
    uuid: str = ""
    names: tuple = ()                           # what another computer may be called where it shares its sound, in small letters
    pid: int = 0                                # the program that plays its sound, such as FreeRDP
    this: bool = False                          # this computer itself
    there: object = None                        # a function(volume, muted) that asks or sets it there and returns a Level, or None when there is no way
    off: str = ""                               # why nothing can be done now, such as a VM that is off
    dom: object = None                          # a function that gives libvirt's VM, to read where its sound goes
    local: bool = True                          # whether that VM runs on this computer
    spice: tuple = field(default=None)          # see volume.playing_here()


class Slider(Gtk.Scale):
    """As long as is handy, and shorter in a narrow window, where the row that it is in would otherwise push the page past the edge."""

    def do_get_preferred_width(self):
        return 90, 190


class VolumeControl(Gtk.Box):
    """The slider with its two buttons. target: a function that gives the Target now, or None, because VMs start and stop while the page stays."""

    def __init__(self, app, target, bar=False):
        """bar: in the bar of full screen, where there is room for the slider and Mute only."""
        super().__init__(spacing=4)
        self.app, self.find = app, target
        self.place, self.nodes, self.known, self.why = HERE, {}, None, ""
        self.key, self.ways = None, {}          # ways: {key: whether the sound of this VM comes here at all}
        self.moved, self.timer, self.rest, self.looking, self.telling, self.quiet, self.wish = 0, 0, 0, False, False, False, {}
        self.which = button("Volume  ▾", self.menu, tip="Which volume the slider changes")
        self.which.set_valign(Gtk.Align.CENTER)
        words = self.which.get_child()
        words.set_ellipsize(Pango.EllipsizeMode.END)
        words.set_max_width_chars(26)
        self.scale = Slider(adjustment=Gtk.Adjustment(lower=0, upper=volume.LOUDEST * 100, step_increment=1, page_increment=10))
        self.scale.set_draw_value(False)        # GTK's own number breaks into two lines at the space before the %
        self.number = Gtk.Label(label="?", width_chars=6, xalign=0)
        self.scale.connect("value-changed", lambda w: (self.show_number(), self.quiet or self.change(volume=w.get_value() / 100)))
        self.mute = OnOff("Mute", tooltip_text="Silence, and back to the same volume")
        self.mute.connect("toggled", lambda w: self.quiet or self.change(muted=w.get_active()))
        for w in (*(() if bar else (self.which,)), self.scale, self.number, self.mute):
            self.pack_start(w, False, False, 0)
        self.connect("map", self.begin)
        self.connect("unmap", self.end)

    # -- looking ---------------------------------------------------------------

    def begin(self, *_):
        """It can be seen now."""
        self.app.volume_seen.add(self)
        if not self.timer:
            self.timer = GLib.timeout_add(int(EVERY * 1000), self.look)
        target = self.find()
        if target:
            self.app.volume_why.pop(target.key, None)       # a new try: somebody may have signed in there meanwhile
        self.look()

    def end(self, *_):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        self.app.volume_seen.discard(self)
        self.app.volume_rest()

    def look(self):
        """Read the volume again. Returns True, so that GLib goes on."""
        t = self.find()
        if t is None:
            return True
        if t.key != self.key:                   # the bar of full screen goes from one VM to the next
            self.key, self.nodes, self.wish, self.moved = t.key, {}, {}, 0
            self.show_level(None, "")
        if t.off:
            self.nodes = {}
            self.show_level(None, t.off)
        elif not self.looking:
            self.looking = True

            def work():
                if t.dom and t.key not in self.ways:
                    kind = sound.current(ET.fromstring(t.dom().XMLDesc(0)))
                    self.ways[t.key] = kind == "spice" or t.local and kind not in ("none", "other")
                return volume.playing_here(list(self.app.volume_watch.now().values()), t.vm, t.names, t.spice, pid=t.pid, this=t.this)
            self.app.bg(work, lambda nodes: self.seen(t, nodes), failed=lambda e: self.seen(t, {}, str(e)))
        return True

    def seen(self, t, nodes, trouble=""):
        """PipeWire has answered."""
        self.looking = False
        self.app.volume_rest()                  # the page may have closed meanwhile, and the look may have started pw-dump again
        if t.key != self.key:
            return
        self.nodes = nodes
        if nodes:
            self.ways[t.key] = True             # also for another computer: a video there that pauses must not move the slider over to its own speakers. "Look again" in the menu forgets this
        picked = self.app.cfg["volume_places"].get(t.key)
        # What plays here comes first, and a VM whose sound comes here keeps to that while it is silent, or the slider would jump from one volume to another at each pause
        self.place = picked or (HERE if nodes or self.ways.get(t.key) or not t.there else THERE)
        if self.place == HERE:
            if nodes and self.wish:             # the person set it while nothing played
                wish, self.wish = self.wish, {}
                self.change(**wish)
            elif nodes:
                loudest = max(nodes.values(), key=lambda x: x.volume)
                self.show_level(Level(loudest.volume, all(x.muted for x in nodes.values())))
            elif not self.wish:
                self.show_level(None, trouble or f"Nothing of {t.name} plays on this computer now.")
        else:
            self.show_level(self.app.volume_there.get(t.key), self.app.volume_why.get(t.key, ""))
            if t.there and t.key not in self.app.volume_there and t.key not in self.app.volume_why and not self.telling:
                self.tell_there(t)

    def show_level(self, level, why=""):
        """Show what was read, but not while somebody moves the slider."""
        self.which.set_label("Volume here  ▾" if self.place == HERE else f"Volume on {self.name()}  ▾")
        if GLib.get_monotonic_time() - self.moved < MINE * 1e6 or self.rest or self.telling and self.moved:
            return
        self.known, self.why = level, why
        self.quiet = True                       # so that this is not taken for the person's move
        if level:
            self.scale.set_value(level.volume * 100)
        self.mute.set_active(bool(level and level.muted))
        self.quiet = False
        self.show_number()
        tip = why or ("What comes out of this computer. The mixer of the sound graph shows the same" if self.place == HERE else f"The volume of {self.name()} itself. It changes what its own speakers play") + ". Above 100 % it can distort"
        self.scale.set_tooltip_text(tip)

    def show_number(self):
        """The slider's value in words, or "?" while the volume isn't known and the slider stands anywhere."""
        self.number.set_text(f"{self.scale.get_value():.0f} %" if self.known or self.wish or self.rest else "?")

    def name(self):
        t = self.find()
        return t.name if t else "it"

    # -- changing --------------------------------------------------------------

    def change(self, **what):
        """The person moved the slider or pressed Mute. what: volume or muted."""
        t = self.find()
        if t is None:
            return
        if "volume" in what and (self.known and self.known.muted or self.wish.get("muted")):       # whoever turns it up wants to hear it, as in the desktop's own settings
            what["muted"] = False
        if t.off or self.place == THERE and not t.there:
            self.app.say(t.off or f"There is no way to the volume of {t.name} itself")
            self.look()
            return
        self.moved = GLib.get_monotonic_time()
        now = self.known or Level(self.scale.get_value() / 100)
        self.known = Level(what.get("volume", now.volume), what.get("muted", now.muted))
        self.show_number()
        self.quiet = True
        self.mute.set_active(self.known.muted)
        self.quiet = False
        self.wish = {**self.wish, **what}
        if self.place == HERE and not self.nodes:
            self.app.say(f"Nothing of {t.name} plays here now. It gets this volume as soon as it does, while this page is open")
        elif self.place == HERE:
            self.tell_here()
        else:
            if self.rest:
                GLib.source_remove(self.rest)
            self.rest = GLib.timeout_add(STILL, self.rested)

    def tell_here(self):
        """One change after the other, and always the newest: a slider gives more of them than programs can be started."""
        if self.telling or not self.wish:
            return
        self.telling, wish, nodes, self.wish = True, self.wish, list(self.nodes), {}

        def over(e=None):
            self.telling = False
            if e:
                self.app.say(f"The volume was not changed: {e}")
            if self.place == HERE:
                self.tell_here()
        self.app.bg(lambda: volume.set_here(nodes, **wish), lambda _r: over(), failed=over)

    def rested(self):
        """The slider rests, so the other computer is told."""
        self.rest = 0
        t = self.find()
        if t and not self.telling:
            self.tell_there(t)
        return False

    def may_change(self, t):
        """Ask once for each other computer before its own volume is changed, because somebody may sit there. The yes is remembered. A VM is the person's own, so nothing is asked for it."""
        if t.vm or t.key.startswith("vm:") or t.key in self.app.cfg["volume_yes"]:
            return True
        if not self.app.ask(f"Change the volume of {t.name} itself?", f"This changes how loud {t.name}'s own speakers are, and whoever is there hears it. It is not the volume of this computer. You are asked only this once for {t.name}.", "Change it"):
            return False
        self.app.cfg["volume_yes"].append(t.key)
        self.app.save()
        return True

    def tell_there(self, t):
        """Ask or set the volume there. Its answer says how loud it really is then."""
        self.telling, wish, self.wish = True, self.wish, {}     # telling is set before the question below, because look() goes on while that is open
        if wish and not self.may_change(t):
            self.telling, self.moved = False, 0
            self.look()                         # the slider goes back to what it is there
            return
        if wish:
            self.app.say(f"Setting the volume of {t.name}…")

        def over(level=None, e=None):
            self.telling = False
            if level:
                self.app.volume_there[t.key] = level
                self.app.volume_why.pop(t.key, None)
            else:
                self.app.volume_why[t.key] = str(e)
                self.app.volume_there.pop(t.key, None)
                log.info("The volume of a computer there: %s", e)
            if wish:
                self.app.say(f"{t.name}: {'silent' if level.muted else f'volume {level.volume:.0%}'}" if level else f"The volume of {t.name} was not changed: {e}")
            if t.key != self.key:
                return
            if self.wish and not self.rest:     # it was moved again meanwhile
                self.tell_there(t)
            elif not self.wish:
                self.moved = 0
                self.look()
        self.app.bg(lambda: t.there(**wish), lambda level: over(level), failed=lambda e: over(e=e))

    # -- which one ---------------------------------------------------------------

    def menu(self):
        """Both places for everything, whether they work now or not. What doesn't says why."""
        t = self.find()
        if t is None:
            return
        now = lambda place: "  (now)" if self.place == place else ""
        make_menu([(f"Here: what comes out of this computer{now(HERE)}", lambda: self.pick(t, HERE)), (f"On {t.name}: its own volume{now(THERE)}", lambda: self.pick(t, THERE)), None,
                   ("Look again", lambda: self.again(t)), ("Sound graph and mixer", self.app.open_sound)], self.which).popup_at_widget(self.which, Gdk.Gravity.NORTH_WEST, Gdk.Gravity.SOUTH_WEST, None)

    def pick(self, t, place):
        self.app.cfg["volume_places"][t.key] = place
        self.app.save()
        self.wish, self.moved = {}, 0
        self.again(t)
        if place == THERE and not t.there:
            self.app.say(f"There is no way to the volume of {t.name} itself")

    def again(self, t):
        """Read it anew, also there, where somebody may have changed it."""
        for known in (self.app.volume_there, self.app.volume_why, self.ways):
            known.pop(t.key, None)
        self.look()


class VolumePages:
    """The part of the window that knows what each slider is about, and the button Sound in the title bar."""

    @functools.cached_property
    def volume_watch(self):
        """What PipeWire tells, for all sliders together. One pw-dump stays for them, as for the graph: starting a new one every 2 seconds would be work inside the sound system while sound plays."""
        return sound_graph.Watch()

    @functools.cached_property
    def volume_seen(self):
        """The sliders that can be seen now."""
        return set()

    def volume_rest(self):
        """No slider can be seen any more, so nobody needs to hear of PipeWire."""
        if not self.volume_seen:
            self.volume_watch.stop()

    @functools.cached_property
    def volume_there(self):
        """{key of a target: the Level that it said last}, for all sliders together."""
        return {}

    @functools.cached_property
    def volume_why(self):
        """{key of a target: why it could not be asked}."""
        return {}

    def volume_of_vm(self, uri, uuid):
        """The Target for a VM."""
        v = self.vm(uri, uuid)
        if not v:
            return None
        on = v["state"] in ("running", "paused")
        dom = lambda: self.hosts[uri].dom(uuid)
        return Target(f"vm:{uuid}", v["name"], vm=v.get("real", v["name"]) if uri == URI else "", uuid=uuid, there=lambda **how: volume.in_vm(dom(), **how), off="" if on else f"{v['name']} is off.", dom=dom, local=uri == URI,
                      spice=self.volume_spice(uuid))

    def volume_spice(self, uuid):
        """Which of this window's SPICE connections carries the sound of this VM: (its place, how many there are), or None."""
        for view in self.panes.values():
            s = getattr(view.pane, "session", None) if view.desk and view.desk.uuid == uuid else None
            if s is not None and s in displays.SOUNDING:
                return displays.SOUNDING.index(s), len(displays.SOUNDING)
        return None

    def volume_of(self, node):
        """The Target for the screen with this id, or None when it has no sound that could be reached."""
        kind, *at = node.split("|")
        if kind == "mesh":
            c, server = self.mesh_computer(*at), self.mesh_servers.get(at[0])
            if not c:
                return None
            uuid = self.far_vm_at(c.id)         # one of this computer's own VMs, whose sound is here
            mine = self.volume_of_vm(URI, uuid) if uuid else Target("", "")
            return Target(f"mesh:{c.id}", c.name, vm=mine.vm, dom=mine.dom, spice=mine.spice, names=tuple({c.name.casefold(), c.host.casefold()} - {""}), there=lambda **how: volume.in_mesh(server, c, **how),
                          off="" if c.on else f"{c.name} is off, or its agent has no connection.")
        if kind == "there":
            target, name = connect.target_of(at[0]), self.hosts[at[0]].label
            return Target(f"there:{at[0]}", name, names=tuple({name.casefold(), (target.address if target else "").split(".")[0].casefold()} - {""}), there=(lambda **how: volume.over_ssh(target, **how)) if target else None)
        view = self.panes.get(node)
        name = view.title if view else "it"
        if kind == "desk":
            return Target("this", name, this=True)
        proc = getattr(view and view.pane, "proc", None)
        return Target(node, name, pid=proc.pid if proc else 0, spice=next(((displays.SOUNDING.index(s), len(displays.SOUNDING)) for s in (getattr(view and view.pane, "session", None),) if s in displays.SOUNDING), None))

    def volume_control(self, node="", vm=None, bar=False):
        """A slider for a screen, or for a VM: (uri, uuid)."""
        return VolumeControl(self, (lambda: self.volume_of_vm(*vm)) if vm else lambda: self.volume_of(node), bar)

    def volume_in_bar(self, view):
        """The slider in the bar of full screen. view: a function that gives the screen that the bar is about now."""
        def target():
            v = view()
            return self.volume_of_vm(v.desk.uri, v.desk.uuid) if v.desk else self.volume_of(v.node)
        return VolumeControl(self, target, bar=True)

    def volume_text(self, t):
        """For the short reports. Called on the window's thread."""
        if t is None:
            return "Volume: no such computer"
        return (f"Volume: {self.cfg['volume_places'].get(t.key) or 'place not chosen'}, there {volume.told(self.volume_there.get(t.key))}, trouble {self.volume_why.get(t.key, 'none')}, "
                f"SPICE connections with sound {len(displays.SOUNDING)}, this one {t.spice}")

    # -- the button Sound in the title bar -----------------------------------------

    def make_sound_button(self):
        """It opens the sound graph from every page. It is in the title bar, because all that is beside or below the page can fold away in a small window, and goes while the graph is open."""
        b = self.sound_button_top = Gtk.ToggleButton(label="Sound", tooltip_text="Sound graph and mixer: what plays where, and how loud. Once more brings back what was here before")
        b.connect("toggled", lambda _b: self.sound_lit or self.open_sound())
        return b

    sound_lit = False                           # the button is being lit, which GTK reports as a click

    def light_sound(self):
        """Lit while the graph is open."""
        self.sound_lit = True
        self.sound_button_top.set_active(self.sound_page())
        self.sound_lit = False

    def open_sound(self):
        """Open the graph, or go back from it."""
        if self.sound_page():
            self.leave_computer()
        else:
            self.go("soundgraph")
        self.light_sound()                      # also when a page that isn't saved yet kept its place
