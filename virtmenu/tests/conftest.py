"""What holds for every test file, before it loads a part of virtual-virtman."""
import os

# The tests read the texts of the program, which name the system of this computer. With this they read the same on Ubuntu, Fedora and openSUSE.
os.environ.setdefault("VIRTMENU_HOST", "Ubuntu")

# virtual-virtman uses GTK 3, and app.py says so when it starts. Tests load single parts without app.py. On a computer that also has GTK 4, Python would
# then take the newest version, and whether a test file loads depended on which one ran before it.
try:
    import gi
    gi.require_version("Gdk", "3.0")
    gi.require_version("Gtk", "3.0")
except (ImportError, ValueError):       # no GTK here. The tests that need it skip themselves
    pass
