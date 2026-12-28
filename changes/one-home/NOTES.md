# One home for each setup

`one-home.patch` goes on 1.35.0 (`patch -p1`). The version number is unchanged. The owner chose "All except passthrough and networks": the five passthrough pages and the network list on the network card page stay.

| Setup | Its one home | What the other places do now |
|---|---|---|
| Direct Access: resolution, private network | Direct Access | The passthrough page says the resolution and leads there. It asks about the private network when the setup starts, and only when the VM needs it |
| Virtual screen on or off | Display > Turn on or off, set up | The passthrough page says what happens to it and leads there |
| USB devices | The list below the VM's screen | The passthrough page names them and leads there, Add hardware leads there |
| Discs, floppies, sticks | Put in a CD, and Details > Disks | The page under Tools is gone, Add hardware leads to Disks |
| Mouse and keyboard grid | Mouse and keyboard for all | The VM's page has a button to it, and the VM is marked in the grid |
| Start with the computer | Tick boxes in All VMs | The VM's Overview says it and leads there |
| Facts about this computer | This computer | Start here has a button to it |
| A VM's hardware list | Details | The old table is gone. After Add hardware, the page with the new device opens |

More, below every VM's screen, has four new entries that lead to existing pages: Snapshots, Share a folder with the VM, Start into BIOS setup, and Clone, move or delete.

Passthrough behaviour to know: see `without_screen()` and `usb_along()` in gpu_pages.py.
- A setup made again keeps the VM's USB devices, also those not plugged in now, and leaves a virtual screen on that was turned on again since.
- The first setup of a VM that takes the desktop's card gives it every keyboard and mouse that is plugged in.

Tested in the window with real libvirt and two empty VMs, one on and one off: discs, sticks, a floppy, adding a TPM, a watchdog and a disk, all new links. Two made-up graphics cards for the passthrough pages, up to the plan that would go to the root tool.
Unit tests: 896 pass. 3 fail here with and without this patch (test_assistant 1, test_share_foreign 2).
Not tested: real passthrough, the question about the private network, a VM on another computer (it keeps the field for the path), 26.04.
The AI's list of jobs has a new one for USB devices. It was not tried with the model.
