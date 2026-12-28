# Whole IOMMU groups for new VMs, and a warning about what Ubuntu needs itself

`whole-groups.patch` goes on 1.54.1 with `patch -p1`. `usb-take-in-use.patch` (usb-devices/take-in-use) applies on top of it. The version number is unchanged.
No helper change, no new package, no new root command.

- **Creating a VM** (both ways: "for me" and by hand): the page *Graphics card and hardware* also lists drives, network cards, USB controllers and sound (`pick_hardware.py`). One tick takes the
  whole IOMMU group, unticking one takes all of it back, and the list says what goes along (`gpu.together()`).
- **The warning** (`vital.py`): disk in use, the only network connection (also through a bridge), every keyboard or mouse, chipset parts, Bluetooth, the only screen. It comes from the kernel's own
  data and not from the model. It shows in the advice and in the AI's talk (`Draft.warn_vital()`, `ai_noticed()`).
- **No lock:** `gpu.expand()` no longer refuses vital hardware. It is a `gpu.Risk`, so "Do it anyway?" comes first. "Create this VM" is not greyed for it any more.
- **Root checks the agreement:** the plan names the agreed devices under `vital`. `prepare()` refuses vital ones that are not named there, and so does `detach()` when something became vital later.
- **At the VM's start** `detach()` unmounts data disks first (`close_disks()`). With open files the VM does not start, and nothing is forced. `attach()` mounts them again.
  For the disk with /, /usr, /var or swap nothing can be unmounted. It goes as agreed, and the computer freezes. The warning says so.
- The page Hardware passthrough shows the same warnings, because they are in `gpu.review()`.

Tested: unit tests (`test_vital.py`, `test_pick_hardware.py`; the failures in test_identify.py and test_wheel.py are there without the patch, too), and the real window with libvirt and simulated
PCI devices: both ways to create, the plan, the question, keeping and reopening, and handing over to the passthrough page.
Not tested: real hardware, unmounting a real disk from libvirt's hook, Ubuntu 26.04 (the tests ran on 24.04).
Unchanged: *Add hardware > Host PCI device* for a VM that exists already still adds only the one device.
