"""The page "Speed test", which opens from Move Programs. What it does is in speed.py and speed_host.py.

It plays a made-up film on a VM's monitor, shows how long each step takes here and at best, and chooses the way that suits films there. The result and the choice are saved as soon as the test is finished, without a press. A button goes back to the way from before.

The test belongs to the window and not to the page: it goes on, and saves, while the person opens other pages or loads the computer as hard as they like. The page only shows how far it is."""
import os
import queue
import time

from gi.repository import GLib, Gtk

from . import core, desk_more, gpu, jpeg, programs, speed, speed_desk, speed_host
from .cards import file_card
from .lend_pages import DESK, through_desk
from .ui import BETWEEN, Page, button, label, narrow, row

ALONE = "alone"                                 # stands for the imitated VM in the list
WATCHED = 60                                    # seconds that a real film is watched
INTRO = "Shows how fast pictures get to a VM's monitor on this computer, and how much slower that is than on a premium computer. Memory and disk are tested, too. It takes about a minute, and the results stay on this computer. When it has finished, it is saved, and the best way for films is chosen. It goes on while you open other pages or programs."
ON_A_MONITOR = "A made-up film plays there during the test. After that, a window plays one through this computer's desktop, first with this monitor alone and then with the monitors of all VMs, which become a part of the desktop for a moment. What virtual-virtman shows there now ends, and programs that you moved there come back to this computer's monitors. Save your work in them first."
ON_NONE = "This needs no VM: a small program stands in for it. It shows what this computer can do, but not how fast the VM and its network card are."


class SpeedPages:
    speed_result = None                         # the last result, which stays when the page is left and opened again
    speed_seen = None                           # the last film that was watched: (what was seen, its file), as speed_result
    speed_job = None                            # {"stop": whether to end} of the test that runs now, or None
    speed_said = ""                             # how far it is, or how it ended
    speed_page = None                           # draws the open page anew: speed_page(results: whether these changed, too). None while another page is open
    speed_before = None                         # the way for films that counted before a test chose another one, for the button that goes back. None when no test did
    speed_best = None                           # the result of a faster computer that serves as the best case, or None for the calculated one

    def speed_places(self):
        """[(key, name, guest or None, number of the monitor)] of what can be tested now."""
        out = [(ALONE, "This computer alone, with an imitated VM", None, 0)]
        for v in self.data[gpu.URI]["vms"] if isinstance(self.data.get(gpu.URI), dict) else []:
            if v["state"] != "running" or not self.lender:
                continue
            try:
                guest = self.lender.guests.get(self.in_vm_address(v["uuid"]))
            except (KeyError, core.HostError, core.libvirt.libvirtError):
                continue                        # it has just ended
            for n, m in enumerate(guest.monitors if guest else []):
                out.append((f"{v['uuid']}|{n}", f"{v['name']}, monitor {n + 1}: {m.width} x {m.height}" + (f", {m.name}" if m.name else ""), guest, n))
        return out

    def speed_tell(self, text, results=False):
        """Say how far the test is, on the page when it is open. In the window's thread."""
        self.speed_said = text
        if self.speed_page:
            self.speed_page(results)

    def speed_begin(self, job, done):
        """Run job(stopped, tell) off the window's thread, then done(what it returned), which saves, and returns the sentence for the end. No page is needed for any of it."""
        now = self.speed_job = {"stop": False}

        def over(text):
            self.speed_job = None
            self.speed_tell(text, True)
            if not self.speed_page:             # elsewhere, the line at the bottom of the window tells it
                self.say("Speed test: " + text)
        self.speed_tell("")
        self.bg(lambda: job(lambda: now["stop"], lambda text: self.speed_later(lambda: self.speed_tell(text + " …"))), lambda got: over(done(got)),
                failed=lambda e: over("The test was stopped." if isinstance(e, speed.Stopped) else f"The test did not work: {e}"))

    def speed_asked(self):
        """The VMs whose monitors may not become a part of the desktop. Asked before the test, once for each VM as on Move Programs. A question in the middle would wait for an answer while the person is busy
        elsewhere, and nothing would be saved."""
        no = set()
        for uuid in dict.fromkeys(x[0].split("|")[0] for x in self.speed_places() if x[0] != ALONE):
            fine = self.cfg["lend_ok"].get(uuid, [])
            if DESK in fine:
                continue
            name = self.vm(gpu.URI, uuid)["name"]
            if self.ask(f"Show This computer's desktop on a monitor of {name}?", through_desk(name), "Show it", danger=True):
                self.cfg["lend_ok"][uuid] = [*fine, DESK]
                self.save()
            else:
                no.add(uuid)
        return no

    def speed_desk(self, at, stopped, tell, no=()):
        """{"desk": what speed_desk.run() counted, "desk_why": why nothing}. at: the monitor, as in speed_places(). no: the VMs to leave out, see speed_asked(). Not from the window's thread, though the monitors are taken in it."""
        if why := desk_more.missing():
            return {"desk": [], "desk_why": why}
        if programs.how() != programs.READY:
            return {"desk": [], "desk_why": "GNOME doesn't let virtual-virtman move windows yet. Move Programs has the button for it."}
        if at[0].split("|")[0] in no:
            return {"desk": [], "desk_why": "You chose not to show this computer's desktop there."}
        ours = set()                            # the monitors that this test took. Those of Move Programs stay

        def rest(seconds):
            end = time.monotonic() + seconds
            while (left := end - time.monotonic()) > 0:
                if stopped():
                    raise speed.Stopped
                time.sleep(min(left, 0.05))

        def take(key):
            """In the window's thread, because it can ask the person first. That is why this waits without an end."""
            answer = queue.Queue()

            def now():
                try:
                    answer.put(self.speed_take(key or at[0], ours))
                except Exception as e:          # whatever it is, the other thread must not wait for ever
                    answer.put(e)
            self.speed_later(now)
            while True:
                try:
                    got = answer.get(timeout=0.1)
                except queue.Empty:
                    if stopped():
                        raise speed.Stopped from None
                    continue
                if isinstance(got, Exception):
                    raise OSError(str(got)) from got
                return got
        try:
            return {"desk": speed_desk.run(take, [x[0] for x in self.speed_places() if x[0] not in (ALONE, at[0]) and x[0].split("|")[0] not in no], rest, tell), "desk_why": ""}
        except OSError as e:
            return {"desk": [], "desk_why": str(e)}
        finally:
            self.speed_later(lambda: [loan.stop() for key in ours if (loan := self.lent.get(key, (None, None))[1])])

    def speed_take(self, place, ours):
        """Make this monitor of a VM a part of the desktop, as Move Programs does. place: "uuid|number". ours: gets it, unless it was one already. Returns (its loan, how many there are now)."""
        uuid, n = place.split("|")
        key = uuid, int(n)
        what, loan = self.lent.get(key, (None, None))
        if what != DESK:
            guest = self.lender and self.lender.guests.get(self.in_vm_address(uuid))
            if not guest or key[1] >= len(guest.monitors):
                raise OSError("The helper in the VM doesn't answer now.")
            self.lent_around.add(key)
            loan = self.lend_now(uuid, self.vm(gpu.URI, uuid)["name"], key[1], guest.monitors[key[1]], DESK, again=True)
            if not loan:
                raise OSError(self.lent_over.get(key) or "The monitor stays as it is.")
            ours.add(key)
        return loan, sum(w == DESK and x.on for w, x in self.lent.values())

    def page_speed(self):
        p = Page("Speed test", INTRO)
        self.start_lending()                    # the helpers in the VMs tell which monitors there are
        state = {"places": []}
        where, note, said = Gtk.ComboBoxText(), label(""), label("")
        folder = Gtk.Entry(text=os.path.expanduser("~"), width_chars=30, tooltip_text="A file of 256 MB is written there for a moment and deleted again")
        results = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=BETWEEN)

        def look():
            """Follow the VMs, which come and go. Not during a test: that asks every VM, which costs time, and a new list would be drawn."""
            if self.speed_job and state["places"]:                  # the page can be opened during a test. Then the list is made once
                return True
            now = self.speed_places()
            if [x[:2] for x in now] != [x[:2] for x in state["places"]]:
                kept = where.get_active_id()
                where.remove_all()
                for key, name, _g, _n in now:
                    where.append(key, name)
                where.set_active_id(kept if kept in [x[0] for x in now] else now[-1][0] if len(now) == 2 else ALONE)
            state["places"] = now               # also when only a guest is another one, because its VM connected again
            return True

        def pressed():
            """The blue button starts the test, or ends the one that runs."""
            if not self.speed_job:
                start()
            elif not self.speed_job["stop"]:
                self.speed_job["stop"] = True
                self.speed_tell("Stopping …")

        def drawn(new_results):
            """What App knows about the test, on this page."""
            said.set_text(self.speed_said)
            go.set_label("Stop" if self.speed_job else "Start the test")
            if new_results:
                show()

        def left(_w):
            if self.speed_page is drawn:        # not when the page was opened anew, and that one shows it already
                self.speed_page = None

        def start():
            at = next((x for x in state["places"] if x[0] == where.get_active_id()), state["places"][0])
            no = self.speed_asked() if at[2] else ()
            path = os.path.expanduser(folder.get_text().strip()) or os.path.expanduser("~")

            def job(stopped, tell):
                films = (lambda: speed.run(at[2], at[3], tell, stopped)) if at[2] else (lambda: speed.alone(say=tell, stopped=stopped))
                result = speed.with_host(path, films, tell, stopped)
                if at[2]:
                    result.update(self.speed_desk(at, stopped, tell, no))
                return result, kept(result)

            def done(got):
                """Finished, so all of it is saved: job() has written the file, and here the best way is chosen."""
                self.speed_result = got
                self.speed_before = None        # a way back belongs to one test. The one before is over
                way, now = fitting(got[0]), self.cfg["desk_way"]
                if way and way != now:
                    self.speed_before = now
                    use(way)
                return done_text(got, way)
            self.speed_begin(job, done)

        def kept(result):
            """Write it to its file, and return the path. "" when that fails, for example on a full disk: a minute of testing must not be lost for that, so the page shows the result all the same."""
            try:
                return speed.save(result)
            except OSError:
                return ""

        def fitting(result):
            """The way to choose after this test, or "". Without a VM, the network card is missing in the comparison, and that is what decides. And after a test that was cut short, not all ways were compared. So such tests choose nothing."""
            return speed.advised(result) if result["where"] != "an imitated VM" and not result.get("cut") else ""

        def done_text(got, way):
            """What was saved, in the line below the buttons."""
            file = "The result is saved." if got[1] else "The result could not be written to a file. It is only shown here."
            if got[0].get("cut"):
                return f"The test ended early: {got[0]['cut']} {file} The way for films stays as it was."
            if not way:
                return file + (" The way for films stays as it was, because this test ran without a VM." if got[0]["where"] == "an imitated VM" else " The way for films stays as it was.")
            return f"{file} Chosen for films on all VMs' monitors: {dict(jpeg.WAYS)[way]}." + (" It counts at once." if self.speed_before is not None else " It was chosen before, too.")

        def watch():
            if self.speed_job:                  # one at a time, or they would measure each other
                self.speed_tell("A test is running. Stop ends it.")
                return

            def job(stopped, tell):
                # Said once. Seconds that count down would be drawn each time, on the same desktop that has to show the film
                tell(f"Watching memory, disk and processors for {WATCHED} seconds, until {time.strftime('%T', time.localtime(time.time() + WATCHED))}. Play your film now")
                w, end = speed_host.Watch(), time.monotonic() + WATCHED
                while time.monotonic() < end and not stopped():             # what was seen until a stop counts all the same
                    time.sleep(0.2)
                seen = w.end()
                # Kept as well, in a file of its own kind, which can't be taken for a test with a best case
                return seen, kept({"kind": "virtual-virtman watch", "version": 1, "when": time.strftime("%F %T"), "watched": seen}) if seen["seconds"] else None

            def done(got):
                self.speed_seen = got
                return "That was too short to say anything." if got[1] is None else "What was seen is saved." if got[1] else "What was seen could not be written to a file. It is only shown here."
            self.speed_begin(job, done)

        def clear():
            for w in results.get_children():
                w.destroy()

        def table(title, heads, lines):
            """One table. The first column takes the room, and numbers stand at the right of theirs."""
            results.pack_start(label(title, "section"), False, False, 0)
            grid = Gtk.Grid(column_spacing=18, row_spacing=4)
            for y, line in enumerate([heads, *lines]):
                for x, one in enumerate(line):
                    w = Gtk.Label(label=one, xalign=0 if x in (0, len(heads) - 1) else 1)
                    if not y:
                        w.get_style_context().add_class("dim-label")
                    grid.attach(w, x, y, 1, 1)
            results.pack_start(narrow(grid), False, False, 0)

        def show():
            clear()
            add = lambda text: results.pack_start(label(text), False, False, 0)
            if self.speed_seen and self.speed_seen[1] is not None:          # above the test's result, which stays
                seen, path = self.speed_seen
                results.pack_start(label("While you played a film", "section"), False, False, 0)
                for v in [speed_host.told(seen), *(speed_host.verdicts(None, seen) or ["Nothing points to a lack of memory, a slow disk or busy processors in this time."])]:
                    add(v)
                add(f"Saved in {path}" if path else "Not saved in a file")
            if not self.speed_result:
                results.show_all()
                return
            result, path = self.speed_result
            for v in speed_desk.verdict(result.get("desk") or []):
                add(v)
            add(speed.summary(result, self.speed_best))
            for v in speed_host.verdicts(result.get("host"), result.get("watched")):
                add(v)
            way = fitting(result)
            line = [button("Use a faster computer's result as the best case", other, tip="A file that this test wrote on another computer")]
            if self.speed_best:
                line.append(button("Calculate the best case again", lambda: (setattr(self, "speed_best", None), show())))
            if self.speed_before is not None:   # the test chose another way than the person had, so one press brings theirs back
                line.insert(0, button(f"Go back to {named(self.speed_before)}", back, tip="The way for films from before this test. For all VMs' monitors"))
            elif way and way != self.cfg["desk_way"]:               # another way was chosen since
                line.insert(0, button(f"Use {speed.WAYS[way].split(',')[0]} for films", lambda: (use(way), show()), "suggested-action", tip="For all VMs' monitors. The same as the buttons on Move Programs"))
            results.pack_start(narrow(row(*line)), False, False, 0)
            if result.get("desk"):
                table("A film in a window, through this computer's desktop: pictures a second", ("", "Drawn", "Handed over by GNOME", "Shown by the VM"), speed_desk.rows(result["desk"]))
            elif result.get("desk_why"):
                add(f"Not tested whether GNOME hands over every picture: {result['desk_why']}")
            for title, lines in speed.rows(result, self.speed_best):
                table(title, ("Milliseconds", "Here", "Best case", "Lost", "How sure the best case is"), lines)
            if result.get("host"):
                table("Memory and disk", ("", "Here", "Best case", "Times slower"), speed_host.rows(result["host"], speed.COPY))
                if result["host"]["disk_why"]:
                    add(f"The disk was not tested: {result['host']['disk_why']}.")
                add(speed_host.told(result["watched"]))
            if cost := speed.cost_told(result.get("cost")):
                add(cost)
            for w, why in result["skipped"].items():
                add(f"{speed.WAYS[w]}: not tested. {why}")
            add(speed.basis(self.speed_best) + " What GNOME needs to draw a window and the monitor's own time are not in these times.")
            add(f"{speed.about(result)}. " + (f"Saved in {path}" if path else "Not saved in a file"))
            results.show_all()

        def named(way):
            """Short, for a button."""
            return speed.WAYS[way].split(",")[0] if way else "choosing by itself"

        def back():
            way, self.speed_before = self.speed_before, None
            use(way)
            show()                              # now with the button that chooses the test's way

        def use(way):
            self.cfg.update(desk_way=way)
            self.save()
            self.speed_tell(f"Chosen: {dict(jpeg.WAYS)[way]}. It counts at once. Move Programs has the list with all ways.")

        def other():
            card = file_card("The result of a faster computer", p)
            for text, answer in (("Cancel", Gtk.ResponseType.CANCEL), ("Open", Gtk.ResponseType.OK)):
                card.add_button(text, answer)
            path = card.get_filename() if card.run() == Gtk.ResponseType.OK else None
            card.destroy()
            if path:
                try:
                    self.speed_best = speed.load(path)
                    show()
                except ValueError as e:
                    self.speed_tell(str(e))

        def chosen(*_a):
            note.set_text(ON_NONE if where.get_active_id() in (ALONE, None) else ON_A_MONITOR)
        go = button("Start the test", pressed, "suggested-action")
        where.connect("changed", chosen)
        p.add_row(label("Where to test"))
        p.add_row(row(where))
        p.add_row(note)
        p.add_row(label("Folder on the disk to test, for example the one with your VMs"))
        p.add_row(row(folder))
        p.add_row(narrow(row(go, button("Watch while I play a film", watch, tip="Tests nothing. It looks for a lack of memory, a slow disk and busy processors while you play a film as usual"),
                             button("Move Programs", lambda: self.go("programs")))))
        p.add_row(said)
        p.add_row(results)
        p.connect("destroy", left)              # the test goes on, and its end is saved. The page can be opened again to end it
        look()
        chosen()
        self.speed_page = drawn
        drawn(True)
        self.every(1, look)
        return p

    @staticmethod
    def speed_later(fn):
        """Do this in the window's thread. The page may be gone by then."""
        def now():
            fn()
            return False
        GLib.idle_add(now)
