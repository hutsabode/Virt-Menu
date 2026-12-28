set -e
cd /root; V=7.0.0-14-generic
apt-get download linux-image-$V linux-modules-$V >/dev/null 2>&1
for f in linux-*.deb; do dpkg -x $f k; done
find k -name "snd-hda*" -o -name "snd-pcm.ko*" | wc -l
D=$(ls -d k/lib/modules/$V k/usr/lib/modules/$V 2>/dev/null | head -1); B=${D%/lib/modules/*}
depmod -b $B $V || true
rm -rf g; mkdir -p g/{bin,proc,sys,dev,m,tmp}
cp /usr/bin/busybox g/bin/busybox
n=0
for m in snd-hda-intel snd-hda-codec-generic snd-hda-codec-alc269; do modprobe -d $B -S $V --show-depends $m 2>/dev/null | awk '$1=="insmod"{print $2}'; done | awk '!s[$0]++' > order
while read f; do n=$((n+1)); o=g/m/$(printf %02d $n).ko; case $f in *.zst) zstd -dq $f -o $o;; *) cp $f $o;; esac; done < order
cat order | xargs -n1 basename
ls $D/kernel/sound/hda/codecs 2>/dev/null | head -30
for x in /usr/bin/aplay $(ldd /usr/bin/aplay | grep -o '/[^ ]*'); do mkdir -p g$(dirname $x); cp -L $x g$x; done
mkdir -p g/usr/share; cp -r /usr/share/alsa g/usr/share/
python3 - <<'P'
# a clean 1 kHz tone, 48 kHz stereo: any gap or click stands out against it
import numpy as np, wave
t=np.arange(48000*40)/48000; s=(np.sin(2*np.pi*1000*t)*12000).astype('<i2')
w=wave.open('/root/g/t.wav','wb'); w.setnchannels(2); w.setsampwidth(2); w.setframerate(48000); w.writeframes(np.repeat(s,2).tobytes())
P
cat > g/init <<'I'
#!/bin/busybox sh
B=/bin/busybox
$B mount -t proc p /proc; $B mount -t sysfs s /sys; $B mount -t devtmpfs d /dev
for m in /m/*.ko; do $B insmod $m; done
$B sleep 2; $B cat /proc/asound/cards
echo PLAY
# 10 ms periods, the way Windows' own sound engine works
/usr/bin/aplay -D hw:0,0 --period-size=480 --buffer-size=1920 /t.wav
echo DONE; $B poweroff -f
I
chmod +x g/init; (cd g; find . | cpio -o -H newc 2>/dev/null) > init.cpio
cp $(ls -d k/boot/vmlinuz* ) vmlinuz; ls -la init.cpio vmlinuz
