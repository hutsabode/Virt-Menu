# MeshCentral: servers, groups, computers, and several servers

`levels.patch` goes on the 1.49.0 source (`patch -p1`). It has the new file virtmenu/mesh_list.py in it. The copy beside it is the same file, for the arrangement page.

- **The list** starts with the servers. A double-click or Enter opens a server's groups, and then a group's computers. The first line and Backspace lead back. The heading of the list says where one is. The search looks everywhere. A screen that opens by Pause takes the list to its group. No computer is contacted by looking around.
- **Several servers** at the same time worked before. New: a tick "Connect by itself when Virt Menu starts" for each (on), Connect and Disconnect, another try when the keyring was still locked at the start, a second server on the same host gets its port in its name, and the list goes to a server that was just added.
- **A server set up on this computer** is connected at once. When its sign-in needs something first, such as the second step, the form comes with address and name filled in.
- Changed for others: `unfold()` and the "meshgroup" rows are gone. The rows of servers and groups are "meshin|server|group".

Tested in the window with two real MeshCentral servers and with 600 made-up computers in 8 groups: mouse, keyboard, search, Pause, a lost server, an empty one, Disconnect, Connect, a locked keyring. The setup itself was not run here, only what follows it.
The same 4 tests fail here as before: test_assistant 1, test_share_foreign 2, test_identify 1.
