"""The record of USB devices that changed hands, for the button Record… beside the USB list and for the Debug report.

A handover has up to four sides: virtual-virtman's window, the root service that keeps the drivers off, the kernel of the computer where the device is plugged in, and the system in the VM.
When a device does not work, each of them knows only a part. This puts them together, each line with its time. Nothing here changes anything."""
import re
import time

from . import debug, usb, usb_door, usb_far
from .distro import HOST

# What the kernel of a Linux VM says about USB, and what it sees. dmesg can be for root only, but the guest agent is root
LINUX = "date '+This VM says it is %F %T'; dmesg -T 2>/dev/null | grep -iE 'usb|bluetooth|hci[0-9]|firmware' | tail -n 80; echo; echo 'USB devices in this VM:'; lsusb 2>/dev/null || cat /sys/bus/usb/devices/*/product"

# Windows writes down each device that it sets up. ConfigManagerErrorCode is the number that the Device Manager shows as "Code 10"
WINDOWS = r"""
$ErrorActionPreference = 'SilentlyContinue'
'This VM says it is ' + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss')
''
'USB and Bluetooth devices, with the code of the Device Manager (0 is fine):'
Get-CimInstance Win32_PnPEntity | Where-Object { $_.PNPClass -eq 'Bluetooth' -or $_.DeviceID -like 'USB\VID*' } | Sort-Object Name |
    ForEach-Object { 'Code {0,-3} {1}  [{2}]  driver {3}' -f $_.ConfigManagerErrorCode, $_.Name, ($_.DeviceID -replace '\\[^\\]*$', ''), $_.Service }
''
'What Windows did with them last:'
Get-WinEvent -FilterHashtable @{LogName='Microsoft-Windows-Kernel-PnP/Configuration'; StartTime=(Get-Date).AddDays(-1)} -MaxEvents 400 | Where-Object { $_.Message -like '*USB\VID*' -or $_.Message -like '*BTH*' } |
    Select-Object -First 25 | Sort-Object TimeCreated | ForEach-Object { '{0:HH:mm:ss.fff} {1}' -f $_.TimeCreated, ($_.Message -replace '\s+', ' ') }
Get-WinEvent -FilterHashtable @{LogName='System'; StartTime=(Get-Date).AddDays(-1); ProviderName='BTHUSB','ibtusb','Microsoft-Windows-DriverFrameworks-UserMode'} -MaxEvents 25 |
    Sort-Object TimeCreated | ForEach-Object { '{0:HH:mm:ss.fff} {1} {2}: {3}' -f $_.TimeCreated, $_.ProviderName, $_.Id, ($_.Message -replace '\s+', ' ') }
"""


def inside(dom):
    """What the system in the VM says of its USB devices, or why it can't be asked."""
    from . import guest
    from .bootlog import POWERSHELL
    if not dom.isActive():
        return "The VM is off."
    agent = guest.Agent(dom)
    kind = agent.system()
    if not kind:
        return "The guest agent does not answer in this VM, so its system cannot be asked. The page Terminal says how to get it."
    code, out = agent.run("/bin/sh", "-c", LINUX, wait=30) if kind[0] == "linux" else agent.run(POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", WINDOWS, wait=60)
    return f"{kind[1]}\n{out or f'It gave no answer ({code}).'}"


def window():
    """What virtual-virtman's window did with USB devices, out of its own log."""
    return "\n".join([x for x in debug.tail(debug.LOG, 4000).splitlines() if re.search(r" USB[ :]", x)][-60:]) or "(nothing yet)"


def service(way=None):
    """What the service and the kernel of a computer noted. way: to another computer, see usb_far.way()."""
    order = dict(do="record")
    try:
        return usb_door.ask(dict(do="at", way=way, order=order) if way else order)["text"]
    except usb_door.Said as e:
        return "The USB part there is older and keeps no record. Right-click Connect and add the USB devices there again, which replaces it." if "does not know that order" in str(e) else str(e)


def whole(host, uuid, rows):
    """The record as a text. uuid: the VM whose list is open, or "". rows: its devices, which say what other computers have a part in it."""
    out = [f"USB record of {time.strftime('%F %T')}\n", debug.section("The list now", "\n".join(
        f"{r['vendor']}:{r['product']}  port {r['port'] or '-'}  number {r['dev']}  {r['name']}: {usb.state(r) if uuid else usb.state_here(r)}" + (f"  (on {r['far']['title']})" if r.get("far") else f"  (from {r['from']})" if r.get("from") else "")
        for r in rows) or "(empty)"),
        debug.section("What virtual-virtman did", debug.part(window)),
        debug.section(f"The service and the kernel of {HOST if host.local else host.name}", debug.part(lambda: service(None if host.local else usb_far.at(host))))]
    ways = {r["far"]["title"]: r["far"] for r in rows if r.get("far") and r["far"].get("kind") == "ssh"}
    out += [debug.section(f"The service and the kernel of {title}", debug.part(lambda w=w: service(w))) for title, w in sorted(ways.items())]
    if uuid:
        out.append(debug.section("Inside the VM", debug.part(lambda: inside(host.dom(uuid)))))
    return debug.clean("".join(out), debug.names())
