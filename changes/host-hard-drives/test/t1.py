import sys; sys.path.insert(0,"/tmp/gui")
from common import *
a=start(); U=gpu.URI
def manual(name,**g):
    d=a.manual_draft(U,dict(system="other",title="a system",name=name,**g)); a.start_draft(d); a.after_filling(U,"disk"); spin(2); return d
d=manual("vm1"); f=d.forms["disk"]; pk=f.rows["drive"][1]
ok("hidden at first",not pk.get_mapped())
f.rows["disk"][1].buttons["drive"].clicked(); spin(1.5)
ok("shown",pk.get_mapped() and len(pk.places)==6,len(pk.places))
ok("still needed",d.parts["disk"]["needs"]==["Choose the hard drive."],d.parts["disk"]["needs"])
rows=lambda:[pk.lines[p.path] for p in pk.places]
shot("byid0")
rows()[1].clicked(); spin(.8); ok("by-id",pk.get()=="/dev/disk/by-id/ata-Samsung_SSD_870_EVO_1TB_S6PUNX0T-part1",pk.get()); shot("byid")
for k,w in (("dev","/dev/loop0p1"),("label","/dev/disk/by-label/My\\x20Games"),("uuid","/dev/disk/by-uuid/")):
    pk.kinds[k].clicked(); spin(.8); ok(k,pk.get().startswith(w) and rows()[1].get_active(),pk.get()); shot(k); print(texts(pk.said))
rows()[0].clicked(); spin(.6); ok("whole drive in uuid view",pk.get().endswith("S6PUNX0T"),pk.get()); shot("whole_uuid")
rows()[4].clicked(); spin(.6); ok("used by Ubuntu, not locked",pk.place().used and rows()[4].get_sensitive() and not d.parts["disk"]["needs"],pk.path); shot("used"); print(texts(pk.said))
# xml preview per kind of name
from virtmenu import vm_pages
import xml.etree.ElementTree as ET
from unittest import mock
for k in ("label","uuid","dev","id"):
    rows()[1].clicked(); pk.kinds[k].clicked(); spin(.6); an=d.answers(); x=a.hosts[U].preview(an)
    q=[ET.tostring(e,encoding="unicode") for e in x.findall("devices/disk")]; ok("preview "+k,any(pk.get() in e and 'type="block"' in e for e in q),q)
print(q[0])
# kept and opened again
from virtmenu import later
v=later.values(f); print(v); ok("kept",v["drive"]==pk.get() and v["disk"]=="drive")
# create, not started: method "Nothing yet"
def create(method="manual",**kw):
    d.forms["disc"].rows["method"][1].buttons[method].clicked(); spin(.8); asked.clear()
    [b for b in every(d) if isinstance(b,Gtk.Button) and b.get_label()=="Create this VM"][0].clicked(); spin(25,lambda:bool(a.current.startswith("made|") or any(x[0]=="MSG" for x in asked))); spin(1)
pk.kinds["label"].clicked(); spin(.5); want=pk.get(); create()
print(asked); vms={v["name"]:v for v in a.data[U]["vms"]}; ok("not started",a.hosts[U].dom(vms["vm1"]["uuid"]).isActive()==0,d.answers()["method"])
ok("created with the label",a.current.startswith("made|") and want in ET.tostring(a.hosts[U].xml(vms["vm1"]["uuid"]),encoding="unicode"),a.current); shot("made"); print(texts(a.stack)[:900])
# a drive that Ubuntu uses: created without starting
d=manual("vm2"); f=d.forms["disk"]; pk=f.rows["drive"][1]; f.rows["disk"][1].buttons["drive"].clicked(); spin(1); rows()[4].clicked(); spin(.6)
create("pxe"); print(asked); vms={v["name"]:v for v in a.data[U]["vms"]}
ok("used: created, off","vm2" in vms and vms["vm2"]["state"]=="shut off",a.current,vms.keys())
try: a.hosts[U].begin(a.hosts[U].dom(vms["vm2"]["uuid"]).create,vms["vm2"]["uuid"]); ok("its start is refused",False)
except core.HostError as e: ok("its start is refused",True); print(e)
# a free one: created and started (no KVM: qemu emulation)
d=manual("vm3"); f=d.forms["disk"]; pk=f.rows["drive"][1]; f.rows["disk"][1].buttons["drive"].clicked(); spin(1); rows()[3].clicked(); spin(.6)
create("pxe"); print(asked); vms={v["name"]:v for v in a.data[U]["vms"]}
ok("free: created and on","vm3" in vms and vms["vm3"]["state"]=="running",a.current,{k:v["state"] for k,v in vms.items()})
ok("no errors",not wrong); os._exit(0)
