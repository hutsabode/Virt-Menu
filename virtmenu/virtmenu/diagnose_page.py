"""The page that finds out what is wrong with a VM: it listens, compares the VM with one that works, and offers to copy what matters. diagnose.py does the work."""
import time

from gi.repository import Gtk

from . import diagnose, gpu, listen, sound_test
from .details import system_of
from .ui import Form, Page, button, clear, label, row


class DiagnosePages:
    # VM -> what the listening or the test sound said last, when it was bad. It goes to the AI with the comparison, and is forgotten when the program closes
    heard = {}

    def page_wrong(self, uri, uuid, area="sound"):
        """The page. It is the same for every VM. What does not work for one of them is said when the person tries it. area: a key of diagnose.AREAS"""
        area = area if area in diagnose.AREAS else "sound"
        h, v = self.hosts[uri], self.vm(uri, uuid)
        p = Page("Find what's wrong", f"Compares {v['name']} with a VM that works well, and shows which settings may cause the problem. Nothing is changed before you approve it.")
        self.tried_row(p, uri, uuid)
        f = p.add_row(Form())
        kind = f.combo("area", "What is wrong?", [(k, a[1]) for k, a in diagnose.AREAS.items()], area)
        # Another problem means other settings to compare and maybe nothing to listen to, so the page is built again
        kind.connect("changed", lambda _w: f["area"] != area and self.go(f"wrong|{uri}|{uuid}|{f['area']}"))
        if area == "sound":
            self.test_rows(p, uri, uuid)
            self.listen_rows(p, uri, uuid)
        p.heading("Compare")
        result = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        others = [x for x in self.data[uri]["vms"] if x["uuid"] != uuid]
        if not others:
            p.add_row(label("There is no other VM to compare it with. A Debug report shows what the logs say.", "dim-label"))
        else:
            g = p.add_row(Form())
            choice = g.combo("good", "A VM where this works well", [(x["uuid"], x["name"]) for x in others], others[0]["uuid"])

            # The most similar VM is the best one to compare with. Finding it means reading every definition, so the page does not wait for it,
            # and it never overrules a choice that the person made in the meantime
            touched = []
            choice.connect("notify::popup-shown", lambda *_: touched.append(1))

            def order(uuids):
                if uuids and choice.get_parent() and not touched:
                    choice.set_active_id(uuids[0])
            self.bg(lambda: self.most_alike(h, uuid, [x["uuid"] for x in others], area), order, failed=lambda _e: None)
            go = button("Compare", lambda: self.compare_vms(uri, uuid, g["good"], area, result, go), "suggested-action")
            p.add_row(row(go))
            p.add_row(result)
        return p

    @staticmethod
    def most_alike(h, uuid, others, area):
        """The other VMs, the most similar first. Runs in the background."""
        roots = [(u, h.xml(u)) for u in others]
        best = diagnose.closest(h.xml(uuid), [r for _u, r in roots], area)
        return [next(u for u, r in roots if r is b) for b in best]

    def test_rows(self, p, uri, uuid):
        """The test sound. One button plays it on this computer and then in the VM, so the person starts nothing by hand. The other two play it on one side only.
        They are the same for every VM, and what stands in the way of one is said when it is pressed."""
        p.heading("Test the sound")
        p.add_row(label("virtual-virtman plays a short test sound by itself, first on this computer and then inside the VM: left, right, then both. While the VM plays, virtual-virtman listens to "
                        "this VM only, checks whether the sound arrives whole, and deletes the recording right away.", "dim-label"))
        results = {"here": label(""), "vm": label("")}

        def start(*sides):
            for b in buttons:                   # two test sounds at once would tell nothing
                b.set_sensitive(False)
            for w in results.values():
                w.set_text("")
            step(list(sides))

        def step(left):
            """Test the next side, and come back for the one after it."""
            if not buttons[0].get_parent():     # the person left the page, so nothing more is played
                return
            if not left:
                for b in buttons:
                    b.set_sensitive(True)
                return
            side = left.pop(0)
            where = "This computer" if side == "here" else "The VM"

            def over(text):
                if results[side].get_parent():
                    results[side].set_text(f"{where}: {text}")
                step(left)

            def done(result):
                text, wrong = result
                if side == "vm":                # the AI hears of it when the person compares
                    self.heard = {**self.heard, uuid: text if wrong else ""}
                over(text)
            results[side].set_text(f"{where}: the test sound is playing…")
            self.bg(work[side], done, f"Testing the sound of {'this computer' if side == 'here' else 'the VM'}", lambda e: over(str(e)))

        def vm():
            v = self.vm(uri, uuid)
            if v["state"] != "running":
                return "It is not running, so it can't play anything. Start it, then test again.", False
            return sound_test.in_vm(self.hosts[uri].dom(uuid), v["real"], uri == gpu.URI)
        work = {"here": sound_test.here, "vm": vm}
        buttons = [button("Test the sound", lambda: start("here", "vm"), "suggested-action"), button("Only this computer", lambda: start("here")),
                   button("Only the VM", lambda: start("vm"))]
        p.add_row(row(*buttons))
        for w in results.values():
            p.add_row(w)

    def listen_rows(self, p, uri, uuid):
        """The part that listens to the VM. It never starts by itself, because recording sound is something the person has to want."""
        p.heading("Listen")
        p.add_row(label("For a sound of your own: play it in the VM, then let virtual-virtman listen for 5 seconds. It hears only this VM, counts how often the sound breaks off, and deletes the recording right away.", "dim-label"))
        said = label("")

        def start():
            if uri != gpu.URI:                  # its sound is in the other computer's PipeWire
                said.set_text("virtual-virtman can only listen to VMs on this computer. You can still compare the settings.")
                return
            if self.vm(uri, uuid)["state"] != "running":
                said.set_text("This VM is off. Start it and play something, then press Listen again.")
                return
            go.set_sensitive(False)
            said.set_text("Listening…")
            name = self.vm(uri, uuid)["real"]   # QEMU carries libvirt's name of the VM, not the title that the person sees

            def over(text):
                if go.get_parent():             # the person may have left the page by now
                    go.set_sensitive(True)
                    said.set_text(text)

            def done(result):
                words, wrong = listen.told(result)
                self.heard = {**self.heard, uuid: words if wrong else ""}
                over(words)
            self.bg(lambda: listen.listen(name), done, "Listening to the VM", lambda e: over(str(e)))
        go = button("Listen", start)
        p.add_row(row(go))
        p.add_row(said)

    def compare_vms(self, uri, uuid, good, area, box, go):
        """List the differences to the VM good in box, those that the AI suspects first. go: the button, which waits meanwhile."""
        h, names = self.hosts[uri], {x["uuid"]: x["name"] for x in self.data[uri]["vms"]}
        mine, theirs = names.get(uuid, "this VM"), names.get(good, "the other VM")
        size, signs = self.model(), self.heard.get(uuid, "") if area == "sound" else ""
        clear(box)
        go.set_sensitive(False)
        wait = label("Comparing…" + (" The AI looks at the differences, which can take a minute or two." if size else ""))
        box.pack_start(wait, False, False, 0)
        box.show_all()
        if size:
            self.need_engine()

        def work():
            root, other = h.xml(uuid), h.xml(good)
            found, picked, trouble = diagnose.differences(root, other, area), [], ""
            if size and found:
                try:
                    picked = self.engine.pick_cause(size, area, signs, found, system_of(root)[1])
                except Exception as e:          # the list is useful without the AI
                    trouble = str(e)
            return found, picked, trouble

        def show(result):
            if not box.get_parent():
                return
            go.set_sensitive(True)
            clear(box)
            self.show_differences(box, uri, uuid, mine, theirs, *result)
            box.show_all()

        def failed(e):
            if box.get_parent():
                go.set_sensitive(True)
                wait.set_text(f"The VMs could not be compared: {e}")
        self.bg(work, show, "Comparing the VMs", failed)

    def show_differences(self, box, uri, uuid, mine, theirs, found, picked, trouble):
        """The result. found: all differences. picked: those that the AI suspects. trouble: why it did not answer. All words come from
        the program, and the AI only chooses what is ticked."""
        def add(w):
            box.pack_start(w, False, False, 0)
        if not found:
            add(label(f"{mine} and {theirs} have the same settings for this. The cause is somewhere else, for example in the system inside the VM. A Debug report can help."))
            return
        if picked:
            add(label("The AI suspects these settings. That is a guess, so check whether the problem is gone afterwards."))
        elif trouble:
            add(label(f"The AI did not answer, so this is the plain list. {trouble}", "caution"))
        elif self.model():
            add(label("The AI finds none of these differences likely."))
        ticks = []                              # (check box, difference) for each one that can be copied

        def line(d, on):
            text = d.text(mine, theirs)
            if d.copies:
                w = Gtk.CheckButton(active=on)
                w.add(label(text))
                ticks.append((w, d))
                w.connect("toggled", lambda _w: act.set_sensitive(any(t.get_active() for t, _d in ticks)))
            else:
                w = label("•  " + text + ". virtual-virtman doesn't copy this one, because it has to fit this VM. Change it on its own page.", "dim-label")
            return w
        act = button("Show the change…", lambda: self.try_settings(uri, uuid, theirs, [d for w, d in ticks if w.get_active()]), "suggested-action")
        # What the AI suspects is ticked. The rest stays within reach but folded away, because the guess can be wrong
        for d in picked:
            add(line(d, True))
        rest = [d for d in found if d not in picked]
        if rest:
            more = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            for d in sorted(rest, key=lambda d: not d.near):
                more.pack_start(line(d, False), False, False, 0)
            if picked:
                fold = Gtk.Expander(label=f"{len(rest)} other difference" + ("" if len(rest) == 1 else "s"))
                fold.add(more)
                add(fold)
            else:
                add(more)
        act.set_sensitive(any(w.get_active() for w, _d in ticks))
        if ticks:
            add(label(f"Tick what {mine} should take over from {theirs}. You see the change before it is saved, and can put it back on this page.", "dim-label"))
            add(row(act))

    def try_settings(self, uri, uuid, theirs, chosen):
        """Show the change that copies these settings, and remember what was there once it is saved."""
        before = []                             # filled when the change is worked out, which is before the person sees it

        def alter(root):
            before[:] = diagnose.copy_from(root, chosen)

        def saved(_r):                          # only now, so that a refused change leaves no trace
            self.cfg.setdefault("tried", {})[uuid] = dict(when=time.strftime("%-d %b, %H:%M"), like=theirs, names=[d.name() for d in chosen], before=before)
            self.save()
            if self.current.startswith(f"wrong|{uri}|{uuid}"):
                self.go(self.current)
            self.message("Saved.", "Shut the VM down and start it again, then see whether the problem is gone. If not, put the settings back on this page.", Gtk.MessageType.INFO)
        self.approve_settings(uri, uuid, f"Settings of {theirs}", alter, saved)

    def tried_row(self, p, uri, uuid):
        """What was copied last, and the way back. A guess that did not help should not stay in the VM."""
        tried = self.cfg.get("tried", {}).get(uuid)
        if not tried:
            return

        def forget(_r=None):
            self.cfg["tried"].pop(uuid, None)
            self.save()
            self.go(self.current)
        p.add_row(label(f"{tried['when']}: this VM took over from {tried['like']}: {', '.join(tried['names'])}. Did that help?"))
        p.add_row(row(button("Yes, keep them", forget),
                      button("No, put them back…", lambda: self.approve_settings(uri, uuid, "Settings as before", lambda r: diagnose.undo(r, tried["before"]), forget))))
