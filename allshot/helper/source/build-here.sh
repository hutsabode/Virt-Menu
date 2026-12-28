#!/bin/sh
# Compiles the Linux helper with this system's own compiler, for this system. Usage: sh build-here.sh [OUTPUT]
set -eu
here=$(dirname "$(realpath "$0")")
out=${1:-$PWD/virtmenu-helper}
cc=${CC:-cc}
if ! command -v "$cc" >/dev/null || ! echo '#include <EGL/egl.h>
#include <GLES3/gl3.h>
#include <GLES2/gl2ext.h>
#include <linux/uinput.h>
#include <X11/Xcursor/Xcursor.h>
#include <X11/extensions/Xrandr.h>' | "$cc" -E - >/dev/null 2>&1; then
    echo "The compiler or some headers are missing. Install them first:"
    echo "  Ubuntu, Debian:  sudo apt install gcc libc6-dev linux-libc-dev libegl-dev libgles-dev libxrandr-dev libxcursor-dev"
    echo "  Fedora:          sudo dnf install gcc glibc-devel kernel-headers libglvnd-devel libXrandr-devel libXcursor-devel"
    echo "  Arch:            sudo pacman -S gcc linux-api-headers libglvnd libxrandr libxcursor"
    exit 1
fi
"$cc" -std=gnu17 -O2 -DEGL_NO_X11 -DEGL_EGLEXT_PROTOTYPES -DGL_GLEXT_PROTOTYPES \
    "$here/linux.c" "$here/link.c" "$here/split.c" "$here/desk.c" "$here/stills.c" "$here/share.c" "$here/share_linux.c" "$here/show.c" "$here/show_linux.c" "$here/version.c" -o "$out" -lpthread -ldl -lm
echo "Made $out. To put it into this system: sudo $out install"
