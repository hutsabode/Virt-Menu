# Cross to a monitor above along the whole top edge

Apply on one-desk.patch (1.50.1 source).

In full screen the middle of an upper edge was kept for the bar. Now it is open like the rest where a VM's monitor stands above. The bar comes when the pointer rests at the middle of the edge
for a quarter of a second, the same rule as between this computer's own monitors. While the mouse is on the VM's monitor above, the bar doesn't come.

Tested: unit tests; in GNOME Shell with simulated monitors and stand-ins: crossing in the middle, the bar at rest, no bar while the mouse is away. Not tested: real monitors and VMs.
