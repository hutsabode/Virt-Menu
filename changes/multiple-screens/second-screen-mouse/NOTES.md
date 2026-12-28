# Second-screen mouse, and Screenshot in full screen

Made against 1.28.1; checked that it also applies to the 1.28.2 source in wip (git apply).

1. **Mouse on the second screen (Linux helper 2.6.2).**
   - Measuring with the pointer went on after the desktop had said where its screens are. The mouse was wrong for about 40 seconds in the test. Measuring now stops at once and never overwrites the desktop's answer.
   - One screen that the desktop leaves out, or that is asleep under GNOME, no longer makes the helper throw away the places of all others.
   - `PICTURE_NEEDS` for Linux is 2.6.2, so older helpers are noticed.
   - The Windows helper is NOT changed and stays 2.6.1, the same file. Windows VMs need no new setup.
2. **Screenshot button** in the bar of full screen, for every display. The bar and labels go away first. Saves to Pictures, copies to the clipboard, and says so. What cannot be read from the VM is copied from the window, including the boot screen.
3. **F11**: no change. 1.28.0 left full screen and went back in when the key was held for 0.8 s (3 of 6 tries). 1.28.1 left it in every try.

## Tested
- 709 unit tests pass, 7 skipped.
- KDE and GNOME VMs with two screens: every aimed point exact on both, with the second one 32 pixels lower, the first one 300 lower (GNOME), and one switched off and on. For some seconds after a change the old places still count.
- Virt Menu's window under GNOME's compositor (mutter, Wayland, through XWayland): F11 after moves, clicks, right clicks on both screens, and the bar.
- Screenshot clicked in full screen (all screens, one screen, copied from the glass) and in the window, under openbox.

## Not tested
- The lit screen that the desktop does not use (branch in take_places/play), and a sleeping GNOME screen: no VM here gets into that state.
- A real NVIDIA card, RDP, the text console.
