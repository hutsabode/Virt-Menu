"""Pages for Fedora's virtio drivers in Windows VMs."""
import re

from . import core, drivers, firmware, gpu, tools_disc
from .names import ADD_DRIVERS, DRIVER_DISC, HELPER_DISC, PUT_CD
from .ui import Form, Page, Table, button, label, row

URI = gpu.URI


def guess(xml, seen):
    """("windows", "linux" or "", name) from the last look, or from what the VM was created for."""
    if seen.get("system"):
        return seen["system"], seen["name"]
    os_id = ""
    for e in xml.iter():
        if e.tag.startswith("{http://libosinfo.org/") and e.tag.endswith("}os"):
            os_id = e.get("id", "")
    if m := re.search(r"microsoft\.com/win/(\w+)", os_id):
        return "windows", "Windows " + m[1]
    return ("linux", os_id.rpartition("//")[2].replace("/", " ")) if os_id else ("", "")


def verdict(system, name):
    """Can Fedora's drivers go into it? None when that is not known yet."""
    return None if not system else system == "windows" and bool(re.search(r"Windows 1[01]\b", name))


def version_text(seen):
    have = seen.get("have") or {}
    if seen.get("put"):
        return seen["put"] + " (put in, not checked since)"
    return drivers.main_release(have) if have else "none" if seen.get("system") == "windows" else "not checked"


class DriverPages:
    """The list of all VMs with their driver versions, and the page of one VM. The work inside a VM's disk is done by the root tool, because only
    root can read those disks."""
    offered = None                              # what Fedora has, once it was asked in this run

    def driver_row(self, v, seen):
        """One line of the list: ((name, system, supported, version), uuid). seen: what the last look into the VM found. A VM that was never looked
        into is judged by its definition."""
        try:
            system, name = guess(self.hosts[URI].xml(v["uuid"]), seen)
        except core.libvirt.libvirtError:
            system, name = "", ""
        fits = verdict(system, name)
        return (v["name"], name or "not known yet", "yes" if fits else "look first" if fits is None else
                "not needed, it has its own" if system == "linux" else "no",
                "its own" if system == "linux" else version_text(seen)), v["uuid"]

    def add_drivers(self, uri, uuid):
        """The button Add Drivers: Fedora's newest release into this VM, in one step. Another release can be picked on the page Windows drivers.

        The button is there for every VM. Whether this one can use the drivers is only said here, after the click. A system that is not known yet
        is no reason to stop, because the root tool looks into the VM first and changes nothing when it finds no Windows."""
        v = self.vm(uri, uuid)
        if not v:                               # deleted a moment ago, and the list does not know it yet
            return
        if not self.hosts[uri].local:           # root on this computer can't write into a VM there
            self.offer_disc(uri, uuid, f"{v['name']} runs on another computer.", f"{ADD_DRIVERS} writes into the VM's disk, and virtual-virtman can only do that on the computer that the "
                            f"VM runs on: {self.hosts[uri].label}. Open virtual-virtman there for it.\n\n{DRIVER_DISC} works from here: you install the drivers yourself, inside Windows. "
                            "Linux has them already.")
            return
        try:
            system, name = guess(self.hosts[uri].xml(uuid), drivers.seen().get(uuid, {}))
        except core.libvirt.libvirtError as e:
            self.message("The VM could not be read.", str(e))
            return
        # The CD is offered in each of these windows, also where virtual-virtman itself can't do anything. What to do with it is the person's choice.
        if system == "linux":
            self.offer_disc(uri, uuid, f"{v['name']} has its drivers already.", "Linux brings its own virtio drivers and updates them with the system. There is nothing to add.")
        elif verdict(system, name) is False:
            self.offer_disc(uri, uuid, f"virtual-virtman can't add drivers to {name}.", "It does that for Windows 10 and 11, because Fedora's current drivers are made for them. "
                            "You can still put the CD in and look there for a driver that fits.")
        else:
            # An encrypted disk decides which way works, so it is known before the question comes. No password is needed for this look, and one
            # that fails is no reason to stop.
            self.bg(lambda: self.hosts[uri].look_at_disks(uuid), lambda disks: self.ask_drivers(uri, uuid, disks), "Looking at the VM's disk",
                    failed=lambda _e: self.ask_drivers(uri, uuid, firmware.together([None])))

    def offer_disc(self, uri, uuid, title, text, start=True):
        """Say why nothing is added here, with a button for the CD all the same. start: see driver_disc()."""
        if self.ask(title, text, DRIVER_DISC):
            self.driver_disc(uri, uuid, start)

    def ask_drivers(self, uri, uuid, disks):
        """The window of Add Drivers with its two ways: virtual-virtman puts the drivers in, or the CD goes into the VM and the person installs them there.
        disks: what firmware.together() says about the VM's disks."""
        v = self.vm(uri, uuid)
        if not v:
            return
        off, locked = v["state"] == "shut off", disks["locked"]
        if disks["empty"]:
            # Windows Setup can need a driver from the CD to see the disk. The VM is not started, because the disc with Windows may not be in yet.
            self.offer_disc(uri, uuid, f"No system is installed in {v['name']} yet.", f"Its disk is empty, so there is nothing that {ADD_DRIVERS} could put something into.\n\n"
                            f"Install Windows first: press {PUT_CD} below the VM's screen, choose the installation disc and start the VM. If Windows Setup does not "
                            "see the disk, it finds the driver for it on the driver CD.", start=False)
            return
        if locked:
            text = f"This VM's disk is encrypted{' with BitLocker' if locked == 'BitLocker' else ''}, so virtual-virtman can't write to it.\n\n"
            text += f"{DRIVER_DISC} works all the same: you install the drivers inside Windows, from the CD."
            text += (f" {HELPER_DISC}, below the VM's screen, has them too, together with virtual-virtman's helper." if tools_disc.on_disc() else "") + "\n\n"
            text += (f"{ADD_DRIVERS} will most likely fail while the VM is off." if off else
                     f"{ADD_DRIVERS} works only if the guest agent runs in Windows, because that one writes from inside. The network of the VM may stop for a moment then.")
        else:
            text = ("This adds Red Hat's virtio drivers for disk, network and memory, in the newest version that Fedora has. If that is not on this computer yet, "
                    "it is downloaded first, about 850 MB.\n\n")
            text += ("The VM is off, so they are written to its disk, and Windows installs them when it starts." if off else
                     "The VM is on, so its guest agent installs them now. Its network may stop for a moment. Save your work in it first.")
            if tools_disc.on_disc():
                text += (f"\n\nThe SPICE tools for copy and paste {'and the guest agent go' if off else 'go'} in with them, as with Red Hat's guest tools.")
            text += (f"\n\n{DRIVER_DISC} is the other way: you install them yourself, inside Windows.")
        text += "\n\nA snapshot of the VM first is a good idea, because it can undo everything."
        # The button that is most likely to work is the coloured one. Both are always there.
        ways = (DRIVER_DISC, ADD_DRIVERS) if locked else (ADD_DRIVERS, DRIVER_DISC)
        said = self.ask(f"Add drivers to {v['name']}?", text, ways[0], other=ways[1])
        way = said and ways[said == "other"]
        if way == DRIVER_DISC:
            self.driver_disc(uri, uuid)
        elif way:
            self.if_installed(uri, uuid, ADD_DRIVERS, lambda: self.put_newest_drivers(uri, uuid))   # for a disk that only root can look at

    def put_newest_drivers(self, uri, uuid):
        """The end of Add Drivers, when the person chose that virtual-virtman does it."""
        v = self.vm(uri, uuid)
        if v:
            self.root_steps("Adding the drivers", [(["drivers-put", uuid], None)],
                            lambda out: self.drivers_are_in(uri, uuid, v["state"] == "shut off", out), disc=self.by_hand_drivers(uri, uuid))

    def drivers_are_in(self, uri, uuid, off, out):
        """After Add Drivers. off: the VM was off, so Windows installs them only when it starts, and until then it can't be known whether it takes them."""
        self.say(f"The drivers are in {self.vm(uri, uuid)['name']}. Windows installs them " + ("when it starts" if off else "now"))
        if not off and "LINK-YES" in out.split():
            self.ask_fast_card(uri, uuid, "LINK-YES")

    def fast_card(self, uri, uuid):
        """The button of the warning about a slow card: look whether Windows has the driver, and then ask."""
        self.root_steps("Looking for the driver of the fast network card", [(["link-look", uuid], None)],
                        lambda out: self.ask_fast_card(uri, uuid, next((w for w in out.split() if w.startswith("LINK-")), "LINK-UNKNOWN")))

    def ask_fast_card(self, uri, uuid, found):
        """Whether the VM's card on the private network shall be a virtio one. It is the person's choice in every case. found: the word that gpu.link_ready() gave."""
        name = self.vm(uri, uuid)["name"]
        if found == "LINK-FINE":
            self.say(f"{name} has the fast card already. It counts once the VM was shut down fully and started again")
            return
        text = (f"This card carries the picture of {name} and what other screens and Move Programs show on its monitors. The simulated one that it has now is slow. "
                "The fast one counts after a full shutdown and a start. A restart inside the VM isn't enough.\n\n")
        text += {"LINK-YES": "The driver for it is there.",
                 "LINK-NO": f"Windows doesn't have the driver for it (NetKVM). If you change the card now, {name} loses its picture here and its monitors for other screens from the next start on, until the driver is in "
                            f"or you choose the old card again. {ADD_DRIVERS} on the page Windows drivers puts it in. If you did that while the VM was off, start it once first.",
                 }.get(found, f"Whether Windows has the driver for it (NetKVM) couldn't be found out. Without it, {name} loses its picture here and its monitors for other screens from the next start on. "
                              "Without a guest agent in the VM this can only be looked up while it is off.")
        text += "\n\nYou can change it back at any time: it is the card on the network virtmenu-picture in the VM's hardware, with the card model e1000e."
        if self.ask(f"Give {name} the fast network card?", text, "Change it" if found == "LINK-YES" else "Change it anyway"):
            self.root_steps("Changing the network card", [(["link-fast", uuid], None)],
                            lambda _o: self.say(f"{name} has the fast card from its next start. Shut it down fully for that"))

    def by_hand_drivers(self, uri, uuid):
        """What root_steps() offers when the drivers could not be added: the text of its button, and what that does."""
        return DRIVER_DISC, lambda: self.driver_disc(uri, uuid)

    def driver_disc(self, uri, uuid, start=True):
        """Put the driver CD into the VM and show the VM's screen, as helper_disc() does. This is the way that needs neither the guest agent nor a disk
        that can be read from outside. The next step is said below the screen, see desk_note(). start: start the VM if it is off."""
        h, disc = self.hosts[uri], drivers.disc()
        if not disc and h.local:
            self.message("The driver CD is not on this computer.", f"It comes with the package {drivers.PACKAGE}. Install that, then try again.")
            return

        def inserted(_r):
            self.drivers_by_hand = self.drivers_by_hand | {uuid}
            self.show_for_disc(uri, uuid, start)
        self.do("Inserting the driver CD", lambda: h.insert_disc(uuid, h.bring_ours(disc or drivers.DISC, "drivers", self.copied("the driver CD", h))), inserted)

    def page_drivers(self):
        """All VMs of this computer, and the releases that are here. Fedora is asked in the background, once in each run, so that the page opens at
        once and also without the internet."""
        p = Page("Windows drivers", "Windows VMs need Red Hat's virtio drivers for the fast types of disk, network and memory. Fedora "
                 "publishes them, signed by Microsoft. Linux VMs have them already.")
        d, seen = self.data.get(URI), drivers.seen()
        if not isinstance(d, dict):
            p.add_row(label("Not connected to this computer's VMs yet."))
            return p
        p.heading("Your VMs")
        p.add_row(Table(["VM", "System", "Supported", "Driver version"], [self.driver_row(v, seen.get(v["uuid"], {})) for v in d["vms"]],
                        on_open=lambda u: self.go(f"vmdrivers|{URI}|{u}")))
        p.add_row(label("Double-click a VM to check, add, update or go back.", "dim-label"))
        p.heading("Releases")
        here = drivers.installed()
        p.add_row(label("On this computer: " + (", ".join(here) or "none") + ". Every release you download is kept."))
        state = p.add_row(label("Asking Fedora…"))
        bar = p.add_row(row())

        def show(found):
            DriverPages.offered = found
            # The person may have left the page while Fedora was asked.
            if not state.get_parent():
                return
            newest = found[0]
            state.set_text(f"Fedora's newest release is {newest}" + (", and it is here." if newest in here else "."))
            if newest not in here:
                bar.pack_start(button(f"Download {newest} (about 850 MB)", lambda: self.root_steps(
                    "Downloading Fedora's drivers", [(["drivers-get", newest], None)], lambda _o: self.go("drivers")),
                    "suggested-action"), False, False, 0)
                bar.show_all()
        if self.offered:
            p.after_show = [lambda: show(self.offered) and False]
        else:
            self.bg(drivers.releases, show, failed=lambda e: state.get_parent() and state.set_text(str(e)))
        return p

    def page_vmdrivers(self, uri, uuid):
        """One VM: what it has, and any release to put in, newer or older. It never changes anything by itself, and checking only reads. An older
        release is offered too, because a new driver can make things worse."""
        v = self.vm(uri, uuid)
        p = Page("Windows drivers", "Fedora's virtio drivers for this VM.")
        if uri != URI:
            p.add_row(label("This works with the VMs of this computer only."))
            return p
        seen = drivers.seen().get(uuid, {})
        system, name = guess(self.hosts[uri].xml(uuid), seen)
        fits, on = verdict(system, name), v["state"] != "shut off"
        node = f"vmdrivers|{uri}|{uuid}"

        def look():
            self.root_steps(f"Looking into {v['name']}", [(["drivers-look", uuid], None)], lambda _o: self.go(node))
        p.add_row(label(f"System: {name or 'not known yet'}"))
        if system == "linux":
            p.add_row(label("✓  Linux has its own virtio drivers and updates them with the system. There is nothing to add.", "good"))
            return p
        if fits is False:
            p.add_row(label("Fedora's current drivers are made for Windows 10 and 11, so none can be added here."))
            p.add_row(row(button("Look again", look)))
            return p
        have = seen.get("have") or {}
        if "have" in seen:
            p.heading(f"Found on {seen['time']}" if not seen.get("put") else "Found before the last change")
            p.add_row(Table(["Driver", "Version"], [((drivers.WHAT.get(n, n), r), None) for n, r in sorted(have.items())]) if have
                      else label("None of Fedora's drivers."))
        if seen.get("put"):
            p.add_row(label(f"Version {seen['put']} was put in on {seen['time']}. Windows installs it when it starts. Check again after "
                            "that."))
        p.add_row(row(button("Check which version it has", look, *([] if fits else ["suggested-action"]))))
        p.add_row(label("Checking changes nothing in the VM. " + ("It is on, so this needs the guest agent in it. Otherwise shut it down "
                                                                  "first." if on else "It is off, so its disk is read."), "dim-label"))
        p.heading("Add, update or go back")
        here = drivers.installed()
        f = p.add_row(Form())
        found = sorted({*here, *(self.offered or [])}, key=drivers.key, reverse=True)
        newest = found[0] if found else ""
        if not self.offered:
            self.bg(drivers.releases, lambda r: (setattr(DriverPages, "offered", r), self.current == node and self.go(node)),
                    failed=lambda e: self.say(str(e)))
        before = seen.get("before")
        f.combo("version", "Version", [(r, r + (" (newest)" if r == newest else "") + (" (the one before)" if r == before else "") +
                                        ("" if r in here else ", download about 850 MB")) for r in found], newest)

        def put():
            r = f["version"]
            if not r:
                self.message("No version is known yet. Check the internet connection.")
                return
            older = any(drivers.key(x) > drivers.key(r) for x in [*have.values(), *([seen["put"]] if seen.get("put") else [])])
            text = (f"{v['name']} is running, so its guest agent installs them now. Its network may stop for a moment. Save your work in "
                    "it first." if on else f"They are written to the disk of {v['name']}, and Windows installs them when it starts.")
            if older:
                text += ("\n\nThis is an older version. The newer drivers are taken out of Windows. The disk drivers stay as they are, "
                         "because Windows may start from them.")
            text += "\n\nA snapshot of the VM first is a good idea, because it can undo everything."
            said = self.ask(f"Put drivers {r} into {v['name']}?", text, ADD_DRIVERS, other=DRIVER_DISC)     # the same two ways as in ask_drivers()
            if said == "other":
                self.driver_disc(uri, uuid)
            elif said:
                self.root_steps("Adding the drivers", [(["drivers-put", uuid, r], None)], lambda _o: self.go(node), disc=self.by_hand_drivers(uri, uuid))
        p.add_row(row(button(ADD_DRIVERS, put, *(["suggested-action"] if fits else [])),
                      button(DRIVER_DISC, lambda: self.driver_disc(uri, uuid)),
                      button("Snapshots", lambda: self.go(f"snapshots|{uri}|{uuid}"))))
        p.add_row(label("With the drivers in place, you can set the network card's type to virtio on the VM's page Hardware. Leave the disk that "
                        "Windows starts from as it is.", "dim-label"))
        return p
