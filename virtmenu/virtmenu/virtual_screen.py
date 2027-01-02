"""The virtual screen of a VM: the emulated graphics chip and the SPICE or VNC server that shows it.

A VM with a graphics card of its own often starts its desktop on the emulated chip instead, and then the card stays
dark. Here the virtual screen is turned off and on again. What is taken out is kept in the VM's own definition.
"""
import copy
import json
import re
import secrets
import xml.etree.ElementTree as ET

from gi.repository import GLib, Gtk

from . import builder, compare, core, card_reset, display, gpu, guest, identify, in_vm, keep_secret, notes, patient, qemu_line, rdp_inside, tools_disc
from .debug import log
from .details import system_of
from .distro import HOST
from .names import ADD_HELPER, FROM_HERE, HELPER_DISC
from .picture_memory import GONE, VIRTUAL
from .screens import ADD_SCREEN, EVERY_VIRTUAL, NAMES, SERVERS, STRAIGHT, no_picture
from .ui import Lines, Options, Page, button, label, pretty, row

ON, SOUND, OFF = "on", "sound", "off"
DRAWS = (2, 23, 0)                              # the first helper that also draws the card's picture on the virtual screen when the card has several monitors
AGENT = "org.qemu.guest_agent.0"


# ------------------------------------------------------------- the definition

def state(root):
    """"on", "sound" (SPICE runs, but the VM has no emulated chip) or "off"."""
    devices = root.find("devices")
    if core.has_chip(root):
        return ON
    return SOUND if any(g.get("type") == "spice" for g in devices.findall("graphics")) else OFF


def server(root):
    """"VNC", "SPICE", "SPICE and VNC" or "", also for screens that are turned off."""
    found = [g.get("type") for g in root.findall("devices/graphics")] + [x.get("type") for x in kept(root) if x.tag == "graphics"]
    return " and ".join(k.upper() for k in SERVERS if k in found)


def vnc_port(root):
    """The fixed port of this VM's VNC screen, or 0 when libvirt chooses one at each start."""
    return next((int(g.get("port") or 0) for g in root.findall("devices/graphics") if g.get("type") == "vnc" and g.get("autoport") != "yes" and int(g.get("port") or 0) > 0), 0)


def kept(root):
    """The devices that were taken out of this VM and are kept in its XML. Nothing when that part is damaged."""
    text = notes.read(root, notes.SCREEN)
    try:
        return [ET.fromstring(x) for x in json.loads(text)] if text is not None else []
    except (ValueError, TypeError, ET.ParseError):
        return []


def _keep(root, items):
    """Keep these devices in the VM's own XML, so that they also go along when the VM is moved. An empty list removes the note."""
    notes.write(root, notes.SCREEN, json.dumps([ET.tostring(x, encoding="unicode").strip() for x in items]) if items else None)


def change(root, want, before=()):
    """Turn the virtual screen on or off in a definition. before: what the VM had, when something else took it out."""
    devices = root.find("devices")
    store = kept(root) or [ET.fromstring(x) for x in before]

    def out(test):
        for d in [d for d in devices if test(d)]:
            devices.remove(d)
            if not (d.tag == "video" and d.find("model") is not None and d.find("model").get("type") == "none"):
                store.append(d)

    def back(test, default):
        mine = [d for d in store if test(d)]
        for d in mine:
            store.remove(d)
        for d in mine or [ET.fromstring(x) for x in default]:
            devices.append(gpu.without_place(d))

    def is_server(d):
        return d.tag == "graphics" and d.get("type") in SERVERS + ("egl-headless", qemu_line.GRAPHICS)

    def is_extra(d):
        return d.get("type") in ("spicevmc", "spiceport") or d.tag == "audio" and d.get("type") == "spice"

    def is_chip(d):
        return d.tag == "video"
    spice = '<graphics type="spice" autoport="yes" listen="127.0.0.1"/>'
    if want == OFF:
        out(is_server)
        out(is_extra)
    else:
        spices = lambda d: is_server(d) and d.get("type") == "spice"
        fresh = not any(is_server(d) for d in [*store, *devices])
        had = any(spices(d) for d in devices)
        if want == SOUND:
            out(lambda d: is_server(d) and not spices(d))       # without the chip it would be black
        if not had:
            back(is_server if want == ON else spices, [spice] if fresh else [])
        elif want == ON:
            back(is_server, [])
        if not had and any(d.get("type") == "spice" for d in devices.findall("graphics")):
            for d in devices.findall("audio"):
                if d.get("type") == "none":         # libvirt's stand-in for the one that comes back
                    devices.remove(d)
            back(is_extra, ['<channel type="spicevmc"><target type="virtio" name="com.redhat.spice.0"/></channel>'] if fresh else [])
    if want == ON:
        if state(root) != ON:
            for d in devices.findall("video"):
                devices.remove(d)
            back(is_chip, [f'<video><model type="{display.of_vm(root)}" heads="1" primary="yes"/></video>'])      # only when the VM's own is not kept
        store.clear()
    else:
        out(is_chip)
        ET.SubElement(ET.SubElement(devices, "video"), "model", type="none")
    _keep(root, store)
    return root


def set_server(root, kind, on, port=0):
    """Turn only SPICE, only VNC or only QEMU's own line on or off. SPICE and VNC can both be off when that line shows the screen."""
    devices = root.find("devices")
    if kind == STRAIGHT:
        return qemu_line.add_line(change(root, ON) if state(root) != ON else root) if on else qemu_line.drop_line(root)
    if not on:
        if not any(g.get("type") in (*SERVERS, qemu_line.GRAPHICS) and g.get("type") != kind for g in devices.findall("graphics")):
            return change(root, OFF)
        for g in [g for g in devices.findall("graphics") if g.get("type") == kind]:
            devices.remove(g)
        core.drop_spice_extras(devices)
        return root
    if state(root) != ON:
        change(root, ON)
    if not any(g.get("type") == kind for g in devices.findall("graphics")):
        if kind == "vnc":
            return core.set_vnc(root, port)
        g = ET.SubElement(devices, "graphics", type="spice")
        ET.SubElement(g, "listen", type="none")
        ch = ET.SubElement(devices, "channel", type="spicevmc")
        ET.SubElement(ch, "target", type="virtio", name="com.redhat.spice.0")
    return root


def lacks(root):
    """What every_screen() would add: SPICE, VNC, and what makes them and RDP easy to use."""
    devices = root.find("devices")
    there = {g.get("type") for g in devices.findall("graphics")} if state(root) == ON else set()
    out = [k.upper() for k in SERVERS if k not in there]
    if not any(i.get("type") == "tablet" for i in devices.findall("input")):
        out.append("a tablet, so that the mouse goes in and out of the picture freely")
    if not any(t.get("name") == AGENT for t in devices.findall("channel/target")):
        out.append("a line to the guest agent, with which virtual-virtman can turn on RDP in the VM")
    return out


def every_screen(root, port):
    """SPICE and VNC at once, beside a graphics card that the VM has. RDP comes from inside, for which there is the guest agent."""
    for kind in SERVERS:
        set_server(root, kind, True, port)
    devices = root.find("devices")
    if not any(i.get("type") == "tablet" for i in devices.findall("input")):
        ET.SubElement(devices, "input", type="tablet", bus="usb")
    if not any(t.get("name") == AGENT for t in devices.findall("channel/target")):
        ET.SubElement(ET.SubElement(devices, "channel", type="unix"), "target", type="virtio", name=AGENT)
    return root


def two_monitors(root):
    """How to live with the virtual screen next to a real card, in the words of the system in the VM."""
    where = "In Windows, open Settings, System, Display" if system_of(root)[0].startswith("windows") else "In the VM, open the display settings"
    return ("With a virtual screen beside its card, the VM has two monitors: the one on the card, and the virtual one that QEMU Screen and SPICE show. The pointer can go to the virtual one, where you may not see it. "
            f"{where}, make the monitor on the card the main one, and drag the virtual one to the side that is away from this computer's screens. "
            "For games you can also show the desktop only on the card's monitor. QEMU Screen, SPICE and VNC then stay dark while it is like that.")


# ----------------------------------------------------------- inside the VM

GAVE_UP = "could not start the card"            # in explain_linux(). failures() and desk_note() know the case by it
# A driver that gave up on a card leaves it, and then the card looks as if it had none. Only the kernel's messages still know, in newer words "0000:09:00.0: probe with driver amdgpu failed with
# error -62" and in older ones "amdgpu: probe of 0000:09:00.0 failed with error -62". The last one counts, because the driver can have been loaded again. It is said as "failed:-62" in the driver's place
LINUX = """for d in /sys/bus/pci/devices/*; do case $(cat $d/class) in 0x03*)
 drv=none; [ -e $d/driver ] && drv=$(basename $(readlink $d/driver)); on=0; n=0
 if [ $drv = none ]; then bad=$( { dmesg 2>/dev/null || journalctl -k -b --no-pager 2>/dev/null; } | grep -F "$(basename $d)" | grep -oE 'probe .*failed with error -[0-9]+' | tail -n 1)
  [ -n "$bad" ] && drv=failed:${bad##* }; fi
 for c in $d/drm/card*/card*-*/status; do [ -e $c ] || continue; n=$((n+1)); [ "$(cat $c)" = connected ] && on=$((on+1)); done
 echo "CARD $(cat $d/vendor) $drv $n $on";; esac; done"""
WINDOWS = ("Get-CimInstance Win32_VideoController | ForEach-Object { 'CARD|' + $_.PNPDeviceID + '|' + $_.ConfigManagerErrorCode + '|' + "
           "[int]$_.CurrentHorizontalResolution + '|' + $_.Name }")
REAL = {"0x10de": "NVIDIA", "0x1002": "AMD", "0x8086": "Intel"}


def look_inside(dom):
    """What the VM itself says about its real graphics cards: [(level, text)]. Empty when it cannot be asked."""
    agent = guest.Agent(dom)
    found = agent.system()
    if not found:
        return []
    if found[0] == "linux":
        return explain_linux(agent.run("/bin/sh", "-c", LINUX, wait=10)[1], "ubuntu" in found[1].lower())
    return explain_windows(agent.run(r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe", "-NoProfile", "-Command", WINDOWS, wait=25)[1])


# Whether somebody could see a program on the VM's screen. loginctl knows what GNOME and KDE tell it: who is at the screen, and whether it is locked. DARK is each monitor that is turned off now
SEEN_LINUX = """s=$(loginctl show-seat seat0 -p ActiveSession --value); [ -n "$s" ] && loginctl show-session "$s" -p Class -p LockedHint
for c in /sys/class/drm/card*-*; do [ "$(cat $c/status 2>/dev/null)" = connected ] || continue; [ "$(cat $c/dpms)" = On ] && echo LIT || echo DARK; done"""
# LogonUI draws Windows' lock screen and its sign-in, and runs only as long as one of them shows
SEEN_WINDOWS = "if (Get-Process LogonUI -ErrorAction SilentlyContinue) { 'LockedHint=yes' } else { 'LockedHint=no' }"


def unseen(dom):
    """Why nobody can see a program on this VM's screen now: "locked", "nobody", when nobody is signed in, or "dark". "" when it can be seen, and None when the VM can't tell. Asks the VM, so not for
    the window's own thread."""
    agent = guest.Agent(dom)
    found = agent.system()
    if not found:
        return None
    if found[0] == "linux":
        return read_unseen(agent.run("/bin/sh", "-c", SEEN_LINUX, wait=8)[1])
    return read_unseen(agent.run(r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe", "-NoProfile", "-Command", SEEN_WINDOWS, wait=15)[1])


def read_unseen(text):
    """What the lines of SEEN_LINUX or SEEN_WINDOWS mean, see unseen()."""
    lines = text.split()
    if "Class=greeter" in lines:
        return "nobody"
    if "LockedHint=yes" in lines:
        return "locked"
    if "DARK" in lines and "LIT" not in lines:      # with one that is lit, the others may be dark because the person wants that
        return "dark"
    return "" if "LockedHint=no" in lines else None


def explain_linux(text, ubuntu=True):
    """What a Linux VM says about its graphics cards, as [(level, sentence)] with what to do. text: the lines of the check that ran inside it."""
    out, cards = [], [x.split()[1:] for x in text.splitlines() if x.startswith("CARD ") and len(x.split()) == 5]
    real = [c for c in cards if c[0] in REAL]
    if cards and not real:
        return [("bad", "The VM does not see a graphics card of its own. Shut it down fully and start it again.")]
    for vendor, driver, ports, connected in real:
        name = REAL[vendor]
        if driver == "none":
            how = " In the VM, open a terminal and run: sudo ubuntu-drivers install. Then restart the VM." if ubuntu and vendor == "0x10de" else ""
            out.append(("bad", f"The {name} card has no driver in the VM, so it shows nothing.{how}"))
        elif driver.startswith("failed:"):
            # Seen with a Radeon RX 6800 XT that had been in another VM just before: amdgpu gave up with -62. "No driver" was wrong there, and installing one would not have helped. A reset or another
            # start is not offered as the way out, because that very likely crashed the whole computer, see card_reset.CRASH. Both stay possible, after a question
            out.append(("bad", f"The {name} card has a driver in the VM, but the driver {GAVE_UP} (error {driver[7:]}). {card_reset.CRASH} Don't restart this VM either, because that resets the card, too. "
                               f"{card_reset.safe_way()}"))
        elif driver == "vfio-pci":
            out.append(("note", f"The {name} card is kept free in the VM, for a VM that runs inside it. So it shows nothing of its own. "
                                "That is not a fault. To use it for this VM's own desktop, undo the passthrough inside this VM and restart it."))
        elif driver == "nouveau":
            how = (" In the VM, open a terminal and run: sudo ubuntu-drivers install. Then restart the VM." if ubuntu else
                   " Install NVIDIA's driver in the VM, then restart it.")
            none = " No monitor is connected to it either. Plug one in, or a dummy plug." if ports != "0" and connected == "0" else ""
            out.append(("caution", f"The {name} card runs in the VM with the basic driver nouveau, not with NVIDIA's own. It is slower, and the card's picture may not come.{how}{none}"))
        elif ports != "0" and connected == "0":
            out.append(("bad", f"The {name} card works in the VM, but no monitor is connected to it. Plug one in, or a dummy plug."))
        elif connected != "0":
            out.append(("good", f"The {name} card works in the VM and has a monitor."))
    return out


def failures(found):
    """{maker: error} of the cards whose driver in the VM could not start them. found: what look_inside() says."""
    return {m[1]: m[2] for _level, text in found if (m := re.match(rf"The (\w+) card .*?{GAVE_UP} \(error (-?\d+)\)", text))}


def held_back(found):
    """The sentence for a VM that keeps its card free for a VM inside it, or "". found: what look_inside() says. The card's picture can't come then, so nobody should wait for it or look for a
    fault. A VM with another card that works, or that has a real fault, is not meant: those come first."""
    return found[0][1] if found and all(level == "note" for level, _text in found) else ""


def explain_windows(text):
    """The same for Windows. It uses the problem codes of the Device Manager."""
    out = []
    for line in text.splitlines():
        part = line.strip().split("|")
        if part[0] != "CARD" or len(part) != 5:
            continue
        _, where, code, width, name = part
        if not re.search(r"VEN_(10DE|1002|8086)", where, re.I):
            continue
        if code == "28" or "basic display" in name.lower():
            out.append(("bad", "The graphics card has no driver in the VM. Install the driver of its maker in Windows."))
        elif code == "43":
            out.append(("bad", f"Windows stopped {name} with code 43. Install the newest driver of its maker, then shut the VM down fully and start it again."))
        elif code not in ("0", ""):
            out.append(("bad", f"Windows reports problem {code} for {name}. Look at it in Device Manager."))
        elif width == "0":
            out.append(("bad", f"{name} works in the VM, but shows no picture. Plug in a monitor or a dummy plug."))
        else:
            out.append(("good", f"{name} works in the VM and shows a picture."))
    return out


# ------------------------------------------------------------------- the page

WHAT = {ON: "On", SOUND: "Off, but keep SPICE for sound", OFF: "Off completely"}


def version_in_log(text):
    """The version of a Linux helper, from what it writes when it starts, or None if that says nothing. Helpers before 2.6.4 left the number out,
    so () stands for "an old one". The last start counts, because the text can still hold an older helper's."""
    starts = re.findall(r"Helper ([0-9.]+ )?started on Linux", text)
    return None if not starts else tuple(int(n) for n in starts[-1].split(".")) if starts[-1] else ()


def dotted(version):
    """(2, 6, 4) as people write it."""
    return ".".join(map(str, version))


class VirtualScreenPages:
    """The page with every way to see a VM, and the changes to its virtual screen."""
    def virtual_state(self, uri, uuid):
        """(state now, state at the next start, server's name)"""
        h = self.hosts[uri]
        saved, dom = h.xml(uuid), h.dom(uuid)
        live = ET.fromstring(dom.XMLDesc(0)) if dom.isActive() else saved
        return state(live), state(saved), server(saved) or server(live) or "SPICE"

    def screen_facts(self, uri, uuid):
        """What decides which picture of a VM shows, for the debug report. Returns a function that finishes the text off the UI thread."""
        desk, plan, v = self.desks.get(f"{uri}|{uuid}"), (self.gpu_plans().get(uuid) or {}) if uri == gpu.URI else {}, self.vm(uri, uuid)
        cards, window, h = self.vm_gpus(uri, uuid), plan.get("window") or {}, self.hosts[uri]
        out = [f"VM: {v['name']}, {core.shown(v['state'])}", "Its own graphics card: " + (", ".join(f"{d.name} at {d.addr}" for d in cards) or "none"),
               "Card's picture set up here: " + (f"yes, up to {window.get('size', '?')}, last helper that virtual-virtman put in: {dotted(plan.get('helper_version', ())) or 'none or version unknown'}"
                                                  if window else "no, so SPICE or VNC shows instead"),
               f"Size of the screens: {self.cfg.get('scaling')}",
               f"Card has shown a picture here before: {'yes' if self.card_seen(uuid) else 'no'}"]
        # Both are shown, because they differ when a helper came from the disc or from All Shot. Only the second one is what really runs.
        if uuid in self.helpers_now:
            out.append(f"The helper itself says: version {dotted(self.helpers_now[uuid]) or '2.6.3 or older'}")
        if desk:
            out += [f"View open now: {desk.kind}, chosen by {'you' if desk.picked else 'virtual-virtman'}",
                    f"Card answers: {'yes' if desk.card_on else 'no'}. VM draws on the virtual screen: {'yes' if desk.draws_virtual else 'not seen'}"]
            view = self.panes.get(f"gpuview|{uri}|{uuid}")
            if desk.why or desk.inside_vm or desk.held:
                out.append(f"Reason: {desk.inside_vm or desk.held or desk.why}")
            if view and hasattr(view.pane, "memory"):
                out.append(f"Drawn by: {view.pane.memory.adapter() or 'nothing yet'}. Note on the picture: {view.pane.text.get_text() or 'none'}")

        def rest():
            now, then, name = self.virtual_state(uri, uuid)
            out.append(f"Virtual screen ({name}): {WHAT[now]}. At the next start: {WHAT[then]}")
            dom = h.dom(uuid)
            if dom.isActive():
                try:
                    agent = guest.Agent(dom)
                    found = agent.system()
                    out.append(f"System in the VM: {found[1]}" if found else "The VM has no guest agent that answers, so it can't be asked about its card.")
                    out.extend(text for _level, text in look_inside(dom)) if found else None
                    if found and found[0] == "linux":
                        out.append("Seen in the VM (vendor, driver, connectors, monitors):\n" + agent.run("/bin/sh", "-c", LINUX, wait=10)[1])
                except (core.libvirt.libvirtError, gpu.GpuError, KeyError, ValueError) as e:
                    out.append(f"The VM could not be asked: {e}")
            return "\n".join(out)
        return rest

    def card_seen(self, uuid):
        return uuid in self.cfg.get("cards_seen", [])

    def page_virtual(self, uri, uuid):
        """All ways to see the VM, the same for every VM, and the choice for the virtual screen."""
        now, then, name = self.virtual_state(uri, uuid)
        h, v, cards = self.hosts[uri], self.vm(uri, uuid), self.vm_gpus(uri, uuid)
        on = v["state"] != "shut off"
        p = Page(f"Screens of {v['name']}", "Every way to see this VM. virtual-virtman opens the fastest one that works: Direct Access to the graphics card, or QEMU Screen for a VM without a card of its own, then RDP, then SPICE, then VNC.")
        root = h.xml(uuid)
        self.screen_lines(p, uri, uuid, root, then, cards)
        if any(k.upper() in lacks(root) for k in SERVERS):
            p.add_row(label("SPICE and VNC can both be on beside Direct Access and RDP, and you switch between them at any time. This adds " + " and ".join(filter(None, (", ".join(lacks(root)[:-1]), lacks(root)[-1]))) + "."))
            p.add_row(row(button("Turn on SPICE and VNC together…", lambda: self.turn_on_all(uri, uuid), "suggested-action")))
        elif cards and then == ON:
            p.add_row(label(two_monitors(root)))
        p.heading("Virtual screen")
        p.add_row(label("The emulated screen that every VM can have without a graphics card. When it is on, a VM with a real card may put its "
                        "desktop on the emulated screen and leave the card dark. QEMU Screen and SPICE show this screen, and VNC until the VM sends its main one."))
        rows = [(ON, WHAT[ON], "The VM shows here from the moment it starts, also before its system runs.", not cards)]
        if "SPICE" in name:
            rows.append((SOUND, WHAT[SOUND], "The VM sees only its real card. Its sound still plays here, copy and paste works and USB devices can be lent.", bool(cards)))
        rows.append((OFF, WHAT[OFF], "Nothing of it is left. " + ("Sound then needs the monitor on the card, or a USB headset that belongs to the VM. Copy and paste and lending USB devices stop."
                                                               if "SPICE" in name else "The VM sees only its real card."), bool(cards) and "SPICE" not in name))
        choice = p.add_row(Options(rows, then if then in [r[0] for r in rows] else OFF))
        if now != then:
            p.add_row(label(f"!  The VM still runs with: {WHAT[now]}. The change takes effect when it starts the next time.", "caution"))
            p.add_row(row(button("Shut it down and start it again", lambda: self.start_afresh(uri, uuid), "suggested-action")))

        def save():
            want = choice.get()
            if want != ON and then == ON and not self.ask(f"Turn off the virtual screen of {v['name']}?", self.without_screen(uri, uuid, cards), "Turn off"):
                return
            before = ((self.gpu_plans().get(uuid) or {}).get("saved") or {}).get("video", ()) if uri == gpu.URI else ()

            def saved(_r):
                if self.hosts[uri].dom(uuid).isActive() and self.ask(
                        f"Restart {v['name']} now?", "The change takes effect when the VM starts the next time. It is shut down and started again. "
                        "Save your work in it first.", "Restart it"):
                    self.start_afresh(uri, uuid)
                else:
                    self.go(f"virtual|{uri}|{uuid}")
            self.approve_settings(uri, uuid, "Virtual screen", lambda r: change(r, want, before), saved)
        p.add_row(row(button("Save", save, "suggested-action")))
        if cards and uri == gpu.URI:
            p.heading("The card's own monitor stays dark")
            for d in cards:
                if bad := card_reset.failed(self.cfg["cards_failed"], d.addr):
                    p.add_row(label(f"!  The driver in {bad['vm']} could not start {d.name} (error {bad['error']}). {card_reset.CRASH} {card_reset.safe_way()}", "caution"))
            p.add_row(label("A card can keep a bad state after its VM was off. Shut the VM down, reset the card, and start the VM again. The reset covers the card's connection to this "
                            "computer, so it may save you from powering the computer off. It does not start while the VM is on."))
            for d in cards:
                p.add_row(row(button(f"Reset {d.name}…", lambda d=d: self.reset_card(uri, uuid, d))))
        p.heading("What works without SPICE")
        p.add_row(label("Keyboard, mouse and the size of the picture don't need it. In the card's picture, virtual-virtman's own helper does that.\n"
                        "Sound works through PipeWire or JACK, which you choose on the page Hardware, at the sound card. Copy and paste and lending USB devices still need SPICE."))
        if on and not cards:
            p.add_row(label("This VM has no graphics card of its own. With the virtual screen off you could reach it only with RDP or a text console.", "caution"))
        return p

    def screen_lines(self, p, uri, uuid, root, then, cards):
        """One framed line for each kind of screen: what it is now, and buttons to open it and to turn it on or off."""
        at = f"{uri}|{uuid}"
        there = {g.get("type") for g in root.findall("devices/graphics")} if then != OFF else set()
        plan, saved, port = (self.gpu_plans().get(uuid) or {}) if uri == gpu.URI else {}, self.cfg.get("rdp", {}).get(uuid) or {}, vnc_port(root)
        if not port and self.hosts[uri].local:  # an automatic one is only known while the VM runs
            port = next((p for kind, _i, _h, p in core._try(lambda: self.hosts[uri].graphics(uuid), []) if kind == "vnc" and p > 0), 0)
        box = Lines()

        def line(name, text, *acts):
            b = Gtk.Box(spacing=12)
            words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            words.pack_start(label(name), False, False, 0)
            words.pack_start(label(text, "dim-label"), False, False, 0)
            b.pack_start(words, True, True, 0)
            for w in reversed(acts):
                w.set_valign(Gtk.Align.CENTER)
                b.pack_end(w, False, False, 0)
            box.line(b)
        look = lambda k: button("Open", lambda: self.go(f"view|{at}|{k}"))
        ready = bool(plan.get("window"))
        # every VM shows the same lines, also one that can't use all of them yet
        line("Direct Access", "Set up. The fastest, without loss." if ready else "Not set up yet, so it shows only on the card's own monitor." if cards else
             "Shows the picture of a graphics card that the VM owns. This VM has none yet.",
             *([look("gpu")] if ready else []), button("Set up…", lambda: self.go(f"picture|{at}")))
        smooth, can = qemu_line.has_line(root), self.hosts[uri].local
        line(NAMES[STRAIGHT], no_picture(cards) if then != ON else "The virtual screen straight from QEMU, from the moment the VM starts. It needs nothing in the VM. " +
             ("Smooth, over QEMU's own line." if smooth else "It comes as single pictures, a few each second." + ("" if can else " The smooth way works only on the computer that the VM runs on.")),
             *([look(STRAIGHT)] if then == ON else []), *([button(ADD_SCREEN, lambda: self.turn_line(uri, uuid, True))] if then != ON else
                                                          [button("Single pictures only…" if smooth else "Make it smooth…", lambda: self.turn_line(uri, uuid, not smooth))] if can else []))
        line("RDP", "The VM's main screen. " + (("Signs in by itself when it answers." if saved.get("remember") else "Opens after you type the password.") if saved else
             "Comes from the system in the VM, so it works once that has started."), look("rdp"), button("Turn on in the VM…", lambda: self.rdp_inside(uri, uuid)),
             *([button("Turn off in the VM…", lambda: self.rdp_inside(uri, uuid, False))] if saved else []))
        door = self.main_door(uri, uuid) if "vnc" in there else None
        for kind in SERVERS:
            on = kind in there
            what = ("Also carries sound, copy and paste, and lent USB devices." if kind == "spice" else
                    (f"The VM's main screen once its system runs, the virtual screen until then. Any VNC viewer on this computer can open them: the main one at 127.0.0.1::{door.port}, the virtual one at 127.0.0.1::{port}."
                     if door and port else "The virtual screen." + (f" Any VNC viewer on this computer can open it at 127.0.0.1::{port}." if port else ""))) if on else "Off."
            line(kind.upper(), what, *([look(kind)] if on else []),
                 button("Turn off…" if on else "Turn on…", lambda k=kind, on=on: self.turn_server(uri, uuid, k, not on, cards)))
        p.add_row(box)

    def note_cards(self, uri, uuid, found):
        """Remember which cards a VM's driver could not start, until this computer is started again: the next VM that gets such a card can crash everything. found: what look_inside() says. It names only
        the maker, so with two cards of one maker in the VM both are noted. A card that works again is forgotten."""
        bad, cards, known = failures(found), self.vm_gpus(uri, uuid), self.cfg["cards_failed"]
        maker = {d.addr: REAL.get("0x" + d.vendor.removeprefix("0x")) for d in cards}
        well = {REAL[v] for v in REAL if any(text.startswith(f"The {REAL[v]} card works") for _level, text in found)} - set(bad)
        new = {a: n for a, n in known.items() if maker.get(a) not in well}
        for name, error in bad.items():
            new = card_reset.note_failed(new, [a for a, m in maker.items() if m == name], self.vm(uri, uuid)["name"], error)
        if new != known:
            log.info("Cards that a VM's driver could not start: %s", new or "none any more")
            self.cfg["cards_failed"] = new
            self.save()

    card_agreed = ""                # the VM whose start the person wants in spite of its card. For the next start only

    def card_may_start(self, uri, uuid, name):
        """Before a VM starts: whether it may take a card that a driver could not start, in this VM or in another one. Nothing is refused. The person is told what can happen, and decides."""
        agreed, self.card_agreed = self.card_agreed == uuid, ""
        left = {a.rpartition(".")[0] for a in self.leave_out.get(uuid, ())}
        bad = [(d, n) for d in self.vm_gpus(uri, uuid) if d.addr.rpartition(".")[0] not in left and (n := card_reset.failed(self.cfg["cards_failed"], d.addr))]
        if agreed or not bad:
            return True
        said = self.ask(f"Start {name} with a card that failed?", "\n\n".join([*(f"The driver in {n['vm']} could not start {d.name} (error {n['error']})." for d, n in bad), card_reset.CRASH,
                                                                                card_reset.safe_way()]), "Start it anyway", danger=True, other="Start without the card this time")
        log.info("%s has a card that failed before. The person chose: %s", name, {True: "start anyway", "other": "start without it"}.get(said, "not now"))
        if said == "other":
            self.leave_out = {**self.leave_out, uuid: sorted({*self.leave_out.get(uuid, ()), *(d.addr for d, _n in bad)})}
        return bool(said)

    def reset_card(self, uri, uuid, card):
        """Reset a card whose VM is off, after asking."""
        on = self.vm(uri, uuid)["state"] not in ("shut off", "crashed", "no state")
        why = "The VM is on. Shut it down first." if on else card_reset.refuse(card.addr)
        if why:
            self.message("The card can't be reset now", why)
        elif (bad := card_reset.failed(self.cfg["cards_failed"], card.addr)) and not self.ask(
                f"Reset {card.name} although it failed?", f"The driver in {bad['vm']} could not start it (error {bad['error']}).\n\n{card_reset.CRASH}\n\n{card_reset.safe_way()}", "Reset it anyway", danger=True):
            return
        elif bad or self.ask(f"Reset {card.name}?", "virtual-virtman first checks that the card still answers, which can take a minute. Then it resets the card with its sound function. "
                      "Nothing on a disk changes. Save your work here first, because a card that is stuck can still make a computer hang.", "Reset the card"):
            self.root_steps("Resetting the card", [(["card-reset", card.addr], None)],
                            lambda _out: self.message("The card was reset", f"Now start {self.vm(uri, uuid)['name']} and look at the card's monitor. If it is still dark, make a debug report "
                                                      "while the VM runs, before you power the computer off.", Gtk.MessageType.INFO))

    def turn_server(self, uri, uuid, kind, on, cards, back=""):
        """SPICE or VNC on its own. Without the last of them nothing would show the emulated screen, so it goes, too."""
        h, v = self.hosts[uri], self.vm(uri, uuid)
        root = h.xml(uuid)
        others = [g for g in root.findall("devices/graphics") if g.get("type") in (*SERVERS, qemu_line.GRAPHICS) and g.get("type") != kind]
        if not on and not others and not self.ask(f"Turn off {NAMES[kind]} of {v['name']}?", self.without_screen(uri, uuid, cards), "Turn off"):
            return
        port = h.new_port(uuid) if on and kind == "vnc" else 0
        self.approve_settings(uri, uuid, f"{NAMES[kind]} {'on' if on else 'off'}", lambda r: set_server(r, kind, on, port), lambda _r: self.screens_saved(uri, uuid, back))

    def turn_line(self, uri, uuid, on, back=""):
        """QEMU's own line for the virtual screen. Off is remembered, because the next start would add it again."""
        root = self.hosts[uri].xml(uuid)
        if on and qemu_line.draws_3d(root) and not self.ask("Turn it on with 3D acceleration?", "The virtual screen of this VM is drawn by a graphics card of this computer. QEMU may then refuse to start "
                                                              "the VM with this line. If that happens, turn it off here again.", "Turn it on"):
            return

        def saved(_r):
            self.cfg["no_line"] = [u for u in self.cfg["no_line"] if u != uuid] + ([] if on else [uuid])
            self.save()
            self.screens_saved(uri, uuid, back)
        self.approve_settings(uri, uuid, NAMES[STRAIGHT], lambda r: set_server(r, STRAIGHT, on), saved)

    def turn_on_all(self, uri, uuid, back=""):
        h = self.hosts[uri]
        port = vnc_port(h.xml(uuid)) or h.new_port(uuid)       # one that was chosen stays
        self.approve_settings(uri, uuid, "SPICE and VNC", lambda r: every_screen(r, port), lambda _r: self.screens_saved(uri, uuid, back))

    def page_server_off(self, uri, uuid, kind, saved, other):
        """A display of the virtual screen was chosen, but this running VM does not have it. For one that is off, see Screens.dark_screen(). saved: it comes on at the next start. other: the other one is on."""
        h, v, cards, name = self.hosts[uri], self.vm(uri, uuid), self.vm_gpus(uri, uuid), NAMES[kind]
        root, back = h.xml(uuid), f"view|{uri}|{uuid}|{kind}"
        if saved:
            p = Page(f"{name} is on from the next start", f"{v['name']} still runs without it. Shut the VM down and start it again, and its {name} screen opens here.")
            p.add_row(row(button("Shut it down and start it again…", lambda: self.screens_saved(uri, uuid, back), "suggested-action")))
        else:
            after = f"You see every change before it is saved, and {name} is there when the VM starts the next time."
            if kind == STRAIGHT:                # it can't be turned off by itself: without it there is no virtual screen, and so nothing that QEMU could show
                p = Page("QEMU has no picture of this VM", f"{no_picture(cards)} Add a virtual screen, and QEMU draws that one. {after}")
            else:
                p = Page(f"{name} is turned off for this VM", f"Turn it on here. {after}")
            one = button(ADD_SCREEN if kind == STRAIGHT else f"Turn on {name}…", lambda: self.turn_server(uri, uuid, kind, True, cards, back), "suggested-action")
            both = kind in SERVERS and all(k.upper() in lacks(root) for k in SERVERS)
            p.add_row(row(one, *([button("Turn on SPICE and VNC together…", lambda: self.turn_on_all(uri, uuid, back))] if both else [])))
            if cards and state(root) != ON:
                p.add_row(label(two_monitors(root)))
        if not other and not cards:
            p.add_row(label("Nothing else shows this VM's screen now. What it writes while it starts is below, and a terminal may work too."))
            p.add_row(self.boot_screen(uri, uuid).take_keys(), True)
        return p

    def screens_saved(self, uri, uuid, back=""):
        """After a change: offer the restart that it needs, or go back to the page."""
        if self.hosts[uri].dom(uuid).isActive() and self.ask(f"Restart {self.vm(uri, uuid)['name']} now?", "The change takes effect when the VM starts the next time. "
                                                             "It is shut down and started again. Save your work in it first.", "Restart it"):
            self.start_afresh(uri, uuid)
        else:
            self.go(back or f"virtual|{uri}|{uuid}")

    def rdp_inside(self, uri, uuid, on=True):
        """Turn Remote Desktop on or off in the VM's system, after asking."""
        h, name = self.hosts[uri], self.vm(uri, uuid)["name"]
        if not h.local or not h.dom(uuid).isActive():
            self.message(f"{name} is not running", "Remote Desktop is a part of the system in the VM, so the VM has to run to change it.")
            return

        def turned(_r):
            if not on or not self.desk_of(uri, uuid).rdp:       # with a login of its own it opens now, and there is nothing left to do
                self.message("Remote Desktop is on" if on else "Remote Desktop is off", "Now sign in with it here." if on else "", Gtk.MessageType.INFO)
            self.go(f"view|{uri}|{uuid}|rdp" if on else f"virtual|{uri}|{uuid}")

        def ask(found):
            system, users = found
            if not on:
                if self.ask(f"Turn off Remote Desktop in {name}?", "virtual-virtman then no longer opens it by itself. The kept password is removed.", "Turn off"):
                    self.cfg.get("rdp", {}).pop(uuid, None)
                    self.save()
                    self.bg(lambda: (keep_secret.forget(uuid), rdp_inside.turn(h.dom(uuid), False)), turned, "Turning off Remote Desktop")
                return
            user, password = "virtmenu", ""
            if system == "windows":
                if not self.ask(f"Turn on Remote Desktop in {name}?", "virtual-virtman does this in Windows:\n\n1. Turns on Remote Desktop.\n2. Lets only this computer reach it through "
                                f"the VM's firewall.\n\nYou sign in with your Windows account{', such as ' + users[0] if users else ''}, and it needs a password. Windows moves your desktop with its "
                                "task bar to this one screen, and the VM's own screens lock while you use it.", "Turn on"):
                    return
                user = users[0] if users else ""
            else:
                if not self.ask(f"Turn on Remote Desktop in {name}?", "virtual-virtman does this in the VM:\n\n1. Turns on GNOME's desktop sharing for whoever is signed in on the VM's own screen. "
                                f"It shows the main screen.\n2. Gives it a long password of its own, which {HOST}'s keyring here keeps for you.\n\nIt works while somebody is signed in there "
                                "and the screen isn't locked.", "Turn on"):
                    return
                password = secrets.token_urlsafe(24)
            was = self.cfg.setdefault("rdp", {}).get(uuid) or {}

            def work():
                ips = h.addresses(uuid)
                at = rdp_inside.turn(h.dom(uuid), True, ips, user, password)
                return bool(password) and keep_secret.keep(uuid, name, password), at

            def done(result):
                kept_, (address, port) = result
                self.cfg["rdp"][uuid] = dict(host=address, port=port, user=user, domain=was.get("domain", ""), trust=True, remember=kept_)
                self.save()
                node, desk = f"rdpview|{uri}|{uuid}", self.desk_of(uri, uuid)
                if node in self.panes:          # it still has the old login
                    self.panes[node].shut()
                desk.trying_rdp, desk.rdp = None, (self.cfg["rdp"][uuid], password) if password else None      # opens it now, also when the keyring took nothing
                turned(None)
            self.bg(work, done, "Turning on Remote Desktop")
        self.bg(lambda: rdp_inside.inside(h.dom(uuid)), ask)

    # -- VNC for the VMs that are there already ----------------------------

    def without_vnc(self, uri):
        """The VMs that could have a VNC screen, but don't. Runs in the background."""
        h = self.hosts[uri]
        out = []
        for v in core.listed(self.data, uri):
            root = h.xml(v["uuid"])
            if state(root) == ON and not any(g.get("type") == "vnc" for g in root.findall("devices/graphics")):
                out.append(v["uuid"])
        return out

    def add_vnc(self, uri, uuids):
        """Ask about every VM, in the order of the list."""
        h = self.hosts[uri]

        def work():
            taken, out = [], []
            for uuid in uuids:
                old = h.xml(uuid)
                taken.append(h.new_port(uuid, taken))
                new = core.set_vnc(copy.deepcopy(old), taken[-1])
                out.append(compare.Change(f"{old.findtext('name')}: a VNC screen", *(pretty(ET.tostring(x, encoding="unicode")) for x in (old, new)), compare.check_xml,
                                          "xml", "The VM's definition in libvirt.", f"vnc:{uuid}"))
            return out

        def ask(changes):
            if not compare.review_each(self, "Add VNC screens?", "Each VM gets its VNC screen when it starts the next time.", changes):
                return
            chosen = [c.text for c in changes if not c.skipped]
            self.do("Adding VNC", lambda: [h.define(x) for x in chosen], "reload")
        self.bg(work, ask, "Reading the settings")

    def without_screen(self, uri, uuid, cards):
        """What it means to turn the virtual screen off, in words for the question. It says how the VM can still be seen, because that may be only
        on its own monitor."""
        back = "\n\nYou can turn it on again at any time below the VM's screen, under More, Turn displays on or off. Everything comes back as it was."
        if not cards:
            return "This VM has no graphics card of its own, so it would have no picture at all. You could reach it only with RDP or a text console." + back
        if self.card_seen(uuid):
            return "The VM then uses only its own card. virtual-virtman has already shown a picture from that card." + back
        monitor = "The VM then uses only its own card. virtual-virtman has not seen a picture from that card yet, so make sure that a monitor or a dummy plug is connected to it."
        if not (self.gpu_plans().get(uuid) or {}).get("window"):
            monitor += " The card's picture is not set up in virtual-virtman either, so you would see the VM only on that monitor."
        return monitor + back

    def start_afresh(self, uri, uuid):
        """Off and on again, because a restart from inside keeps the old hardware."""
        def start():
            v = self.vm(uri, uuid)
            if v and self.confirm_hand_over(uri, v, start):
                self.desks[f"{uri}|{uuid}"].forget() if f"{uri}|{uuid}" in self.desks else None
                self.launch(uri, uuid, lambda: self.show_in_grid(uuid) or self.go(f"screen|{uri}|{uuid}"))
        self.when_off(uri, uuid, start, "Shut it down from inside, then start it again.")

    def when_off(self, uri, uuid, then, otherwise):
        """Shut a VM down and go on when it is off."""
        host, name, waited = self.hosts[uri], self.vm(uri, uuid)["name"], [0]

        def go_on():
            then()
            return False

        def look():
            self.bg(lambda: host.dom(uuid).isActive(), seen, failed=lambda _e: seen(True))
            return False

        def seen(on):
            waited[0] += 1
            if not on:
                self.poll()
                GLib.timeout_add(200, patient.keep_on(go_on))
            elif waited[0] >= 180:
                self.message(f"{name} has not shut down.", otherwise)
            else:
                GLib.timeout_add(1000, look)

        def begin(on):
            if on:
                self.bg(lambda: host.power(uuid, "shutdown"), lambda _r: look(), f"Shutting down {name}")
            else:
                then()
        self.bg(lambda: host.dom(uuid).isActive(), begin)

    def note_card_works(self, uuid):
        if not self.card_seen(uuid):
            log.info("The graphics card of %s shows its picture", uuid)
            self.cfg.setdefault("cards_seen", []).append(uuid)
            self.save()
            # Up to now the virtual screen was all there was, so choosing one of its displays didn't mean "rather than the card". Kept, it would hide the main screen at every start. VNC stays: with
            # a card it shows the main screen, too
            for desk in self.desks.values():
                if desk.uuid == uuid and desk.picked in ("spice", STRAIGHT):
                    log.info("%s was chosen for %s before its card showed anything, so Direct Access opens from now on", NAMES[desk.picked], uuid)
                    desk.pick(None)

    # -- the card first, the virtual screen until then ---------------------

    def first_view(self, uri, uuid, desk, cards, ready, on, types):
        """Which view opens when the person has not chosen one."""
        if in_vm.SHOWN_IN:
            return "vnc" if "vnc" in types else types[-1] if types else "vnc"         # VNC is the only server that several windows can show at once without taking it from each other
        screen = types[0] if types else "console"
        if not ready and not cards:
            # Straight from QEMU, when that is smooth or nothing else is there. RDP doesn't take its place: it is no faster, and it can't show the VM's start or a sign-in
            if STRAIGHT in types and (screen == STRAIGHT or self.will_be_smooth(uri, uuid, on)):
                return STRAIGHT
            return "rdp" if on and desk.rdp else screen
        try:
            virtual = self.virtual_state(uri, uuid)[0] == ON
        except core.libvirt.libvirtError:
            virtual = False
        # A card that has shown its picture once will do so again. Until it does, Direct Access shows the VM's start by itself. Before, each start of the VM opened on the virtual screen, which
        # is a second and mostly empty one while the desktop is on the card
        if not on or not virtual or ready and (desk.card_on or self.card_seen(uuid)):
            return "gpu"
        return "rdp" if desk.rdp else screen

    def will_be_smooth(self, uri, uuid, on):
        """Whether the VM's screen comes over QEMU's own line, now or, for a VM that is off, once it is started here."""
        h = self.hosts[uri]
        try:
            return self.has_line(uri, uuid) if on else h.offers_line() and (qemu_line.has_line(h.xml(uuid)) or uuid not in self.cfg["no_line"] and not qemu_line.draws_3d(h.xml(uuid)))
        except core.libvirt.libvirtError:
            return False

    helpers_now = {}                # by VM: the version that its running helper gave itself, see watch_card(). Replaced, never changed

    installs_by_hand = frozenset()  # VMs whose helper is being installed from the disc, so their screens say how. Replaced, never changed
    drivers_by_hand = frozenset()   # the same for the drivers. Nothing tells when those are in, so this text stays until the person hides it

    def helper_in(self, uuid):
        """(version of the helper in this VM, whether it said so itself). Its own word comes first, because virtual-virtman's note only holds what Virt
        Menu put there. A helper from the disc or from All Shot is not in it, and an old one would then never be noticed. () means that nobody knows
        the version, and None that there is no helper as far as we know."""
        if uuid in self.helpers_now:
            return self.helpers_now[uuid], True
        plan = self.gpu_plans().get(uuid) or {}
        return (tuple(plan.get("helper_version", ())) if plan.get("helper") else None), False

    brought = {}                    # by VM: the version of the helper that virtual-virtman would put in. Replaced, never changed

    def helper_brings(self, uri, uuid):
        """The version of the helper that virtual-virtman has for this VM. () when the VM or the file is gone, so that every version counts as new enough."""
        if uuid not in self.brought:            # it reads the whole file of the helper, so once for each VM is enough
            try:
                self.brought = {**self.brought, uuid: guest.our_version(guest.likely_system(self.hosts[uri].dom(uuid)))}
            except (KeyError, OSError, core.HostError, core.libvirt.libvirtError):
                return ()
        return self.brought[uuid]

    def helper_needed(self, uri, uuid):
        """The oldest version that is good enough for this VM. A newer one for something else is no reason to change the helper."""
        return guest.PICTURE_NEEDS[guest.likely_system(self.hosts[uri].dom(uuid))]

    def old_helper(self, uri, uuid):
        """Whether the helper in this VM is too old for the card's picture."""
        have, _sure = self.helper_in(uuid)
        return have is not None and have < self.helper_needed(uri, uuid)

    def helper_words(self, uri, uuid):
        """Which helper the VM has and which one it needs, as a sentence for the screen and for the page of Direct Access."""
        have, sure = self.helper_in(uuid)
        need = dotted(self.helper_needed(uri, uuid))
        if not have:
            return f"The helper in this VM is an old one. It needs {need} or newer." if have is not None else ""
        verb = "runs" if sure else "was given"
        return f"This VM {verb} helper {dotted(have)}" + (f", but it needs {need} or newer." if have < self.helper_needed(uri, uuid) else ", which is new enough.")

    def desk_note(self, uri, uuid, desk, kind, cards, ready):
        """The text below the screen: why SPICE shows although the VM has a card, and what to do."""
        at = f"{uri}|{uuid}"
        half = builder.cut_off(uuid) if uri == gpu.URI else None
        if half and not desk.missing and self.vm(uri, uuid)["state"] in ("running", "paused"):
            # Until this is done, its screen shows a sign-in in text and no desktop. People took that for a finished Ubuntu and installed the desktop themselves
            on = (self.builds.get(uuid) or {}).get("running")
            text = builder.without_desktop(half)
            desk.say(f"This VM is still installing itself. {'Its desktop comes later. ' if text else ''}Leave it on." if on else
                     "This VM is not fully installed." + (" Its desktop can be missing." if text else ""),
                     [("Show how far it is" if on else "Finish the installation", lambda: self.go(f"building|{uuid}"))], first=True)
            return
        if uuid in self.installs_by_hand:
            # The disc was put in just now. This comes before all other texts, because most of them are about what the helper will mend.
            # It stays until the new helper answers, or until the person has read it. Both systems are named, since the VM's settings don't
            # always tell which one is inside.
            def hide():
                """The person knows what to do, or has done it."""
                self.installs_by_hand = self.installs_by_hand - {uuid}
                self.desk_note(uri, uuid, desk, desk.kind, cards, ready)
            # A new Linux VM with a card of its own has its desktop on the card's monitor, and its CD, too. So this button comes first
            here = self.from_here_fits(uri, uuid)
            desk.say((f"The Deskflow CD is in the VM. Press {FROM_HERE}.\nOr do it inside the VM:\n" if here else "The Deskflow CD is in the VM. Now install it there:\n") +
                     "Windows: open the new CD drive whose name begins with VV, run virtmenu-helper and answer Yes." +
                     (" Then press Install, which also brings the drivers and agents of the guest tools." if tools_disc.on_disc() else "") + "\n"
                     "Linux: open a terminal on the CD and run: sudo sh install.sh" +
                     ("\nIf you only see the boot screen here, use the monitor on the VM's graphics card." if cards and not desk.card_on else ""),
                     [*([(FROM_HERE, lambda: self.go(f"fromhere|{at}"))] if here else []), ("Hide this text", hide)], first=True)
            return
        if uuid in self.drivers_by_hand:        # after the helper, whose text goes by itself. With both CDs in, this one follows
            def hide_drivers():
                """The person knows what to do, or has done it."""
                self.drivers_by_hand = self.drivers_by_hand - {uuid}
                self.desk_note(uri, uuid, desk, desk.kind, cards, ready)
            desk.say("The driver CD is in the VM. Now install the drivers there:\nWindows: open the CD drive VIRTMENU, run virtio-win-guest-tools and answer Yes.\n"
                     "Ubuntu: nothing to do, it has these drivers already."
                     + (f"\n{HELPER_DISC} has the same drivers and agents, together with virtual-virtman's helper." if tools_disc.on_disc() else "") +
                     ("\nIf you only see the boot screen here, use the monitor on the VM's graphics card." if cards and not desk.card_on else ""),
                     [("Hide this text", hide_drivers)], first=True)
            return
        try:
            now, then, name = self.virtual_state(uri, uuid)
        except core.libvirt.libvirtError:
            return
        # Add Deskflow and the helper's disc are always below the screen. So the texts here only name them and bring no second button for them.
        plan = self.gpu_plans().get(uuid) or {}
        view = self.panes.get(f"vncview|{at}") if kind == "vnc" else None
        over_vnc = bool(view and getattr(view.pane, "main", False))         # the main screen comes over VNC now, so there is a helper
        off = ("Turn off the virtual screen…", lambda: self.go(f"virtual|{at}"))
        if kind == STRAIGHT and not desk.missing and self.hosts[uri].local and not in_vm.SHOWN_IN and self.vm(uri, uuid)["state"] in ("running", "paused") and not self.has_line(uri, uuid) \
                and uuid not in self.cfg["no_line"]:
            whose = f" This is the virtual screen. The VM also has its own card, {cards[0].name}, which Direct Access shows." if cards else ""
            if self.will_be_smooth(uri, uuid, False):       # a start from here gives every VM the line
                desk.say("The picture comes a few times a second. It is smooth from the next start of the VM." + whose, [("Shut down and start again", lambda: self.start_afresh(uri, uuid))])
            else:                                           # its screen is drawn in 3D by a card of this computer, and turn_line() says what that means
                desk.say("The picture comes a few times a second." + whose, [("Make it smooth…", lambda: self.turn_line(uri, uuid, True, f"view|{at}|{kind}"))])
        elif desk.missing or not self.vm(uri, uuid)["state"] in ("running", "paused") or not cards and not ready:
            desk.say("")
        elif now != then:
            desk.say(f"The virtual screen is {'on' if then == ON else 'off'} from the next start.", [("Shut down and start again", lambda: self.start_afresh(uri, uuid))])
        elif desk.held and not desk.card_on:
            # Before all texts that promise the card's picture or blame the helper: this card was given away on purpose, inside the VM
            desk.say(desk.held, [("Nested Virtualization", lambda: self.go(f"inside|{at}"))])
        elif not desk.card_on and GAVE_UP in desk.inside_vm:
            # The helper can't mend this either. No button here starts or resets anything: the way out is to take the power away, and only a person can do that
            desk.say(desk.inside_vm)
        elif ready and desk.reason == GONE and not desk.card_on and not over_vnc:
            # Every display needs this line: SPICE and QEMU's own screen stay black without the helper, and VNC falls back to the virtual screen, which can be black, too
            desk.say(GONE + ("" if kind not in EVERY_VIRTUAL or now != ON else f" {NAMES[kind]} shows only the VM's virtual screen meanwhile, which can stay black."),
                     [("Shut down and start again", lambda: self.start_afresh(uri, uuid))])
        elif ready and desk.no_helper and not desk.card_on and not plan.get("helper") and not over_vnc:
            # virtual-virtman has never got the helper into this VM, or a setup failed. Without this line, people would wait for a picture that can't come.
            desk.say(f"This is only the VM's boot screen. Its main screen can't come here, because virtual-virtman's helper is not in the VM. Press {ADD_HELPER}, "
                     f"or {HELPER_DISC} to install it yourself. {desk.inside_vm}".strip())
        elif kind == "vnc" and self.sends_main(uri, uuid):
            if over_vnc:
                desk.say("")
            else:
                desk.say(f"This is the virtual screen. The VM's main screen takes its place as soon as the VM sends it. {desk.vnc_why}".strip() if now == ON else "")
        elif kind in EVERY_VIRTUAL and not ready:
            desk.say(f"This is the virtual screen. The VM has its own card, {cards[0].name}. Press {ADD_HELPER} to see its picture here.",
                     [off] if now == ON else [])
        elif kind == "gpu" and not ready:
            desk.say("")
        elif ready and not desk.card_on and not desk.draws_virtual and self.old_helper(uri, uuid):
            desk.say(f"The helper in this VM is older than this virtual-virtman, and the card's picture may need the new one, above all with NVIDIA's driver. Press {ADD_HELPER} to renew it.",
                     [("Show SPICE or VNC meanwhile", lambda: self.pick_view(desk, None))] if kind == "gpu" and now == ON else [])
        elif kind == "gpu" and ready and desk.card_on and self.old_helper(uri, uuid):
            # The picture comes, so nothing looks broken. But helpers before 2.4.0 can lose track of where a screen stands on the VM's
            # desktop, and then the mouse lands further off the further it moves. People can't know that the helper is the reason, so say it.
            # The disc is named, too, because Add Deskflow needs a disk that can be read from here, and an encrypted one can't.
            desk.say(f"{self.helper_words(uri, uuid)} Press {ADD_HELPER} to renew it, or {HELPER_DISC} to do it yourself. "
                     "Until then the mouse can land beside the pointer, or a screen can be missing.")
        elif desk.no_helper and desk.silent and not desk.card_on:
            # Without the helper nothing can change over, and the boot screen would stay without a reason that people can see.
            desk.say(" ".join(filter(None, ("The picture of the VM's graphics card does not come, because virtual-virtman's helper does not answer in this VM. This screen can stay at "
                                            "the boot screen, although the VM is up.", desk.inside_vm, f"{ADD_HELPER} puts it in again, which usually helps."))))
        elif kind == "gpu" and not desk.card_on and not desk.draws_virtual and now == ON and desk.picked:
            desk.say(f"You chose Direct Access, and it stays chosen. {desk.inside_vm or desk.why}".strip(), [("Show SPICE or VNC meanwhile", lambda: self.pick_view(desk, None))])
        elif kind in ("spice", STRAIGHT) and desk.picked and desk.card_on and desk.beside_loan:
            desk.say(f"You chose {NAMES[kind]}. The VM's monitor shows something else now, such as this computer's desktop, so this is a second screen of the VM beside it. "
                     "Its taskbar or panel can be on the other one.", [("Show the main screen", lambda: self.pick_view(desk, "gpu"))])
        elif kind in ("spice", STRAIGHT) and desk.picked and desk.card_on and desk.repeats:
            desk.say(f"You chose {NAMES[kind]}. It shows the virtual screen, which repeats the picture of the graphics card in the same size.", [("Show the main screen", lambda: self.pick_view(desk, "gpu"))])
        elif kind in ("spice", STRAIGHT) and desk.picked and desk.card_on and desk.refused:
            # Windows can refuse to duplicate a picture from one graphics card to another. From 2.13.0 on, the helper then draws it there itself, and from 2.23.0 on also when the card has several monitors.
            old = (self.helper_in(uuid)[0] or ()) < DRAWS and guest.likely_system(self.hosts[uri].dom(uuid)) == "windows"
            desk.say(f"{NAMES[kind]} shows the VM's virtual screen, and that has no picture: the desktop is on the graphics card, and Windows does not repeat it here. "
                     f"Press {ADD_HELPER} to renew the helper in the VM. The new one draws the picture here itself." if old else
                     f"{NAMES[kind]} shows the VM's virtual screen, and that may stay black: the desktop is on the graphics card, and the VM could not repeat it here. A debug report has the reason.",
                     [("Show the main screen", lambda: self.pick_view(desk, "gpu"))] + ([off] if now == ON else []))
        elif kind in EVERY_VIRTUAL and desk.picked and desk.card_on:
            desk.say(f"You chose {NAMES[kind]}, which shows only the VM's virtual screen. It can stand still at the boot screen while the desktop is on the graphics card. "
                     "Direct Access shows the main screen.", [("Show the main screen", lambda: self.pick_view(desk, "gpu"))] + ([off] if now == ON else []))
        elif kind in EVERY_VIRTUAL and not desk.picked:
            desk.say(f"This is the virtual screen. The card's picture takes its place as soon as it answers. {desk.inside_vm or desk.why}".strip() + (f" If it never does, press {ADD_HELPER}." if desk.no_helper else ""),
                     [off] if now == ON else [])
        elif kind == "gpu" and ready and now == ON and desk.draws_virtual:
            desk.say("The VM shows its desktop on the virtual screen, not on its card. Turn the virtual screen off, and it uses only the card.", [off])
        elif kind == "gpu" and ready and desk.card_on and desk.main_aside and uuid not in self.cfg.get("keep_main", []):
            # Shown is the card's screen, but the VM keeps its task bar on the simulated one, where nobody looks. Changing that is a setting
            # inside the VM and may be there on purpose, so it is offered and not done.
            def leave():
                """Remember that this VM is meant to be so."""
                self.cfg.setdefault("keep_main", []).append(uuid)
                self.save()
                self.desk_note(uri, uuid, desk, kind, cards, ready)

            def move():
                """The same as in the menu of screens, which asks first."""
                view = self.panes.get(f"gpuview|{at}")
                if view and view.pane:
                    view.make_main(1, view.pane.order()[0])
            desk.say("The VM's own main screen is the simulated one, so its task bar and new windows can be there and not on this screen.",
                     [("Make Screen 1 the main one", move), ("Leave it", leave)])
        elif kind == "gpu" and ready and desk.card_on and desk.extra:
            # The helper takes the virtual screen off the desktop by itself. This is for the cases where it did not: an old helper, a desktop
            # that has no way for it, or a person who switched the screen on again inside the VM. Up to 1.38.0 this was said of every VM whose
            # virtual screen was on, also when its desktop did not use it, and people looked for a second screen that was not there.
            def use(both):
                view = self.panes.get(f"gpuview|{at}")
                if view and view.pane:
                    view.use_virtual(both)
            view = self.panes.get(f"gpuview|{at}")
            can = bool(view and view.pane and view.pane.memory.can_only())
            desk.say("The VM's desktop also uses the virtual screen, as one more screen." + ("" if can else f" Press {ADD_HELPER} to renew the helper, and only the card's screens are used."),
                     [("Use only the card's screens", lambda: use(False))] * can + [("Keep both", lambda: use(True) if can else self.keep_both(uri, uuid, desk, kind, cards, ready))])
        else:
            desk.say("")

    def keep_size(self, uuid, pane):
        """Remember how large the VM's main screen is, for RDP, which has to ask the VM for a size before it sees anything."""
        head = next((h for h in pane.heads if h.index == pane.order()[0]), pane.main)
        s = head.memory.state()             # while the helper shares the memory out anew, there can be nonsense in it
        size, known = [s[1], s[2]] if s and 200 <= min(s[1:3]) and max(s[1:3]) <= 16384 else None, self.cfg.setdefault("screen_sizes", {})
        if size and known.get(uuid) != size:
            known[uuid] = size
            self.save()

    def keep_both(self, uri, uuid, desk, kind, cards, ready):
        """Remember that this VM's desktop shall use the virtual screen, too, for a helper that can't be told."""
        self.cfg.setdefault("both_screens", []).append(uuid)
        self.save()
        self.desk_note(uri, uuid, desk, kind, cards, ready)

    def watch_card(self, uri, uuid, desk):
        """Follow the card's picture while the virtual screen shows, and change over when it is there."""
        node, gpu_node = f"screen|{uri}|{uuid}", f"gpuview|{uri}|{uuid}"
        if desk.watching:
            return
        desk.watching, ticks = True, [0]

        def tick():
            view = self.panes.get(gpu_node)
            pane = view.pane if view else None
            if pane is None or not hasattr(pane, "follow") or desk.kind not in ("gpu", *EVERY_VIRTUAL):
                desk.watching = False
                return False
            ticks[0] += 1
            if desk.kind != "gpu" or not pane.area.get_mapped():
                pane.follow()
            picture = pane.shows_picture()
            virtual = bool(picture and VIRTUAL.search(pane.memory.adapter()))
            why, no_helper = "" if picture else pane.text.get_text(), pane.memory.state() is None
            still = picture and not pane.tidying()              # the helper may be about to take the virtual screen away, and all this with it
            aside, extra = bool(still and pane.main_aside()), bool(still and pane.simulated and not pane.both())
            changed = (virtual, no_helper, aside, extra) != (desk.draws_virtual, desk.no_helper, desk.main_aside, desk.extra) or why != desk.reason
            desk.draws_virtual, desk.no_helper, desk.main_aside, desk.extra, desk.reason = virtual, no_helper, aside, extra, why
            if ticks[0] == 360 and no_helper:           # a minute and a half after the page opened. Systems are up by then
                desk.silent = changed = True
            if picture and not virtual and not desk.card_on:
                desk.card_on = changed = True
                self.note_card_works(uuid)
                if desk.kind != "gpu" and not desk.picked and self.current == node and not self.full:
                    log.info("The card's picture is there. Changing over from the virtual screen.")
                    GLib.idle_add(lambda: self.current == node and self.go(node) and False)
            if no_helper and uuid in self.helpers_now:      # it stopped, perhaps because a new one is being put in
                self.helpers_now = {u: v for u, v in self.helpers_now.items() if u != uuid}
            if not no_helper and ticks[0] % 80 == 12 and self.helpers_now.get(uuid, ()) < (self.helper_brings(uri, uuid) or self.helper_needed(uri, uuid)):
                # after 3 seconds, then every 20 until it is the newest: the helper may be replaced while this page is open. Asking only until it was good enough left the old number
                # in the Debug report after an update
                def told(version, text=pane.memory.log()):
                    # Without the private network it can't be asked, or All Shot is asking right now. Then its log has to do.
                    version = version or version_in_log(text)
                    if version is not None and version != self.helpers_now.get(uuid):
                        log.info("The helper in this VM says that it is %s. Needed: %s", dotted(version) or "2.6.3 or older", dotted(self.helper_needed(uri, uuid)))
                        self.helpers_now = {**self.helpers_now, uuid: version}
                        if version >= self.helper_needed(uri, uuid):
                            self.installs_by_hand = self.installs_by_hand - {uuid}        # the one from the disc has come up, so that is done
                        self.desk_note(uri, uuid, desk, desk.kind, self.vm_gpus(uri, uuid), True)
                self.bg(lambda: guest.answers(self.hosts[uri].dom(uuid)), told, failed=lambda _e: None)
            if not desk.card_on and ticks[0] % 120 == 40:      # after 10 seconds, then every 30
                def got(found):
                    self.note_cards(uri, uuid, found)
                    bad = " ".join(t for level, t in found if level == "bad")
                    held = held_back(found)
                    if (bad, held) != (desk.inside_vm, desk.held):
                        desk.inside_vm, desk.held = bad, held
                        self.desk_note(uri, uuid, desk, desk.kind, self.vm_gpus(uri, uuid), True)
                self.bg(lambda: look_inside(self.hosts[uri].dom(uuid)), got, failed=lambda _e: None)
            desk.why = "The VM still shows its desktop on the virtual screen." if virtual else why
            if changed:
                self.desk_note(uri, uuid, desk, desk.kind, self.vm_gpus(uri, uuid), True)
            if picture and not virtual:
                self.keep_size(uuid, pane)
            if desk.card_on and desk.picked in ("spice", STRAIGHT) and pane.memory.can_only() and not pane.both():
                # SPICE and QEMU Screen show only the virtual screen. The helper lets that repeat the card's picture, and this view stays open until it has said so.
                desk.same_until = desk.same_until or ticks[0] + 60          # 15 seconds: two tries, and the desktop needs a moment
                lent = pane.covered(copied=False)           # then it shall show a part of its own instead
                done = pane.repeated() if not lent else pane.apart() or None
                if done is None and ticks[0] < desk.same_until:
                    return True
                if (desk.repeats, desk.refused) != (bool(done) and not lent, done is False):
                    desk.repeats, desk.refused = bool(done) and not lent, done is False
                    self.desk_note(uri, uuid, desk, desk.kind, self.vm_gpus(uri, uuid), True)
            desk.same_until = None
            if desk.kind == "gpu":
                desk.repeats = desk.refused = False
            if desk.card_on and desk.picked in EVERY_VIRTUAL and desk.kind == desk.picked:
                # It was only opened to find out whether the card shows the desktop. Going on would let the VM copy pictures for nobody.
                desk.watching = False
                desk.known = identify.of_picture(pane, [d.name for d in self.vm_gpus(uri, uuid)])
                view.shut()
                return False
            return True
        GLib.timeout_add(250, patient.keep_on(tick))
