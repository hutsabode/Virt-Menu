# Depth Gadget

The Amiga's front/back button, for Ubuntu (GNOME 46 or newer) and Windows 10 and 11. Each click sends the window in front to the back, and the next window of that screen is in front
and has the keyboard. The order stays the same, so clicking on and on goes through all windows and starts over.

- **Upper right corner of every screen.** In GNOME it is at the right end of the top bar. Elsewhere it is left of the buttons of full-size windows, so it covers none of them. It needs no bar.
- **Window list.** In the Windows taskbar, in Dash to Panel, and in GNOME's Window List.
- **Full-screen programs** take part. The button shows when the mouse is at its place.
- Minimized windows, and those that are always on top, are left out. A dialog goes with its window.
- **Right-click** the button for the settings, with *Debug report* and *Copy*.

## Install and remove
- Ubuntu: `sudo apt install ./depth-gadget_1.0.0_all.deb`, then sign out and in once. Remove: `sudo apt remove depth-gadget`.
- Windows: start `Depth Gadget.exe`. It starts with Windows from then on, from where the file is. Remove: untick *Start with Windows*, press *Quit*, delete the file.
  It has no paid signature, so Windows may warn about it. To move windows of programs that run as administrator, it has to run as administrator, too.

## Build
`linux/build.sh` and `windows/build.sh`, both on Linux. `linux/tests` is for a simulated Ubuntu 26.04, `windows/test.c` for a real Windows (GitHub runs it).
