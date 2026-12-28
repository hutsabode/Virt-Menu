# Virt Menu's window is never moved, and full screen elsewhere opens beside it
For the source of 1.58.1. Replaces the first patch of this name, which was for 1.58.0.

## What it does
- Every start is on this computer's main monitor, at the place and size that the window had.
- Full screen on a monitor that Virt Menu's window is not on opens only the picture there, in a window of the kind that Arrange uses, with the bar at the top (`Wall.put`). F11 or the button in the main window takes it off again. F11 on that monitor ends everything that shows, as with Arrange.
- RDP, SPICE and saved remote desktops have one connection. Their display itself moves there and back without connecting again (`ScreenView.lend`, `EmbedPane._hold`). The page has a note meanwhile, with a button to bring it back. This also cures the empty page with SPICE that the first patch had.
- If Virt Menu's window is on the chosen monitor itself, it becomes the full screen, as before.
- Only RDP on several monitors at once, without the one that has Virt Menu's window, can't open beside it. The main window then fills its own monitor and says so. It is not moved.
- Without a pick in the arrow beside Full screen, a place under Arrange counts, unless it is the main monitor, because Arrange puts a VM there by itself.
- After full screen, after monitors went off and on, and after an extension moved it at the start, the window goes back to where the person had it (`come_home`). A drag changes that.
- Full screen of a saved remote desktop failed in `Spread.borrow` before. It works now.

## Tested, on the 1.58.1 source
Two stacked monitors in a headless GNOME, through XWayland: VNC, Direct Access, real RDP (FreeRDP with its shadow server) and real SPICE. Full screen on and off, F11 on both sides, the bar, another page meanwhile, a connection that ends meanwhile, typing in the RDP picture there, dragging with a real pointer. All unit tests pass, one of them new.

## Not tested
Real monitors, Windows over RDP, Fedora, QEMU Screen, MeshCentral computers, monitors at other VMs' cards with real cards.
