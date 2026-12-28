hide-pointer-vm.patch, on 1.68.0 (3767843306c0). Helper 2.14.0 for Windows and Linux: a VM's own pointer is hidden while the mouse is on another
screen. The patch has the sources and a README line. The two built files are beside it, for helper/bin/windows and helper/bin/linux.

    4130eab72874b472d04b71e7d556234812fdccfa18a9cfc3ab5d5ce10a46a242  virtmenu-helper.exe
    d5da6faccc5259a62990ac3eef47ec324456f3ff2a3ccafbd491c759ec4061d7  virtmenu-helper

How: when the computer says LEAVE, a tiny window that cannot be seen goes under the pointer and asks for no pointer. It goes at ENTER, when
anything in the VM moves the pointer, and when the connection or the helper ends. The protocol is unchanged, so old and new versions mix.
Windows: 3 x 3 pixels, topmost, never active, layered with alpha 1. Compared with 2.13.0 the exe imports one more function, SetCursorPos. No hooks,
no system pointers changed. capture.c no longer reports the old shape when a window wants no pointer.
Linux: an X11 window (XWayland on Wayland desktops), run as the signed-in person. It needs the place where the pointer was put last.

The unchanged 2.13.0 source gave the released exe byte for byte here, so the Windows toolchain is the same. The Linux file is from another build of
the same sources than the released one was, so it does not match byte for byte. It needs glibc 2.27 or newer.

Tested: the real share.c, share_linux.c and show_linux.c against the real virtmenu-share, from GNOME 50 into KWin 6.6 and back (the input devices were
a stand-in, as there is no uinput here). share_windows.c in Wine 10. All tests: 1741 passed, 4 failed only because 7z and bsdtar are missing here;
the Windows source was tidied after that run and tested again in Wine.
Not tested: real Windows, Defender, the lock screen of Windows, X11 desktops in a VM, an actual VM.
Known: a VM shows its pointer until the mouse has been in it once since its helper connected.
