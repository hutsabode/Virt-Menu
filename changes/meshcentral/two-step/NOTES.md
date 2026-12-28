# The MeshCentral server: place, and two-step sign-in as a choice

`two-step.patch` goes on wip/next-source.tar.gz of 26 December, 01:14 UTC (after 1.44.0, `patch -p1`). That source already has my earlier var-www.patch, so that file is gone from here. `../install-meshcentral.py` is the same file as the new `mesh_setup.py`.

- New place, open to its own user only (0700). An install in /opt/meshcentral moves there. The old one is deleted only after the server answered from the new place.
- certbot, from Ubuntu or as a snap, is used as it is. A valid certificate for the name is used without calling certbot. Its renewal notes are read, never written.
- A site that nginx has for the name is shown, and replaced only after a yes (`--replace`, a tick on the page). It is kept, and `remove` puts it back. In a file together with other sites it is left alone.
- A service or a folder of the same name that this setup did not make stops it.
- Two-step sign-in is a choice (`--two-step on|off`, a tick on the page), on at the start, with a warning when it is off. It also changes a server that is there.
- http leads on to https, as before.

Tested in an Ubuntu 26.04 with nginx 1.28.3: moving, moving that fails, the site replaced, refused by nginx and put back, no reading as www-data. Stand-ins for systemd and Let's Encrypt.
The choice of two-step sign-in was tried on a real MeshCentral 1.3.3 with an account that has no second step: refused with it on, let in with it off.
Unit tests: 8 new ones in all. The 3 that fail here also fail without this patch.
Not tested: real systemd, a real snap certbot. The new tick was tried in the window, up to the command that it runs.
