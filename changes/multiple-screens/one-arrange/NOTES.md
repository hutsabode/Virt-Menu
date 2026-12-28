# One page and one entry, "Arrange"

On top of 1.59.0. Only Virt Menu changes, no helper.

- The arrow beside Full screen has one plain entry "Arrange" in place of "Choose where each screen goes…" and "Arrange the screens of all VMs…". It has no mark and no condition, so every click opens the page. "Choose the layout of the monitors…" stays.
- The page of one VM (`spread|…`) is gone. Arrange has what it had: "Full screen of X", "Add a screen to X…", the tick about X's own desktop, and all possible screens of X. X is the VM on the clicked monitor, or the one whose screen was open.
- What a VM has under Arrange is where its full screen goes, on one or several monitors. Picking one monitor in the arrow moves the VM's place there. "Put … back" on the page undoes that. New entry: "Full screen on the monitors that it has under Arrange".
- Old choices are brought over once (`wall.adopted()`). Where both pages had something else, the arrangement stays and the old choice is under "Saved arrangements" as "X, its full screen before".
- A page that can't be made because of a fault in Virt Menu now says so, with "Try again" and "Debug report". This holds for every page. Before, the click seemed to do nothing.

## Tested
Unit tests: 1551 passed. Whole program in GNOME with two simulated monitors and simulated VMs: Arrange opened again and again in 14 states (real pointer clicks where the arrow is reachable), full screen on two monitors, Set Screens, order with one monitor and cards, RDP and SPICE.

## Not tested
- The user's report that "Choose where each screen goes…" can't be opened again was never reproduced, so its cause isn't known.
- Real monitors and real Windows VMs. Bringing over choices for monitors at VMs' cards: only by unit tests. RDP on several monitors chosen under Arrange.
