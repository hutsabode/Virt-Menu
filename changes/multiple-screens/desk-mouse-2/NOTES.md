# Corrections to the mouse on the whole desk

Apply after `multiple-screens/mesh-on-vm-monitors/mesh-on-vm-monitors.patch`. Release it together with `desk-mouse.patch`, not later.

From the review in `share-input/desk-review/`:
1. From a computer of the grid, the mouse goes back onto a placed VM's monitor and no longer past it.
2. A hotkey into a placed VM lands on its monitor, so F11 and its other monitors work from there.
3. The edges of this computer are no longer set up anew while the mouse is in a placed VM.
4. Dead corners of a placed VM count on the way out.
6. When a VM of the grid hangs that was reached over the desk, the mouse comes back where it went out.

Left as it is: 5. If a VM's desktop changes size while Virt Menu's window is closed, the pointer lands wrong in that VM until the window is open again.

Tested: unit tests, and the crossing in a real GNOME Shell with stand-in VMs. Not tested: real VMs.
