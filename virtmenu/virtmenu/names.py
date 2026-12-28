"""The words on buttons that other texts mention, too.

Texts all over the program say "press Add Deskflow". The words stand here once, so that a text can never name a button that is called something
else by now. No GTK is loaded here, because guest.py runs as root without a window."""

ADD_DRIVERS = "Add Drivers"             # Red Hat's virtio drivers, for Windows
ADD_HELPER = "Add Deskflow"             # Virt Menu's own helper, which does the work of Deskflow. The program Deskflow itself is not installed
PUT_CD = "Put in a CD"                  # any disc image, or the CD in this computer's own drive
DRIVER_DISC = "Insert Driver CD"        # the way by hand, for when Add Drivers fails. It is in the window of Add Drivers and under More
SEND_KEY = "Send Key"                   # has the keys that Ubuntu would keep for itself, such as Ctrl+Alt+Delete
WARNINGS = "Warnings"                   # opens what the checks say about a VM, see advice.py
HELPER_DISC = "Insert Deskflow CD"      # the same for Add Deskflow, with Virt Menu's own helper on it. It is below the screen itself, because it is needed
                                        # more often: Add Deskflow can't write to an encrypted disk, and nobody found this one under More
