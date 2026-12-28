# One grid for all screens that share the mouse

`grid.patch` fits the source of Virt Menu 1.10.0 (`git apply` in the folder `virtmenu`). The version is unchanged. No helper file and no
dependency changed.

- share_grid.py: the grid, 5 x 3 like Deskflow's, this computer in the middle. Dragging or the arrow keys move a screen, and it counts at once.
  It is on each VM's page "Mouse and keyboard" and on the page of the same name in the main menu, which was "Deskflow and Barrier".
- The pointer goes straight from one VM or computer to the next in its row or column, over gaps and over whatever is off. Copied text goes along.
- share.json: "spot": [right, down] instead of "side". The sides from 1.9.0 and 1.10.0 are read and become spots.
- `share.place` has other arguments now, and `share.SIDES` has directions in place of texts.

Tested on real GNOME 50 with Deskflow 1.26, Barrier 2.4 and a stand-in for our helper at the same time, and dragging with real mouse events.
526 tests pass. The one in test_assistant.py also fails here without the patch. test_dragging_in_the_grid needs a display and is skipped without one.
Not tested: real monitors, and a high resolution display with scaling.
