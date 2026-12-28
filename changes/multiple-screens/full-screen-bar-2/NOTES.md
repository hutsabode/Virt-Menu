# The bar in full screen: angled ends, smooth, and steady between monitors

Patch against the released 1.34.0 (`wip/next-source.tar.gz`, sha256 afb18617...). Only Virt Menu itself changes, no helper.

## What was wrong
- With Wayland, X11 programs stop hearing of the pointer when it goes to another monitor, and go on seeing it where it left. That could be the
  top edge, so the bar stayed out. It now asks the X server whether the pointer is over any window (`pointer_here()`).
- One look at the wrong time was enough to turn the bar round. Now each change needs the pointer to stay for a moment (class `Drop`).
- The window itself was moved in from above, in 4 steps, over a monitor that stands there. Now it stands still and the bar slides inside it.
- The wide bar covered the VM's own menus and stayed while the mouse was near them. Now only the middle of the edge calls it,
  and it goes when the mouse rests beside its buttons.

## What it looks like
- It ends 48 pixels before each edge, with angled ends. Clicks beside the ends go to the VM. The buttons in the middle never move.

## Tested
- GNOME's compositor (mutter 50.1, Wayland, window through Xwayland) with two monitors, moving the compositor's own pointer.
  Side by side: 1.34.0 kept the bar out in 8 of 8 crossings, now it goes in all 8. One above the other: 1.34.0 moved the bar when the mouse passed slowly and
  stopped just above. Now it stays still, and it comes when the mouse is held at the edge.
- Real window on Xvfb: Next VM 7 times without moving the mouse, short and long names, four screens, display without keys, F11, Ctrl+F11.
- All unit tests, new ones for `Drop` included.

## Not tested
- SPICE, VNC and RDP with this patch, a real graphics card on the host, monitors with display scaling.

# Addition: short-screen-buttons.patch

Apply after `full-screen-bar-2.patch`. The owner chose the short buttons (All, 1, 2, 3) for every VM, instead of only where the long names do not fit.
The tooltip has the whole name, such as "Screen 1, main". Tested in the same window test and with all unit tests.
