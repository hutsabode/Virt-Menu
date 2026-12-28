Goes on top of same-name.patch and deleted-vm.patch. The grid page names a VM whose helper is connected but which has no square, and one click puts it
into the grid. It never goes in by itself. Dropping an empty square and choosing such a VM puts it there directly. The window finds out by itself
which Deskflow belongs to which VM, five seconds after it started, so a VM that joined twice counts once without opening the page.
Tested with the data from the owner's share.json and status as a unit test, and in the real page with made-up VMs. Not tested with real VMs.
