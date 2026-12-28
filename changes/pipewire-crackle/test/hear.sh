cd /home/desk; chmod o+rx /home/desk
for n in plays-through-spice silent keep-this-one; do
su desk -c "virsh -c qemu:///system start $n" 2>&1 | head -3
for i in $(seq 20); do grep -q PLAY /var/lib/libvirt/images/$n.ser && break; sleep 1; done; sleep 1
su desk -c "XDG_RUNTIME_DIR=/run/user/1000 timeout 4 pw-record -P '{ stream.capture.sink=true }' --target speaker --rate 48000 --format f32 /tmp/h-$n.wav"
virsh -c qemu:///system destroy $n >/dev/null
python3 - $n <<'P'
import sys, numpy as np
b=open(f"/tmp/h-{sys.argv[1]}.wav","rb").read(); i=b.index(b"data")+8; x=np.frombuffer(b[i:i+(len(b)-i)//8*8],"f4")[::2][24000:]
f=np.abs(np.fft.rfft(x*np.hanning(len(x)))); k=f.argmax()*48000/len(x)
# a steady tone changes evenly, a break in it is a jump or a silent stretch
print(sys.argv[1],"loudest value %.3f, tone %.0f Hz, silent samples in a row at most %d"%(abs(x).max(),k,max((len(s) for s in "".join("0" if abs(v)<1e-4 else "1" for v in x).split("1")),default=0)))
P
done
