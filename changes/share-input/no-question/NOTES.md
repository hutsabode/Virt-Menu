# Sharing the mouse without Ubuntu's question

`no-question.patch` is against the 1.28.1 source in `virtmenu/wip/next-source.tar.gz`. The helper does not change, and nothing needs root.

- Cause: the portal's window comes at every start of `virtmenu-share`: after each sign-in, and after each update, because Virt Menu then starts the
  new version. GNOME 50's portal cannot store the answer. GNOME 51's can.
- "Start without Ubuntu's question" on both Mouse and keyboard pages ("unasked" in share.json, off by default, because it leaves out a question that
  the desktop asks for the person's protection). `Direct` in share_input.py then talks to org.gnome.Mutter.InputCapture, which the portal uses, too.
  Mutter lets every program outside a sandbox do that. No setting of the system changes.
- The interface is private to GNOME. When creating the session fails, the program goes back to the portal and its question.
- Another fault, also in the released version: after Super+Shift+Escape the pointer could not leave Ubuntu's screens again until the program
  started again. Mutter stops watching the edges then without a word. The edges are now sent anew.

Tested on gnome-shell 50.1 without its unsafe mode, with two virtual monitors and a stand-in for the VM: in, keys, click, back, Super+Shift+Escape, in
again, a monitor removed, the box ticked while the question is open, and unticked. Not tested: real monitors, the lock screen, KDE as the main desktop.
