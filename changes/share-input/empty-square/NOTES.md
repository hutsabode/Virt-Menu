# An empty computer to drag into the grid

`empty-square.patch` goes on top of the 1.34.0 source with `add-buttons/add-buttons.patch` in it (patch -p1). It does not touch share_pages.py, the helper or
anything that runs as root.

- Below the grid stands an empty computer with a text that says what it is for. Dropped on a free square, it stays there and its setup opens (page
  `square|ID`): a VM on this computer, or a computer that asks to join with Deskflow or Barrier. Whatever is chosen gets that square.
- The square waits in the grid until it is set up, with a broken line around it. A click opens its setup again, where it can also be removed.
- It is on both pages with the grid, because both use the same `grid_rows`.
- share.json has a new part, "empty". It is apart from "vms", so the background program never takes one for a screen. Older versions drop it.
- Without a mouse: Tab to it and press Enter.

Tested in the window with real mouse events under Xvfb: dropped on a free square, on a taken one and on this computer (nothing happens), a computer allowed, a
VM chosen, clicked again, removed, and held at the edge until the grid grew. The computer, the VMs and the background program were stand-ins, and setting up
a VM from a square up to the end was tested only as a unit test of `share.place`.
