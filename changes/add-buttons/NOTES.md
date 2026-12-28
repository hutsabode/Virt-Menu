# Add Drivers and Add Deskflow

`add-buttons.patch` goes on 1.34.0 (`patch -p1`), with or without `same-width.patch`. The version number is unchanged. No change to the helper in the VM.

- Below every VM's screen: **Add Drivers** and **Add Deskflow**, always both, same words and place. "Install helper…", "Set up helper again…", "Set up again" and the duplicate buttons in the notes are gone.
- Add Deskflow puts in Virt Menu's own helper, not the program Deskflow. It writes over an older or equal helper without asking (`helper-put ... over`). A newer one stays.
- It asks only before the VM is shut down (picture connection missing in the running VM, or no guest agent), and before the private network is created.
- A VM that is off stays off afterwards. Before, it was started.
- Never set up: opens Direct Access, or Mouse and keyboard if the VM has no graphics card.
- Add Drivers: newest release in one step (`drivers-put UUID`). The tick for drivers on Direct Access is gone. Other versions: Windows drivers page.
- By hand: "Insert the driver disc" and "Insert the helper disc" are under More, on Direct Access, and in the window that says something failed.
- Button words are in the new `names.py`. `tests/test_add_buttons.py` fails when a text names an old button.

Tested: unit tests, except 4 that also fail here without the patch (no 7z, no list of PCI names, two in test_share_foreign.py). The window against real libvirt with two empty VMs,
where the driver disc really went in. The root tool was a stand-in there, so putting the helper or drivers into a real Windows or Ubuntu is not tested, and neither is 26.04.
