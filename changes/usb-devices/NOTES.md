# USB devices below the VM's screen

`usb-devices.patch` is against the 1.31.0 source (`patch -p1` in the folder with README.md). The version number is unchanged.

- `virtmenu/usb.py`: reading the devices, who has them, Add and Remove, all texts. No GTK.
- `virtmenu/usb_panel.py`: the part of the page, made like the Advice panel. `VmDesk` puts it between the note of the display and the advice.
- `gpu.py`: a passthrough setup no longer doubles a USB device that was added here (such a VM would not start), and does not bring back one that was removed.
- `gpu_pages.py`: `usb_devices()` uses the new reader. The passthrough page ticks the USB devices that the VM has now.
- `app.py`: plain words when a VM does not start because another one has its USB device.
- New dependency: `udisks2`, for ejecting a drive before a VM gets it.
- README and `tests/test_usb.py` are included.

Add writes both the running VM and its saved XML. The saved entry has `startupPolicy="optional"`, so the VM starts without the device.
When all USB ports of a q35 VM are taken, its saved XML gets another controller with 15 ports, for the next start.

## Tested
- 741 tests pass. `test_a_disc_whose_list_of_editions_is_empty_is_called_damaged` also fails without the patch in this test system (no 7z).
- Real libvirt 10.0 and QEMU 8.2 of Ubuntu 24.04 inside an emulated PC with emulated USB devices (sound, tablet, two equal mice, stick): add, remove, several at once,
  pulled out and put back, restart without the device, a device that another VM has, a mounted drive, no free port, no USB controller.
- The window, with made-up devices and real mouse clicks.

## Not tested
- Real USB hardware, a system running inside the VM, Ubuntu 26.04, and AppArmor (off in the test).
- Ejecting through `udisksctl`: the test used `umount` in its place.
- A VM on another computer.
