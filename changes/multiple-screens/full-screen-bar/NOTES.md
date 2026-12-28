# The bar in full screen reaches across the screen, and its buttons stay in place

Patch against the merged 1.34.0 (`wip/next-source.tar.gz`, sha256 a879b344...), which already holds `../helper-version/`.

## What it changes
- The bar is as wide as the screen. VM's name on the left (cut off when long, tooltip has all of it), the same buttons in the middle, the VM's screens on the right.
- Ctrl+Alt+Delete is always there, and grey for a display that takes no keys. Before, it was left out and the other buttons moved.
- One bar serves until full screen ends (`FullScreenTab.follow()`). Before, each Next VM made a new one that dropped in from the edge again.
- It still drops down when the mouse touches the middle of the top edge, or rests at the edge elsewhere. It stays while the mouse is anywhere on it.
- When the names of the screens do not fit, they become All, 1, 2, 3, with the whole name as a tooltip.

## Tested
- In a real window (1600 x 1000, Xvfb with openbox): Next VM pressed 7 times without moving the mouse, through 3 VMs with a short and a very long name.
  All buttons at the same pixel each time, bar never gone. F11, Ctrl+F11, resting at the edge and leaving the bar work. Four screens, and a display without keys.
- All unit tests, on 1.34.0, as was the window test above.

## Not tested
- SPICE, VNC and RDP displays (the pressing was done with Direct Access), other monitor sizes, and a GNOME desktop with Wayland.
