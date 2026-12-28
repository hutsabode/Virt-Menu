# Add takes a USB device also when it is in use

Patch `usb-take-in-use.patch`, made against 1.54.1. It replaces the first one of the same name.
The owner asked for Add to grab devices regardless of whether they are in use, with one question only: when a running VM has the device, say which VM.

- In use by Ubuntu (keyboard, mouse, network, Bluetooth, open drive): taken without a question. The line below the list says what Ubuntu loses.
- In use by a running VM: "X is currently in use by VM. Take it from there?" It is detached from that VM's running state only. Its settings stay.
  If this VM cannot take it, the other one gets it back. The same for a drive that is a disk of a running VM.
- A VM that is off does not count.
- Open drives are unmounted by udisksctl, and encrypted ones are locked. If files are open, the page names the program and offers "Take it anyway" (`Held`, `force`).
- If a running VM has a disk file on the drive, that VM is named (`vms_on()`, from libvirt).
- Still refused: a drive with /, /usr or /var of the running Ubuntu, because QEMU and libvirt run from it, so the VM would stop as well. /home and /boot can be taken.
  Also a device that is not plugged in, a drive that is already a disk of this VM, and one of two equal models while the VM is off.
- New, `usb.before_start()` in launch() of app.py: a drive that a VM gets at its start is ejected before the start. If that fails, the person chooses
  "Start without it" (`start_once(no_usb=...)`, for this one time) or "Start with it anyway". Before, libvirt took the drive while it was mounted.
  It covers starts from launch(), not autostart or virt-manager.
- Tested in an emulated PC with real libvirt, QEMU and udisks and simulated USB devices. Not tested: real USB hardware, a password question by the desktop, a guest system.
- Unit tests on 1.54.1 with the patch: 1429 pass. Four fail (three in test_tools_disc.py, one in test_assistant.py). The first three were reported to fail on 1.54.0 without it as well, and the last one needs 7z, which is missing here.
- README and tests are in the patch. The version number is not changed.
