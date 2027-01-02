"""The hardware that was chosen for a new VM goes into it as part of creating it.

A VM whose system virtual-virtman installs by itself always got its graphics card at the end, see builder.py. A VM with an installer of its own, such as Fedora, Debian or Windows 10, did
not: its last page only offered to pass the card through, and whoever went on to the installer had a VM without the card that they had chosen. Here both work the same way: everything is
shown and approved first, the password is asked once, and only then the VM is made.

An installer runs without the card, on the virtual screen. The card is written into the VM's definition right after the start, and a definition counts from the next start on. So the
VM has the card when it starts for the first time after the installation."""
import time
import xml.etree.ElementTree as ET

import libvirt

from . import __version__, builder, compare, debug, details, gpu, made, usb

INSTALLERS = ("iso", "url", "pxe")              # the ways to create a VM that begin with an installer. The others start a system that is there already, or nothing


def chosen(a):
    """Whether anything of this computer was ticked for the new VM. a: the answers of the form."""
    return bool(a.get("cards") or a.get("devices") or a.get("usb"))


def spec_of(a):
    """The choices in the words of builder.py, which makes the plan from them and hands it to the part with administrator rights. That part is the same one that a whole build uses."""
    return dict(uuid=a["uuid"], settings=dict(name=a["name"].strip()), card=(a["cards"] or [""])[0], cards=a["cards"], devices=a["devices"],
                usb=[dict(vendor=u["vendor"], product=u["product"]) for u in a["usb"]])


def work_out(a, text, conn):
    """(spec, changes to approve, notes). Nothing is changed. text: the definition that the VM will get. Raises GpuError when the hardware can't be given away."""
    spec = spec_of(a)
    spec["plan"] = builder.card_plan(spec)
    changes = compare.setup_changes(spec["plan"], builder.Draft(text, spec["settings"]["name"], conn))
    changes[0].title, changes[0].about = f"The VM {spec['settings']['name']}, with its hardware", "Made by itself when the VM is created. Not editable here, only later under Edit XML."
    changes[0].fixed = True                     # the VM does not exist yet, so its definition can still differ in small things from this one
    return spec, changes, gpu.review(spec["plan"])[2]


def end_at_reboot(dom):
    """Have a running VM turn itself off where it would restart. An installer ends with a restart, and a VM that only restarts keeps the hardware that it began with. virt-install does
    this by itself for most discs, but not for sticks, floppies and definitions that the person edited. Only the VM that runs now is changed, its definition stays."""
    try:
        if ET.fromstring(dom.XMLDesc(0)).findtext("on_reboot") != "destroy":
            dom.setLifecycleAction(libvirt.VIR_DOMAIN_LIFECYCLE_REBOOT, libvirt.VIR_DOMAIN_LIFECYCLE_ACTION_DESTROY, libvirt.VIR_DOMAIN_AFFECT_LIVE)
    except libvirt.libvirtError as e:           # then the page says that it has to be shut down, see words()
        debug.log.info("%s will not turn itself off when its installer restarts it: %s", dom.name(), e)


def create(host, a, spec, make):
    """Make the VM and give it its hardware, away from the window's thread. make(): makes the VM, and gives what it returns to the caller. Returns (that, what became of the hardware).

    The password comes first: without it nothing is made. When the VM is there and only the hardware fails, the VM stays, and the reason goes onto its page."""
    root = builder.RootHelp(spec, spec["edits"])
    try:
        got = make()
        debug.log.info("New VM %s: giving it %s", a["name"], ", ".join(spec["plan"]["devices"]) or "its USB devices")
        try:
            out = root.ask("apply")
        except builder.BuildError as e:
            debug.log.error("New VM %s did not get its hardware: %s", a["name"], e)
            return got, dict(error=str(e), restart=False)
        dom = host.dom(a["uuid"])
        if dom.isActive():
            end_at_reboot(dom)
        return got, dict(error="", restart="REBOOT" in out.split())
    finally:
        root.close()


def words(result, saved, running):
    """[(text, how it is shown)] for the page of the new VM: whether the chosen hardware is in it, and when it arrives.
    result: from create(), or None. saved: the definition that counts from the next start on. running: the one that runs now, or None."""
    if not result:
        return []
    if result["error"]:
        return [(f"The hardware that you chose is NOT in this VM. {result['error']}", "bad")]
    devices = lambda root: {details.pci_address(h) for h in root.findall("devices/hostdev") if h.get("type") == "pci"} | {e[:2] for e in usb.entries(root)}        # noqa: E731
    out = []
    if running is not None and devices(saved) - devices(running):
        out.append(("The hardware that you chose is in the VM's definition. The installer that runs now does not use it yet. " + (
            "When the installer restarts the VM, the VM turns off. Press Launch then, and it has the hardware." if running.findtext("on_reboot") == "destroy" else
            "When the installer is done, shut the VM down and press Launch. Then it has the hardware. A restart from inside is not enough."), "good"))
    elif running is None:
        out.append(("The hardware that you chose is in the VM. It has it when it starts.", "good"))
    if result["restart"]:
        out.append((f"{gpu.HOST} uses the card now. Restart this computer once " + ("when the installer is done, and not before. " if running is not None else "before you start the VM. ") +
                    "Without that, your desktop closes when the VM takes the card.", "caution"))
    return out


def report(app, uri, uuid, want):
    """What the button Copy report gives for a VM that was just made: what was chosen, what the VM has now and at its next start, and the newest lines of the log. Called on the
    window's thread. Returns the function that does the rest away from it."""
    plan, h = app.gpu_plans().get(uuid), app.hosts[uri]
    asked = {k: want.get(k) for k in ("name", "method", "system", "cards", "devices", "usb", "hardware_result", "done", "restart", "by_hand")} if want else "nothing is remembered"

    def rest():
        dom = h.dom(uuid)

        def has(flags):
            return str(made.have(ET.fromstring(dom.XMLDesc(flags))))
        text = "\n".join([f"virtual-virtman {__version__}, report about a new VM, {time.strftime('%F %T')}", f"Chosen: {asked}", f"Its setup: {plan or 'none'}",
                          "At its next start: " + debug.part(lambda: has(libvirt.VIR_DOMAIN_XML_INACTIVE)),
                          "Now: " + debug.part(lambda: has(0) if dom.isActive() else "it is off"),
                          "The log:", debug.tail(debug.LOG, 150)])
        return debug.clean(text, debug.names())
    return rest


class NewHardwarePages:
    """The questions about the hardware of a new VM, for every way to create one."""

    def approve_hardware(self, uri, a, draft, go_on, button):
        """Before a VM is made: show what its hardware changes, and go on after the approval. draft(): the definition that the VM will get. go_on(spec): spec is None for a VM that gets no
        hardware. button: the one that was pressed, which rests meanwhile."""
        if uri != gpu.URI or not chosen(a):     # the hardware of another computer is not offered in the form
            go_on(None)
            return

        def show(got):
            button.set_sensitive(True)
            spec, changes, notes = got
            if not self.take_risks(notes):
                return
            when = ("The installer runs first, on the virtual screen. The VM has the hardware from its next start on." if a["method"] in INSTALLERS and not a["customize"] else
                    "The VM has the hardware from its first start on.")
            if compare.review_each(self, f"Create {a['name']} with this hardware?", f"Nothing has been changed yet. {when}", changes, notes):
                spec["edits"] = {k: v for k, v in compare.edits(changes).items() if k != "xml"}
                go_on(spec)

        def failed(e):
            """The person decides: the VM is of use without the hardware, too."""
            button.set_sensitive(True)
            if not isinstance(e, gpu.GpuError):         # the VM itself can't be made like this, so that is not about its hardware
                self.message("The VM was not created.", str(e))
                return
            debug.log.error("The hardware for %s can't be passed through: %s", a["name"], e)
            if self.ask("The VM can't get this hardware.", f"{e}\n\nNothing has been made yet. You can change your choice under Graphics card and hardware.", "Create it without the hardware"):
                a.update(cards=[], devices=[], usb=[])      # so that the last page does not look for it either
                go_on(None)
        button.set_sensitive(False)
        self.bg(lambda: work_out(a, draft(), self.hosts[uri].open()), show, "Working out the changes", failed)

    def start_with_hardware(self, uri, uuid, result):
        """The first start of a VM whose system is there already. It waited until the hardware was in. When this computer has to restart first, the page of the VM says so."""
        if not result["error"] and not result["restart"] and (v := self.vm(uri, uuid)):
            self.power(uri, v, "start")         # this also asks before the desktop closes
