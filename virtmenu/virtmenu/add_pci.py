"""Add hardware, Host PCI device: real hardware of the computer for a VM that exists already.

It works like the page of a new VM: one tick takes the whole IOMMU group, and the same warnings and questions come first. The change itself is a
passthrough setup, the same as on the page Hardware passthrough, because only that unmounts a disk before the VM takes it and gives everything back."""
from gi.repository import Gtk

from . import core, details, gpu, patient, vital
from .gpu_pages import takes_turns, usb_along, without_screen
from .pick_hardware import HardwarePicker
from .ui import Form, clear, label

URI = gpu.URI


def with_more(old, root, picks, devs, uuid, name):
    """The passthrough setup that the VM has, with more devices. old: its setup now, or {}. root: its definition. picks: the addresses that come on
    top. Everything else that was set up stays as it is, such as the picture in the window and the card's BIOS file."""
    # A setup of the mode "keep" only shows a picture. Its cards were given to the VM by something else, and that stays in charge of them
    if old.get("mode") == "keep":
        mine = []
    else:                                       # a card that is in another slot since then is found again
        mine = [a for a in gpu.follow(old, devs)[0]["devices"] if a in devs] if old else []
    whole = gpu.expand(devs, [*mine, *picks])[0]
    d = dict(uuid=uuid, vm=name, mode="switch", devices=whole, hide_kvm=bool(old.get("hide_kvm")), vital=gpu.vital_now(devs, whole))
    if window := old.get("window"):
        d["window"] = dict(mib=window["mib"], size=window["size"], private=bool(window.get("link")))
    if rom := {a: r for a, r in old.get("rom", {}).items() if a in whole}:
        d["rom"] = rom
    cards = any(devs[a].is_gpu for a in whole)
    turns = cards and takes_turns(d, devs)
    return dict(d, no_video=cards and without_screen(old, root, turns, "auto"), usb=usb_along(old, root, turns, "auto", whole, devs))


def can_go_in_now(devs, whole):
    """Whether it is worth trying to put this into a VM that runs. Only one device by itself: the rest of a group would still be with Ubuntu, and Linux
    then refuses all of it. A graphics card or a disk that is in use needs the preparations that are made at a start."""
    return len(whole) == 1 and not devs[whole[0]].is_gpu and not devs[whole[0]].critical


class AddPciPages:
    """This part of the page Add hardware."""

    def add_pci_part(self, uri, uuid, slot):
        """Fill the page's slot for real hardware. Returns the function of the button Add."""
        if uri != URI:                          # the setups for passthrough are only made for the VMs of this computer's system
            return self.add_pci_there(uri, uuid, slot)
        devs, root = gpu.scan(), self.hosts[uri].xml(uuid)
        has = {details.pci_address(h) for h in root.findall("devices/hostdev") if h.get("type") == "pci"}
        name, users = self.hosts[uri].dom(uuid).name(), self.sharers_of(uuid)      # asked once, or every click would wait for libvirt
        subject, said = ("vm", uri, uuid), Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)

        def plan():
            return with_more(self.gpu_plans().get(uuid) or {}, root, picker.chosen(), devs, uuid, name)

        def warnings_for(d):
            return gpu.review(d, devs, users=users)[2]

        def changed():
            """The warnings for what is ticked now, on the page and in the AI's words."""
            clear(said)
            picks = picker.chosen()
            found = vital.losses(devs, gpu.expand(devs, picks)[0])
            for t in warnings_for(plan()) if picks else ():
                said.pack_start(label("!  " + t, "bad" if isinstance(t, gpu.Risk) else "caution"), False, False, 0)
            said.show_all()
            if tuple(self.advised or ()) == subject:            # the cursor may be on another VM by now
                self.advice.say(vital.words(found))
            self.ai_noticed(subject, vital.words(found))

        picker = HardwarePicker(devs, held=self.using(uri)["cards"], changed=changed, every=True, has=has)
        slot.pack_start(picker, False, False, 0)
        slot.pack_start(said, False, False, 0)

        def add():
            picks = picker.chosen()
            if not picks:
                self.message("Tick a device first.", "What the VM has already is marked in the list.")
                return
            d = plan()
            warnings = warnings_for(d)
            if not self.take_risks(warnings):
                return
            whole = gpu.expand(devs, picks)[0]
            on = self.vm(uri, uuid)["state"] != "shut off"
            if not on or not can_go_in_now(devs, whole):
                self.approve_setup(d, warnings)
                return

            def now():
                try:
                    self.hosts[uri].add_device(uuid, "hostdev", "pci_" + whole[0].replace(":", "_").replace(".", "_"), True)
                    return True
                except core.HostError:          # not every device can be plugged into a running VM
                    return False
            self.do("Adding hardware", now, lambda went: self.go(f"group|{uri}|{uuid}|cards") if went else self.approve_setup(d, warnings))
        return add

    def add_pci_there(self, uri, uuid, slot):
        """The same for a VM on another computer. libvirt there tells the groups, but not what that computer needs itself."""
        h, f = self.hosts[uri], Form()
        box = f.combo("dev", "Device", [("", "Loading…")])
        slot.pack_start(f, False, False, 0)

        def loaded(found):
            box.remove_all()
            for val, text in found or [("", "None found")]:
                box.append(val, text)
            box.set_active(0)
        self.bg(lambda: h.node_devices("pci"), loaded)

        def add():
            dev = f["dev"]
            if not dev:
                self.message("Choose a device first.", "")
                return
            # Asking the other computer can take a while, so the window must not wait for it
            self.do("Looking up its group", lambda: (h.node_group(dev), dict(h.node_devices("pci"))), lambda found: ask(*found))

        def ask(whole, names):
            text = "This goes to the VM: " + ", ".join(names.get(n, n) for n in whole) + "."
            if len(whole) > 1:
                text += " The motherboard wires it together, so it can only go as a whole."
            if not self.take_risks([gpu.Risk(text + " Virt Menu cannot see what the other computer needs itself. If its own disk, its only network connection or its only graphics card "
                                             "is among this, that computer can freeze or be out of reach when the VM starts.")]):
                return

            def work():
                on = self.vm(uri, uuid)["state"] != "shut off"
                given = {details.pci_address(x) for x in h.xml(uuid).findall("devices/hostdev") if x.get("type") == "pci"}
                new = [n for n in whole if core.pci_of_node(n) not in given]
                if not new:
                    raise core.HostError("The VM has all of this already.")
                if on and len(whole) == 1:
                    try:
                        h.add_device(uuid, "hostdev", new[0], True)
                        return "now"
                    except core.HostError:
                        pass                    # then it gets it at the next start
                h.add_devices(uuid, "hostdev", new)
                return "later" if on else "now"

            def done(when):
                if when == "later":
                    self.message("Added for the next start.", "Shut the VM down fully and start it again.", Gtk.MessageType.INFO)
                self.go(f"group|{uri}|{uuid}|cards")
            self.do("Adding hardware", work, done)
        return add

    def sharers_of(self, uuid):
        """The other VMs with hardware in their settings, for gpu.review(): {address: {uuid: name as in the lists}}."""
        try:
            users = self.hosts[URI].hardware_users(uuid)
        except (core.libvirt.libvirtError, patient.Busy):       # only the lines about other VMs are missing then
            return {}
        return {a: {u: (self.vm(URI, u) or {}).get("name", name) for u, (name, _on) in vms.items()} for a, vms in users.items()}
