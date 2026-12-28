# The mouse on the whole desk, and this computer's own monitors on the arrangement page

Apply on 1.49.0 after `meshcentral/levels/levels.patch` and `multiple-screens/one-vm/choose-each-screen.patch`. No new helper is needed.

- The host's mouse goes over every edge onto a placed monitor of a VM, on to the next VM's and back, also without full screen. New: `share_desk.py`. Changed: `share_agent.py`, `share_input.py`, `share.py`, `full_screen.py`.
- The window writes the places to `share-desk.json` beside the sharing settings, and the program that shares the mouse reads it.
- While one VM is in full screen, these edges stay closed as before. While the arranged screens of several VMs show, only they are open, without the middle of an upper edge, where the bar is. F11 on a VM's monitor brings the mouse back first.
- The delay and double tap of the grid don't count between placed monitors, on purpose.
- This computer's own monitors can be dragged on the page. The desktop's display settings change to match, and GNOME asks whether to keep that. New: `own_monitors.py`.
- Lending now listens from the start of the program when a monitor was put in place.

## Tested
- Unit tests, also new ones for `share_desk.py`, `own_monitors.py` and the agent.
- In a real GNOME Shell with two simulated monitors: crossing left, up, on, back and to the grid's neighbour, Super+Shift+Escape, F11, a VM that is off, full screen of one VM. The VMs there were stand-ins.
- In the same GNOME Shell: dragging an own monitor, GNOME's question answered and not answered.

## Not tested
- Real cards, real monitors and real Windows. The portal's way of sharing (only the way without the question ran). xrandr on X11. Enlarged monitors: the crossing and the moving then stay off, with a text or a line in the log.
- MeshCentral computers on a VM's monitor are still not possible.
