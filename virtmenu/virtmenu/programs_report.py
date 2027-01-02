"""The short report. Move Programs and the page of each VM copy it, so that it can be pasted straight into a chat, see GpuPages.report_buttons().

The whole Debug report has several hundred thousand characters, which is too much to paste. This one has only what is needed most often: which helper runs in each VM and
what its log says, the monitors and where they stand, which window is where, what shows on each VM's monitor, and the newest lines of the log. What identifies the person is taken out in the
same way. Titles of windows are left out, because they hold names of files and web pages, and the programs' names are enough."""
import re
import time

from . import __version__, core, debug, guest, programs, wall

LINES, FAULTS, MOST = 160, 60, 60000            # lines of the log about moving, lines that belong to errors, and characters of the whole report
ABOUT = re.compile(r"(?i)Move Programs|Lending|monitor|windows? (?:was|were|\d)|helper|Deskflow|extension|This window|mouse|pointer|display|picture|screen|chosen for")     # what the log says about moving, and about the displays
STARTS = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d")                                       # the first line of an entry. The lines of a traceback have no time
WINDOWS_LOG = "Get-Content -LiteralPath (Join-Path $env:ProgramFiles 'Virt Menu Helper\\helper.log') -Tail 70"


def log_parts(text):
    """(the newest lines about moving, the newest ones that belong to errors) out of virtual-virtman's log. A traceback stays whole, with the entry that it belongs to."""
    about, faults, bad = [], [], False
    for line in text.splitlines():
        if STARTS.match(line):
            bad = " ERROR " in line or " WARNING " in line or " CRITICAL " in line
            if ABOUT.search(line):
                about.append(line[:600])        # a list of all monitors can be long
        if bad:
            faults.append(line[:600])
    return about[-LINES:], faults[-FAULTS:]


def inside(dom):
    """What a VM says about its graphics card and its screens, and the end of the log that the helper keeps there. Only a guest agent can read it from here."""
    from . import virtual_screen                # not at the top: it needs details.py, which needs gpu_pages.py, which needs this
    agent = guest.Agent(dom)
    system = agent.system()
    if not system:
        return "No guest agent answers in this VM, so its card, its driver and the helper's own log can't be asked for from here."
    # What the VM says about its graphics card, that card's driver and its screens was asked for by hand again and again
    card = debug.part(lambda: "\n".join(text for _level, text in virtual_screen.look_inside(dom)))
    if system[0] == "linux":
        card += "\n" + debug.part(lambda: agent.run("/bin/sh", "-c", virtual_screen.LINUX, wait=10)[1].strip())
    return f"{system[1]}\n{card}\nThe helper's log in the VM:\n{said_in(agent, system)}"


def helper_log(dom):
    """Only the end of the log that the helper keeps in the VM."""
    agent = guest.Agent(dom)
    system = agent.system()
    return said_in(agent, system) if system else "No guest agent answers in this VM, so the helper's own log can't be asked for from here."


def said_in(agent, system):
    """The end of the helper's log, asked for through a guest agent that answers."""
    ask = ("/bin/sh", "-c", "journalctl -b --no-pager -o short -n 70 -u virtmenu-helper 2>&1") if system[0] == "linux" else \
          ("powershell.exe", "-NoProfile", "-Command", WINDOWS_LOG)
    said = agent.run(*ask, wait=10)[1].strip()
    if "journalctl" in said and "not found" in said:        # Fedora's SELinux hides the program from the guest agent, so that it seems to be missing
        said = f"The VM's security doesn't let the guest agent read it ({said}). What the helper said to this computer is in the log below, and in the VM this shows it: journalctl -b -u virtmenu-helper"
    return said or "(empty)"


def windows_now():
    """Which window is where, from the lowest to the topmost, and where GNOME has the monitors."""
    windows, screens = programs.look()
    return "\n".join([*(f"monitor {n}: {w} x {h} at {x}, {y}" for n, (x, y, w, h) in screens.items()),
                      *(f"{w.app}: {'minimized' if w.hidden else '{2} x {3} at {0}, {1}'.format(*w.at)}{', maximized' if w.large else ''}, on {programs.screen_of(w.at, screens) or 'no monitor'}" for w in windows)])


def gather(app, uri):
    """Called on the window's own thread: takes down what only that one may read, and returns the function that does the rest and gives the text. app: the program's window."""
    cfg, lender, shown = app.cfg, app.lender, app.pictures_say()
    guests, found = app.wall_guests(), app.wall_pieces()
    out = [f"virtual-virtman {__version__}, short report, {time.strftime('%F %T')}",
           "Settings: " + ", ".join(f"{k} {cfg[k]!r}" for k in sorted(cfg) if k.startswith("desk_")),
           "Monitors on the page:\n" + "\n".join(wall.offered(found, guests, app.wall_both, cfg["wall"])
                                                     + [f"{m.name}: a monitor of a MeshCentral computer, {m.size[0]} x {m.size[1]}{'' if m.number is not None else ', not connected now'}" for m in (app.far_pieces() if hasattr(app, 'far_pieces') else ())])]
    lent = [f"{(app.vm(uri, u) or {}).get('name', u[:8])}, monitor {n + 1}: {'on' if loan.on else 'ending'}, {loan.shows or 'nothing asked for yet'}, "
            f"{loan.pictures} pictures drawn, {loan.times.screen}{', ended: ' + loan.why if loan.why else ''}" for (u, n), (_what, loan) in list(app.lent.items())] if lender else []
    out.append("Graphics cards for VMs:\n" + ("\n".join(f"{a} {name}, at {(app.vm(uri, u) or {}).get('name', 'no VM') if u else 'no VM'}" for a, (name, u) in app.cards_of_vms().items()) or "none"))
    out.append("Shown on VMs' monitors now:\n" + ("\n".join(lent) or "nothing"))
    out.append("MeshCentral computers that show programs from here:\n" + (app.far_text() if hasattr(app, "far_text") else "not known"))
    vms = []
    for v in core.listed(app.data, uri):
        if v["state"] != "running":
            continue
        have, sure = app.helper_in(v["uuid"])
        there = lender and lender.guests.get(app.in_vm_address(v["uuid"]))
        dotted = lambda n: ".".join(map(str, n)) if n else "none that we know of"               # noqa: E731
        screens = "".join(f"\n  screen {n + 1}: {m.width} x {m.height} at {m.x}, {m.y}, {m.name}, {m.model or 'no model'}, driver {m.driver or 'not told'}" for n, m in enumerate(there.monitors if there else ()))
        said = app.volume_text(app.volume_of_vm(uri, v["uuid"])) if hasattr(app, "volume_text") else ""
        vms.append((f"{v['name']} ({v['uuid'][:8]}): helper {dotted(have)}{'' if sure else ', as noted here, not said by itself'}, this virtual-virtman brings {dotted(app.helper_brings(uri, v['uuid']))}. "
                    f"{f'It has called for the monitors and can do {there.can:#x}' if there else 'It has not called for the monitors'}.{screens}\n  {said}", app.hosts[uri].dom(v["uuid"]),
                    lambda u=v["uuid"]: ", ".join(f"{dev} {disc or 'empty'}" for dev, disc in app.hosts[uri].cds(u).items()) or "none"))

    def rest():
        """Off the window's thread, because GNOME and the VMs may take their time. A part that fails says so, and the others are there all the same."""
        text = out + [f"GNOME's extension: {debug.part(programs.how)}, it offers {debug.part(programs.offers)}", "Windows, from the lowest to the topmost:\n" + debug.part(windows_now)]
        about, faults = log_parts(debug.tail(debug.LOG, 3000))
        text += [f"{said}\n  CD drives: {debug.part(cds)}\n{debug.part(lambda dom=dom: inside(dom))}" for said, dom, cds in vms] or ["No VM runs."]
        text += ["VMs' pictures that are open in this window:\n" + (debug.part(shown) or "none")]
        text += ["Errors in the log:\n" + ("\n".join(faults) or "none"), "The log about moving:\n" + ("\n".join(about) or "nothing")]
        whole = debug.clean("\n\n".join(text), debug.names())
        # The end has the newest of the log and the beginning the state, so when it is too long, the middle goes
        return whole if len(whole) <= MOST else whole[:MOST // 2] + "\n\n(some lines are left out here)\n\n" + whole[-MOST // 2:]
    return rest
