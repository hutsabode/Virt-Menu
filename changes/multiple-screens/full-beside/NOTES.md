# Full screen opens beside the main monitor
For the source of 1.57.0. Files: spread.py, screens.py, core.py (one setting, full_on), README.md, tests/test_spread.py.

## What it does
- A VM's full screen on one monitor opens on another one than this computer's main monitor. Of several, it takes the largest, then the leftmost. If Virt Menu's window is on another one already, it stays there. With one monitor nothing changes.
- The arrow beside Full screen has an entry for this, one for the monitor with Virt Menu's window, and one for each monitor. The choice is kept for each VM. In full screen it moves there at once. They replace "Full screen on one monitor".
- Unchanged: "as if the VM ran on this computer", "Choose where each screen goes", Arrange and Set Screens.

## Tested
Two stacked monitors in a headless GNOME, with VNC and Direct Access: the default, from a normal and a maximized window, each choice, a change while full screen is on, and the window's return to its place. All unit tests pass, one of them new.

## Not tested
Real monitors, RDP, SPICE, MeshCentral computers.
