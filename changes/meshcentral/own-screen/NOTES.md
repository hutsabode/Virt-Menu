# This computer's own screen without the endless echo

`own-screen.patch` goes on the 1.47.0 source (`patch -p1`). It touches mesh.py, mesh_pane.py, mesh_pages.py, the README and tests/test_mesh.py.

- Opened through MeshCentral on itself, a computer with two monitors showed a picture that contains itself without end. Now the pane shows a monitor that the window is not on, follows when the window moves or full screen opens on another monitor, and says why for 15 seconds. As soon as the person chooses a screen or "All screens", that stays.
- The agent sends the number and place of each monitor (message 82). The newer agent does so on Wayland as well (read in its code, `kvm_drm_publish_monitor_layout`).
- It only happens if the computer has the same host name and as many monitors, in the same arrangement, as the desktop here.

Tested with the newer agent and Virt Menu on one X11 desktop with two monitors, one above the other: in the window, moved to the other monitor and back, in full screen, and choosing all or one. With "All screens" the echo of the user's screenshot was reproduced. Not tested: a real Wayland desktop with two monitors.
The same 4 tests fail here as before: test_assistant 1, test_share_foreign 2, test_identify 1.
