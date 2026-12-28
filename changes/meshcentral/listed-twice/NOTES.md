# MeshCentral computers listed twice

`listed-twice.patch` goes on 1.45.0 (`patch -p1`).

- Cause: "Connect to a server" made a new entry each time, also for a server and account that were there already. All its computers were then in the list twice, and two stops each for Pause.
- Connecting again now gives the entry that is there the new sign-in. Two entries that exist become one by themselves once both are connected. An open screen stays open. The older entry's choices are kept.
- Two different accounts on one server stay apart.
- The sign-in token of the entry that goes stays valid on the server until it is deleted there under My Account.

Tested in the window against a real MeshCentral 1.3.3: made twice as in 1.45.0, joined with a screen open, connected once more. 3 new unit tests. 4 tests fail here, and the same 4 without the patch: test_assistant 1, test_share_foreign 2, and test_identify `test_a_label_can_stand_in_the_upper_left_corner`, which is one pixel off (13 for 12), probably from the fonts here.
