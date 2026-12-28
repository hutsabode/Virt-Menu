# Mouse and keyboard went to the next computer by themselves

Against 1.35.0. Python only: no change to the helper or the .exe.

- **Cause:** The sharing gave mouse and keyboard to the neighbour in the grid whenever the pointer touched that edge. With Virt Menu maximized or in full
  screen, its buttons and lists are at that edge. After that, F11 and Alt+Tab go to the other computer.
- `full_screen.py` (new) and one line in `app.py`: writes which monitors the window fills into the runtime directory, whoever put it in full screen.
- `share.py`, `share_input.py`, `share_agent.py`: no edge on those monitors. Also no edge in the corners, 90 pixels from each end, on GNOME only.
  A Virt Menu that was killed does not count, so the edges open again.
- `look.py`: the window moved 26 pixels right and down at each start. Fixed. A saved size of 95% of the monitor or more gets the usual size, so that leaving "maximized" shows.

**Tested** on GNOME 50, Wayland, one 1920 x 1080 monitor, real pointer events: full screen, a maximized window, both corners, the middle of the
edge and back, and `kill -9` of the window (done before the corners were added). Together with way-out.patch: a saved maximized window of 1920 x 1027 becomes 1500 x 950 with one real F11. Full suite with both: 875 passed, 1 failed
(`test_a_disc_whose_list_of_editions_is_empty_is_called_damaged`, which also failed on 1.34.0 before this change).

**Not shown:** that the owner's window was maximized rather than in full screen. No saved size led to real full screen here. The way out with F11 is in way-out.patch, from the
thread "Show multiple screens with GPU passthrough".
