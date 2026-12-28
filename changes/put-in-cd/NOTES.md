# Put in a CD

`put-in-cd.patch` goes on 1.34.0 after `add-buttons.patch` (`patch -p1`), with or without `same-width.patch`. The version number is unchanged.

- The button is below every VM's screen, running or off, beside Add Drivers and Add Deskflow. It opens the choice of files at once. In the same window: take out the disc that is in, and use this computer's own CD drive when it has one.
- Which drive: an empty one, else the last one with a disc of the person (swapped), else a new USB drive, which also works while the VM runs. The driver and helper disc stay in. See `disc_drive()` in core.py.
- A VM on another computer: a field for the path there, instead of the file picker.
- Fault corrected on the way: QEMU refused to change or take out a disc in a USB CD drive while the VM ran ("is not removable"). New USB drives have `removable="on"`. Those of older versions are unplugged and plugged in again with the new disc. This also affected inserting the helper disc a second time.
- The page "Discs, floppies, sticks" is unchanged.

Tested in the window with real libvirt and two empty VMs, one running and one off: put in, swap, cancel, take out, also with an old USB drive. The field for other computers with a stand-in.
Not tested: a real CD drive, a real system in the VM, a VM really on another computer, 26.04.
