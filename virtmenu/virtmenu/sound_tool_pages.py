"""What the sound graph can add: virtual devices, loops, equalizers and effects, with their controls, and recordings. What they are is in sound_tools.py."""
import math
import os
import signal
import subprocess

from gi.repository import Gio, GLib, Gtk

from . import sound_graph, sound_plugins, sound_tools
from .cards import Card, choose_path, yes_or_cancel
from .distro import HOST
from .ui import Form, Page, Table, OnOff, button, clear, label, row

WHY = {"speakers": "Programs and VMs can play on it like on any speakers. In the graph you lead that sound on to wherever you like, to several places, or into a recording.",
       "mic": "Programs and VMs can hear it like any microphone. What they hear is whatever you connect with it in the graph.",
       "loop": "Plays what one device takes in on another one, such as your own microphone in your headphones. A microphone that hears the speakers it plays on howls, so use headphones or turn it down first.",
       "eq": "Programs and VMs play on it, and it passes the sound on with the bass, middle and treble that you set. Its sliders appear when you click its box.",
       "clean": "A copy of a microphone without the noise around you. Choose it as the microphone in your programs, or connect it with a VM."}
USED = {"speakers": "Games", "mic": "Virtual microphone", "loop": "Loop", "eq": "Equalizer", "clean": "Cleaned microphone"}      # the names that are suggested


class SoundToolPages:
    """A part of the program's window, beside SoundGraphPages, whose rules and drawing it uses."""

    def sound_entry(self, key):
        """What the person added that has this box, or None."""
        return next((e for e in sound_tools.known(self.sound_rules["made"]) if sound_graph.made_key(e) == key), None)

    def sound_adds(self):
        """The menu of "Add…"."""
        return [(f"{sound_tools.TYPES[kind]}…", lambda kind=kind: self.sound_add(kind)) for kind in ("speakers", "mic")] + [None] + [
            (f"{sound_tools.TYPES[kind]}…", lambda kind=kind: self.sound_add(kind)) for kind in ("eq", "clean", "loop")] + [None, ("Effect on a cable…", self.sound_effect_where)]

    def sound_devices(self, listens):
        """The devices that something can listen to or play on: [(key, name)]. Speakers can be listened to as well, through the copy of what they play."""
        boxes = sorted(self.sound_world.boxes.items(), key=lambda x: self.sound_name(x[0]).lower())
        found = [(k, self.sound_name(k)) for k, b in boxes if k.startswith("dev:") and (b.kind == "mic" if listens else sound_graph.plays(self.sound_world, k))]
        if listens:
            found += [(k + ".monitor", f"What plays on {self.sound_name(k)}") for k, b in boxes if k.startswith("dev:") and b.kind == "out"]
        return [("", "The usual one"), *found]

    def sound_add(self, kind, old=None):
        """Ask for what is needed, and add it. old: the entry that is changed. Its box and cables stay."""
        old = old or {}
        dlg = Card(f"{'Change' if old else 'Add'}: {sound_tools.TYPES[kind]}", self)
        dlg.get_content_area().set_spacing(12)
        dlg.get_content_area().add(label(WHY[kind]))
        f = Form()
        f.entry("label", "Name", old.get("label") or USED[kind])
        if kind in ("loop", "clean"):
            # Without a microphone the usual one is a copy of what the speakers play, and a loop from there back to them would howl at once
            later = [("-", "Nothing yet, I connect it in the graph")] if kind == "loop" else []
            f.combo("from", "Takes its sound from", later + self.sound_devices(True), old.get("from", "-" if later else ""))
        if kind in ("loop", "eq"):
            f.combo("to", "Plays on", [d for d in self.sound_devices(False) if not old or d[0] != sound_graph.made_key(old)], old.get("to", ""))
        if kind == "loop":
            f.spin("delay", "Delay, ms", old.get("delay", 0), 0, 5000)
        if kind != "clean":
            f.spin("channels", "Channels", old.get("channels", 1 if kind == "mic" else 2), 1, 32, hint="2 for left and right, 6 for 5.1, 8 for 7.1.")
        dlg.get_content_area().add(f)
        if kind == "clean":
            dlg.get_content_area().add(label("It uses RNNoise, which knows what voices sound like." if sound_tools.rnnoise() else "It uses WebRTC, which comes with PipeWire. With the LADSPA plugin RNNoise installed, it uses that instead.", "dim-label"))
        yes_or_cancel(dlg, "Change" if old else "Add")
        dlg.show_all()
        said, a = dlg.run(), f.answers()
        dlg.destroy()
        if said != Gtk.ResponseType.OK:
            return
        entry = {**old, "name": old.get("name") or sound_tools.new_name(kind), "type": kind, **a, "label": sound_graph.clean(a["label"]) or sound_tools.TYPES[kind]}
        made = self.sound_rules["made"]
        if old:
            made[next(i for i, e in enumerate(made) if e.get("name") == old["name"])] = entry
            if any(old.get(k) != entry.get(k) for k in ("from", "to")):         # the new choice counts, and not a cable from before
                sound_graph.release(self.sound_rules, sound_graph.made_key(entry))
        else:
            made.append(entry)
        self.sound_rules["names"][sound_graph.made_key(entry)] = [entry["label"], sound_graph.made_kind(entry)]
        self.sound_shows = None
        self.sound_save()
        self.say(f"{entry['label']} {'was changed' if old else 'is in the graph now'}")

    def sound_drop(self, entry):
        """Remove what was added. What went through an effect goes straight on."""
        key = sound_graph.made_key(entry)
        if not self.ask(f"Remove {self.sound_name(key)}?", "What goes through it is connected directly then." if entry["type"] == "plugin" else "Its cables go with it. A program that uses it goes to the usual device.", "Remove"):
            return
        self.sound_rules["made"] = [e for e in self.sound_rules["made"] if e is not entry]
        sound_graph.take_out(self.sound_rules, key)
        if self.sound_canvas:
            self.sound_canvas.selected.clear()
        self.sound_save()

    # -- effects ---------------------------------------------------------------

    def sound_effect_where(self):
        """An effect belongs on a cable, so that one has to be chosen first."""
        chosen = self.sound_chosen()
        if isinstance(chosen, tuple):
            self.sound_effect(*chosen)
            return
        self.message("Which cable gets the effect?", "Click a cable with the right mouse button and choose “Insert plugin…”. The sound runs through the effect from then on, and you can put several on the same way.")

    def sound_effect(self, a, b):
        """Let the person choose one of the effects that this computer has."""
        self.say("Looking for effects…")
        self.bg(sound_plugins.scan, lambda found: self.sound_canvas and self.sound_pick_effect(a, b, found), failed=lambda e: self.message("The effects can't be listed.", str(e)))

    def sound_pick_effect(self, a, b, found):
        dlg = Card("Put an effect on the cable", self)
        box = dlg.get_content_area()
        box.set_spacing(10)
        box.add(label(f"From {self.sound_name(a)} to {self.sound_name(b)}. Its controls appear when you click the box of the effect."))
        search = Gtk.SearchEntry(placeholder_text="Search, such as reverb or compressor")
        box.add(search)
        lv2 = sound_plugins.lv2_works()
        kind = {"builtin": "Part of PipeWire", "ladspa": "LADSPA", "lv2": "LV2" if lv2 else "LV2, which the PipeWire here can't run"}
        rows = [((p["name"], kind[p["kind"]]), p) for p in found]
        table = Table(["Effect", "Kind"], rows, on_open=lambda _p: dlg.response(Gtk.ResponseType.OK), height=360)
        table.view.get_column(0).set_expand(True)
        table.select(0)

        def narrower(_w):
            words = search.get_text().lower().split()
            table.fill([r for r in rows if all(w in r[1]["name"].lower() for w in words)])
            table.select(0)
        search.connect("search-changed", narrower)
        box.pack_start(table, True, True, 0)
        box.add(label("More of them come with LADSPA packages, such as swh-plugins or lsp-plugins-ladspa.", "dim-label"))
        yes_or_cancel(dlg, "Put it on")
        dlg.show_all()
        said, plugin = dlg.run(), table.selected
        dlg.destroy()
        if said != Gtk.ResponseType.OK or plugin is None:
            return
        r, world = self.sound_rules, self.sound_world
        pairs = sorted(sound_graph.wanted(world, r).get((a, b)) or world.cables().get((a, b)) or [("FL", "FL"), ("FR", "FR")])
        ins, outs = sound_tools.fitting(plugin, pairs)
        entry = {"name": sound_tools.new_name("plugin"), "type": "plugin", "label": plugin["name"].partition(":")[0], "plugin": plugin, "ins": ins, "outs": outs, "values": {}}
        key = sound_graph.made_key(entry)
        r["made"].append(entry)
        r["names"][key] = [entry["label"], "fx"]
        links = [n for (p, q), n in world.links.items() if world.port_of.get(p, ("",))[0] == a and world.port_of.get(q, ("",))[0] == b]
        sound_graph.insert(r, world, a, b, key, ins, outs)
        self.bg(lambda: [subprocess.run(["pw-link", "-d", str(n)], capture_output=True, check=False) for n in links])       # a program may have made them that is no stream
        self.sound_first = key                  # its box is selected as soon as it is there
        self.sound_save()
        self.say(f"{entry['label']} is on the cable")

    def sound_controls(self, entry, box):
        """The sliders of what was added, for the mixer."""
        grid = Gtk.Grid(row_spacing=2, column_spacing=10)
        entry.setdefault("values", {})
        sliders = []

        def change(control, number):
            entry["values"][control] = number
            node = next(iter(box.nodes), None)
            if box.here and node is not None:
                self.bg(lambda: subprocess.run(sound_tools.set_command(entry, node, control, number), capture_output=True, check=False))
            self.sound_write_later()
        for i, c in enumerate(sound_tools.controls(entry)):
            low, high, now = c["min"], max(c["max"], c["min"] + 0.001), sound_tools.value(entry, c["name"], c["default"])
            if c.get("toggle"):
                w = OnOff(c["title"], now > 0)
                w.connect("toggled", lambda w, c=c: change(c["name"], float(w.get_active())))
                grid.attach(w, 0, i, 2, 1)
                sliders.append((c, w.set_active, bool))
                continue
            # A frequency from 10 to 20000 Hz needs a slider on which each octave has the same room, or all the bass would be within a hair
            octaves = low > 0 and high / low > 100
            there, back = (math.log, math.exp) if octaves else (float, float)
            span = there(high) - there(low)
            w = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, there(low), there(high), 1 if c.get("integer") and not octaves else span / 200)
            w.set_value(there(min(max(now, low), high)))
            w.set_size_request(170, -1)
            w.set_hexpand(True)
            w.set_value_pos(Gtk.PositionType.RIGHT)
            w.connect("format-value", lambda _w, v, c=c, back=back: f"{back(v):.{0 if c.get('integer') or abs(back(v)) >= 100 else 1 if abs(back(v)) >= 10 else 2}f} {c.get('unit', '')}".strip())
            w.get_accessible().set_name(c["title"])
            w.connect("value-changed", lambda w, c=c, back=back: change(c["name"], round(back(w.get_value()), 5)))
            if low <= c["default"] <= high:
                w.add_mark(there(c["default"]), Gtk.PositionType.BOTTOM, None)
            name = label(c["title"])
            name.set_max_width_chars(24)
            grid.attach(name, 0, i, 1, 1)
            grid.attach(w, 1, i, 1, 1)
            sliders.append((c, w.set_value, there))
        if not sliders:
            return None
        out = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        out.pack_start(grid, False, False, 0)
        out.pack_start(row(button("Everything as it was", lambda: [put(turn(c["default"])) for c, put, turn in sliders], tip="Sets all of these back to where they were when it was added")), False, False, 0)
        return out

    # -- recordings --------------------------------------------------------------

    def sound_record(self, key):
        """Ask where to, and record a box."""
        box = self.sound_shown.boxes.get(key) if self.sound_canvas else None
        if box is None:
            return
        dlg = Card(f"Record {box.label}", self)
        dlg.get_content_area().set_spacing(12)
        notes = any(c.startswith(sound_graph.MIDI) for c in box.outs)
        kinds = [*(sound_tools.FORMATS.items() if box.sounds else ()), *([(".mid", "MIDI, only its notes")] if notes else [])]
        f = Form()
        f.combo("ending", "Format", kinds)
        f.path("folder", "Folder", sound_tools.folder(), folder=True)
        f.entry("name", "File", sound_tools.file_name(box.label, ""), "Its ending comes from the format.")
        dlg.get_content_area().add(f)
        dlg.get_content_area().add(label("It goes on until you stop it under Recordings, also while virtual-virtman is closed. It takes the sound as it comes out of the box, before the volume of any cable.", "dim-label"))
        yes_or_cancel(dlg, "Record")
        dlg.show_all()
        said, a = dlg.run(), f.answers()
        dlg.destroy()
        if said != Gtk.ResponseType.OK:
            return
        path = os.path.join(os.path.expanduser(a["folder"]) or sound_tools.folder(), (a["name"].replace("/", "_") or sound_tools.file_name(box.label, "")) + a["ending"])
        if os.path.exists(path) and not self.ask("Write over that file?", f"{path} is there already. What it has now would be gone.", "Write over it", danger=True):
            return

        def start():
            os.makedirs(os.path.dirname(path), exist_ok=True)
            proc = subprocess.Popen(sound_tools.record_command(box, path, a["ending"] == ".mid"), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, start_new_session=True)
            try:
                raise OSError(proc.communicate(timeout=0.7)[1].strip() or "The program pw-record ended at once.")
            except subprocess.TimeoutExpired:   # it runs. Nobody reads what it says from here on, and it says nothing more
                return
        self.bg(start, lambda _x: (self.say(f"Recording {box.label}"), self.sound_refresh()), failed=lambda e: self.message("The recording didn't start.", str(e)))

    def sound_stop(self, records):
        """End recordings. pw-record completes the file when it is told to end."""
        for rec in records:
            try:
                pid = int(rec.get("pipewire.sec.pid") or 0)
                with open(f"/proc/{pid}/cmdline", encoding="utf-8", errors="replace") as f:
                    if sound_graph.RECORD in f.read():      # the number could belong to another program by now
                        os.kill(pid, signal.SIGTERM)
            except (OSError, ValueError):
                pass
        GLib.timeout_add(500, lambda: self.sound_refresh() and False)

    def page_soundrecord(self):
        """What is recorded now, and the recordings that are there."""
        p = Page("Recordings", "Any box of the sound graph can be recorded: a VM, a program, a microphone, or everything that some speakers play. Several at once work, too.")
        now = p.add_row(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8))
        ends = button("Stop all", lambda: self.sound_stop(self.sound_world.records.values()))
        p.add_row(row(button("Back to the sound graph", lambda: self.go("soundgraph")), ends, button("Open the folder", lambda: self.sound_open(sound_tools.folder())), button("Choose another folder to look into…", lambda: choose())))
        p.heading("What is there")
        there = p.add_row(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6))
        where, shown = [sound_tools.folder()], [None, None]

        def choose():
            found = choose_path("Recordings", self, folder=where[0])
            if found:
                where[0] = found
                look()

        def files():
            """(name, size, time) of the newest recordings."""
            try:
                with os.scandir(where[0]) as d:
                    out = [(e.name, e.stat().st_size, e.stat().st_mtime) for e in d if e.name.endswith((*sound_tools.FORMATS, ".mid")) and e.is_file()]
            except OSError:
                return []
            return sorted(out, key=lambda x: -x[2])[:200]

        def show(world, found):
            if not now.get_parent():
                return
            self.sound_world = world
            running = {rec.get("virtmenu.file") for rec in world.records.values()}
            ends.set_sensitive(bool(running))
            clear(now)
            for rec in world.records.values():
                path = rec.get("virtmenu.file", "")
                try:
                    size = GLib.format_size(os.path.getsize(path))
                except OSError:
                    size = "nothing yet"
                since = GLib.get_real_time() // 1_000_000 - int(rec.get("virtmenu.since") or 0)
                quiet = "" if any(b in {n for _i, n in rec["ports"]} for _a, b in world.links) else "  It is silent now." if rec.get("virtmenu.from") in world.boxes else "  It waits until that is here."
                now.pack_start(row(button("Stop", lambda rec=rec: self.sound_stop([rec])), label(f"●  {rec.get('node.description', '')},  {sound_tools.length(since)},  {size}.{quiet}\n{path}")), False, False, 0)
            if not running:
                now.pack_start(label("Nothing is recorded now. Click a box in the sound graph with the right mouse button and choose “Record…”.", "dim-label"), False, False, 0)
            now.show_all()
            rows = [x for x in found if os.path.join(where[0], x[0]) not in running]
            if [where[0], rows] != shown:       # only what changed is built anew, or a click could meet a button that is gone
                shown[:] = [where[0], rows]
                clear(there)
                for name, size, _t in rows:
                    there.pack_start(row(button("Play", lambda name=name: self.sound_open(os.path.join(where[0], name))), label(f"{name}   {GLib.format_size(size)}")), False, False, 0)
                if not rows:
                    there.pack_start(label(f"No recordings in {where[0]}", "dim-label"), False, False, 0)
                there.show_all()

        def look():
            if not now.get_parent():
                return False
            self.bg(lambda: (sound_graph.read_world(sound_graph.dump()), files()), lambda x: show(*x), failed=lambda e: now.get_parent() and (clear(now), now.add(label(f"PipeWire, the sound system of {HOST}, can't be asked: {e}")), now.show_all()))
            return True
        p.after_show = [look, lambda: self.every(1, look)]
        return p

    def sound_open(self, path):
        """Open a recording or a folder with the program that the person has for it."""
        try:
            if path == sound_tools.folder():
                os.makedirs(path, exist_ok=True)
            Gio.AppInfo.launch_default_for_uri(GLib.filename_to_uri(path), None)
        except (GLib.Error, OSError) as e:
            self.message("It can't be opened.", f"{path}\n{getattr(e, 'message', e)}")
