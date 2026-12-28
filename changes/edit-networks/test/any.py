exec(open("/root/t/head.py").read())
from virtmenu import net_change as n
# a bridge made by a script, with the network card and this computer's own connection in it
sh("nmcli device disconnect eno1; ip link add home type bridge; ip link set eno1 master home; ip link set eno1 up; ip link set home up; ip addr add 10.9.0.40/24 dev home; ip route replace default via 10.9.0.1 dev home"); spin(4); p.fill()
print(n.look_up("home"),bridge.default_route(),[k for k,*_ in p.items()])
try: n.net_remove("home"); ok("command line warns first",False)
except gpu.GpuError as e: ok("command line warns first","anyway" in str(e) and os.path.isdir("/sys/class/net/home"),e)
real_ask=app.App.ask; seen.clear(); app.App.ask=lambda s,*x,**k: seen.append(x) and False
p.pick("dev:home"); spin(5,lambda:btn("Remove") is not None); btn("Remove").clicked(); spin(5,lambda:len(seen)>0); spin(1)
ok("warning, Cancel leaves it",seen and seen[0][2]=="Remove anyway" and "nmcli device connect eno1" in seen[0][1] and os.path.isdir("/sys/class/net/home"),seen); print(seen[0][1] if seen else "")
app.App.ask=real_ask; btn("Remove").clicked(); spin(25,lambda:not os.path.isdir("/sys/class/net/home")); spin(14,lambda:bridge.default_route()[0]=="eno1")
ok("removed anyway",not os.path.isdir("/sys/class/net/home")); ok("the card came back by itself",bridge.default_route()[0]=="eno1",sh("nmcli device; ip route"))
ok("no errors",not wrong); os._exit(0)
