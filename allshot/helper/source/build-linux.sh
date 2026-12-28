#!/bin/sh
# Builds the Linux helper so that it also runs on older systems. Usage: build-linux.sh OUTPUT
# Needs zig (pip install ziglang), the Khronos headers (libegl-dev, libgles-dev) and those of X (libxrandr-dev, libxcursor-dev), found through $HEADERS.
set -eu
here=$(dirname "$(realpath "$0")")
h=$(mktemp -d)
trap 'rm -rf "$h"' EXIT
for d in EGL GLES2 GLES3 KHR X11; do cp -r "${HEADERS:-/usr/include}/$d" "$h/"; done
${ZIG:-zig} cc -target x86_64-linux-gnu.2.28 -std=gnu17 -O2 -Wall -Wextra -Werror -DEGL_NO_X11 -DEGL_EGLEXT_PROTOTYPES \
    -DGL_GLEXT_PROTOTYPES -I"$h" "$here/linux.c" "$here/link.c" "$here/split.c" "$here/desk.c" "$here/stills.c" "$here/share.c" "$here/share_linux.c" "$here/show.c" "$here/show_linux.c" "$here/version.c" -o "$1" -s -lpthread -ldl -lm
