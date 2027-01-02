"""Known problems from the logs and what to do about them, as a list to pick from."""
import time

from gi.repository import GLib, Gtk

from . import assistant as ai
from . import gpu, watch
from .gpu_pages import linked
from .ui import Page, button, label, row

NEEDS_VM = ("gpu", "xml", "hardware", "cpu", "firmware", "boot", "vmdrivers", "power", "screen")


class ProblemPages:
    """What the watcher found in the logs, see watch.py. It lasts until the program ends."""
    problems = ()                               # newest first: dict(problem, time)
    loose = ()                                  # other lines that look bad, for the AI
    watcher = None
    watching, idle_looks = False, 0

    def watch_logs(self):
        """Look at the logs every few seconds while a VM runs or is built."""
        self.watcher = watch.Watcher()

        def look():
            d = self.data.get(gpu.URI)
            busy = isinstance(d, dict) and any(v["state"] not in ("shut off", "crashed") for v in d["vms"]) or any(j["running"] for j in self.builds.values())
            self.idle_looks = 0 if busy else self.idle_looks + 1
            if not self.watching and self.idle_looks < 4 and self.watcher.can:      # a little longer, for what a VM says at its end
                self.watching = True
                self.bg(self.watcher.problems, self.saw, failed=lambda _e: setattr(self, "watching", False))
            return True
        GLib.timeout_add_seconds(10, look)

    def saw(self, result):
        """The watcher has read new messages. Each problem is listed once for each card, and only those that matter now are announced."""
        self.watching = False
        found, loose = result
        self.loose = (*self.loose, *loose)[-60:]
        known = {(p["id"], p["addr"]) for p in self.problems}
        new = [dict(p, time=time.strftime("%H:%M")) for p in found if (p["id"], p["addr"]) not in known]
        if new:
            self.problems = (*new, *self.problems)[:40]
            loud = [p for p in new if p["id"] not in watch.QUIET]
            if loud:
                self.say(f"Problem found: {loud[0]['title']}. See “Problems found”.")
            self.rebuild_tree()
            if self.current == "problems":
                self.go("problems")

    def page_problems(self):
        """The known problems with what to do, and below them the lines that nobody recognised, for the assistant."""
        p = Page("Problems found", "While a VM runs or is built, virtual-virtman reads the messages of the kernel and of libvirt and looks for known "
                 "problems. Everything stays on this computer.")
        if self.watcher and not self.watcher.can:
            p.add_row(label("The system's messages cannot be read. Your account must be in the group adm. Sign in again after adding it.", "caution"))
        elif not self.problems:
            p.add_row(label("✓  No known problem since virtual-virtman was started.", "good"))
        for x in self.problems:
            p.heading(x["title"])
            p.add_row(label(x["time"] + (f", {self.device_name(x['addr'])}" if x["addr"] else ""), "dim-label"))
            self.problem_box(p.add_row(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)), x, "")
        if self.problems:
            p.add_row(row(button("Clear the list", self.clear_problems)))
        p.heading("Other messages")
        text = "\n".join(self.loose[-15:])
        if text:
            p.add_row(label("These lines are not in the list of known problems. Most of them are usually harmless.", "dim-label"))
            p.add_row(label(text, "dim-label")).set_selectable(True)
            self.guess_row(p.add_row(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)), text, "A VM was running")
        else:
            p.add_row(label("None.", "dim-label"))
        p.add_row(row(button("Make a full debug report", lambda: self.go("debug"))))
        return p

    def clear_problems(self):
        self.problems = self.loose = ()
        self.rebuild_tree()
        self.go("problems")

    @staticmethod
    def device_name(addr):
        d = gpu.scan().get(addr)
        return d.name if d else addr

    def problem_box(self, box, x, uuid):
        """Why, then the fixes as a list, best first."""
        def add(w):
            box.pack_start(w, False, False, 0)
        add(label(x["why"]))
        for i, fix in enumerate(x["fixes"]):
            text, node = label(("★ " if not i and len(x["fixes"]) > 1 else "•  ") + fix["text"]), self.fix_node(fix.get("go", ""), uuid)
            add(row(text, button("Open", lambda node=node: self.go(node))) if node else text)
        line = label("Message: " + x["line"], "dim-label")
        line.set_selectable(True)
        add(line)
        if x.get("sources"):
            add(linked("", x["sources"]))

    def fix_node(self, go, uuid):
        """The page where a problem is solved, or "" when there is none. go: the page's name from problems.json. A page about a VM needs to know
        which one, and leads to the list when that is not known."""
        go = {"gpu-check": "gpu-status"}.get(go, go)
        if go == "nets":
            return f"nets|{gpu.URI}"
        if go in NEEDS_VM:
            return f"{go}|{gpu.URI}|{uuid}" if uuid and self.vm(gpu.URI, uuid) else f"vms|{gpu.URI}"
        return go if go and hasattr(self, "page_" + go.replace("-", "_")) else ""

    def fix_rows(self, box, error, uuid="", others=()):
        """What to do about an error: known fixes first, then what can always be tried, then the AI."""
        for w in box.get_children():
            w.destroy()
        if not error:
            return
        box.pack_start(label("What you can do", "section"), False, False, 0)
        found = watch.match(error)[:3]
        for x in found:
            box.pack_start(label(x["title"]), False, False, 0)
            self.problem_box(box, x, uuid)
        for text, fn in others:
            box.pack_start(row(label("•  " + text), button("Do it", fn)), False, False, 0)
        guess = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.pack_start(guess, False, False, 0)
        self.guess_row(guess, error, "A VM was being built", "; ".join(x["title"] for x in found))
        box.show_all()

    def guess_row(self, box, text, what, known=""):
        """A button that lets the AI look at some lines."""
        have = ai.have() if ai.engine() else []
        if not have:
            return
        size = self.cfg["ai_model"] if self.cfg["ai_model"] in have else have[0]
        state = label("")
        state.set_selectable(True)

        def ask():
            go.set_sensitive(False)
            state.set_text("Thinking… This can take a few minutes.")
            self.need_engine()

            def done(result):
                if go.get_parent():
                    why, fixes = result
                    state.set_text("The AI's guess, not checked:  " + why)
                    for i, f in enumerate(fixes):
                        box.pack_start(label(("★ " if not i and len(fixes) > 1 else "•  ") + f), False, False, 0)
                    box.show_all()

            def failed(e):
                if go.get_parent():
                    go.set_sensitive(True)
                    state.set_text(f"The AI did not answer: {e}")
            self.bg(lambda: self.engine.explain(size, watch.for_ai(text), what, known), done, "Asking the AI about the messages", failed)
        go = button("Let the AI look at it", ask)
        box.pack_start(row(go), False, False, 0)
        box.pack_start(state, False, False, 0)
