"""What the page Hardware has beyond virt-manager: settings that only this program knows. They stand below virt-manager's own fields, so that those are where the person looks for them.

Each function gets view, the open vm_hardware_pages.HardwareView, and s, the Sheet with the fields of the part. What is touched here is saved by the same button Apply."""
from gi.repository import Gtk, Pango

from . import disk_use, firmware, gpu
from . import vm_hardware as hw
from .devices import get
from .ui import button, clear, label, row

IO = [("", "Hypervisor default"), "native", "threads", "io_uring"]
KEYS = [("", "Automatic"), "en-us", "en-gb", "de", "fr", "es", "it", "ja"]
MARKS = {"bad": ("✗  ", "bad"), "caution": ("!  ", "caution"), "good": ("✓  ", "good"), "note": ("", "dim-label")}         # level of a note: (the mark before it, its style)


class Values:
    """Fields of several forms under the names that core_pages.CoreChoice knows them by."""

    def __init__(self, reads):
        self.reads = reads

    def __getitem__(self, name):
        return self.reads[name]()


def suggested(view, s, what, use):
    """A list of the sizes that make sense for this VM on this computer, the best one with a star and the reason beside it. what: "vcpus" or "memory".
    use(n): puts the chosen one into the fields. The list itself is nothing that is saved."""
    _facts, rows = view.app.size_choices(view.uri, view.root)
    box = s.form.combo("suggested", "Suggested sizes", [("", "Choose…"), *((str(n), text + (" ★" if best else "") + (f", {why}" if why else "")) for n, text, why, best in rows[what])])
    for cell in box.get_cells():                        # the reasons are long, and the closed list must not push the page wider
        cell.set_property("width-chars", 28)
        cell.set_property("ellipsize", Pango.EllipsizeMode.END)
    box.connect("changed", lambda w: use(int(w.get_active_id())) if s.ready and w.get_active_id() else None)


def cpu(view, s, many, top, by_hand):
    """How far the number of CPUs can grow while the VM runs, and the cores that it runs on. many: the field with the number. top: the form of the topology. by_hand: its tick."""
    app, root = view.app, view.root
    s.section("More")
    f, most = s.form, int(root.findtext("vcpu") or 1)

    def use(n):
        """A size was picked. A topology by hand would hold the number back, so its tick goes."""
        if top["topology"] and n != shape():
            by_hand.set_active(False)
        many.set_value(n)
    suggested(view, s, "vcpus", use)
    limit = s.spin("most", "Most it can grow to", most, 1, 1024, what="vcpus", hint="While it runs. It is never less than the vCPU allocation.")
    was = [many.get_value_as_int()]

    def shape():
        return top["sockets"] * top["cores"] * top["threads"]

    def follow(_w):
        """A VM that could not grow still can't afterwards. One that could keeps its limit. With a topology, the limit is what that gives, because libvirt asks for it."""
        now = many.get_value_as_int()
        if s.ready:
            limit.set_value(shape() if top["topology"] else now if limit.get_value_as_int() == was[0] else max(now, limit.get_value_as_int()))
        was[0] = now
    many.connect("value-changed", follow)
    for k in ("sockets", "cores", "threads"):
        top.rows[k][1].connect("value-changed", follow)
    by_hand.connect("toggled", follow)
    s.sets_to("vcpus", hw.set_vcpus, lambda: (many.get_value_as_int(), f["most"]))

    def numbers(n):
        """Other cores were chosen, so the fields above follow. n: see CoreChoice."""
        by_hand.set_active(bool(n["topology"]))
        for k, v in (n["topology"] or {}).items():
            if k in top.rows:
                top.rows[k][1].set_value(int(v))
        many.set_value(n["now"])
        limit.set_value(n["max"])
    values = Values(dict(now=many.get_value_as_int, max=limit.get_value_as_int, **{k: (lambda k=k: top[k]) for k in ("topology", "sockets", "cores", "threads")}))
    where = app.core_choice(s, values, view.uri, view.uuid, root, numbers, lambda: s.touch("cores"))
    s.sets_to("cores", lambda r, _dev, put: put(r), lambda: where.alter(root))
    s.add_row(row(button("Divide the cores among VMs…", lambda: app.go(f"cores|{view.uri}"))))

    def wrong():
        if top["topology"] and many.get_value_as_int() > shape():
            return f"{top['sockets']} sockets with {top['cores']} cores and {top['threads']} threads each make {shape()}, not {many.get_value_as_int()}. Change them, or turn the button off."
        if top["topology"] and f["most"] != shape():
            return f"With this topology, the VM can grow to {shape()}, not {f['most']}. Change one of them."
        return where.missing()
    s.wrong = wrong


def memory(view, s, now, most):
    """Sizes that make sense, and the balloon, through which a running VM gets less memory or more. now, most: the fields with the memory and its limit."""
    root = view.root
    s.section("More")

    def use(size):
        """A VM that could not grow still can't afterwards. One that could keeps its limit."""
        if most.get_value() == now.get_value():
            most.set_value(size)                        # takes a larger present amount along
        now.set_value(size)
    suggested(view, s, "memory", use)
    s.combo("balloon", "Memory balloon", [("virtio", "VirtIO"), ("none", "None")], get(root, "devices/memballoon/@model") or "virtio", hw.set_balloon,
            hint="It changes the memory of a VM that runs. Without it, the current allocation only counts from the next start on.")


def about_firmware(view, want, disks=None):
    """[(level, text)] about giving the VM this firmware. disks: what is on its disks, or None to look now, which belongs into the background."""
    root = view.root
    disks = disks or hw.core._try(lambda: view.h.look_at_disks(view.uuid)) or firmware.together([None])        # without an answer they count as disks that can't be read
    plan = view.app.gpu_plans().get(view.uuid) if view.uri == gpu.URI else None
    return firmware.notes(root, want, firmware.tpm(root), disks, firmware.is_windows(root), plan, lambda x: gpu.needs_link(hw.ET.tostring(x, encoding="unicode")))


def firmware_notes(view, s, f):
    """What is special about a firmware for this VM. It shows only after the person has chosen one."""
    box = s.add_row(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6))

    def chosen(*_):
        want = f["firmware"]
        if want.startswith("/") or not s.ready:
            clear(box)
            return

        def show(said):
            if box.in_destruction() or f["firmware"] != want:
                return
            clear(box)
            for level, text in said:
                mark, style = MARKS[level]
                box.pack_start(label(mark + text, style), False, False, 0)
            box.show_all()
        view.app.bg(lambda: about_firmware(view, want), show, failed=lambda _e: None)
    f.rows["firmware"][1].connect("changed", chosen)


def disk(view, s, d):
    """The I/O method, floppies and sticks, and who else has this disk."""
    app, h, device = view.app, view.h, d.get("device", "disk")
    s.combo("io", "I/O method", IO, get(d, "driver/@io"), hw.set_at("driver/@io"))
    medium = next((m for m in h.media(view.uuid) if m["target"] == get(d, "target/@dev")), None) if h.local else None
    if medium:
        s.add_row(app.medium_box(view.uri, view.uuid, medium))
    if device in ("disk", "lun") and (at := disk_use.source(d)):
        s.add_row(app.shared_note(view.uri, view.uuid, at))


def interface(view, s, _d):
    s.add_row(row(button("Networks on this computer" if view.h.local else "Networks on that computer", lambda: view.app.go(f"nets|{view.uri}"))))


def screens(view, s):
    s.add_row(row(button("Turn the virtual screen on or off", lambda: view.app.go(f"virtual|{view.uri}|{view.uuid}"))))


def graphics(view, s, d):
    s.section("More")
    s.combo("keymap", "Keyboard layout", KEYS, d.get("keymap"), hw.set_at("@keymap"))
    screens(view, s)


def video(view, s, d):
    s.section("More")
    s.entry("vram", "Video memory (KiB)", get(d, "model/@vram"), hw.set_at("model/@vram"), hint="Empty for the usual amount.")
    s.entry("heads", "Screens", get(d, "model/@heads"), hw.set_at("model/@heads"))
    f = s.form
    s.wrong = lambda: next((f"{text} must be a number." for k, text in (("vram", "The video memory"), ("heads", "The number of screens")) if f[k] and not f[k].isdigit()), "")
    screens(view, s)


def sound(view, s, _d):
    s.add_row(view.app.sound_box(view.uri, view.uuid, view.root))


def hostdev(view, s, d):
    if d.get("type") != "pci":
        return
    s.path("romfile", "Video BIOS file", get(d, "rom/@file"), hw.set_at("rom/@file"), browse=view.h.local, hint="Empty for the card's own.")
    if view.uri == gpu.URI:
        s.add_row(row(button("Hardware passthrough", lambda: view.app.go(f"gpu|{view.uri}|{view.uuid}"))))


BY_KIND = {"interface": interface, "graphics": graphics, "video": video, "sound": sound, "audio": sound, "hostdev": hostdev}
