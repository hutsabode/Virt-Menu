# This computer's driver lets go of a USB device before a VM gets it

Patch `usb-driver-per-device.patch`, made against 1.63.0 (wip/next-source.tar.gz of 28 December, 01:11 UTC).

- Problem on the owner's computer: an Intel AX210 (8087:0032) reached ubuntu-studio-26.04-NVIDIA, but the VM's kernel said "Reading Intel version command failed (-110)".
  Unloading btusb and then adding it worked. The owner unloaded it on the computer and in the VM, so it is not proven that the computer's side alone is enough,
  and why the adapter does not answer without that is not known.
- The owner chose: per device instead of whole drivers, for all USB devices. Whether that is enough for the AX210 is open. QEMU already took the driver off per device, only in the
  same moment as it took the device. Now it happens two seconds before.
- New `usb_driver.py`. Add runs `virtmenu-gpu usb-take PORT` before the VM gets the device, Remove runs `virtmenu-gpu usb-back`. Both go through pkexec, only when there is a
  driver to take off or put back. Without the password, other devices are added as before, Bluetooth adapters are not.
- A VM's start and stop do the same in libvirt's hook, without a password. At a start it is the last step of the hook. When it fails, the VM starts all the same.
- /run/virtmenu-usb/drivers says what was taken off. Only that is put back, and not while a VM has the device, also when that VM is still booting.
- Second try for Bluetooth: after Add, the page asks whether it works. "Unload it and add again" unloads btusb and adds the model to /etc/virtmenu/usb-whole-driver,
  which the hook follows too. btusb stays loaded while another adapter here uses it. "It works" is kept in the setting usb_fine.
- Tested in an emulated PC with real drivers (btusb, snd-usb-audio, usbhid, usb-storage), libvirt and the hook, and simulated USB devices: Add, moved to another VM, Remove, start,
  shutdown, a start that fails, and the whole driver. A card reader stood in for the Bluetooth adapter. Not tested: real hardware, the password window, SELinux on Fedora.
- Unit tests: 1646 pass. The same four fail as without the patch (three in test_tools_disc.py, one in test_assistant.py).
- README and tests are in the patch. The version number is not changed.
