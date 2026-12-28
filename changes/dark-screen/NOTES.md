# A VM that is off keeps the space of its screen

`dark-screen.patch` goes on 1.34.0 after `same-width-display/same-width.patch` (`patch -p1`). It also goes on after add-buttons and edit-networks,
in that order. `dark-screen.png` shows the result.

- While a VM is off, starts or shuts down, a black screen with its name, its state and **Start** has the place and size of its display, in
  every view, Terminal too, under All VMs and This VM. The row of buttons and the USB list below it do not move.
- The same height is kept while a display connects.
- If SPICE or VNC was chosen but is off for that VM, the dark screen also has "Turn on SPICE…". That page used to take the whole space.
- For a VM that runs, the setup pages of Direct Access and RDP and the terminal are as before.
- `screens.DarkScreen`, `Screens.dark_screen()`, `Screens.picture_height()`, `VmDesk.dress()`.

Measured in every view in two window sizes, and all the way through a real VM going off and starting again. All tests pass except two in
`test_share_foreign.py`, which fail in this container without the patch too. Not tried with a passed-through card or on 26.04.
