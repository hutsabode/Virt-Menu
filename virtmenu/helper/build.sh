#!/bin/sh
# Cross-builds the Windows helper. Usage: build.sh OUTPUT.exe
# The same source and compiler always give the same file, so that anyone can check a copy.
set -eu
here=$(dirname "$(realpath "$0")")
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
windres=$(command -v x86_64-w64-mingw32-windres || command -v windres)      # the second name is MSYS2's
# The library for the line to another computer, see far.c. $TLS: a folder in which it stays for the next time
tls=${TLS:-$work/tls}
CC=x86_64-w64-mingw32-gcc AR=x86_64-w64-mingw32-ar sh "$here/tls/build.sh" "$tls"
"$windres" -I "$here" "$here/helper.rc" -O coff -o "$work/res.o"
x86_64-w64-mingw32-gcc -std=gnu17 -O2 -Wall -Wextra -Werror -D_WIN32_WINNT=0x0A00 -I"$tls/include" -I"$here/tls" -DMBEDTLS_CONFIG_FILE='"config.h"' \
    -municode -mwindows -static -s -Wl,--no-insert-timestamp \
    "$here/main.c" "$here/tools.c" "$here/capture.c" "$here/repeat_windows.c" "$here/link.c" "$here/split.c" "$here/desk.c" "$here/stills.c" "$here/stills_windows.c" "$here/share.c" "$here/share_windows.c" "$here/show.c" "$here/jpeg.c" "$here/rfx.c" "$here/show_windows.c" "$here/show_programs.c" "$here/show_card.c" "$here/far.c" "$here/far_windows.c" "$here/drives.c" "$here/drives_windows.c" "$here/version.c" "$work/res.o" "$tls/libfartls.a" -o "$1" \
    -ld3d11 -ldxgi -ldwmapi -lgdi32 -luser32 -ladvapi32 -lsetupapi -lmsi -lshell32 -lwtsapi32 -lwinmm -lole32 -lws2_32 -liphlpapi -lbcrypt -Wl,--gc-sections
