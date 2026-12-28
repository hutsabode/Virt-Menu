# drag-at-edge.patch: what is dragged at an edge stays on this computer

Apply on 1.50.1 after multiple-screens/one-desk/one-desk.patch. Changes share_agent.py, share_input.py and tests/test_share.py. No new helper.

Fault: with a mouse button down, the pointer crossed an edge all the same (grid, and monitors on the desk). The window here never heard the button come up and went on dragging.
With one-desk.patch this can also happen to a VM in full screen, for example at a scroll bar. Now the pointer stays while a button is down.

Tested in GNOME Shell with an X11 window and two real Deskflow clients on the grid: before the fix the button stayed down in the window, now it comes up there, and the mouse crosses afterwards.
Not tested: the monitors on the desk (same check, unit test only for the grid), real VMs. A drag in a window that does not use X11 is not noticed, as before.
