#!/bin/sh
# Makes the library with Mbed TLS that the helper's far.c needs. Usage: build.sh FOLDER [Mbed TLS's source as .tar.bz2]
# The compiler comes from $CC, so the same script serves Windows and Linux, for example CC=x86_64-w64-mingw32-gcc AR=x86_64-w64-mingw32-ar. It leaves FOLDER/libfartls.a and FOLDER/include,
# and does nothing when they are there already.
#
# Mbed TLS is under the Apache License 2.0 or the GPL 2.0 or later. Its security updates don't reach the helper by themselves: raise VERSION and SUM, and build the helpers anew. The number is on
# https://github.com/Mbed-TLS/mbedtls/releases. 3.6 has long support.
set -eu
VERSION=3.6.6
SUM=8fb65fae8dcae5840f793c0a334860a411f884cc537ea290ce1c52bb64ca007a
here=$(dirname "$(realpath "$0")")
mkdir -p "$1"
to=$(realpath "$1")
mark="$VERSION $(cat "$here/config.h" "$0" | sha256sum | cut -c1-16) ${CC:-cc}"
[ -f "$to/libfartls.a" ] && [ "$(cat "$to/made" 2>/dev/null)" = "$mark" ] && exit 0
w=$(mktemp -d)
trap 'rm -rf "$w"' EXIT
if [ $# -gt 1 ]; then cp "$2" "$w/src.tbz"; else curl -fsSL -o "$w/src.tbz" "https://github.com/Mbed-TLS/mbedtls/releases/download/mbedtls-$VERSION/mbedtls-$VERSION.tar.bz2"; fi
echo "$SUM  $w/src.tbz" | sha256sum -c --quiet
mkdir "$w/src" "$w/o"
tar xjf "$w/src.tbz" -C "$w/src" --strip-components=1
cd "$w/o"
# The order of the files is fixed, so that the same source always gives the same library
# shellcheck disable=SC2086
ls "$w/src/library/"*.c | LC_ALL=C sort | xargs -P "$(nproc)" -n 12 ${CC:-cc} -std=gnu17 -O2 -ffunction-sections -fdata-sections -ffile-prefix-map="$w"=. ${CFLAGS:-} -c -I"$w/src/include" -I"$w/src/library" -I"$here" -DMBEDTLS_CONFIG_FILE='"config.h"'
# shellcheck disable=SC2046,SC2086
rm -f "$to/libfartls.a"
${AR:-ar} rcsD "$to/libfartls.a" $(ls ./*.o | LC_ALL=C sort)
rm -rf "$to/include"
cp -r "$w/src/include" "$to/include"
cp "$w/src/LICENSE" "$to/LICENSE-MbedTLS"
echo "$mark" > "$to/made"
