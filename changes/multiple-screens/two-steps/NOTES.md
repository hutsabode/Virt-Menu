# Two steps, cards without known monitors, and small pictures. For 1.50.4, on the 1.50.3 source

- Both pages ("Choose where each screen goes", "Arrange all screens") first ask where the monitors stand, then what they show. "Back to step 1" is always there.
- Every graphics card that a VM has gets one monitor beside the grid, even when the VM is off or has no helper ("NVIDIA 1", "AMD 1"). "Add a monitor on the ..." adds more. When the helper tells of the real one, it takes that place by itself, with what was chosen for it.
- "Show a number on each monitor": a large number for 8 seconds.
- The rows show small pictures of what is on the VMs' screens, all VMs side by side. New files: miniatures.py, number_card.py, tests/test_miniatures.py.
- In a small window the main button stands above the drawing.

Tested: unit tests, and the whole program with test VMs and invented monitors.
Not tested: real cards and monitors, Windows, small pictures from a real helper (only from a stand-in; QEMU's way ran for real), two real monitors at one card taking their places (the order can be wrong; the numbers show it).
