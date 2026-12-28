# The lists of VMs: colours and titles

`vm-list.patch` goes on 1.33.0 (`patch -p1`). It replaces `vm-list-colors.patch`, which had a purple cursor and no titles.

Colours (`vm-list-red.png`, `accent-colors.png`)
- A VM that is off has a blue name. One that runs has bold green text on a green bar for as long as it runs.
- The highlighted line, the cursor, has the desktop's accent colour. On a running VM it is fire engine red. On a desktop whose accent is red it is gold.
- In `look.sheet()`, `look.over_running()`, `ui.vm_look()` and `ui.watch_cursor()`. Checked with all ten Yaru accents, dark and light.

Titles (`edit-title.png`)
- A double click on a VM in the All VMs menu, or on its name in the table, edits its title. Enter saves, Esc or a click elsewhere leaves it. An
  empty title brings the name back. It works while the VM runs. "Edit title" is in the right-click menu too.
- The double click used to open the VM's own screen. Enter, the This VM tab and "Open its own screen" in the right-click menu do that.
- `v["name"]` is now what the person sees: the title, or the name when there is none. **`v["real"]` is libvirt's name. Use it for commands, files
  and checks for a name that is taken.**
- A clone does not take over the title.
- While the title is edited, news of the VMs waits in `App.naming`.

Checked with two running VMs and real mouse clicks and keys on Ubuntu 24.04 packages. All tests pass except two in `test_share_foreign.py`, which
fail in this container without the patch too. Cloning a VM with a title was tried for real as well. Not tried on 26.04.
