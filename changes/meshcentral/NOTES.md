# MeshCentral computers in Virt Menu

Take **`meshcentral-after-this-computer.patch`**. It goes on 1.42.0 after `multiple-screens/this-computer/this-computer.patch` (`patch -p1`). The version number is unchanged. It puts MeshPages into App's base
classes and takes the empty `extra_stops()` out of here.py, because a test allows each method of the window only once.

`meshcentral.patch` is the same without that other patch, for 1.42.0 alone. Pause, the wheel and Ctrl+F11 then don't stop at MeshCentral computers. Don't use both.

New files: `mesh.py` (the server and one screen, no GTK), `mesh_pane.py` (the display), `mesh_pages.py` (menu and pages), `mesh_setup.py` (a server behind this computer's nginx, also `virtmenu-gpu mesh-setup`).
`setup-meshcentral.py` in this folder is the same file as `mesh_setup.py`. New dependency: `python3-websocket` (in Ubuntu 26.04: 1.9.0).

- Computers stand in the list of VMs. Screen, keys, mouse, full screen, screenshot, choice of monitor, copied text, power.
- The sign-in is in the keyring, never in the settings, the log or the debug report. The report also leaves out the server's address.
- An unknown or changed certificate is asked about with its fingerprint before any password is sent.
- A section in README.md.

Tested, in the real window against MeshCentral 1.3.3 with one Linux/X11 agent: signing in (wrong password, unknown certificate; two steps without the window), list, picture, typing, shortcuts, typing a copied
text, full screen and back, actual size, screenshot, the computer going and coming back, removing the server, debug report without secrets. `mesh_setup.py` in an Ubuntu 26.04 with nginx 1.28.3: check, install,
again, a broken certificate, remove; the other site stayed the same.
Both patches together, with a real VM (VNC), this computer and two MeshCentral computers: Pause, the wheel click and Ctrl+F11 go VM, this computer, first and second MeshCentral computer, VM, in the window and in full
screen (Pause). The way back from the desktop was called directly, because the test desktop is not GNOME. Computers without a tick are left out. The keyboard is held as with a VM.

Before the other patch, all tests: 1169 passed, 25 skipped, 3 failed. The same 3 fail here without the patch (test_assistant 1, test_share_foreign 2). With both patches the same 3 fail and nothing else.

Not tested: Windows and Mac agents, several monitors, a real keyring, copied text in both directions (the test computer has no sign-in session, which the agent needs), sleep, restart, shut down and waking on a real
computer, real systemd and Let's Encrypt, the window on 26.04 itself.
