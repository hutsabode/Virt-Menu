"""What the fixed checks say: what to watch out for with what is chosen, and what could be better. It is on the page behind the button Messages. The
functions for asking the AI are here, too, because it gets these findings."""
import os
import re

from gi.repository import GLib, Gtk, Pango

from . import assistant as ai
from . import backup, boards, compat, compendium, core, gpu, guest, host_sound, intent, jobs, made, nested, sound, virtual_screen
from .distro import HOST
from .debug import log
from .details import system_of
from .names import ADD_HELPER, HELPER_DISC, WARNINGS, WIDEST
from .vital import listed
from .ui import EDGE, Scroll, button, clear, label, narrow, row

# level: (mark, style, how several are counted). In the order in which they are shown.
LEVELS = {"bad": ("✗", "bad", "problem"), "todo": ("▸", "caution", "thing to do"), "caution": ("!", "caution", "warning"),
          "tip": ("★", "", "suggestion"), "known": ("•", "", "known issue"), "good": ("✓", "good", "check passed"), "note": ("•", "dim-label", "")}
STRONG = ("bad", "todo", "caution")             # worth reading at once, the worst first
QUIET = ("known", "good", "note")               # nothing to do about them
NOTICED = f"What this VM would take away from {HOST}"        # stands in the place of the question above a warning by itself
KEPT = 100                      # how many questions about one VM stay on the AI's page
# While a VM is chosen, "I need Windows drivers" is about that VM. Only words such as these ask for another one.
NEW_VM = re.compile(r"\b(create|make|build|install|set ?up|want|need)\b.*\b(a|an|another|new)\b.*\b(vm|virtual machine)\b", re.I)
MARKS = {compat.YES: "good", compat.LIMITED: "caution", compat.NO: "bad", compat.UNKNOWN: "caution"}


def tip(level, text, go=None, do="Open", source="", more=""):
    """go: a page, or a function that acts on the advice. do: what its button says. more: the full explanation."""
    return dict(level=level, text=text, go=go, do=do, source=source, more=more)


def sorted_tips(tips):
    """Most important first, and nothing twice."""
    order, seen = list(LEVELS), {}
    for t in tips:
        seen.setdefault(t["text"], t)
    return sorted(seen.values(), key=lambda t: order.index(t["level"]))


def counted(tips):
    """'2 warnings, 1 suggestion', for the title."""
    out = []
    for level, (_mark, _style, what) in LEVELS.items():
        n = sum(t["level"] == level for t in tips)
        if n and what:
            many = {"thing to do": "things to do", "check passed": "checks passed"}.get(what, what + "s")
            out.append(f"{n} {what if n == 1 else many}")
    return ", ".join(out) or "nothing to say"


def from_check(parts, skip=()):
    """The result of compat.check() as advice."""
    return [tip(MARKS[v], f"{what}: {why}", source=source) for what, v, why, source in parts if not what.startswith(tuple(skip) or ("\0",))]


def from_records(addrs, guest, most=5):
    """What the compendium says about these cards in this computer with this system."""
    boards.ROOT = gpu.ROOT
    found = compendium.advise(addrs, guest)
    return [tip("known" if q["fit"] in ("this card", "this system") else "caution", f"{q['title']} ({q['fit']}). {q['why']}" + (f" Try this first: {q['tries'][0]}" if q["tries"] else ""), "gpu-board",
                source=q["sources"][0]["url"] if q["sources"] else "") for q in found[:most]]


def better(options, what, name=str):
    """A suggestion when something else than the recommended choice is picked."""
    best = next((x for x in options.rows or () if x[3]), None)
    if best is None or options.value in (None, best[0]):
        return []
    return [tip("tip", f"{what}: {name(best[1])} would fit better" + (f", {best[2]}" if best[2] else "") + ".", lambda: options.choose(best[0]), f"Use {name(best[1])}")]


def about_vm(h, uuid, local, free_memory, threads):
    """Advice on a VM that exists. Runs in the background."""
    root = h.xml(uuid)
    now, (key, title), at = made.have(root), system_of(root), f"{h.uri}|{uuid}"
    out = []
    if not local:
        return out
    if core.has_crashed(h.dom(uuid)):
        known = nested.iommu(root) and nested.sata(root)        # nested.advice() says it
        out.append(tip("caution", "This VM crashed at its last run: QEMU, the program that runs it, broke down." +
                       (" The reason is most likely the one about SATA." if known else " A debug report holds what QEMU wrote about it."), f"vmdebug|{at}", "Debug report"))
    for d in root.findall("devices/disk"):
        path = next((s.get("file") for s in d.findall("source") if s.get("file")), "")
        # a folder that this account may not look into says nothing about the file
        if path and os.access(os.path.dirname(path), os.X_OK) and not os.path.exists(path):
            what = "installation disc" if d.get("device") == "cdrom" else "disk"
            out.append(tip("bad", f"The {what} {path} is not there, so the VM will not start.", f"hardware|{at}|disk-{d.find('target').get('dev')}"))
    kinds = [g.get("type") for g in root.findall("devices/graphics")]
    for kind in sorted({k for k in kinds if kinds.count(k) > 1}):
        out.append(tip("bad", f"It has {kinds.count(kind)} {kind.upper()} screens. QEMU allows one of each kind, so the VM will not start. Remove one.", f"hardware|{at}|graphics-{len(kinds)}"))
    if now["memory"] > (free_memory - 2) * 1024:
        out.append(tip("caution", f"It takes {now['memory'] / 1024:g} GiB, and this computer has {free_memory}. {HOST} needs about 2 GiB itself.", f"hardware|{at}|memory"))
    if now["vcpus"] > threads:
        out.append(tip("caution", f"It has more processor threads than this computer ({threads}), which makes it slower.", f"hardware|{at}|cpu"))
    if key == "windows11" and not now["tpm"]:
        out.append(tip("caution", "Windows 11 asks for a TPM 2.0, and this VM has none.", f"addhardware|{at}|tpm", "Add one"))
    if key == "windows11" and now["firmware"] != "secure":
        out.append(tip("caution", "Windows 11 asks for UEFI with Secure Boot, and this VM starts without it.", f"hardware|{at}|firmware", "Firmware and TPM"))
    low = ai.SYSTEMS[key][2]
    if key != "other" and now["memory"] < low * 1024:
        out.append(tip("caution", f"{title} needs {low} GiB of memory, and this VM has {now['memory'] / 1024:g}.", f"hardware|{at}|memory"))
    if h.uri != gpu.URI:
        return out
    level, words = backup.state_of(uuid)
    if level != "good" and backup.disks_of(root) and (level == "failed" or not backup.of_vm(uuid)["quiet"]):
        out.append(tip({"failed": "bad", "old": "caution"}.get(level, "tip"), words, f"backups|{at}", "Backups"))
    way = sound.current(root)
    trouble, _fix = sound.look(way)
    if trouble:
        out.append(tip("bad", f"Its sound is set to {sound.NAMES[way]}, but that does not work now, so the VM may not start. {trouble}", f"hardware|{at}|sound", "Sound"))
    elif (other := sound.elsewhere(root)) and sound.found.get("pipewire", (False,))[0]:      # stays here for those who said no to offer_pipewire()
        out.append(tip("tip", f"Its sound {sound.ELSEWHERE[other]}. PipeWire works on this computer, and with it you hear the VM whenever it runs.", f"hardware|{at}|sound", "Sound"))
    elif root.find("devices/sound") is None and not now["cards"]:       # a graphics card brings its own sound
        out.append(tip("tip", "It has no sound card, so it is silent. You can add one, model ICH9.", f"addhardware|{at}|sound", "Add one"))
    for wrong in sound.faults(root):            # stays here for those who said no to the question of ask_about_sound()
        out.append(tip("caution", sound.FAULTS[wrong] + " To correct it, open Sound, choose PipeWire and press Use this way. Nothing changes before you approve it.", f"hardware|{at}|sound", "Sound"))
    devs = gpu.scan()
    cards = [devs[a] for a in now["cards"] if a in devs and devs[a].is_gpu]
    for a in now["cards"]:
        if a not in devs:
            out.append(tip("bad", f"A device at {a} belongs to this VM, but it is not in this computer.", f"gpu|{at}"))
    if key in compat.load()["systems"]:
        out += from_check(compat.check(key, cards, free_memory, threads, 1 << 20)[1], ("Free disk", "Memory", "Processor threads"))
    plan = gpu.load_plans().get(uuid)
    if plan:
        # The plan is only what was ticked in virtual-virtman. A card can also have come with the XML editor or virt-manager, and what the VM has is what counts.
        # Without this, the advice said that no card is ticked, right beside a list of hardware that names one.
        has = [*plan["devices"], *(a for a in now["cards"] if a in devs and a not in plan["devices"])]
        _all, wrong, warnings = gpu.review({**plan, "devices": has}, devs)
        out += [tip("bad", t, f"gpu|{at}") for t in wrong] + [tip("bad" if isinstance(t, gpu.Risk) else "caution", t, f"gpu|{at}") for t in warnings]
    host = gpu.pick_host_gpu(devs)
    for d in [] if plan else intent.not_set_up(devs, root.findtext("name", ""), now["cards"]):
        if d is host or gpu.snap_kernel():      # Ubuntu and the VM take turns
            out.append(tip("caution", f"{d.name} belongs to this VM, and {HOST} uses it too (driver {d.driver}). Set up how they take turns, before you start the VM.", f"gpu|{at}", "Set it up"))
        else:
            out.append(tip("caution", f"{d.name} belongs to this VM, but {HOST}'s driver {d.driver} has it. Set it up here, before you start the VM.", f"gpu|{at}", "Set it up",
                           more=f"libvirt tries to take the card away from {HOST} when the VM starts. With a graphics card that often fails or freezes the desktop. "
                                f"After the setup, {HOST} leaves the card alone from its next start, and any VM can take it."))
    out += [tip(*x) for x in nested.advice(root, at, now["cards"])]
    if link := gpu.slow_link(root):
        out.append(tip("tip", f"Its card on the private network is a simulated {link[1]}, which slows down what other screens and Move Programs show on this VM's monitors. virtio is much faster.", f"fast-card|{at}" if local else f"hardware|{at}|interface-{link[0]}", "Make it fast" if local else "Card model",
                       more="This card only connects the VM with virtual-virtman. Programs with little movement are fine with it, but films and fast scrolling are not. The button looks whether the VM has the driver for it and asks you before it changes anything. "
                            "By hand it is the card model of this card in the VM's hardware. Afterwards the VM has to be shut down completely and started again. Windows needs the driver NetKVM first, which Add Drivers on the page Windows drivers puts in. Without the driver the private card doesn't work, and with it neither do this VM's picture here and its monitors for "
                            "other screens, until you choose the old model again. Linux has the driver already."))
    if cards:
        out += about_picture(h, uuid, root, plan, at)
        # Of the two things that it can say, only the firmware can be changed in a VM that exists
        out += [tip("caution", t, f"hardware|{at}|firmware" if "BIOS" in t else None, "Firmware and TPM") for t in gpu.vm_advice(core.ET.tostring(root, encoding="unicode"))]
        out += about_sleep(devs) + about_options(True) + from_records([d.addr for d in cards], key)
    return out


def about_picture(h, uuid, root, plan, at):
    """Whether the card's picture can show here, and what is in its way."""
    out, dom = [], h.dom(uuid)
    if dom.isActive():
        try:
            said = virtual_screen.look_inside(dom)
            out += [tip(level, text) for level, text in said]
            if not said and not guest.Agent(dom).system():
                out.append(tip("note", "virtual-virtman can't ask this VM how its card is doing, because no guest agent answers in it.",
                               more="The guest agent is a small program that answers questions from this computer. In an Ubuntu VM: sudo apt install qemu-guest-agent. "
                                    f"In Windows, {HELPER_DISC} below the VM's screen brings it. The VM also needs the channel org.qemu.guest_agent.0, which VMs made by virtual-virtman and virt-manager have."))
        except (core.libvirt.libvirtError, gpu.GpuError, KeyError, ValueError) as e:
            log.info("The VM could not be asked about its card: %s", e)
    window = (plan or {}).get("window")
    # The running helper knows best. virtual-virtman's note is only about helpers that virtual-virtman itself put there.
    have = window and ((guest.answers(dom) if dom.isActive() else None) or (tuple(plan.get("helper_version", ())) if plan.get("helper") else None))
    if window and have is not None and have < guest.PICTURE_NEEDS[guest.likely_system(dom)]:
        out.append(tip("caution", f"This VM has an older helper. The new one has fixes, so give it to the VM with {ADD_HELPER}.", f"picture|{at}", ADD_HELPER,
                       more="The helper copies the picture of the card. Since version 2.4.0 it sends all screens of the VM at once, the virtual one included, and since 2.5.0 you can choose which one is the main one."
                       + (" Since 2.0.3 it reads the picture of NVIDIA's own driver in Linux." if guest.likely_system(dom) == "linux" else "")))
    if not window:
        out.append(tip("tip", "The picture of its card is not set up in this window yet, so you see it only on the card's own monitor.", f"picture|{at}", ADD_HELPER))
    elif not plan["window"].get("link") and (why := gpu.needs_link(core.ET.tostring(root, encoding="unicode"))):
        out.append(tip("caution", "The picture of its card can't get to this window, because this VM is not on the private network.", f"picture|{at}", ADD_HELPER, more=why))
    if virtual_screen.state(root) == virtual_screen.ON:
        out.append(tip("tip", "It has a virtual screen beside its card, which SPICE shows. If its desktop starts there and leaves the card dark, choose the card's monitor as the main one in the VM's display settings, or turn the virtual screen off.", f"virtual|{at}", "Look at it",
                       more="A desktop can choose any screen that it finds. The virtual one is always there, so it often wins. Without it the VM has only the card's monitor. "
                       "The sound can stay in this window, and you can bring the virtual screen back at any time."))
    return out


MORE = {
    "Processor virtualization": "The processor has a part that runs VMs at full speed. AMD calls it SVM, Intel calls it VT-x. The BIOS can switch it off.",
    "IOMMU": "The IOMMU decides which memory a device may use. It keeps a card inside the VM that has it. Without it no hardware can go to a VM.",
    "VM start/stop hook": f"libvirt runs this small program of virtual-virtman whenever a VM starts or stops. It takes the VM's hardware from {HOST}, and gives it "
                          "back afterwards.",
    "UEFI firmware for VMs": "VMs with a passed-through card need UEFI, as a real computer has. It comes with the package ovmf.",
    "Cards for VMs": "At startup, udev marks these places in the computer for vfio-pci, before any graphics driver runs. vfio-pci does nothing with a card but wait for a VM. "
                     f"The card belongs to none of them until one starts. Without this, {HOST}'s desktop would open the card and have to close whenever a VM takes it. "
                     "This line looks at which driver each part really has now.",
    "driverctl": "driverctl writes your setting to /etc/driverctl.d. A udev rule should read it at every start. Ubuntu 26.04's package (0.115-2build1) has that rule in /rules.d, "
                 "where udev does not look. virtual-virtman looks for the rule on this computer, so this line changes when the package is repaired.",
}


def about_computer():
    """Advice on this computer itself."""
    return [tip({"ok": "good", "warn": "caution", "note": "note"}.get(level, "bad"), f"{title}: {detail}", "gpu-files" if title == "driverctl" else None if level in ("ok", "note") else "gpu-status", more=MORE.get(title, "")) for level, title, detail in gpu.checks()] + about_sleep(gpu.scan()) + about_spare(gpu.scan()) + about_options() + about_sound()


def about_sound():
    """The sound of this computer itself. Nothing when it works, or when there is nothing to do."""
    found = host_sound.look()
    return [tip("caution", f"{title}: {detail}", "gpu-status", "Look at it") for level, title, detail in found["rows"] if level == "warn"] if found["fix"] else []


def about_spare(devs):
    """Cards that could go to VMs, when no setting says so."""
    host, cards = intent.spare(devs)
    return [tip("tip", f"{d.name} can go to VMs: {HOST}'s desktop runs on {host.name}. Now {HOST}'s driver {d.driver} has it. Give it to a VM if you want.", "gpu-home", "Show how",
                more=f"Nothing on this computer says yet that this card is for VMs. If you want {HOST} to use it, for example for a second monitor or for computing, leave it as it is.") for d in cards]


def about_shown(found):
    """The advice on several VMs whose monitors show programs of this computer, each with the name of its VM. found: [(host, uuid, what about_vm() says)]. A slow card between this computer and
    the VM is a suggestion elsewhere. Here it is what makes the mouse and the pictures late, so it comes first, as a warning."""
    slow, rest = [], []
    for h, uuid, tips in found:
        root = h.xml(uuid)
        link = gpu.slow_link(root)
        for t in tips:
            first = link and t["go"] == f"fast-card|{h.uri}|{uuid}"
            (slow if first else rest).append({**t, "text": f"{root.findtext('name')}: {t['text']}", **({"level": "caution"} if first else {})})
        # h.xml() is the VM as it starts the next time. A card that was changed meanwhile is still the old one until then
        if not link and h.dom(uuid).isActive() and (runs := gpu.slow_link(core.ET.fromstring(h.dom(uuid).XMLDesc(0)))):
            slow.append(tip("caution", f"{root.findtext('name')}: Its card on the private network is virtio from the next start, but now it is still the simulated {runs[1]}, which makes the mouse and the "
                            "pictures late. Shut the VM down completely and start it again. A restart inside the VM is not enough."))
    return slow + rest


def about_sleep(devs):
    """Cards for VMs that Linux may put into deep sleep."""
    held = [d for d in gpu.gpus(devs) if d.driver == "vfio-pci"]
    if not held or gpu.kept_awake():
        return []
    return [tip("caution", f"{', '.join(d.name for d in held)}: Linux may put it into deep sleep while no VM uses it, and some cards don't wake up from that.", "awake", "Keep it awake")]


def about_options(quiet=False):
    """What the kernel options that are in use mean for passthrough. quiet: only what is wrong with them."""
    said = gpu.explain_options(gpu.read("/proc/cmdline") + " " + gpu.kernel_options(gpu.read(gpu.GRUB_CFG)))
    out = [tip("caution" if level == "warn" else "note", text, page, "Fix it", more=more) for level, text, page, more in intent.notes()]
    return out + [tip({"warn": "caution"}.get(level, "note"), text) for level, text in said if level == "warn" or not quiet]


def explain(line, link, full):
    """Shows or hides the long explanation below a line. Other links open as usual."""
    if link != "explain":
        return False
    on = not full.get_visible()
    full.set_visible(on)
    line.set_markup(line.get_label().replace(">Explain</a>" if on else ">Less</a>", ">Less</a>" if on else ">Explain</a>"))
    return True


class WarningsPage(Gtk.Box):
    """All messages in one place, behind the button Messages: what there is to say about the VM's display with the buttons for it, what the fixed checks say, and what the AI has answered. They are
    about the VM that has the cursor in the list, about a new VM, or about this computer. It covers the left window with the VM's screen and the USB devices, and leaves the columns beside it
    alone. "Return to normal" brings back what was there. It is kept while other pages are open.

    Nothing of it shows elsewhere, because the room belongs to the VMs' screens, and a text that comes and goes would move what is below it. The buttons that lead here have the number of
    messages, and they light up while one of these has not been read. They always have the same width."""

    def __init__(self, app):
        """Build the page. The texts scroll, so that no number of them can make the window larger."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=16, margin_start=EDGE, margin_end=EDGE)
        self.app, self.tips, self.doors = app, [], []
        self.screen, self.talk = ("", ()), ()   # what shows now about the display, see VmDesk.say(), and of the AI: its questions and answers
        self.waiting = False                    # another VM was chosen, and the checks have not answered about it yet. Until then the buttons keep what they say
        self.read = {}                          # {whom it is about: the texts that were in sight here}, for the time that the program runs
        top = Gtk.Box(spacing=8)
        self.about = label("")                  # whom it is about
        self.about.set_line_wrap(False)
        self.about.set_ellipsize(Pango.EllipsizeMode.END)       # a long name must not set how narrow the page can get
        self.about.set_yalign(.8)
        top.pack_start(label(WARNINGS, "page-title"), False, False, 0)
        top.pack_start(self.about, True, True, 0)
        report = button("Debug report", app.open_debug, tip="Collect what matters when something does not work")
        # The way back is at the top right, where it is in sight however long the texts are
        self.normal = button("Return to normal", app.close_warnings, "suggested-action", tip="Back to what was here before (Esc)")
        for w in (self.normal, report):
            w.set_valign(Gtk.Align.CENTER)
            top.pack_end(w, False, False, 0)
        self.pack_start(top, False, False, 0)
        self.head = label("", "dim-label")      # how many warnings there are of each kind
        self.pack_start(self.head, False, False, 0)
        self.said = label("")
        self.said.set_selectable(True)
        self.lines, self.of_screen, self.of_ai = (Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6) for _ in range(3))
        both = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_end=12)
        for w in (self.said, self.of_screen, self.lines, self.of_ai):
            both.pack_start(w, False, False, 0)
        self.scroll = Scroll(hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.scroll.add(both)
        self.pack_start(self.scroll, True, True, 0)
        self.show_all()
        self.said.hide()
        self.said.set_no_show_all(True)
        self.connect("map", lambda _w: self.news())     # what is in sight counts as read

    def door(self):
        """A new button that opens this page. Each VM's row of buttons has one, and so has the line below all other pages. All of them look the same."""
        b = button(WARNINGS, self.app.open_warnings)
        b.get_child().set_width_chars(len(WIDEST) - 1)     # a character counts as wider than most of these are
        self.doors.append(b)
        b.connect("destroy", self.doors.remove)
        self.mark(b)
        return b

    def news(self):
        """Bring the texts about the display and those of the AI up to date, and the buttons that lead here. Called whenever one of them can have changed."""
        app, about = self.app, self.app.advised or ("computer",)
        desk = app.desks.get("|".join(about[1:])) if about[0] == "vm" and not app.warned_vms() else None
        screen, talk = desk.said if desk else ("", ()), () if app.warned_vms() else tuple(app.talk_about(about))
        names = lambda said: (said[0], [name for name, _fn in said[1]])
        old, self.screen = self.screen, screen  # the functions can be new although the words are the same
        if names(old) != names(screen):         # otherwise a text that is being read or copied would vanish
            clear(self.of_screen)
            if screen[0]:
                text = label(screen[0])
                text.set_selectable(True)
                for w in (self.heading("About the VM's screen"), text, *([narrow(row(*(button(name, lambda i=i: self.act_on_screen(i)) for i, (name, _fn) in enumerate(screen[1]))))] if screen[1] else [])):
                    self.of_screen.pack_start(w, False, False, 0)
            self.of_screen.show_all()
        if talk != self.talk:
            self.talk = talk
            clear(self.of_ai)
            for question, answer in reversed(talk):     # the newest first, because the page opens at its top
                q, a = label(""), label(answer if answer is not None else "…")
                q.set_markup(f"<b>{GLib.markup_escape_text(question)}</b>")
                for w in (q, a):
                    w.set_selectable(True)
                    self.of_ai.pack_start(w, False, False, 0)
            if talk:
                self.of_ai.pack_start(row(button("Ask the AI…", lambda: app.go("|".join(("ask", *about[1:])) if about[0] == "draft" else "ask"))), False, False, 0)
                title = self.heading("From the AI")
                self.of_ai.pack_start(title, False, False, 0)
                self.of_ai.reorder_child(title, 0)
            self.of_ai.show_all()
        if self.waiting:
            return
        if self.get_mapped():
            self.read[about] = self.read.get(about, frozenset()) | set(self.texts())
        elif app.on_ask():                      # the AI's own page shows its answers, too
            self.read[about] = self.read.get(about, frozenset()) | {a for _q, a in talk}
        for b in self.doors:
            self.mark(b)

    @staticmethod
    def heading(text):
        w = label("")
        w.set_markup(f"<b><big>{GLib.markup_escape_text(text)}</big></b>")
        return w

    def act_on_screen(self, i):
        """One of the buttons about the display. What it does is to be seen there, so the page makes way first."""
        act = self.screen[1][i][1]
        self.app.close_warnings()
        act()

    def texts(self):
        """The messages that should be read: about the display, from the AI, and of the checks those that say that something is wrong or to be done."""
        return [*filter(None, (self.screen[0], *(a for _q, a in self.talk))), *(t["text"] for t in self.tips if t["level"] in STRONG)]

    def mark(self, b):
        """What a button that leads here looks like: the number of messages, and the word red for a problem and orange for a warning or something to do. It is filled with the desktop's colour
        while there is a message that was not in sight yet."""
        style = next((LEVELS[level][1] for level in STRONG if any(t["level"] == level for t in self.tips)), "")
        texts = self.texts()
        new = [t for t in texts if t not in self.read.get(self.app.advised or ("computer",), ())]
        words, look = b.get_child(), b.get_child().get_style_context()
        text = f"{WARNINGS} {len(texts) if len(texts) < 10 else "9+"}" if texts else WARNINGS
        if words.get_text() != text:
            words.set_text(text)
        for name in ("bad", "caution"):
            (look.add_class if name == style and not new else look.remove_class)(name)
        (b.get_style_context().add_class if new else b.get_style_context().remove_class)("news")
        b.set_tooltip_text((f"{len(new)} new. " if new else "") + f"What the checks say: {counted(self.tips)}")

    def say(self, text):
        """What a new VM still needs, or what was changed. It stays until the next text or another VM."""
        self.said.set_text(text)
        self.said.set_visible(bool(text))
        if text:
            self.scroll.get_vadjustment().set_value(0)

    def fill(self, tips):
        """Show these tips, the most important first. When nothing changed, the lines stay, so that a text that is being read or copied does not
        vanish."""
        tips = sorted_tips(tips)
        same = [(t["level"], t["text"], bool(t["go"])) for t in tips] == [(t["level"], t["text"], bool(t["go"])) for t in self.tips]
        self.tips = tips
        self.head.set_text(counted(tips).capitalize())
        self.waiting = False
        self.news()
        if same:
            return
        clear(self.lines)
        if tips:
            self.lines.pack_start(self.heading("What the checks say"), False, False, 0)
        rest = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)     # nothing to do about these, so they do not crowd out the others
        quiet = [t for t in tips if t["level"] in QUIET]
        fold = bool(quiet) and len(quiet) < len(tips) and len(tips) > 3
        for i, t in enumerate(tips):
            into = rest if fold and t in quiet else self.lines
            mark, style, _what = LEVELS[t["level"]]
            sign, w = label(mark, *([style] if style else [])), label("")   # only the sign has a colour, so the text is easy to read
            sign.set_yalign(0)
            sign.set_size_request(14, -1)
            text = GLib.markup_escape_text(t["text"])
            w.set_markup((f"<b>{text}</b>" if t["level"] in ("bad", "todo") else text) + (f'  <a href="{GLib.markup_escape_text(t["source"])}">Source</a>' if t["source"] else ""))
            line = row(sign, w, *([button(t["do"], lambda i=i: self.act(i))] if t["go"] else []))
            into.pack_start(line, False, False, 0)
            if t.get("more"):
                full = label(t["more"])
                full.set_selectable(True)
                full.set_margin_start(22)
                full.set_no_show_all(True)
                w.set_markup(w.get_label() + '  <a href="explain">Explain</a>')
                w.connect("activate-link", explain, full)
                into.pack_start(full, False, False, 0)
        if fold:
            rest.show_all()
            rest.set_no_show_all(True)
            rest.set_visible(self.unfolded)
            words = [f"Show {len(quiet)} more that need nothing from you", "Show less"]

            def turn(*_):
                self.unfolded = not self.unfolded
                rest.set_visible(self.unfolded)
                more.set_label(words[self.unfolded])
            more = button(words[self.unfolded], turn)
            more.set_relief(Gtk.ReliefStyle.NONE)
            self.lines.pack_start(row(more), False, False, 0)
            self.lines.pack_start(rest, False, False, 0)
        self.lines.show_all()

    unfolded = True                             # who opens this page wants all of the text

    def act(self, i):
        go = self.tips[i]["go"]
        if isinstance(go, str) and go.startswith("fast-card|"):        # no page, but a question, see DriverPages.fast_card()
            self.app.fast_card(*go.split("|")[1:3])
        else:
            self.app.go(go) if isinstance(go, str) else go()


class AdvicePages:
    """What the page of the warnings says, and where its buttons are."""
    advised = None                              # what the warnings are about: a new VM, a VM, or this computer
    shaped_for = None                           # the display and the size of its picture that the page was last laid out for
    asked = 0                                   # counts, so that a slow answer about another page is dropped

    def advice_subject(self):
        """What the advice and the AI are about now: a new VM, a VM, or this computer. On a VM's page it is that VM, and everywhere else the one that has the
        cursor in the list."""
        kind, *args = (self.current or "home").split("|")
        if kind == "part" or kind in ("ask", "warnings") and args and args[0] in self.drafts:       # the AI or the warnings were opened from a new VM
            return "draft", args[0]
        if kind == "building":
            return "vm", gpu.URI, args[0]
        if self.vm_of(self.current or "home") and self.vm(*args[:2]):
            return "vm", *args[:2]
        node = self.chosen() or ""
        return ("vm", *node.split("|")[1:3]) if node.startswith("vm|") else ("computer",)

    def warned_vms(self):
        """The VMs that the warnings are about on Move Programs, and on the page of the warnings when it was opened from there: those that take part. () elsewhere: then they are about
        advice_subject(). The cursor in the list says nothing there, because it stays on the VM that was open before."""
        kind, *args = (self.current or "home").split("|")
        return self.programs_vms() if kind == "programs" or (kind, args) == ("warnings", ["programs"]) else ()

    def place_warnings(self):
        """The button Messages is in the row below every screen. Where that row is not, such as below a page or a terminal, a line in the same place has it. Full screen, the page of
        the AI and the warnings themselves need none. The USB devices of this computer are below its own screen only."""
        desk = self.stack.get_visible_child()
        if self.stack.get_visible_child_name() == "page":       # the page itself knows whether it has the button
            desk = next(iter(self.page_slot.get_children()), desk)
        has_row = getattr(desk, "note", None) is not None and desk.note.get_visible() or getattr(desk, "warns", False)
        if self.here_usb:
            self.here_usb.set_visible(desk is self.panes.get("desk") and not self.full)
        self.warn_line.set_visible(not self.full and not has_row and desk not in (self.ai_room, self.advice))

    def open_warnings(self):
        """A click on Messages. From a new VM, they are about that one, and from Move Programs about the VMs that take part."""
        self.opened_about = self.advised
        subject = self.advice_subject()
        self.go(f"warnings|{subject[1]}" if subject[0] == "draft" else "warnings|programs" if self.warned_vms() else "warnings")

    opened_about = None                         # whom the messages were about when the button was pressed

    def close_warnings(self):
        """Return to normal: to what was there before. When another VM was chosen in the list meanwhile, to the screen of that one."""
        if self.advised == self.opened_about:
            self.go_back()
        else:
            self.moving += 1                    # the messages are out of the way then, so the back arrow leads to the screen before them and not to them
            try:
                self.close_page()
            finally:
                self.moving -= 1

    def page_warnings(self, _which=None):
        """The page places itself, because it is kept. _which: the new VM that it was opened from, see advice_subject(), or "programs", see warned_vms()."""
        self.stack.set_visible_child(self.advice)
        self.advice.normal.grab_focus()         # so Enter leads back at once

    def on_screen(self):
        """Whether the left window has a screen in it: a display, or what stands there while it connects or the VM is off. Everything else is a page, the AI
        or a new VM, and has a name in the stack. So a new kind of screen counts by itself."""
        return not (self.stack.get_visible_child_name() or "").startswith(("page", "ask", "draft "))

    def fit_around(self):
        """Fit the area of the picture to it, and the lines below that move along. Returns True, so that it can run as a timer, which goes on then."""
        pane = getattr(self.visible_view(), "pane", None)
        if pane:
            pane.reshape()
            shape = None if pane.settling() else pane.shape()
            if (pane, shape) != self.shaped_for:        # another picture or resolution, see PageBox
                self.shaped_for = pane, shape
                self.main.queue_resize()
        return True

    def show_advice(self):
        """Bring the warnings in line with the page and with what is chosen."""
        subject = self.advice_subject()
        self.place_warnings()
        self.fit_around()
        v = self.vm(*subject[1:]) if subject[0] == "vm" else None
        several = self.warned_vms()
        self.advice.about.set_text(listed([self.vm(gpu.URI, u)["name"] for u in several]) if several else v["name"] if v else "The new VM" if subject[0] == "draft" else "This computer")
        if subject != self.advised:
            self.advised = subject
            self.advice.waiting = True
            self.advice.say("")
            self.advice.news()
        self.ai_room.follow()
        self.asked += 1
        n = self.asked
        extra = [tip("caution", "Problems were found in the messages of the system.", "problems")] if self.problems else []
        if subject[0] == "draft" and not several:
            d = self.drafts.get(subject[1])
            if d:
                self.advice.say(d.words)
                self.advice.fill(d.tips)
            return
        uri = subject[1] if subject[0] == "vm" else None
        memory, threads = ai.memory_here(), os.cpu_count() or 2

        def work():
            if several:
                return about_shown([(h := self.hosts[gpu.URI], u, about_vm(h, u, h.local, memory, threads)) for u in several])
            return about_vm(self.hosts[uri], subject[2], self.hosts[uri].local, memory, threads) if uri else about_computer() if gpu.URI in self.hosts else []

        def got(tips):
            if n == self.asked:
                self.advice.fill(tips + extra)
        self.bg(work, got, failed=lambda _e: n == self.asked and self.advice.fill(extra))

    # -- asking ----------------------------------------------------------

    def on_ask(self):
        """Whether the page of the AI is open."""
        return (self.current or "").split("|")[0] == "ask"

    def page_ask(self, _which=None):
        """The page of the AI, see AiRoom. It places itself, as displays do, because it is kept while other pages are open. _which: the new VM that it
        was opened from, if any, see advice_subject()."""
        self.ai_room.open()
        self.stack.set_visible_child(self.ai_room)
        self.ai_room.entry.grab_focus()

    def talk_about(self, subject):
        """The talk with the AI about a VM, a new VM or this computer: [(question, answer or None while it thinks)], the oldest first."""
        return self.talks.get(tuple(subject or ("computer",)), ())

    def ai_asked(self, subject, question):
        """Note a question in the talk that it belongs to."""
        self.talks[tuple(subject)] = (*self.talk_about(subject), (question, None))[-KEPT:]
        self.ai_room.show_talk()

    def ai_noticed(self, subject, text):
        """Put a warning that nobody asked for into the talk. The one before it goes, because it was about a choice that is not there any more. A question
        that waits for its answer stays the last one. text: "" when there is nothing to warn about now."""
        talk = [x for x in self.talk_about(subject) if x[0] != NOTICED]
        at = next((i for i, (_q, a) in enumerate(talk) if a is None), len(talk))
        self.talks[tuple(subject)] = (*talk[:at], *([(NOTICED, text)] if text else []), *talk[at:])[-KEPT:]
        if tuple(self.advised or ()) == tuple(subject):
            self.ai_room.show_talk()

    def ai_said(self, answer):
        """Put the answer to the question that waits for one. There is never more than one, see AiRoom.ask(). It stays in the talk where it was asked,
        also when the cursor has gone to another VM by now, and a line at the bottom of the window then says so."""
        for subject, talk in self.talks.items():
            if any(a is None for _q, a in talk):
                self.talks[subject] = tuple((q, answer if a is None else a) for q, a in talk)
                v = self.vm(*subject[1:]) if subject[0] == "vm" else None
                if self.on_ask() and subject != self.advised:
                    self.say(f"The AI has answered about {v['name'] if v else 'the new VM' if subject[0] == 'draft' else 'this computer'}.")
        self.ai_room.show_talk()

    def ask_here(self, text, done, failed):
        """Ask about what is on the page. Only for a new VM, or when one is asked for, the AI may choose settings."""
        subject = self.advised
        self.ai_asked(subject, text)
        inner_done, inner_failed = done, failed

        def done():
            self.ai_said(self.last_said or "See the page that opened.")
            inner_done()

        def failed(e):
            self.ai_said("No answer came.")
            inner_failed(e)
        self.last_said = ""
        wants = re.search(r"\b(create|make|build|install|set ?up|want|need)\b.*\b(vm|virtual machine|windows|ubuntu|debian|fedora|mint|arch|linux|mac ?os)\b", text, re.I)
        why = re.search(r"\b(warnings?|advice|suggestions?|explain|this mean|do first)\b", text, re.I)
        if not why and (subject[0] == "draft" or (wants if subject[0] == "computer" else NEW_VM.search(text)) and not ai.about_board(text)):

            def over():
                self.say_here(subject, self.talk[-1][1])
                done()
            self.ask_model(self.model(), text, over, failed)
            return
        at = subject[1:] if subject[0] == "vm" else None if why else jobs.named(text, [(v["name"], (uri, v["uuid"])) for uri, d in self.data.items() if isinstance(d, dict) for v in d["vms"]])
        if at and not why:
            self.do_job(at, text, subject, done, failed)
            return
        self.need_engine()
        size, tips = self.model(), self.advice.tips

        def answered(answer):
            self.say_here(subject, answer)
            done()
        self.bg(lambda: self.answer_here(size, text, subject, tips), answered, "Asking the AI", failed)

    def do_job(self, at, text, subject, done, failed):
        """Open the page of a VM that a sentence is about, or show the change that it asks for. Nothing changes before the person approves."""
        self.need_engine()
        uri, uuid = at
        size, tips, local, about = self.model(), self.advice.tips if subject == ("vm", *at) else [], uri == gpu.URI, ("vm", *at)

        def work():
            root = self.hosts[uri].xml(uuid)
            job, how = self.engine.sort(size, text, self.vm_line(root), local)
            if job == "question":
                return job, how, root, self.answer_here(size, text, about, tips)
            return job, how, root, ""

        def got(result):
            job, how, root, answer = result
            if self.advised != subject and job not in jobs.JOBS and answer:
                self.last_said = answer         # it is kept, with the name of its VM
            elif self.advised != subject:
                self.last_said = "Not done, because you chose another VM or page meanwhile. Ask again to do it."
                self.say(self.last_said)
            elif job not in jobs.JOBS:
                self.say_here(subject, answer or "I can't do that. I can open the right page for this VM, and change its memory or processors, for example: give it more memory.")
            elif self.vm(*at):
                self.start_job(at, text, job, how, root, tips)
            done()
        self.bg(work, got, "Asking the AI", failed)

    def start_job(self, at, text, job, how, root, tips):
        uri, uuid = at
        _model, node, words, _local = jobs.JOBS[job]
        node = node.format(at="|".join(at))
        change = None
        if job in ("memory", "processors") and how != "open":
            facts, rows = self.size_choices(uri, root)
            kind, now = "memory" if job == "memory" else "vcpus", jobs.size_now(root, job)
            most = (facts["memory"] - 2) * 1024 if job == "memory" else facts["threads"]
            why = jobs.by_hand(root, job)
            if not why:
                change, why = jobs.target(job, jobs.how_said(text, how), jobs.number(text, job), now, rows[kind], most if self.hosts[uri].local else 1 << 40)
            words = why or f"{root.findtext('name')} has {jobs.shown(job, now)} now. The change would make that {jobs.shown(job, change)}. It is saved only when you approve it" + (
                ", and counts from the next start." if self.vm(*at)["state"] in ("running", "paused") else ".")
        if job == "fault":
            words = "\n".join([words, *("•  " + t["text"] for t in tips if t["level"] in ("bad", "caution"))][:4])
        self.last_said = words
        self.go(node)
        if self.advised != ("vm", *at):         # the page before had changes that the person wants to keep
            return
        self.advice.say(words)
        self.say(words.replace("\n", " "))      # the pages of the AI and of the warnings are not open now, so the line at the bottom has it, too
        if change:
            def saved(_result):
                self.go(self.current)
                self.say(f"Saved. {root.findtext('name')} has {jobs.shown(job, change)}" + (" from its next start." if self.vm(*at)["state"] in ("running", "paused") else "."))
            self.approve_settings(uri, uuid, "Memory" if job == "memory" else "Processor", lambda r: jobs.resize(r, job, change), saved)

    last_said = ""                              # the AI's last answer, for ai_said()

    def say_here(self, subject, text):
        """An answer has come. ask_here() puts it below the question. For a new VM it is also shown with that one."""
        self.last_said = text
        if subject[0] == "draft" and subject[1] in self.drafts:
            self.drafts[subject[1]].say(text)

    @staticmethod
    def vm_line(root):
        """What a VM is, in one or two sentences for the AI."""
        now, title = made.have(root), system_of(root)[1]
        return (f"This VM is called {now['name']}. It runs {title or 'an unknown system'}, with {now['memory'] / 1024:g} GiB of memory, {now['vcpus']} processor "
                f"threads, {made.FIRMWARE[now['firmware']]}, {len(now['cards'])} passed-through PCI devices and {len(now['disks'])} disks.")

    def answer_here(self, size, question, subject, tips):
        """An answer from the advice, from what the VM has, and from the compendium. Nothing else is used."""
        lines = [t["text"] for t in tips]
        guest = self.new_system()
        if subject[0] == "vm":
            root = self.hosts[subject[1]].xml(subject[2])
            key = system_of(root)[0]
            guest = key if key != "other" else None
            lines.append(self.vm_line(root))
        lines += [x.KNOWN for x in (nested, sound) if x.ASK.search(question)]
        boards.ROOT = gpu.ROOT
        facts = compendium.facts_for(question, guest=guest)
        known = [] if facts["nothing"] else re.findall(r"(?m)^\[\d+\] (.*)$", facts["text"])
        everything = lines + known
        answer, used = self.engine.ask_board(size, question, "\n".join(f"[{i}] {t}" for i, t in enumerate(everything, 1)), compat.board()[0])
        if not used:
            return "Nothing here or on record answers that. I will not guess."
        return "\n".join(["In the AI's words, which can be wrong:  " + answer, "It is based on:", *("•  " + everything[n - 1] for n in used)])
