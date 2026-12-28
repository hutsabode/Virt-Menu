"""What every test file needs before it loads a part of Virt Menu.

Virt Menu uses GTK 3, and app.py says so when it starts. Tests load single parts without app.py. On a computer that also has GTK 4, Python would
then take the newest version, and whether a test file loads depended on which one ran before it."""
try:
    import gi
    gi.require_version("Gdk", "3.0")
    gi.require_version("Gtk", "3.0")
except (ImportError, ValueError):       # no GTK here. The tests that need it skip themselves
    pass
