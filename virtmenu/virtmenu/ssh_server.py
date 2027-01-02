"""Lets the other computers show the VMs of this one: its own SSH server, and the account virtmenu. It runs as root, from virtmenu-gpu share-vms."""
import os
import shutil
import subprocess

from . import distro, reach, ssh_there
from .gpu import GpuError, log

PAIRING = 24811                                 # the same as pairing.PORT, which can't be used here: root's part does without the connections of the desktop
PAIRING_NETS = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10")
PAIRING_NOTE = "/etc/virtmenu/pairing"          # is there once the port was opened with the person's yes


def _ok(*cmd):
    return subprocess.run(cmd, capture_output=True, check=False).returncode == 0


def turn_on():
    """Install the server where it is missing, start it now and at every start of the computer, and let it through a firewall that is on."""
    if not shutil.which("sshd", path="/usr/sbin:/usr/bin:/sbin:/bin"):
        log("Installing the SSH server")
        if distro.family() == "debian":         # old lists name packages that the servers no longer have
            subprocess.run(["apt-get", "update", "-q"], check=False)
        subprocess.run(distro.install_command("openssh-server"), check=True, env=dict(os.environ, DEBIAN_FRONTEND="noninteractive"))
    unit = next((u for u in ("ssh.service", "sshd.service") if _ok("systemctl", "cat", u)), "")
    if not unit:
        raise GpuError("The SSH server is installed, but this system has no service for it.")
    log(f"Starting {unit}")
    subprocess.run(["systemctl", "enable", "--now", unit], check=True)
    if shutil.which("ufw") and b"Status: active" in subprocess.run(["ufw", "status"], capture_output=True, check=False).stdout:
        log("Letting SSH through Ubuntu's firewall")
        subprocess.run(["ufw", "allow", "22/tcp"], check=True)
    if shutil.which("firewall-cmd") and _ok("firewall-cmd", "--state"):
        log("Letting SSH through the firewall")
        subprocess.run(["firewall-cmd", "-q", "--permanent", "--add-service=ssh"], check=True)
        subprocess.run(["firewall-cmd", "-q", "--reload"], check=True)


def pairing_port(on):
    """Let the question for a code through a firewall that is on, or no longer. See pairing.py. Without this, computers can still be connected with a login.

    Only for the networks that pairing.is_local() answers: at home, in a company, and those of a VPN such as Tailscale. The note at the end says that the person agreed,
    because the window may not read the rules of the firewall. It is also written when none is on, since that is the same decision."""
    ufw = shutil.which("ufw") and b"Status: active" in subprocess.run(["ufw", "status"], capture_output=True, check=False).stdout
    firewalld = distro.firewalld()
    if ufw or firewalld:
        log(f"{'Letting' if on else 'No longer letting'} port {PAIRING}, for connecting with a code, through the firewall, for local networks only")
    for net in PAIRING_NETS:
        if ufw:
            r = subprocess.run(["ufw", *([] if on else ["delete"]), "allow", "from", net, "to", "any", "port", str(PAIRING), "proto", "tcp"], capture_output=True, text=True, check=False)
            if on and r.returncode:
                raise GpuError(f"The firewall did not take the rule: {(r.stderr or r.stdout).strip()}")
        if firewalld:
            wrong = distro.firewall_rule(on, PAIRING, net)
            if on and wrong:
                raise GpuError(f"The firewall did not take the rule: {wrong}")
    if on:
        os.makedirs(os.path.dirname(PAIRING_NOTE), exist_ok=True)
        with open(PAIRING_NOTE, "w", encoding="utf-8") as f:
            f.write("virtual-virtman may be asked for a code by other computers, see its page Connect.\n")
        os.chmod(PAIRING_NOTE, 0o644)
    elif os.path.exists(PAIRING_NOTE):
        os.unlink(PAIRING_NOTE)


def share_vms(on, public=""):
    """Turn that on or off. public: the public key of the desktop here, which is let into the account. So virtual-virtman can change the rest without root from then on,
    in the same way as on every other computer, see connect.share()."""
    ssh_there.SEE = lambda kind, text: log({"cmd": "# ", "out": "  "}.get(kind, "") + text)      # the window shows what this prints
    try:
        if not on:
            ssh_there.drop_account()
            if reach.settings().get("near"):    # that door was opened for those computers. A login for other viewers is another matter and stays
                reach.close(near="forget")
            pairing_port(False)
            log("The account virtmenu is gone. The other computers can't log in to it any more. The SSH server goes on running.")
            return
        turn_on()
        pairing_port(True)
        got = ssh_there.do({"mend": True, "account": {"allow": [public], "desk_key": public}})
        if got.get("trouble"):
            raise GpuError(got["trouble"][1])
        log("The other computers can log in as virtmenu now, each with its own key")
        try:                                    # so that one click on this computer's line there shows its screen, with nothing left to set up
            if reach.settings().get("near") is False:
                log("This computer's own screen stays hidden from them, because that was turned off here")
            else:
                reach.near_on()
        except GpuError as e:                   # the VMs are shared all the same, and that is what was asked for
            log(f"This computer's own screen can't be shown to them yet: {e}")
    except ssh_there.Trouble as e:
        raise GpuError(str(e)) from e
