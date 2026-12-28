"""The AI: what a VM could be for, the questions to the AI, and the AI's own settings."""
import json
import os
import re
import shutil
import xml.etree.ElementTree as ET

from gi.repository import GLib, Gtk

from . import assistant as ai, distro
from . import boards, builder, compat, compendium, core, discs, gpu, nested, sound
from .distro import HOST
from .host_pages import isos
from .ui import Form, Page, button, label, row

def known_disc(found):
    """A Windows disc that does not say which Windows it is counts as Windows 11. The build screen says so."""
    return ("windows11", "Windows") if found[0] == "windows" else found


def closest(facts, question):
    """Leave out what is on record for other hardware, unless the question names a model or there is nothing else."""
    own = [x for x in facts["records"] if x["fit"] != "other hardware"]
    if not own or re.search(r"\d{3,}", question):
        return facts
    keep = {x["n"] for x in own}
    text = "\n".join(t for t in facts["text"].split("\n") if (m := re.match(r"\[(\d+)\]", t)) and int(m[1]) in keep)
    return dict(facts, text=text, records=own)


def with_settings(facts, g, question):
    """Put the BIOS settings of this board first when a question is about them, or what is known about VMs inside VMs."""
    asks_bios = re.search(r"\bbios\b|\bsvm\b|\biommu\b|\bvt-?[dx]\b", question, re.I)
    if nested.ASK.search(question) or asks_bios and gpu.in_vm():
        text = (gpu.OUTSIDE if gpu.in_vm() else "") + nested.KNOWN
        return dict(text="[1] " + text, records=[dict(n=1, title="Nested Virtualization", fit="any computer", sure="", sources=[])], nothing=False)
    if sound.ASK.search(question):
        return dict(text="[1] " + sound.KNOWN, records=[dict(n=1, title="Sound with little delay", fit="any computer", sure="", sources=[])], nothing=False)
    if not re.search(r"\bbios\b|\buefi\b|\bsettings?\b|\bsvm\b|\biommu\b|\bvt-?[dx]\b|\bturn on\b|\benable\b|\bmenu", question, re.I) or not g["settings"]:
        return facts
    lines = [" > ".join(filter(None, (s["path"], s["name"]))) + (f": {s['value']}" if s["value"] else "") for s in g["settings"]]
    text = "[1] The BIOS settings for passthrough on this motherboard, in the order to make them. " + " ".join(
        f"({i}) {x}. {s['purpose']}" for i, (x, s) in enumerate(zip(lines, g["settings"], strict=True), 1)) + f" ({boards.FIT_TEXT[g['fit']]})"
    sources = list({s["source"]["url"]: s["source"] for s in g["settings"] if s["source"]}.values())
    first = dict(n=1, title="BIOS settings, in this order", fit=boards.FIT_TEXT[g["fit"]].rstrip("."), sure="maker" if sources else "", sources=sources, lines=lines)
    rest = [dict(x, n=x["n"] + 1) for x in facts["records"]]
    moved = re.sub(r"^\[(\d+)\]", lambda m: f"[{int(m[1]) + 1}]", facts["text"], flags=re.M)
    return dict(text=(text + "\n" + moved).strip(), records=[first, *rest], nothing=False)


def with_present(talk, now, cards):
    """The talk as if the assistant's last answer had been what the person has chosen by now."""
    at = next((i for i in range(len(talk) - 1, -1, -1) if talk[i][0] == "assistant" and talk[i][2]), None)
    if at is None:                              # the person chose everything without the assistant so far
        talk = (*talk, ("you", "", "This is the VM I have so far."), ("assistant", "", json.dumps(dict(only_question=False, reply="This is your VM so far.", vm={}))))
        at = len(talk) - 1
    who, text, raw = talk[at]
    old = json.loads(raw)
    numbers = [i for i, c in enumerate(cards, 1) if c["addr"] in now["cards"]]
    old["vm"].update(name=now["name"], system=now["system"] if now["system"] in ai.SYSTEMS else "other", memory_gib=now["memory"], processors=now["vcpus"],
                     disk_gib=now["size"], desktop=now["desktop"] or "ubuntu", internet=now["network"] != "none",
                     graphics_card="none" if not numbers else "all" if len(numbers) == len(cards) > 1 else f"card{numbers[0]}")
    return (*talk[:at], (who, text, json.dumps(old)), *talk[at + 1:])


class AiPages:
    """The pages of the AI. The model only chooses and explains. Tested code makes every change."""
    engine = None
    fetching = None                             # {"done", "total", "stop", "error"} while a model is downloaded
    talk = ()                                   # what was said: [("you" or "assistant", text, the model's raw answer)]

    def page_ai(self):
        """The AI's settings, reached from the preferences."""
        p = Page("AI model", "The AI answers questions and changes a new VM when you ask it to. It runs on this computer only and sends nothing to the internet. "
                 "Creating a VM works without it, too.")
        if not ai.engine():
            p.add_row(label("The AI engine is missing. Run this in a terminal, then open this page again:"))
            p.add_row(label(distro.how_to_install(ai.PACKAGE))).set_selectable(True)
            return p
        self.model_rows(p, ai.have())
        return p

    def model(self):
        """The size of the model to use, or '' when there is none."""
        have = ai.have() if ai.engine() else []
        return "" if not have else self.cfg["ai_model"] if self.cfg["ai_model"] in have else have[0]

    @staticmethod
    def computer_lines():
        """What this computer is made of, read from the computer itself: [(what, value)]."""
        name, bios = compat.board()
        cpu = compat.processor()[0]
        memory = ai.memory_here()
        lines = [("Motherboard", name + (f"  (BIOS {bios})" if bios else "") if name else "its maker left the name out"),
                 ("Processor", f"{cpu or 'unknown'}, {os.cpu_count()} threads"), ("Memory", f"{memory} GiB")]
        for c in gpu.gpus(gpu.scan()):
            lines.append(("Graphics", c.name + (f", used by {HOST}'s screen" if c.displays or c.boot_vga else "")))
        return lines

    def computer_rows(self, p):
        """The same on a page, with the way to the BIOS steps."""
        lines = self.computer_lines()
        p.heading("What it is made of")
        grid = Gtk.Grid(row_spacing=4, column_spacing=16)
        for i, (k, v) in enumerate(lines):
            grid.attach(label(k if not i or lines[i - 1][0] != k else "", "dim-label"), 0, i, 1, 1)
            w = label(v)
            w.set_selectable(True)
            grid.attach(w, 1, i, 1, 1)
        p.add_row(grid)
        p.add_row(row(button("BIOS steps for this motherboard", lambda: self.go("gpu-board"))))

    def forget(self):
        self.talk = ()
        self.talks.pop(("draft", "ai"), None)       # the next new VM starts with an empty page of the AI
        self.drop_draft("ai")
        self.go("build")

    def ask_model(self, size, text, done, failed):
        """Ask the model in the background. size: which model. done: called with its answer. Questions about the motherboard and files that are
        named are settled by the program itself, because a model could make them up."""
        self.need_engine()
        d = self.drafts.get("ai")
        now = d.answers() if d else None
        f = self.facts()
        if now:
            self.talk = with_present(self.talk, now, f["cards"])    # so that "more memory" means more than there is now
        said = [dict(role="user" if who == "you" else "assistant", content=raw) for who, _t, raw in self.talk if raw][-6:]
        lost = []

        def work():
            if ai.about_board(text):                                # the facts for this are on record, the model only words them
                return dict(only_question=True, reply=self.board_answer(size, text)), None
            h = self.hosts[gpu.URI]
            try:
                known = h.os_list()
            except Exception:                   # only the name of the system in the form depends on it
                known = []
            disc = None
            for path, word in discs.named_in(text, isos()):         # a file that the person names decides, not the model
                if not path:
                    lost.append(word)
                elif (found := discs.identify(path))[0]:
                    disc = (path, *known_disc(found))
                else:
                    lost.append(f"{word} ({found[1]})")
            if disc is None and now and now["system"] == "windows11" and now["iso"] and (found := discs.identify(now["iso"]))[0]:
                disc = (now["iso"], *known_disc(found))                         # chosen earlier for this VM
            answer = self.engine.ask(size, [*said, dict(role="user", content=text)], f)
            return answer, None if answer["only_question"] else ai.plan(answer, f, known, disc)

        def got(result):
            answer, filled = result
            raw = "vm" in answer                    # what was said about the motherboard is not part of planning the VM
            self.talk = (*self.talk, ("you", text, text if raw else ""), ("assistant", answer["reply"], json.dumps(answer) if raw else ""))
            if filled:
                self.use_plan(filled[0], filled[1] + [f"I could not use the disc {w}." for w in lost], answer["reply"], now)
                self.ai_room.ready()            # not done(), which would write over the notes that the new VM shows now
            else:
                done()
        self.bg(work, got, "Asking the AI", failed)

    def use_plan(self, s, notes, reply, now=None):
        """Show what was filled in as a new VM. now: what the person had there before. What the assistant did not change stays."""
        self.ai_said(reply)
        if now:
            keep = {k: now[k] for k in ("user", "password", "again", "usb", "devices", "pool", "picture", "picture_size")}
            if now["system"] == s["system"]:
                keep.update(key=now["key"], edition=now["edition"], name=now["name"] if s["name"].rstrip("-0123456789") == now["name"].rstrip("-0123456789") else s["name"])
            if (now["network"] == "none") == (s["network"] == "none"):
                keep["network"] = now["network"]
            if len(now["cards"]) > 1 and s["cards"] and s["cards"][0] == now["cards"][0]:
                keep["cards"] = now["cards"]
            s = dict(s, **keep)
        said = "\n".join([reply, *("•  " + n for n in notes)])
        if builder.can_build(s["system"]) and (s["system"] == "windows11" or not s["source"]):
            self.build_from(s, said)
        else:
            self.drop_draft("ai")
            self.by_hand(s, said)

    def by_hand(self, s, said=""):
        """Go on in the parts of a VM that is created by hand."""
        given = {k: s[k] for k in ("name", "source", "os", "memory", "vcpus", "size", "network", "firmware", "tpm", "system", "site", "title", "cards", "devices", "pool", "usb")
                 if s.get(k)}
        self.start_draft(self.manual_draft(gpu.URI, given, said))
        self.after_filling(gpu.URI)

    def need_engine(self):
        if AiPages.engine is None:
            AiPages.engine = ai.Engine()
            GLib.timeout_add_seconds(30, lambda: self.engine.tidy() or True)

    def board_rows(self, p):
        """A box to ask the AI about this motherboard."""
        have = ai.have() if ai.engine() else []
        p.heading("Ask about this motherboard")
        if not have:
            p.add_row(row(button("Set up the AI first", lambda: self.go("ai"))))
            return
        size = self.cfg["ai_model"] if self.cfg["ai_model"] in have else have[0]
        entry = Gtk.Entry(placeholder_text="For example: which BIOS settings does passthrough need?", width_chars=60)
        spin, reply = Gtk.Spinner(), label("")
        reply.set_selectable(True)

        def ask(*_):
            text = entry.get_text().strip()
            if not text or not go.get_sensitive():
                return
            go.set_sensitive(False)
            spin.start()
            reply.set_text("Looking at what is on record…")
            self.need_engine()

            def done(t):
                if go.get_parent():
                    go.set_sensitive(True)
                    spin.stop()
                    reply.set_text(t)
            self.bg(lambda: self.board_answer(size, text), done, "Asking about the motherboard", lambda e: done(f"No answer came: {e}"))
        go = button("Ask", ask, "suggested-action")
        entry.connect("activate", ask)
        p.add_row(row(entry, go, spin))
        p.add_row(reply)
        p.add_row(label("It answers only from the records on this page and shows which ones. When nothing is on record, it says so.", "dim-label"))

    def new_system(self):
        d = self.drafts.get("ai")
        key = d.answers()["system"] if d else None
        return key if key in ai.SYSTEMS else None

    def board_answer(self, size, question):
        """What is on record about this computer's motherboard for a question, with the sources."""
        boards.ROOT = gpu.ROOT
        facts = compendium.facts_for(question, guest=self.new_system())
        facts = with_settings(closest(facts, question), boards.guide(), question)
        nothing = "Nothing is on record about that. I will not guess. The page “Your motherboard” shows what is known."
        if facts["nothing"]:
            return nothing
        answer, used = self.engine.ask_board(size, question, facts["text"], compat.board()[0])
        if not used:
            return nothing
        said = dict(re.findall(r"(?m)^\[(\d+)\] (.*)$", facts["text"]))
        lines = ["In short, in the AI's words, which can be wrong:  " + answer, "What is on record:"]
        for x in facts["records"]:
            if x["n"] in used:
                body = f"{x['title']} ({x['fit']}). {boards.SURE_TEXT.get(x['sure'], '')}" if x.get("lines") else said.get(str(x["n"]), x["title"])
                lines.append(f"•  {body}\n    " + ", ".join(s["url"] for s in x["sources"]))
                lines += [f"      {i}.  {t}" for i, t in enumerate(x.get("lines", ()), 1)]
        return "\n".join(lines)

    def facts(self):
        folder = "/var/lib/libvirt/images"
        free = shutil.disk_usage(folder if os.path.isdir(folder) else "/").free
        uri = gpu.URI
        return ai.facts(gpu.scan(), [v["real"] for v in self.data[uri]["vms"]], isos(), [n for n, _t in self.network_choices(uri) if n != "none"], free)

    def disk_places(self):
        """[(name, folder, free GiB)] of the storage pools that can hold a new disk."""
        out = []
        for q in core._try(self.hosts[gpu.URI].open().listAllStoragePools, []):
            root = ET.fromstring(q.XMLDesc(0))
            if q.isActive() and root.get("type") in ("dir", "fs", "netfs"):
                out.append((q.name(), root.findtext("target/path"), q.info()[3] >> 30))
        return out or [("default", "/var/lib/libvirt/images", shutil.disk_usage("/").free >> 30)]

    def model_rows(self, p, have):
        """The choice of the model, or the progress while one is downloaded. have: the models that are here."""
        if self.fetching:
            bar = p.add_row(Gtk.ProgressBar(show_text=True))
            job = self.fetching

            def tick():
                if not bar.get_parent():
                    return False
                if job is not self.fetching:
                    self.go("ai")
                    return False
                bar.set_fraction(job["done"] / job["total"])
                bar.set_text(f"{job['done'] >> 20} of {job['total'] >> 20} MB")
                return True
            GLib.timeout_add(300, tick)
            p.add_row(row(button("Stop", lambda: job.update(stop=True))))
            return
        memory = ai.memory_here()
        f = p.add_row(Form())
        size = self.cfg["ai_model"]
        f.combo("size", "Model", [(k, f"{t}: {n}, {b / 1e9:.1f} GB" + ("" if k in have else " to download") + f", needs {m} GiB of memory")
                                  for k, (t, n, b, _d, m) in ai.MODELS.items()], size,
                "Large answers better, and takes about twice as long.")

        def use():
            k = f["size"]
            self.cfg["ai_model"] = k
            self.save()
            if k in have:
                self.go("ai")
                return
            need = ai.MODELS[k][4]
            if memory < need + 3 and not self.ask("Use this model?", f"It needs {need} GiB of memory while it answers, and this computer has "
                                                  f"{memory} GiB. That can make everything slow.", "Download anyway"):
                return
            job = AiPages.fetching = dict(done=0, total=ai.MODELS[k][2], stop=False)

            def finished(*_):
                AiPages.fetching = None

            def failed(e):
                AiPages.fetching = None
                if not job["stop"]:
                    self.message("The model was not downloaded.", str(e))
            self.bg(lambda: ai.download(k, lambda d, _t: job.update(done=d), lambda: job["stop"]), finished, "Downloading the model", failed)
            self.go("ai")
        bar = row(button("Use this model" if have else "Download and use", use, *([] if have else ["suggested-action"])))
        if ai.downloaded():
            bar.pack_start(button("Delete the downloaded models", self.drop_models), False, False, 0)
        p.add_row(bar)
        if not have:
            p.add_row(label("No internet, or no wish to download? The package virtmenu-ai holds the Normal model and everything it needs. Install it "
                            "once with sudo apt install ./virtmenu-ai_1.0_amd64.deb, and keep the file as your own copy."))
            p.add_row(label("The download comes from Docker's public model library and is checked before use. It is stored in your home "
                            "folder. Qwen3.5 is made by Alibaba and free to use under the Apache licence.", "dim-label"))

    def drop_models(self):
        """Delete the downloaded models, after asking. The engine stops first, because it has them open."""
        if self.ask("Delete the AI models?", "You can download them again later. Your VMs do not change.", "Delete", danger=True):
            if self.engine:
                self.engine.stop()
            for k in ai.downloaded():
                os.unlink(ai.path(k))
            self.go("ai")
