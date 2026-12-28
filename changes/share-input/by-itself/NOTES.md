# by-itself.patch, on top of 1.40.0

The owner: "shouldnt installing the helper do it?" A VM with the helper is in the grid by itself.

- Add Deskflow puts the VM into the grid when it went through (`helper_added`, called in gpu_pages.put_helper; share_pages did it already).
- A helper that came another way, such as from the disc: the program in the background now lets every VM on the private network connect, and the
  window (`place_new`, every 3 seconds) gives those without a square one. The mouse goes only to VMs in the grid.
- A VM that the person removes from the grid (or turns off on its page) is remembered in share.json under "out" and stays out until it is put in again,
  or Add Deskflow or the helper disc is used.
- The fault of 1.39.0: the square was only saved after putting the helper in had worked. Now an empty square for a VM that has the card is filled
  at once, its page has "Put NAME in the grid", and the way over the disc keeps the square too.
- "win11 (2)" becomes "win11" again when it is the only one.

Tested: 1100 unit tests (one fails here only because 7z is missing), and on GNOME 50 with a stand-in for the helper: it connected without a square, got
one, and the pointer went there and back. Not tested with a real VM.
