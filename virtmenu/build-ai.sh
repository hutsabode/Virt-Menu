#!/bin/sh
# Makes the package virtmenu-ai: the assistant's model and the engine that runs it, for a computer without internet.
# Usage: build-ai.sh MODEL.gguf [output folder]. Needs llama.cpp-tools installed on this Ubuntu.
set -e
cd "$(dirname "$0")"
model=$1 out=${2:-..} version=1.0
sum=00fe7986ff5f6b463e62455821146049db6f9313603938a70800d1fb69ef11a4
echo "$sum  $model" | sha256sum -c -
d=$(mktemp -d "$out/ai.XXXXXX")
chmod 755 "$d"
b="$d/usr/lib/virtmenu-ai" lib=/usr/lib/x86_64-linux-gnu
install -d "$b" "$d/DEBIAN" "$d/usr/share/doc/virtmenu-ai"
ln "$model" "$b/$sum.gguf" 2>/dev/null || cp "$model" "$b/$sum.gguf"
chmod 644 "$b/$sum.gguf"
install -m 755 /usr/bin/llama-server "$b/"
for f in $lib/llama/libllama.so.0 $lib/llama/libmtmd.so.0 $lib/libgomp.so.1 $lib/libggml.so.0 $lib/libggml-base.so.0 $lib/ggml/libggml-cpu-*.so $lib/ggml/*/libggml-cpu-*.so; do
    [ ! -e "$f" ] || install -m 644 "$f" "$b/"
done
LD_LIBRARY_PATH="$b" ldd "$b/llama-server" "$b"/*.so* | grep "not found" && { echo "The engine lacks a library." >&2; exit 1; }
for p in llama.cpp-tools libggml0; do cp "/usr/share/doc/$p/copyright" "$d/usr/share/doc/virtmenu-ai/copyright.$p"; done
cat > "$d/usr/share/doc/virtmenu-ai/copyright" <<C
Qwen3.5 4B, a language model by Alibaba Cloud (Qwen team), unchanged, in the GGUF file published by Docker as ai/qwen3.5.
Licensed under the Apache License 2.0. The full text is in /usr/share/common-licenses/Apache-2.0 on Ubuntu, and below.

llama.cpp and ggml, the engine: MIT licence, see copyright.llama.cpp-tools and copyright.libggml0.

C
cat /usr/share/common-licenses/Apache-2.0 >> "$d/usr/share/doc/virtmenu-ai/copyright"
cat > "$d/DEBIAN/control" <<C
Package: virtmenu-ai
Version: $version
Architecture: amd64
Maintainer: virtual-virtman <virtmenu@localhost>
Section: admin
Priority: optional
Depends: libc6, libstdc++6, libgcc-s1, libssl3t64, zlib1g, libzstd1
Enhances: virtmenu
Installed-Size: $(du -sk "$d/usr" | cut -f1)
Description: the assistant's AI model for virtual-virtman, for use without internet
 Holds the language model Qwen3.5 4B and the engine that runs it on the
 processor. Nothing is downloaded, and nothing leaves the computer.
C
dpkg-deb --root-owner-group -Znone --build "$d" "$out/virtmenu-ai_${version}_amd64.deb"
find "$d" -delete
