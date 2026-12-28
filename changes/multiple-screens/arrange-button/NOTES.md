# Always back to the arrange screen

Applies to 1.53.0. Helper unchanged.

- **"Choose where each screen goes…" did nothing** for a VM that had a choice already. The entry is a marked one, and GTK's "toggled" comes only when the mark moves. Entries that open a page now use
  "activate" (a fourth value True in `screens.fill`).
- **Arrange** and **Set Screens**: a new last row of the buttons below the list of VMs. Arrange opens "Arrange all screens" from anywhere, also while a showing is on. Set Screens does what Show does, by way
  of that page, is lit while the showing is on, and ends it on a second click.
- README has both buttons.

Tested: unit tests (a new one clicks a marked entry, and is skipped where there is no display); the whole program on two simulated monitors: the entry, first and second time, for a VM that is on and one that
is off, with each kind of saved choice; Arrange from another page, and while a showing is on; Set Screens with nothing chosen, with a VM chosen, and its second click.
Not tested: Set Screens with monitors at real cards.
