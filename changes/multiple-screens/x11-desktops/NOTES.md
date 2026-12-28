# Screen layout on X11 desktops (Linux helper 2.6.5)

Base: 1.32.0 with switched-off-screen.patch. Apply this one after it with `git apply x11-desktops.patch`.

## Changes
- helper/linux.c: when neither GNOME nor KDE answers and the session is X11, the helper asks xrandr for the places, the main screen and the
  size of the whole desktop. That covers XFCE, Cinnamon, MATE and others. "Move the taskbar" uses xrandr --primary there.
  Screens are matched by the kernel's plug number, then by the monitor's own data, then by name, because NVIDIA's X driver counts plugs its own way.
- tests/test_arrangement.py: KWin's real answer from ubuntu-studio-26.04-NVIDIA with the switched-off Virtual-1 is a permanent test.
- The Windows helper is unchanged. PICTURE_NEEDS stays at 2.6.4, so nobody is asked to renew a helper for this alone.

## Tested
- Xorg with openbox in a VM, three screens: side by side, first one off and the others stacked, shifted, 1024x768 and 800x600, and a desktop
  larger than its screens. The pointer was exact at every aimed point once each change had settled.
- Moving the main screen there and back on X11.
- KDE 6.6.4 with the switched-off screen again: exact. Unit tests: all passed.

## Not tested
- XFCE, Cinnamon and MATE themselves, and whether their panels follow the main screen. NVIDIA's X driver. GNOME again with 2.6.5.
- Other Wayland desktops, such as COSMIC or Sway: they still get the layout by moving the pointer.
