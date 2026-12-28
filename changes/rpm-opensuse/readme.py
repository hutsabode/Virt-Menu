"""Puts openSUSE into the Install section of README.md and corrects what it says about SELinux:  python3 readme.py README.md
A script and not a patch, because the section names the version, which changes with every release."""
import re
import sys

path = sys.argv[1]
with open(path, encoding="utf-8") as f:
    text = f.read()
rpm = re.search(r"sudo dnf install (.*)", text)[1]          # the names of the two files, with the version of now
a, b = text.index("Use `dnf`, not `rpm -i`"), text.index("Log out and back in once, then open")
new = f"""Use `dnf`, not `rpm -i`: it fetches what Virt Menu needs from Fedora.

SELinux stays on. Fedora 45 lets the script run that hands a graphics card to a VM and takes it back. Should a system block it, the installer adds a small rule of its
own, `virtmenu`, and says so. Removing Virt Menu takes the rule out again. The first RPMs, from 1.58.0 on, turned on SELinux's switch `virt_hooks_unconfined`. That was
not needed, and updating turns it off again.

On openSUSE Tumbleweed and Leap 16:

    sudo zypper install --allow-unsigned-rpm {rpm}

These are the same files as for Fedora. They carry no signature, which is why zypper needs that option.

On all of them:

"""
with open(path, "w", encoding="utf-8") as f:
    f.write(text[:a] + new + text[b:])
