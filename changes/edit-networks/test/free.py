import json,os,subprocess,sys,time
sys.path.insert(0,"/root/n2/virtmenu"); from virtmenu import bridge,gpu,net_change as n
real=os.path.exists; os.path.exists=lambda p: real(p) or str(p) in ("/sys/class/net/eno1/device","/sys/class/net/eno2/device")
sh=lambda c: subprocess.run(c,shell=True,capture_output=True,text=True).stdout.strip()
def ok(w,g,*d): print("PASS" if g else "FAIL",w,*(() if g else d),flush=True)
def fails(fn,*a):
    try: fn(*a)
    except gpu.GpuError as e: return str(e)
    return ""
addr=lambda d: sh(f"ip -4 -o addr show {d} scope global | awk '{{print $4}}'"); there=lambda d: real(f"/sys/class/net/{d}")
J=lambda d,**k: json.dumps(dict(n.current(d,n.look_up(d)),**k))
sh("ip link add docker0 type bridge; ip addr add 172.17.0.1/16 dev docker0; ip link add c0 type veth peer name c1; ip link set c0 master docker0 up; ip link set c1 up; ip link set docker0 up; ip route add 172.99.0.0/24 via 172.17.0.5; ip link add br-0123456789ab type bridge; ip link set br-0123456789ab up"); time.sleep(3)
print(n.current("docker0",n.look_up("docker0")))
n.net_restart("docker0"); ok("Docker's restarted: address, cables, routes stay",addr("docker0")=="172.17.0.1/16" and os.listdir("/sys/class/net/docker0/brif")==["c0"] and "172.99.0.0/24" in sh("ip route"),addr("docker0"),sh("ip route"))
n.net_restart("docker0",J("docker0",address="172.20.0.1/16")); ok("Docker's edited, NetworkManager doesn't take it",addr("docker0")=="172.20.0.1/16" and n.look_up("docker0")["foreign"],addr("docker0"))
ok("automatic is explained","can't get an address" in fails(n.net_restart,"docker0",J("docker0",method="auto",address="",gateway="")) and addr("docker0")=="172.20.0.1/16",addr("docker0"))
n.net_remove("docker0"); ok("docker0 removed",not there("docker0"))
os.makedirs("/run/bin",exist_ok=True); open("/run/bin/docker","w").write('#!/bin/sh\necho "$@" >> /run/docker.log\n[ -e /run/busy ] && { echo "network has active endpoints"; exit 1; }\nip link delete br-$3 type bridge\n'); os.chmod("/run/bin/docker",0o755); os.environ["PATH"]="/run/bin:"+os.environ["PATH"]
open("/run/busy","w").close(); e=fails(n.net_remove,"br-0123456789ab"); ok("Docker says no: its reason is shown","active endpoints" in e and there("br-0123456789ab"),e); os.unlink("/run/busy")
n.net_remove("br-0123456789ab"); ok("Docker is asked to remove its network",not there("br-0123456789ab") and "network rm 0123456789ab" in open("/run/docker.log").read())
# card reset
n.net_restart("eno1",J("eno1",method="manual",address="10.9.0.20/24",gateway="10.9.0.1")); n.card_reset("eno1"); ok("card: settings removed, online by itself",addr("eno1").startswith("10.9.0.") and addr("eno1")!="10.9.0.20/24" and n.settings(n.look_up("eno1")["uuid"])["method"]=="auto",addr("eno1"))
# a card that another program looks after, and that carries this computer's own connection
sh("nmcli device set eno1 managed no"); time.sleep(1); sh("ip addr flush dev eno1; ip addr add 10.9.0.30/24 dev eno1; ip link set eno1 up; ip route replace default via 10.9.0.1 dev eno1"); time.sleep(1)
x=n.look_up("eno1"); print(x)
n.net_restart("eno1"); ok("foreign card restarted, still online",bridge.default_route()==("eno1","10.9.0.1"),sh("ip route"))
n.net_restart("eno1",J("eno1",address="10.9.0.31/24")); ok("foreign card edited, still online",addr("eno1")=="10.9.0.31/24" and bridge.default_route()[0]=="eno1",addr("eno1"),sh("ip route"))
n.WAIT=4; e=fails(n.net_restart,"eno1",J("eno1",address="10.66.0.2/24",gateway="10.66.0.1")); ok("wrong address taken back","old ones are back" in e and addr("eno1")=="10.9.0.31/24" and sh("ping -c1 -W2 10.9.0.1 >/dev/null; echo $?")=="0",e,addr("eno1"))
ok("its settings are elsewhere: explained","not saved in NetworkManager" in fails(n.card_reset,"eno1"))
