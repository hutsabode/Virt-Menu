"""A full command prompt in a Windows VM: Windows' own OpenSSH Server, set up through the guest agent.

Only this computer gets through the VM's firewall, and the VM's key is read through the agent, so ssh never has to trust a stranger.
"""
import os
import re
import socket
import subprocess

from .gpu import GpuError
from .guest import Agent

FOLDER = os.path.expanduser("~/.local/share/virtmenu/ssh")
KEY = f"{FOLDER}/id_ed25519"
SHELL = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
SCRIPT = r"""
param([string]$From, [string]$Key)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
if (-not (Get-Service sshd -ErrorAction SilentlyContinue)) {
    Add-WindowsCapability -Online -Name 'OpenSSH.Server~~~~0.0.1.0' | Out-Null
}
Set-Service sshd -StartupType Automatic
Get-NetFirewallRule -Name 'OpenSSH-Server-In-TCP' -ErrorAction SilentlyContinue | Disable-NetFirewallRule
Remove-NetFirewallRule -Name 'VirtMenu-SSH' -ErrorAction SilentlyContinue
New-NetFirewallRule -Name 'VirtMenu-SSH' -DisplayName 'SSH for virtual-virtman' -Direction Inbound -Protocol TCP -LocalPort 22 -RemoteAddress $From -Action Allow | Out-Null
Start-Service sshd
$folder = Join-Path $env:ProgramData 'ssh'
$file = Join-Path $folder 'administrators_authorized_keys'
$old = if (Test-Path $file) { @(Get-Content $file) } else { @() }
if ($old -notcontains $Key) { Set-Content -Path $file -Value ($old + $Key) -Encoding ascii }
& icacls.exe $file /inheritance:r /grant '*S-1-5-32-544:F' /grant '*S-1-5-18:F' | Out-Null
'HOSTKEY ' + (Get-Content (Join-Path $folder 'ssh_host_ed25519_key.pub'))
"""


def accounts(dom):
    """Accounts that may sign in, administrators and whoever is signed in first."""
    look = ("$a = (Get-LocalGroupMember -SID S-1-5-32-544 -ErrorAction SilentlyContinue).Name | ForEach-Object { $_.Split('\\')[-1] }; "
            "Get-LocalUser | Where-Object Enabled | Sort-Object @{e={$a -notcontains $_.Name}}, @{e='LastLogon'; Descending=$true} | ForEach-Object Name")
    code, out = Agent(dom).run(SHELL, "-NoProfile", "-NonInteractive", "-Command", look)
    if code:
        raise GpuError("Windows did not list its accounts. " + out[-300:])
    return [x.strip() for x in out.splitlines() if x.strip()]


def options(uuid):
    return ("-i", KEY, "-o", "IdentitiesOnly=yes", "-o", f"HostKeyAlias={uuid}", "-o", f"UserKnownHostsFile={known(uuid)}", "-o", "StrictHostKeyChecking=yes",
            "-o", "ServerAliveInterval=15", "-t")


def known(uuid):
    return f"{FOLDER}/{uuid}.known"


def host_key(out):
    m = re.search(r"^HOSTKEY (ssh-ed25519 [A-Za-z0-9+/=]{60,80})\b", out, re.M)
    if not m:
        raise GpuError("Windows did not turn on its SSH server.\n" + out[-600:])
    return m[1]


def set_up(dom, uuid, user, addresses):
    """Set up Windows' own SSH server, so that the terminal can be a real one. user: whose account gets the key. addresses: the VM's.

    The key is made for this only, and the VM accepts it only from this computer. The VM's own key is read through the guest agent and noted
    down, so that no other machine can pretend to be the VM."""
    if not addresses:
        raise GpuError("The VM has no network address, so this computer cannot reach it over SSH.")
    os.makedirs(FOLDER, mode=0o700, exist_ok=True)
    if not os.path.exists(KEY):
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "virtmenu", "-f", KEY], check=True, capture_output=True)
    with open(KEY + ".pub") as f:
        public = f.read().strip()
    with socket.socket(socket.AF_INET6 if ":" in addresses[0] else socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect((addresses[0], 22))           # sends nothing, but shows which of our addresses the VM sees
        mine = s.getsockname()[0]
    agent, path = Agent(dom), r"C:\Windows\Temp\virtmenu-ssh.ps1"
    agent.write(SCRIPT.encode(), path)
    try:
        code, out = agent.run(SHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", path, "-From", mine, "-Key", public, wait=1200)
    finally:
        agent.run(r"C:\Windows\System32\cmd.exe", "/c", "del", path, wait=20)
    if code:
        raise GpuError("Windows could not set up its SSH server.\n" + out[-600:])
    with open(known(uuid), "w") as f:
        f.write(f"{uuid} {host_key(out)}\n")
