# Mouse and keyboard for VMs, in place of Deskflow

`share-input.patch` fits the source of Virt Menu 1.8.9 (`patch -p1` cannot do the binary parts: use `git apply share-input.patch` in the
folder `virtmenu`). It does not change the version of Virt Menu. Both helpers are in the patch and in `bin/`, version 2.1.0 for Windows and Linux.

## What is new
- Ubuntu: `virtmenu-share` runs in the background per user (share.py, share_agent.py, share_input.py). It takes the mouse at the edge of the screen
  through the desktop's InputCapture portal and libei. New packages: libei1 and xdg-desktop-portal.
- Virt Menu: the page "Mouse and keyboard" of each VM (share_pages.py), `virtmenu-gpu share UUID` and `share-off UUID`.
- `/etc/virtmenu/share.json` holds the VMs that have a card on the private network for this. `link_network`, `take_link` and `remove_window` respect it,
  so the picture and the mouse use one card, and undoing one keeps the card for the other.
- Helper: a third part, `share`, beside `run` and `stills`. TCP port 48055 of the computer. Picture and stills did not change on the wire.
- The helper has one version number for both systems again. tests/test_helper.py follows that.

## For shared-helper (I did not touch it)
Copy `bin/`, the patch's `helper/` sources and SHA256SUMS there. For NOTES.md: "2.1.0: the part `share` receives the computer's mouse and
keyboard from Virt Menu, and copied text. All Shot needs no change."

## Tested
- Real GNOME 50 (Ubuntu 26.04) without a monitor: crossing, dragging, wheel, repeating keys, Scroll Lock, two VMs, a VM that hangs, refusal.
- libvirt 12 with a running VM: the card is added without a restart, gets its address, the helper connects, the mouse crosses, and all of it goes away again.
- Linux helper with Ubuntu's kernel; copied text with KWin 6.6.4. Windows helper under Wine 10, as program and as service.
- 495 tests pass. One in test_assistant.py fails in my test system, also without the patch.

## Not tested
Real Windows 11 and Defender, KDE's desktop with the real mouse, real monitors, the Set up button from start to end with a real VM's disk.

## If Defender objects to the Windows program
`guest.our_version` reads the version from the file, so the old 2.0.1 program can stay in the package. Then Windows VMs have no shared mouse, and Ubuntu
VMs do. tests/test_helper.py and the hash in README.md need the old state in that case.
