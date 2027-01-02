"""The page that chooses how a VM's sound reaches this computer, and the question about sound settings that don't fit. sound.py does the work."""
import copy
import os
import subprocess
import xml.etree.ElementTree as ET

from gi.repository import GLib, Gtk

from . import compare, core, debug, host_sound, sound
from .distro import HOST
from .gpu import URI
from .sound import LD_CONF, LD_TEXT, NAMES, change, current, found, least_lag, rows, survey
from .ui import BETWEEN, Options, button, label, pretty, row


class SoundPages:
    """The choice of a VM's sound, for existing and new VMs. Finding out what works here takes seconds, so that is done once in the background and
    kept."""
    surveying = False

    asking_sound = False                        # the question is being prepared or shown

    def ask_about_sound(self, uri):
        """Ask about one VM of this computer whose sound settings crackle or belong to another computer, whether virtual-virtman made it or not.

        This is called at every look at the VMs, so the next VM gets its turn after this one. Nothing is changed without a yes. A no is remembered
        with what was asked, so the same question never comes twice, and a different fault of the same VM can still be told."""
        h = self.hosts.get(uri)
        if h is None or self.asking_sound or self.busy_for_sound():
            return
        known = self.cfg.setdefault("sound_asked", {})
        uuid = next((u for u, wrong in h.sound_faults.items() if set(wrong) - set(known.get(u, ())) and self.vm(uri, u)), None)
        if uuid is None:
            self.offer_pipewire(uri)            # what is broken comes first
            return
        self.asking_sound = True

        def work():
            old = h.xml(uuid)
            return old, sound.mend(copy.deepcopy(old), system=uri == URI), sound.faults(old)

        def over(_r=None):
            self.asking_sound = False

        def show(got):
            old, new, wrong = got
            if not wrong or self.busy_for_sound():      # put right meanwhile, or the person began something else. Then the next look asks
                over()
                return
            name = old.findtext("name")
            before, after = (pretty(ET.tostring(x, encoding="unicode")) for x in (old, new))
            change_ = compare.Change(name, before, after, compare.check_xml, "xml", "The VM's definition in libvirt.")
            yes = compare.review(self, f"Change the sound settings of {name}?", " ".join(sound.FAULTS[w] for w in wrong) + " virtual-virtman can correct that in this VM's settings. "
                                 "A VM that runs now gets the change after it was shut down and started again. If you leave it, virtual-virtman won't ask about this again.",
                                 [change_], "Change it", refuse="Leave it as it is")
            known[uuid] = sorted({*known.get(uuid, ()), *wrong})
            self.save()
            if not yes:
                over()
                return

            def save():
                if pretty(ET.tostring(h.xml(uuid), encoding="unicode")) != before:     # never write over what somebody else changed meanwhile
                    raise core.HostError(f"The settings of {name} were changed by something else in the meantime, so nothing was saved. Its Sound page can still correct them.")
                h.define(ET.fromstring(change_.text))

            def failed(e):
                over()
                self.message(f"The sound settings of {name} were not changed.", str(e))
            self.bg(save, lambda _r: (over(), self.poll()), f"Changing the sound settings of {name}", failed)
        self.bg(work, show, failed=over)

    def pipewire_later(self, uri):
        """The VMs whose sound goes another way than PipeWire, and whose owner was not asked about that way yet. A VM that is being built is not finished."""
        known, h = self.cfg.setdefault("sound_asked", {}), self.hosts[uri]
        return [u for u, way in list(h.sound_ways.items()) if way and f"way {way}" not in known.get(u, ()) and self.vm(uri, u) and not (self.builds.get(u) or {}).get("running")]

    def sound_way_chosen(self, uuid, way):
        """The person decided about this way of sound for this VM, so there is no need to ask."""
        known = self.cfg.setdefault("sound_asked", {})
        known[uuid] = sorted({*known.get(uuid, ()), f"way {way}"})
        self.save()

    def offer_pipewire(self, uri):
        """Offer PipeWire for the VMs that don't have it, all in one window with a tick box for each, because there can be many at the first start.

        It is only offered where a test VM was really heard through PipeWire. A no counts for the way that the VM has now: when that changes later, for
        example because SPICE was turned off and the VM became silent, the question is a new one."""
        if uri != URI or not self.pipewire_later(uri):
            return
        if not found:                           # not tried yet. The next look at the VMs asks, when the result is there
            self.survey_sound(lambda: None)
            return
        if not found.get("pipewire", (False,))[0]:
            return
        self.asking_sound = True
        h = self.hosts[uri]

        def over(_r=None):
            self.asking_sound = False

        def work():
            out = []
            for u in self.pipewire_later(uri):
                old = h.xml(u)
                if way := sound.elsewhere(old):
                    out.append((u, way, old.findtext("name"), *(pretty(ET.tostring(x, encoding="unicode")) for x in (old, change(copy.deepcopy(old), "pipewire")))))
            return out

        def show(vms):
            if not vms or self.busy_for_sound():
                over()
                return
            changes = [compare.Change(name, old, new, compare.check_xml, "xml", "The VM's definition in libvirt.", key=u) for u, _way, name, old, new in vms]
            ways = {}
            for _u, way, name, *_ in vms:
                ways.setdefault(sound.ELSEWHERE[way], []).append(name)
            now = "\n".join(f"•  {', '.join(names)}: the sound {what}." for what, names in ways.items())
            yes = compare.review(self, "Let these VMs play through PipeWire?" if len(vms) > 1 else f"Let {vms[0][2]} play through PipeWire?",
                                 f"{now}\n\nPipeWire works on this computer. With it you hear a VM whenever it runs, however its screen is shown. A VM that runs now gets the change after it was shut "
                                 f"down and started again. {'What you untick' if len(vms) > 1 else 'If you leave it, it'} stays as it is, and virtual-virtman won't ask about that again.",
                                 changes, "Use PipeWire", refuse="Leave them as they are" if len(vms) > 1 else "Leave it as it is", tick=True)
            for u, way, *_ in vms:
                self.sound_way_chosen(u, way)
            take = [c for c in changes if yes and not c.skipped]
            if not take:
                over()
                return

            def save():
                """Each VM on its own, so that one that fails doesn't keep the others from their change."""
                wrong = []
                for c in take:
                    try:
                        if pretty(ET.tostring(h.xml(c.key), encoding="unicode")) != c.before:       # never write over what somebody else changed meanwhile
                            raise core.HostError("its settings were changed by something else in the meantime. Its Sound page can still do it.")
                        h.define(ET.fromstring(c.text))
                    except (core.HostError, core.libvirt.libvirtError) as e:
                        wrong.append(f"{c.title}: {e}")
                if wrong:
                    raise core.HostError("\n".join(wrong))

            def failed(e):
                over()
                self.poll()
                self.message("Not every VM was changed.", str(e))
            self.bg(save, lambda _r: (over(), self.poll()), "Setting the sound to PipeWire", failed)
        self.bg(work, show, failed=over)

    def busy_for_sound(self):
        """Whether a question would get in the way now: something is being done, another window waits for an answer, a VM fills the monitor, or an
        editor holds changes that were not saved."""
        windows = Gtk.Window.list_toplevels()
        return bool(self.jobs or self.full or self.cards or any(w.get_modal() and w.get_visible() for w in windows) or self.editor and self.editor.text != self.editor.original)

    def survey_sound(self, then, again=False):
        """Try every kind out in the background, once, and call then() when the results are there."""
        if found and not again:
            GLib.idle_add(lambda: then() and False)      # the form that asks is not finished yet
            return
        self.sound_waits = [*getattr(self, "sound_waits", []), then]
        if self.surveying:
            return
        self.surveying = True
        h = self.hosts[URI]

        def over(_r=None):
            self.surveying, waits, self.sound_waits = False, self.sound_waits, []
            for fn in waits:
                fn()
        self.bg(lambda: survey(h.open()), over, failed=lambda e: (debug.log.info("Sound could not be tried: %s", e), over()))

    def sound_box(self, uri, uuid, root):
        """How the sound of a VM reaches this computer: the choices, what is in the way of each, and the fix."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=BETWEEN, margin_top=12)
        box.pack_start(label("How its sound reaches you", "section"), False, False, 0)
        now, h = current(root), self.hosts[uri]
        if uri != URI:
            box.pack_start(label(f"{NAMES.get(now, 'Another way')}. PipeWire and JACK work for VMs of this computer's system connection."), False, False, 0)
            return box
        choice = Options((), now if now in NAMES else None)
        state = label("Trying out what works on this computer…", "dim-label")
        trouble = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)

        def show():
            if not box.get_mapped() and box.get_parent() is None:
                return
            choice.fill(rows())
            best = least_lag(found) if found else None
            state.set_text("" if not found else f"★ {NAMES[best]} has the least lag of those that work on this computer. Each was tried with a small test VM.")
            for c in trouble.get_children():
                c.destroy()
            for k, (ok, why, fix) in found.items():
                if not ok:
                    line = row(button(f"Fix {NAMES[k]}…", lambda k=k, f=fix: self.fix_sound(k, f, lambda: self.survey_sound(show, True)))) if fix else None
                    trouble.pack_start(label(f"{NAMES[k]}: {why}", "caution"), False, False, 0)
                    if line:
                        trouble.pack_start(line, False, False, 0)
            trouble.show_all()

        def save():
            kind = choice.get()
            if found.get(kind, (True,))[0] is False and not self.ask(f"Use {NAMES[kind]} all the same?", found[kind][1] + "\n\nThe VM may not start like this.", "Use it"):
                return
            if kind == "spice" and not any(g.get("type") == "spice" for g in h.xml(uuid).findall("devices/graphics")):
                self.message("SPICE is off", "First turn SPICE on under Display, Turn on or off, set up. Its sound travels with it.")
                return

            def saved(_r):
                self.sound_way_chosen(uuid, kind)
                if h.dom(uuid).isActive() and self.ask("Restart the VM now?", "The change takes effect when it starts the next time. It is shut down and started again. Save your "
                                                       "work in it first.", "Restart it"):
                    self.start_afresh(uri, uuid)
                else:
                    self.go(self.current)
            self.approve_settings(uri, uuid, f"Sound through {NAMES[kind]}", lambda r: change(r, kind), saved)
        choice.fill(rows())
        for w in (choice, state, trouble, row(button("Use this way", save, "suggested-action"), button("Check again", lambda: self.survey_sound(show, True)))):
            box.pack_start(w, False, False, 0)
        box.pack_start(self.sound_places_box(root.findtext("name")), False, False, 0)
        GLib.idle_add(lambda: self.survey_sound(show) and False)
        return box

    def host_sound_rows(self, box):
        """The sound of this computer itself: what carries it, and one button when something is to be done."""
        marks = {"ok": ("✓", "good"), "warn": ("!", "caution"), "note": ("•", None)}

        def show(found):
            for c in box.get_children():
                c.destroy()
            for level, title, detail in found["rows"]:
                mark, css = marks[level]
                box.pack_start(label(f"{mark}  {title}: {detail}", css), False, False, 0)
            names = {"switch": "Set up PipeWire…", "start": "Start PipeWire…", "again": "Start PipeWire again…"}
            acts = [button(names[found["fix"]], lambda: self.fix_host_sound(found["fix"], look), "suggested-action")] if found["fix"] else []
            if found["jack"]:
                acts.append(button("Set up JACK…", lambda: self.fix_sound("jack", "jack", look)))
            if found["quick"]:
                acts.append(button("Shorten the delay…" if found["quick"] == "on" else "Go back to the normal delay…", lambda: self.quick_sound(found["quick"] == "on", look)))
            if host_sound.before().get("remove"):
                acts.append(button("Go back to PulseAudio…", lambda: self.fix_host_sound("back", look)))
            box.pack_start(row(*acts, button("Check again", look)), False, False, 0)
            box.show_all()

        def look():
            self.bg(host_sound.look, lambda found: box.get_parent() and show(found), failed=lambda e: debug.log.info("This computer's sound could not be checked: %s", e))
        box.pack_start(label("Looking at the sound…", "dim-label"), False, False, 0)
        look()

    def quick_sound(self, on, then):
        """In a VM: a shorter wait before sound plays."""
        def old(path):
            try:
                with open(os.path.expanduser(path), encoding="utf-8") as f:
                    return f.read()
            except OSError:
                return None
        changes = [compare.Change(p, old(p), t if on else None, lambda t: "", "sh") for p, t in host_sound.QUICK.items()]
        why = ("Linux waits longer in a VM before it plays sound, so that nothing crackles. These files in your own settings shorten that. If the sound crackles afterwards, go back on this page."
               if on else "The files are removed, and Linux uses its own values for VMs again.")
        if compare.review(self, "Shorten the delay of the sound in this VM?" if on else "Go back to the normal delay?", why + " The sound system starts again right away.", changes, "Approve"):
            host_sound.set_quick(on, {c.title: c.text or host_sound.QUICK[c.title] for c in changes})
            self.bg(lambda: host_sound.in_session(host_sound.AGAIN), lambda _r: GLib.timeout_add(2500, lambda: then() and False), "Starting the sound system")

    def fix_host_sound(self, fix, then):
        """Set this computer's sound up. The person sees everything that is installed, removed and run, and agrees first."""
        def session(commands, end=()):
            def over(_r=None):
                found.clear()                   # what works for VMs is tried again
                GLib.timeout_add(2500, lambda: then() and False)
            self.bg(lambda: host_sound.in_session(commands, end), over, "Starting the sound system")

        if fix in ("start", "again"):
            commands = host_sound.START if fix == "start" else host_sound.AGAIN
            if self.ask("Start PipeWire?" if fix == "start" else "Start PipeWire again?", "virtual-virtman runs this in your session:\n\n" + "\n".join(commands) +
                        "\n\nSound that plays now stops for a moment. Programs that stay silent have to be started again.", "Start it"):
                session(commands)
            return
        on = fix == "switch"
        after = host_sound.AFTER_SWITCH if on else host_sound.AFTER_BACK

        def got(plan):
            text = "".join(f"{what} {', '.join(names)}.\n\n" for what, names in ((f"From {HOST}, this is installed:", plan["add"]), ("This is removed:", plan["remove"])) if names)
            if on:
                text = "Programs made for PulseAudio keep working: PipeWire answers them in its place.\n\n" + text
                if own := host_sound.own_settings():
                    text += f"These settings of PulseAudio were changed by hand and are not carried over, but they stay on the disk: {', '.join(own)}\n\n"
            text += "Then virtual-virtman runs this in your session:\n\n" + "\n".join(after) + "\n\nSound that plays now stops. Programs that stay silent have to be started again. " + (
                "You can go back on this page." if on and plan["remove"] else "")
            if self.ask("Set up PipeWire as this computer's sound system?" if on else "Go back to PulseAudio?", text.strip(), "Set it up" if on else "Go back"):
                self.root_steps("Setting up the sound", [(["sound-host", "on" if on else "off"], None)], lambda _o: session(after, ("pulseaudio",) if on else ("pipewire-pulse",)))
        self.bg(host_sound.switch_plan if on else lambda: host_sound.back_plan(host_sound.before()), got, "Working out what has to change")

    def fix_sound(self, kind, fix, then):
        """Make a kind of sound work on this computer, after the person agreed to exactly that."""
        if fix == "start":
            commands = "systemctl --user enable --now pipewire.socket pipewire.service wireplumber.service"
            if self.ask("Start PipeWire?", f"virtual-virtman runs this in your session:\n\n{commands}\n\nPipeWire is {HOST}'s own sound system. It then starts by itself every time you sign in.",
                        "Start it"):
                self.bg(lambda: subprocess.run(commands.split(), check=True, capture_output=True), lambda _r: GLib.timeout_add(1500, lambda: then() and False), "Starting PipeWire")
            return
        before = None
        if os.path.exists(LD_CONF):
            with open(LD_CONF) as f:
                before = f.read()
        why = ("Tells programs to find JACK in PipeWire. Without this line they look for a separate JACK server. "
               + ("" if os.path.exists(LD_TEXT.strip()) else f"The package pipewire-jack is installed from {HOST} first. ") + "Remove the file to undo it.")
        change_ = compare.Change(LD_CONF, before, LD_TEXT, lambda t: "" if t in (LD_TEXT, "") else "This file is written exactly as shown. Undo your edit, or cancel.", "sh")
        if compare.review(self, "Make JACK work through PipeWire?", why, [change_], "Approve"):
            self.root_steps("Setting up JACK", [(["sound-jack"], None)], lambda _o: then())
