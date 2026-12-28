#!/bin/sh
# Builds both helpers and the small drive that VMs get them from. Usage: build.sh OUTPUT-FOLDER
# Needs mingw-w64, wixl, gcc, libegl-dev, libgles-dev, dosfstools and mtools.
set -eu
here=$(dirname "$(realpath "$0")")
mkdir -p "$1"
out=$(realpath "$1")
version=$(sed -n 's/^Version: //p' "$here/../debian/control")
x86_64-w64-mingw32-windres -I"$here" -DVERSION_COMMAS="$(echo "$version" | tr . ,),0" "-DVERSION_TEXT=\\\"$version\\\"" "$here/windows.rc" "$out/windows.o"
# Not stripped and without a time stamp, so that anyone can build the very same file and compare.
x86_64-w64-mingw32-gcc -std=gnu17 -O2 -Wall -Wextra -Werror -D_WIN32_WINNT=0x0A00 -municode -mwindows -static -Wl,--no-insert-timestamp \
    "$here/windows.c" "$here/monitors.c" "$here/link.c" "$out/windows.o" -o "$out/allshot-helper.exe" \
    -ld3d11 -ldxgi -lgdi32 -luser32 -lshell32 -lole32 -lws2_32 -liphlpapi
(cd "$here" && wixl -a x64 -D Version="$version" -D Exe="$out/allshot-helper.exe" -o "$out/allshot-helper.msi" windows.wxs)
(cd "$out" && sha256sum allshot-helper.msi allshot-helper.exe > SHA256SUMS)
gcc -std=gnu17 -O2 -Wall -Wextra -Werror -DEGL_NO_X11 -DEGL_EGLEXT_PROTOTYPES -DGL_GLEXT_PROTOTYPES \
    "$here/linux.c" "$here/link.c" -o "$out/allshot-helper-linux" -s
rm -f "$out/helper.img"
truncate -s 16M "$out/helper.img"
mkfs.fat -F 16 -n ALLSHOT "$out/helper.img" >/dev/null
export MTOOLS_SKIP_CHECK=1
mmd -i "$out/helper.img" ::files
mcopy -i "$out/helper.img" "$out/allshot-helper.msi" "::Windows 11 helper.msi"
mcopy -i "$out/helper.img" "$out/allshot-helper-linux" ::files/allshot-helper-linux
mcopy -i "$out/helper.img" "$here/ubuntu-helper.sh" ::ubuntu-helper.sh
