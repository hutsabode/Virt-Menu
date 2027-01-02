"""Remote Desktop comes from the system in the VM, not from QEMU. This turns it on in there, through the guest agent."""
import json
import re
import socket
import subprocess

from .gpu import GpuError
from .guest import Agent
from .winssh import SHELL, accounts

WINDOWS = r"""
$ErrorActionPreference = 'Stop'
if ((Get-CimInstance Win32_OperatingSystem).OperatingSystemSKU -in 98, 99, 100, 101) { 'HOME'; exit 0 }
Set-ItemProperty 'HKLM:\System\CurrentControlSet\Control\Terminal Server' fDenyTSConnections 0
Remove-NetFirewallRule -Name 'VirtMenu-RDP' -ErrorAction SilentlyContinue
New-NetFirewallRule -Name 'VirtMenu-RDP' -DisplayName 'Remote Desktop for virtual-virtman' -Direction Inbound -Protocol TCP -LocalPort 3389 -RemoteAddress '@FROM@' -Action Allow | Out-Null
Set-Service TermService -StartupType Manual
Start-Service TermService
'READY'
"""
WINDOWS_OFF = r"""
Set-ItemProperty 'HKLM:\System\CurrentControlSet\Control\Terminal Server' fDenyTSConnections 1
Remove-NetFirewallRule -Name 'VirtMenu-RDP' -ErrorAction SilentlyContinue
'READY'
"""
# Ubuntu shares the desktop that is on the VM's own screens, and of those the main one ("mirror-primary"). GNOME's other way, "Remote Login",
# opens a separate session instead and refuses while the same person is signed in on the screen, so it is not used any more.
# $1 name, $2 password: made up by virtual-virtman for this connection, they have nothing to do with the account. $3 this computer's address.
# The login is handed over in the service's environment, from a file that only this account can read. The usual place would be the keyring,
# but that stays locked in a VM that signs in by itself, and GNOME would then ask for its password on the VM's screen at every start.
GNOME = r"""
command -v grdctl >/dev/null && command -v gnome-shell >/dev/null || { echo OTHER; exit 0; }
for s in $(loginctl list-sessions --no-legend | awk '{print $1}'); do
    [ "$(loginctl show-session "$s" -p Class --value)" = user ] && [ -n "$(loginctl show-session "$s" -p Seat --value)" ] || continue
    who=$(loginctl show-session "$s" -p Name --value); break
done
[ -n "$who" ] || { echo NOBODY; exit 0; }
id=$(id -u "$who"); home=$(getent passwd "$who" | cut -d: -f6)
# What an older virtual-virtman turned on would keep the port for itself. It is known by its folder. Without that account the home is empty,
# and the path would be a folder at the top of the disk, which is not ours.
old=$(getent passwd gnome-remote-desktop | cut -d: -f6)/virtmenu
if [ "$old" != /virtmenu ] && [ -d "$old" ]; then
    grdctl --system rdp disable >/dev/null 2>&1; systemctl disable --now gnome-remote-desktop.service >/dev/null 2>&1; rm -rf "$old"
fi
port=3389
systemctl -q is-active gnome-remote-desktop.service && port=3390      # somebody else uses the other way: leave it alone
if command -v ufw >/dev/null && ufw status 2>/dev/null | grep -q '^Status: active'; then ufw allow from "$3" to any port $port proto tcp >/dev/null; fi
export VM_NAME="$1" VM_WORD="$2" VM_PORT=$port
runuser -u "$who" -- env HOME="$home" XDG_RUNTIME_DIR=/run/user/$id DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$id/bus sh -c '
umask 077
d=$HOME/.config/virtmenu-rdp; s=$HOME/.config/systemd/user/gnome-remote-desktop.service.d
mkdir -p "$d" "$s"
[ -s "$d/tls.crt" ] && [ -s "$d/tls.key" ] || openssl req -new -newkey rsa:3072 -days 3650 -nodes -x509 -subj "/CN=$(hostname)" -keyout "$d/tls.key" -out "$d/tls.crt" 2>/dev/null || { echo NOCERT; exit 0; }
printf "GNOME_REMOTE_DESKTOP_TEST_RDP_USERNAME=%s\nGNOME_REMOTE_DESKTOP_TEST_RDP_PASSWORD=%s\n" "$VM_NAME" "$VM_WORD" > "$d/login"
printf "# Made by virtual-virtman, for Remote Desktop to this screen\n[Service]\nEnvironmentFile=%%h/.config/virtmenu-rdp/login\n" > "$s/virtmenu.conf"
grdctl rdp set-tls-key "$d/tls.key" && grdctl rdp set-tls-cert "$d/tls.crt" && grdctl rdp set-port "$VM_PORT" && grdctl rdp disable-view-only &&
gsettings set org.gnome.desktop.remote-desktop.rdp screen-share-mode mirror-primary && grdctl rdp enable &&
systemctl --user daemon-reload && systemctl --user enable gnome-remote-desktop.service && systemctl --user restart gnome-remote-desktop.service || exit 1
'
n=0; while [ $n -lt 40 ]; do
    [ -n "$(ss -Hltn "sport = :$port")" ] && { echo "READY $port"; exit 0; }
    sleep 0.5; n=$((n+1))
done
echo "GNOME did not open port $port."; exit 1
"""
GNOME_OFF = r"""
old=$(getent passwd gnome-remote-desktop | cut -d: -f6)/virtmenu
if [ "$old" != /virtmenu ] && [ -d "$old" ]; then grdctl --system rdp disable; systemctl disable --now gnome-remote-desktop.service; rm -rf "$old"; fi
for c in $(getent passwd | cut -d: -f6 | sort -u); do
    d=$c/.config/virtmenu-rdp; [ -d "$d" ] || continue
    who=$(stat -c %U "$d"); id=$(id -u "$who")
    runuser -u "$who" -- env HOME="$c" XDG_RUNTIME_DIR=/run/user/$id DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$id/bus sh -c '
        grdctl rdp disable; systemctl --user disable --now gnome-remote-desktop.service
        rm -r "$HOME/.config/virtmenu-rdp"; rm -f "$HOME/.config/systemd/user/gnome-remote-desktop.service.d/virtmenu.conf"; systemctl --user daemon-reload'
done
echo READY
"""


# Says LOCKED or NOBODY when GNOME can't share the screen now. It looks at the same session as the script above.
GNOME_STATE = r"""
for s in $(loginctl list-sessions --no-legend | awk '{print $1}'); do
    [ "$(loginctl show-session "$s" -p Class --value)" = user ] && [ -n "$(loginctl show-session "$s" -p Seat --value)" ] || continue
    [ "$(loginctl show-session "$s" -p LockedHint --value)" = yes ] && echo LOCKED || echo OPEN
    exit 0
done
echo NOBODY
"""


def way_to(address):
    """How this computer reaches an address: "near" (directly), "far" (through a router) or "self" (it is an address of this computer)."""
    r = subprocess.run(["ip", "-j", "route", "get", address], capture_output=True, text=True)
    try:
        found = json.loads(r.stdout)[0]
    except (ValueError, IndexError):
        return "far"
    return "self" if found.get("type") == "local" else "far" if found.get("gateway") else "near"


def reachable(addresses):
    """A VM's addresses, best first. A VM also reports those of its own inner networks, such as Docker's, which lead nowhere from here. The
    first address in the list could be one of them, and then nothing ever answered."""
    ways = {a: way_to(a) for a in addresses}
    return [a for a in addresses if ways[a] == "near"] + [a for a in addresses if ways[a] == "far"]


def looking_from(address):
    """Which of this computer's addresses the VM sees."""
    with socket.socket(socket.AF_INET6 if ":" in address else socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect((address, 9))                 # sends nothing
        return s.getsockname()[0]


def why_closed(dom):
    """Why Ubuntu ended Remote Desktop or refused it, or "" when that is not known. GNOME closes the connection without giving a reason while the
    screen is locked, so the VM is asked. Windows signs in by itself over RDP, locked or not, so there is nothing to explain there."""
    agent = Agent(dom)
    system = agent.system()
    if not system or system[0] == "windows":
        return ""
    _code, out = agent.run("/bin/sh", "-c", GNOME_STATE, wait=15)
    return {"LOCKED": "The VM's screen is locked, and Ubuntu does not send a locked screen over RDP.\nUnlock it, for example over VNC, and then connect again.",
            "NOBODY": "Nobody is signed in on the VM's own screen, and Ubuntu shares only a desktop that is open.\nSign in there, for example over VNC, and then connect again."
            }.get(out.strip(), "")


def inside(dom):
    """("windows", its accounts) or ("linux", None). Raises without a guest agent."""
    system = Agent(dom).system()
    if not system:
        raise GpuError("The guest agent does not answer in this VM, so Remote Desktop has to be turned on inside it. In Windows it is in Settings, System, Remote Desktop.")
    return (system[0], accounts(dom)) if system[0] == "windows" else (system[0], None)


def turn(dom, on, addresses=(), user="", password=""):
    """Turn Remote Desktop in the VM on or off through its guest agent. addresses: the VM's, to open its firewall only for this computer. user,
    password: for GNOME, a login that counts only for this connection. Returns (address, port) to connect to, or None when it was turned off.

    The script prints one word about how it went, and each has its own explanation here, since the person has to do something different about
    each. The password never gets into an error text."""
    agent = Agent(dom)
    system = agent.system()
    if not system:
        raise GpuError("The guest agent does not answer in this VM.")
    addresses = reachable(addresses) if on else ()
    if on and not addresses:
        raise GpuError("The VM has no network address, so this computer could not reach it.")
    mine = looking_from(addresses[0]) if on else ""
    if system[0] == "windows":
        code, out = agent.run(SHELL, "-NoProfile", "-NonInteractive", "-Command", WINDOWS.replace("@FROM@", mine) if on else WINDOWS_OFF, wait=90)
    else:
        code, out = agent.run("/bin/sh", "-c", GNOME if on else GNOME_OFF, "sh", *([user, password, mine] if on else []), wait=90)
    said = re.findall(r"^(READY|HOME|OTHER|NOCERT|NOBODY)\b ?(\d*)\s*$", out, re.M)
    words = [w for w, _port in said]
    if "HOME" in words:
        raise GpuError("This is Windows Home, which cannot offer Remote Desktop. Windows Pro can. VNC, SPICE and the card's picture work with both.")
    if "OTHER" in words:
        raise GpuError("This VM's desktop is not GNOME, so virtual-virtman cannot turn Remote Desktop on for you. In KDE, open System Settings, Networking, Remote Desktop "
                       "in the VM and turn it on there. Then connect here with the user name that you added there. VNC shows the main screen of every desktop.")
    if "NOBODY" in words:
        raise GpuError("Nobody is signed in on the VM's own screen, and Ubuntu shares only a desktop that is open. Sign in there first, for example over VNC. Then turn it on again.")
    if code or "READY" not in words:
        raise GpuError("Remote Desktop could not be changed in the VM.\n" + out.replace(password or "\0", "…")[-600:])
    return (addresses[0], int(dict(said)["READY"] or 3389)) if on else None
