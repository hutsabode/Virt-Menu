#!/bin/sh
# Cross-builds the Windows helper. Usage: build.sh OUTPUT.exe
# The same source, version and compiler always give the same file, so that anyone can check a copy.
set -eu
here=$(dirname "$(realpath "$0")")
version=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$here/../virtmenu/__init__.py")
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
x86_64-w64-mingw32-windres -I "$here" -D HELPER_NUMBERS="$(echo "$version" | tr . ,),0" -D HELPER_TEXT="\\\"$version\\\"" \
    "$here/helper.rc" -O coff -o "$work/res.o"
x86_64-w64-mingw32-gcc -std=gnu17 -O2 -Wall -Wextra -Werror -D_WIN32_WINNT=0x0A00 -DHELPER_VERSION="L\"$version\"" \
    -municode -mwindows -static -s -Wl,--no-insert-timestamp \
    "$here/main.c" "$here/capture.c" "$here/link.c" "$work/res.o" -o "$1" \
    -ld3d11 -ldxgi -lgdi32 -luser32 -ladvapi32 -lsetupapi -lshell32 -lwtsapi32 -lwinmm -lole32 -lws2_32 -liphlpapi
