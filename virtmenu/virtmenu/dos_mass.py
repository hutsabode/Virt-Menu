"""Mass Import: a DOSBox machine from each .zip file of a folder, at once.

The page first reads the list of contents of every .zip there and shows what would come of it: name, program and size. Nothing is made before the person presses Import. The same page then shows
how far it is, and at the end what came of each one. The work goes on when the person looks at another page. What is in a .zip, and which program is the likeliest, is in dos_files.py."""
import os
import re
import shutil

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

from . import distro, dos_files, dosbox  # noqa: E402
from .cards import choose_path  # noqa: E402
from .dos_file_list import size_of  # noqa: E402
from .ui import Page, Table, button, label, row  # noqa: E402

TICK, NAME, STATE = 0, 1, 3                     # columns of the list that change. The program stands before the state, because a long message there would push it out of sight
MADE = "Imported"


def plain(path):
    """A name for a machine from that of a .zip or folder, without (1990) and the like."""
    return re.sub(r"\s*[(\[].*?[)\]]", "", dos_files.title_of(path)) or "dos"


class Line:
    """One .zip in the list. plan: a dos_files.Plan. on: whether it is ticked. state: what the column State says. uuid: the machine that came of it."""

    def __init__(self, plan, before=""):
        """before: why it is probably here already. Such a one is not ticked, and the person can tick it."""
        self.plan, self.name, self.uuid = plan, plain(plan.path), ""
        self.state = before or plan.note or "Ready"
        self.on = not before and not plan.broken and bool(plan.run or plan.kind in dos_files.DRIVES)

    @property
    def order(self):
        """At the end, what needs a look comes first: what failed, then what was a guess."""
        return 0 if self.on and not self.uuid else 1 if self.uuid and not self.plan.sure else 2 if self.uuid else 3

    def cells(self):
        p = self.plan
        return ["1" if self.on else "0", self.name, p.run or (dos_files.WHAT[p.kind] if p.kind in dos_files.DRIVES else ""), self.state, size_of(p.size) if p.size else "", os.path.basename(p.path)]


class MassPages:
    """A part of the main window, see dos_pages.DosPages."""
    mass = None                                 # the one mass import there is: dict(path, phase: "look", "choose", "run" or "done", lines, at, all, stop, error, job)

    def dos_mass(self, path=""):
        """The button Mass Import. path: the folder with the .zip files, or a .zip in it. Without one the person chooses."""
        path = os.path.expanduser(path)
        path = path if os.path.isdir(path) else os.path.dirname(path) if os.path.isfile(path) else ""
        if self.mass and self.mass["phase"] == "run":
            self.go("dosmass")                  # one at a time, and that one shows how far it is
            return
        path = path or choose_path("Folder with .zip files", self, action=Gtk.FileChooserAction.SELECT_FOLDER, hidden=True)
        if path:
            self.mass_look(path)

    def mass_look(self, path):
        """Read what is in all .zip files of the folder. That is only the list in each of them, so hundreds take a few seconds."""
        if self.mass:
            self.mass["stop"] = True            # a look into another folder that still goes on
        mass = self.mass = dict(path=path, phase="look", lines=[], at=0, all=0, stop=False, error="")

        def work():
            zips = [x for x in dos_files.entries(path) if x.kind == "zip"]
            mass["all"], out = len(zips), []
            for x in zips:
                if mass["stop"]:
                    break
                out.append(dos_files.plan(os.path.join(path, x.name)))
                mass["at"] += 1
            return out

        def done(plans):
            machines = [m for m, _on in self.dos]
            sources, names = {m["source"] for m in machines if m["source"]}, {m["name"].lower() for m in machines}
            for p in plans:
                name = self.dos_letters(plain(p.path))
                mass["lines"].append(Line(p, "Imported before" if dosbox.source_of(p.path) in sources else "A machine with this name is there" if name.lower() in names else ""))
            mass["phase"] = "choose"
            self.mass_show(mass)

        def failed(e):
            mass.update(phase="choose", error=str(e))
            self.mass_show(mass)
        self.bg(work, done, failed=failed)
        self.go("dosmass")

    def mass_show(self, mass):
        """Show the page again after a phase has ended, if that is the open one."""
        if mass is self.mass and self.current == "dosmass":
            self.go("dosmass")

    def page_dosmass(self):
        """What the mass import is at: looking, the choice, the work, or the outcome."""
        mass = self.mass
        p = Page("Mass Import", "virtual-virtman makes a DOSBox machine from each .zip file that is ticked. If a .zip has a folder with its own name, that becomes drive C:. The .zip files stay as they are, and nothing is started.")
        if not mass:
            p.add_row(row(button("Choose a folder…", self.dos_mass, "suggested-action")))
            return p
        phase, lines = mass["phase"], mass["lines"]
        words, bar = p.add_row(label("")), Gtk.ProgressBar(no_show_all=True)
        p.add_row(bar)
        if phase == "look":
            def look():
                words.set_text(f"Looking into the .zip files: {mass['at']} of {mass['all']}")
                bar.set_visible(True)
                bar.set_fraction(mass["at"] / (mass["all"] or 1))
                return True
            look()
            self.every(0.2, look)
            return p
        if not lines:
            words.set_text(mass["error"] or f"There is no .zip file in {mass['path']}.")
            p.add_row(row(button("Choose another folder…", self.dos_mass, "suggested-action")))
            return p
        if phase == "done":
            lines.sort(key=lambda x: x.order)   # sorted() keeps the names in order within each

        def tick(line, on):
            if phase == "choose":               # afterwards, the ticks say what was asked for
                line.on = on
                fresh()

        def opened(line):
            if line.uuid:
                self.go(f"dosset|{line.uuid}")
            else:
                self.say(f"{os.path.basename(line.plan.path)}: {line.state}")
        table = Table(["Import", "Name", "Starts", "State", "Size", "File"], [(x.cells(), x) for x in lines], ticks={TICK: tick}, on_open=opened, height=300)
        p.add_row(table, True)

        def fresh():
            """Bring the lines and the words up to date. Only what has changed is written, so that the list stays where it is."""
            for r in table.store:
                for n, x in enumerate(r[table.n].cells()):
                    if n in (TICK, NAME, STATE) and r[n] != x:
                        r[n] = x
            ticked, made = [x for x in lines if x.on], sum(bool(x.uuid) for x in lines)
            if phase == "choose":
                free = shutil.disk_usage(_there(dosbox.home())).free
                need = sum(x.plan.size for x in ticked)
                words.set_text(f"{len(lines)} .zip files in {mass['path']}. {len(ticked)} are ticked. Unpacked they need about {size_of(need)}, and {size_of(free)} are free."
                               + (" That is not enough for all of them." if need > free else ""))
                go.set_label(f"Import {len(ticked)}")
            elif phase == "run":
                words.set_text(f"Stopping after {mass['now']}…" if mass["stop"] else f"{mass['at'] + 1} of {mass['all']}: {mass['now']}. You can use other pages meanwhile. Keep virtual-virtman open until this is done.")
                bar.set_visible(True)
                bar.set_fraction(mass["at"] / (mass["all"] or 1))
            else:
                bad, guesses = sum(x.order == 0 for x in lines), sum(x.order == 1 for x in lines)
                words.set_text(f"{made} imported{', then stopped' if mass['stop'] else ''}." + (f" {bad} were not imported." if bad else "") + (f" In {guesses} the program to start is a guess." if guesses else "")
                               + (" These are at the top. Double-click an imported one to change its program." if bad or guesses else " Double-click one to change its settings."))
            return True

        def every(on):
            for x in lines:
                x.on = on
            fresh()
        go = button("Import", lambda: self.mass_run(mass), "suggested-action")
        if phase == "choose":
            p.add_row(row(go, button("Select All", lambda: every(True)), button("Select None", lambda: every(False)), button("Another folder…", self.dos_mass)))
            p.add_row(label("The program to start is the .exe or .com in that folder, or else in the root directory of the .zip. With several, it is the one that fits the name best. Where that is a guess, you can change it afterwards in the machine's settings.", "dim-label"))
        elif phase == "run":
            p.add_row(row(button("Stop", lambda: mass.update(stop=True))))
            self.every(0.3, fresh)
        else:
            p.add_row(row(button("Look again", lambda: self.mass_look(mass["path"]), "suggested-action"), button("Another folder…", self.dos_mass)))
        fresh()
        return p

    def mass_run(self, mass):
        """Make the machines, one after the other. One that fails doesn't stop the others."""
        todo, taken = [x for x in mass["lines"] if x.on], {m["name"] for m, _on in self.dos}
        if not todo:
            self.say("Tick at least one .zip file first.")
            return
        for x in todo:                          # all names now, because two .zip files can lead to the same one
            wish = self.dos_letters(x.name)
            x.name = next(n for n in (wish, *(f"{wish}-{i}" for i in range(2, 99999))) if n not in taken)
            taken.add(x.name)
            x.state = "Waiting"
        mass.update(phase="run", at=0, all=len(todo), now=todo[0].name, stop=False)
        # Closing the window asks about whatever is in this list, and waits until it has stopped, see copies_may_close()
        job = self.image_job("Mass Import", "dosmass")
        job["loses"] = "If you close virtual-virtman now, the rest is not imported. What was imported stays."
        keys = distro.keyboard()[0]

        def stopped():
            return mass["stop"] or job["stop"]

        def work():
            for x in todo:
                if stopped():
                    x.state = "Not imported, because it was stopped"
                    continue
                mass["now"], x.state = x.name, "Working…"
                p = x.plan
                try:
                    x.uuid = dosbox.create({"name": x.name, "run": p.run, "source": dosbox.source_of(p.path)}, dosbox.fresh_conf(keys), fill=lambda where, p=p: dos_files.take_plan(p, where, stopped))
                    x.state = MADE + ("" if p.sure else f". {p.note}")
                except Exception as e:          # whatever is wrong with one .zip, the others still come
                    x.state = "Not imported, because it was stopped" if stopped() else str(e) or type(e).__name__
                mass["at"] += 1
                job["percent"] = 100 * mass["at"] / len(todo)

        def over(_result=None):
            mass["phase"], mass["stop"] = "done", stopped()
            job.update(running=False, text="Done.", percent=100)
            self.dos_look()
            self.mass_show(mass)

        def failed(e):
            mass["error"] = str(e)
            over()
        self.bg(work, over, f"Importing {len(todo)} .zip files", failed)
        self.go("dosmass")


def _there(path):
    """The path, or the nearest folder above it that is there already."""
    while not os.path.isdir(path):
        path = os.path.dirname(path)
    return path
