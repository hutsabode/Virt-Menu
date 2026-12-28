# Only the card's screens (on top of 1.38.0)

Once the graphics card shows a picture, the VM's desktop uses only the card's screens. The virtual screen still shows the start of the VM.
The menu beside "Full screen" has two new entries for every VM with Direct Access, to use the virtual screen as well or not (`both_screens` in config.json).
The line "The VM's desktop also uses the virtual screen" now only comes when that is so. Before, it came for every VM whose virtual screen was on.

New helper 2.6.6 for Windows and Linux: `IN_ONLY`, `PIC_CAN_ONLY`. The patch holds both programs. Windows was built with Ubuntu 26.04's
compiler, Linux with zig. An older helper goes on working: nothing is sent to it, and the line asks to renew it only when the desktop really
uses both screens. A VM gets the new helper with Add Deskflow or the helper disc.

The old key `keep_screen` is no longer read. It was often set only to get rid of the wrong line.

## Tested
- Test VMs with KDE (KWin), GNOME (mutter) and Xorg with openbox: only the card, both again, only the card. On Xorg with two screens one above the other and the virtual one beside them. The simulated card vkms stood in for the real one.
- The real Direct Access display against the KDE VM: by itself after 7 seconds, both and back again through the menu's functions.
- All unit tests, with new ones for the line and for what the helper is told.

## Not tested
- Windows: the program compiles, but detaching and bringing back a screen has never run, neither on real Windows nor under Wine.
- A real card. The way back when the card loses its last monitor. The change from the login screen to the desktop.
- All Shot with this helper.
