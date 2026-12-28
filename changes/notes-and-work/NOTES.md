# Notes on every computer, and Work done

`notes.patch` is made on the 1.51.0 source (wip/next-source.tar.gz of 2026-12-27 00:57). Apply it with `patch -p2` inside the source folder. The version number is unchanged. No new packages.

New: `virtmenu/notebook.py` (the file, no GTK), `virtmenu/notebook_pages.py`, `tests/test_notebook.py`.
Small changes: app (saves the open notes before another page opens and at the end), cards (a file card can suggest a name), details, screens, menu, here_pages, mesh_pages (ways to the page), mesh_list (the search looks through the notes), overview, trail, jobs, README. The arrangement page is unchanged.

## Tested
- In the window, with a VM and two made-up MeshCentral computers: writing, changing a line, a day that is none, leaving the page and closing the window right after typing, search by a note, Work done for one client and for all, Copy as text.
- Unit tests: 1,466 pass. Four fail in this container, all known from before the patch: test_assistant (no 7z), test_identify, two in test_share_foreign.

## Not tested
- A real MeshCentral server.
- In the window: Delete, Rename to its end, and Save as a table to its end. Their cards open, except Delete's, which was not opened, and what they call is unit-tested.
- Saved remote desktops (RDP, VNC, SPICE) have no notes, because they have no lasting id.
