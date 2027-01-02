#!/bin/sh
# Builds the Linux helper so that it also runs on older systems. Usage: build-linux.sh OUTPUT
# Needs zig (pip install ziglang), the Khronos headers (libegl-dev, libgles-dev) and those of X (libxrandr-dev, libxcursor-dev, libxext-dev), found through $HEADERS.
set -eu
here=$(dirname "$(realpath "$0")")
h=$(mktemp -d)
trap 'rm -rf "$h"' EXIT
# The library for the line to another computer, see far.c. $TLS: a folder in which it stays for the next time
tls=${TLS:-$h/tls}
CC="${ZIG:-zig} cc -target x86_64-linux-gnu.2.28" AR="${ZIG:-zig} ar" sh "$here/tls/build.sh" "$tls"
for d in EGL GLES2 GLES3 KHR X11; do cp -r "${HEADERS:-/usr/include}/$d" "$h/"; done
${ZIG:-zig} cc -target x86_64-linux-gnu.2.28 -std=gnu17 -O2 -Wall -Wextra -Werror -DEGL_NO_X11 -DEGL_EGLEXT_PROTOTYPES \
    -DGL_GLEXT_PROTOTYPES -I"$h" -I"$tls/include" -I"$here/tls" -DMBEDTLS_CONFIG_FILE='"config.h"' "$here/linux.c" "$here/link.c" "$here/split.c" "$here/desk.c" "$here/stills.c" "$here/share.c" "$here/share_linux.c" "$here/show.c" "$here/jpeg.c" "$here/rfx.c" "$here/show_linux.c" "$here/far.c" "$here/far_linux.c" "$here/drives.c" "$here/drives_linux.c" "$here/version.c" "$tls/libfartls.a" -o "$1" -s -Wl,--gc-sections -lpthread -ldl -lm
