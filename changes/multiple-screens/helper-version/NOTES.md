# Which helper really runs, places from the other screens, and X11 desktops

One patch against 1.33.0 (`wip/next-source.tar.gz`, sha256 c6b11937...). It CONTAINS `x11-desktops.patch`, so do not apply that one as well.

## What it changes
- Virt Menu asks the running helper for its version (private network, or the Linux helper's log) and no longer relies on its own note.
  The note missed helpers from the disc and from All Shot: The owner's VM runs 2.6.3 while the note said 2.6.0.
- Below the screen, on the page of Direct Access and in the advice: which helper runs and which one is needed, the same for every VM.
  With an old helper, "Set up again" and "Insert the helper disc" are offered. It is written to the log and the Debug report, too.
- Linux helper 2.6.5: when the pointer cannot be followed on a real monitor, its place is worked out from the others.
  It also asks X11 desktops for their layout (see `../x11-desktops/NOTES.md`).
- `PICTURE_NEEDS` stays at 2.6.4 for Linux, so nobody has to renew a 2.6.4. The Windows helper is unchanged.

## Tested
- All unit tests, new ones included (version from the network, from the log, against a wrong note, and the place of the LG with the user's numbers).
- KDE test VM with the measurement of the second monitor made to fail on purpose: its place was worked out and logged.
- X11 test VM with the user's exact layout, in the window and in full screen: right-click menus open at the pointer on both screens.

## Not tested
- A real NVIDIA card. The new line below the screen in a complete Virt Menu window with a real old helper (only by unit test).
- XFCE, Cinnamon and MATE themselves.

## Release note
Say that Virt Menu now shows which helper a VM runs and which one it needs.
