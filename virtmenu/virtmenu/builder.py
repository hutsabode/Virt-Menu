"""Builds a whole VM from one approved plan: the installer, an installation that needs no clicks, the graphics card and
the picture helper. Every step is fixed code; the AI only helped to fill in the plan.

Ubuntu: Canonical's ready-made disk image, checked with the signing key that is part of Ubuntu. On its first start it
sets itself up from a small disc that this program makes (cloud-init), and turns itself off when it is done.
Windows 11: the person's own installation disc. Windows Setup finds its answers on a second small disc.

What was done is written down after each step, so that a build goes on after this computer was restarted.
"""
import base64
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.request
import uuid as uuids
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

import libvirt

from . import debug, disk_use, distro, drivers, gpu, guest, host_drives, own_files, permission, usb, vital
from .core import HostError

FOLDER = os.path.expanduser("~/.local/share/virtmenu/builds")
CACHE = os.path.expanduser("~/.cache/virtmenu")
# Ubuntu's public key, which its images are checked with. The system's own copy comes first, because updates renew it. openSUSE has none, so virtual-virtman brings one along.
KEYRINGS = ("/usr/share/keyrings/ubuntu-cloudimage-keyring.gpg", "/usr/lib/virtmenu/ubuntu-cloudimage-keyring.gpg")
IMAGES = {"ubuntu26.04": ("https://cloud-images.ubuntu.com/releases/resolute/release/", "ubuntu-26.04-server-cloudimg-amd64.img"),
          "ubuntu24.04": ("https://cloud-images.ubuntu.com/releases/noble/release/", "ubuntu-24.04-server-cloudimg-amd64.img")}
DESKTOPS = {"ubuntu": ("Ubuntu, with the GNOME desktop", "ubuntu-desktop"), "kubuntu": ("Kubuntu, with the KDE desktop", "kubuntu-desktop"),
            "xubuntu": ("Xubuntu, light", "xubuntu-desktop"), "studio": ("Ubuntu Studio", "ubuntustudio-desktop"),
            "server": ("No desktop, for a server", "")}
STATUS = "/var/lib/virtmenu-setup"              # in the VM: what it is doing
DONE, FAILED = "done", "failed: "
DRIVER = "Installing the graphics card's driver"      # what it says at the first start with an NVIDIA card


def picture_of(plan):
    """The memory that the helper of this VM writes its picture to, only to look at it. Raises OSError, ValueError or TypeError while there is none."""
    from .picture_memory import Memory
    return Memory(gpu.P(gpu.frame_path(plan)), plan["window"]["mib"] << 20, look_only=True)


class BuildError(Exception):
    pass


def can_build(system):
    return system in IMAGES or system == "windows11"


# ------------------------------------------------ this computer's habits, for the new system

def habits():
    """Language, time zone and keyboard of this computer."""
    env = gpu.read("/etc/default/locale") or gpu.read("/etc/locale.conf")
    lang = re.search(r'^LANG="?([\w.@-]+)"?', env, re.M)
    zone = os.path.realpath("/etc/localtime").partition("/zoneinfo/")[2]
    layout, variant = distro.keyboard()
    lang = lang[1] if lang and lang[1] not in ("C", "C.UTF-8", "POSIX") else "en_US.UTF-8"
    return dict(lang=lang, zone=zone or "Etc/UTC", layout=layout.split(",")[0] or "us",
                variant=variant.split(",")[0])


def check_user(user, password):
    """What is wrong with the account for the new system, or ''."""
    if not re.match(r"^[a-z][a-z0-9_-]{0,30}\Z", user) or user in ("root", "administrator", "guest", "daemon", "sys"):
        return (f"The new system uses the name {user} itself. Choose another user name." if re.match(r"^[a-z]+\Z", user) and len(user) < 31 else
                "Choose a user name of small letters and numbers that starts with a letter.")
    if not password or any(ord(c) < 32 for c in password):
        return "Choose a password."
    return ""


# ------------------------------------------------ Ubuntu

def _get(url, timeout=60):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "virtmenu"}), timeout=timeout)


def image_of(system, progress=lambda done, total: None, stopped=lambda: False):
    """Ubuntu's ready-made disk. It is kept, and only downloaded again when Ubuntu has published a newer one."""
    site, name = IMAGES[system]
    os.makedirs(CACHE, exist_ok=True)
    target = f"{CACHE}/{name}"
    with tempfile.TemporaryDirectory(dir=CACHE) as work:
        try:
            for f in ("SHA256SUMS", "SHA256SUMS.gpg"):
                with _get(site + f) as r, open(f"{work}/{f}", "wb") as out:
                    out.write(r.read(1 << 20))
        except OSError as e:
            raise BuildError(f"Ubuntu's download site does not answer: {e}") from e
        keyring = next((k for k in KEYRINGS if os.path.exists(k)), None)
        if not keyring:                         # else gpgv would fail, and the message below would blame Ubuntu's list
            raise BuildError("Ubuntu's public key is missing on this computer, so the images cannot be checked. Install virtual-virtman again, which brings it along.")
        r = subprocess.run(["gpgv", "--keyring", keyring, f"{work}/SHA256SUMS.gpg", f"{work}/SHA256SUMS"], capture_output=True, text=True)
        if r.returncode:
            raise BuildError("The list of Ubuntu's images is not signed with Ubuntu's key, so nothing was downloaded.\n" + r.stderr.strip()[-300:])
        with open(f"{work}/SHA256SUMS", encoding="ascii") as f:
            want = re.search(rf"^([0-9a-f]{{64}}) \*?{re.escape(name)}$", f.read(), re.M)
        if not want:
            raise BuildError(f"Ubuntu does not list {name} any more.")
        if os.path.exists(target) and _sha(target) == want[1]:
            return target
        try:
            with _get(site + name) as r, open(f"{work}/image", "wb") as out:
                total = int(r.headers.get("Content-Length") or 0)
                if shutil.disk_usage(CACHE).free < total * 1.1:
                    raise BuildError(f"The download needs {total * 1.1 / 1e9:.1f} GB of free space in your home folder.")
                sha = own_files.download(r, out, stopped, progress, total, BuildError)
        except OSError as e:
            raise BuildError(f"The download failed: {e}") from e
        if sha != want[1]:
            raise BuildError("The downloaded image is damaged or not Ubuntu's, so it was thrown away. Try again.")
        os.replace(f"{work}/image", target)
    return target


def _sha(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def hash_password(password):
    r = subprocess.run(["openssl", "passwd", "-6", "-stdin"], input=password + "\n", capture_output=True, text=True, check=True)
    return r.stdout.strip()


SETUP = r"""#!/bin/bash
# Written by virtual-virtman. Runs on this VM's first start, and again if that was interrupted. Turns it off when it is done.
exec > >(tee -a /var/log/virtmenu-setup.log) 2>&1
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a
# Whoever opens the VM's screen meanwhile sees a sign-in without a desktop, which looks broken. So each step is written there, too
say() { echo "$1" > @STATUS@; echo "== $1"; case "$1" in "@FAILED@"*) ;; "@DONE@") echo "virtual-virtman: Ubuntu is ready and turns itself off." ;;
    *) printf '\nvirtual-virtman is still installing Ubuntu: %s.\nPlease leave this VM on. It turns itself off when it is done.\n' "$1" ;; esac 2>/dev/null > /dev/tty1; }
stop() { say "@FAILED@$1"; echo "virtual-virtman: $1 See /var/log/virtmenu-setup.log" > /dev/tty1; exit 1; }
try() { for i in 1 2 3; do "$@" && return 0; sleep 20; done; return 1; }
apt="apt-get -y -o Dpkg::Options::=--force-confold -o DPkg::Lock::Timeout=600"

# Turned off in the middle of an installation, Ubuntu's package system refuses everything until this was done. Up to 1.120.3 it was not, so "Go on" failed every time
# On a fresh system both have nothing to do
say "Getting the list of programs"
dpkg --force-confold --configure -a
$apt --fix-broken install
try $apt update || stop "Ubuntu's servers could not be reached."
$apt install qemu-guest-agent && systemctl start qemu-guest-agent
say "Installing updates"
try $apt full-upgrade || stop "The updates could not be installed."
desktop="@DESKTOP@"
if [ -n "$desktop" ]; then
    # Firefox comes from the snap store. Without the store its package waits for half an hour and then breaks the whole installation.
    if ! timeout 200 bash -c 'until snap info firefox >/dev/null 2>&1; do sleep 15; done'; then
        echo "The snap store cannot be reached. Firefox is installed at a later start."
        systemctl mask --runtime --now snapd.socket snapd.service
        rm -f /run/snapd.socket /run/snapd-snap.socket         # what the package looks for
        later=1
    fi
    say "Installing the desktop, which takes the longest"
    try $apt install linux-generic ubuntu-drivers-common pciutils spice-vdagent "$desktop" || stop "The desktop could not be installed."
    # The line above can end well without it, when a repair took it out again. A VM without a desktop must never count as done
    [ "$(dpkg-query -W -f '${db:Status-Status}' "$desktop" 2>/dev/null)" = installed ] || stop "The desktop is not there, although Ubuntu reported no error."
    systemctl set-default graphical.target
    echo "network: {config: disabled}" > /etc/cloud/cloud.cfg.d/99-virtmenu-network.cfg
    rm -f /etc/netplan/50-cloud-init.yaml
    printf 'network:\n  version: 2\n  renderer: NetworkManager\n' > /etc/netplan/01-network-manager-all.yaml
    chmod 600 /etc/netplan/01-network-manager-all.yaml
    if [ -n "$later" ]; then
        cat > /etc/systemd/system/virtmenu-firefox.service <<'UNIT'
[Unit]
Description=Installs Firefox once the snap store can be reached
Wants=network-online.target
After=network-online.target snapd.seeded.service
[Service]
Type=oneshot
ExecStart=/bin/sh -c 'snap install firefox && systemctl disable virtmenu-firefox.service'
[Install]
WantedBy=multi-user.target
UNIT
        systemctl enable virtmenu-firefox.service
    fi
else
    try $apt install linux-generic ubuntu-drivers-common pciutils || stop "The kernel could not be installed."
fi
if [ "@HELPER@" = yes ]; then
    say "Adding the picture helper"
    mkdir -p /run/virtmenu-disc && mount -o ro LABEL=cidata /run/virtmenu-disc && sh /run/virtmenu-disc/install.sh || stop "The picture helper could not be installed."
    umount /run/virtmenu-disc
fi
# The graphics card comes after this. Its driver is chosen when it is there.
cat > /usr/local/sbin/virtmenu-card-driver <<'CARD'
#!/bin/bash
lspci -n | grep -qE ' 03(00|02): 10de:' || exit 0
exec >> /var/log/virtmenu-card-driver.log 2>&1
export DEBIAN_FRONTEND=noninteractive
echo "@DRIVER@" > @STATUS@         # virtual-virtman shows it, and asks before it turns the VM off meanwhile
# A start that was cut off here left the driver half installed: its module is there, but the desktop doesn't come up, and Ubuntu refuses every further package. So this is mended first.
# Something else can be at work on the packages, such as Ubuntu's own updates, so it waits for that
for i in $(seq 30); do dpkg --force-confold --configure -a && break; sleep 20; done
apt-get -y -o Dpkg::Options::=--force-confold -o DPkg::Lock::Timeout=600 --fix-broken install
modinfo nvidia >/dev/null 2>&1 || { ubuntu-drivers install && again=1; }
if ! modinfo nvidia >/dev/null 2>&1 || [ -n "$(dpkg --audit)" ]; then
    echo "@FAILED@The graphics card's driver could not be installed. See /var/log/virtmenu-card-driver.log in the VM." > @STATUS@
    exit 1                          # it tries again at the next start
fi
systemctl disable virtmenu-card-driver.service
echo "@DONE@" > @STATUS@
sync
[ -z "$again" ] || systemctl reboot || { sleep 60; systemctl reboot --check-inhibitors=no || systemctl reboot -i; }
CARD
chmod 755 /usr/local/sbin/virtmenu-card-driver
cat > /etc/systemd/system/virtmenu-card-driver.service <<'UNIT'
[Unit]
Description=Installs the NVIDIA driver once this VM has its graphics card
Wants=network-online.target
After=network-online.target
[Service]
Type=oneshot
ExecStart=/usr/local/sbin/virtmenu-card-driver
TimeoutStartSec=infinity
[Install]
WantedBy=multi-user.target
UNIT
[ "@CARD@" = yes ] && systemctl enable virtmenu-card-driver.service
$apt autoremove
touch /etc/cloud/cloud-init.disabled
systemctl disable virtmenu-setup.service
say "@DONE@"
sync
sleep 15    # so that virtual-virtman reads that it is done
# An update in the background may forbid turning off, and from Ubuntu 26.04 on that holds for the administrator, too. The VM would stay on for ever. That update goes on at the next start
for i in 1 2 3 4 5 6; do systemctl poweroff && exit 0; sleep 20; done
systemctl poweroff --check-inhibitors=no || systemctl poweroff -i
"""

SETUP_UNIT = """[Unit]
Description=virtual-virtman sets this VM up
Wants=network-online.target
After=network-online.target
[Service]
ExecStart=/usr/local/sbin/virtmenu-setup
[Install]
WantedBy=multi-user.target
"""


def setup_script(spec):
    """What the new Ubuntu runs on its first start, for the choices of this build."""
    script = SETUP
    for k, v in dict(STATUS=STATUS, FAILED=FAILED, DONE=DONE, DRIVER=DRIVER, DESKTOP=DESKTOPS[spec["desktop"]][1], HELPER="yes" if spec.get("picture") else "no",
                     CARD="yes" if spec.get("card") else "no").items():
        script = script.replace(f"@{k}@", v)
    return script


def seed_ubuntu(spec, folder):
    """The files of the disc that Ubuntu's image sets itself up from."""
    s, h = spec["settings"], spec["habits"]
    script = setup_script(spec)
    # JSON is also YAML, and needs no care with quotes.
    config = {
        "hostname": s["name"], "manage_etc_hosts": True, "locale": h["lang"], "timezone": h["zone"],
        "keyboard": {"layout": h["layout"], "variant": h["variant"]},
        "ssh_pwauth": False, "disable_root": True,
        "users": [{"name": spec["user"], "gecos": spec["user"], "shell": "/bin/bash", "lock_passwd": False, "passwd": spec["password_hash"],
                   "groups": ["adm", "cdrom", "sudo", "dip", "plugdev"]}],
        "write_files": [{"path": "/usr/local/sbin/virtmenu-setup", "permissions": "0755", "encoding": "b64",
                         "content": base64.b64encode(script.encode()).decode()},
                        {"path": "/etc/systemd/system/virtmenu-setup.service", "content": SETUP_UNIT}],
        "runcmd": [["systemctl", "daemon-reload"], ["systemctl", "enable", "--now", "--no-block", "virtmenu-setup.service"]],
        **spec.get("more_config", {}),
    }
    texts = {"user-data": "#cloud-config\n" + json.dumps(config, indent=1) + "\n",
             "meta-data": json.dumps({"instance-id": spec["uuid"], "local-hostname": s["name"]}) + "\n"}
    for name, text in texts.items():
        with open(f"{folder}/{name}", "w", encoding="utf-8") as f:
            f.write(text)
    shutil.copy(gpu.P(guest.helper_files("linux")["virtmenu-helper"]), f"{folder}/virtmenu-helper-linux")
    with open(f"{folder}/install.sh", "w", encoding="utf-8") as f:
        f.write('#!/bin/sh\nset -e\nnew=$(mktemp -d)\ncp "$(dirname "$0")/virtmenu-helper-linux" "$new/virtmenu-helper"\n'
                'chmod 755 "$new/virtmenu-helper"\n"$new/virtmenu-helper" install\nrm -rf "$new"\n')


# ------------------------------------------------ Windows

# Linux keyboard layouts and what Windows calls them. Others start with US and can be changed in Windows.
KEYBOARDS = {"us": "0409:00000409", "gb": "0809:00000809", "de": "0407:00000407", "fr": "040c:0000040c", "es": "0c0a:0000040a",
             "it": "0410:00000410", "pt": "0816:00000816", "br": "0416:00000416", "nl": "0413:00020409", "se": "041d:0000041d",
             "no": "0414:00000414", "dk": "0406:00000406", "fi": "040b:0000040b", "pl": "0415:00000415", "cz": "0405:00000405",
             "ch": "0807:00000807", "be": "080c:0000080c", "latam": "080a:0000080a", "jp": "0411:00000411", "ca": "0409:00000409"}

WIN_SETUP = """@echo off\r
rem Written by virtual-virtman. Runs once, at the first sign-in, and turns this VM off when it is done.\r
set log=%SystemDrive%\\virtmenu-setup.log\r
echo Adding drivers > %log%\r
set tools=\r
for %%d in (D E F G H I J K) do if exist "%%d:\\README-VIRTMENU.txt" set tools=%%d:\r
if defined tools (\r
  for /d %%n in ("%tools%\\*") do if exist "%%n\\w11\\amd64\\*.inf" pnputil /add-driver "%%n\\w11\\amd64\\*.inf" /install >> %log% 2>&1\r
  msiexec /i "%tools%\\guest-agent\\qemu-ga-x86_64.msi" /qn /norestart >> %log% 2>&1\r
  if errorlevel 1 (echo agent: problem >> %log%) else echo agent: ok >> %log%\r
)\r
if exist "%~dp0virtmenu-helper.exe" (\r
  copy /y "%~dp0virtmenu-helper.exe" "%TEMP%\\virtmenu-helper.exe" >nul\r
  "%TEMP%\\virtmenu-helper.exe" install /quiet >> %log% 2>&1\r
  if errorlevel 1 (echo helper: problem >> %log%) else echo helper: ok >> %log%\r
)\r
reg delete "HKLM\\SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion\\Winlogon" /v DefaultPassword /f >nul 2>&1\r
del /q "%SystemRoot%\\Panther\\unattend.xml" "%SystemRoot%\\Panther\\Unattend\\unattend.xml" >nul 2>&1\r
echo done >> %log%\r
shutdown /s /t 5\r
"""


# This computer's time zone in Windows' words. Any other zone is left to Windows.
ZONES = {z: name for name, zs in {
    "Eastern Standard Time": "America/New_York America/Detroit America/Toronto America/Kentucky/Louisville US/Eastern",
    "US Eastern Standard Time": "America/Indiana/Indianapolis America/Indianapolis",
    "Central Standard Time": "America/Chicago America/Winnipeg America/Menominee US/Central",
    "Mountain Standard Time": "America/Denver America/Edmonton America/Boise US/Mountain", "US Mountain Standard Time": "America/Phoenix",
    "Pacific Standard Time": "America/Los_Angeles America/Vancouver US/Pacific", "Alaskan Standard Time": "America/Anchorage",
    "Hawaiian Standard Time": "Pacific/Honolulu", "Atlantic Standard Time": "America/Halifax", "E. South America Standard Time": "America/Sao_Paulo",
    "GMT Standard Time": "Europe/London Europe/Dublin Europe/Lisbon", "W. Europe Standard Time": "Europe/Berlin Europe/Amsterdam Europe/Vienna Europe/Zurich Europe/Rome Europe/Stockholm Europe/Oslo",
    "Romance Standard Time": "Europe/Paris Europe/Madrid Europe/Brussels Europe/Copenhagen", "Central European Standard Time": "Europe/Warsaw",
    "Central Europe Standard Time": "Europe/Prague Europe/Budapest", "FLE Standard Time": "Europe/Kiev Europe/Kyiv Europe/Helsinki Europe/Sofia",
    "GTB Standard Time": "Europe/Athens Europe/Bucharest", "Turkey Standard Time": "Europe/Istanbul", "Russian Standard Time": "Europe/Moscow",
    "South Africa Standard Time": "Africa/Johannesburg", "India Standard Time": "Asia/Kolkata Asia/Calcutta", "China Standard Time": "Asia/Shanghai Asia/Hong_Kong",
    "Tokyo Standard Time": "Asia/Tokyo", "Korea Standard Time": "Asia/Seoul", "Singapore Standard Time": "Asia/Singapore Asia/Manila",
    "AUS Eastern Standard Time": "Australia/Sydney Australia/Melbourne", "E. Australia Standard Time": "Australia/Brisbane", "New Zealand Standard Time": "Pacific/Auckland",
    "UTC": "Etc/UTC UTC"}.items() for z in zs.split()}


def answers_windows(spec):
    """The answers for Windows Setup."""
    h, s = spec["habits"], spec["settings"]
    lang = "en-US" if h["lang"].startswith("en_US") else h["lang"].split(".")[0].replace("_", "-")
    keys = KEYBOARDS.get(h["layout"], KEYBOARDS["us"])
    computer = re.sub(r"[^A-Za-z0-9-]", "", s["name"])[:15].strip("-") or "WINDOWS"
    # Without an edition, Setup asks for it once
    which = (f'<InstallFrom><MetaData wcm:action="add"><Key>/IMAGE/INDEX</Key><Value>{int(spec["edition"])}</Value></MetaData></InstallFrom>'
             if int(spec["edition"]) else "")
    arch = 'processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS"'
    disc = spec.get("disc_language") or "en-US"
    zone = f"<TimeZone>{ZONES[h['zone']]}</TimeZone>" if h.get("zone") in ZONES else ""
    key = f"<Key>{escape(spec['product_key'])}</Key>" if spec.get("product_key") else ""
    password = base64.b64encode((spec["password"] + "Password").encode("utf-16-le")).decode()   # what Windows' own tools do as well
    pw = f"<Password><Value>{password}</Value><PlainText>false</PlainText></Password>"
    part = '<CreatePartition wcm:action="add"><Order>{}</Order><Type>{}</Type>{}</CreatePartition>'
    parts = part.format(1, "EFI", "<Size>300</Size>") + part.format(2, "MSR", "<Size>16</Size>") + part.format(3, "Primary", "<Extend>true</Extend>")
    run = 'cmd /c for %d in (D E F G H) do if exist %d:\\virtmenu.cmd start "" /wait cmd /c %d:\\virtmenu.cmd'
    return f"""<?xml version="1.0" encoding="utf-8"?>
<unattend xmlns="urn:schemas-microsoft-com:unattend" xmlns:wcm="http://schemas.microsoft.com/WMIConfig/2002/State">
 <settings pass="windowsPE">
  <component name="Microsoft-Windows-International-Core-WinPE" {arch}>
   <SetupUILanguage><UILanguage>{disc}</UILanguage></SetupUILanguage>
   <InputLocale>{keys}</InputLocale><SystemLocale>{lang}</SystemLocale><UILanguage>{disc}</UILanguage><UserLocale>{lang}</UserLocale>
  </component>
  <component name="Microsoft-Windows-Setup" {arch}>
   <DiskConfiguration><Disk wcm:action="add"><DiskID>0</DiskID><WillWipeDisk>true</WillWipeDisk>
    <CreatePartitions>{parts}</CreatePartitions>
    <ModifyPartitions>
     <ModifyPartition wcm:action="add"><Order>1</Order><PartitionID>1</PartitionID><Format>FAT32</Format><Label>System</Label></ModifyPartition>
     <ModifyPartition wcm:action="add"><Order>2</Order><PartitionID>2</PartitionID></ModifyPartition>
     <ModifyPartition wcm:action="add"><Order>3</Order><PartitionID>3</PartitionID><Format>NTFS</Format><Label>Windows</Label><Letter>C</Letter></ModifyPartition>
    </ModifyPartitions></Disk></DiskConfiguration>
   <ImageInstall><OSImage>
    {which}
    <InstallTo><DiskID>0</DiskID><PartitionID>3</PartitionID></InstallTo>
   </OSImage></ImageInstall>
   <UserData><AcceptEula>true</AcceptEula><ProductKey>{key}<WillShowUI>OnError</WillShowUI></ProductKey></UserData>
  </component>
 </settings>
 <settings pass="specialize">
  <component name="Microsoft-Windows-Shell-Setup" {arch}><ComputerName>{computer}</ComputerName>{zone}</component>
 </settings>
 <settings pass="oobeSystem">
  <component name="Microsoft-Windows-International-Core" {arch}>
   <InputLocale>{keys}</InputLocale><SystemLocale>{lang}</SystemLocale><UILanguage>{disc}</UILanguage><UserLocale>{lang}</UserLocale>
  </component>
  <component name="Microsoft-Windows-Shell-Setup" {arch}>
   <OOBE><HideEULAPage>true</HideEULAPage><HideOnlineAccountScreens>true</HideOnlineAccountScreens>
    <HideWirelessSetupInOOBE>true</HideWirelessSetupInOOBE><ProtectYourPC>3</ProtectYourPC></OOBE>
   <UserAccounts><LocalAccounts><LocalAccount wcm:action="add"><Name>{escape(spec['user'])}</Name><Group>Administrators</Group>{pw}</LocalAccount></LocalAccounts></UserAccounts>
   <AutoLogon><Enabled>true</Enabled><LogonCount>1</LogonCount><Username>{escape(spec['user'])}</Username>{pw}</AutoLogon>
   <FirstLogonCommands><SynchronousCommand wcm:action="add"><Order>1</Order><CommandLine>{escape(run)}</CommandLine></SynchronousCommand></FirstLogonCommands>
  </component>
 </settings>
</unattend>
"""


def seed_windows(spec, folder):
    """Fill the folder for the disc that answers the questions of the Windows installer, with the helper on it when the picture is wanted."""
    with open(f"{folder}/autounattend.xml", "w", encoding="utf-8") as f:
        f.write(answers_windows(spec))
    with open(f"{folder}/virtmenu.cmd", "w", encoding="utf-8", newline="") as f:
        f.write(WIN_SETUP)
    if spec.get("picture"):
        shutil.copy(gpu.P(guest.helper_files("windows")[guest.WIN_EXE]), f"{folder}/{guest.WIN_EXE}")


def make_disc(spec, target):
    """Make the disc with the answers. Windows and Ubuntu both look for it at the start of the installation. The folder is private, because the
    answers have the password of the new account."""
    with tempfile.TemporaryDirectory() as folder:
        os.chmod(folder, 0o700)
        (seed_windows if spec["system"] == "windows11" else seed_ubuntu)(spec, folder)
        r = subprocess.run(["xorriso", "-as", "mkisofs", "-quiet", "-J", "-joliet-long", "-r", "-V", "cidata", "-o", target, folder],
                           capture_output=True, text=True)
        if r.returncode:
            raise BuildError("The disc with the answers could not be made. " + r.stderr[-300:])


# ------------------------------------------------ the plan

def new_spec(settings, system, user, password, **more):
    """Everything about one build. Windows needs the password itself, so it is only kept until the disc is made."""
    spec = dict(settings=settings, system=system, uuid=str(uuids.uuid4()), user=user, habits=habits(), done=[], **more)
    if system == "windows11":
        spec["password"] = password
    else:
        spec["password_hash"] = hash_password(password)
    return spec


def steps(spec):
    """[(id, title)] in order."""
    win = spec["system"] == "windows11"
    out = []
    if not win:
        out.append(("image", "Download Ubuntu and check that it is genuine"))
    to = real_drive(spec)
    out += [("disk", "Make the disk" if not to else "Prepare the installation" if win else f"Write Ubuntu to {to}, over everything that is on it"), ("vm", "Create the VM"),
            ("install", "Windows installs itself" if win else "Ubuntu sets itself up"), ("clean", "Take the installation discs out")]
    if spec.get("card") or spec.get("usb") or spec.get("devices"):
        what = [t for k, t in (("card", "the graphics card"), ("devices", "the other hardware"), ("usb", "the USB devices")) if spec.get(k)]
        if len(spec.get("cards") or ()) > 1:
            what[0] = "the graphics cards"
        out.append(("card", f"Pass {vital.listed(what)} through"))
        if spec.get("restart"):
            out.append(("restart", "Restart this computer"))
    # A build that an older version began has no "by_hand". Its plan says it.
    if spec.get("card") and spec.get("by_hand", (spec.get("plan") or {}).get("mode") == "switch"):
        return out                              # starting it closes this desktop, so the person does that
    out.append(("start", "Start the VM"))
    if spec.get("picture"):
        out.append(("check", "Check that the picture appears"))
    return out


def lacks_hardware(spec):
    """Whether hardware was chosen for this VM that it does not have yet."""
    return bool(spec.get("plan")) and "card" in [k for k, _t in steps(spec)] and "card" not in spec["done"]


def real_drive(spec):
    """The hard drive of this computer that the VM gets in place of a disk image, or ""."""
    s = spec["settings"]
    return s["disk_path"] if s.get("disk") == "drive" else ""


def needs_root_at_disk(spec):
    """Whether the step "disk" writes to a real drive, which only root may. Windows does that itself, from inside the VM."""
    return bool(real_drive(spec)) and spec["system"] != "windows11"


def seed_name(spec):
    return f"{spec['settings']['name']}-setup.iso"


class Draft:
    """Stands in for a VM that does not exist yet, so that gpu.prepare() can work out what will change. prepare() asks a connection for a VM,
    and this plays both parts: it answers for the new VM itself, and passes on the question which other VMs there are."""

    def __init__(self, xml, name, conn=None):
        """conn is the real libvirt connection. The other VMs matter, because each one has its own number on the private network."""
        self.xml, self.n, self.conn = xml, name, conn

    def lookupByUUIDString(self, _uuid):
        return self

    def UUIDString(self):
        """The uuid is chosen before the VM is made, so it is in the definition already."""
        return ET.fromstring(self.xml).findtext("uuid") or ""

    def isActive(self):
        return False

    def listAllDomains(self):
        return self.conn.listAllDomains() if self.conn else []

    def name(self):
        return self.n

    def XMLDesc(self, _flags=0):
        return self.xml


def card_plan(spec, devs=None):
    """The passthrough plan for the chosen cards and USB devices, or None. Raises GpuError when it cannot work."""
    usb = [dict(vendor=u["vendor"], product=u["product"]) for u in spec.get("usb") or ()]
    more = list(spec.get("devices") or ())      # drives, network cards and other hardware that is no graphics card
    if not spec.get("card") and not more:
        return dict(uuid=spec["uuid"], vm=spec["settings"]["name"], mode="switch", devices=[], usb=usb, no_video=False, hide_kvm=False) if usb else None
    devs = gpu.scan() if devs is None else devs
    cards = spec.get("cards") or ([spec["card"]] if spec.get("card") else [])
    if any(c not in devs for c in cards + more):
        raise gpu.GpuError("A chosen device is not in this computer any more.")
    whole = gpu.expand(devs, cards + more)[0]   # the whole IOMMU group of each. A group is handed over completely or not at all
    others = [d for d in gpu.gpus(devs) if d.addr not in whole]
    # Without a card for Ubuntu nobody would see the VM's virtual screen, so its desktop must not start there
    plan = dict(uuid=spec["uuid"], vm=spec["settings"]["name"], mode="switch", devices=whole, usb=usb, no_video=bool(cards) and not others, hide_kvm=False,
                vital=gpu.vital_now(devs, whole))       # the build screen warns about these and asks before anything is made
    if spec.get("picture"):
        w, h = map(int, spec.get("size", "3840x2160").split("x"))
        plan["window"] = {"mib": gpu.frame_mib(w, h), "size": f"{w}x{h}", "private": bool(spec.get("private"))}
    return plan


def way_of_start(plan, devs):
    """What taking the card means for the build: (restart, by_hand).
    restart: Ubuntu will leave the card alone, but its driver has it now, so a restart may be needed first. do_card() finds out for sure, as root.
    by_hand: Ubuntu needs the card itself, so starting the VM closes this desktop. The person does that, when their work is saved."""
    idle = gpu.idle_cards({**gpu.load_plans(), plan["uuid"]: plan}, devs)
    cards = [devs[a] for a in plan["devices"] if a in devs and devs[a].is_gpu]
    return any(d.addr in idle and d.driver not in ("", "vfio-pci") for d in cards), any(d.addr not in idle for d in cards)


# ------------------------------------------------ remembering

def path_of(uuid):
    return f"{FOLDER}/{uuid}.json"


def save(spec):
    """Write down how far the build is, so that it can go on after a restart of the computer. Only the person can read the file."""
    own_files.write_json(path_of(spec["uuid"]), spec, mode=0o600, folder_mode=0o700, aside=".tmp")


def forget(spec):
    if os.path.exists(path_of(spec["uuid"])):
        os.unlink(path_of(spec["uuid"]))


def half_installed(spec):
    """Whether the system in this VM began to install itself and didn't get to the end. Ubuntu then starts all the same, but only to a sign-in in text, without a desktop."""
    return bool(spec.get("installing")) and "install" not in spec["done"]


def without_desktop(spec):
    """Whether it is half installed and its screen shows only text until the end."""
    return half_installed(spec) and spec["system"].startswith("ubuntu") and bool(DESKTOPS[spec.get("desktop") or "ubuntu"][1])


def unfinished():
    """The builds that were begun and not finished. A file that cannot be read or lacks something is left out."""
    out = []
    for p in glob.glob(FOLDER + "/*.json"):
        try:
            with open(p, encoding="utf-8") as f:
                spec = json.load(f)
            spec["settings"]["name"], spec["done"], spec["uuid"]
            out.append(spec)
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return out


def cut_off(uuid):
    """The build of this VM when its system began to install itself and didn't get to the end, or None."""
    return next((s for s in unfinished() if s["uuid"] == uuid and half_installed(s)), None)


def gets_driver(uuid):
    """Whether this Ubuntu has just got its card, and nobody has seen it work yet. It may be installing the card's driver, see SETUP."""
    return any(s["uuid"] == uuid and s["system"].startswith("ubuntu") and bool(s.get("card")) and "card" in s["done"] for s in unfinished())


def boot_id():
    return gpu.read("/proc/sys/kernel/random/boot_id")


# ------------------------------------------------ doing it

class Build:
    """Carries out the steps, away from the window's thread. say(text) tells what happens now; root is a RootHelp."""

    def __init__(self, spec, host, root=None, say=lambda text: None):
        self.spec, self.host, self.root, self.say, self.stop = spec, host, root, say, False

    def run(self, on_step=lambda step, state: None):
        """Returns the step that waits for the person ("restart"), or None when all is done."""
        for step, title in steps(self.spec):
            if step in self.spec["done"]:
                on_step(step, "done")
                continue
            if self.stop:
                raise BuildError("Stopped.")
            on_step(step, "now")
            debug.log.info("Build %s: %s", self.spec["settings"]["name"], title)
            if getattr(self, "do_" + step)() == "wait":
                return step
            self.spec["done"].append(step)
            save(self.spec)
            on_step(step, "done")
        forget(self.spec)
        return None

    def _pool(self):
        return self.host.pool_for_new_disks(self.spec["settings"].get("pool", ""))

    def do_image(self):
        def progress(done, total):
            self.say(f"{done >> 20} of {total >> 20} MB")
        self.spec["image"] = image_of(self.spec["system"], progress, lambda: self.stop)

    def do_disk(self):
        """Make the VM's disk and the disc with the answers. A disk with that name is only replaced when an earlier try of this same build made it.
        Anyone else's stays, and the build stops."""
        s, pool = self.spec["settings"], self._pool()
        name = f"{s['name']}.{s['format']}"
        self._drop_volume(seed_name(self.spec))
        if not real_drive(self.spec):
            if name in pool.listVolumes():
                if not self.spec.get("disk_ours"):
                    raise BuildError(f"There is already a disk called {name}. Choose another name for the VM.")
                self._drop_volume(name)
            self.spec["disk_ours"] = True
            save(self.spec)
        if real_drive(self.spec):
            self._fill_drive()
        elif self.spec.get("image"):
            self.say("Copying the image")
            source, work = self.spec["image"], None
            if s["format"] != "qcow2":
                work = tempfile.mkdtemp(dir=CACHE)
                source = f"{work}/disk"
                subprocess.run(["qemu-img", "convert", "-O", s["format"], self.spec["image"], source], check=True, capture_output=True)
            try:
                self.host.upload_volume(pool.name(), name, source, s["size"], s["format"])
            finally:
                if work:
                    shutil.rmtree(work)
        else:
            self.host.create_volume(pool.name(), name, s["size"], s["format"])
        with tempfile.TemporaryDirectory() as work:
            make_disc(self.spec, f"{work}/disc.iso")
            self.host.upload_volume(pool.name(), seed_name(self.spec), f"{work}/disc.iso")
        self.spec.pop("password", None)         # the disc has it now, and goes away after the installation

    def _fill_drive(self):
        """The same for a real drive: Ubuntu's image goes onto it, over what is there. Windows only needs it to be free, because its own Setup erases it.
        That was approved before, see BuildPages.ask_drive(). It is refused when the drive came into use since then."""
        path = real_drive(self.spec)
        if not os.path.exists(path):
            raise BuildError(f"{path} is not there. Plug the drive in, then press Go on.")
        host_drives.refuse_other(path, self.spec["settings"].get("drive_mark"))
        if not needs_root_at_disk(self.spec):
            host_drives.refuse_used(path, hook=False)
            return
        if not self.root:
            raise BuildError("Writing to a real drive needs administrator rights. Press Go on.")
        self.say("Writing Ubuntu to the drive. That can take some minutes")
        self.root.ask("drive")

    def _free_drive(self):
        """Ubuntu's desktop may open a drive by itself as soon as it finds a file system there, above all one on USB. The VM could not start then."""
        path = real_drive(self.spec)
        if path:                                # the build can go on after a restart, and Windows Setup erases whatever drive it finds
            host_drives.refuse_other(path, self.spec["settings"].get("drive_mark"))
        for use in disk_use.ubuntus(path, "hard disk") if path else ():
            if disk_use.can_unmount(use):
                usb.eject(use.drives)

    def _drop_volume(self, name):
        pool = self._pool()
        if name in pool.listVolumes():
            pool.storageVolLookupByName(name).delete()

    def do_vm(self):
        if not any(d.UUIDString() == self.spec["uuid"] for d in self.host.open().listAllDomains()):
            self.host.define(self.spec["xml"])

    def do_install(self):
        """Start it and wait until the new system has turned itself off."""
        dom, win = self.host.dom(self.spec["uuid"]), self.spec["system"] == "windows11"
        began, said, fresh = time.monotonic(), "", not self.spec.get("installing")
        started = not dom.isActive()
        if not started:
            if not win and self._status(dom).startswith(FAILED):
                self._renew(dom)
                dom.reset(0)                    # its setup runs again from the start
                time.sleep(20)
        elif win and not fresh and not self._cut_off(dom):
            return                              # it ended while nobody watched
        else:
            self._free_drive()
            self.host.begin(dom.create, self.spec["uuid"])
        self.spec["installing"] = True
        save(self.spec)
        if win and started:
            self._start_disc(dom)
        ready, again = 0, started and not win and not fresh         # again: whether it may try once more by itself
        while dom.isActive():
            if self.stop:
                raise BuildError("Stopped. The VM itself keeps running.")
            now = "" if win else self._status(dom)
            if now.startswith(FAILED) and again:
                # An installation that was cut off goes on with the setup that it began with. An older one can't mend itself, and "Go on" had to be pressed twice, which nobody could know
                again = False
                debug.log.info("Build %s: %s It tries again with the setup of this version", self.spec["settings"]["name"], now)
                self._renew(dom)
                dom.reset(0)
                time.sleep(20)
                continue
            if now.startswith(FAILED):
                raise BuildError(now[len(FAILED):] + " The VM is still on, so you can look at its screen. Go on tries once more.")
            if now == DONE:
                ready += 1
                if ready == 12:                 # it was done before, and has been started again since
                    dom.shutdown()
            if win and time.monotonic() - began > 900 and self._untouched(dom):
                raise BuildError("Windows Setup has written nothing to the disk for 15 minutes, so it probably waits for you or does not find the disk. Look at the VM's "
                                 "screen, the VM is still on. If it asks for a driver, choose Load driver, then viostor, w11 and amd64 on the driver disc. Go on waits again.")
            said = ("Ready, turning off" if now == DONE else now) or said or (
                "Windows is installing. You can watch it on its screen." if win else "Starting for the first time")
            minutes = int((time.monotonic() - began) / 60)
            self.say(said + (f", {minutes} min so far" if minutes else ""))
            time.sleep(5)
        if self._cut_off(dom) if win else not ready:
            raise BuildError("The VM was turned off before it was finished. Go on starts it again.")

    def _start_disc(self, dom, tries=3, seconds=60):
        """Answer "Press any key to boot from CD" at the first start. It shows for a few seconds only, sooner or later."""
        drives = re.findall(r"<target dev=['\"](\w+)['\"] bus", dom.XMLDesc(0))      # its disk counts as well: a half installed Windows goes on from there
        self.say("Starting from the Windows disc")
        for n in range(tries):
            if n:
                dom.reset(0)                    # the moment was missed
            until = time.monotonic() + seconds
            while time.monotonic() < until:
                if self.stop:
                    raise BuildError("Stopped. The VM itself keeps running.")
                time.sleep(0.8)
                try:
                    if any(dom.blockStats(d)[1] > 40 << 20 for d in drives):
                        return                  # Windows Setup is being read from the disc
                    dom.sendKey(0, 100, [57], 1, 0)
                except libvirt.libvirtError:
                    if not dom.isActive():
                        raise BuildError("The VM was turned off before it was finished. Go on starts it again.") from None
        dom.destroy()
        self.spec["installing"] = False
        save(self.spec)
        raise BuildError("The VM did not start from the Windows disc, so nothing is installed. Go on tries again. "
                         "If it stops here once more, the disc file may be damaged.")

    @staticmethod
    def _untouched(dom):
        """Whether next to nothing was written to the VM's main disk since it was turned on."""
        root = ET.fromstring(dom.XMLDesc(0))
        dev = next(d.find("target").get("dev") for d in root.findall("devices/disk") if d.get("device", "disk") == "disk")
        return dom.blockStats(dev)[3] < 50 << 20

    @staticmethod
    def _cut_off(dom):
        """Whether it ended in another way than by shutting itself down."""
        return dom.state()[1] in (libvirt.VIR_DOMAIN_SHUTOFF_DESTROYED, libvirt.VIR_DOMAIN_SHUTOFF_CRASHED, libvirt.VIR_DOMAIN_SHUTOFF_FAILED)

    def _renew(self, dom):
        """Give the VM this version's setup before it tries again. It keeps the one that it began with, so a mistake in that would stop every further try, too."""
        try:
            # Beside the old one and then in its place at once, because the old one may run just now, and bash reads a script bit by bit. Without sync, the reset that follows would lose the file
            agent, path = guest.Agent(dom), "/usr/local/sbin/virtmenu-setup"
            agent.write(setup_script(self.spec).encode(), path + ".new")
            agent.run("/bin/sh", "-c", 'chmod 755 "$1.new" && mv "$1.new" "$1" && sync', "sh", path, wait=60)
        except (libvirt.libvirtError, gpu.GpuError, KeyError) as e:
            debug.log.info("The setup in %s could not be renewed, so it goes on with its own: %s", self.spec["settings"]["name"], e)

    def _status(self, dom):
        """What the setup in an Ubuntu VM is doing, once its guest agent runs."""
        agent = guest.Agent(dom)
        try:
            h = agent.call("guest-file-open", 5, path=STATUS, mode="r")
            data = agent.call("guest-file-read", 5, handle=h, count=4096)["buf-b64"]
            agent.call("guest-file-close", 5, handle=h)
            return base64.b64decode(data).decode("utf-8", "replace").strip()
        except (libvirt.libvirtError, KeyError, ValueError):
            return ""

    def do_clean(self):
        """The discs have done their work, but the driver disc stays in its drive. The small one holds the account, so it is deleted."""
        root = self.host.xml(self.spec["uuid"])
        devs = root.find("devices")
        for d in devs.findall("disk"):
            if d.get("device") == "cdrom" and (d.find("source") is None or d.find("source").get("file") != drivers.disc()):
                devs.remove(d)
        osel = root.find("os")
        for b in osel.findall("boot"):
            if b.get("dev") == "cdrom":
                osel.remove(b)
        self.host.define(root)
        self._drop_volume(seed_name(self.spec))

    def do_card(self):
        """Give the VM its graphics card. The root part does it, from the plan that the person approved. The number of this start of the computer is
        noted, so that it is clear later whether the restart has happened."""
        if not self.root:
            raise BuildError("Passing the card through needs your password. Press Go on.")
        out = self.root.ask("apply", self.say)
        self.spec["restart"] = "REBOOT" in out.split()
        self.spec["boot"] = boot_id()

    def do_restart(self):
        return "wait" if self.spec.get("boot") == boot_id() else None

    def do_start(self):
        dom = self.host.dom(self.spec["uuid"])
        if not dom.isActive():
            self.host.begin(dom.create)         # with the errors in plain words

    @staticmethod
    def shared_answer(plan):
        """Without the private network: does the helper write to the shared memory?"""
        try:
            m = picture_of(plan)
            before = m.state()
            time.sleep(2)
            now = m.state()
        except (OSError, ValueError, TypeError):
            return False
        return bool(now and (not before or now[0] != before[0]))

    def do_check(self):
        """Has the helper in the VM found something to show? The first start installs the card's driver, so this takes time."""
        plan = gpu.load_plans().get(self.spec["uuid"])
        dom, end = self.host.dom(self.spec["uuid"]), time.monotonic() + 1500
        seen = None
        while time.monotonic() < end and not self.stop:
            if not dom.isActive():
                raise BuildError("The VM turned itself off.")
            now = self._status(dom) if self.spec["system"].startswith("ubuntu") else ""
            if now.startswith(FAILED):
                raise BuildError(now[len(FAILED):] + " It is tried again at the VM's next start.")
            if now == DRIVER:                   # NVIDIA's driver can take longer than all the rest, and giving up here made people restart the VM in the middle of it
                self.say(DRIVER + ". Leave the VM on")
                end = max(end, time.monotonic() + 600)
                time.sleep(5)
                continue
            private = plan["window"].get("link")
            if version := guest.answers(dom) if private else self.shared_answer(plan):
                seen = version
                self.say("The helper answers. Waiting for the card's picture")
                try:
                    s = picture_of(plan).state()
                    if s is None or not s[6]:
                        return                  # the picture itself starts when a window looks at it
                except (OSError, ValueError, TypeError):
                    return
            else:
                self.say("Waiting for the VM. Its first start with the card also installs the card's driver")
            time.sleep(5)
        raise BuildError("The helper answers, but the card shows nothing. Is a monitor or a dummy plug connected to it?" if seen else
                         "The helper in the VM did not answer in time. Look at the VM's screen or the monitor on its card.")


# ------------------------------------------------ the part that needs a password

class RootHelp:
    """One process with administrator rights that can do nothing but the parts of one approved build, so that the password
    is asked once, at the beginning. It ends when this program ends."""

    def __init__(self, spec, edits):
        """Start the part with administrator rights. The password is asked for once here, and the program then waits for its orders, so that a long
        build does not ask again and again."""
        order = dict(plan=spec.get("plan"), edits=edits)
        if needs_root_at_disk(spec):            # named here, so that nothing else can be written later
            order["drive"] = dict(image=f"{CACHE}/{IMAGES[spec['system']][1]}", path=real_drive(spec), mark=spec["settings"].get("drive_mark"))
        self.process = permission.popen("build", stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.process.stdin.write(json.dumps(order) + "\n")
        self.process.stdin.flush()
        if self.process.stdout.readline().strip() != "HELLO":
            self.close()
            raise BuildError("The password was not entered, so nothing was changed.")

    def ask(self, what, say=lambda text: None):
        """Give an order and wait until it is done. Returns what was printed, and tells it to say line by line. An error there becomes a BuildError
        here."""
        out = []
        try:
            self.process.stdin.write(what + "\n")
            self.process.stdin.flush()
        except OSError as e:
            raise BuildError("The part with administrator rights has ended. Press Go on.") from e
        for line in self.process.stdout:
            line = line.rstrip()
            debug.log.info("root: %s", line)
            if line == "OK":
                return "\n".join(out)
            if line.startswith("ERROR "):
                raise BuildError(json.loads(line[6:]))
            out.append(line)
            if line not in ("REBOOT", "READY"):
                say(line.strip())
        raise BuildError("The part with administrator rights ended early. " + " ".join(out[-2:]))

    def close(self):
        try:
            self.process.stdin.close()
        except OSError:
            pass


def serve(lines, connect):
    """The other end of RootHelp, run by virtmenu-gpu as root. It knows its whole job from the first line."""
    order = json.loads(lines.readline(8 << 20))
    plan, edits, drive = order.get("plan"), order.get("edits") or {}, order.get("drive")
    if plan:
        plan = {**gpu.check_plan_input(plan)}
    if "xml" in edits:
        raise gpu.GpuError("The setup request is not valid.")
    print("HELLO", flush=True)
    while line := lines.readline(100):
        try:
            if line.strip() == "apply" and plan:
                print("REBOOT" if gpu.apply(plan, connect(), edits) else "READY", flush=True)
                gpu.remember_helper(plan["uuid"], bool(plan.get("window")), system=guest.likely_system(connect().lookupByUUIDString(plan["uuid"])))
            elif line.strip() == "drive" and drive:
                host_drives.write(str(drive["image"]), str(drive["path"]), connect(), drive.get("mark"))
            else:
                raise gpu.GpuError("That is not part of the approved plan.")
            print("OK", flush=True)
        except (gpu.GpuError, HostError) as e:
            print("ERROR " + json.dumps(str(e)), flush=True)
        except Exception as e:                  # say it, or the window would wait forever
            debug.log.exception("build")
            print("ERROR " + json.dumps(f"{type(e).__name__}: {e}"), flush=True)
