# Remove button, and the lock on allshot

`remove-button.patch` goes on 1.36.0 (`patch -p1`). The version number is unchanged. No change to the helper in the VM.

- **Fault:** All Shot (up to 1.2.0) named the bridge of its network `allshot0`. Virt Menu listed every bridge that isn't called `virbr*` as a network of its own, so there was a second entry with a locked or dangerous Edit. Bridges now belong to a network when libvirt says so (`own_bridge()` in core.py, `bridge` in `snapshot()["nets"]`).
- **Fault:** systemd-networkd keeps a note about devices it leaves alone, too. Those counted as its own (`ADMIN_STATE=unmanaged`).
- **Remove** in words beside Edit… and Restart, on every network. The trash icon is gone. On Wi-Fi it forgets the connected network.
- The question names the VMs, or says that no VM uses it, and warns about this computer's own connection and about Direct Access.
- New root command `net-remove BRIDGE` for bridges other than Virt Menu's own br0. The card in it gets a connection first. If the network doesn't return, the bridge comes back.

Tested with a real NetworkManager and libvirt, virtual network cards, Ubuntu 24.04. Not tested: real cards, 26.04. Two tests in test_share_foreign.py fail here with and without the patch.

## no-locks.patch, on top of remove-button.patch

The owner: no network is ever locked. Edit…, Restart and Remove are active on every network.

- Docker, LXD, Podman, systemd-networkd and unknown programs: changed on the running device (`direct()`), with the way to make it last on the page (`lasting()`). NetworkManager doesn't take these over, because that would clash with the program at the next start.
- Remove asks Docker or LXD to remove its own network first and shows the reason if it refuses. docker0 and Podman's bridges are deleted directly.
- Remove on a network card: new root command `net-forget`, takes away the saved settings.
- No br0 yet, or no Wi-Fi: the buttons open a window that says what is missing.

Docker was a stand-in script in the test. LXD, Podman and systemd-networkd themselves are not tested.

## remove-anyway.patch, on top of no-locks.patch

The last refusal is gone. A bridge that holds the network card, with its settings in another program's files or in a script, can be removed too. The window warns that this computer will probably lose its network, gives the command to get it back by hand, and offers "Remove anyway". Afterwards Virt Menu tries to connect the card. On the command line it takes `net-remove BRIDGE anyway`.
