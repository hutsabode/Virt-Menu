# loop.sh NAME LATENCY_ENV OPTIONS: tone and clicks go in through PipeWire, the VM plays them back; left channel = sent, right = came back
export XDG_RUNTIME_DIR=/tmp/xdg; cd /root
pw-cli ls Node | grep -q '"mic"' || { pw-cli create-node adapter '{ factory.name=support.null-audio-sink node.name=mic media.class=Audio/Source/Virtual object.linger=true audio.position=[FL FR] audio.rate=48000 }' >/dev/null; sleep 1; }
[ -n "$2" ] && export PIPEWIRE_LATENCY=$2
qemu-system-x86_64 -name t -accel tcg,thread=multi -m 512 -display none -nodefaults -no-reboot -kernel vmlinuz -initrd init2.cpio -append "console=ttyS0 quiet" \
 -serial file:/tmp/ser.$1 -device ich9-intel-hda -device hda-duplex,audiodev=a -audiodev "pipewire,id=a,in.name=mic,out.name=speaker,$3" 2>/tmp/q.$1 &
Q=$!; unset PIPEWIRE_LATENCY; rm -f /tmp/ser.$1
for i in $(seq 40); do grep -q PLAY /tmp/ser.$1 2>/dev/null && break; sleep 0.5; done; sleep 2
pw-record --target 0 -P '{ node.name=rec }' --rate 48000 --format f32 /tmp/$1.wav & R=$!; sleep 0.7
pw-link speaker:monitor_FL rec:input_FR; 
pw-play --target 0 -P '{ node.name=src }' in.wav & P=$!; sleep 0.4
pw-link src:output_FL mic:input_FL; pw-link src:output_FR mic:input_FR; pw-link mic:capture_FL rec:input_FL
[ $1 = lnew ] && pw-link -l > /tmp/links
wait $P; sleep 0.5; kill -INT $R; kill $Q; wait 2>/dev/null
