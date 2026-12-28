# The wheel click on this computer's desktop goes to the next VM

For the version after 1.44.0. Applies on top of `next-vm-2.patch` (1.44.0).

- New: `virtmenu/wheel_root.py`, a root service that uses only the standard library. While Virt Menu runs but isn't in front, it changes the kernel's key table of each
  USB or Bluetooth mouse, so that the button under the wheel is a key without a meaning. It sends Virt Menu one byte per click.
- Moving, scrolling and the other buttons never pass through it. The click comes back when the connection ends, when the service ends or is killed, and at its start.
- New tick box (off at first) under Computer > Virt Menu itself > Next VM, with a note when it is ticked. The first time asks for the password.
- `virtmenu-gpu wheel on|off` writes or removes `/etc/systemd/system/virtmenu-wheel.service`. Only the person who turned it on may connect.
- `postinst` restarts the service on an update if it is there; `prerm` removes it with the package. `build.sh` needs no change (`virtmenu/*.py`).
- While the shared mouse is on another computer or in a VM, the click is not taken.

Tested: real kernel 7.0 in a VM with USB test mice and libinput (only the wheel click disappears; a mouse plugged in later; closing while the wheel is down; service
ended and killed); the real unit under systemd (another user is refused); the whole round in GNOME Shell in the window and in full screen, where the service was a
stand-in that sent the clicks; unit tests, 7 new ones.
`test_the_port_can_change` failed once in the full run and passed 4 of 4 times alone, with and without this patch: it picks a free port that a parallel test can take.

Not tested: a real computer and mouse, Bluetooth, PS/2 (may have no such table; then the click stays with the desktop), the password dialog itself, installing the .deb.
Unticking the box leaves the service there, idle, so that ticking it again needs no password. `sudo virtmenu-gpu wheel off` removes it.
