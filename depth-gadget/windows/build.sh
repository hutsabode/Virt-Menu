#!/bin/sh
# Builds "Depth Gadget.exe" on Linux with MinGW-w64. depth.ico is the drawing of linux/pkg/depth-gadget.svg.
set -e
cd "$(dirname "$0")"; mkdir -p ../dist
x86_64-w64-mingw32-windres depth.rc -O coff -o /tmp/depth.res
x86_64-w64-mingw32-gcc -std=gnu11 -O2 -Wall -Wextra -Wno-missing-field-initializers -Wno-cast-function-type -municode -mwindows -static -s depth.c /tmp/depth.res -o "../dist/Depth Gadget.exe" -ldwmapi -lgdi32 -ladvapi32
