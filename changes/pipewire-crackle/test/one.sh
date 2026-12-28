# one.sh NAME LATENCY_ENV AUDIODEV_OPTIONS [load]: plays the tone in a VM, records what PipeWire gets
export XDG_RUNTIME_DIR=/tmp/xdg; mkdir -p -m700 $XDG_RUNTIME_DIR; cd /root
if ! pgrep -x pipewire >/dev/null; then
 dbus-daemon --session --address=unix:path=$XDG_RUNTIME_DIR/bus --fork
 export DBUS_SESSION_BUS_ADDRESS=unix:path=$XDG_RUNTIME_DIR/bus
 pipewire >/tmp/pw.log 2>&1 & sleep 1; wireplumber >/tmp/wp.log 2>&1 & sleep 2
 pw-cli create-node adapter '{ factory.name=support.null-audio-sink node.name=speaker media.class=Audio/Sink object.linger=true audio.position=[FL FR] audio.rate=48000 monitor.channel-volumes=true }'
 sleep 1
fi
[ -n "$2" ] && export PIPEWIRE_LATENCY=$2
qemu-system-x86_64 -name t -accel tcg,thread=multi -m 512 -smp 1 -display none -nodefaults -no-reboot -kernel vmlinuz -initrd init.cpio -append "console=ttyS0 quiet" \
 -serial file:/tmp/ser.$1 -device ich9-intel-hda -device hda-duplex,audiodev=a -audiodev "pipewire,id=a,out.name=speaker,$3" 2>/tmp/q.$1 &
Q=$!; for i in $(seq 90); do grep -q PLAY /tmp/ser.$1 2>/dev/null && break; sleep 1; done; sleep 2
[ -n "$4" ] && { stress-ng --cpu $4 --timeout 15 >/dev/null 2>&1 & }
unset PIPEWIRE_LATENCY
timeout 12 pw-record -P '{ stream.capture.sink=true }' --target speaker --rate 48000 --format f32 /tmp/$1.wav &
R=$!; sleep 4; pw-top -b -n 2 | tail -8 > /tmp/top.$1; wait $R; kill $Q; wait 2>/dev/null &
sleep 1
