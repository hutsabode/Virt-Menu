# Memory that stayed behind after opening pages

Made on wip/next-source.tar.gz, sha256 3776cddd1740 (says 1.60.1). In the folder virtmenu: `patch -p2 < memory-pages.patch`

## What was wrong
1. **Contents of a scrolling page never heard that it closed.** When GTK 3 destroys a `Gtk.ScrolledWindow` that needed a viewport, it takes the contents out and
   leaves them alone. No "destroy" handler inside any page ran. Boot messages kept its page and its timer (two looks a second, for ever) at each visit, and
   Mouse and keyboard kept its page. The many checks such as `if go.get_parent()` ("the person may have left") did not work inside pages either.
   Fix: `ui.Scroll`, used everywhere instead of GTK's own. A test finds any new `Gtk.ScrolledWindow(`.
2. **Changing the list between VMs and MeshCentral cost about 0.2 MB.** GTK 3 loses memory when the font of a list's heading button changes. Now only the
   words in the button change (`look.py`). Compared by screenshot: the same, except that the column State can start a few pixels further left.
3. **A screenshot of QEMU Screen could fail** while a picture was on its way: `waiting` meant two things. It is `due` in `qemu_pane.py` now.

Because contents now really go with their page, answers that arrive after the person left must not touch the fields. Fixed in four places: RDP and SSH
addresses, processor models, Debug report. After this, reading a field once its page is closed gives an empty value, so read it before `go()` or `destroy()`.

## Measured (Ubuntu 26.04 libraries, screens of two VMs, QEMU emulated)
| | before | after |
|---|---|---|
| Boot messages | 260 KB a visit, every page kept | pages freed, 29 to 48 KB in short runs |
| Mouse and keyboard | 93 to 219 KB a visit, every page kept | pages freed, 46 KB in a short run |
| VMs to MeshCentral and back | 208 KB | 4 KB |
| This Computer | 485 KB in 1.60.0 | 7 to 19 KB, already fixed by 1.60.1 |

78 pages in all. Overview, Processor and Terminal grow at first and level off at 2 to 12 KB a visit.
Every page was also left at once while its work still ran: no errors.

Tests: 1,566 pass and 6 fail (test_assistant 1, test_awake 1, test_identify 1, test_tools_disc 3). The same 6 failed before the patch.

Not measured: a real MeshCentral server and its computers, RDP, pages of single storage pools and networks, a new VM being put together part by part, real cards.

## Seen on the way, not caused or fixed by this
QEMU itself, or its SPICE library, sometimes crashed in a very harsh test (VM started over and over while its display switched every fraction of a second).
QEMU 8.2: 4 of 12 starts with 1.60.0, 1 of 12 with 1.60.1's fix. QEMU 10.2.1 of Ubuntu 26.04: 2 of about 12 with 1.60.0, 0 of about 12 with the fix, in libspice-server.
