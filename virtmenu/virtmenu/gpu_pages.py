"""Pages for choosing which hardware goes to a VM."""
import json
import os
import re
import subprocess
import time
import types

from gi.repository import Gdk, GLib, Gtk

from . import boards, compare, compat, compendium, core, debug, explain, gpu, guest, in_vm, intent, patient, permission, share, usb, vital
from .cards import ask_card
from .distro import HOST
from .names import ADD_DRIVERS, ADD_HELPER, DRIVER_DISC, HELPER_DISC, PUT_CD
from .ui import Form, Page, Scroll, Table, button, clear, label, row

URI = gpu.URI


def without_screen(old, root, turns, style):
    """Whether a passthrough setup takes the VM's virtual screen away. It is turned on and off on the page Display, Turn on or off, set up.

    old: the setup that the VM has already, or {}. root: its definition. A setup that is made again keeps the screen as it is now, so a screen that
    the person turned on again after the first setup stays. A new setup takes it away only where the VM and the desktop take turns with the card
    (turns) and the program made the choice, because the VM could otherwise put its desktop on a screen that nobody sees."""
    from . import virtual_screen                # not at the top: it needs details.py, which needs this module
    if old:
        return bool(old.get("no_video")) and (root is None or virtual_screen.state(root) != virtual_screen.ON)
    return turns and style != "custom"


def usb_along(old, root, turns, style, picked, devs):
    """The USB devices that a passthrough setup writes into the VM: [{vendor, product}]. They are chosen in the list below the VM's screen.

    The VM keeps those that it has now. When it is set up for the first time and takes the desktop's card, it also gets every keyboard and mouse.
    Otherwise nobody could use the VM after the desktop closed."""
    out = {e[:2] for e in usb.entries(root) if e[0] and e[1]} if root is not None else set()
    cards = [a for a in picked if a in devs and devs[a].is_gpu]
    left = [d for d in gpu.gpus(devs) if d.addr not in cards]
    if not old and turns and cards and (not left or style in ("auto", "single")):
        out |= {(u["vendor"], u["product"]) for u in usb_devices() if u["what"]}
    return [dict(vendor=v, product=p) for v, p in sorted(out)]


def takes_turns(plan, devs):
    """Whether Ubuntu needs one of these graphics cards itself, so that the desktop closes while the VM has it."""
    idle = gpu.idle_cards({**gpu.load_plans(), plan["uuid"]: plan}, devs)
    return any(a in devs and devs[a].is_gpu and a not in idle for a in plan["devices"])


class GpuPages:
    """The pages for passthrough. They show and ask. The changes are made by the root tool, after the approval."""
    def gpu_plans(self):
        try:
            return gpu.load_plans()
        except gpu.GpuError:
            return {}

    def take_risks(self, warnings):
        """Whether to go on although something probably goes wrong. The program says what, and the person decides. True at once when there is no such risk."""
        risks = [t for t in warnings if isinstance(t, gpu.Risk)]
        return not risks or self.ask("Do it anyway?", "\n\n".join(risks), "Do it anyway", danger=True)

    def free_hardware(self, uri, v, again):
        """Before a VM starts: whether no running VM has its hardware. If one does, offer to shut it down, and call again() when it is off.

        libvirt would refuse the start with nothing but an address. Two VMs may have the same card, so this is an everyday case and no fault."""
        host = self.hosts[uri]
        try:
            busy = host.in_the_way(v["uuid"])
        except (core.libvirt.libvirtError, patient.Busy) as e:     # the start itself says what is wrong, better than a question that knows nothing
            debug.log.info("Could not look for VMs with the same hardware: %s", e)
            return True
        if not busy:
            return True
        devs = gpu.scan() if host.local else {}         # the cards of another computer are not in this one
        # The names are those that the person sees in the lists. One line for each VM, with the graphics card if it is one, else every device.
        shown = {u: (self.vm(uri, u) or {}).get("name", name) for u, (name, _a) in busy.items()}
        lines = []
        for u, (_name, addrs) in busy.items():
            cards = [devs[a].name for a in addrs if a in devs and devs[a].is_gpu]
            lines.append(f"{shown[u]} is running and has {' and '.join(cards or [devs[a].name if a in devs else a for a in sorted(addrs)])}.")
        names, one = " and ".join(shown.values()), len(shown) == 1
        # In a second virtual-virtman the VM that has to go off may be the very one whose monitor shows this window. That is easy to forget, so it is said first
        mine = in_vm.SHOWN_IN in busy
        if mine:
            lines.insert(0, f"You are looking at this window on a monitor of {shown[in_vm.SHOWN_IN]}. The window goes away when that VM shuts down. The virtual-virtman on the computer "
                            f"itself then starts {v['name']}.\n")
        lines += [f"The monitors of {shown[u]} that show something else now stop showing it." for u in busy if any(at == u for at, _n in self.lent)]
        card = "card" if any(a in devs and devs[a].is_gpu for _n, addrs in busy.values() for a in addrs) else "hardware"
        said = self.ask(f"Shut down {names} and start {v['name']}?", "\n".join(lines) + f"\n\n{v['name']} needs the same hardware, and only one VM can use it at a time. "
                        f"Save your work in {names} first. {v['name']} starts as soon as {'it is' if one else 'they are'} off.\n\n"
                        f"Or start {v['name']} without the {card} this time, for example to finish an installation. It then shows its virtual screen, and its setup stays as it is.",
                        "Shut down and start", danger=mine, other=f"Start without the {card} this time")
        if said == "other":
            self.leave_out = {**self.leave_out, v["uuid"]: sorted({a for _n, addrs in busy.values() for a in addrs})}
            return True
        if not said:
            return False
        debug.log.info("The person lets %s shut down, so that %s can start with its hardware", names, v["name"])
        if mine:                                # this program ends with that VM, so the first window has to do the rest
            self.far.start_after(v["uuid"], list(shown))
            return False
        self.start_after(uri, v["name"], list(shown.items()), again)
        return False

    def start_after(self, uri, starts, left, again):
        """Shut VMs down, then call again(). left: [(uuid, name)]. starts: the name of the VM that waits for it."""
        host = self.hosts[uri]

        def free_next(_result=None):
            """One after the other. Then the start begins again, with all of its questions, because much can change until a VM is off."""
            if not left:
                again()
                return
            u, name = left.pop(0)
            self.bg(lambda: host.wake(u), lambda _r: self.when_off(uri, u, free_next, f"{starts} was not started. Shut {name} down from inside, or use Force off, then "
                                                                   f"start {starts} again."))
        free_next()

    def confirm_hand_over(self, uri, v, again):
        """Before a VM starts: stop if its hardware changed, offer to shut down another VM that has it, warn if the desktop is about to close.
        again: starts the VM once more from the beginning, for when another one had to shut down first. That takes time, so False comes back then."""
        if not self.free_hardware(uri, v, again):
            return False
        if v["uuid"] in self.leave_out:         # its card stays where it is, so nothing changes for the desktop
            return True
        plan = self.gpu_plans().get(v["uuid"]) if uri == URI else None
        if not plan:
            return True
        devs = gpu.scan()
        notes = gpu.follow(plan, devs)[1]
        if notes:
            if self.ask("The hardware in this computer changed", "\n".join(notes) + f"\n\n{v['name']} cannot start until its "
                        "passthrough is set up again. The next page has the new choices filled in.", "Review the choices"):
                self.go(f"gpu|{URI}|{v['uuid']}")
            return False
        # A card that waits for VMs is simply taken. Only one that Ubuntu's driver runs can have the desktop on it. Programs of other people, such as the
        # login screen, can't be seen from here, so it is asked also when nothing seems to use the card.
        live = [a for a in plan["devices"] if devs[a].is_gpu and devs[a].driver not in ("", "vfio-pci")]
        if not live:
            return True
        soon = set(live) <= gpu.left_alone(devs)
        used = gpu.desktop_uses(devs, live)
        return self.ask(f"Start {v['name']} and close the desktop?" if used else f"Start {v['name']}? The desktop may close.",
                        f"{HOST} uses the graphics card that the VM takes over. Every open program closes, so save your work first. " +
                        ("If you restart this computer first, the desktop can stay open." if soon else "The login screen returns when the VM shuts down."),
                        "Close desktop and start" if used else "Start", danger=True)

    def page_gpu_home(self):
        """The start of passthrough: what is set up, whether its hardware has moved, and the ways to go on."""
        p = Page("GPU passthrough", "Give a VM a real graphics card, or any other hardware, at nearly full speed.")
        plans = self.gpu_plans()
        if plans:
            p.add_row(label("Set up now: " + ", ".join(x["vm"] for x in plans.values())))
            devs = gpu.scan()
            for uid, x in plans.items():
                notes = gpu.follow(x, devs)[1]
                if notes:
                    p.add_row(label(f"!  Hardware for {x['vm']} changed. " + " ".join(notes), "caution"))
                    p.add_row(row(button("Review the choices", lambda u=uid: self.go(f"gpu|{URI}|{u}"), "suggested-action")))
        for node, text, why in (
                ("gpu-auto", "Automatic setup", "Finds your cards and picks the right method."),
                ("gpu-single", "Single GPU", "The desktop and the VM take turns with one card."),
                ("gpu-multi", "Multiple GPUs", "Choose which cards go to the VM and which stay."),
                ("gpu-custom", "Choose hardware", "Tick any device: cards, USB, network, drives, sound."),
                ("gpu-status", "Check this computer", "See whether the BIOS and drivers are ready."),
                ("gpu-undo", "Undo passthrough", f"Give hardware back to {HOST}.")):
            b = button(text, lambda n=node: self.go(n))
            b.set_size_request(190, -1)
            p.add_row(row(b, label(why), spacing=14))
        return p

    def page_gpu(self, _uri, uuid):
        plan = self.gpu_plans().get(uuid)
        return self.passthrough_page("custom", "Hardware passthrough", "Tick the hardware this VM should own.", uuid, plan)

    def page_gpu_auto(self):
        """Passthrough with the method and cards that the program recommends."""
        try:
            _a, _h, why = gpu.recommend(gpu.scan())
        except gpu.GpuError as e:
            return Page("Automatic setup", str(e))
        return self.passthrough_page("auto", "Automatic setup", why)

    def page_gpu_single(self):
        return self.passthrough_page("single", "Single GPU", "The VM takes the card when it starts and gives it back when it "
                                     "shuts down. Your desktop closes in between.")

    def page_gpu_multi(self):
        return self.passthrough_page("multi", "Multiple GPUs", "Tick every card the VM should get. Leave at least one for "
                                     f"{HOST} if you want to keep using the desktop.")

    def page_gpu_custom(self):
        return self.passthrough_page("custom", "Choose hardware", "Tick anything the VM should own. Devices that share an "
                                     "IOMMU group are added for you.")

    def passthrough_page(self, style, title, intro, uuid=None, plan=None):
        """The page that all ways of passthrough share. style: which one, it only decides what is ticked at first. uuid, plan: the VM and its
        present setup."""
        from . import virtual_screen            # not at the top, see without_screen()
        p = Page(title, intro)
        devs = gpu.scan()
        vms = self.data[URI]["vms"] if isinstance(self.data.get(URI), dict) else []
        if not vms:
            p.add_row(label("Create a virtual machine first. Then come back here."))
            p.add_row(row(button("Create a virtual machine", lambda: self.go(f"create|{URI}"), "suggested-action")))
            return p
        if not gpu.gpus(devs) and style != "custom":
            p.add_row(label("No graphics card was found in this computer."))
            return p
        try:
            picked, _host, _why = gpu.recommend(devs)
        except gpu.GpuError:
            picked = []
        if style == "single":
            picked = [next((d.addr for d in gpu.gpus(devs) if d.boot_vga), gpu.gpus(devs)[0].addr)]
        elif style == "custom":
            picked = []
        if plan and plan["mode"] == "keep":     # its cards were set up elsewhere, so there is nothing of ours to show
            plan = None
        own = [d.addr for d in self.vm_gpus(URI, uuid)] if uuid and not plan else []
        if own:
            picked = own
            p.add_row(label("This VM already has a graphics card. To only show its picture here, open Direct Access instead. This "
                            "page takes over how the card is handed to the VM."))
            p.add_row(row(button("Open Direct Access", lambda: self.go(f"picture|{URI}|{uuid}"))))
        if uuid and not plan and (chosen := [c for c in getattr(self, "picked_cards", ()) if c in devs]):   # chosen on the page before
            picked, self.picked_cards = chosen, ()
        if plan:
            plan, notes = gpu.follow(plan, devs)
            picked = plan["devices"]
            if notes:
                p.add_row(label("!  The hardware in this computer changed since this was set up. " + " ".join(notes) +
                                " Check the ticks below, then set it up again.", "caution"))

        f = p.add_row(Form())
        vm = f.combo("vm", "Virtual machine", [(v["uuid"], v["name"]) for v in vms], uuid)
        f.rows["vm"][1].set_sensitive(uuid is None)
        try:
            users, in_use = self.hosts[URI].hardware_users(uuid or ""), self.hosts[URI].hardware_users(uuid or "", held=True)
        except (core.libvirt.libvirtError, patient.Busy):       # only the lines about other VMs are missing then
            users, in_use = {}, {}
        ticks = {}
        group = None

        def add_tick(d, box):
            nonlocal group
            # Only a VM that runs with the hardware has it. One that is off, or gets it at its next start, has no claim to it and is not named here.
            now = sorted(sharers()[d.addr][u] for u, (_name, on) in in_use.get(d.addr, {}).items() if on)
            # "used by vfio-pci" looked as if the card was taken, while it means the opposite: it waits for whichever VM starts
            driver = f"in use by {' and '.join(now)}" if now else "free for any VM (vfio-pci)" if d.driver == "vfio-pci" else f"used by {d.driver or 'nothing'}"
            text = f"{d.name}\n{d.addr}, group {d.group or 'none'}, {driver}"
            text += ", built into the processor" if d.integrated else ""
            text += f", monitor on {', '.join(d.displays)}" if d.displays else ""
            text += f"\n{said[0].upper() + said[1:]}" if (said := vital.note(d)) else ""
            if style == "single" and d.is_gpu:
                c = Gtk.RadioButton.new_with_label_from_widget(group, text)
                group = group or c
            else:
                c = Gtk.CheckButton(label=text)
            c.set_active(d.addr in picked)
            ticks[d.addr] = c
            box.pack_start(c, False, False, 0)

        def sharers():
            """The VMs with hardware in their setup, on or off, for review(): {address: {uuid: name as in the lists}}."""
            return {a: {u: (self.vm(URI, u) or {}).get("name", name) for u, (name, _on) in vms.items()} for a, vms in users.items()}

        p.heading("Graphics cards")
        cards = p.add_row(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8))
        for d in gpu.gpus(devs):
            add_tick(d, cards)
        if not gpu.gpus(devs):
            cards.add(label("None found."))

        others = gpu.others(devs)
        kinds = {}
        for d in others:
            kinds.setdefault(d.kind, []).append(d)
        ex = Gtk.Expander(label="Other hardware: USB controllers, network cards, drives, sound",
                          expanded=style == "custom" or any(d.addr in picked for d in others))
        obox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=8)
        ex.add(obox)
        for kind in sorted(kinds):
            obox.pack_start(label(kind, "section"), False, False, 0)
            for d in kinds[kind]:
                add_tick(d, obox)
        p.add_row(ex)

        p.heading("Options")
        o = p.add_row(Form())
        second = len(gpu.gpus(devs)) > 1
        show_in = o.check("window", "Show the GPU's picture in this window", bool((plan or {}).get("window")) or (
            style == "auto" and second), f"For Ubuntu and Windows VMs. Needs a second GPU for {HOST}, and a monitor or dummy plug "
            "on the VM's card.")
        o.check("hide_kvm", "Hide the virtual machine from the graphics driver", (plan or {}).get("hide_kvm", False),
                "Only for old NVIDIA drivers that stop with error 43.")
        first_gpu = next((d.addr for d in gpu.gpus(devs) if d.addr in picked), None)
        rom = (plan or {}).get("rom", {})
        rom_file = o.path("rom", "Video BIOS file", rom.get(first_gpu, ""),
                          "Usually not needed. Try it if a single GPU shows a black screen.")

        # What has a home on another page is only told here, with the way to that page, so that nobody has to look for a setting in two places.
        p.heading("What goes with it")
        along = p.add_row(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8))

        p.heading("Check")
        verdict = p.add_row(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6))

        def kept():
            """What the chosen VM has now of the things that are chosen on other pages: (its setup or {}, its definition or None)."""
            try:
                return self.gpu_plans().get(f["vm"]) or {}, self.hosts[URI].xml(f["vm"])
            except core.libvirt.libvirtError:   # the VM was deleted meanwhile
                return {}, None

        def draft():
            """The answers on this page, together with what the VM has already from the other pages."""
            old, root = kept()
            picked_now = [a for a, c in ticks.items() if c.get_active()]
            window = {}
            if o["window"]:
                size = (old.get("window") or {}).get("size", "2560x1440")
                # Whether the picture needs the private network is asked when the setup starts. A VM that was set up without it stays so.
                window = {"window": {"mib": gpu.frame_mib(*map(int, size.split("x"))), "size": size, "private": bool((old.get("window") or {}).get("link"))}}
            d = dict(**window, uuid=f["vm"], vm=vm.get_active_text(), mode="switch", hide_kvm=o["hide_kvm"], devices=picked_now,
                     vital=gpu.vital_now(devs, gpu.expand(devs, picked_now)[0]))        # the page warns about these, and asks before it goes on
            turns = takes_turns(d, devs)
            return dict(d, no_video=without_screen(old, root, turns, style), usb=usb_along(old, root, turns, style, picked_now, devs))

        def tell_along(d):
            """The lines under "What goes with it", for the chosen VM."""
            at = f"{URI}|{d['uuid']}"
            _old, root = kept()
            names = {(u["vendor"], u["product"]): u["name"] for u in usb_devices()}
            has = ", ".join(names.get((u["vendor"], u["product"]), f"{u['vendor']}:{u['product']}") for u in d["usb"])
            screen = "goes away, because the VM uses the real card" if d["no_video"] else virtual_screen.WHAT[virtual_screen.state(root)] if root is not None else "unknown"
            lines = [(f"USB devices: {has or 'none'}.", "Choose USB devices", f"screen|{at}", "The list is below the VM's screen"),
                     (f"Virtual screen: {screen}.", "Turn it on or off", f"virtual|{at}", "Display, Turn on or off, set up")]
            if o["window"]:
                lines.append((f"Largest resolution of the picture: {d['window']['size'].replace('x', ' x ')}.", "Direct Access", f"picture|{at}",
                              "The resolution, and the private network where the picture needs it"))
            clear(along)
            for text, name, node, tip in lines:
                along.pack_start(row(button(name, lambda node=node: self.go(node), tip=tip), label(text), spacing=14), False, False, 0)
            along.show_all()

        def refresh(*_):
            d = draft()
            tell_along(d)
            clear(verdict)
            problems, warnings = [], []
            if not d["devices"]:
                problems = ["Tick at least one device." + (" You can also tick what other VMs have." if users else "")]
            else:
                _all, problems, warnings = gpu.review(d, devs, users=sharers())
                try:
                    warnings = warnings + gpu.vm_advice(self.hosts[URI].dom(d["uuid"]).XMLDesc(0))
                except core.libvirt.libvirtError as e:
                    problems.append(str(e))
                if running(d["uuid"]):
                    warnings = [*warnings, f"{d['vm']} is running and can stay on. It gets the hardware the next time it starts: shut it down and press Run. A restart from inside is not enough."]
            blocked[:] = problems
            for t in problems:
                verdict.pack_start(label("✗  " + t, "bad"), False, False, 0)
            for t in warnings:
                verdict.pack_start(label("!  " + t, "bad" if isinstance(t, gpu.Risk) else "caution"), False, False, 0)
            if not problems and not warnings:
                verdict.pack_start(label("✓  Everything looks right.", "good"), False, False, 0)
            verdict.show_all()

        blocked = []                            # what makes the setup impossible now. The button tells it, it is never grey

        def running(which):
            """Whether the VM is on, asked at libvirt, because the last look at it can be some seconds old."""
            try:
                return bool(self.hosts[URI].dom(which).isActive())
            except (core.libvirt.libvirtError, patient.Busy):
                return False

        def start():
            d = draft()
            if blocked:
                self.message("This cannot be set up yet.", "\n".join(blocked))
                return
            if o["window"] and not d["window"]["private"] and not (kept()[0].get("window")):
                # Some VMs can send the picture only through the private network, which is never made without asking.
                try:
                    xml = self.hosts[URI].dom(d["uuid"]).XMLDesc(0)
                except core.libvirt.libvirtError as e:
                    self.message("This cannot be set up.", str(e))
                    return
                if (why := gpu.needs_link(xml)) and not gpu.no_link(xml):
                    answer = self.ask_private(d["vm"], why)
                    if not answer:
                        return
                    d["window"]["private"] = answer is True
            _all, _e, warnings = gpu.review(d, devs, users=sharers())
            if not self.take_risks(warnings):
                return
            path = o["rom"]
            card = next((a for a in d["devices"] if devs[a].is_gpu), None)
            steps = []
            if path and card:
                if path.startswith(gpu.ROM_DIR + "/"):
                    d["rom"] = {card: path}
                else:
                    try:
                        with open(path, "rb") as fh:
                            steps.append((["import-rom", card], fh.read()))
                    except OSError as e:
                        self.message("The video BIOS file could not be read.", str(e))
                        return
                    d["rom"] = {card: f"{gpu.ROM_DIR}/virtmenu-{card.replace(':', '-')}.rom"}

            self.approve_setup(d, warnings, steps)

        go = button("Set up passthrough", start, "suggested-action")
        dump = button("Read the BIOS from the card", lambda: self.root_steps(
            "Reading the video BIOS", [(["dump-rom", card_now()], None)],
            lambda out: rom_file.entry.set_text(out.split("ROM ")[-1].strip()) if "ROM " in out else None))

        def card_now():
            return next((a for a, c in ticks.items() if c.get_active() and devs[a].is_gpu), "")
        rom_file.pack_start(dump, False, False, 0)
        dump.set_sensitive(bool(gpu.gpus(devs)))
        bar = row(go)
        if plan:
            bar.pack_start(button("Undo passthrough", lambda: self.undo_plan(uuid, plan["vm"])), False, False, 0)
        p.add_row(bar)
        vm.connect("changed", refresh)
        for c in ticks.values():                # not while the page is made: a round button already toggles when the next one joins its group
            c.connect("toggled", refresh)
        show_in.connect("toggled", refresh)
        p.after_show = [refresh]
        return p

    def vm_gpus(self, uri, uuid):
        """Graphics cards that the VM has now, whoever set that up."""
        if uri != URI:
            return []
        try:
            return gpu.own_gpus(self.hosts[uri].xml(uuid), gpu.known())
        except core.libvirt.libvirtError:
            return []

    def ask_private(self, name, why):
        """The private network is never made without asking. True, "other" for no, or False to stop here."""
        there = any(n["name"] == gpu.LINK_NET for n in core.listed(self.data, URI, "nets"))
        return self.ask(
            f"Connect {name} to the private network?" if there else "Create a private network for the card's picture?",
            f"{why} So the picture needs a network card to get here.\n\n"
            f"The network is called {gpu.LINK_NET} and ends inside this computer. It has no internet, your home network cannot see it, and the VMs on it "
            "cannot reach each other. One is enough for all VMs, and virtual-virtman's helper and All Shot share it. "
            f"{name} gets a second network card for it.\n\n"
            "Without it, the card's picture shows only on the monitor on the card, not in this window. All Shot makes the same network if you set up its helper for this VM. "
            "Everything else works the same. You can add it later under Direct Access.",
            "Connect it" if there else "Create it", other="Go without it")

    def page_picture(self, uri, uuid):
        """Set up Direct Access for a VM: what is there, what is missing, and the button for it."""
        plan, v, cards = self.gpu_plans().get(uuid) or {}, self.vm(uri, uuid), self.vm_gpus(uri, uuid)
        p = Page("Direct Access", "Shows what the VM's own graphics card draws. The VM keeps its resolution, the "
                 "picture scales with this window, and the monitor on the VM's card keeps showing it too.")
        if not v:
            return p
        if not cards and not plan.get("window"):
            p.add_row(label("This VM has no graphics card of its own yet."))
            p.add_row(row(button("Give it one", lambda: self.go(f"gpu|{uri}|{uuid}"), "suggested-action")))
            return p
        if cards:
            p.add_row(label("This VM's card: " + ", ".join(d.name for d in cards)))
        for d in cards:
            if d.displays and d.driver != "vfio-pci":
                p.add_row(label(f"!  {HOST} is using {d.name} for the monitor on {', '.join(d.displays)} right now. That monitor "
                                f"goes to the VM when it starts. {HOST}'s desktop needs a monitor on the other card.", "caution"))
        if cards and not plan.get("window"):
            p.add_row(label("!  Not set up on this computer yet. A helper that you install inside the VM is not enough: the VM also needs the connection "
                            "that carries the picture here. " + ADD_HELPER + " makes both.", "caution"))
        on = v["state"] != "shut off"
        done = bool(plan.get("window")) and self.helper_in(uuid)[0] is not None      # also when the helper came from the disc
        if done:
            p.add_row(label("✓  Set up.", "good"))
            old = self.old_helper(uri, uuid)
            p.add_row(label(self.helper_words(uri, uuid) + (f" Press {ADD_HELPER} to give it the new one, which has fixes and which All Shot can use too." if old else ""),
                            *(["caution"] if old else [])))
            if on and (lacks := self.picture_lacks(uri, uuid)):
                p.add_row(label("!  " + ("The connection for the picture is missing in the VM." if lacks == "connection" else "The VM must be shut down once. Direct Access works from the start after that."), "caution"))
                p.add_row(row(button("Shut down and start again", lambda: self.offer_picture(uri, uuid, ""), "suggested-action")))
            p.add_row(row(button("Show the picture", lambda: self.go(f"screen|{uri}|{uuid}"), "suggested-action") if on
                          else self.power_row(uri, v)))
        f = p.add_row(Form())
        have = plan.get("window") or {}
        f.combo("size", "Largest resolution", [(f"{w}x{h}", f"{w} x {h}") for w, h in gpu.SIZES], have.get("size", "2560x1440"),
                hint="At least the resolution of the largest monitor on the VM's card. The memory is then enough for three of them at once, except at 7680 x 4320.")
        # The same two buttons as below the VM's screen, with the same words, whether something is in the VM already or not.
        p.add_row(row(button(ADD_DRIVERS, lambda: self.add_drivers(uri, uuid)),
                      button(ADD_HELPER, lambda: self.add_helper(uri, uuid, f["size"]), *([] if done else ["suggested-action"]))))
        by_hand = p.add_row(Gtk.Expander(label="If that fails: install them by hand from a disc", margin_top=6))
        by_hand.add(row(button(DRIVER_DISC, lambda: self.driver_disc(uri, uuid)), button(HELPER_DISC, lambda: self.helper_disc(uri, uuid))))
        if plan.get("window"):
            p.heading("If the picture does not appear")
            p.add_row(label("Plug a monitor or a dummy plug into the VM's card and switch it on. Without one the card draws nothing.\n"
                            "The card's normal driver must be installed in the VM.\n"
                            f"{ADD_HELPER} puts the helper in by itself, also when only an older one is there."))
            p.heading("Using it")
            p.add_row(label("Click the picture to type into the VM. Press Scroll Lock to lock the mouse into the VM for games, and "
                            "again to release it. Sound from the VM's virtual sound card plays here."))
            p.heading("Take it away")
            bar = row(button("Remove the helper from the VM", lambda: self.ask(
                f"Remove the helper from {v['name']}?", "All Shot uses the same helper. Without it, All Shot cannot take pictures of "
                "this VM's graphics card either.", "Remove") and self.root_steps(
                "Removing the helper", [(["helper-remove", uuid], None)], lambda _o: self.go(f"picture|{uri}|{uuid}"))))
            if plan.get("mode") == "keep":
                bar.pack_start(button("Remove the shared memory", lambda: self.undo_plan(uuid, plan["vm"])), False, False, 0)
            p.add_row(bar)
        return p

    def add_helper(self, uri, uuid, size=None):
        """The button Add Deskflow: put virtual-virtman's helper into the VM, over an older one or the same, with everything that its picture needs here.
        It asks only before it shuts the VM down, or before it creates the private network.

        size: the largest resolution, from the page Direct Access. Without it, what was chosen last time stays, or the size that this page suggests.

        One press does everything that the VM lacks, see lacking(). Until 1.122 the button on each page made only what that page was about, and a VM needed it up to three times."""
        v = self.vm(uri, uuid)
        if not v:                               # deleted a moment ago, and the list does not know it yet
            return
        if not self.hosts[uri].local:           # root on this computer can't write into a VM there
            if self.ask(f"{v['name']} runs on another computer.", f"{ADD_HELPER} writes into the VM's disk, and virtual-virtman can only do that on the computer that the VM runs on: "
                        f"{self.hosts[uri].label}. Open virtual-virtman there for it.\n\n{HELPER_DISC} works from here: you install the helper yourself, inside the VM. The shared mouse and "
                        "keyboard and the picture of a graphics card then work in the virtual-virtman on that computer, not in this one.", HELPER_DISC):
                self.helper_disc(uri, uuid)
            return
        # First of all, so that nothing is asked, changed or shut down for a VM without a system.
        self.if_installed(uri, uuid, ADD_HELPER, lambda: self.put_helper(uri, uuid, size))

    def lacking(self, uri, uuid, size=None):
        """What a VM's hardware still needs, so that its helper can do all of it: the picture, the shared mouse and Move Programs. size: a resolution that was just chosen for the picture.

        steps: for root_steps(). waits: whether it runs and the picture comes only after it was off once. card: whether it gets a network card. never: why its picture can't come here, or ""."""
        have, dom = (self.gpu_plans().get(uuid) or {}).get("window") or {}, self.hosts[uri].dom(uuid)
        on = self.vm(uri, uuid)["state"] != "shut off"
        now, saved = dom.XMLDesc(0), dom.XMLDesc(2)         # what runs, and what counts from the next start (VIR_DOMAIN_XML_INACTIVE)
        steps, why, never, waits, private = [], "", "", False, False
        # 2560 x 1440 is what the page Direct Access suggests, too. Another size can be chosen there at any time. A VM without a card of its own has no picture to bring here
        size = size or have.get("size") or ("2560x1440" if self.vm_gpus(uri, uuid) else "")
        if size:
            why = "" if have.get("link") else gpu.needs_link(saved)
            never = gpu.no_link(saved) if why else ""
        if size and not never:
            # Memory that the VM had from before virtual-virtman ("path") is used as it is, whatever its size.
            enough = bool(have.get("path")) or have.get("size") == size and have.get("mib", 0) >= gpu.frame_mib(*map(int, size.split("x")))
            make = bool(why) or not enough or not gpu.wired(saved, have)
            waits = on and (make or not gpu.wired(now, have))
            private = make and bool(why or have.get("link"))    # the picture's own step makes the network card then
            if make:
                steps.append((["picture", uuid, size, *([] if why or have.get("link") else ["direct"])], None))
        # Otherwise the card goes in here, mostly while the VM runs
        linked = [bool(share.address_in(xml)) for xml in (saved, now)]
        inner = gpu.link_way() != "6d" and bool(gpu.no_link(saved))     # a Windows VM inside a VM can't use it
        shares = not inner and not private and (not linked[0] or on and not waits and not linked[1])
        if shares:
            steps.append((["share", uuid], None))
        return types.SimpleNamespace(steps=steps, waits=waits, never=never, card=not linked[0] and (private or shares))

    def put_helper(self, uri, uuid, size):
        """The second half of add_helper(), once it is known that something is installed in the VM. size: a resolution that the person has just chosen, or None."""
        v = self.vm(uri, uuid)
        if not v:
            return
        name, on = v["name"], v["state"] != "shut off"
        need = self.lacking(uri, uuid, size)
        if need.never:
            self.message("The card's picture cannot come here", need.never, Gtk.MessageType.INFO)      # the rest goes on: the helper does more than the picture
        # A VM whose helper answers is only given a newer one. It must not go down for that. What else its picture lacks is written down all the same, and comes with its next start
        restart = need.waits and (bool(size) or not self.helper_answers(uuid))
        # One question at most, and it says all of it. Writing over a helper does no harm, so that alone needs none
        if restart:
            yes = self.ask(f"Shut down {name} for this?", (gpu.CARD_WORDS + "\n\n" if need.card else "") + f"Direct Access counts only from its next start. {name} is shut down and started again. "
                           "Save your work in it first.", "Shut down and start again", other="Later")
            restart = yes is True               # Later: everything goes in now, and the person restarts the VM when it suits them
        else:
            yes = not need.card or self.ask(f"Connect {name} to this computer?", gpu.CARD_WORDS, "Connect")
        if not yes:
            return
        waits = need.waits

        def done(out):
            """A VM that must be off once is shut down now. Otherwise the helper is in, and the VM stays as it was."""
            later, off = "LATER" in out.split(), restart
            self.helper_added(uuid, name)
            if "RESTART" in out.split() and not restart:        # the network card couldn't go in while the VM runs
                off = self.ask_shutdown(name, "Its new network card couldn't go in while it runs.")
            way = later and not off and self.ask(
                f"No guest agent answers in {name}, so {ADD_HELPER} can't reach into it while it runs.", "The disc works without a restart: virtual-virtman puts it into the VM, and you start "
                f"virtmenu-helper there. The other way writes the helper to the VM's disk. For that, {name} is shut down and started again, so save your work in it first.", HELPER_DISC,
                other="Shut down and start again")
            if way is True:
                self.helper_disc(uri, uuid)
            elif off or way == "other":
                self.finish_picture(uri, uuid, later)
                self.prove_helper(uri, uuid, 300)       # shutting down, writing to its disk and starting take this long at most
            elif later:
                self.say(f"{name} was left as it is, without the new helper")
            else:
                self.say(f"The helper is in {name}" + (". Looking whether it runs…" if on else ". It runs from the VM's next start on"))
                if on:
                    self.prove_helper(uri, uuid, 40, more=f" The connection for its picture changes, too. That counts from the next start of {name}." if waits else "")
                if not self.show_in_grid(uuid):
                    self.go(self.current)       # the texts about the helper are read again
        self.root_steps(f"{ADD_HELPER} to {name}", need.steps + [(["helper-put", uuid, "now", "over"], None)], done, disc=self.by_hand_helper(uri, uuid))

    def helper_answers(self, uuid):
        """Whether a helper in this VM has said something since virtual-virtman started."""
        lender = getattr(self, "lender", None)
        return uuid in self.helpers_now or bool(lender and lender.guests.get(self.in_vm_address(uuid)))

    proving = {}                    # by VM: a mark of the search for its helper that counts. A later one takes the place of the one before. Replaced, never changed

    def prove_helper(self, uri, uuid, seconds, by_disc=False, more=""):
        """Ask the helper in the VM itself which version runs, until it is the one that belongs there, and say how it went in a window of its own. That it was written there without an error says
        nothing: people pressed Add Deskflow again and again, because nothing ever showed what runs. by_disc: a person installs it from the disc, so it can take long, and not doing it is no fault.
        more: what else to say when it went well."""
        mark, wanted, dom = object(), self.helper_brings(uri, uuid), self.hosts[uri].dom(uuid)
        self.proving = {**self.proving, uuid: mark}
        name, end = self.vm(uri, uuid)["name"], time.monotonic() + seconds

        def look():
            """In the background. Returns the last version that answered, or None."""
            have = None
            while self.proving.get(uuid) is mark:
                try:
                    have = guest.answers(dom) or have
                except core.libvirt.libvirtError:       # it is just being shut down
                    pass
                if have and have >= wanted or time.monotonic() > end:
                    break
                time.sleep(1)
            return have

        def told(have):
            if self.proving.get(uuid) is not mark or not self.vm(uri, uuid):
                return
            runs, needs = ".".join(map(str, have or ())), ".".join(map(str, wanted))
            debug.log.info("The helper in %s: %s runs, %s was to be put in", name, runs or "none", needs)
            if have:
                self.helpers_now = {**self.helpers_now, uuid: have}
            if have and have >= wanted:
                self.say(f"{name} runs helper {runs}")
                if by_disc and self.picture_lacks(uri, uuid):      # the CD brings the helper alone, and Direct Access needs more than that
                    self.offer_picture(uri, uuid, f"The helper runs in {name}, version {runs}.")
                    return
                self.message(f"The helper runs in {name}.", f"It says that it is version {runs}. That is what this virtual-virtman brings, so there is nothing more to install.{more}", Gtk.MessageType.INFO)
            elif not by_disc:
                self.message(f"The new helper does not run in {name}.", (f"Version {runs} still answers there, and it should be {needs}." if have else
                             f"It was put in, but nothing answers. It should be version {needs}.") + " Restart the VM once. If that doesn't help, please make a Debug report and send it.")
            else:
                self.say(f"{name} still runs helper {runs}. The Deskflow CD brings {needs}" if have else f"No helper answers in {name} yet")
        self.bg(look, told, failed=lambda e: debug.log.info("The helper in %s was not asked: %s", name, e))

    def picture_lacks(self, uri, uuid):
        """What Direct Access still needs in the VM's hardware: "connection" when nothing was ever set up for it, "start" when it was written down after the VM had started, or "".

        Only Add Deskflow makes this connection. Where the helper came from the CD, as it must on Fedora, the VM had a helper that answers, and Direct Access
        showed nothing all the same."""
        if not self.hosts[uri].local or not self.vm_gpus(uri, uuid):       # the picture is that of the VM's own card, on this computer
            return ""
        have, dom = (self.gpu_plans().get(uuid) or {}).get("window") or {}, self.hosts[uri].dom(uuid)
        try:
            if not have or not gpu.wired(dom.XMLDesc(2), have):     # 2: as it is written down for the next start (VIR_DOMAIN_XML_INACTIVE)
                return "connection"
            return "" if gpu.wired(dom.XMLDesc(0), have) else "start"
        except core.libvirt.libvirtError:       # it was deleted, or is just being changed
            return ""

    def offer_picture(self, uri, uuid, before):
        """Offer what picture_lacks() found, as one button that does all of it. before: the good news that comes first. Nothing happens without the click, because the VM goes down for it."""
        name, lacks = self.vm(uri, uuid)["name"], self.picture_lacks(uri, uuid)
        if not self.ask(f"Direct Access needs one more step for {name}.", f"{before} " + (
                "The VM also needs the connection that brings the picture of its graphics card here. virtual-virtman adds it. " if lacks == "connection" else
                "The connection for the picture was added while the VM was running. ") +
                "It counts only after the VM was shut down fully. A restart from inside is not enough. Save your work in the VM first.", "Shut down and start again"):
            return
        if lacks != "connection":
            self.start_afresh(uri, uuid)
            return
        have, saved = (self.gpu_plans().get(uuid) or {}).get("window") or {}, self.hosts[uri].dom(uuid).XMLDesc(2)
        why = "" if have.get("link") else gpu.needs_link(saved)
        if why and (never := gpu.no_link(saved)):
            self.message("This picture cannot come here", never, Gtk.MessageType.INFO)
            return
        if why and self.ask_private(name, why) is not True:
            return
        # 2560 x 1440 is what the page Direct Access suggests, too. Another size can be chosen there at any time
        step = ["picture", uuid, have.get("size") or "2560x1440", *([] if why or have.get("link") else ["direct"])]
        self.root_steps(f"Direct Access for {name}", [(step, None)], lambda _out: self.start_afresh(uri, uuid))

    def if_installed(self, uri, uuid, what, go):
        """Run go() when a system is installed in the VM. When its disk is empty, say so instead. what: the button that was pressed.
        The root tool looks, because only root can read the disks. It says EMPTY only when that is certain."""
        def looked(out):
            if "EMPTY" not in out.split():
                go()
                return
            name = self.vm(uri, uuid)["name"]
            self.message(f"No system is installed in {name} yet.", f"Its disk is empty, so there is nothing that {what} could put something into. Nothing was changed.\n\n"
                         f"Install Windows or a Linux first: press {PUT_CD} below the VM's screen, choose the installation disc and start the VM. After that, press {what} again.", Gtk.MessageType.INFO)
        self.root_steps("Looking at the VM's disk", [(["disk-look", uuid], None)], looked)

    def ask_shutdown(self, name, why):
        """Whatever is not saved in the VM would be lost, so it never goes down without a yes."""
        return self.ask(f"Shut down {name} for this?", f"{why} It is shut down and started again. Save your work in it first.", "Shut down and start again")

    def by_hand_helper(self, uri, uuid):
        """What root_steps() offers when the helper could not be put in: the text of its button, and what that does."""
        return HELPER_DISC, lambda: self.helper_disc(uri, uuid)

    def helper_disc(self, uri, uuid):
        """Put the helper's disc into the VM and show the VM's screen, wherever the button was pressed. A VM that is off is started.

        The next step is inside the VM, so nothing may stand in front of its screen. What to do there is said below it, see desk_note()."""
        h = self.hosts[uri]
        if h.local:                             # the helper reaches only the computer that its VM runs on
            share.welcome(uuid)                 # it gets its square when the helper answers, see share_others_pages.place_new
            self.by_disc = uuid

        def inserted(_r):
            self.installs_by_hand = self.installs_by_hand | {uuid}
            if not h.local:                     # nothing there can be connected to this computer
                self.show_for_disc(uri, uuid)
                return
            self.show_for_disc(uri, uuid, start=False)
            self.prove_helper(uri, uuid, 900, by_disc=True)
            # What Add Deskflow makes besides the helper, the VM needs just as much with the helper from the disc. The disc is in already, whatever is answered here. In the background, because
            # libvirt can be busy for seconds right after a CD was changed
            self.bg(lambda: self.lacking(uri, uuid), lambda need: self.connect_all(uri, uuid, need, start), failed=lambda e: (debug.log.info("The Deskflow CD: what the VM lacks isn't known: %s", e), start()))

        def start():
            """A VM that was off starts only now, so that it has everything from the beginning and needs no restart."""
            if self.vm(uri, uuid)["state"] == "shut off":
                self.start_afresh(uri, uuid)
        self.do("Inserting the Deskflow CD", lambda: h.insert_disc(uuid, h.bring_ours(gpu.HELPER_DISC, "helper", self.copied("the Deskflow CD", h))), inserted)

    def connect_all(self, uri, uuid, need, then):
        """Make what lacking() found, after one question and without a restart: somebody is about to install the helper in the VM. Once that one answers, prove_helper() offers the restart if the
        picture needs it. then(): goes on, also after a "no"."""
        name = self.vm(uri, uuid)["name"]
        words = (gpu.CARD_WORDS if need.card else "", "It gets the connection for Direct Access, which counts from its next start." if any(s[0] == "picture" for s, _d in need.steps) else "")
        if not need.steps or any(words) and not self.ask(f"Connect {name} to this computer?", "\n\n".join(["The CD is in. The helper on it also needs this:", *filter(None, words)]), "Connect"):
            then()
            return
        self.root_steps(f"Connecting {name}", need.steps, lambda _out: then())

    def show_for_disc(self, uri, uuid, start=True):
        """The driver CD or the Deskflow CD is in: show the VM's screen, where the next step is done. start: start the VM if it is off."""
        desk = self.desks.get(f"{uri}|{uuid}")
        if desk and desk.picked == "terminal":
            desk.picked = None                  # that is no screen, and it hides the text below. The choice is still in the settings for the next start
        self.go(f"screen|{uri}|{uuid}")         # also before a start, so that a question or an error of the start comes on the right page
        if start and self.vm(uri, uuid)["state"] == "shut off":
            self.start_afresh(uri, uuid)

    def finish_picture(self, uri, uuid, helper_missing, then=f"click {ADD_HELPER} again"):
        """The VM must be off once, so that it gets the shared memory. Then it starts. helper_missing: the helper goes into the VM while it is off.
        then: what the person does after shutting it down by hand, in words that go on after "then"."""
        def is_off():
            if helper_missing:
                self.root_steps("Putting the helper into the VM", [(["helper-put", uuid, "over"], None)], lambda _out: self.start_afresh(uri, uuid),
                                disc=self.by_hand_helper(uri, uuid))
            else:
                self.start_afresh(uri, uuid)
        self.when_off(uri, uuid, is_off, f"Shut it down from inside, then {then}.")

    def approve_setup(self, d, warnings, steps=()):
        """Show everything that a passthrough setup changes, and make it after the approval. d: the setup. warnings: from gpu.review(), shown with it.
        steps: what root does first, see root_steps()."""
        def show(changes):
            end = f"If {HOST}'s desktop uses the card now, you are offered a restart afterwards. You can reverse it all under Undo passthrough."
            if compare.review_each(self, f"Set up passthrough for {d['vm']}?", "Nothing has been changed yet. This is what you decided. " + end, changes, warnings):
                edits = json.dumps(compare.edits(changes)).encode()
                self.root_steps("Setting up passthrough", [*steps, (["apply", json.dumps(d), "edits"], edits)], lambda out: self.after_setup(d, out))
        self.bg(lambda: compare.setup_changes(d, self.hosts[URI].open()), show, "Working out the changes", lambda e: self.message("This cannot be set up.", str(e)))

    def after_setup(self, plan, out):
        """After the setup: offer the restart if it is needed, then show the next useful page. out: what the root tool printed."""
        if "REBOOT" in out.split():
            self.offer_restart(f"{HOST} uses the card until then. After the restart it leaves the card alone, and the VM can start while your desktop stays open.")
        else:
            self.message("Passthrough is ready.", f"{plan['vm']} is running, so it gets the hardware the next time it starts. A restart from inside is not enough: shut it down, "
                         "then press Run." if gpu.NEXT_START in out else f"Start {plan['vm']} when you like.", Gtk.MessageType.INFO)
        self.go(f"picture|{URI}|{plan['uuid']}" if plan.get("window") else f"power|{URI}|{plan['uuid']}")

    def offer_restart(self, text):
        if self.ask("Restart this computer now?", text, "Restart now"):
            self.bg(lambda: core.tool(["systemctl", "reboot"]), None, "Restarting")

    def root_steps(self, title, steps, done, disc=None):
        """Run virtmenu-gpu commands as root and show their progress. disc: (text, function) of a button for the way by hand. It comes whenever the
        commands fail, whatever the reason, so that nobody has to look for the disc on another page. Not after a cancelled password."""
        dlg = ask_card(title, self)
        dlg.set_default_size(620, 320)
        close = dlg.add_button("Close", Gtk.ResponseType.CLOSE)
        close.set_sensitive(False)
        view = Gtk.TextView(editable=False, monospace=True, margin=10, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        sw = Scroll(vexpand=True)
        sw.add(view)
        dlg.get_content_area().pack_start(sw, True, True, 0)
        buf, out, went = view.get_buffer(), [], []          # went: the commands that are done

        def show(line):
            out.append(line)
            debug.log.info("root: %s", line.rstrip())
            if line.strip() not in ("REBOOT", "READY", "DISC", "EMPTY") and not line.startswith("LINK-"):
                buf.insert(buf.get_end_iter(), line)
            return False

        def finished(code):
            close.set_sensitive(True)
            if code == 0:
                dlg.destroy()
                self.poll()
                done("".join(out))
            elif code in (126, 127) and not out:
                show("Cancelled: the password was not entered. Nothing was changed.\n")
            else:
                # What an earlier command did stays. Not saying so left people with a VM that only had to be shut down once
                show("\nThis did not work. " + ("The connection for Direct Access was added before that, and it stays. It counts once the VM was shut down fully and started again.\n"
                                                if "picture" in went else "The network card was added before that, and it stays.\n" if "share" in went else "Nothing more was changed.\n"))
                if disc:
                    def use_disc():
                        dlg.destroy()
                        disc[1]()
                    now = button(disc[0], use_disc, "suggested-action")
                    dlg.get_action_area().pack_end(now, False, False, 0)
                    now.show_all()
                    now.grab_focus()

        def work():
            code = 0
            for args, data in steps:
                debug.log.info("Running as root: virtmenu-gpu %s", " ".join(args))
                try:
                    pr = permission.popen(*args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                    if data:
                        pr.stdin.write(data)
                    pr.stdin.close()
                    for raw in pr.stdout:
                        GLib.idle_add(show, raw.decode(errors="replace"))
                    code = pr.wait()
                except OSError as e:
                    GLib.idle_add(show, str(e) + "\n")
                    code = 1
                if code:
                    break
                went.append(args[0])
            return code
        dlg.connect("response", lambda d, _r: d.destroy())
        dlg.show_all()
        self.bg(work, finished)

    def open_debug(self):
        """The report about the VM that is on screen, or about the computer."""
        subject = self.advice_subject()
        self.go("vmdebug|" + "|".join(subject[1:]) if subject[0] == "vm" else "debug")

    def page_vmdebug(self, uri, uuid):
        return self.page_debug(uri, uuid)

    def pictures_say(self):
        """What each open picture says. The rest is read off the UI thread, by the function that this returns."""
        out = []
        for node, view in list(self.panes.items()):
            if hasattr(view.pane, "stats"):
                p = view.pane
                said = debug.part(lambda p=p: f"{p.stats()}\ndrawing with {p.area.renderer}\nnote: {p.text.get_text() or 'none'}")
                out.append((f"{node}: {said}\n", p.path, p.bytes, None))
                if p.link and p.memory is p.link:
                    out += [(f"monitor {h.index + 1}: ", "", 0, h.memory) for h in p.heads]
        return lambda: "\n".join(text + debug.part(lambda: debug.picture_state(*where)) for text, *where in out)

    @staticmethod
    def report_path():
        """Where a new report goes. No file window: it looks at every drive first, and waits for minutes when one of them fails."""
        home = os.path.expanduser("~")
        folder = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOWNLOAD) or home
        return os.path.join(folder if os.path.isdir(folder) else home, time.strftime("virtmenu-report-%Y-%m-%d-%H%M%S.txt"))

    def facts_of(self, vms):
        """What screen_facts() finds out about these VMs, as one function for write_report(), or None without any. A report with one part missing is better than none."""
        looks = []
        for uri, uuid in vms:
            try:
                looks.append(self.screen_facts(uri, uuid))
            except Exception as e:
                debug.log.exception("This part of the report could not be made")
                looks.append(lambda e=e: f"This part could not be made: {type(e).__name__}: {e}")
        return (lambda: "\n\n".join(debug.part(look) for look in looks)) if looks else None

    def report_saved(self, result):
        path, complete = result
        self.message("The report is saved.", path + ("" if complete else "\n\nThe password was not entered, so the parts that "
                                                     "only an administrator may read are missing."), Gtk.MessageType.INFO)

    reporting = False

    def report_buttons(self, vms, gather):
        """(Debug report, Copy report): two buttons for any page that is being tried out. What is needed to find a fault then comes from the page where the fault is, with one press each.
        vms: a function that gives the uuids of the VMs that the page is about. gather(app, uri): takes down what only the window's thread may read, and returns the function that makes the
        short text for the clipboard, see programs_report.py."""
        save = button("Debug report", lambda: self.report_now(vms()), tip="Save the whole report into your folder Downloads, at once and without leaving this page")
        copy = button("Copy report", lambda: self.copy_report(copy, gather), tip="Copy a short report about this page. Paste it into a chat with Ctrl+V. Titles of windows are not in it")
        return save, copy

    def report_now(self, vms):
        """Save a whole report at once, also about each of these VMs, and stay on the page. A second click while it collects does nothing."""
        if self.reporting:
            return
        self.reporting = True
        path, shown, look = self.report_path(), self.pictures_say(), self.facts_of((gpu.URI, u) for u in vms)

        def done(result):
            self.reporting = False
            self.report_saved(result)

        def failed(e):
            self.reporting = False
            self.message("The report could not be saved.", str(e))
        self.bg(lambda: self.write_report(path, shown(), look), done, "Collecting the report", failed)

    def copy_report(self, b, gather):
        """The button Copy report, see report_buttons(): the short report goes to the clipboard, to be pasted into a chat. No file has to be found and dragged. b: the button, which says when it is there."""
        if not b.get_sensitive():
            return
        b.set_sensitive(False)                  # only while it works, some seconds at most: it says at the same place when it is done
        b.set_label("Copying…")

        def show(text):
            b.set_sensitive(True)
            b.set_label(text)
            GLib.timeout_add(4000, lambda: b.set_label("Copy report") and False)

        def done(text):
            Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(text, -1)
            show("Copied")
            self.say(f"The short report is copied, {len(text) // 1000 + 1} thousand characters. Paste it into the chat with Ctrl+V")

        def failed(e):
            show("Not copied")
            self.message("The report could not be made.", str(e))
        try:
            rest = gather(self, gpu.URI)
        except Exception as e:                  # this button is for the time when something is broken, so it must never stay grey
            debug.log.exception("The short report could not be made")
            failed(e)
            return
        self.bg(rest, done, "Making the short report", failed)

    def page_debug(self, uri=None, uuid=None):
        """The page for the Debug report, about one VM or everything."""
        p = Page("Debug report", "Collects what matters when something does not work: your cards, the passthrough setup, the VMs' "
                 "settings, the logs of this program, libvirt and QEMU, and what the picture helper inside each VM says.")
        p.add_row(label("Passwords and keys are left out. Your user name, the computer's name and network addresses are replaced. "
                        "The names of your VMs, disks and devices stay in, so read it before you share it."))
        p.add_row(label("If something goes wrong, try it once more first, leave the VM on, and then save the report."))

        def save():
            path, shown, look = self.report_path(), self.pictures_say(), self.facts_of([(uri, uuid)] if uri else [])
            go.set_sensitive(False)
            state = {"on": True}

            def failed(e):
                go.set_sensitive(True)
                self.message("The report could not be saved.", str(e))

            def tell():
                if state["on"] and go.get_parent():
                    said.set_text(f"Collecting the report… {time.monotonic() - began:.0f} seconds. You can go on using virtual-virtman.")
                return state["on"]

            def done(result):
                state["on"] = False
                go.set_sensitive(True)
                said.set_text(f"Saved: {result[0]}")
                self.report_saved(result)
            began = time.monotonic()
            GLib.timeout_add(1000, tell)
            self.bg(lambda: self.write_report(path, shown(), look), done, "Collecting the report", lambda e: (state.update(on=False), said.set_text(""), failed(e)))

        go = button("Save a report", save, "suggested-action")
        p.add_row(row(go))
        said = p.add_row(label("It is saved in your Downloads folder.", "dim-label"))
        said.set_selectable(True)

        def copier(text):
            """A button that copies text(), for those who want to send only one of the two parts and not the whole report."""
            def copy():
                Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(text(), -1)
                b.set_label("Copied")
                GLib.timeout_add(2000, lambda: b.set_label("Copy") and False)
            b = button("Copy", copy)
            return b
        # The log comes first. What the VM says about its screen arrives later and is much longer than the line that stands there until then, so
        # above the log it would push that down while the person reads or clicks. For the same reason the log keeps its height on a VM's page.
        p.heading("What the program did last")
        view = Gtk.TextView(editable=False, monospace=True, margin=10)
        sw = Scroll(vexpand=not uri, min_content_height=360)
        sw.add(view)
        p.add_row(sw, not uri)

        def refresh():
            view.get_buffer().set_text(debug.tail(debug.LOG, 200))
            # A moment later, when the text has its height. The person can have left the page by then, and the adjustment went with it.
            GLib.idle_add(lambda: sw.get_child() and sw.get_vadjustment().set_value(sw.get_vadjustment().get_upper()) and False)
            return False
        p.add_row(row(button("Refresh", refresh), copier(lambda: view.get_buffer().get_property("text"))))
        if uri:
            p.heading(f"The screen of {self.vm(uri, uuid)['name']}")
            state = p.add_row(label("Asking the VM…"))
            state.set_selectable(True)
            p.add_row(row(copier(state.get_text)))
            self.bg(self.screen_facts(uri, uuid), state.set_text, failed=lambda e: state.set_text(str(e)))
        p.after_show = [refresh]
        return p

    def write_report(self, path, shown, look=None):
        """Runs off the UI thread. Returns (path, whether the administrator's parts are in it)."""
        text = debug.user_report(shown)
        if look:
            text += debug.section("Screen of the chosen VM", debug.clean(debug.part(look), debug.names()))
        r = permission.run("report", capture_output=True, text=True, errors="replace", stdin=subprocess.DEVNULL)
        text += r.stdout if r.returncode == 0 else debug.section("Administrator's part", f"missing: {r.stderr.strip()}")
        fd = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        return path, r.returncode == 0

    def page_gpu_groups(self):
        """All devices by IOMMU group, for those who want to look themselves."""
        p = Page("Devices and IOMMU groups", "Devices in the same group can only move to a VM together.")
        rows = [((d.group or "none", d.addr, d.kind, d.name, d.driver or ""), d.addr) for d in
                sorted(gpu.scan().values(), key=lambda d: (int(d.group or 9999), d.addr))]
        p.add_row(Table(["Group", "Address", "Kind", "Name", "Used by"], rows, height=460), True)
        return p

    def page_gpu_status(self):
        """What is ready for passthrough on this computer and what is not. The BIOS settings only appear when they are the problem."""
        p = Page("Check this computer")
        marks = {"ok": ("✓", "good"), "warn": ("!", "caution"), "fail": ("✗", "bad"), "note": ("•", None)}
        for level, title, detail in gpu.checks():
            mark, css = marks[level]
            p.add_row(label(f"{mark}  {title}: {detail}", css))
        if gpu.in_vm():
            p.add_row(label("This computer is a VM. Its settings come from the computer outside.", "dim-label"))
        elif any(level == "fail" for level, title, _d in gpu.checks() if title in ("Processor virtualization", "IOMMU")):
            boards.ROOT = gpu.ROOT
            p.heading("What to set in the BIOS of this motherboard")
            self.bios_rows(p, boards.guide(), needed=True)
        plans = self.gpu_plans()
        if plans:
            p.heading("Current setup")
            devs = gpu.scan()
            for plan in plans.values():
                lines = [f"{plan['vm']}: " + ("only its picture is shown here" if plan["mode"] == "keep" else "takes its hardware when it starts")]
                for a in plan["devices"]:
                    d = devs.get(a)
                    now = "missing" if d is None else "ready" if d.driver in ("", "vfio-pci") else f"with {HOST} until then ({d.driver})"
                    lines.append(f"    {d.name if d else a}: {now}")
                p.add_row(label("\n".join(lines)))
        p.heading("Sound of this computer")
        self.host_sound_rows(p.add_row(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)))
        return p

    def bios_rows(self, p, g, needed=False):
        """The BIOS settings for this board, in the order to make them."""
        p.add_row(label(boards.FIT_TEXT[g["fit"]] + (" " + g["note"] if g["note"] else ""), "dim-label"))
        for i, s in enumerate((s for s in g["settings"] if s["needed"] or not needed), 1):
            where = " > ".join(filter(None, (s["path"], s["name"]))) + (f":  {s['value']}" if s["value"] else "")
            p.add_row(linked(f"{i}.  {where}\n      {s['purpose']}", s["source"] and [s["source"]]))

    def page_gpu_board(self):
        """What is known about the motherboard: its BIOS settings and its problems, with the sources."""
        boards.ROOT = gpu.ROOT
        name, bios = compat.board()
        g = boards.guide([a for a, d in gpu.scan().items() if d.is_gpu])
        p = Page(name or "Your motherboard", ", ".join(filter(None, (bios and f"BIOS {bios}", g["board"]["chipset"] and f"chipset {g['board']['chipset']}",
                                                                      g["board"]["cpu_name"]))) + ".")
        ok, why, _fix = gpu.iommu_state()
        if gpu.in_vm():
            p.add_row(label("✓  This is a VM, and it can hand hardware on to VMs inside it." if ok else "✗  " + why, "good" if ok else "bad"))
            return p
        p.add_row(label("✓  Virtualization and the IOMMU are on, so the BIOS is ready for passthrough." if ok else
                        "✗  The BIOS is not ready for passthrough yet. Restart, press Del or F2, and make the settings below.", "good" if ok else "bad"))
        self.board_rows(p)
        p.heading("BIOS settings")
        self.bios_rows(p, g)
        p.heading("What to look at on this computer")
        self.advice_rows(p.add_row(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)), None, None, 12)
        p.heading("Known problems of the motherboard")
        for a in g["blocked"]:
            p.add_row(label(f"✗  This BIOS stops Linux from giving {a} to a VM.", "bad"))
        for q in g["problems"]:
            p.add_row(label(f"!  {q['title']} ({q['fit']})", "caution"))
            p.add_row(linked("\n".join([q["what"] + " " + boards.SURE_TEXT[q["sure"]], *("•  " + t for t in q["tries"])]), q["sources"]))
        if not g["problems"] and not g["blocked"]:
            p.add_row(label("None are known for this board."))
        p.add_row(label(f"The list is from {g['updated']}. It comes from manuals and reports, and was not tried on every board.", "dim-label"))
        p.add_row(row(button("Where all of this comes from", lambda: self.go("sources"))))
        return p

    def advice_rows(self, box, addrs, guest, most=6):
        """What is on record for this computer, these cards and this system, the most certain first."""
        for w in box.get_children():
            w.destroy()
        boards.ROOT = gpu.ROOT
        found = compendium.advise(addrs, guest)
        for q in found[:most]:
            box.pack_start(label(f"{q['title']} ({q['fit']})", "section"), False, False, 0)
            box.pack_start(linked("\n".join([q["why"] + " " + boards.SURE_TEXT[q["sure"]],
                                             *(("★ " if not i and len(q["tries"]) > 1 else "•  ") + t for i, t in enumerate(q["tries"]))]), q["sources"]), False, False, 0)
        if not found:
            box.pack_start(label("Nothing is on record for this combination.", "dim-label"), False, False, 0)
        elif len(found) > most:
            box.pack_start(label(f"{len(found) - most} more are under “Your motherboard”.", "dim-label"), False, False, 0)
        for w in box.get_children():            # the box itself can be hidden for now
            w.show_all()

    def page_sources(self):
        """The bibliography of the compendium."""
        p = Page("Sources", "Where the facts about motherboards, graphics cards and systems come from. The links open in your browser.")
        with open(os.path.join(os.path.dirname(__file__), "SOURCES.md"), encoding="utf-8") as f:
            text = f.read()
        for part in re.split(r"\n\s*\n", text)[1:]:
            if part.startswith("#"):
                p.heading(part.lstrip("# ").strip())
                continue
            safe = GLib.markup_escape_text(part)
            safe = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+(?:\([^)\s]*\))?[^)\s]*)\)", r'<a href="\2">\1</a>', safe)
            safe = re.sub(r"&lt;(https?://.+?)&gt;", r'<a href="\1">\1</a>', safe)
            w = label("")
            w.set_markup(re.sub(r"(?m)^- ", "•  ", safe))
            p.add_row(w)
        return p

    def undo_plan(self, uuid, name):
        """Undo the passthrough of a VM, or of "all", after asking."""
        if self.ask(f"Undo passthrough for {name}?", f"The hardware goes back to {HOST} and the VM gets its virtual screen back.",
                    "Undo"):
            def done(out):
                if "REBOOT" in out.split():
                    self.offer_restart(f"{HOST} gets the hardware back at the next restart.")
                self.go("gpu-undo")
            self.root_steps("Undoing passthrough", [(["undo", uuid], None)], done)

    def page_awake(self):
        """Whether cards that wait for a VM may sleep."""
        p = Page("Keep cards for VMs awake", "Linux puts a card that waits for a VM into deep sleep while no VM uses it. Some cards don't wake up again. "
                 "Then the VM can't start, and every program that looks at the card stops answering for up to a minute.")
        state = gpu.kept_awake()
        p.add_row(label({"now": "✓  The cards stay awake.", "next": "✓  They stay awake from the next start of this computer on."}.get(state, "!  They may go into deep sleep."),
                        "good" if state else "caution"))
        p.add_row(label("This is an option of the driver vfio-pci, for all cards that it holds. It helped others with this fault, but not in every case. The cards use a little more "
                        "power while no VM runs."))
        ours = os.path.exists(gpu.AWAKE_CONF)

        def change(on):
            text = gpu.AWAKE_TEXT if on else None
            why = "Tells vfio-pci, the driver that holds cards for VMs, not to put them to sleep. The startup images are made again after that, because the driver loads from there."
            before = gpu.current_text(gpu.AWAKE_CONF)
            shown = compare.Change(gpu.AWAKE_CONF, before, text or "", lambda t: "" if t in (gpu.AWAKE_TEXT, "") else "This file is written exactly as shown. Undo your edit, or cancel.", "sh")
            if compare.review(self, "Keep the cards awake?" if on else "Let the cards sleep again?", why, [shown], "Approve"):
                self.root_steps("Changing how the cards sleep", [(["awake", "on" if on else "off"], None)],
                                lambda out: (self.go("awake"), "REBOOT" in out and self.message("Restart this computer to finish.", "It counts from the next start on. If a card is stuck now, "
                                             "shut the computer down and turn off its power supply for half a minute instead.", Gtk.MessageType.INFO)))
        if not state or ours:
            p.add_row(row(button("Let them sleep again…" if ours else "Keep them awake…", lambda: change(not ours), *([] if ours else ["suggested-action"]))))
        return p

    def page_images(self):
        """Startup images that do not have the settings yet."""
        p = Page("Startup images", "Each kernel that you can start has its own image, with a copy of the settings for drivers.")
        old = intent.other_kernels(gpu.scan())
        for kernel, when in intent.images().items():
            made = time.strftime("%Y-%m-%d %H:%M", time.localtime(when)) if when else "missing"
            p.add_row(label(f"{'!' if kernel in old else '✓'}  {kernel}:  {made}{'. Older than your settings' if kernel in old and when else ''}", "caution" if kernel in old else "good"))
        p.add_row(label(intent.KERNELS))
        p.add_row(row(button("Make them again", lambda: self.root_steps("Making the startup images", [(["images"], None)], lambda _out: self.go("images")),
                             "suggested-action")))
        return p

    def page_gpu_files(self):
        """The files that control drivers, as they are on this computer."""
        p = Page("Driver settings on this computer", "Which file does what, whether this computer reads it, and what is in it now.")
        for files, what, when, yes, why, found in explain.table():
            p.heading(files)
            p.add_row(label(f"{'✓  Read here' if yes else '✗  Not read here'}. {why}", "good" if yes else "caution"))
            p.add_row(label(f"{what}\nWhen: {when}"))
            for path, lines in found:
                p.add_row(label(path, "dim-label"))
                for text, means in lines:
                    w = p.add_row(label(""))
                    w.set_markup(f"<tt>{GLib.markup_escape_text(text)}</tt>" + (f"\n{GLib.markup_escape_text(means)}" if means else ""))
                    w.set_margin_start(20)
                if not lines:
                    p.add_row(label("Nothing in it is about drivers for VMs." if gpu.current_text(path) else "It is empty.", "dim-label"))
            if not found:
                p.add_row(label("There is no such file.", "dim-label"))
        return p

    def release(self):
        """Give back the cards that an older version kept for VMs in general, after asking."""
        if self.ask(f"Give these cards back to {HOST}?", "The files that were tidied come back as well.", "Give it back"):

            def done(out):
                if "REBOOT" in out.split():
                    self.offer_restart(f"{HOST} gets the hardware back at the next restart.")
                self.go("gpu-undo")
            self.root_steps("Giving the cards back", [(["release"], None)], done)

    def page_gpu_undo(self):
        """Everything that can be undone, and what to do when the screen stays black."""
        p = Page("Undo passthrough")
        plans = self.gpu_plans()
        kept = gpu.load_reserved()
        if kept:
            p.add_row(row(button("Undo", self.release), label("Kept for VMs in general by an older version: " + ", ".join(k["name"] for k in kept["known"].values())), spacing=14))
        elif not plans:
            p.add_row(label("No VM has passthrough hardware."))
        for uid, plan in plans.items():
            p.add_row(row(button("Undo", lambda u=uid, n=plan["vm"]: self.undo_plan(u, n)),
                          label(f"{plan['vm']}: {len(plan['devices'])} PCI, {len(plan.get('usb', []))} USB devices"), spacing=14))
        if len(plans) > 1:
            p.add_row(row(button("Undo all", lambda: self.undo_plan("all", "every VM"), "destructive-action")))
        p.heading("If the screen stays black")
        p.add_row(label("Restart, and in the GRUB menu press e, add virtmenu_off to the line that starts with linux, then press "
                        f"Ctrl+X. {HOST} then keeps all hardware for that start. From a text console or SSH, this removes "
                        "everything:"))
        c = p.add_row(label("sudo virtmenu-gpu undo all"))
        c.set_selectable(True)
        return p


def linked(text, sources):
    """A text with links to where it comes from."""
    w = label("")
    links = ", ".join(f'<a href="{GLib.markup_escape_text(s["url"])}">{GLib.markup_escape_text(s["title"])}</a>' for s in sources or ())
    w.set_markup("\n".join(filter(None, (GLib.markup_escape_text(text), f"<small>Source: {links}</small>" if links else ""))))
    return w


def usb_devices():
    """The models of USB devices that are plugged in now, with keyboards and mice marked. Two of the same model count once, because a VM's
    settings know only the model. used: where Ubuntu uses the drive in it, or ""."""
    out = {}
    for d in usb.plugged():
        out.setdefault((d["vendor"], d["product"]), dict(vendor=d["vendor"], product=d["product"], name=d["name"],
                       what=" and ".join(k for k in ("keyboard", "mouse") if k in d["kinds"]),
                       used=next((folder for _part, folder in (d["drives"] or {}).get("mounted", ())), "")))
    return list(out.values())


class UsbPicker(Gtk.Box):
    """The USB devices of this computer, to tick one, several, all or none."""

    def __init__(self, chosen=(), changed=lambda: None, held=None):
        """A tick for every USB device. chosen: ticked at first. changed: called after a click. held: {(vendor, product): VM} for those that a VM
        has now."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.changed, self.touched, self.quiet = changed, bool(chosen), False
        self.devices = [(u, Gtk.CheckButton(label=u["name"] + (f"  ({u['what']})" if u["what"] else "") +
                                            (f"  ({held[u['vendor'], u['product']]} has it now)" if held and (u["vendor"], u["product"]) in held else f"  ({HOST} uses it as {u['used']})" if u["used"] else ""), tooltip_text=f"{u['vendor']}:{u['product']}",
                                            active=(u["vendor"], u["product"]) in {(c["vendor"], c["product"]) for c in chosen})) for u in usb_devices()]
        for _u, w in self.devices:
            w.connect("toggled", self._toggled)
            self.pack_start(w, False, False, 0)
        if not self.devices:
            self.add(label("No USB devices are plugged in."))
        elif len(self.devices) > 1:
            self.pack_start(row(button("All", lambda: [w.set_active(True) for _u, w in self.devices]),
                                button("None", lambda: [w.set_active(False) for _u, w in self.devices])), False, False, 0)
        self.warn = label("", "caution")
        self.pack_start(self.warn, False, False, 0)
        self._say()

    def _toggled(self, _w):
        if not self.quiet:
            self.touched = True
        self._say()
        self.changed()

    def _say(self):
        """Warn about ticked devices that Ubuntu needs or whose files are open. It only warns, the choice stays with the person."""
        out = []
        for u in self.chosen():
            if u["what"]:
                out.append(f"{HOST} cannot use {u['name']} while the VM runs.")
            if u["used"]:
                out.append(f"Eject {u['used']} in {HOST} before the VM starts, or files on it can be damaged.")
        self.warn.set_text("\n".join(out))

    def chosen(self):
        return [u for u, w in self.devices if w.get_active()]

    def suggest(self, every_card):
        """A VM that gets every graphics card also needs a keyboard and mouse. What the person ticked stays."""
        if not self.touched:
            self.quiet = True
            for u, w in self.devices:
                w.set_active(every_card and bool(u["what"]))
            self.quiet = False
