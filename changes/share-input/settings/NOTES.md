# settings.patch: Deskflow's settings, and Add Deskflow leads to the grid

Made against wip/next-source.tar.gz with helper-disc-button.patch in it. Two new files: share_options.py and share_options_pages.py. The helper is unchanged.

- Add Deskflow: when it is done and the VM is new in the grid, "Mouse and keyboard for all" opens with that VM framed. A VM that had its square stays on its page.
- Grid: right click menu with Edit, Remove, Settings for all screens. Buttons below the grid do the same. The chosen square always has a thick frame.
- Edit: name (a VM's title), aliases, modifier keys, dead corners, Deskflow's fixes. For all screens: delay, double tap, locks, relative moves, copied text, hotkeys.
- Fix: after Super+Shift+Escape, Super and Shift counted as held the next time the mouse went to a Deskflow computer (share_keys.let_go).

Tested on GNOME with two real Deskflow 1.26 clients on X11: delay, double tap, dead corners, swapped keys, hotkeys, locks, restart.
Not tested: the settings with our helper in a real VM, Windows or Mac clients, Add Deskflow with a real VM up to the grid (page test with stand-ins only).
Limit: hotkeys work only while the mouse is on another screen. Deskflow on X11 drops keys sent to it while the mouse is elsewhere.
