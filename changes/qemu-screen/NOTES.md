# QEMU Screen: the VM's screen straight from QEMU, from power-on
Patch against 1.54.1 (`virtmenu-source.tar.gz`, sha256 25fb621f...). Apply with `patch -p1`. The version number and the helper are unchanged.
**New dependency:** `qemu-system-modules-opengl` (in `debian/control`). It holds QEMU's `ui-dbus` module. Without it a VM that has the line can't start.

- `qemu_line.py`: the line in a VM's definition, `<graphics type="dbus" p2p="yes"/>`. It listens on no network port and works beside SPICE and VNC.
- `qemu_screen.py`: takes picture, mouse and keys through that line. QEMU gives it to one program only, so everything in Virt Menu that shows a VM shares one `Feed`.
  A VM without the line (running already, or on another computer) is shown with libvirt's single pictures, and keys go through QEMU's monitor.
- `qemu_pane.py`: the display in the window. The sound comes over SPICE when the VM has that.
- "QEMU Screen" is a button for every VM, after Direct Access. It opens by itself only for a VM without a passed-through card, and a display chosen earlier stays chosen.
  RDP no longer takes over by itself on those VMs.
- `launch()` adds the line, without a question, to a VM without a card when it is started from Virt Menu. New VMs get it, too. "Single pictures only..." takes it out for good (`no_line`).
- Arrange and Set Screens (`wall_windows.py`, `lend.py`, `lend_pages.py`): the line first, then VNC, then single pictures. The arranged VM needs no helper. A VM with a card at whose monitors it shows still does.

Tested: unit tests (only known failures: 1 in test_assistant, 1 in test_identify, 2 in test_share_foreign, the same without the patch; test_wheel fails now and then without it, too);
the real window with real VMs, from the BIOS on, SPICE and VNC off, off and on again in and out of sight, arranged on a monitor of this computer; Ubuntu 26.04 with AppArmor on, which needs no rule;
the package builds.
Not tested: Windows in the VM, a passed-through card, a monitor at another VM's card with a real helper (only that the right picture source is chosen), another computer, 3D in the VM, Wayland,
sound, installing the package, creating a VM through the form (only that the same virt-install call makes a VM that starts).
