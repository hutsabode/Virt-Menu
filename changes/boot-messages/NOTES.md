# Boot messages: the VM's BIOS and console in the window from power-on

`boot-messages.patch` is against Virt Menu 1.15.0 (`patch -p1` in the `virtmenu` folder). The Linux helper 2.2.0 is binary, so copy
`virtmenu-helper` to `helper/bin/linux/` yourself. The Windows program stays 2.1.0. The version of the package and `debian/` are not touched.

| File | What changed |
|---|---|
| `virtmenu/bootlog.py` (new) | No GTK. Where the messages are kept, finding known problems, asking the guest agent |
| `virtmenu/bootlog_pages.py` (new) | The page `bootlog\|at`, `BootScreen` (the console in the window), the watch that says problems in the status line |
| `virtmenu/picture.py` | `boot=`: the console has the place of the picture until the card shows something that is not black. Then it switches by itself. `press()` sends keys through libvirt until then |
| `virtmenu/screens.py` | Hands `boot=` over. A VM without any screen shows its console, too, and takes keys there (`take_keys()`) |
| `virtmenu/details.py` | "Start into BIOS setup" after Restart in the menu of every VM. The code is `BootPages.start_into_bios`. It presses F2 through libvirt every 0.25 s until the setup is seen on the serial port, so nobody has to catch the moment |
| `virtmenu/menu.py` | One row, "Boot messages", after Terminal, the same for every VM |
| `virtmenu/core.py` | New VMs get a serial port with a log: `create_vm`, `preview`, `draft_vm` |
| `virtmenu/vm_pages.py` | A clone gets a log file of its own (`clone_rows`) |
| `virtmenu/gpu.py` | `hook()`, prepare: makes the file, readable for the group libvirt. libvirt must append to it, or it makes a file that only root can read |
| `virtmenu/guest.py`, `helper/linux.c`, `helper/link.c`, `helper/version.h` | The service starts in `sysinit.target`, stays in emergency mode, and reports to ttyS0 how the start went. `virtmenu-helper bootlog on` and `off` |
| `virtmenu/app.py` | The mixin, `watch_boots()`, one line of CSS |

If you change the Send key list: `PicturePane.send()` goes through `press()`, which already works on the console and in the BIOS.

All Shot can take the new Linux helper with its next version. Nothing changed for it.

## Shared helper

`virtmenu-helper` is Linux 2.2.0, SHA-256 `0bf00ffd2ad5285a9c945c92f5bac194dc88b011747ab990a50a9b70eb1d5f55`. `shared-helper/` is NOT changed yet. When you release, copy this binary to `shared-helper/bin/`,
`helper/linux.c`, `helper/link.c` and `helper/version.h` to `shared-helper/source/`, and renew `SHA256SUMS`. It was not run with All Shot.

## Tested

The suite on 1.15.0 with this patch: 577 passed, 14 skipped, 3 failed. The same 3 fail here without the patch (two `test_share_foreign` certificate tests, one `test_assistant` test about a damaged disc).
Emulated VMs (QEMU 8.2, libvirt 10.0, UEFI, no KVM): Ubuntu 26.04 that starts well, with a failing service, with a missing disk, and an empty VM without virtual screen. The change from the console to
the helper's picture was tested with a plain shared memory, without a card. BIOS setup opened from off and, on the empty VM, also by reset, and took keys.

## Not tested

- A real passed-through card, real Windows, and an Ubuntu 26.04 computer as the host.
- "Ask the system" and "Set up in the VM…" through a real guest agent. The commands that they run were tested in the VM (Linux) or only parsed (PowerShell).
- The helper's early address on the private network.
- One late fix in the helper: it no longer says "Nothing failed" when the VM is switched off from emergency mode. It is built in, but that case was not run again.
