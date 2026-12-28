# Linux helper 2.6.3: a desktop screen that the helper cannot see

Against the merged 1.29.0 source in wip. Windows helper unchanged (2.6.1).

- Up to 2.6.2 the helper asked the desktop for its arrangement only when it saw two or more screens. With one visible screen and a second one that only the desktop counts, every movement was stretched until measuring with the pointer corrected it. It now asks with one screen, too.
- Two or more visible screens and one unseen were already right in 2.6.2 with KDE.

Tested (KDE and GNOME test VMs, helper made blind to one screen): one visible of two, exact on KDE and GNOME. Two visible of three, the third one below them so that the desktop is 1568 high instead of 800, exact on KDE. 715 unit tests pass, 8 skipped.
Not reproduced: the exact error that the owner sees with the older helper. Helper 2.4.0 did go wrong in the same VM, but in another way: it kept KDE from using one of the screens at all. Not tested on a real NVIDIA card.
