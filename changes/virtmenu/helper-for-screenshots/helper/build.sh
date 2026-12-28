#!/bin/sh
# Cross-builds the Windows helper. Usage: build.sh OUTPUT.exe
set -eu
here=$(dirname "$(realpath "$0")")
x86_64-w64-mingw32-gcc -std=gnu17 -O2 -Wall -Wextra -Werror -D_WIN32_WINNT=0x0A00 -municode -mwindows -static -s \
    "$here/main.c" "$here/capture.c" "$here/link.c" -o "$1" \
    -ld3d11 -ldxgi -lgdi32 -luser32 -ladvapi32 -lsetupapi -lshell32 -lwtsapi32 -lwinmm -lole32 -lws2_32 -liphlpapi
