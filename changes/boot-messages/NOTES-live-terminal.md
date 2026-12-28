# The boot screen as a live terminal

`live-terminal.patch` is against 1.17.0 (`patch -p2` in the `virtmenu` folder). It goes with the Linux helper 2.4.0, which the thread about multiple screens builds: only `bootlog()` in `helper/linux.c` changes here.

- `bootlog_pages.py`: `BootScreen` shows the serial console as text, 25 times a second, and takes typing (`SerialKeys`, through `virsh console`, opened with the first key). In the BIOS the keys go to the VM's keyboard, so F10 works.
  The picture of the virtual screen shows only when the system writes nothing to the serial port, and then 10 times a second. A line above says why, and "Show it as text…" sets it up.
- `core.py`: `keep_boot()`. A VM that Virt Menu starts gets the kept serial port by itself. In 1.17.0 a VM without it had a black window and no word about it. That was win11 in the owner's log, from 20:23:03 to 20:24:33.
- `bootlog.py`: `speaks()`, `silent_for()`, `NEEDS` is 2.4.0.
- `picture.py`: the terminal has the keyboard while it shows, then the card's picture gets it.
- `helper/linux.c`: adds `loglevel=6 systemd.show_status=true`, so that the start is not silent behind Ubuntu's `quiet`.

Tested on emulated Ubuntu 26.04 (BIOS, kernel, services, sign-in, a command typed) and on an empty VM without virtual screen (not kept, then kept by the start, BIOS setup with arrow keys and Esc).
Not tested: real Windows, a real card, the whole way of "Show it as text…" through a guest agent. The suite: only the 3 tests that also fail without the patch here.
