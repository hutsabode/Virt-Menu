hide-pointer.patch, on 1.66.0. Only on the computer with the mouse, no change to the helper.

The owner: "on the left screen border when the mouse travels into the adjacent screen can we make it disappear from all screens it is not on".
Mutter leaves its pointer standing at the edge while the mouse is captured and has no order for hiding it. virtmenu/share_cover.py puts a small
window that cannot be seen under it, with a blank cursor. It belongs to virtmenu-share, so the pointer is back when that program ends or is killed.

Tested on GNOME Shell 50 (headless, one 1920x1080 monitor) with two real Deskflow clients: screenshots at all four edges with and without the
patch, over the panel, over an X11 and a Wayland window in full screen, Super+Shift+Escape, kill -9 of the agent. Not tested: real monitors, scaling
(only a unit test of the numbers), the way over the desk arrangement (same code path, unit tests only), other desktops.
