import json,os,subprocess,sys,time
sys.path.insert(0,"/root/next/virtmenu")
from virtmenu import bridge,gpu,net_change as n
real=os.path.exists
os.path.exists=lambda p: real(p) or str(p) in ("/sys/class/net/eno1/device","/sys/class/net/eno2/device")  # veth in place of cards
sh=lambda c: subprocess.run(c,shell=True,capture_output=True,text=True).stdout.strip()
addr=lambda d: sh(f"ip -4 -o addr show {d} scope global | awk '{{print $4}}'")
def ok(what,good,*d): print("PASS" if good else "FAIL",what,*(() if good else d),flush=True)
def fails(fn,*a):
    try: fn(*a)
    except gpu.GpuError as e: return str(e)
    return ""
S=lambda d,**k: json.dumps(dict(n.settings(n.look_up(d)["uuid"]),**k))
x=n.look_up("eno1"); ok("card on, own connection",x["on"] and x["uuid"] and not x["who"] and not x["foreign"],x,sh("nmcli device; nmcli connection"))
n.net_restart("eno1",S("eno1",method="manual",address="10.9.0.20/24",gateway="10.9.0.1")); ok("card gets a fixed address",addr("eno1")=="10.9.0.20/24",addr("eno1"))
n.WAIT=5
e=fails(n.net_restart,"eno1",S("eno1",address="10.77.0.20/24",gateway="10.77.0.1")); ok("a wrong address is taken back","as it was" in e and addr("eno1")=="10.9.0.20/24",e,addr("eno1"))
n.WAIT=20
x=n.look_up("eno2"); print("eno2",x, "joins",n.joins()); 
bridge.create(); ok("br0 made, card in it",bridge.exists() and os.listdir("/sys/class/net/br0/brif")==["eno1"]); ok("cards without cable join it",n.joins())
n.net_restart("br0",S("br0",address="10.9.0.21/24")); ok("br0 edited",addr("br0")=="10.9.0.21/24",addr("br0"))
n.net_save("eno2",S("eno2",method="manual",address="10.8.0.2/24"))
u=n.look_up("eno2")["uuid"]; ok("card without cable saved",n.settings(u)["address"]=="10.8.0.2/24" and int(bridge.value(u,"connection.autoconnect-priority"))==101,sh("nmcli connection"))
sh("ip -n router link set r1 up"); time.sleep(5); ok("cable in: own settings, not br0",addr("eno2")=="10.8.0.2/24" and os.listdir("/sys/class/net/br0/brif")==["eno1"],addr("eno2"),sh("nmcli device"))
sh("ip link add handy type bridge; ip addr add 10.44.0.1/24 dev handy; ip link add dm0 type veth peer name dm1; ip link set dm0 master handy up; ip link set dm1 up; ip link set handy up"); time.sleep(4)
x=n.look_up("handy"); ok("hand-made bridge can be edited",x["foreign"] and x["uuid"] and not x["who"],x)
print(n.settings(x["uuid"]))
n.net_restart("handy",S("handy",address="10.45.0.1/24",auto="yes")); time.sleep(1)
ok("hand-made bridge edited, its cables stay",addr("handy")=="10.45.0.1/24" and os.listdir("/sys/class/net/handy/brif")==["dm0"] and not n.look_up("handy")["foreign"],addr("handy"),os.listdir("/sys/class/net/handy/brif"))
ok("and it is saved for the next start","handy" in sh("grep -l handy /etc/NetworkManager/system-connections/* /etc/netplan/* /run/NetworkManager/system-connections/*; cat /etc/netplan/*"),sh("ls /etc/netplan /etc/NetworkManager/system-connections /run/NetworkManager/system-connections"))
sh("ip link add docker0 type bridge; ip addr add 172.17.0.1/16 dev docker0; ip link set docker0 up"); time.sleep(2)
ok("Docker stays alone",n.look_up("docker0")["who"]=="Docker" and "Docker" in fails(n.net_restart,"docker0"))
# Wi-Fi out of reach
w=bridge.add("type","wifi","con-name","Cafe","ifname","*","ssid","Cafe","wifi-sec.key-mgmt","wpa-psk","wifi-sec.psk","abcdefgh1")
n.net_save(w,json.dumps(dict(n.settings(w),method="manual",address="192.168.7.5/24",gateway="192.168.7.1")))
ok("remembered Wi-Fi edited, password kept",n.settings(w)["address"]=="192.168.7.5/24" and "abcdefgh1" in sh(f"nmcli -s -g 802-11-wireless-security.psk connection show {w}"))
ok("bad settings refused",fails(n.net_save,w,json.dumps(dict(method="manual",address="x"))) and fails(n.net_save,"../etc","{}"))
sh(f"nmcli connection modify {w} wifi-sec.psk-flags 1"); ok("password in the keyring is noticed",n.own_keyring(w))
# the soft way, tried on a card because there is no Wi-Fi here
n.own_keyring=lambda u: True; idx=sh("journalctl --version >/dev/null; ip monitor link & sleep 0; kill $!")
n.net_restart("eno2",S("eno2",address="10.8.0.3/24")); ok("new settings without a reconnect",addr("eno2")=="10.8.0.3/24",addr("eno2"))
