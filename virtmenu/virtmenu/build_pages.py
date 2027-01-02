"""Pages that put a whole VM together: the hardware list, one approval, and the building itself."""
import json
import os
import threading
import time
import xml.etree.ElementTree as ET

from gi.repository import Gdk, GLib, Gtk

from . import assistant as ai
from . import boot_files, builder, compare, compat, core, debug, discs, drivers, gpu, made, networks, new_hardware, possible, sound
from .distro import HOST
from .advice import MARKS, about_options, better, from_check, from_records, tip
from .details import thread_count
from .draft import OVERVIEW, Draft, driver_tick
from .gpu_pages import UsbPicker
from .host_pages import MACS
from .later import put
from .pick_drive import DrivePicker
from .pick_hardware import HardwarePicker
from .ui import Form, Page, button, label, pretty, row
from .vm_pages import CUTS, with_edits

URI = gpu.URI
WINDOWS = ("windows11", "windows")               # what a disc may be to be used as Windows 11
STATES = {"done": ("✓", "good"), "now": ("▸", "section"), "failed": ("✗", "bad")}


class BuildPages:
    """The pages for building a whole VM."""
    builds = {}                                 # uuid -> what is being built now

    def open_site(self, url):
        Gtk.show_uri_on_window(self, url, Gdk.CURRENT_TIME)

    def build_from(self, settings, said="", part=None):
        """Start a new VM with what is chosen already."""
        was = self.drafts["ai"].now if "ai" in self.drafts else None
        self.drop_draft(URI)
        self.start_draft(self.build_draft(dict(settings), said))
        self.after_filling("ai", part or was)

    def after_filling(self, which, stay=None):
        """Go to the first part that still needs the person, or stay at the part that was open."""
        d = self.drafts[which]
        d.refresh(True)
        self.go(f"part|{which}|{stay or d.first_open()}")

    def page_build(self):
        """The new VM that is being put together, or the page where one starts."""
        self.go(f"part|ai|{self.drafts['ai'].now}" if "ai" in self.drafts else f"create|{URI}" if URI in self.hosts else "connections")

    def build_draft(self, given, said=""):
        """A new VM that installs itself, as a list of parts with their possibilities."""
        data = self.data[URI]
        devs = gpu.scan()
        facts = dict(self.facts(), **self.free_now(URI))
        held = self.using(URI)
        memory, threads = facts["memory"], facts["threads"]
        names = {v["real"] for v in data["vms"]}
        kept = {s["name"] for s in self.drafts_kept(URI)}   # only for the suggested name, so that two that are not built yet differ
        places = self.disk_places()
        nets = self.network_choices(URI)
        d = Draft(self, "ai", "build", "Build a virtual machine for me", self.forget,
                  "Choose what you want. virtual-virtman then gets the system, installs it without questions, passes the graphics card through and adds the "
                  "picture helper. You approve everything before anything changes.")
        go = d.finish("Create this VM", lambda: start(), "You see every change first and approve it. Nothing is made before that.")
        forms = {}
        state = dict(last=None, was={}, iso=None, editions=[], wrong="", hole=False, discs=None, xml={}, uuid=given.get("uuid") or str(builder.uuids.uuid4()))

        def xml_tab(key):
            return lambda page: self.with_xml(d, key, page, state, lambda: answers(), lambda a, edits: with_edits(self.first_xml(a, state["uuid"])[0], edits))
        d.add_overview("Everything is filled in for this system. Click a part to change it.", wrap=xml_tab(OVERVIEW))

        def part(key, icon, title):
            f = forms[key] = Form()
            d.add_part(key, icon, title, "", f, wrap=xml_tab(key) if key in CUTS else None)
            return f
        sysf = part("system", "computer-symbolic", "System")
        systems = [("ubuntu26.04", "Ubuntu 26.04"), ("ubuntu24.04", "Ubuntu 24.04"), ("windows11", "Windows 11"), *MACS]
        system = sysf.combo("system", "System", systems, given.get("system", "ubuntu26.04"))
        sysf.entry("name", "Name of the VM", given.get("name") or next(n for n in ("vm", *(f"vm{i}" for i in range(2, 999))) if n not in names | kept))
        sysf.options("how", "Installation", [("auto", "Install it for me", "virtual-virtman does all of it, you approve the plan", True),
                                             ("own", "I click through the installer", "virtual-virtman only creates the VM. Works with any disc", False)])
        sysf.options("desktop", "Desktop", [(k, t, "", k == "ubuntu") for k, (t, _p) in builder.DESKTOPS.items()], given.get("desktop"))
        isobox = sysf.path("iso", "Windows installation disc", given.get("source") if given.get("system") == "windows11" else "",
                           "The ISO file from microsoft.com/software-download/windows11. virtual-virtman cannot download it for you, because "
                           "Microsoft gives out personal links.")
        site = button("Open Microsoft's download page", lambda: self.open_site(ai.SYSTEMS["windows11"][-1]))
        site.set_halign(Gtk.Align.START)
        found = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        sysf.attach(site, 1, 41, 1, 1)
        sysf.attach(found, 1, 42, 1, 1)
        edition = sysf.combo("edition", "Edition", [("", "Choose the disc first")])
        sysf.entry("key", "Product key", given.get("key", ""), "Optional. Without one, Windows installs and asks you to activate it later.")
        sysf.combo("mac_from", "Start from", [("vm", "A macOS VM that is here already, or its XML file"), ("files", "My own disk images")])
        sysf.combo("mac_vm", "VM", [("", "Choose…"), *((v["uuid"], v["name"]) for v in data["vms"])])
        sysf.path("mac_xml", "Or an XML file", "", "A libvirt definition. Everything in it is kept, QEMU's own options as well.")
        sysf.path("mac_boot", "Disk image that starts macOS", "", "Your own. virtual-virtman does not include or download one.")
        sysf.path("mac_install", "Installation image", "", "Your own copy of macOS, from Apple. Leave it empty if macOS is on the disk already.")
        sysf.path("mac_disk", "Disk with macOS", "", "Leave it empty to create a new disk.")
        user = part("account", "avatar-default-symbolic", "Your account in the VM")
        user.entry("user", "User name", given.get("user") or (ai.re.sub(r"[^a-z0-9_-]", "", os.environ.get("USER", "").lower()) if os.environ.get("USER") != "root" else ""))
        user.entry("password", "Password", given.get("password", ""), secret=True)
        user.entry("again", "Password again", given.get("again", ""), "You sign in to the VM with it. It is only used on this computer.", secret=True)
        user.attach(button("I will click through the installer myself", lambda: sysf.rows["how"][1].choose("own")), 1, 41, 1, 1)
        user.attach(label("virtual-virtman needs these to install the system for you. Without that, nothing has to be filled in here.", "dim-label"), 1, 40, 1, 1)
        vcpus = part("cpu", "application-x-firmware-symbolic", "Processor").options("vcpus", "Processor threads", (), given.get("vcpus"), "threads", 1, 1, threads)
        ram = part("memory", "media-flash-symbolic", "Memory").options("memory", "Memory", (), given.get("memory"), "GiB", 1024, 1, max(memory, 2))
        disk = part("disk", "drive-harddisk-symbolic", "Disk")
        disk.options("disk", "Disk", [("new", "Create a new disk", "it starts small and grows when it is used", True),
                                      ("drive", "Use a hard drive of this computer", "the drive or partition itself, not a file on it. No snapshots", False)],
                     given.get("disk") if given.get("disk") in ("new", "drive") else None)
        panes = boot_files.BootFiles(self, URI, disk, lambda what, path: use(what, path))
        picker = disk.drive("drive", "Hard drive", DrivePicker(self, given.get("drive", ""), lambda: refresh(True)))
        bus = disk.options("bus", "Disk type", (), given.get("bus"))
        disc_tick = driver_tick(disk, given)
        size = disk.options("size", "Size", (), given.get("size"), "GiB", 1, 10, 65536)
        room = label("", "dim-label")
        there = {"" if n == "default" else n: gib for n, _where, gib in places}
        bus.least = size.least = 190            # or in a small window, the folder pane at the right would be cut off
        disk.attach(room, 1, 40, 1, 1)
        disk.combo("pool", "Kept in", [("" if n == "default" else n, f"{n}, {room} GiB free") for n, _where, room in places], given.get("pool", ""))
        if folder := boot_files.kept_folder(given):
            panes.offer(folder)
            put(disk, "pool", folder)
        network = part("network", "network-wired-symbolic", "Network").options("network", "Network", (), given.get("network"))
        d.networks = networks.add_to(forms["network"], self, URI, network, nets, lambda: refresh(True))
        voice = part("sound", "audio-card-symbolic", "Sound").options("sound", "Sound", sound.rows(), given.get("sound"))
        self.survey_sound(lambda: d.alive and (voice.fill(sound.rows()), refresh(True)))
        card = part("card", "video-display-symbolic", "Graphics card and hardware")
        hardware = HardwarePicker(devs, [*(given.get("cards") or ()), *(given.get("devices") or ())], held["cards"])
        card.attach(hardware, 0, 0, 2, 1)
        card.attach(label("Tick one, several or all. What the motherboard wires together always goes together. Without a graphics card the VM gets a simple virtual screen.", "dim-label"),
                    0, 1, 2, 1)
        card.n = 2                              # the fields go below the list
        card.combo("size", "Largest resolution", [(f"{w}x{x}", f"{w} x {x}") for w, x in gpu.SIZES], given.get("picture_size", "3840x2160"))
        card.check("picture", "Direct Access: show the card's picture in virtual-virtman", given.get("picture", True), "Adds the picture helper that All Shot uses, too. Needs another "
                   f"graphics card for {HOST}.")
        usb = UsbPicker(given.get("usb") or (), held=held["usb"])
        part("usb", "media-removable-symbolic", "USB devices").attach(usb, 0, 0, 2, 1)
        extra = part("firmware", "preferences-other-symbolic", "Firmware")
        extra.attach(label("UEFI. Windows 11 also gets Secure Boot and a TPM 2.0.", "dim-label"), 1, 40, 1, 1)

        def answers():
            a = {}
            for f in forms.values():
                a.update({k: f[k] for k in f.fields if k != "size"})
            a["cards"], a["devices"] = hardware.cards(), hardware.others()
            a["usb"] = usb.chosen()
            if a["system"].startswith("macos"):         # its disks are chosen under System
                a["disk"] = "new"
            a["disk_path"] = a["drive"] if a["disk"] == "drive" else ""
            return dict(a, memory=a["memory"] // 1024, size=disk["size"], picture_size=card["size"], card=(a["cards"] or [""])[0])

        def possibilities():
            """The lists of sizes again, because what is recommended depends on the system and the card."""
            key = sysf["system"]
            win = key == "windows11"
            s = dict(system=key if key in ai.SYSTEMS else "other", title=dict(MACS).get(key, ""), source="disc" if win or key.startswith("macos") else "",
                     cards=hardware.cards(), size=size.value or 0, memory=ram.value or 0, vcpus=vcpus.value or 0)
            facts.update(self.free_now(URI))
            for k, _title, rows, _unit in possible.choices(s, facts, nets):
                dict(vcpus=vcpus, memory=ram, size=size, network=network)[k].fill(rows)
            bus.fill(possible.disk_types(s["system"], drivers=bool(drivers.disc())))
            disc_tick.suggest(bus.value == "virtio" or win)

        def look_at_disc(path):
            state.update(iso=path, wrong="", editions=[], hole=False)
            edition.remove_all()

            def got(result):
                if state["iso"] != path or not d.alive:
                    return
                (key, title), eds, state["hole"], maybe = result
                if key not in WINDOWS and os.path.isfile(path):         # any disc is fine. Only the installation by itself needs a known one
                    own(f"This disc{f' is {title}. It' if key else ''} has its own installer, which you click through on the VM's screen. " +
                        ("The hardware is what suits Windows 11, with Secure Boot and a TPM" if maybe else "The hardware is like that for Windows 11, but without Secure Boot, which starts only signed systems") +
                        ". You can change any of it.", foreign=True, maybe11=maybe)
                    return
                state["editions"] = (eds or [(0, "Choose it on the VM's screen")]) if key in WINDOWS else []
                state["wrong"] = "" if key in WINDOWS else title
                edition.remove_all()
                for n, t in state["editions"]:
                    edition.append(str(n), t)
                pro = next((str(n) for n, t in state["editions"] if t.endswith(" Pro")), str(state["editions"][0][0]) if state["editions"] else None)
                want = given.get("edition") if given.get("source") == path else None
                if not (want and edition.set_active_id(want)) and pro:
                    edition.set_active_id(pro)
                if given.get("kept"):
                    d.settled = max(d.settled, time.monotonic() + 1)
                    put(sysf, "edition", given["kept"]["forms"].get("system", {}).get("edition", ""))
                refresh(True)
            if path:
                edition.append("", "Looking at the disc…")
                edition.set_active(0)

                def look():
                    what = discs.identify(path)
                    eds = discs.windows_editions(path) if what[0] in WINDOWS else []
                    return what, eds, what[0] in WINDOWS and discs.damaged(path), what[0] not in WINDOWS and discs.maybe_windows11(path)
                self.bg(look, got, "Looking at the disc", lambda e: got((("", str(e)), [], False, True)))
            else:
                edition.append("", "Choose the disc first")
                edition.set_active(0)

        def problems(a):
            """[(part, what to do there)]"""
            mac, win = a["system"].startswith("macos"), a["system"] == "windows11"
            files = mac and a["mac_from"] == "files"
            out = []
            if not mac or files:
                if a["name"] in names:
                    out.append(("system", f"There is already a VM called {a['name']}. Choose another name."))
                elif self.name_problem(a["name"], names):
                    out.append(("system", self.name_problem(a["name"], names)))
            if win and not a["iso"]:
                out.append(("system", "Choose the Windows 11 installation disc."))
            elif win and not state["editions"]:
                out.append(("system", state["wrong"] or "Wait a moment. The disc is being looked at."))
            if win and a["bus"] == "virtio" and not drivers.disc():
                out.append(("disk", f"Windows cannot see a VirtIO disk without the driver disc. Install the package {drivers.PACKAGE}, or choose NVMe."))
            if not mac:
                wrong = builder.check_user(a["user"], a["password"])
                if not a["user"] or not a["password"]:
                    out.append(("account", "Choose a user name and a password."))
                elif wrong:
                    out.append(("account", wrong))
                elif a["password"] != a["again"]:
                    out.append(("account", "Type the same password twice."))
            if not mac and boot_files.gone(a):
                out.append(("disk", boot_files.gone(a)))
            if a["disk"] == "drive" and not (a["disk_path"] and os.path.exists(a["disk_path"])):
                out.append(("disk", "This hard drive is not there." if a["disk_path"] else "Choose the hard drive."))
            if a["memory"] > memory and (not mac or files):
                out.append(("memory", f"This computer has {memory} GiB. Give the VM less than that."))
            if a["network"] == "none" and not mac and not win:
                out.append(("network", "Ubuntu gets its programs from the internet while it sets itself up, so choose a network."))
            if mac and not files and bool(a["mac_vm"]) == bool(a["mac_xml"]):
                out.append(("system", "Choose a macOS VM or its XML file."))
            if files:
                for k, what in (("mac_boot", "disk image that starts macOS"), ("mac_install", "installation image"), ("mac_disk", "disk with macOS")):
                    if a[k] and not os.path.isfile(a[k]):
                        out.append(("system", f"The {what} is not there: {a[k]}"))
                if not a["mac_boot"] and not a["mac_disk"]:
                    out.append(("system", "Choose the disk image that starts macOS."))
            return out

        def use(what, path):
            """What the person chose in the folder panes. virtual-virtman's own installation makes a new disk or takes a whole drive. With anything else, the VM goes on as one with its own installer,
            where nothing that was chosen so far is lost."""
            name = os.path.basename(path)
            if what == "drive":
                put(disk, "disk", "drive")
                picker.choose(path)
            elif what == "disc" and sysf["system"] == "windows11":
                put(sysf, "iso", path)          # look_at_disc() sees whether it is Windows
                self.say(f"The installation disc is {name} now")
            elif what == "disc":
                own(f"The VM starts from {name}, and you click through its installer.", source=path)
            elif what == "vbox":
                self.open_virtualbox(URI, path, {})
            elif what == "system":
                own(f"The VM starts the system on {name}. You can change that under Install from.", method="import", source=path)
            elif what == "disk":
                own(f"The VM's disk is {name}. Its system comes from an installer, which you choose under Install from and click through.", disk="existing", disk_path=path)

        def own(said, foreign=False, maybe11=False, **more):
            """Go on with the same hardware, for an installer that the person clicks through. foreign: the disc is not known to be Windows. maybe11: it
            could be Windows 11 all the same. more: other settings that the new form begins with."""
            if state["last"] != "own" and d.alive:
                state["last"] = "own"
                given = dict(self.settings_of(answers()), foreign=foreign, maybe11=maybe11, uuid=state["uuid"])
                for k, w in (("memory", ram), ("vcpus", vcpus), ("size", size), ("bus", bus)):
                    if not w.touched:           # only suggested, and another system may need something else
                        del given[k]
                del given["driver_disc"]
                given.update(more)
                GLib.idle_add(lambda: d.alive and self.own_installer(URI, given, said) and False)

        def refresh(force=False):
            if not d.alive:
                return False
            possibilities()
            a = answers()
            mac, win = a["system"].startswith("macos"), a["system"] == "windows11"
            if a["how"] == "own" and not mac:
                own("Nothing is installed by itself now. You can go back to that in the overview.")
                return False
            if state["last"] == "own":
                return False
            if win and state["discs"] is None:
                state["discs"] = []
                self.discs_for("windows11", d, found, lambda p, asked: (asked or not isobox.entry.get_text()) and isobox.entry.set_text(p))
            if win and a["iso"] != state["iso"]:
                look_at_disc(a["iso"])
            key = json.dumps(a, sort_keys=True) + str(len(state["editions"])) + state["wrong"]
            if key == state["last"] and not force:
                return True
            state["last"] = key
            now = {k: f.answers() for k, f in forms.items()}
            if state["was"]:
                self.settings_changed(d, state, {k for k in now if now[k] != state["was"][k]})
            state["was"] = now
            files = mac and a["mac_from"] == "files"
            sysf.show_rows(not mac or files, "name")
            sysf.show_rows(not mac and not win, "desktop")
            sysf.show_rows(not mac, "how")
            sysf.show_rows(win, "iso", "edition", "key")
            for w in (site, found):
                w.set_no_show_all(not win)
                w.set_visible(win)
            sysf.show_rows(mac, "mac_from")
            sysf.show_rows(mac and not files, "mac_vm", "mac_xml")
            sysf.show_rows(files, "mac_boot", "mac_install", "mac_disk")
            real = a["disk"] == "drive"
            panes.tell(a)
            free = there[a["pool"]] if a["pool"] in there else boot_files.free_in(a["pool"]) or 0       # where the new disk goes, which can be another drive than the default storage
            room.set_text(f"{free} GiB are free there now.")
            disk.show_rows(not mac and not real, "files")
            disk.show_rows(len(disk.rows["pool"][1].get_model()) > 1, "pool")     # also with a real drive: the small disc for the installation is kept there meanwhile
            disk.show_rows(not mac, "bus", "driver_disc", "disk")
            disk.show_rows(real, "drive")
            disk.show_rows(not real, "size")
            room.set_no_show_all(real)
            room.set_visible(not real)
            for k in ("account", "cpu", "memory", "disk", "network", "usb", "firmware"):
                d.parts[k]["visible"] = (files and k != "account") or not mac
            d.parts["usb"]["visible"] = not mac
            chosen, more = [devs[c] for c in a["cards"]], a["devices"]
            # What counts as room for the system: that of the drive that it goes on, or what is free for a new disk
            spare = picker.place().size >> 30 if real and picker.place() else free
            whole, parts = compat.check(a["system"] if a["system"] in compat.load()["systems"] else "ubuntu26.04", chosen, memory, threads, spare)
            title = dict(systems)[a["system"]]
            words = {compat.YES: f"{title} runs on this computer.", compat.LIMITED: f"{title} runs on this computer, with limits.",
                     compat.NO: f"{title} does not run on this computer.", compat.UNKNOWN: f"{title} probably runs on this computer, but not every part is on the list."}
            tips = [tip(MARKS[whole], words[whole]), *from_check(parts, ("Free disk",) if a["size"] > free and not real else ())]
            if mac:
                tips.append(tip("caution", "Apple's licence allows macOS in a VM only on Apple computers. virtual-virtman does not include or download macOS, a boot image, or "
                                "Apple's key that macOS asks for, so those have to come from you."))
            else:
                for w, what in ((vcpus, "Processor threads"), (ram, "Memory"), *([] if real else [(size, "Disk")])):
                    tips += better(w, what)
                tips += picker.tips("part|ai|disk") if real else []
            if win and (a["edition"] == "0" or state["hole"]):
                tips.append(tip("caution", "This disc image looks damaged or not completely downloaded, so Windows probably does not start or install from it. "
                                           "Choose another one under System, or download it again.") if state["hole"] else
                            tip("note", "The list of editions on this disc could not be read. Setup asks you once which one to install, on the VM's screen."))
            only = len(gpu.gpus(devs)) == len(chosen)
            blocked = gpu.along(devs, a["cards"])[1]
            usb.suggest(bool(chosen) and only)
            d.warn_vital(devs, [*a["cards"], *more], a["usb"])
            if chosen or more:
                plan = builder.card_plan(dict(uuid=state["uuid"], settings=dict(name=a["name"]), card=a["card"], cards=a["cards"], devices=more, usb=a["usb"],
                                              picture=bool(chosen) and a["picture"] and not only, size=a["picture_size"]), devs)
                _all, errors, warnings = gpu.review(plan, devs)
                tips += [tip("bad", t, "part|ai|card", "Graphics card") for t in errors if t not in blocked] + [tip("bad" if isinstance(t, gpu.Risk) else "caution", t) for t in warnings]
                tips += about_options(True)
            if chosen:
                tips += from_records(a["cards"], a["system"] if a["system"] in ai.SYSTEMS else "macos")
            if chosen and only:
                tips.append(tip("caution", ("That is every graphics card" if len(chosen) > 1 else "This is the only graphics card") + f", so {HOST}'s desktop closes while "
                                "the VM runs. The picture cannot be shown in virtual-virtman then, and you start the VM yourself at the end."))
            card.show_rows(bool(chosen) and not only, "size", "picture")
            tips += self.tight(URI, a["memory"], a["cards"] + more, devs)
            if memory - 2 < a["memory"] <= memory:
                tips.append(tip("caution", f"This computer has {memory} GiB, and {HOST} needs some of it as well. With so much for the VM, {HOST} can become very slow or stop "
                                "programs.", "part|ai|memory", "Memory"))
            if not mac and not real and a["size"] > free:
                tips.append(tip("caution", f"The disk can grow to {a['size']} GiB, but only {free} GiB are free now.", "part|ai|disk", "Disk"))
            wrong = problems(a) + [("card", t) for t in blocked]
            ready = not wrong
            go.set_sensitive(ready)
            (d.next.get_style_context().remove_class if ready else d.next.get_style_context().add_class)("suggested-action")
            d.set("system", f"{a['name']}: " + (title if mac else f"{next((t for n, t in state['editions'] if str(n) == a['edition']), title)}, from {os.path.basename(a['iso'])}"
                                               if win else f"{title}, {builder.DESKTOPS[a['desktop']][0]}, downloaded from Ubuntu"))
            d.set("account", a["user"])
            d.set("cpu", thread_count(a["vcpus"]))
            d.set("memory", f"{a['memory']} GiB")
            d.set("disk", (picker.about() if real else f"{a['size']} GiB") + f", {made.BUSES[a['bus']]}" + ("" if real else boot_files.where(a)) + (", driver disc" if a["driver_disc"] else ""))
            d.set("network", dict(nets).get(a["network"], a["network"]).split(": ")[-1])
            d.set("sound", "" if mac else sound.NAMES[a["sound"]])
            d.set("card", hardware.names())
            d.set("usb", ", ".join(u["name"] for u in a["usb"]) or "none")
            d.set("firmware", "UEFI, Secure Boot, TPM" if win else "UEFI")
            for k in state["xml"]:
                d.set(k, (d.parts[k]["value"] + ", XML edited").lstrip(", "))
            d.update(wrong, tips)
            self.keep_draft(d)
            return True

        def start():
            a = answers()
            if a["system"].startswith("macos"):
                self.build_mac(a)
                return
            # A real drive is erased by this build, so that has a question of its own before the plan is even worked out
            self.with_access(URI, [a["iso"] if a["system"] == "windows11" else "", boot_files.closed(a)], lambda: self.ask_second(
                URI, "", a["disk_path"], lambda: self.ask_drive(a["disk_path"], a["name"], lambda sure: plan({**a, **sure}), fills=True)))

        def plan(a):
            # The build takes many minutes and would end in an error of Windows that does not name the disc. So this is asked before it starts.
            if a["system"] == "windows11" and state["hole"] and not self.ask(
                    "Build with a disc that looks damaged?", f"{os.path.basename(a['iso'])} has empty or broken places where Windows keeps files that it needs. That usually means the "
                    "download was not complete. Windows probably stops with an error, such as “Boot Configuration Data is missing”.\n\n"
                    "Another disc can be chosen under System.", "Build anyway"):
                return
            if a["system"] == "windows11" and a["cards"] and a["picture"] and any(c.addr not in a["cards"] for c in gpu.gpus(gpu.scan())):
                if gpu.link_way() != "6d":
                    self.message("The card's picture will show on its own monitor", gpu.INNER_WINDOWS, Gtk.MessageType.INFO)
                    said = "other"
                else:
                    said = self.ask_private(a["name"], gpu.needs_link("microsoft.com/win"))
                if not said:
                    return
                a.update(private=said is True, picture=said is True)
            go.set_sensitive(False)
            self.bg(lambda: self.make_plan(a, state["uuid"], dict(state["xml"])), lambda r: (go.set_sensitive(True), self.approve_build(*r)), "Working out the plan",
                    lambda e: (go.set_sensitive(True), self.message("The plan does not work.", str(e))))
        d.answers, d.refresh, d.forms, d.edits = answers, refresh, forms, state["xml"]
        d.uuid, d.uri, d.given = state["uuid"], URI, given
        d.say(said)
        d.open(OVERVIEW)
        system.connect("changed", lambda *_: refresh())
        GLib.timeout_add(400, refresh)
        return d

    @staticmethod
    def settings_of(a):
        """What a form of parts holds, in the assistant's words for it."""
        return dict(a, memory=a["memory"] * 1024, source=a.get("iso", "") if a["system"] == "windows11" else "")

    # -- the plan and its approval ----------------------------------------

    def first_xml(self, a, uuid):
        """(the definition of the VM while its system is installed, its settings). Nothing is made."""
        win, h = a["system"] == "windows11", self.hosts[URI]
        s = dict(name=a["name"], memory=a["memory"] * 1024, vcpus=a["vcpus"], size=a["size"], format="qcow2", machine="q35", tpm=win,
                 firmware="secure" if win else "uefi", network=a["network"], pool=a["pool"], disk=a["disk"], disk_path=a["disk_path"], drive_mark=a.get("drive_mark"), graphics="both", virt="auto", cpu=self.cfg["cpu"], os="", bus=a["bus"],
                 sound=a["sound"], sound_uid=os.getuid(),
                 driver_disc=bool(drivers.disc()) and (a["driver_disc"] or win and a["bus"] == "virtio"))
        prefix = {"windows11": "win11"}.get(a["system"], a["system"])
        known = h.os_list()
        # Ubuntu's list of systems can be older than the system. The closest one before it has the same hardware.
        family = [k for k in known if ai.re.match(r"ubuntu\d\d\.\d\d$", k) and k <= prefix] if not win else []
        s["os"] = prefix if prefix in known else max(family, default="")
        pool = ET.fromstring(h.pool_for_new_disks(a["pool"]).XMLDesc(0)).findtext("target/path")
        cds = ([a["iso"]] if win and a["iso"] else []) + ([drivers.disc()] if s["driver_disc"] else []) + [f"{pool}/{builder.seed_name(dict(settings=s))}"]
        root = ET.fromstring(h.draft_vm(s, uuid, cds)[0])
        missing = [w for w, _text, ok, _part in made.compare(dict(s, folder=pool), root) if not ok]
        if missing:
            raise core.HostError("These choices did not get into the VM's definition: " + ", ".join(missing) + ". Please report this under Debug report.")
        return root, s

    def make_plan(self, a, uuid=None, edits=None):
        """Work out everything. Nothing is changed. Returns (build, changes to approve, notes)."""
        win = a["system"] == "windows11"
        uuid = uuid or str(builder.uuids.uuid4())
        root, s = self.first_xml(a, uuid)
        several = any(c.addr not in a["cards"] for c in gpu.gpus(gpu.scan()))
        spec = builder.new_spec(s, a["system"], a["user"], a["password"], card=a["card"], picture=bool(a["card"] and a["picture"] and several),
                                size=a["picture_size"], desktop=a["desktop"])
        spec["cards"], spec["devices"], spec["usb"] = a["cards"], a["devices"], [dict(vendor=u["vendor"], product=u["product"]) for u in a["usb"]]
        key_note = []
        if win:
            image = next((i for i in discs.windows_images(a["iso"]) if str(i["n"]) == a["edition"]), None)
            if image is None and a["edition"] != "0":
                raise core.HostError("The chosen Windows edition is not on that disc.")
            # Setup asks for a key and waits when it gets none. The disc has one for each edition that only selects the edition.
            spec.update(edition=a["edition"], product_key=a["key"].strip().upper() or (discs.setup_key(a["iso"], image["id"]) if image else ""), iso=a["iso"],
                        disc_language=(image or {}).get("language") or "en-US")
            if not spec["product_key"]:
                key_note = ["Windows Setup will ask for a product key, because this disc lists none for the edition. Watch the VM's screen and "
                            "choose “I don't have a product key”."]
        spec["private"] = bool(spec["picture"] and a.get("private"))
        spec["uuid"], spec["xml"] = uuid, ET.tostring(with_edits(root, edits or {}), encoding="unicode")
        spec["plan"] = builder.card_plan(spec)
        changes = [compare.Change(f"The new VM {s['name']}", None, pretty(spec["xml"]), compare.check_xml, "xml",
                                  "The VM's definition in libvirt while the system is installed. The discs are taken out afterwards.", "xml")]
        notes = key_note
        if spec["plan"]:
            spec["restart"], spec["by_hand"] = builder.way_of_start(spec["plan"], gpu.scan())
            draft = builder.Draft(spec["xml"], s["name"], self.hosts[URI].open())
            later = compare.setup_changes(spec["plan"], draft)
            later[0].title, later[0].about = "The VM, when it gets the hardware", "Made by itself after the installation. Not editable here, only later under Edit XML."
            later[0].fixed = True
            changes += later
            notes = key_note + gpu.review(spec["plan"])[2]
        return spec, changes, notes

    def approve_build(self, spec, changes, notes):
        """Show everything that will change, one after the other, and start only after the approval. The uuid must stay, because it is how the
        build is found again after a restart."""
        if not self.take_risks(notes):
            return
        s = spec["settings"]
        todo = "\n".join(f"{i}. {t}" for i, (_k, t) in enumerate(builder.steps(spec), 1))
        end = " If the card is not free yet, this computer has to restart once on the way. You are asked first." if spec.get("restart") else ""
        if not compare.review_each(self, f"Build {s['name']}?", f"Nothing has been changed yet. This happens when you agree:\n{todo}\n{end}".strip(), changes, notes):
            return
        spec["xml"] = changes[0].text
        spec["edits"] = {k: v for k, v in compare.edits(changes[1:]).items() if k != "xml"}
        try:
            if ET.fromstring(spec["xml"]).findtext("uuid") != spec["uuid"]:
                raise ValueError
        except (ET.ParseError, ValueError):
            self.message("The plan was not started.", "Keep the uuid in the VM's XML as it is.")
            return
        builder.save(spec)
        if s.get("sound"):
            self.sound_way_chosen(spec["uuid"], s["sound"])       # it was chosen in the form just now
        self.forget_kept(spec["uuid"])
        self.talk = ()
        self.talks.pop(("draft", "ai"), None)       # the next new VM starts with an empty page of the AI
        self.drop_draft("ai")
        self.run_build(spec)

    def run_build(self, spec):
        """Go through the steps in the background. The page only looks at the result."""
        left = [k for k, _t in builder.steps(spec) if k not in spec["done"]]
        job = self.builds[spec["uuid"]] = dict(spec=spec, states={k: "done" for k in spec["done"]}, text="", error="", running=True, wait="", build=None)

        def work():
            root = None
            try:
                if "card" in left and spec.get("plan") or "disk" in left and builder.needs_root_at_disk(spec):
                    job["text"] = "Waiting for your password"
                    root = builder.RootHelp(spec, spec.get("edits") or {})
                job["build"] = b = builder.Build(spec, self.hosts[URI], root, lambda t: job.update(text=t))

                def on_step(step, state):
                    job["states"][step] = state
                    job["text"] = ""
                job["wait"] = b.run(on_step) or ""
            except Exception as e:
                debug.log.exception("Build of %s", spec["settings"]["name"])
                job["error"] = str(e)
                for k, st in job["states"].items():
                    if st == "now":
                        job["states"][k] = "failed"
            finally:
                if root:
                    root.close()
                job["running"] = False
                GLib.idle_add(lambda: self.poll() and False)
                if job["error"]:
                    GLib.idle_add(lambda: self.build_stopped(spec, job) and False)
        threading.Thread(target=work, daemon=True).start()
        self.go(f"building|{spec['uuid']}")

    def go_on_with_builds(self):
        """At the start of the program: carry on where a restart interrupted a build."""
        for spec in builder.unfinished():
            if spec["done"] and spec["uuid"] not in self.builds and "card" in spec["done"]:
                self.run_build(spec)
                return
        # virtual-virtman was closed while a system installed itself. Nothing goes on by itself then, because the next step needs the password, so the VM would stay without its card
        # and nobody would know why
        for spec in builder.unfinished():
            if spec["done"] and spec["uuid"] not in self.builds and (builder.half_installed(spec) or builder.lacks_hardware(spec)):
                GLib.idle_add(lambda spec=spec: self.ask_go_on(spec) and False)
                return

    def ask_go_on(self, spec, text="virtual-virtman was closed before it was finished.", other=""):
        """Say that a VM does not have its hardware yet, and go on with its build if the person agrees. Returns the answer, see App.ask()."""
        half = builder.half_installed(spec)
        said = self.ask(f"{spec['settings']['name']} {'is not fully installed yet' if half else 'does not have its hardware yet'}.", ("Its desktop can be missing. " if builder.without_desktop(spec) else "") + f"{text} What is left: " + ", ".join(t for k, t in builder.steps(spec) if k not in spec["done"]) + ".",
                        "Go on with it", other=other)
        if said is True:
            self.run_build(spec)
        return said

    def build_stopped(self, spec, job):
        """A build ended with an error. Its own page shows that, but the person may look at something else, such as the VM's screen, and would take the VM for finished."""
        if self.current == f"building|{spec['uuid']}" or job["build"] and job["build"].stop:
            return
        lacks = " It does not have the hardware that you chose." if builder.lacks_hardware(spec) else ""
        if self.ask(f"{spec['settings']['name']} is not finished.", f"{job['error']}{lacks}", "Show what to do"):
            self.go(f"building|{spec['uuid']}")

    def page_building(self, uuid):
        """How far a build is, with what can be done now. It also works for a build from before a restart, from the file that was kept."""
        job = self.builds.get(uuid)
        spec = job["spec"] if job else next((s for s in builder.unfinished() if s["uuid"] == uuid), None)
        p = Page(f"Building {spec['settings']['name']}" if spec else "This VM is finished")
        if spec is None:
            p.add_row(row(button("Build another one", lambda: self.go("build"))))
            return p
        s = spec["settings"]
        lines = p.add_row(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8))
        marks = {}
        for k, t in builder.steps(spec):
            marks[k] = label("")
            marks[k].title = t
            lines.pack_start(marks[k], False, False, 0)
        now = p.add_row(label("", "dim-label"))
        wrong = p.add_row(label("", "bad"))
        fixes = p.add_row(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6))
        screen = button("Show its screen", lambda: self.go(f"screen|{URI}|{uuid}"))
        on = button("Go on", lambda: self.run_build(spec), "suggested-action")
        restart = button("Restart this computer now", lambda: self.offer_restart("Open virtual-virtman again after the restart. It carries on by itself."),
                         "suggested-action")
        stop = button("Stop", lambda: job and job.get("build") and setattr(job["build"], "stop", True))
        away = button("Give up and delete it", lambda: self.drop_build(spec), "destructive-action")
        p.add_row(row(screen, on, restart, stop, away))
        p.add_row(label(f"{s['vcpus']} processor threads, {s['memory'] // 1024} GiB memory, " + (f"the drive {builder.real_drive(spec)}" if builder.real_drive(spec) else f"{s['size']} GiB disk") +
                        (", with its own graphics card" if spec.get("card") else "") + ". You can use other pages meanwhile. Keep virtual-virtman open.", "dim-label"))

        def look():
            if not lines.get_parent():
                return False
            j = self.builds.get(uuid) or dict(states={k: "done" for k in spec["done"]}, text="", error="", running=False, wait="")
            needed = dict(builder.steps(spec))
            for k, w in marks.items():
                w.set_visible(k in needed)      # the restart goes from the list when the card is free without it
                m, kind = STATES.get(j["states"].get(k), ("○", ""))
                w.set_text(f"{m}  {w.title}")
                for c in ("good", "bad", "section"):
                    (w.get_style_context().add_class if c == kind else w.get_style_context().remove_class)(c)
            finished = j["states"].get(builder.steps(spec)[-1][0]) == "done" and not j["running"]
            now.set_text(j["text"] if j["running"] else "Finished. Have fun with it." if finished else
                         f"Everything is ready for the restart. {HOST} leaves the card alone from then on." if j["wait"] else "")
            if wrong.get_text() != j["error"]:
                wrong.set_text(j["error"])
                self.fix_rows(fixes, j["error"], uuid, [("Go on. It tries the step again.", lambda: self.run_build(spec)),
                                                        ("Look at the VM's screen.", lambda: self.go(f"screen|{URI}|{uuid}"))])
            running = bool(self.vm(URI, uuid) and self.vm(URI, uuid)["state"] == "running")
            screen.set_visible(running or finished)
            on.set_visible(not j["running"] and not finished and not j["wait"])
            restart.set_visible(bool(j["wait"]) and not j["running"])
            stop.set_visible(j["running"])
            away.set_visible(not j["running"] and not finished)
            return True
        result = p.add_row(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6))
        shown = []

        def read_back():
            """When all is done, show what the VM really has."""
            j = self.builds.get(uuid)
            if not result.get_parent():
                return False
            if not shown and j and not j["running"] and j["states"].get(builder.steps(spec)[-1][0]) == "done":
                shown.append(True)
                self.made_rows(result, URI, uuid, dict(s, cards=[*(spec.get("cards") or []), *(spec.get("devices") or [])], usb=spec.get("usb") or []))
            return True
        # Everything that is needed to find a fault, from the page where it shows
        p.add_row(row(*self.report_buttons(lambda: (uuid,), lambda app, at: new_hardware.report(app, at, uuid, {**s, **spec}))))
        p.after_show = [look, read_back]
        self.every(0.5, look)
        self.every(1, read_back)
        return p

    def drop_build(self, spec):
        """Give a build up. Only what this build made is deleted: its VM, its disc with the answers, and its disk if that is its own."""
        name, uuid = spec["settings"]["name"], spec["uuid"]
        if not self.ask(f"Delete {name}?", ("The unfinished VM is deleted. What was written to the hard drive stays there." if builder.real_drive(spec) else
                                                  "The unfinished VM and its new disk are deleted.") + " Other VMs and your installation discs stay.", "Delete", danger=True):
            return
        h = self.hosts[URI]

        def work():
            pool = h.pool_for_new_disks(spec["settings"].get("pool", ""))
            for d in h.open().listAllDomains():
                if d.UUIDString() == uuid:
                    h.delete(uuid, [])
            mine = [builder.seed_name(spec)] + ([f"{name}.{spec['settings']['format']}"] if spec.get("disk_ours") else [])
            for v in pool.listVolumes():
                if v in mine:
                    pool.storageVolLookupByName(v).delete()
            builder.forget(spec)

        def done(_r):
            self.builds.pop(uuid, None)
            self.poll()
            if uuid in self.gpu_plans():
                self.undo_plan(uuid, name)
            else:
                self.go("build")
        self.bg(work, done, f"Deleting {name}")

    # -- macOS, from what the person has ----------------------------------

    def build_mac(self, a):
        """Add a VM for macOS, from the person's own VM, an XML file, or new. a: the answers from the form."""
        h = self.hosts[URI]
        if a["mac_from"] == "vm" and a["mac_vm"]:
            self.after_mac(a["mac_vm"], a["cards"] + a["devices"])
            return

        def work():
            if a["mac_from"] == "vm":
                with open(a["mac_xml"], encoding="utf-8") as f:
                    text = f.read(4 << 20)
                root = ET.fromstring(text)
                if root.tag != "domain":
                    raise core.HostError("This is not the XML of a libvirt VM.")
                for d in h.open().listAllDomains():
                    if d.name() == root.findtext("name") or d.UUIDString() == root.findtext("uuid"):
                        raise core.HostError(f"That VM is here already, as {d.name()}. Choose it in the list instead.")
                return text
            return mac_xml(h, a, self.cfg)

        def show(text):
            c = compare.Change("The VM in the file" if a["mac_from"] == "vm" else f"The new VM {a['name']}", None, pretty(text), compare.check_xml, "xml",
                               "Everything in it is kept." if a["mac_from"] == "vm" else "Settings that macOS has drivers for.")
            if not compare.review(self, "Add this VM?", "Nothing has been changed yet. You can edit the text.", [c], "Approve and add"):
                return

            def add():
                if a["mac_from"] == "files" and not a["mac_disk"]:
                    pool = h.pool_for_new_disks()
                    h.create_volume(pool.name(), f"{a['name']}.qcow2", a["size"], "qcow2")
                return h.define(c.text).UUIDString()

            def added(uuid):
                self.data[URI] = h.snapshot()
                self.rebuild_tree()
                self.after_mac(uuid, a["cards"] + a["devices"])
                if new_hardware.chosen(dict(a, usb=[])):
                    self.mac_hardware(uuid, a)
            self.bg(add, added, "Adding the VM")
        self.bg(work, show, "Working out the plan")

    def after_mac(self, uuid, cards):
        """The rest is the normal way: its hardware, with what was chosen ticked. cards: graphics cards and all other devices."""
        if "ai" in self.drafts:
            self.forget_kept(self.drafts["ai"].uuid)
        self.drop_draft("ai")
        self.picked_cards = cards
        self.go(f"gpu|{URI}|{uuid}" if cards else f"vm|{URI}|{uuid}")


    def mac_hardware(self, uuid, a):
        """Go straight on to the approval of the hardware that was chosen for a new VM for macOS. Its page is open below, with the same choices, for whoever wants to change something first."""
        name = self.vm(URI, uuid)["name"]
        spec = dict(new_hardware.spec_of(dict(a, usb=[], name=name, uuid=uuid)))

        def show(got):
            plan, notes = got
            if self.take_risks(notes):
                self.approve_setup(plan, notes)

        def work():
            plan = builder.card_plan(spec)
            return plan, gpu.review(plan)[2]
        self.bg(work, show, "Working out the changes", lambda e: self.message(f"{name} does not have the hardware that you chose.", str(e)))


def mac_xml(h, a, cfg):
    """A VM of parts that macOS brings drivers for. The images are the person's own."""
    s = dict(name=a["name"], memory=a["memory"] * 1024, vcpus=a["vcpus"], size=a["size"], format="qcow2", machine="q35", tpm=False, firmware="uefi",
             network=a["network"], graphics="both", virt="auto", cpu=cfg["cpu"], os="", sound="spice")       # its sound card is taken out below, so there is nothing for PipeWire
    text, _pool = h.draft_vm(s, str(builder.uuids.uuid4()), [])
    root = ET.fromstring(text)
    devs = root.find("devices")
    first = devs.find("disk")
    if a["mac_disk"]:
        first.find("source").set("file", a["mac_disk"])
        first.find("driver").set("type", image_format(a["mac_disk"]))
    disks = [first]
    for path in (a["mac_boot"], a["mac_install"]):
        if path:
            d = ET.fromstring("<disk type='file' device='disk'><driver name='qemu' type='raw'/><source/><target dev='x' bus='sata'/></disk>")
            d.find("source").set("file", path)
            d.find("driver").set("type", image_format(path))
            disks.append(d)
            devs.insert(list(devs).index(first) + len(disks) - 1, d)
    order = disks[1:] + disks[:1] if a["mac_boot"] else disks
    for b in root.findall("os/boot"):
        root.find("os").remove(b)
    for i, d in enumerate(disks):
        d.find("target").set("dev", f"sd{'abcdef'[i]}")
        d.find("target").set("bus", "sata")
        for x in d.findall("address"):
            d.remove(x)
        ET.SubElement(d, "boot", order=str(order.index(d) + 1))
    for m in devs.findall("interface/model"):
        m.set("type", "vmxnet3")
    for tag in ("memballoon", "rng", "sound", "tpm"):
        for x in devs.findall(tag):
            devs.remove(x)
    ET.SubElement(devs, "memballoon", model="none")
    video = devs.find("video/model")
    if video is not None:
        for k in list(video.attrib):
            del video.attrib[k]
        video.set("type", "vga")
    for kind in ("tablet", "keyboard"):
        if not any(i.get("type") == kind and i.get("bus") == "usb" for i in devs.findall("input")):
            ET.SubElement(devs, "input", type=kind, bus="usb")
    old = root.find("cpu")
    at = list(root).index(old) if old is not None else list(root).index(root.find("features")) + 1
    if old is not None:
        root.remove(old)
    root.insert(at, ET.fromstring("<cpu mode='custom' match='exact' check='none'><model fallback='forbid'>Skylake-Client-noTSX-IBRS</model>"
                                  "<vendor>Intel</vendor><feature policy='require' name='invtsc'/></cpu>"))
    return ET.tostring(root, encoding="unicode")


def image_format(path):
    try:
        return json.loads(core.tool(["qemu-img", "info", "-U", "--output=json", path])).get("format", "raw")
    except (core.HostError, ValueError):
        return "raw"
