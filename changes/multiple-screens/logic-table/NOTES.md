# Where a VM's screen goes, and the keys for the next one

`logic-table.patch` goes on top of 1.61.1 (next-source.tar.gz, sha256 75913b095bc6).

## What it does

- `virtmenu/placement.py` (new) decides where a VM's screen goes for Full screen, Set Screens and Arrange. Its first lines have the whole table. What the person sees stays as it was.
- Pause, Ctrl+F11, Ctrl+Windows+F11 and the wheel's click work while a VM fills a monitor in a window of its own (`rounds.py`, new). Until now they did nothing there, and Ctrl+F11 ended the showing. They go through
  the running VMs on a monitor that no VM has under Arrange. VMs with a monitor of their own are left out. The bar there has a button Next.
- MeshCentral computers have left that round. They have one in each group, for the group that is being looked at.
- "Next in <group>" in the column beside the list of MeshCentral: a tick for each computer that the key stops at.
- The round begins with what is highlighted in the list on the right, and the highlight goes along.

## Tested

- All unit tests, with one for each row of the table.
- The old and the new program in 28 situations with 4 kinds of display, and in 20,000 random ones: the same decisions.
- A real GNOME (headless) with two monitors and real key presses: both monitors free, one assigned, both assigned, SPICE and VNC, the wheel, F11. RDP and SPICE in full screen as before.
- The MeshCentral round with made-up computers.

## Not tested

- Real cards, VMs and monitors, and a real MeshCentral server.
- The keys pressed at a monitor of a VM's own card (`lend.Loan.flipped`). Pause from a Windows hook has the number of Num Lock, which is told apart by the mark for an extended key.
- The keys while RDP fills a monitor in a window of its own.
