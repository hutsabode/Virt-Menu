# Edit all networks

`edit-networks.patch` goes on 1.34.0 (`patch -p1`). The version number is unchanged. No change to the helper in the VM.

- New in the list: this computer's wired cards, bonds and VLANs (`card:NAME`). A card in a bridge leads to the bridge's settings.
- Wi-Fi: every remembered network has Edit…, also out of reach. It replaces "More…". New password and Forget are in the form.
- Bridges made by hand can be edited. NetworkManager takes them over when a change is saved.
- br0 shows the same two buttons, greyed out with the reason, before it is made.
- Still locked, with the program's name: Docker, LXD, Podman, systemd-networkd.
- Wi-Fi with its password in the person's keyring could not be edited at all. It now gets its settings without a reconnect (`nmcli device reapply`).
- Root tool: new command `net-save DEVICE|UUID` for what is not connected. `dev-restart` still puts the old settings back when the network does not return.
- `net_change.manager()` is now `look_up()`.

Tested with NetworkManager 1.46 and libvirt on Ubuntu 24.04, in a network space of its own (`test/`), and in the window. Virtual cards stood in for real ones.
Not tested: a real card, real Wi-Fi, Ubuntu 26.04. Two tests in test_share_foreign.py fail here with and without the patch.
