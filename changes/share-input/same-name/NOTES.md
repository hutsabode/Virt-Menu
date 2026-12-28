# VMs with the same name in the mouse sharing

Against 1.39.0. Python only. No helper or .exe change.

- **Fault, repeated with two real Deskflow 1.26 with one name and one certificate, as in a copied VM:** both had the same id, so they pushed each
  other out every second and shared one square.
- `share_foreign.py`: the second one gets an id with its network card's address (from the kernel's table, `/proc/net/arp`) and waits to be allowed.
- `share_others_pages.py`: matches that address to the VMs' network cards. A connection is shown with the VM's title. Allowing one no longer throws
  out another unencrypted one that only has the same name.
- `share.py`, `share_agent.py`: a VM that is there with our helper and with Deskflow counts once. The pointer uses the helper. Same titles get numbers.
- `app.py`: `tell_titles()` keeps the grid's names in step with the VMs' titles, also when they change in virt-manager.

**Tested:** on GNOME 50, the pointer went from this computer to the first, on to the second and back. Titles, the notice and Allow in the real page with
made-up VMs. **Not tested:** Windows, and the match by network card with real VMs. The two Deskflows had no network cards of their own here, so they
were told apart by address. Full suite before the last small changes: 1082 passed, 2 failed. One was a test of the titles, fixed and passed since.
The other is `test_a_disc_whose_list_of_editions_is_empty_is_called_damaged`, known here since 1.34.0.
