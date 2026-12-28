import os,subprocess,sys,time,traceback
sys.path.insert(0,os.environ.get("SRC","/root/n2/virtmenu")); os.environ["GDK_BACKEND"]="x11"
real=os.path.exists
os.path.exists=lambda p: real(p) or str(p) in ("/sys/class/net/eno1/device","/sys/class/net/eno2/device")
sh=lambda c: subprocess.run(c,shell=True,capture_output=True,text=True).stdout.strip()
import gi
gi.require_version("Gtk","3.0"); gi.require_version("GtkSource","4")
from virtmenu import app,gpu,compare,bridge,networks,wifi,core
from gi.repository import Gtk,GLib,NM
gpu.TOOL="/root/t/tool"; 
sh("ip link add handy type bridge; ip addr add 10.44.0.1/24 dev handy; ip link set handy up; ip link add docker0 type bridge; ip link set docker0 up")
if not os.environ.get("NOBR"): bridge.create()
bridge.add("type","wifi","con-name","Cafe","ifname","*","ssid","Cafe","wifi-sec.key-mgmt","wpa-psk","wifi-sec.psk","abcdefgh1")
class Card:                                    # stands in for a Wi-Fi card; the remembered network is NetworkManager's own
    connect=lambda *a:None; get_iface=lambda s:"wlan0"; get_active_access_point=lambda s:None; get_access_points=lambda s:[]; get_ip4_config=lambda s:None; get_state=lambda s:NM.DeviceState.DISCONNECTED; request_scan_async=lambda *a:None
wifi.Wifi.cards=lambda s:[Card()]; wifi.Wifi.on=property(lambda s:True)
def ok(w,g,*d): print("PASS" if g else "FAIL",w,*(() if g else d),flush=True)
seen=[]; compare.review=lambda *a,**k: seen.append((a[1],a[2],[(c.before,c.after) for c in a[3]])) or True
wrong=[]; sys.excepthook=lambda *e: (wrong.append(e),traceback.print_exception(*e))
def spin(s=1.0,until=lambda:False):
    end=time.monotonic()+s
    while time.monotonic()<end and not until():
        while Gtk.events_pending(): Gtk.main_iteration()
        time.sleep(.01)
app.App.first_bridge=lambda s:None
app.App.ask=lambda s,*a,**k: seen.append(a) or True
app.App.message=lambda s,*a,**k: seen.append(("MSG",)+a)
a=app.App(); a.resize(1250,820); spin(4,lambda:isinstance(a.data.get(gpu.URI),dict)); a.go(f"nets|{gpu.URI}"); spin(2); p=a.network_panel
def every(w):
    yield w
    if isinstance(w,Gtk.Container):
        for c in w.get_children(): yield from every(c)
def btn(t):
    all=[b for b in every(p.side) if isinstance(b,Gtk.Button) and b.get_label()==t]
    return next((b for b in all if b.get_sensitive()),all[0] if all else None)
form=lambda: next(w for w in every(p.side) if type(w).__name__=="Form")
def save(key,name,**new):
    p.pick(key); spin(5,lambda:btn("Edit…") is not None); btn("Edit…").clicked(); spin(6,lambda:p.now.startswith("edit:")); f=form()
    for x,v in new.items():
        w=f.rows[x][1]; w.set_active_id(v) if isinstance(w,Gtk.ComboBox) else w.set_active(v) if isinstance(w,Gtk.CheckButton) else w.set_text(v)
    btn("Save").clicked(); spin(18,lambda:not p.now.startswith("edit:")); spin(1)
