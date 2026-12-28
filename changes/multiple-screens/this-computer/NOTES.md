# This computer as a stop on the way round the screens

`this-computer.patch` goes on wip/next-source.tar.gz (1.42.0). Program only: the helpers in the VMs are unchanged.

## What it does
- Pause, the wheel click and Ctrl+F11 go VM, VM, this computer, then the first VM again. At this computer's turn Virt Menu is minimized,
  so its real desktop shows. Full screen is kept for the way back.
- On the desktop, Pause (or the key that was chosen), Ctrl+F11 and Ctrl+Super+F11 lead back. These are GNOME custom shortcuts. They exist only while
  Virt Menu runs and is not in front. A shortcut the person already has is never replaced: the page names it, and the others still work.
- The wheel click is not taken on the desktop.
- Tick box under Computer > Virt Menu itself > Next VM: "This computer is one of the stops". On at the start.
- GNOME's overview is closed on the way back, because GNOME brings no window back while it is open.
- A minimized window no longer counts as filling the monitor, so mouse sharing works at the edges while the desktop shows.

## For other parts
- `Here.extra_stops()` in virtmenu/here.py gives more stops: a list of (page, name, on). MeshPages overrides it, so it must stand before Here in App's bases.

## Tested
GNOME Shell with its own shortcut service, in a test system: SPICE, VNC and RDP, window and full screen, another program in front, a shortcut of the
person's own on Pause, the tick box, closing, the overview open. Unit tests: 404, 383 and 337 passed. With a display: 26 passed.

## Not tested, and known limits
- A real computer. Direct Access with a real picture. MeshCentral's patch together with this one.
- KDE and other desktops on this computer: no shortcut is made there, so the way back is the dock or task bar. The page says so.
- On an empty desktop without the desktop icons extension, GNOME gives the keys to nobody while Virt Menu still counts as active. Then the shortcut is
  not made. Ubuntu has that extension on, so this should not happen there.
- After a crash the shortcuts stay until Virt Menu starts again. They do nothing in the meantime.
