# MeshCentral on Wayland

Nothing had to be converted. MeshCentral's agent got Wayland support in September 2026 (MeshAgent pull request 351: picture through DRM, keys and mouse through uinput). Server 1.3.3 still hands out the older agent (release legacy-1.2.6). The project's
newer one is in its release testing-sep2026, marked as a prerelease.

`wayland.patch` goes on wip/next-source.tar.gz of 26 December, 01:58 UTC (`patch -p1`). It touches README.md, mesh_pages.py, mesh_setup.py and tests/test_mesh_setup.py.
`meshcentral-wayland.py`, `../install-meshcentral.py` and `../setup-meshcentral.py` are the same file as the new `mesh_setup.py`.

- The setup writes `meshcentral-data/wayland-agents.json` and points MeshCentral's own setting `agentDownloads.manifest` to it. The server fetches the files itself, checks size and SHA384, and updates agents that connect. x86-64, aarch64 and armhf.
- A choice: `--wayland on|off`, a tick on the page. On unless the person says no. Off gives all Linux computers the older agent back. A manifest of the person's own is left alone.
- A later MeshCentral that no longer ships legacy-1.2.6 is noticed, and our list is then not used. That check runs when the setup runs.

Tested: MeshCentral 1.3.3 and an Ubuntu 26.04 VM (virtio graphics, one monitor, simulated processor, so nothing about speed), with Virt Menu's mesh.py as the client.
- Older agent: no desktop. Newer one: login screen (GDM), GNOME 50 and KDE Plasma 6.6 on Wayland, with picture, mouse, shortcuts, typing with symbols. Copied text both ways on GNOME (needs wl-clipboard on that computer).
- Agent goes to the new one, back and to the new one again by itself when the setting changes, within about 20 seconds.
- `server()` of the setup with systemd and npm left out: first time, again, off, on, and with a newer MeshCentral.
- Unit tests: 2 new. 15 fail here with and without the patch, and test_report.py could not be loaded here (a missing Python part).

Not tested: MeshCentral's own web page, real graphics cards (NVIDIA, AMD), several monitors, arm, the whole setup on the user's host. One letter came twice once on KDE, probably because the test VM is so slow.
Known from upstream: people reported a black screen on some machines with two graphics cards. Pull request 443, open when last looked at, improves following logins on Ubuntu 26.04.
