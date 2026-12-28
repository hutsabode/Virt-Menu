# Arrange all screens

`arrange-all-screens.patch` goes on top of `../like-this-computer/like-this-computer.patch`, which goes on 1.48.0.
No change to the helper: it uses 2.9.0 from that patch. With an older helper, monitors at VMs' cards are told apart by VM and connector.

## What it does
Computer, "Arrange all screens" (also the last entry of the arrow beside Full screen, and links on the pages about monitors).
Above: a grid with all monitors. This computer's own stand as in its display settings and follow changes. Those at VMs' cards wait beside
the grid until they are dragged in; the place is remembered by the monitor's serial data. Below: every VM's screens, this computer's
desktop, MeshCentral computers. Drag one onto a monitor, or click it and then the monitor. Show starts all, F11 or the bar ends all.
Arrangements can be saved by name.

## New files
wall.py (the reckoning, no GTK), wall_board.py (the drawn grid and rows), wall_windows.py (the full screen windows), wall_pages.py (the page), tests/test_wall.py.
Settings are in config.json under "wall".

## Also fixed
glass.py: closing one GL area no longer deletes GL objects of another area.

## Tested (GNOME 50 on two simulated monitors, test VMs with QEMU)
- All unit tests: no failures.
- Dragging, click and click, two VMs at once (VNC and Direct Access), two screens of one VM, keyboard follows the mouse, the bar, F11,
  a VM that is off and comes on, a display that ends and comes back, saving, quitting.
- Monitors moved, taken away and brought back in the display settings, with the page open and while showing.
- The automatic layout of like-this-computer.patch again, with this on top.
- After the last whole-program run only one caption changed ("into place").

## Not tested
- Real monitors, real passthrough cards and real Windows.
- A real picture on a monitor at a VM's card from this page. Only the calls to lend.py were checked, with a stand-in.
- MeshCentral on a monitor.

## Known limits
- SPICE shows a VM on one monitor at a time; the second one says so and suggests VNC.
- RDP does not work here yet, nor does MeshCentral on a monitor at a VM's card.
