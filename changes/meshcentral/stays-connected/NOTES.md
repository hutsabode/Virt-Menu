# MeshCentral stays connected

`stays-connected.patch` goes on the 1.46.0 source with own-list.patch in it (`patch -p1`).

- **Server:** a line that goes dead without an end was noticed only after 2 minutes. The list was old until then, new computers were missing, and no screen could be opened. Now it takes about 20 seconds. The list is also fetched again every 2 minutes. A sign-in that had worked and is refused later is tried again every 5 minutes. The MeshCentral button tries a lost server at once.
- **Screen:** a computer that was cut off or reset left its last picture there for ever. Now the page says so after 20 seconds and the screen comes back by itself, for up to 10 minutes. Only an agent that answers the question for a sign of life is ever given up. While no picture comes at all, a line says that the other screen may be asleep.
- **Doubles:** joining keeps the entry that is connected. An old entry without a known account that the server refuses goes when another one for the same server works.

Tested against a real MeshCentral 1.3.3 with a line that goes dead, for the server and for a computer (back after 10 and after 35 seconds), a restart of the server, new computers and groups, a new name, and removal. That these faults are what the owner saw is likely, not proven: there is no log from that computer.
The same 4 tests fail here as before: test_assistant 1, test_share_foreign 2, test_identify 1.
