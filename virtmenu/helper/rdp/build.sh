#!/bin/sh
# Builds virtmenu-rdp: the program that shows a computer's own screen over RDP. Usage: build.sh OUTPUT [FreeRDP's source as .tar.gz]
# It is sent to other computers with other systems, so it brings its libraries with it and only needs glibc. Build it on an old system, therefore: the shipped one comes from
# Ubuntu 22.04 (glibc 2.34 or later is enough). Needs: gcc cmake ninja-build pkg-config libssl-dev zlib1g-dev curl
#
# FreeRDP and OpenSSL are inside, so their security updates don't reach it by themselves: raise VERSION and SUM for FreeRDP, and build anew on an updated system for OpenSSL.
# What limits the risk: nothing listens on the network. Whoever talks to this program has come in with SSH already.
set -eu
VERSION=3.33.1
SUM=6b6da1e7217f924b033da6896e70eb4c4a447c3900d03c0d10179062f0a7d495
here=$(dirname "$(realpath "$0")")
to=$(realpath "$1")
w=$(mktemp -d)
trap 'rm -rf "$w"' EXIT
if [ $# -gt 1 ]; then cp "$2" "$w/src.tgz"; else curl -fsSL -o "$w/src.tgz" "https://codeload.github.com/FreeRDP/FreeRDP/tar.gz/refs/tags/$VERSION"; fi
echo "$SUM  $w/src.tgz" | sha256sum -c --quiet
mkdir "$w/src"
tar xzf "$w/src.tgz" -C "$w/src" --strip-components=1
# How many pictures go ahead and how coarse they are is ours, see pace.c. FreeRDP asks it at a few places, each marked with "Virt Menu"
patch -s -p1 -d "$w/src" < "$here/freerdp.patch"
cp "$here/pace.h" "$w/src/server/shadow/"
off=""
for o in WITH_CLIENT WITH_CLIENT_COMMON WITH_PROXY WITH_PLATFORM_SERVER WITH_SHADOW_SUBSYSTEM WITH_SERVER_SHADOW_CLI WITH_SAMPLE BUILD_TESTING WITH_X11 WITH_WAYLAND WITH_FFMPEG WITH_SWSCALE \
         WITH_DSP_FFMPEG WITH_VIDEO_FFMPEG WITH_CAIRO WITH_OPUS WITH_ALSA WITH_PULSE WITH_OSS WITH_CUPS WITH_FUSE WITH_KRB5 WITH_PKCS11 WITH_PCSC WITH_WINPR_TOOLS WITH_AAD WITH_MANPAGES WITH_URIPARSER \
         WITH_SYSTEMD WITH_LIBSYSTEMD WITH_PAM WITH_KEYBOARD_LAYOUT_FROM_FILE WITH_TIMEZONE_FROM_FILE WITH_X264 CHANNEL_URBDRC WITH_SMARTCARD_EMULATE WITH_LODEPNG BUILD_SHARED_LIBS; do off="$off -D$o=OFF"; done
# shellcheck disable=SC2086
cmake -S "$w/src" -B "$w/b" -GNinja -DCMAKE_BUILD_TYPE=Release $off -DOPENSSL_USE_STATIC_LIBS=ON -DWITH_SERVER=ON -DWITH_SHADOW=ON -DWITH_UNICODE_BUILTIN=ON -DWITH_JSON_DISABLED=ON \
      -DWITH_INTERNAL_MD4=ON -DWITH_INTERNAL_MD5=ON -DWITH_INTERNAL_RC4=ON -DCMAKE_POSITION_INDEPENDENT_CODE=ON > "$w/log" 2>&1 || { tail -20 "$w/log"; exit 1; }
ninja -C "$w/b" > "$w/log" 2>&1 || { grep -E "error|FAILED" "$w/log"; exit 1; }
# shellcheck disable=SC2046
gcc -std=gnu17 -O2 -Wall -Wextra -Wno-deprecated-declarations -I"$w/src/include" -I"$w/src/winpr/include" -I"$w/b/include" -I"$w/b/winpr/include" "$here/rdp.c" "$here/pace.c" -o "$to" \
    -Wl,--start-group $(find "$w/b" -name '*.a' ! -path '*CMakeFiles*' ! -name '*shadow-subsystem*') -Wl,--end-group -Wl,-Bstatic -lssl -lcrypto -lz -Wl,-Bdynamic -static-libgcc \
    -lpthread -ldl -lm -lrt -s -Wl,--gc-sections
"$to" --version
