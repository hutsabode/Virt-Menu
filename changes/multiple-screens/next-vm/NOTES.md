# Next VM with one key or one click

`next-vm.patch` is made on 1.41.0 (wip/next-source.tar.gz). No new helper is needed.

What it does
- Pause, a click with the wheel, and Ctrl+F11 go to the next running VM, in the window and in full screen. All on from the start.
- New page: Computer > Virt Menu itself > Next VM. Another key can be chosen. A tick box gives the wheel click back to the VMs. Pause works either way.
- New file `virtmenu/flip.py`, new settings `next_key` (None is Pause) and `next_wheel`.
- VMs without a screen to show are passed over and named.
- A fix for an older fault of ours: the notes in the middle of full screen, and the labels of Identify, caught every click while they showed. GTK
  undid the "takes no clicks" setting. There is a test for it, which needs a display.
- FreeRDP 3 listens to each mouse itself, so the wheel click is taken from each mouse as well (RdpWatch.take).

Tested, in the whole program on mutter 50 with XWayland
- VNC and SPICE from QEMU, RDP from FreeRDP's own server, Direct Access without a helper: every way, window and full screen, 24 of 24 changes.
- With the tick box on, neither VNC nor RDP got the wheel click. With it off, both got exactly one.
- Held Pause counts once. From a page, and from a VM's hardware page, it works too.

Not tested
- Direct Access with a real helper and picture, a real Windows RDP server, a real mouse and keyboard.
- That SPICE passes the wheel click on when the tick box is off: the test VM had no system that used the mouse.
- Over RDP the VM still sees the Pause key. FreeRDP takes the whole keyboard.
- A wheel click in a game that has locked the mouse stays the game's, on purpose. Pause works there.
- While the mouse sharing has the mouse on another computer or VM of the grid, Virt Menu sees neither.
