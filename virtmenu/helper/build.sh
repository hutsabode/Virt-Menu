#!/bin/sh
# Cross-builds the Windows helper. Usage: build.sh OUTPUT.exe
# The same source and compiler always give the same file, so that anyone can check a copy.
set -eu
here=$(dirname "$(realpath "$0")")
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
windres=$(command -v x86_64-w64-mingw32-windres || command -v windres)      # the second name is MSYS2's
"$windres" -I "$here" "$here/helper.rc" -O coff -o "$work/res.o"
x86_64-w64-mingw32-gcc -std=gnu17 -O2 -Wall -Wextra -Werror -D_WIN32_WINNT=0x0A00 \
    -municode -mwindows -static -s -Wl,--no-insert-timestamp \
    "$here/main.c" "$here/tools.c" "$here/capture.c" "$here/repeat_windows.c" "$here/link.c" "$here/split.c" "$here/desk.c" "$here/stills.c" "$here/stills_windows.c" "$here/share.c" "$here/share_windows.c" "$here/show.c" "$here/show_windows.c" "$here/version.c" "$work/res.o" -o "$1" \
    -ld3d11 -ldxgi -lgdi32 -luser32 -ladvapi32 -lsetupapi -lmsi -lshell32 -lwtsapi32 -lwinmm -lole32 -lws2_32 -liphlpapi
