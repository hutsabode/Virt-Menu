# Duplicated screens, and one size in every display (on top of 1.39.0)

- "Only the card's screens" also takes the virtual screen away when the VM's system duplicates it. 1.39.0 left that as it was.
- "The virtual screen, too" extends the desktop, also when the screens were duplicated, and gives the virtual screen the card's size.
- The menu beside "Full screen" says when several screens show the same picture ("the same on 2 monitors").
- While SPICE is chosen, the virtual screen repeats the card's main picture in the same size (`ONLY_SAME`). Without that, SPICE showed a screen of its own size, or stood still.
  With several monitors on the card, Windows is not told to duplicate, because that would join them all. The virtual screen then stands beside them in the same size.
- RDP asks the VM for the size that Direct Access showed last (`screen_sizes` in config.json), and no longer for the size of our window. "Resize VM to window" works as before.

Helper 2.6.7 for Windows and Linux, both in the patch. Please don't rebuild them. A VM with 2.6.6 goes on working without the new parts.

## Tested
- Test VMs with KDE, GNOME and Xorg: repeat, card only, repeat, both, card only. Sizes and places read from the helper's memory. On Xorg with two card screens one above the other.
- Duplicated by hand first, then extended: GNOME and Xorg.
- The part of the Windows helper that works out the remaining screens, alone under Wine. All unit tests.

## Not tested
- Everything that changes screens in a real Windows. Duplicating, size and extending are calls that have never run.
- SPICE's own window and RDP with the new size, and a real card. All Shot with this helper.
