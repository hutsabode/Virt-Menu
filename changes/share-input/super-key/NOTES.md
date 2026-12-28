# The Super (Windows) key in Virt Menu's own picture of a VM

`super-key.patch` is against the source of 1.11.0 in `virtmenu/wip/next-source.tar.gz`. It changes `virtmenu/displays.py` and
`virtmenu/picture.py` and adds `tests/test_hold_keys.py`. The helper does not change.

**Fault.** With the VNC picture or the direct picture (PicturePane), KDE around the window acted on Super as well. Press 1 went to the VM and
opened KDE's own menu, which took the keyboard. Press 2 only closed that menu. Press 3 worked again. SPICE's widget was fine.

**Fix.** `HoldKeys` takes the keyboard (GDK seat grab) while the pointer is over the picture and the picture has the focus. It gives it back
when the pointer leaves, when the picture loses the focus, or when another window becomes the active one. That last check runs five times
a second while the keyboard is held, because XWayland does not report the change during a grab. gtk-vnc's own grab is replaced by it.

**Tested** with KWin and Plasma 6.6 on a virtual screen, Virt Menu's panes through XWayland as in the program. VNC: 6 of 6 presses reached QEMU
(before: every second), and the direct picture's all left for the VM. A click on the desktop or on KDE's start button gave the keyboard back.
XWayland left out some "pointer left" events here, also without this change. Then the keyboard stays with the picture until a click
elsewhere. A click on an empty part of KDE's panel does not count, because the window stays active.

**Not tested:** GNOME around the window (its `xwayland-allow-grabs` is off by default, so the fault probably remains there), RDP, a real nested
VM, real hardware. Whether the owner's inner VM was shown over VNC or as the direct picture is not known.

## Known and not fixed: the mouse two VMs deep

The owner asked to stop with this case, so nothing was changed. If the first VM (KDE) shares its mouse on to an inner VM while it gets its own
from the computer outside, our Linux helper moves the pointer with absolute positions. KWin 6.6 gives those a movement of zero
(`processMotionAbsolute`), so the inner VM's edge is never pushed and the first VM stays without clicks and keys until the capture ends.
This is from KWin's source and a test on the edge, not from the owner's computer. SPICE's picture of a VM without a tablet also keeps the
mouse, until left Ctrl and left Alt. A fix would have the helper tell the computer outside that the mouse is further in, which then sends
relative moves, and end the capture when the mouse leaves the first VM.
