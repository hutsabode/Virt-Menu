# All arranged monitors act as one desk

Apply on the 1.50.1 source.

1. Mouse: a VM whose monitor is put in place under "Arrange the screens of all VMs" gets its square under All VMs, Input by itself. A VM that was taken out there stays out until its
   monitor is moved on the page again. Without the helper's network connection the page says what to press.
2. Mouse in full screen: it now goes on to every monitor in the arrangement, also while one VM fills a monitor of this computer. Before, all edges were closed. The grid stays closed.
   Monitors that the VM in full screen takes the mouse to by itself (beyond.py) are left out, so that no edge has two ways. F11 on such a monitor first brings the mouse home.
   The middle of an upper edge stays with the bar, as before.
3. "Choose where each screen goes": the page began with a suggestion that already had this computer's main monitor, and kept it when another card's monitor was added. Now choosing another
   card's monitor first drops that suggestion, and for a VM with monitors at its own card nothing is suggested on this computer's. "Full screen" with nothing on this computer's monitors opens
   nothing there, and says so.

Files between the window and the sharing program: share's full-screen file has a new entry "keeps". Both parts must be of the same version, which keep_running() takes care of.

Tested: unit tests (new ones in test_share_desk.py, test_spread.py). The mouse in GNOME Shell with simulated monitors and stand-ins for the VMs: out of full screen onto a VM's monitor and home
with F11, grid closed, a monitor left out. The page and the settings in the whole program.
Not tested: real cards, monitors and Windows; the question that Ubuntu's portal asks; a real helper that gets its square this way.
