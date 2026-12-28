# This computer's own screen in the window

`own-screen.patch` goes on top of 1.62.0 (next-source.tar.gz, sha256 568d7ef8ca30).

## What it does

- At this computer's turn, Virt Menu is no longer minimized. Its window stays, and shows this computer's screen like that of a VM (page `desk`: `desk_pane.py`, `desk_cast.py`, both new).
- With several monitors it begins with one that Virt Menu is not on. The arrow beside Full screen chooses another one, or all.
- The picture is only to look at. Clicks and keys do nothing in it.
- The desktop asks once which monitors Virt Menu may show (xdg-desktop-portal, ScreenCast), and gives a word for the next times, kept as `desk_word`.
- Out of sight for 10 seconds, the sharing ends. It begins again by itself.
- Launch on this computer opens that screen. Its page has "Show its screen" and "Go to the desktop", which minimizes as before.
- With the main window in full screen, the real desktop comes at its turn, as before.

## New packages, all optional

Virt Menu starts without them. The page then names what is missing, with the command to install it. They are Recommends in debian/control and in rpm/virtmenu.spec.

| Ubuntu | Fedora | openSUSE |
| --- | --- | --- |
| gir1.2-gstreamer-1.0 | gstreamer1 | typelib-1_0-Gst-1_0 |
| gstreamer1.0-plugins-base | gstreamer1-plugins-base | gstreamer-plugins-base |
| gstreamer1.0-pipewire | pipewire-gstreamer | gstreamer-plugin-pipewire |

## Tested

- All unit tests, on top of 1.62.0.
- A real GNOME (headless) with two monitors: each monitor's picture, both together, the round through it, its full screen, the rest after 10 seconds and the start again.

## Not tested

- The desktop's real question, and the word that saves asking again. The test used GNOME's own interface in place of it.
- Real monitors. Fedora and openSUSE, where the package names were not installed.
- Starting on a system without these packages.
