# One monitor of a MeshCentral computer by itself

Applies to 1.52.0 (`wip/next-source.tar.gz` of 27 December, 01:09). Helper unchanged.

- **The fault on the user's computer:** a MeshCentral agent sends all monitors as one picture (1920 x 2160 there) until it is asked for one. The arrangement page never asked. Now it shows the first monitor.
  Once a computer was shown, the rows have an entry for each monitor ("office-pc: LG TV") and "all in one". A saved arrangement with the computer alone shows its first monitor from now on.
- An agent has only one stream for all viewers. If two of its monitors are wanted at once, all are asked for and each part is cut out here. If another program chooses otherwise, it is asked again every 5 s at most.
- **The box "AMD 1"** was a stand-in for a card's monitor. It goes away when the card's real monitors are known. One that the person added by hand stays.
- **Match its size**, for the chosen monitor: asks a VM's VNC screen for the monitor's size. A VM that can't do it is named, with what to do inside it.
- A monitor that its system has turned upright is named in the line below the drawing, because everything on it is tipped sideways then. No code of ours turns a picture.
- README has the first and the third.

Tested: all unit tests; the whole program on two simulated monitors with a simulated MeshCentral server (entries, titles, choosing); a VM on a monitor changing among six resolutions, upright too; lending with the Windows helper in Wine.
Not tested: a real MeshCentral agent; a VM that accepts "Match its size" (the one here refuses, and the page said so; accepting is covered by a unit test only); the upright notice in the program; tests/w89 (windows that stay) did not start this time, because its display wasn't available.
