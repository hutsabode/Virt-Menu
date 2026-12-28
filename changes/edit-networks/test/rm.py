import os,subprocess,sys,time
sys.path.insert(0,"/root/n2/virtmenu"); from virtmenu import bridge,gpu,net_change as n
real=os.path.exists; os.path.exists=lambda p: real(p) or str(p)=="/sys/class/net/eno1/device"
sh=lambda c: subprocess.run(c,shell=True,capture_output=True,text=True).stdout.strip()
def ok(w,g,*d): print("PASS" if g else "FAIL",w,*(() if g else d),flush=True)
def fails(fn,*a):
    try: fn(*a)
    except gpu.GpuError as e: return str(e)
    return ""
there=lambda d: real(f"/sys/class/net/{d}")
bridge.create(); os.unlink(bridge.STATE)       # now it is a bridge that somebody else made with NetworkManager
print(sh("nmcli -f NAME,DEVICE,AUTOCONNECT connection"))
route=bridge.default_route; calls=[0]
def broken(): calls[0]+=1; return route() if calls[0]==1 else ("eno1","10.9.0.250")
bridge.default_route=broken; n.WAIT=4; e=fails(n.net_remove,"br0"); bridge.default_route=route; time.sleep(4)
ok("network does not return: bridge is put back","not removed" in e and there("br0") and os.listdir("/sys/class/net/br0/brif")==["eno1"] and route()[0]=="br0",e,route(),sh("nmcli device; nmcli -f NAME,DEVICE,AUTOCONNECT connection"))
n.WAIT=20; n.net_remove("br0")
ok("bridge with the card in it removed, computer stays online",not there("br0") and route()[0]=="eno1" and "br0" not in sh("nmcli connection"),route(),sh("nmcli connection"))
time.sleep(2); ok("and it does not come back",not there("br0") and route()[0]=="eno1")
sh("ip link add handy type bridge; ip addr add 10.44.0.1/24 dev handy; ip link set handy up"); time.sleep(2); n.net_remove("handy"); ok("hand-made bridge removed",not there("handy"))
sh("ip link add docker0 type bridge; ip link set docker0 up; ip link add scr type bridge; ip link set scr up"); time.sleep(2)
ok("a card is no bridge","not a bridge" in fails(n.net_remove,"eno2") and "There is no" in fails(n.net_remove,"../x"))
