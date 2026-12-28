# A list of its own for MeshCentral

`own-list.patch` goes on 1.46.0 with listed-twice.patch in it (`patch -p1`).

- The button **MeshCentral**, last at the bottom, puts the MeshCentral computers in the place of the list of VMs. All VMs and This VM bring the VMs back. Each list keeps its cursor.
- The list has a search field and a branch for each device group, one open at a time. With one group there are no branches.
- The column beside it has connecting, the settings of each server and setting up a server.
- Opening a page about a computer brings the list that it is in, so Pause goes from one list to the other. Other pages leave the list as it is.
- While This VM is on, moving the cursor in this list does not open screens, because MeshCentral may tell the person who sits there. Launch or Enter does.
- The back arrow remembers which list it was (new field `listing` in trail.Place).

Tested in the window with a running VM, a real MeshCentral 1.3.3 and 600 made-up computers in 8 groups: filling the list takes under 0.1 s. Search, groups with mouse and keys, Launch, Shut down, This VM and Pause work from it. The AI opened from this list was only covered by unit tests of lit_area() and chosen().
The same 4 tests fail here with and without the patch: test_assistant 1, test_share_foreign 2, test_identify 1.
