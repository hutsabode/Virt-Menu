# Choose where each screen goes, for one VM

`choose-each-screen.patch` goes on 1.49.0 **after** `/mnt/project-files/meshcentral/levels/levels.patch`, because it imports `mesh_list.py` from there. No change to the helper.

## What it does
- The arrow beside Full screen has "Choose where each screen goes…" in place of "Full screen on several monitors…". It opens the drawn monitors with this VM's screens. The old form is gone; what was saved with it is used.
- Full screen then uses this computer's monitors and, by loans, monitors at other VMs' cards. The VM's desktop is arranged like the monitors until full screen ends (helper 2.9.0). A tick box on the page turns that off.
- The mouse goes over the edges as the monitors were placed, also onto monitors at VMs' cards and back. Upwards beside the middle of the edge, because the middle calls the bar.
- With several monitors chosen, "At the edge of full screen" is by default "the mouse goes on to the VM's own monitor". A choice of the person still wins.
- "Arrange all screens" shows MeshCentral as servers, groups, computers (mesh_list.py).
- Drawn monitors in a narrow window: the size is left out first, long names go on in a second line, and a tooltip has everything.

## Tested (GNOME 50, two simulated monitors, test VMs, a stand-in for the helper and the loans)
All unit tests. Whole program: dragging, full screen, places sent to the helper and put back, loans started, ended and started late, the mouse to the left, right and up onto such monitors and back,
a VM that is off, the automatic layout, the page for all VMs again, MeshCentral's levels with invented servers.

## Not tested
Real monitors and cards, real Windows, a real loan together with full screen, RDP with this page, real MeshCentral servers.
