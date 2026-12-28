# RDP and VNC show the VM's main screen

`main-screen.patch` fits Virt Menu 1.25.1 (`wip/next-source.tar.gz` of 24 December, 15:52). Apply it with `git apply --3way`.
It is meant for the version after the one that is being made now. `bin/` has the two helpers, version 2.6.0, which are also in the patch.

## What changes

- **VNC**: for a VM with its own graphics card, the button shows the simulated screen until the VM sends its main screen, then that one. The helper in the VM speaks VNC
  (`helper/vnc.c`) and calls Virt Menu (`virtmenu/main_screen.py`), so nothing in the VM listens. With an older helper, the note offers **Set it up…**.
  VMs without a card of their own keep QEMU's VNC, because the simulated screen is their main one.
- **RDP, Ubuntu**: shares the main screen of whoever is signed in, with a generated password that is kept in the keyring. Before, it opened a separate sign-in,
  which refused while the same person was signed in.
- **RDP, Windows Pro**: the same mechanism as before.
- **Faults of ours that this repairs**: the RDP button showed the password form although the password was saved. The first address of a VM could be one of its inner networks, such as
  Docker's, which leads nowhere. A shared RDP screen was cut off in the window. The helper did not follow when the main screen changed from the second to the first one.
- A setup screen for RDP and VNC can sit on `main_screen.connect()`, `main_screen.set_up()` and `rdp_inside.turn()`. None of them needs the window.

## When merging

- `RdpPane.source_size()` now returns a size for Ubuntu, so the area takes the picture's shape. Windows still returns None.
- New texts say "Direct GPU Access". Rename them with the rest.
- `desk_note()` has a new branch for VNC, and `VmDesk.forget()` closes an unused connection.
- `guest.PICTURE_NEEDS` is unchanged on purpose: Direct GPU Access doesn't need 2.6.0.
- All Shot shares the helper: `shared-helper/` needs the new source and binaries at release.

## Checked

On an emulated Ubuntu 26.04 VM with GNOME and two screens, with the program window on libvirt's test driver:
VNC with picture, mouse, keyboard, change of resolution and of the main screen, helper stopped and started, **Set it up…** from the old helper, signing in and unlocking the screen;
RDP on, off, with the mouse, after a restart of the VM, and with a locked screen. All tests ran: 3 fail, and the same 3 fail on the unmodified 1.25.1 in that test system
(`test_a_disc_whose_list_of_editions_is_empty_is_called_damaged`, `test_editions`, `test_dragging_in_the_grid`).

The Windows helper ran under Wine: it called, sent the picture and moved the pointer.

## Not checked

- Real Windows, and typing over VNC in Windows. Wine's Notepad did not take the focus in the test.
- A real passed-through card, and a real libvirt network.
- KDE and other desktops. RDP can't be turned on there by Virt Menu, as before.
