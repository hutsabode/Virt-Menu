"""The page "Sound graph": Patchwire's graph with the VMs of this computer in it, and beside it the panel for what is selected.

The drawing is in sound_canvas.py, and it only shows and changes the rules in sound_graph.py. sound_keeper.py makes them real, so whatever is drawn here also holds without this window.
Nothing here makes a cable by itself: what is connected without the person is what the sound system connected.
"""
import os
import subprocess

from gi.repository import Gdk, Gio, GLib, Gtk, Pango

from . import listen, screen_report, sound_graph, sound_items, sound_keeper, sound_meters
from .debug import log
from .distro import HOST
from .gpu import URI
from .sound_canvas import Canvas
from .ui import Form, Page, OnOff, Scroll, button, clear, label, make_menu, row

HINT = ("Click a device or app to change its volume.\n\nDrag from a port to another port (or onto a box) to connect. Do it again for each further device: a box can play on several at the same time."
        "\n\nDouble-click a cable to disconnect it. Right-click a cable for its own volume, delay or an effect.")
# The panel is as dark as the drawing, as in Patchwire, whatever theme the desktop has
DARK = b""".patch-panel, .patch-panel viewport { background-color: #21252b; color: #e6e6e6; }
.patch-panel label { color: #e6e6e6; } .patch-panel .patch-dim { color: #9aa1ad; }
.patch-panel button, .patch-panel entry, .patch-panel spinbutton { background-image: none; background-color: #2c313a; color: #e6e6e6; border-color: #4b5263; box-shadow: none; text-shadow: none; }
.patch-panel button:hover { background-color: #3a4150; }"""


def program_name(p, seen={}):       # noqa: B006, the same answers are kept for as long as virtual-virtman runs
    """A program's name in the desktop's menu, such as "Discord", where it calls itself "WEBRTC VoiceEngine" in the sound. p: its properties in PipeWire. "" when it has none."""
    asks = tuple(str(p.get(k) or "") for k in ("pipewire.access.portal.app_id", "application.id", "application.icon-name", "application.icon_name", "application.process.binary"))
    if asks not in seen:
        found = ""
        for a in filter(None, asks):
            try:
                found = found or Gio.DesktopAppInfo.new(os.path.basename(a).removesuffix(".desktop") + ".desktop").get_display_name()
            except TypeError:               # there is no such file
                pass
        seen[asks] = found or ""
    return seen[asks]


class SoundGraphPages:
    """The part of the window for the sound graph and for sharing sound with other computers."""

    sound_rules = sound_graph.load()
    sound_canvas = None                         # the drawing while the page is open
    sound_world = sound_graph.World()
    sound_shows = None                          # what the mixer was built from, so that it isn't built anew while somebody moves a slider
    sound_looks = False
    sound_watch = sound_graph.Watch()         # what PipeWire tells, for as long as the page is open
    sound_meters = sound_meters.Meters()        # what listens for the levels in the boxes
    sound_ticks = 0                             # the timer that draws them
    sound_shown = sound_graph.World()           # the world with the names that the person knows, and its cables between whole VMs and programs
    sound_lines = {}
    sound_soloed = None                         # (key of the box that is heard alone, {key: whether it was muted before})
    sound_asked = 0                             # the timer that looks again a moment after PipeWire told a change
    sound_moved = 0                             # when a slider was last moved here, so that an older value from PipeWire doesn't push it back

    # -- the page ----------------------------------------------------------

    def page_soundgraph(self, chosen=""):
        """The drawing, the buttons above it, and the mixer below. chosen: the key of a box that is selected at first."""
        self.sound_rules = sound_graph.load()
        p = Page("Sound graph")
        # The drawing gets all the room: no heading, narrow edges, and the lists beside it go until another page opens. F9 or the button in the title bar brings them back
        p.box.set_margin_start(10)
        p.box.set_margin_end(10)
        p.box.set_margin_top(8)
        p.box.set_margin_bottom(8)
        p.box.set_spacing(8)
        heading = p.box.get_children()[0]
        heading.set_no_show_all(True)
        heading.hide()

        def opens(text, items):
            """A button with a menu that is made when it is opened, because what is in it changes."""
            b = Gtk.Button(label=text)
            b.connect("clicked", lambda w: make_menu(items() or [("Nothing here yet", lambda: None, False)], w).popup_at_widget(w, Gdk.Gravity.SOUTH_WEST, Gdk.Gravity.NORTH_WEST, None))
            return b

        def switch(text, rule, tip):
            """A button that stays down while something is shown."""
            b = Gtk.ToggleButton(label=text, active=self.sound_rules[rule], tooltip_text=tip)
            b.connect("toggled", lambda w: (self.sound_rules.update({rule: w.get_active()}), self.sound_save()))
            return b
        self.sound_back = button("Put it back", self.sound_put_back, "suggested-action")
        self.sound_wide = button("Leave full screen" if self.covers_all() else "Full screen", self.sound_full, tip="F11, and Esc leads out")
        self.sound_tapes = button("Recordings…", lambda: self.go("soundrecord"))
        # The lists are hidden here, and the button Computer with them. It is a switch that brings back what was open before, so this page has one, too
        leave = Gtk.ToggleButton(label="Settings", active=True, tooltip_text="Brings back what was here before Settings, such as the VM's screen")
        leave.connect("toggled", lambda _w: self.leave_computer())
        self.sound_debug = self.debug_button()  # in full screen only, where the title bar with the same button is away
        self.sound_debug.set_no_show_all(True)
        p.add_row(row(leave, self.sound_wide, self.sound_debug, opens("Add…", self.sound_adds), opens("Point everything to…", self.sound_goals), self.sound_back, opens("Saved sets…", self.sound_sets), self.sound_tapes,
                      button("Other computers", lambda: self.go("soundshare"))))
        self.sound_canvas = canvas = Canvas(self)
        self.sound_mix = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=10)
        panel = Scroll(hscrollbar_policy=Gtk.PolicyType.NEVER, width_request=330)
        panel.add(self.sound_mix)
        panel.get_style_context().add_class("patch-panel")
        look = Gtk.CssProvider()
        look.load_from_data(DARK)
        Gtk.StyleContext.add_provider_for_screen(self.get_screen(), look, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        split = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL, wide_handle=True)
        split.pack1(canvas, True, False)
        split.pack2(panel, False, True)         # it can be pushed out of the way with its edge
        frame = Gtk.Frame()
        frame.add(split)
        p.add_row(frame, True)
        # The line below the drawing, as in Patchwire: what is going on, the hidden boxes, and the zoom
        self.sound_line = label("Connecting to PipeWire…", "dim-label")
        self.sound_line.set_line_wrap(False)
        self.sound_line.set_ellipsize(Pango.EllipsizeMode.END)
        self.sound_gone = opens("", self.sound_hidden)
        self.sound_gone.set_tooltip_text("Boxes you hid. Pick one to show it again.")
        self.sound_gone.set_no_show_all(True)
        self.sound_zoom = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 10, 400, 1)
        self.sound_zoom.set_draw_value(False)
        self.sound_zoom.set_size_request(140, -1)
        self.sound_zoom.get_accessible().set_name("Zoom")
        self.sound_zoom.connect("change-value", lambda _w, _how, v: canvas.set_zoom(v / 100) or True)       # only when the person moves it
        self.sound_percent = Gtk.Label(label="100%", width_chars=5)
        below = Gtk.Box(spacing=6)
        below.pack_start(self.sound_line, True, True, 0)
        for w in (self.sound_gone, switch("Monitor ports", "copies", "Shows the ports that give a copy of what a device plays"), switch("Meters", "meters", "Shows how loud each box is"), button("Fit", canvas.fit), button("Center", canvas.center), button("1:1", lambda: canvas.set_zoom(1.0)), button("Auto-arrange", self.sound_arrange),
                  button("−", lambda: canvas.set_zoom(canvas.zoom / canvas.one() / 1.2)), self.sound_zoom, button("+", lambda: canvas.set_zoom(canvas.zoom / canvas.one() * 1.2)), self.sound_percent):
            below.pack_start(w, False, False, 0)
        p.add_row(below)
        self.sound_shows = None
        self.sound_watch.told = self.sound_soon
        self.sound_first = sound_items.base(chosen)
        canvas.connect("destroy", lambda _w: self.sound_left(canvas))
        if self.menu_toggle.get_active():
            self.sound_lists = True
            self.menu_toggle.set_active(False)
        p.after_show = [lambda: self.sound_bare(self.covers_all()), self.sound_refresh, lambda: self.bg(lambda: sound_keeper.start(self.sound_kept()), failed=lambda e: log.info("The sound graph's service: %s", e)),
                        lambda: self.every(5, self.sound_refresh)]      # PipeWire tells each change by itself, see sound_soon(). This is for what it can't tell, such as a new VM
        return p

    sound_wrong = {}                            # name of what was added -> why it doesn't run
    sound_lists = False                         # whether the lists were hidden for the graph and have to come back

    def sound_page(self):
        """Whether the sound graph is the open page."""
        return (self.current or "").partition("|")[0] == "soundgraph"

    def sound_left(self, canvas):
        """The page closed."""
        if self.sound_canvas is canvas:
            self.sound_canvas = None
            self.bg(self.sound_deaf)
            self.sound_solo(None)               # nobody could find out later why the others are silent
            self.sound_watch.stop()
        if self.sound_page():                   # it only opened anew
            return
        if self.sound_lists:
            self.sound_lists = False
            self.menu_toggle.set_active(True)
        if self.covers_all() and not self.full:         # no other page has a full screen
            self.leave_full("another page after the sound graph")

    def sound_full(self):
        """The whole monitor for the graph, or the window again."""
        if self.covers_all():
            self.leave_full("the sound graph")          # which calls dress_full(), and that sound_bare(False)
        else:
            self.fullscreen()                   # adopt() in screens.py calls sound_bare() once the desktop did it

    def sound_bare(self, on):
        """In full screen nothing is around the page. leave_full() brings back the rest."""
        if self.sound_canvas is None:
            return
        if not on:
            self.sound_wide.set_label("Full screen")
        self.sound_debug.set_visible(on and screen_report.BUTTON)
        if on:
            self.frame.bare(True)
            self.status.hide()
            self.sound_wide.set_label("Leave full screen")

    def sound_kept(self):
        """Whether there is anything to keep, so that the service has to run at every sign-in."""
        from . import patchwire
        r = self.sound_rules
        return bool(r["held"] or r["cables"] or r["all_to"] or r["made"] or os.path.exists(patchwire.FILE) and patchwire.load()["share"])

    def sound_vms(self):
        """This computer's VMs, whose sound goes to PipeWire or could: {name in libvirt: name that the person sees}. VMs of other computers play there."""
        d = self.data.get(URI)
        return {v["real"]: v["name"] for v in d["vms"]} if isinstance(d, dict) else {}

    def sound_refresh(self):
        """Look at PipeWire again and draw what changed. Returns True, so that GLib calls it again."""
        if self.sound_canvas is None or self.sound_looks:
            return self.sound_canvas is not None
        self.sound_looks = True

        def done(got):
            self.sound_looks = False
            if self.sound_canvas is None:       # the page closed meanwhile, and the look may have started pw-dump again
                self.sound_watch.stop()
                return
            self.sound_world, self.sound_wrong = got
            self.sound_draw()

        def failed(e):
            self.sound_looks = False
            if self.sound_canvas is None:
                self.sound_watch.stop()
            else:
                self.sound_line.set_text(f"PipeWire, the sound system of {HOST}, can't be asked: {e}")
        self.bg(lambda: (sound_graph.read_world(self.sound_watch.now(), listen.owner, program_name), sound_keeper.status().get("made") or {}), done, failed=failed)
        return True

    def sound_soon(self):
        """PipeWire told a change, in a thread. The graph shows it a moment later, together with what comes right behind it."""
        def look():
            self.sound_asked = 0
            if self.sound_looks:                # a look is under way and may have missed this change
                self.sound_soon()
            else:
                self.sound_refresh()
            return False

        def ask():
            if not self.sound_asked and self.sound_canvas is not None:
                self.sound_asked = GLib.timeout_add(80, look)
            return False
        GLib.idle_add(ask)

    def sound_listen(self):
        """Let the level meters follow the boxes, as long as somebody can see them."""
        canvas, gdk = self.sound_canvas, self.get_window()
        seen = canvas is not None and canvas.get_mapped() and not (gdk and gdk.get_state() & Gdk.WindowState.ICONIFIED) and self.sound_rules["meters"]
        facts, nodes = self.sound_world.facts, sorted(i.node for i in canvas.boxes.values() if i.node and (i.outs or i.group == "out")) if seen else []
        self.bg(lambda: self.sound_meters.follow(facts, nodes) if seen and self.sound_canvas is canvas else self.sound_meters.stop(), failed=lambda e: log.info("The level meters: %s", e))
        if seen and not self.sound_ticks:
            # With the lowest priority: on a slow computer the meters move less often, but clicks and everything else never wait for them
            self.sound_ticks = GLib.timeout_add(sound_meters.TICK, self.sound_tick, priority=GLib.PRIORITY_LOW)

    def sound_deaf(self):
        """The page closed, so nothing is listened to. Not if it opened anew meanwhile."""
        if self.sound_canvas is None:
            self.sound_meters.stop()

    def sound_tick(self):
        """Twenty times a second: the meters. It stops with the page, and while the window is minimized or the person wants no meters."""
        canvas = self.sound_canvas
        if canvas is None:
            self.sound_ticks = 0
            return False
        canvas.set_peaks(self.sound_meters.tick())
        if not self.sound_meters.meters and not self.sound_rules["meters"]:
            self.sound_ticks = 0
            return False
        return True

    def sound_zoomed(self, zoom):
        """The drawing has another zoom, 1.0 for 100 %."""
        if self.sound_canvas:
            self.sound_zoom.set_value(zoom * 100)
            self.sound_percent.set_text(f"{zoom:.0%}")

    def sound_draw(self):
        canvas, r = self.sound_canvas, self.sound_rules
        if canvas is None:
            return
        self.sound_shown = world = sound_graph.with_missing(self.sound_world, r, self.sound_vms(), r["absent"])
        self.sound_lines = sound_graph.shown_cables(world, r)
        boxes, cables = sound_items.picture(world, self.sound_lines, r, r["copies"])
        boxes = {k: b for k, b in boxes.items() if k not in r["hidden"]}
        cables = {k: v for k, v in cables.items() if k[0] in boxes and k[2] in boxes}
        canvas.solo = self.sound_soloed and self.sound_soloed[0]
        if (boxes, cables) != (canvas.boxes, canvas.cables) or not canvas.fitted:
            canvas.show_world(boxes, cables, r["places"])
        else:
            canvas.queue_draw()
        if self.sound_first and (mine := [k for k in boxes if sound_items.base(k) == self.sound_first]):       # the page was opened for this one
            self.sound_first = ""
            canvas.select(mine[0])
        self.sound_listen()
        self.sound_back.set_sensitive(bool(r["all_to"]))
        self.sound_gone.set_visible(bool(r["hidden"]))
        self.sound_gone.set_label(f"{len(r['hidden'])} hidden ▾")
        usual = world.boxes.get(world.default.get("out"))
        self.sound_line.set_text(f"Everything plays on {' and '.join(map(self.sound_name, r['all_to']))}. “Put it back” returns to the cables from before." if r["all_to"] else
                                 f"{len(boxes)} boxes · {len(cables)} connections · default output: {usual.label if usual else 'none'}")
        for name, words in self.sound_wrong.items():        # something that was added doesn't run
            entry = next((e for e in r["made"] if e.get("name") == name), None)
            if entry:
                self.sound_line.set_text(f"{self.sound_name(sound_graph.made_key(entry))} doesn't run: {sound_graph.clean(words)}")
        tapes = len(self.sound_world.records)
        self.sound_tapes.set_label(f"● Recordings ({tapes})…" if tapes else "Recordings…")
        self.sound_mixer()

    def sound_name(self, key):
        """What a box is called."""
        if self.sound_canvas and key in self.sound_canvas.boxes:
            return self.sound_canvas.boxes[key].label
        key = sound_items.base(key)
        box = self.sound_shown.boxes.get(key) or self.sound_world.boxes.get(key)
        return box.label if box else (self.sound_rules["names"].get(key) or [key.partition(":")[2]])[0]

    def sound_chosen(self):
        """What is selected, for the rules: the key of a box, (from, to) for a cable, or None when it is nothing or more than one thing."""
        got = self.sound_canvas.selected if self.sound_canvas else ()
        one = next(iter(got)) if len(got) == 1 else None
        return (sound_items.base(one[0]), sound_items.base(one[2])) if isinstance(one, tuple) else sound_items.base(one) if one else None

    def sound_save(self):
        """Write the rules. The service sees the file within a quarter of a second."""
        first = not self.sound_canvas or not getattr(self, "sound_service", False)
        sound_graph.save(self.sound_rules)
        if first and self.sound_kept():         # from now on it has to run at every sign-in
            self.sound_service = True
            self.bg(lambda: sound_keeper.start(True), failed=lambda e: self.message("The cables hold only while the service virtmenu-sound runs, and it didn't start.", str(e)))
        self.sound_draw()

    # -- what the person does ------------------------------------------------

    def sound_plug(self, a, b, pairs=None):
        """A cable was drawn from one box to another. pairs: the channels, None for all that fit."""
        a, b = sound_items.base(a), sound_items.base(b)
        outs, ins = (self.sound_shown.boxes[a].outs, self.sound_shown.boxes[b].ins)
        midi = sound_graph.MIDI
        if not outs or not ins:
            self.say("A cable goes from something that gives sound to something that takes it")
        elif not sound_graph.join(outs, ins) or pairs and any(x.startswith(midi) != y.startswith(midi) for x, y in pairs):
            self.say("One of them has sound and the other one MIDI notes, which don't fit together")
        else:
            self.sound_connect(a, b, pairs)

    def sound_unplug(self, cable):
        """Disconnect one channel."""
        a, ca, b, cb = cable
        self.sound_cut(sound_items.base(a), sound_items.base(b), {(ca, cb)})

    def sound_connect(self, a, b, pairs=None):
        if sound_graph.howls(self.sound_world, a, b) and not self.ask("Connect it to itself?", "This cable leads a sound back to where it comes from. It can get louder and louder until it howls, "
                                                                      "which can hurt ears and speakers. Turn the volume down first.", "Connect it all the same"):
            return
        sound_graph.connect(self.sound_rules, self.sound_world, a, b, pairs)
        self.sound_save()
        on = sound_graph.where(self.sound_world, self.sound_rules, a, "out")
        self.say(f"{self.sound_name(a)} plays on {' and '.join(on)}" if len(on) > 1 else f"{self.sound_name(a)} is connected with {self.sound_name(b)}")

    def sound_cut(self, a, b, pairs=None):
        """Remove a cable, or only some of its channels. Its links are removed here as well, since a program may have made them that is no stream."""
        world, r = self.sound_world, self.sound_rules
        sound_graph.disconnect(r, world, a, b, pairs)
        links = [n for (p, q), n in world.links.items() if world.port_of.get(p, ("",))[0] == a and world.port_of.get(q, ("",))[0] == b and (pairs is None or (world.port_of[p][2], world.port_of[q][2]) in pairs)]
        self.bg(lambda: [subprocess.run(["pw-link", "-d", str(n)], capture_output=True, check=False) for n in links])
        if self.sound_canvas:
            self.sound_canvas.selected.clear()
        self.sound_save()

    def sound_everything(self, key):
        """Let everything play on this device as well, or no longer. The cables from before stay noted all the while."""
        r = self.sound_rules
        box = self.sound_world.boxes.get(key)
        if box:
            r["names"][key] = [box.label, box.kind]
        sound_graph.everything(r, key)
        self.say(f"Everything plays on {' and '.join(map(self.sound_name, r['all_to']))}" if r["all_to"] else "The sound flows as before")
        self.sound_save()

    def sound_put_back(self):
        sound_graph.put_back(self.sound_rules)
        self.say("The sound flows as before")
        self.sound_save()

    def sound_goals(self):
        """The menu with every device that can play. Several can be chosen, one after the other."""
        return [(("✓ " if k in self.sound_rules["all_to"] else "") + b.label, lambda k=k: self.sound_everything(k)) for k, b in sorted(self.sound_world.boxes.items(), key=lambda x: x[1].label.lower()) if sound_graph.plays(self.sound_world, k) and b.ins and not b.monitor]

    def sound_sets(self):
        r = self.sound_rules

        def keep():
            name = self.ask_name("Save how the sound flows now", "Night" if r["all_to"] else "", "All cables with their volumes and delays, and whether everything goes to one device.", "Save")
            if name and (name not in r["sets"] or self.ask(f"Replace {name}?", "There is a saved set with this name. It is written over.", "Replace it")):
                sound_graph.keep_set(r, name)
                self.sound_save()
                self.say(f"Saved as {name}")

        def use(name):
            sound_graph.use_set(r, name)
            self.sound_shows = None
            self.sound_save()
            self.say(f"The sound flows as in {name}")

        def drop(name):
            if self.ask(f"Delete the saved set {name}?", "The sound itself doesn't change.", "Delete it"):
                del r["sets"][name]
                self.sound_save()
        names = sorted(r["sets"], key=str.lower)
        return [("Save how it is now…", keep), *([None] if names else []), *((n, lambda n=n: use(n)) for n in names), *([None] if names else []), *((f"Delete {n}…", lambda n=n: drop(n)) for n in names)]

    def sound_arrange(self):
        """Put all boxes in order, and remember the order."""
        self.sound_canvas.arrange()
        self.sound_canvas.by_hand = True
        self.sound_places({k: [round(v) for v in p] for k, p in self.sound_canvas.places.items()})

    def sound_places(self, places):
        self.sound_rules["places"].update(places)
        sound_graph.save(self.sound_rules)

    def sound_popup(self, found, event):
        """The menu of the right mouse button. found: what is there, as Canvas.hit() gives it."""
        items = self.sound_menu_port(*found[1:]) if found and found[0] == "port" else self.sound_menu_cable(found[1]) if found and found[0] == "cable" else self.sound_menu_box(found[1]) if found else self.sound_menu_room()
        make_menu(items, self.sound_canvas).popup_at_pointer(event)

    def sound_menu_room(self):
        """On the background."""
        r, canvas = self.sound_rules, self.sound_canvas

        def turn(rule):
            r[rule] = not r[rule]
            self.sound_save()
        return [("Fit", canvas.fit), ("Center", canvas.center), ("1:1", lambda: canvas.set_zoom(1.0)), ("Auto-arrange", self.sound_arrange), None,
                ("Hide what isn't here now" if r["absent"] else "Show what isn't here now, too", lambda: turn("absent")),
                ("Stay silent when a chosen device is gone" if r["fallback"] else "Use the usual device when a chosen one is gone", self.sound_fallback), *([None, ("Hidden boxes", self.sound_hidden())] if r["hidden"] else [])]

    def sound_hidden(self):
        """The menu with the boxes that the person hid."""
        gone = sorted(self.sound_rules["hidden"], key=lambda k: self.sound_name(k).lower())
        return [("Show all", self.sound_show_all), None, *((f"Show {self.sound_name(k)}" + ("" if sound_items.base(k) in self.sound_world.boxes else "  (not running now)"), lambda k=k: self.sound_unhide(k)) for k in gone)] if gone else []

    def sound_menu_port(self, key, side, channel):
        """On a port."""
        mine = [c for c in self.sound_canvas.cables if (c[:2] if side == "out" else c[2:]) == (key, channel)]
        return [("Rename port…", lambda: self.sound_rename_port(key, side, channel)), *([("Disconnect this port", lambda: [self.sound_unplug(c) for c in mine])] if mine else [])]

    def sound_menu_cable(self, cable):
        """On a cable."""
        a, b = sound_items.base(cable[0]), sound_items.base(cable[2])
        notes, muted, r = cable[1].startswith(sound_graph.MIDI), sound_graph.level(self.sound_rules, a, b)[1], self.sound_rules
        more = len({c for c in self.sound_canvas.cables if (sound_items.base(c[0]), sound_items.base(c[2])) == (a, b)}) > 1
        effects = [e for k in (a, b) if (e := self.sound_entry(k)) and e["type"] == "plugin"]
        return [("Disconnect", lambda: self.sound_unplug(cable)), *([("Disconnect all channels", lambda: self.sound_cut(a, b))] if more else []), None,
                *([] if notes else [("Volume and delay…", lambda: self.sound_canvas.select(cable))]), ("Unmute" if muted else "Mute", lambda: self.sound_level(a, b, muted=not sound_graph.level(r, a, b)[1], save=True)),
                *([] if notes else [("Insert plugin…", lambda: self.sound_effect(a, b))]), *((f"Remove plugin “{e['label']}”", lambda e=e: self.sound_drop(e)) for e in effects)]

    def sound_menu_box(self, key):
        """On a box."""
        r, canvas, shown = self.sound_rules, self.sound_canvas, self.sound_shown
        item, what = canvas.boxes[key], sound_items.base(key)
        box, some = shown.boxes[what], [k for k in canvas.selected if k in canvas.boxes]
        some = some if key in some else [key]
        same = [k for k in canvas.boxes if sound_items.base(k) == what] if item.group in ("play", "record") else []
        out = [(f"Hide {len(some)} selected boxes" if len(some) > 1 else "Hide this box", lambda: self.sound_hide(some))]
        out += [(f"Hide all {len(same)} boxes from {box.label}", lambda: self.sound_hide(same))] if len(same) > 1 else []
        out.append(None)
        if item.loud and item.here:
            out += [("Unmute" if item.muted else "Mute", lambda: self.sound_button(key, "mute")), ("Unsolo" if canvas.solo == key else "Solo", lambda: self.sound_button(key, "solo"))]
            out += [("Make default", lambda: self.sound_usual(what))] if item.group in ("out", "in") else []
        others = sorted(((k, b) for k, b in shown.boxes.items() if k != what), key=lambda x: x[1].label.lower())
        if item.outs or item.group == "out" and box.outs:
            out.append(("Connect all channels to", [(b.label, lambda k=k: self.sound_connect(what, k)) for k, b in others if sound_graph.join(box.outs, b.ins)]))
        if item.group in ("play", "record"):
            side = "out" if item.group == "play" else "in"
            fits = [(b.label, lambda k=k: self.sound_move(what, k, side)) for k, b in others if (sound_graph.plays(shown, k) and b.ins if side == "out" else k.startswith("dev:") and b.outs)]
            out.append(("Send this app to" if side == "out" else "Record from", fits))
        joined = sorted({k for k in self.sound_lines if what in k}, key=lambda k: self.sound_name(k[k[0] == what]).lower())
        if joined:
            out += [("Disconnect from", [(self.sound_name(k[k[0] == what]), lambda k=k: self.sound_cut(*k)) for k in joined]), ("Disconnect everything", lambda: [self.sound_cut(*k) for k in joined])]
        made, taped = self.sound_entry(what), [x for x in self.sound_world.records.values() if x.get("virtmenu.from") == what]
        plays = sound_graph.plays(self.sound_world, what) and box.ins and box.here
        out += [None, *([("● Record to file…", lambda: self.sound_record(what))] if box.outs else []), *([("Stop recording it", lambda: self.sound_stop(taped))] if taped else []), ("Rename…", lambda: self.sound_rename(what)),
                *([("No longer point everything here" if what in r["all_to"] else "Point everything here, too" if r["all_to"] else "Point everything here", lambda: self.sound_everything(what))] if plays else []),
                (f"Let {HOST} decide about its cables again", lambda: (sound_graph.release(r, what), self.sound_save()))]
        if made:
            out += [None, *([] if made["type"] == "plugin" else [("Change…", lambda: self.sound_add(made["type"], made))]), ("Remove", lambda: self.sound_drop(made))]
        return out

    def sound_move(self, key, to, side):
        """Let a program play on this device and no other, or record from it. side: "out" for playing."""
        r, world = self.sound_rules, self.sound_world
        for a, b in [k for k in self.sound_lines if k[side == "in"] == key and to not in k]:
            sound_graph.disconnect(r, world, a, b)
        self.sound_connect(*((key, to) if side == "out" else (to, key)))

    def sound_button(self, key, name):
        """One of the small buttons in the head of a box."""
        item = self.sound_canvas.boxes[key]
        if name == "mute":
            self.sound_loud(item, muted=not item.muted)
        elif name == "solo":
            self.sound_solo(key)
        else:
            self.sound_usual(item.base)

    def sound_solo(self, key):
        """Mute everything else of the same kind: programs that play, those that record, outputs or inputs. A second time, or with None, all are as they were."""
        canvas, had = self.sound_canvas, self.sound_soloed
        nodes = {k: i.node for k, i in canvas.boxes.items()} if canvas else {}
        todo, self.sound_soloed = [], None
        for node, muted in (had[1] if had else {}).values():
            todo.append((node, muted))
        if key and not (had and had[0] == key):
            mine, before = canvas.boxes[key], {}
            for k, i in canvas.boxes.items():
                if k != key and i.loud and i.node and mine.group and i.group == mine.group:
                    before[k] = i.node, had[1][k][1] if had and k in had[1] else i.muted
                    todo.append((i.node, True))
            if mine.muted:
                todo.append((nodes[key], False))
            self.sound_soloed = key, before
        self.bg(lambda: [subprocess.run(["wpctl", "set-mute", str(n), str(int(m))], capture_output=True, check=False) for n, m in dict(todo).items()])
        if canvas:
            canvas.solo = self.sound_soloed and key
            canvas.queue_draw()

    def sound_hide(self, keys):
        new = [k for k in keys if k not in self.sound_rules["hidden"]]
        if new:
            for k in new:
                box = self.sound_shown.boxes.get(sound_items.base(k))
                self.sound_rules["names"].setdefault(sound_items.base(k), [box.label, box.kind] if box else [k, "app"])     # what it is called when it doesn't run
            self.say(f"Hid {', '.join(map(self.sound_name, new))}. Bring boxes back with the button below the graph")
            self.sound_rules["hidden"] += new
            self.sound_canvas.selected.clear()
            self.sound_save()

    def sound_unhide(self, key):
        self.sound_rules["hidden"].remove(key)
        self.sound_save()

    def sound_show_all(self):
        """Bring back all hidden boxes."""
        self.sound_rules["hidden"].clear()
        self.sound_save()

    def sound_rename(self, key):
        """Another name for a box, only in this graph. Without a name it gets its own one back."""
        own = self.sound_world.boxes.get(key)
        name = self.ask_name("Rename", self.sound_name(key), f"The name in the sound graph{f' for {own.label}' if own else ''}. Leave it empty for its own name.", "Rename", empty=True)
        if name is None:
            return
        name = sound_graph.clean(name)
        if name and not (own and name == own.label):
            self.sound_rules["called"][key] = name
        else:
            self.sound_rules["called"].pop(key, None)
        self.sound_save()

    def sound_rename_port(self, key, side, channel):
        """Another name for a port, only in this graph."""
        from .sound_canvas import port_name
        item, at = self.sound_canvas.boxes[key], f"{sound_items.base(key)}\t{side}\t{channel}"
        names, own = self.sound_rules["ports"], port_name(item, side, channel)
        name = self.ask_name("Rename port", names.get(at, own), f"Leave it empty for its own name, {own}.", "Rename", empty=True)
        if name is None:
            return
        name = sound_graph.clean(name)
        if name and name != own:
            names[at] = name
        else:
            names.pop(at, None)
        self.sound_save()

    def sound_usual(self, key):
        """Make a device the one that everything uses which nobody has connected by hand."""
        node = next((n for n, c in self.sound_world.boxes[key].nodes.items() if c.startswith("Audio/")), None)
        name = self.sound_name(key)
        self.bg(lambda: subprocess.run(["wpctl", "set-default", str(node)], capture_output=True, text=True, check=True), lambda _x: (self.say(f"{name} is the usual device now"), self.sound_refresh()),
                failed=lambda e: self.message(f"{name} can't be the usual device.", (getattr(e, "stderr", "") or str(e)).strip()))

    def sound_fallback(self):
        self.sound_rules["fallback"] = not self.sound_rules["fallback"]
        self.sound_save()

    # -- the mixer -----------------------------------------------------------

    def sound_loud(self, item, volume=None, muted=None):
        """The volume of one box: of a device, or of one thing that a VM or program plays."""
        self.sound_moved = GLib.get_monotonic_time()
        cmds = [] if volume is None else [["wpctl", "set-volume", str(item.node), f"{volume:.3f}"]]
        if muted is not None:
            cmds.append(["wpctl", "set-mute", str(item.node), str(int(muted))])
        self.bg(lambda: [subprocess.run(c, capture_output=True, check=False) for c in cmds])

    def sound_level(self, a, b, volume=None, muted=None, delay=None, save=False, mixer=False):
        """The volume, silence or delay of one cable. mixer: the mixer shows the new value already. While a slider moves, its filter is set directly and the file is written a moment later."""
        r = self.sound_rules
        if (volume is not None or delay is not None) and sound_graph.is_notes((self.sound_lines.get((a, b)) or ((),))[0]):
            self.say("This cable carries MIDI notes, which have no volume and no delay. Mute works")
            return
        if not mixer:
            self.sound_shows = None             # so that the mixer is built again with the new value
        r["levels"].setdefault(sound_graph.pair(a, b), [1.0, False, 0])
        if not r["all_to"]:
            for key, side in ((a, "out"), (b, "in")):        # a cable that PipeWire made by itself becomes one of ours
                sound_graph.hold(r, self.sound_world, key, side)
            if not any((c["from"], c["to"]) == (a, b) for c in r["cables"]):
                sound_graph.connect(r, self.sound_world, a, b, sorted(self.sound_lines.get((a, b), (None,))[0] or ()) or None)
        sound_graph.set_level(r, a, b, volume, muted, delay)
        loop = self.sound_world.loops.get(sound_graph.loop_name(a, b))
        if volume is not None and loop and loop["node"]:
            self.bg(lambda: subprocess.run(["wpctl", "set-volume", str(loop["node"]), f"{volume:.3f}"], capture_output=True, check=False))
        if getattr(self, "sound_later", 0):
            GLib.source_remove(self.sound_later)
            self.sound_later = 0
        if save:
            self.sound_save()
            return

        self.sound_write_later()
        self.sound_canvas.queue_draw()

    def sound_write_later(self):
        """Write the rules a moment after the last move of a slider, and not with each one."""
        if getattr(self, "sound_later", 0):
            GLib.source_remove(self.sound_later)

        def write():
            self.sound_later = 0
            self.sound_save()
            return False
        self.sound_later = GLib.timeout_add(250, write)

    def sound_mixer(self):
        """Fill the panel for what is selected. Not anew while the same things are connected, because somebody may be holding one of the sliders."""
        canvas = self.sound_canvas
        if canvas is None:
            return
        what = self.sound_chosen()
        item = canvas.boxes.get(next(iter(canvas.selected))) if isinstance(what, str) else None
        mine = sorted(k for k in self.sound_lines if k == what or what in k) if what else []
        if item:                                # a VM or program has a box for what it plays and one for what it records, and each shows its own cables
            mine = [k for k in mine if item.group not in ("play", "record") or k[item.group == "record"] == what]
        shows = (what, tuple(mine), item and (item.key, item.node, item.loud, item.label, item.default), id(self.sound_entry(what)) if item else 0)
        if shows == self.sound_shows:
            if self.sound_slider and item and GLib.get_monotonic_time() - self.sound_moved > 2_000_000:     # something else changed the volume
                scale, tick = self.sound_slider
                scale.quiet = tick.quiet = True
                scale.set_value(item.volume * 100)
                tick.set_active(item.muted)
                scale.quiet = tick.quiet = False
            return
        self.sound_shows, self.sound_slider = shows, None
        clear(self.sound_mix)

        def put(w):
            self.sound_mix.pack_start(w, False, False, 0)
        if not what:
            put(label("Select a box in the graph", "section"))
            put(label(HINT, "patch-dim"))
            self.sound_mix.show_all()
            return
        grid = Gtk.Grid(row_spacing=4, column_spacing=12)

        def line(n, words, volume, muted, change, silence, delay=None, late=None, cut=None):
            """One line of the mixer. change, silence and late are called with the new value."""
            name = Gtk.Label(label=words, xalign=0, ellipsize=Pango.EllipsizeMode.END, tooltip_text=words)
            scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, sound_graph.LOUDEST * 100, 1)
            scale.set_value((volume or 0) * 100)
            scale.set_size_request(130, -1)       # it grows with the window. A larger one would push the right half of the page out of a window of the usual size
            scale.set_hexpand(True)
            scale.set_value_pos(Gtk.PositionType.RIGHT)
            scale.connect("format-value", lambda _w, v: f"{v:.0f} %")
            scale.add_mark(100, Gtk.PositionType.BOTTOM, None)
            scale.get_accessible().set_name(f"Volume, {words}")
            scale.connect("value-changed", lambda w: getattr(w, "quiet", False) or change(w.get_value() / 100))
            tick = OnOff("Mute", muted)
            tick.connect("toggled", lambda w: getattr(w, "quiet", False) or silence(w.get_active()))
            grid.attach(name, 0, 3 * n, 4, 1)          # above the slider, because names can be long
            # The slider has a line with only Mute beside it, so that it is long enough to be moved precisely
            if volume is not None:              # MIDI has none
                grid.attach(scale, 0, 3 * n + 1, 3, 1)
            grid.attach(tick, 3, 3 * n + 1, 1, 1)
            if late:
                spin = Gtk.SpinButton.new_with_range(0, sound_graph.LATEST, 1)
                spin.set_width_chars(4)
                spin.set_value(delay)
                spin.set_tooltip_text("Lets this sound come later, so that it fits another one that travels a longer way.")
                spin.get_accessible().set_name(f"Delay in milliseconds, {words}")
                spin.connect("value-changed", lambda w: late(w.get_value_as_int()))
                if volume is not None:
                    grid.attach(Gtk.Label(label="Delay, ms", xalign=1, hexpand=True), 0, 3 * n + 2, 1, 1)
                    grid.attach(spin, 1, 3 * n + 2, 2, 1)
                grid.attach(button("Remove", cut), 3, 3 * n + 2, 1, 1)
            return scale, tick
        name = self.sound_name
        put(label(item.label if item else f"{name(what[0])}  →  {name(what[1])}", "section"))
        n = 0
        if item:
            put(label(f"{item.words} · {item.fact.get('state', 'off')}", "patch-dim"))
            made = self.sound_entry(what)       # its own controls come first, because they are what it was added for
            if made and (parts := self.sound_controls(made, self.sound_shown.boxes[what])):
                put(parts)
            if item.loud and item.here:
                self.sound_slider = line(0, "Volume", item.volume, item.muted, lambda v: self.sound_loud(canvas.boxes.get(item.key, item), v), lambda on: self.sound_loud(canvas.boxes.get(item.key, item), muted=on))
                n = 1
        for a, b in mine:
            v, m, d = sound_graph.level(self.sound_rules, a, b)
            words = "This cable" if not item else f"Cable to {name(b)}" if a == what else f"Cable from {name(a)}"
            line(n, words, None if sound_graph.is_notes(self.sound_lines[a, b][0]) else v, m, lambda v, a=a, b=b: self.sound_level(a, b, v, mixer=True), lambda on, a=a, b=b: self.sound_level(a, b, muted=on, save=True, mixer=True), d,
                 lambda ms, a=a, b=b: self.sound_level(a, b, delay=ms, mixer=True), lambda a=a, b=b: self.sound_cut(a, b))
            n += 1
        put(grid)
        if item and item.here:
            f = item.fact
            put(label(f"id {item.node} · serial {f['serial']}\nname: {f['name']}\nclass: {f['class']}" + (f"\napp: {f['app']}" if f["app"] else ""), "patch-dim"))
        self.sound_mix.show_all()

    # -- in a VM's own Sound page ----------------------------------------------

    def sound_places_box(self, name):
        """Where a VM plays and what it hears, as words, with the way to change it."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        words = label("Looking at the sound…", "dim-label")
        box.pack_start(label("What it plays on and hears", "section"), False, False, 0)
        box.pack_start(words, False, False, 0)
        key = "vm:" + sound_graph.clean(name)
        box.pack_start(row(button("Open the sound graph", lambda: self.go(f"soundgraph|{key}"))), False, False, 0)

        def show(world):
            rules = sound_graph.load()
            plays, hears = (sound_graph.where(world, rules, key, side) for side in ("out", "in"))
            usual = f"the usual device of {HOST}, as soon as it runs"
            words.set_text(f"Plays on: {', '.join(plays) or (usual if f'out:{key}' not in rules['held'] else 'nothing')}\n"
                           f"Hears: {', '.join(hears) or (usual if f'in:{key}' not in rules['held'] else 'nothing')}")
        self.bg(lambda: sound_graph.read_world(sound_graph.dump(), listen.owner), lambda w: box.get_parent() and show(w), failed=lambda e: box.get_parent() and words.set_text(str(e)))
        return box

    # -- other computers -------------------------------------------------------

    def page_soundshare(self):
        """Which speakers and microphones travel between computers. The settings are those of Patchwire."""
        from . import patchwire
        cfg = patchwire.load()
        p = Page("Sound of other computers", "Computers that run Spaghetti Patch, on Windows or Linux, and those with virtual-virtman find each other in the home network. The speakers and microphones that they "
                 "share are boxes in the sound graph, and every program here can use them.")
        found = p.add_row(label("Looking…"))
        f = p.add_row(Form())
        f.check("use", "Use what they share", cfg["use"])
        f.check("share", "Share the sound devices of this computer", cfg["share"], "Without a password, everybody in this network who runs Spaghetti Patch can then use them, microphones included. "
                "The sound is not encrypted on its way.")
        f.check("share_out", "Speakers and headphones: others can play here", cfg["share_out"])
        f.check("share_in", "Microphones: others can listen to them", cfg["share_in"])
        f.check("share_mon", "Copies: others can listen to whatever this computer plays", cfg["share_mon"], "“Point everything to…” on another computer brings this along.")
        f.entry("password", "Password", cfg["password"], "The same on all computers. One with another password is refused.", secret=True)
        f.entry("name", "Name of this computer", cfg["name"])
        f.spin("latency", "Delay of arriving sound, ms", cfg["latency"], 10, 300, hint="More helps when the sound breaks off, mostly over Wi-Fi. Less is better for live music, over a cable.")
        f.entry("manual", "Computers that aren't found", ", ".join(cfg["manual"]), "Their addresses, such as 192.168.1.20, with commas between them.")

        def save():
            new, before = patchwire.load(), cfg["share"]
            a = f.answers()
            new.update({k: a[k] for k in ("use", "share", "share_out", "share_in", "share_mon", "password", "latency")}, name=a["name"] or new["name"],
                       manual=["%s:%d" % patchwire.split_host(x) for x in a["manual"].replace(",", " ").split()])
            patchwire.save(new)
            self.bg(lambda: sound_keeper.start(self.sound_kept()), failed=lambda e: self.message("The service virtmenu-sound didn't start.", str(e)))
            cfg.update(new)
            self.say("Saved")
            if new["share"] != before and sound_keeper.firewall_on():
                self.sound_firewall(new["share"])
        p.add_row(row(button("Save", save, "suggested-action"), button("Back to the sound graph", lambda: self.go("soundgraph"))))
        p.add_row(label("For a Windows PC or VM, install Spaghetti Patch for Windows there and choose what it shares. A Bluetooth headset can stay paired with one computer and serve all of them.", "dim-label"))
        p.heading("What happened")
        said = p.add_row(label(""))

        def look():
            st = sound_keeper.status()
            if not found.get_parent():
                return False
            if st.get("busy"):
                found.set_text("Spaghetti Patch itself is open here and does this work. If it says that its port is in use, close it and open it again.")
            else:
                lines = [f"{x['name']}: " + (f"connected, {x['devices']} devices" if x["up"] else x["status"]) for x in st.get("peers", ())]
                lines += [f"{g['name']} is {', '.join(g['using'])} here" for g in st.get("guests", ()) if g["using"]]
                found.set_text(sound_graph.clean(st.get("error", "")) or "\n".join(map(sound_graph.clean, lines)) or ("No other computer found yet." if st else "The service virtmenu-sound doesn't run yet."))
            said.set_text("\n".join(st.get("log", ())[-12:]) or "Nothing yet.")
            return True
        p.after_show = [lambda: self.bg(lambda: sound_keeper.start(self.sound_kept()), failed=lambda e: log.info("The sound graph's service: %s", e)), look, lambda: self.every(2, look)]
        return p

    def sound_firewall(self, on):
        """This computer has a firewall, which keeps others out until the port is open."""
        if self.ask("Open the port for shared sound?" if on else "Close the port for shared sound?",
                    f"This computer's firewall is on. virtual-virtman {'lets' if on else 'no longer lets'} home networks and VMs through to port {sound_keeper.PORT}, TCP and UDP. Nothing else of the firewall changes.",
                    "Open it" if on else "Close it"):
            self.root_steps("Changing the firewall", [(["sound-port", "on" if on else "off"], None)], lambda _o: None)
